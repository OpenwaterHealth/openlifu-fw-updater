# SPDX-License-Identifier: Apache-2.0
"""Boards from before the secure bootloader (pre_secure.py), through the
command line's flow against a fake unit: a console on the legacy
bootloader, a console with no bootloader and a legacy transmitter master,
the boards refused before anything is written, and the user configuration
around a chip erase."""

from __future__ import annotations

import json

import pytest
from release_fakes import OLD_COMMIT, FakeUpdaters, unit

from openlifu_fw_updater import cli, pre_secure
from openlifu_fw_updater import rows as tbl
from openlifu_fw_updater.rows import Status

LEGACY = ("console legacy openlifu-console-legacy-updater.bin + "
          "open-lifu-console-bl-updater-signed.bin")
CONSOLE_APP = "console app openlifu-console-fw-signed.bin"
CONSOLE_ROM = "console rom openlifu-console-fw-production.bin"
MASTER_ROM = "master rom openlifu-transmitter-fw-production.bin"


@pytest.fixture
def updaters(monkeypatch):
    """Install FakeUpdaters for a unit; returns them."""
    return lambda release, hv, tx: FakeUpdaters(release, hv, tx).install(monkeypatch)


def _run(release, hv, tx, tmp_path, plan_only=False):
    lines = []
    code = cli.run(release, plan_only=plan_only, yes=True, hv=hv, tx=tx, out=lines.append,
                   backup_dir=tmp_path / "backup")
    return code, "\n".join(lines)


def _legacy_unit(keys, release, modules=1, console="1.2.5"):
    """Console *console* and transmitter 2.0.7 (from before the signature
    check), with another release's presets."""
    hv, tx = unit(keys, release, commit=OLD_COMMIT, modules=modules)
    hv.legacy = {0: console}
    tx.legacy = {m: "2.0.7" for m in range(modules)}
    return hv, tx


def _stuck_console(keys, release):
    """The release's console application on bootloader 1.0.2, which has no
    preset page; the release's bootloader updater is signed below it."""
    hv, tx = unit(keys, release, modules=1)
    hv.bootloader = "1.0.2"
    hv.preset = None
    return hv, tx


def _plan(release, hv, tx):
    from openlifu_sdk.io.LIFUReleaseUpdate import ReleaseUpdate

    return ReleaseUpdate(release, hv, tx).plan()


def test_a_legacy_console_takes_the_bootloader_updater_before_its_application(
        keys, release, tmp_path, updaters):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 0, out
    # Console: the legacy RAM updater with the release's bootloader updater
    # (not its application, which 1.0.2 would pin above the updater), then
    # the application in the new bootloader's DFU. Master: the ROM route.
    assert fakes.order == [LEGACY, CONSOLE_APP, MASTER_ROM]
    assert hv.bootloader == release.bootloaders["console"]
    assert pre_secure.POWER_CYCLE not in out     # the bootloader came up on its own
    assert "ALL OK" in out
    assert hv.log == ["write console"]


def test_a_legacy_master_keeps_its_configuration_through_the_chip_erase(
        keys, release, tmp_path, updaters):
    hv, tx = _legacy_unit(keys, release)
    updaters(release, hv, tx)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 0, out
    assert "console: user configuration not supported by 1.2.5" in out
    assert tx.configs[0] == {"sn": "bench-0"}
    saved = list((tmp_path / "backup").glob("user-config-transmitter-master-*.json"))
    assert len(saved) == 1 and json.loads(saved[0].read_text()) == {"sn": "bench-0"}


def test_a_console_without_a_bootloader_takes_the_production_image(keys, release, tmp_path,
                                                                   updaters):
    hv, tx = _legacy_unit(keys, release, console="1.2.0")
    fakes = updaters(release, hv, tx)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 0, out
    assert fakes.order == [CONSOLE_ROM, MASTER_ROM]


def test_the_operator_is_asked_to_power_cycle_when_the_bootloader_waits(
        keys, release, tmp_path, updaters, monkeypatch):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    monkeypatch.setattr(pre_secure, "BOOTLOADER_UP_S", 0.0)
    reads = []

    def dfu(timeout_s):
        reads.append(timeout_s)
        # Bootloader 1.0.2 waits in DFU until the power-cycle; then the
        # bootloader updater runs and the release's bootloader comes up.
        return "1.0.2" if len(reads) == 1 else fakes.dfu_bootloader

    monkeypatch.setattr(pre_secure, "dfu_bootloader_version", dfu)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 0, out
    assert f"{pre_secure.POWER_CYCLE}: the console's bootloader waits in DFU" in out
    assert fakes.order == [LEGACY, CONSOLE_APP, MASTER_ROM]


def test_a_bootloader_that_never_comes_up_is_reported(keys, release, tmp_path, updaters,
                                                      monkeypatch):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    monkeypatch.setattr(pre_secure, "BOOTLOADER_UP_S", 0.0)
    monkeypatch.setattr(pre_secure, "POWER_CYCLE_TIMEOUT_S", 0.0)
    monkeypatch.setattr(pre_secure, "dfu_bootloader_version", lambda timeout_s: None)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    assert "console: the release's bootloader (1.1.0-rc.3) did not come up" in out
    assert fakes.order == [LEGACY]


def test_the_plan_names_the_route_and_writes_nothing(keys, release, tmp_path, updaters):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    code, out = _run(release, hv, tx, tmp_path, plan_only=True)
    assert code == 0
    assert ("console: 1.2.5 runs on the legacy bootloader: the legacy RAM updater, then the "
            "release's bootloader updater, then the application") in out
    assert "transmitter master: 2.0.7 runs from before the secure bootloader" in out
    assert fakes.order == [] and hv.log == []


def test_the_table_shows_each_route(keys, release):
    rows = {r.key: r for r in tbl.plan_rows(_plan(release, *_legacy_unit(keys, release)))}
    assert rows["console"].status is Status.REPLACES_BOOTLOADER
    assert rows["console"].note == tbl.MAY_POWER_CYCLE
    assert rows["transmitter master"].status is Status.ERASES_CHIP
    assert rows["transmitter master"].status_text == "Update (erases the chip, keeps settings)"


def test_a_console_left_on_an_old_bootloader_is_refused(keys, release, tmp_path, updaters):
    hv, tx = _stuck_console(keys, release)
    fakes = updaters(release, hv, tx)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 2
    assert ("console runs 1.3.0 on bootloader 1.0.2, which refuses the release's bootloader "
            "updater (signed 1.2.31, below the application)") in out
    assert "REFUSED: nothing will be written." in out
    assert fakes.order == [] and hv.log == [] and tx.log == []
    rows = tbl.plan_rows(_plan(release, hv, tx))
    assert {r.key: r for r in rows}["console"].status is Status.REFUSED
    assert "SWD" in tbl.refusals(rows)


def test_a_known_bootloader_the_release_can_replace_is_left_to_the_sdk(keys, release):
    hv, tx = unit(keys, release, commit=OLD_COMMIT, modules=1, hv_body=b"hv-rc7",
                  hv_version="1.2.7")
    hv.bootloader = "1.0.2"     # the updater (1.2.31) is signed above 1.2.7
    assert pre_secure.targets(_plan(release, hv, tx)) == []


def test_a_bootloader_with_a_preset_page_is_kept_not_refused(keys, release):
    hv, tx = unit(keys, release, modules=1)
    hv.bootloader = "1.1.0-rc.2"    # older than the release's, but not one the SDK must replace
    assert pre_secure.targets(_plan(release, hv, tx)) == []


def test_a_legacy_slave_is_refused_before_anything_is_written(keys, release, tmp_path,
                                                              updaters):
    hv, tx = _legacy_unit(keys, release, modules=2)
    fakes = updaters(release, hv, tx)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 2
    assert "transmitter module 1 runs 2.0.7, from before the secure bootloader" in out
    assert fakes.order == [] and hv.log == [] and tx.log == []
    rows = {r.key: r for r in tbl.plan_rows(_plan(release, hv, tx))}
    assert rows["transmitter module 1"].status is Status.REFUSED
    assert rows["console"].status is Status.REPLACES_BOOTLOADER


def test_an_unreadable_configuration_stops_before_the_chip_erase(keys, release, tmp_path,
                                                                 updaters):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    reads = []

    def read_config(module=0):
        reads.append(module)
        if len(reads) > 1:     # the plan's read passes, the one before the erase fails
            raise OSError("timed out")
        return type("C", (), {"json_data": {}, "to_wire_bytes": lambda self: b""})()

    tx.read_config = read_config
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    assert ("transmitter master: its user configuration could not be read (timed out); "
            "nothing was written") in out
    assert fakes.order == [LEGACY, CONSOLE_APP]     # the console went first
    assert tx.legacy == {0: "2.0.7"}


def test_a_configuration_not_written_back_is_reported_with_its_saved_copy(
        keys, release, tmp_path, updaters):
    hv, tx = _legacy_unit(keys, release)
    updaters(release, hv, tx)

    def refuse(config, module=0):
        raise OSError("device error")

    tx.write_config = refuse
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    saved = list((tmp_path / "backup").glob("user-config-transmitter-master-*.json"))
    assert ("transmitter master: the user configuration could not be written back "
            f"(device error); it is saved in {saved[0]}") in out
    assert f"transmitter master: user configuration saved in {saved[0]}" in out
    assert json.loads(saved[0].read_text()) == {"sn": "bench-0"}


def test_a_production_image_without_the_release_application_is_refused(
        keys, release, tmp_path, updaters):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    app = release.apps["transmitter"].path
    app.with_name(app.name.replace("-signed", "-production")).write_bytes(b"\xb0" * 512)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    assert "does not carry the release's transmitter application" in out
    assert fakes.order == []


def test_a_production_image_with_the_application_off_its_slot_is_refused(
        keys, release, tmp_path, updaters):
    from release_fakes import BOOTLOADER_REGION

    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    app = release.apps["transmitter"].path
    image = app.with_name(app.name.replace("-signed", "-production"))
    image.write_bytes(BOOTLOADER_REGION + bytes([0xFF]) * 2048 + app.read_bytes())  # 2 KiB late
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    assert "does not carry the release's transmitter application (no 'SFU1'" in out
    assert fakes.order == [] and hv.log == []


def test_a_legacy_updater_that_is_not_the_recorded_file_is_refused(keys, release, tmp_path,
                                                                    updaters, monkeypatch):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)
    monkeypatch.setattr(pre_secure, "LEGACY_UPDATER_SHA256", "0" * 64)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    assert "openlifu-console-legacy-updater.bin is not the recorded file (SHA-256)" in out
    assert fakes.order == []


def test_the_bundled_legacy_updater_is_the_recorded_file():
    assert pre_secure.legacy_updater().stat().st_size == 65536


def test_a_failed_sdk_step_is_reported_with_the_boards_name(keys, release, tmp_path, updaters,
                                                            monkeypatch):
    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)

    def refused(self, **_):
        raise RuntimeError("Expected the legacy bootloader DFU, found 'secure-bl'.")

    monkeypatch.setattr(fakes.Console, "update", refused)
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    assert ("UPDATE FAILED: console: replacing the legacy bootloader failed: Expected the "
            "legacy bootloader DFU, found 'secure-bl'.") in out
    assert fakes.order == []


def test_a_device_error_after_the_firmware_is_reported_not_raised(keys, release, tmp_path,
                                                                 updaters):
    from openlifu_sdk.io.exceptions import LIFUCommunicationError

    hv, tx = _legacy_unit(keys, release)
    fakes = updaters(release, hv, tx)

    def timed_out(package):
        raise LIFUCommunicationError("HV: write_presets timed out")

    hv.write_presets = timed_out
    code, out = _run(release, hv, tx, tmp_path)
    assert code == 1
    assert "UPDATE FAILED: " in out and "write_presets timed out" in out
    assert fakes.order == [LEGACY, CONSOLE_APP, MASTER_ROM]

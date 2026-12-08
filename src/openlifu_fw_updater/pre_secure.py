# SPDX-License-Identifier: Apache-2.0
"""Research boards from before the secure bootloader, which the SDK's
release update cannot take: they are moved to the release's bootloader
first, then the normal release update runs (presets, read-back).

``ReleaseUpdate`` gives ``LIFUFirmwareUpdate`` only the release's bootloader
updater, but these boards need the legacy RAM updater (no release carries
it) or a production image. Two routes:

- **Console on the legacy bootloader** (application 1.2.3 - 1.2.5). Its
  application ignores the STM32 ROM DFU switch (bench, 2026-12-07: it
  reboots into its legacy bootloader's DFU), so the bootloader is replaced
  from that DFU:

  1. the legacy RAM updater bundled here (``firmware/``, PROVENANCE.md)
     replaces the legacy bootloader with the secure bootloader 1.0.2, and
     the release's **bootloader updater** is written as its first image;
  2. 1.0.2 launches the bootloader updater, which installs the release's
     bootloader and waits in its DFU (if 1.0.2 waits in DFU instead, the
     operator is asked to power-cycle the unit);
  3. the release's application is written there.

  Writing the release's application in step 1 instead would leave the
  console stuck: 1.0.2 refuses any image signed below the installed
  application (anti-rollback), and the release's bootloader updater is
  signed below its application.

- **STM32 ROM DFU** (console with no bootloader, 1.1.0 - 1.2.2; transmitter
  master 2.0.2 - 2.0.7): the release's production image (its bootloader and
  application) through the ROM loader, which erases the chip. The user
  configuration is read first, saved to a file named in the report, and
  written back once the application answers. Applications from 1.3.0 /
  2.1.0 on refuse the ROM loader request (it takes unsigned images), so this
  route is for these versions only.

Refused before anything is written:

- a legacy transmitter module behind the master (its I2C route needs the
  legacy DFU stub, which no release carries);
- a board on a 1.0.x bootloader whose application is signed above the
  release's bootloader updater (the SDK keeps that bootloader; on the console
  it has no preset page). No USB route is left: a bootloader updater signed
  at or above the application, or SWD recovery (docs/RECOVERY.md).
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

#: The console answers the user-configuration command from this version.
CONSOLE_CONFIG_FROM = (1, 2, 7)
#: How long an application may take to answer after its update, and how
#: often it is asked (the SDK's release update waits the same).
APP_RETURN_TIMEOUT_S = 120.0
APP_POLL_S = 3.0
#: How long the transmitter may take to answer after the console's update
#: before the console's 12 V rail is turned on again.
TRANSMITTER_BACK_S = 15.0
#: How long the release's bootloader may take to come up in DFU after the
#: bootloader updater was written, before the operator is asked to
#: power-cycle the unit, and how long the operator then has.
BOOTLOADER_UP_S = 60.0
POWER_CYCLE_TIMEOUT_S = 600.0
#: Starts the report line that asks the operator to power-cycle the unit.
POWER_CYCLE = "Turn the unit off and on again now"
#: The console's legacy RAM updater and its SHA-256 (firmware/PROVENANCE.md).
LEGACY_UPDATER = Path(__file__).parent / "firmware" / "openlifu-console-legacy-updater.bin"
LEGACY_UPDATER_SHA256 = "dd9b5c96e1599c26fb91afb57cf93b8d9d44142e86c582f09c918a5f3c2159c3"

#: Target routes.
LEGACY_CONSOLE = "legacy-console"
ROM = "rom"
REFUSE = "refuse"


class PreSecureError(RuntimeError):
    """A board could not be moved to the release's bootloader, or did not
    end with its application and configuration back."""


@dataclass(frozen=True)
class Target:
    """A board the SDK's release update cannot take, how it is taken, and why."""

    board: Any          # openlifu_sdk.io.LIFUReleaseUpdate.Board
    route: str          # LEGACY_CONSOLE, ROM or REFUSE
    reason: str


def _version(text: str | None) -> tuple[int, int, int] | None:
    from openlifu_fw_updater.rows import parse_version

    return parse_version(text)


def _dfu_kind(board: Any) -> str | None:
    """The DFU environment *board*'s application boots from (the SDK's
    ``DFU_KIND_*``), or None for a version it cannot place."""
    from openlifu_sdk.io.LIFUDFU import (
        infer_console_bootloader_from_app_version,
        infer_transmitter_bootloader_from_app_version,
    )

    infer = (infer_console_bootloader_from_app_version if board.board == "console"
             else infer_transmitter_bootloader_from_app_version)
    try:
        return infer(board.version)
    except Exception:  # noqa: BLE001 - an unparseable version is left to the SDK's plan
        return None


def _bootloader_kept(board: Any, bundle: Any) -> bool:
    """True if *board* reports a bootloader the SDK must replace (1.0.x: on
    the console, no preset page) and the release's bootloader updater is
    signed below its application, so that bootloader would be kept. A newer
    bootloader that is merely older than the release's is kept and works."""
    from openlifu_sdk.io.LIFUFirmwareUpdate import bootloader_needs_migration
    from openlifu_sdk.io.LIFUReleaseUpdate import is_release_bootloader, updater_runs_on

    return (is_release_bootloader(board.bootloader)
            and bootloader_needs_migration(board.bootloader)
            and not updater_runs_on(board, bundle.updaters[board.board]))


def _target(step: Any, bundle: Any) -> Target | None:
    from openlifu_sdk.io.LIFUDFU import DFU_KIND_LEGACY, DFU_KIND_NONE

    board = step.board
    kind = _dfu_kind(board)
    if step.action == "firmware" and kind in (DFU_KIND_LEGACY, DFU_KIND_NONE):
        if board.board == "transmitter" and board.module > 0:
            return Target(board, REFUSE, f"{board.name} runs {board.version}, from before the "
                          "secure bootloader: a transmitter module behind the master needs the "
                          "legacy DFU stub, which this release does not carry. Update it on the "
                          "bench (SWD).")
        if board.board == "console" and kind == DFU_KIND_LEGACY:
            return Target(board, LEGACY_CONSOLE, f"{board.version} runs on the legacy "
                          "bootloader: the legacy RAM updater, then the release's bootloader "
                          "updater, then the application")
        return Target(board, ROM, f"{board.version} runs from before the secure bootloader: "
                      "the production image through ROM DFU, the user configuration kept")
    if board.domain == "research" and _bootloader_kept(board, bundle):
        return Target(board, REFUSE, f"{board.name} runs {board.version} on bootloader "
                      f"{board.bootloader}, which refuses the release's bootloader updater "
                      f"(signed {bundle.updaters[board.board].version}, below the application) "
                      "and cannot be replaced over USB. Recover it over SWD "
                      "(docs/RECOVERY.md).")
    return None


def targets(plan: Any) -> list[Target]:
    """The boards of *plan* (an SDK ``ReleasePlan``) the SDK's release update
    cannot take. Console first, then the transmitter modules."""
    if plan.bundle.domain != "research":
        return []       # a clinical release refuses these boards itself
    found = [t for step in plan.firmware
             if step.board is not None and step.action in ("firmware", "none")
             for t in [_target(step, plan.bundle)] if t is not None]
    return sorted(found, key=lambda t: (t.board.board != "console", t.board.module))


def refusal(found: list[Target]) -> str | None:
    """Why the update cannot run, one line per refused board, or None."""
    refused = [t.reason for t in found if t.route == REFUSE]
    return "\n".join(refused) if refused else None


def production_image(bundle: Any, board: str) -> Path:
    """The release's production image for *board*: next to the signed
    application in the release's firmware folder (its sum checked when the
    release was loaded), with exactly that application in the board's slot
    (the SDK's ``split_*_flash_image``, which the ROM route also uses).

    Raises:
        PreSecureError: The release has no production image, or its slot does
            not hold the release's application.
    """
    from openlifu_sdk.io.LIFUDFU import split_console_flash_image, split_transmitter_flash_image

    app = bundle.apps[board].path
    image = app.with_name(app.name.replace("-signed.bin", "-production.bin"))
    if image == app or not image.is_file():
        raise PreSecureError(f"the release has no {board} production image ({image.name})")
    split = split_console_flash_image if board == "console" else split_transmitter_flash_image
    try:
        _, slot = split(image.read_bytes())
    except ValueError as e:
        raise PreSecureError(f"{image.name} does not carry the release's {board} application "
                             f"({e})") from e
    if slot != app.read_bytes():
        raise PreSecureError(f"{image.name} does not carry the release's {board} application")
    return image


def legacy_updater() -> Path:
    """The bundled legacy RAM updater, its SHA-256 checked.

    Raises:
        PreSecureError: It is missing or is not the recorded file.
    """
    if not LEGACY_UPDATER.is_file():
        raise PreSecureError(f"this updater build carries no {LEGACY_UPDATER.name}")
    if hashlib.sha256(LEGACY_UPDATER.read_bytes()).hexdigest() != LEGACY_UPDATER_SHA256:
        raise PreSecureError(f"{LEGACY_UPDATER.name} is not the recorded file (SHA-256)")
    return LEGACY_UPDATER


def dfu_bootloader_version(timeout_s: float) -> str | None:
    """The console bootloader's version from its USB DFU, or None if no DFU
    device answers within *timeout_s*."""
    from openlifu_sdk.io.LIFUDFU import LIFUDFUManager

    try:
        return LIFUDFUManager().get_console_bootloader_version(timeout_s=timeout_s)
    except Exception:  # noqa: BLE001 - not (yet) in DFU
        return None


def _wait_release_bootloader(bundle: Any, report: Callable[[str], None]) -> str:
    """Wait for the release's console bootloader in DFU, asking the operator
    to power-cycle the unit if it does not come up on its own."""
    from openlifu_sdk.io.LIFUFirmwareUpdate import bootloader_needs_migration

    target = bundle.bootloaders.get("console")

    def wait(timeout_s: float) -> str | None:
        deadline = time.monotonic() + timeout_s
        while True:
            version = dfu_bootloader_version(min(10.0, timeout_s))
            if version and not bootloader_needs_migration(version, target):
                return version
            if time.monotonic() >= deadline:
                return None
            time.sleep(APP_POLL_S)

    version = wait(BOOTLOADER_UP_S)
    if version is None:
        report(f"{POWER_CYCLE}: the console's bootloader waits in DFU. Waiting up to "
               f"{POWER_CYCLE_TIMEOUT_S / 60:.0f} min for the console")
        version = wait(POWER_CYCLE_TIMEOUT_S)
    if version is None:
        raise PreSecureError(f"console: the release's bootloader ({target}) did not come up "
                             "after the bootloader updater was written; power-cycle the unit "
                             "and run the update again")
    return version


def _legacy_console(bundle: Any, hv: Any, report: Callable[[str], None],
                    progress_callback: Callable | None) -> None:
    from openlifu_sdk.io.LIFUFirmwareUpdate import LIFUFirmwareUpdate

    updater_bin, bl_updater = legacy_updater(), bundle.updaters["console"]
    report("console: replacing the legacy bootloader (legacy RAM updater, then the release's "
           f"bootloader updater {bl_updater.version})")
    try:
        LIFUFirmwareUpdate(hv=hv).update(signed_app=str(bl_updater.path),
                                         updater_bin=str(updater_bin),
                                         progress_callback=progress_callback)
    except Exception as e:  # noqa: BLE001 - the SDK's reason, with the board's name
        raise PreSecureError(f"console: replacing the legacy bootloader failed: {e}") from e
    version = _wait_release_bootloader(bundle, report)
    report(f"console: bootloader {version} in DFU; writing the release's application")
    try:
        # Without the HV controller: the SDK finds the console in DFU.
        result = LIFUFirmwareUpdate(hv=None).update(
            signed_app=str(bundle.apps["console"].path), bl_updater=str(bl_updater.path),
            bl_target=bundle.bootloaders.get("console"), progress_callback=progress_callback)
    except Exception as e:  # noqa: BLE001 - the SDK's reason, with the board's name
        raise PreSecureError(f"console: writing the application failed: {e}") from e
    report(f"console: {result.summary}")


def _rom(bundle: Any, board: Any, device: Any, hv: Any, tx: Any, image: Path,
         report: Callable[[str], None], progress_callback: Callable | None) -> None:
    from openlifu_sdk.io.LIFUFirmwareUpdate import (
        LIFUFirmwareUpdate,
        LIFUTransmitterFirmwareUpdate,
    )

    report(f"{board.name}: writing the production image (bootloader + application) through "
           "ROM DFU")
    updater = (LIFUFirmwareUpdate(hv=hv) if board.board == "console"
               else LIFUTransmitterFirmwareUpdate(tx=tx))
    try:
        # The SDK picks the ROM route for these versions from the application's.
        result = updater.update(production_image=str(image),
                                signed_app=str(bundle.apps[board.board].path),
                                progress_callback=progress_callback)
    except Exception as e:  # noqa: BLE001 - the SDK's reason, with the board's name
        raise PreSecureError(f"{board.name}: writing the production image failed: {e}") from e
    report(f"{board.name}: {result.summary}")


def _answers(device: Any, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            connected = device.is_connected() or device.connect()
            if connected and _version(str(device.get_version())) not in (None, (0, 0, 0)):
                return True
        except Exception:  # noqa: BLE001 - keep asking until the deadline
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(APP_POLL_S)


def _wait_app(device: Any, name: str) -> None:
    if not _answers(device, APP_RETURN_TIMEOUT_S):
        raise PreSecureError(f"{name}: the application did not answer within "
                             f"{APP_RETURN_TIMEOUT_S:.0f} s after its update")


def _has_config(board: Any) -> bool:
    if board.board == "transmitter":
        return True
    version = _version(board.version)
    return version is not None and version >= CONSOLE_CONFIG_FROM


def _save_config(device: Any, board: Any, backup_dir: Path) -> tuple[Any, Path] | None:
    """Read *board*'s user configuration and write it to *backup_dir*; the
    configuration and the file, or None for a console without the command. A
    failed read stops the update: the chip erase would lose a configuration
    nobody saved."""
    if not _has_config(board):
        return None
    try:
        config = device.read_config(module=board.module)
    except Exception as e:  # noqa: BLE001 - reported with the board's name
        raise PreSecureError(f"{board.name}: its user configuration could not be read ({e}); "
                             "nothing was written") from e
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / (f"user-config-{board.name.replace(' ', '-')}-"
                         f"{datetime.now():%Y%m%d_%H%M%S}.json")
    path.write_text(json.dumps(config.json_data, indent=2) + "\n", encoding="utf-8")
    return config, path


def _restore_config(device: Any, board: Any, config: Any, saved: Path) -> None:
    from openlifu_sdk.io.LIFUUserConfig import LifuUserConfig

    try:
        device.write_config(LifuUserConfig(json_data=config.json_data), module=board.module)
        back = device.read_config(module=board.module)
    except Exception as e:  # noqa: BLE001 - reported with the board's name
        raise PreSecureError(f"{board.name}: the user configuration could not be written back "
                             f"({e}); it is saved in {saved}") from e
    if back.json_data != config.json_data:
        raise PreSecureError(f"{board.name}: the user configuration read back differs from "
                             f"the one saved in {saved}")


def run(bundle: Any, hv: Any, tx: Any, found: list[Target], *, backup_dir: Path,
        report: Callable[[str], None], progress_callback: Callable | None = None) -> None:
    """Move each target to the release's bootloader and application, keeping
    its user configuration. Every image is checked before the first write.

    Raises:
        PreSecureError: A target is refused, an image is missing, a
            configuration could not be read or written back, or a bootloader
            or application did not come back.
    """
    why = refusal(found)
    if why:
        raise PreSecureError(f"{why}\nNothing was written.")
    images = {t.board.board: production_image(bundle, t.board.board)
              for t in found if t.route == ROM}
    if any(t.route == LEGACY_CONSOLE for t in found):
        legacy_updater()
    for target in found:
        board = target.board
        console = board.board == "console"
        device = hv if console else tx
        saved = _save_config(device, board, backup_dir)
        report(f"{board.name}: user configuration "
               + (f"saved in {saved[1]}" if saved else f"not supported by {board.version}"))
        if target.route == LEGACY_CONSOLE:
            _legacy_console(bundle, hv, report, progress_callback)
        else:
            _rom(bundle, board, device, hv, tx, images[board.board], report, progress_callback)
        _wait_app(device, board.name)
        report(f"{board.name}: application answering ({device.get_version()})")
        if console and not _answers(tx, TRANSMITTER_BACK_S):
            report("transmitter: no answer after the console update; turning on 12 V")
            hv.turn_12v_on()
            _wait_app(tx, "transmitter")
        if saved:
            _restore_config(device, board, *saved)
            report(f"{board.name}: user configuration written back")


def take(update: Any, plan: Any, *, backup_dir: Path, report: Callable[[str], None],
         progress_callback: Callable | None = None) -> Any:
    """Before ``update.run(plan)`` (an SDK ``ReleaseUpdate`` and its plan):
    move the boards it cannot take (:func:`targets`) to the release's
    bootloader, then return the unit's plan read again.

    Raises:
        PreSecureError: As :func:`run`, or a board still needs this afterwards.
    """
    found = targets(plan)
    if not found:
        return plan
    run(update.bundle, update.hv, update.tx, found, backup_dir=backup_dir, report=report,
        progress_callback=progress_callback)
    plan = update.plan()
    if targets(plan):
        raise PreSecureError("after its bootloader was replaced the unit still needs it; "
                             "nothing more was written")
    return plan

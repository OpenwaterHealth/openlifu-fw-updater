# SPDX-License-Identifier: Apache-2.0
"""``openlifu-fw-updater``: take the connected unit to a release.

Without arguments it installs the release embedded in this build. With
``--firmware`` (and ``--presets``) it installs those files instead: a
diathermy release's ``firmware-<tag>.zip`` and ``<context>-presets-<tag>.zip``,
zipped or unpacked. ``--plan`` shows what would change and writes nothing.
"""

from __future__ import annotations

import argparse
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path

from openlifu_fw_updater import pre_secure
from openlifu_fw_updater.release import (
    ReleaseFiles,
    check_domain,
    embedded_release_dir,
    find_release,
)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="openlifu-fw-updater",
        description="Take the connected Open-LIFU unit to a release: the console and "
                    "transmitter firmware, then the presets, then a read-back.")
    parser.add_argument("--firmware", type=Path,
                        help="firmware-<tag>.zip (or its folder) instead of the embedded release")
    parser.add_argument("--presets", type=Path,
                        help="<context>-presets-<tag>.zip (or its folder); needs --firmware")
    parser.add_argument("--plan", action="store_true",
                        help="read the unit, show what would change, write nothing")
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask before writing")
    parser.add_argument("--log-level", default="WARNING",
                        choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    args = parser.parse_args(argv)
    if args.presets and not args.firmware:
        parser.error("--presets needs --firmware")
    return args


def release_files(args: argparse.Namespace) -> ReleaseFiles:
    if args.firmware:
        return ReleaseFiles(tag="(from the command line)", firmware=args.firmware,
                            presets=args.presets)
    return find_release(embedded_release_dir())


def _confirm(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def run(bundle, *, plan_only: bool, yes: bool, hv=None, tx=None,
        out: Callable[[str], None] = print, confirm: Callable[[str], bool] = _confirm,
        backup_dir: Path | None = None) -> int:
    """The SDK's command-line flow (``LIFUReleaseUpdate.run_cli``), with the
    boards the SDK cannot take written with the release's full image first
    (see :mod:`openlifu_fw_updater.pre_secure`)."""
    from openlifu_sdk.io.exceptions import LIFUError
    from openlifu_sdk.io.LIFUReleaseUpdate import ReleaseError, ReleaseUpdate, connect

    for line in bundle.describe():
        out(line)
    if hv is None or tx is None:
        hv, tx = connect()
    update = ReleaseUpdate(bundle, hv, tx, report=out)
    plan = update.plan()
    found = pre_secure.targets(plan)
    out("Plan:")
    for line in plan.describe():
        out(f"  {line}")
    for target in found:
        if target.route != pre_secure.REFUSE:
            out(f"  {target.board.name}: {target.reason}")
    why = pre_secure.refusal(found)
    if plan.refusals or why:
        if why:
            out(f"  {why}")
        out("REFUSED: nothing will be written.")
        return 2
    if not plan.work and not found:
        out("The unit already runs this release.")
        return 0
    if plan_only:
        return 0
    steps = len(plan.work) + len(found)
    if not yes and not confirm(f"Apply {steps} step(s)?"):
        out("Aborted.")
        return 1
    try:
        plan = pre_secure.take(update, plan, report=out,
                               backup_dir=backup_dir or Path(tempfile.gettempdir()))
        result = update.run(plan)
    except (ReleaseError, pre_secure.PreSecureError, LIFUError) as e:
        out(f"UPDATE FAILED: {e}")
        return 1
    out("Read-back:")
    for line in result.lines:
        out(f"  {line}")
    out("ALL OK" if result.ok else "READ-BACK MISMATCH")
    return 0 if result.ok else 1


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    logging.basicConfig(level=args.log_level, format="%(levelname)s %(name)s: %(message)s")
    # Imported here so --help works without the SDK's hardware stack.
    from openlifu_sdk.io.LIFUReleaseUpdate import ReleaseBundle, ReleaseError

    try:
        files = release_files(args)
        bundle = ReleaseBundle.load(files.firmware, files.presets)
        check_domain(files, bundle.domain)
        print(f"Release {files.tag} ({bundle.domain})")
        return run(bundle, plan_only=args.plan, yes=args.yes)
    except (FileNotFoundError, ReleaseError, ValueError) as e:
        print(f"ERROR: {e}")
        return 2

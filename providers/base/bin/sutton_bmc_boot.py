#!/usr/bin/env python3
"""Compare local IPMI snapshots across a Checkbox reboot."""

import argparse
import json
import os
import subprocess
from contextlib import suppress
from pathlib import Path
from uuid import UUID

BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
IDENTITY = ("Device ID", "Manufacturer ID", "Product ID", "Firmware Revision")
IPMI_DRIVER = ("--driver-type=OPENIPMI", "--driver-device=/dev/ipmi0")


def attributes(info: str) -> "dict[str, str]":
    """Read single-valued FreeIPMI fields, preserving colons in values."""
    return {
        key.strip(): value.strip()
        for line in info.splitlines()
        for key, separator, value in [line.partition(":")]
        if separator
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument(
        "scenario", choices=("ipmi-cold-boot", "ipmi-reboot")
    )
    _ = parser.add_argument("phase", choices=("before", "after"))
    return parser.parse_args()


def read_snapshot() -> "dict[str, str]":
    info = attributes(
        subprocess.check_output(
            ["bmc-info", *IPMI_DRIVER], timeout=60, universal_newlines=True
        )
    )
    snapshot: "dict[str, str]" = {}
    for key in IDENTITY:
        value = info.get(key, "")
        if value.lower() in ("", "unknown", "n/a"):
            raise ValueError(f"Expected bmc-info {key}, got {value!r}")
        snapshot[key] = value
    chassis = attributes(
        subprocess.check_output(
            ["ipmi-chassis", *IPMI_DRIVER, "--get-status"],
            timeout=60,
            universal_newlines=True,
        )
    )
    power = chassis.get("System Power", "").lower()
    if power != "on":
        raise ValueError(f"Expected System Power 'on', got {power!r}")
    snapshot["System Power"] = power
    snapshot["boot ID"] = str(UUID(BOOT_ID.read_text().strip()))
    return snapshot


def compare_snapshots(
    before: "dict[str, str]", after: "dict[str, str]"
) -> None:
    if before.keys() != after.keys():
        raise ValueError("Invalid or incomplete pre-boot snapshot")
    if str(UUID(str(before["boot ID"]))) == after["boot ID"]:
        raise ValueError("Expected a new boot ID, but it did not change")
    for field in (*IDENTITY, "System Power"):
        if before[field] != after[field]:
            raise ValueError(f"{field} differs between the private snapshots")


def main() -> None:
    args = parse_args()
    scenario: str = args.scenario
    phase: str = args.phase
    share = os.environ.get("PLAINBOX_SESSION_SHARE")
    if not share:
        raise SystemExit("PLAINBOX_SESSION_SHARE is required")
    before = Path(share) / f"{scenario}-before.json"
    after = Path(share) / f"{scenario}-after.json"
    try:
        with suppress(FileNotFoundError):
            after.unlink()
        if phase == "before":
            with suppress(FileNotFoundError):
                before.unlink()
        snapshot = read_snapshot()
        target = before if phase == "before" else after
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(snapshot, stream, indent=2)
        print(f"Saved private snapshot: {target}")
        if phase == "after":
            fd = os.open(before, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, encoding="utf-8") as stream:
                previous: object = json.load(stream)
            if not isinstance(previous, dict):
                raise ValueError(f"Expected a JSON object in {before.name}")
            compare_snapshots(previous, snapshot)
            print("New boot ID and matching BMC identity, firmware and power.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"{scenario} {phase}: {exc}") from exc


if __name__ == "__main__":
    main()

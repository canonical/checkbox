#!/usr/bin/env python3
"""Capture and compare local BMC state across RTC or normal reboots."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path


DEVICE = "/dev/ipmi0"
IDENTITY_FIELDS = (
    "Device ID",
    "Manufacturer ID",
    "Product ID",
    "Firmware Revision",
)
CASES = ("ipmi-cold-boot", "ipmi-reboot")


class SnapshotError(Exception):
    """The pre/post-boot BMC comparison cannot be completed."""


def save(path, data):
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            name = stream.name
            os.fchmod(stream.fileno(), 0o600)
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def print_snapshot(snapshot, previous=None):
    if previous is None:
        print("Local IPMI before reboot:")
        print(f"  Host boot ID: {snapshot['boot_id']}")
    else:
        print("Local IPMI before -> after reboot:")
        print(
            f"  Host boot ID: {previous['boot_id']} -> "
            f"{snapshot['boot_id']}"
        )
    for field in IDENTITY_FIELDS:
        value = snapshot["identity"][field]
        if previous is not None:
            value = f"{previous['identity'][field]} -> {value}"
        print(f"  {field}: {value}")
    if "system_power" in snapshot:
        power = snapshot["system_power"]
        if previous is not None:
            power = f"{previous['system_power']} -> {power}"
        print(f"  Chassis power: {power}")


def capture(
    phase,
    share,
    boot_id_path=Path("/proc/sys/kernel/random/boot_id"),
    case="ipmi-cold-boot",
):
    if case not in CASES:
        raise SnapshotError("Expected ipmi-cold-boot or ipmi-reboot")
    if phase not in ("before", "after"):
        raise SnapshotError("Expected before or after phase")
    before_path = share / f"{case}-before.json"
    after_path = share / f"{case}-after.json"
    if phase == "before":
        for path in (before_path, after_path):
            if path.exists():
                path.unlink()
    else:
        if not before_path.is_file():
            raise SnapshotError(f"No {case} pre-boot snapshot in this session")
        try:
            before = json.loads(before_path.read_text(encoding="utf-8"))
            if not isinstance(before, dict) or not all(
                key in before for key in ("boot_id", "identity", "generation")
            ):
                raise ValueError("Incomplete snapshot")
        except ValueError as exc:
            raise SnapshotError(f"Invalid {case} pre-boot snapshot") from exc
        if after_path.exists():
            raise SnapshotError(f"{case} baseline already compared")

    if not stat.S_ISCHR(os.stat(DEVICE).st_mode):
        raise SnapshotError(f"{DEVICE} is not a character device")
    boot_id = boot_id_path.read_text(encoding="ascii").strip()
    if not boot_id:
        raise SnapshotError("No host boot ID available")
    output = subprocess.run(
        [
            "bmc-info",
            "--driver-type=OPENIPMI",
            f"--driver-device={DEVICE}",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    ).stdout
    fields = {
        key.strip(): value.strip()
        for line in output.splitlines()
        if ":" in line
        for key, value in [line.split(":", 1)]
    }
    identity = {key: fields.get(key, "").strip() for key in IDENTITY_FIELDS}
    if not all(identity.values()):
        raise SnapshotError("bmc-info did not report complete BMC identity")
    snapshot = {
        "boot_id": boot_id,
        "bmc_info": output,
        "identity": identity,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    if case == "ipmi-reboot":
        snapshot["chassis_status"] = subprocess.run(
            [
                "ipmi-chassis",
                "--driver-type=OPENIPMI",
                f"--driver-device={DEVICE}",
                "--get-status",
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        ).stdout
        if not snapshot["chassis_status"].strip():
            raise SnapshotError("ipmi-chassis returned no chassis status")
        status = {
            key.strip().lower(): value.strip().lower()
            for line in snapshot["chassis_status"].splitlines()
            if ":" in line
            for key, value in [line.split(":", 1)]
        }
        snapshot["system_power"] = status.get("system power")
        if snapshot["system_power"] != "on":
            raise SnapshotError("ipmi-chassis did not report system power on")
    if phase == "before":
        snapshot["generation"] = uuid.uuid4().hex
        save(before_path, snapshot)
        print_snapshot(snapshot)
        print(f"Pre-boot snapshot saved: {before_path}")
    else:
        print_snapshot(snapshot, before)
        if boot_id == before["boot_id"]:
            raise SnapshotError("Boot ID did not change")
        if identity != before["identity"]:
            raise SnapshotError("BMC identity changed after reboot")
        if case == "ipmi-reboot" and snapshot["system_power"] != before.get(
            "system_power"
        ):
            raise SnapshotError("Chassis power status changed after reboot")
        snapshot["generation"] = before["generation"]
        save(after_path, snapshot)
        print(f"Post-boot snapshot saved: {after_path}")
        print("Boot ID changed; local BMC identity and firmware match")


def main():
    if (
        len(sys.argv) != 3
        or sys.argv[1] not in CASES
        or sys.argv[2] not in ("before", "after")
    ):
        print(
            "Usage: sutton_bmc_boot.py "
            "ipmi-cold-boot|ipmi-reboot before|after",
            file=sys.stderr,
        )
        return 2
    share = os.environ.get("PLAINBOX_SESSION_SHARE")
    if not share:
        print("PLAINBOX_SESSION_SHARE is not set", file=sys.stderr)
        return 2
    try:
        capture(sys.argv[2], Path(share), case=sys.argv[1])
    except (
        SnapshotError,
        OSError,
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
    ) as exc:
        print(
            f"{sys.argv[1]} {sys.argv[2]} check failed: {exc}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

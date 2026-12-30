#!/usr/bin/env python3
"""Display local drives and NVMe controllers for BMC Storage comparison."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple, Sequence, cast

from checkbox_support.parsers.sysfs_usb import read_entry

SYSFS = Path("/sys")


class BlockDevice(NamedTuple):
    kname: str
    kind: str
    transport: str
    serial: str
    vendor: str
    model: str
    media: str
    state: str


class Drive(NamedTuple):
    Name: str
    SerialNumber: str
    Manufacturer: str
    Location: str
    Protocol: str
    Model: str
    Revision: str
    EncryptionStatus: str
    MediaType: str
    State: str


class Controller(NamedTuple):
    MemberId: str
    SerialNumber: str
    Model: str
    FirmwareVersion: str
    SpeedGbps: str
    State: str


def table(headings: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """Align inventory columns and keep each record on one line."""
    data = [tuple(" ".join(cell.splitlines()) for cell in row) for row in rows]
    widths = [max(map(len, column)) for column in zip(headings, *data)]
    for row in (headings, *data):
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip())


def attribute(path: Path, key: str, default: str = "NA") -> str:
    try:
        return read_entry(str(path), key).strip() or default
    except FileNotFoundError:
        return default


def nvme_version(name: str) -> str:
    device = "/dev/" + name
    if not os.access(device, os.R_OK):
        print("Warning: cannot read NVMe version: " + device, file=sys.stderr)
        return "NA"
    try:
        result = subprocess.check_output(
            ["nvme", "id-ctrl", device, "-o", "json"],
            timeout=10,
            universal_newlines=True,
        )
        data: object = json.loads(result)
        if not isinstance(data, dict) or "ver" not in data:
            raise ValueError(f"expected an object with ver, got {data!r}")
        version: object = data["ver"]
        if type(version) is not int or not 0 <= version <= 0xFFFFFFFF:
            raise ValueError(f"expected unsigned 32-bit ver, got {version!r}")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise SystemExit(f"Cannot read nvme id-ctrl {device}: {error}")
    # NVM Express Base Specification 1.4, Identify Controller bytes
    # 83:80 (VER) and Version register (VS): MJR[31:16], MNR[15:8].
    # Zero denotes an unreported version, not firmware revision 0.0.
    if not version:
        return "NA"
    return f"NVMe Spec v{version >> 16}.{(version >> 8) & 0xFF}"


def parse_block_device(row: object) -> BlockDevice:
    if not isinstance(row, dict):
        raise ValueError(f"expected a block device object, got {row!r}")
    disk = cast("dict[str, object]", row)

    def field(key: str, required: bool = False) -> str:
        value = disk[key]
        if isinstance(value, str) and value.strip():
            return value.strip()
        if not required and (value is None or isinstance(value, str)):
            return "NA"
        raise ValueError(f"expected text for {key}, got {value!r}")

    name = field("kname", required=True)
    if "/" in name or name in (".", "..") or "\0" in name:
        raise ValueError(f"expected a kernel device name, got {name!r}")
    kind = field("type", required=True)
    rota = disk["rota"]
    media = {"0": "SSD", "1": "HDD", "False": "SSD", "True": "HDD"}.get(
        str(rota)
    )
    if rota is not None and media is None:
        raise ValueError(f"expected a boolean or 0/1 for rota, got {rota!r}")
    return BlockDevice(
        name,
        kind,
        field("tran").upper(),
        field("serial"),
        field("vendor"),
        field("model"),
        "Optical" if kind == "rom" else media or "NA",
        field("state"),
    )


def read_block_devices() -> "list[BlockDevice]":
    columns = "KNAME,TYPE,TRAN,SERIAL,VENDOR,MODEL,ROTA,STATE"
    try:
        output = subprocess.check_output(
            ["lsblk", "--json", "--all", "--nodeps", "--output", columns],
            universal_newlines=True,
            timeout=30,
        )
        data: object = json.loads(output)
        if not isinstance(data, dict) or not isinstance(
            data.get("blockdevices"), list
        ):
            raise ValueError(f"expected a blockdevices array, got {data!r}")
        return [parse_block_device(row) for row in data["blockdevices"]]
    except KeyError as error:
        raise SystemExit(f"Missing lsblk column: {error}")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise SystemExit(f"Cannot read lsblk inventory: {error}")


def state(value: str) -> str:
    return "Enabled" if value in ("live", "running") else value


def read_controller(path: Path) -> Controller:
    return Controller(
        path.name[4:],
        attribute(path, "serial"),
        attribute(path, "model"),
        attribute(path, "firmware_rev"),
        "NA",
        state(attribute(path, "state")),
    )


def read_drive(
    block: Path,
    disk: BlockDevice,
    controllers: "dict[str, Controller]",
    revisions: "dict[str, str]",
) -> Drive:
    device = (block / "device").resolve(strict=True)
    name = block.name
    serial = disk.serial
    vendor = disk.vendor
    model = disk.model
    protocol = disk.transport
    status = state(disk.state)
    revision = "NA"
    if device.name in controllers:
        ctrl = controllers[device.name]
        protocol = "NVMe"
        serial, model, status = ctrl.SerialNumber, ctrl.Model, ctrl.State
        vendor = "N/A" if vendor == "NA" else vendor
        nsid = attribute(block, "nsid")
        if nsid != "NA":
            name = f"NVMe_Device{ctrl.MemberId}_NSID{nsid}"
        if device.name not in revisions:
            revisions[device.name] = nvme_version(device.name)
        revision = revisions[device.name]
    else:
        for parent in device.parents:
            if (parent / "idVendor").is_file():
                protocol = "USB"
                serial = attribute(parent, "serial", serial)
                vendor = attribute(parent, "manufacturer", vendor)
                model = attribute(parent, "product", model)
                version = attribute(parent, "version")
                if version != "NA":
                    revision = "USB" + version
                break

    return Drive(
        name,
        serial,
        vendor,
        "NA",
        protocol,
        model,
        revision,
        "NA",
        disk.media,
        status,
    )


def display(root: Path, disks: Sequence[BlockDevice]) -> None:
    directory = root / "class/nvme"
    paths = sorted(directory.iterdir()) if directory.is_dir() else []
    controllers = {path.name: read_controller(path) for path in paths}
    revisions: "dict[str, str]" = {}
    drives: "list[Drive]" = []
    for disk in disks:
        if disk.kind not in ("disk", "rom"):
            continue
        block = root / "block" / disk.kname
        if (block / "device").exists():
            drives.append(read_drive(block, disk, controllers, revisions))
    if not drives and not controllers:
        raise SystemExit("No storage devices or NVMe controllers found.")
    print("Storage")
    table(Drive._fields, drives)
    if not drives:
        print("No storage devices found.")
    print("\nStorage Controller Info")
    table(Controller._fields, list(controllers.values()))
    if not controllers:
        print("No NVMe controllers found.")


def main() -> None:
    try:
        display(SYSFS, read_block_devices())
    except (OSError, ValueError) as error:
        raise SystemExit(f"Cannot read storage inventory: {error}")


if __name__ == "__main__":
    main()

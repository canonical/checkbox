#!/usr/bin/env python3
"""Display PCI devices or functions for comparison with BMC inventory."""

import argparse
from itertools import groupby
from pathlib import Path
from typing import NamedTuple, Sequence

from checkbox_support.lib.bit import test_bit
from checkbox_support.parsers.udevadm import UdevadmDevice

PCI_ROOT = Path("/sys/bus/pci/devices")


def table(headings: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """Align inventory columns and keep each record on one line."""
    data = [tuple(" ".join(cell.splitlines()) for cell in row) for row in rows]
    widths = [max(map(len, column)) for column in zip(headings, *data)]
    for row in (headings, *data):
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip())


def pci_name(path: Path) -> str:
    """Return the Web UI domain_bus_device identifier without the function."""
    domain, bus, slot = path.stem.split(":")
    return f"{int(domain, 16):02X}_{bus}_{slot}".upper()


def pci_paths(root: Path) -> "list[Path]":
    """List PCI functions in device order; an empty inventory cannot pass."""
    paths = sorted(root.iterdir())
    if not paths:
        raise ValueError(f"No PCI functions found in {root}")
    return paths


class PCIeDevice(NamedTuple):
    Name: str
    Description: str
    Manufacturer: str
    AssetTag: str
    DeviceType: str
    FirmwareVersion: str
    State: str


def read_device(functions: "list[Path]") -> PCIeDevice:
    primary = functions[0]
    with (primary / "config").open("rb") as config:
        header = config.read(16)
    if len(header) < 16 or header[:2] == b"\xff\xff":
        raise ValueError(
            f"{primary.name}: unavailable PCI configuration header"
        )
    vendor = int.from_bytes(header[:2], "little")
    device = int.from_bytes(header[2:4], "little")
    # Header Type bit 7 can be set even when only function 0 is visible.
    multi = len(functions) > 1 or test_bit(7, [header[0x0E]], bits=8)
    enabled = any(int((path / "enable").read_text()) > 0 for path in functions)
    return PCIeDevice(
        pci_name(primary),
        "NA",
        "{:04X}{:04X}".format(vendor, device),
        "NA",
        "MultiFunction" if multi else "SingleFunction",
        "NA",
        "Enabled" if enabled else "Disabled",
    )


DEVICE_CLASSES = {
    0x00: "UnclassifiedDevice",
    0x01: "MassStorageController",
    0x02: "NetworkController",
    0x03: "DisplayController",
    0x04: "MultimediaController",
    0x05: "MemoryController",
    0x06: "Bridge",
    0x07: "CommunicationController",
    0x08: "GenericSystemPeripheral",
    0x09: "InputDeviceController",
    0x0A: "DockingStation",
    0x0B: "Processor",
    0x0C: "SerialBusController",
    0x0D: "WirelessController",
    0x0E: "IntelligentController",
    0x0F: "SatelliteCommunicationsController",
    0x10: "EncryptionController",
    0x11: "SignalProcessingController",
    0x12: "ProcessingAccelerator",
    0x13: "NonEssentialInstrumentation",
    0x40: "Coprocessor",
    0xFF: "UnassignedClass",
}


class PCIeFunction(NamedTuple):
    Id: str
    Name: str
    Device_Linked: str
    Device_Class: str
    Class_Code: str
    Device_Id: str
    Vendor_Id: str
    Function_Id: str
    Revision_Id: str
    Sub_System_Id: str
    Sub_System_Vendor_Id: str
    State: str


def pci_device(path: Path) -> UdevadmDevice:
    try:
        lines = (path / "uevent").read_text().splitlines()
    except FileNotFoundError:
        lines = []
    environment: "dict[str, str]" = {}
    for line in lines:
        key, sep, value = line.partition("=")
        if not sep or not key:
            raise ValueError(f"{path.name}: invalid PCI uevent: {line}")
        environment[key] = value
    subsystem = environment.get("PCI_SUBSYS_ID")
    if subsystem is not None and subsystem.count(":") != 1:
        raise ValueError("invalid PCI_SUBSYS_ID: {}".format(subsystem))
    return UdevadmDevice(environment, path.name)


def read_function(path: Path) -> PCIeFunction:
    code = int((path / "class").read_text(), 16)
    device = pci_device(path)

    def hex_id(value: "int | None", attribute: str) -> str:
        if value is None:
            value = int((path / attribute).read_text(), 16)
        return "0x{:04X}".format(value)

    return PCIeFunction(
        "NA",
        "NA",
        pci_name(path),
        DEVICE_CLASSES.get(code >> 16, "NA"),
        "0x{:06X}".format(code),
        hex_id(device.product_id, "device"),
        hex_id(device.vendor_id, "vendor"),
        str(int(path.suffix[1:], 16)),
        "0x{:02X}".format(int((path / "revision").read_text(), 16)),
        hex_id(device.subproduct_id, "subsystem_device"),
        hex_id(device.subvendor_id, "subsystem_vendor"),
        "Enabled" if int((path / "enable").read_text()) > 0 else "Disabled",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("component", choices=("device", "function"))
    return parser.parse_args()


def main(root: Path = PCI_ROOT) -> None:
    component = parse_args().component
    try:
        paths = pci_paths(root)
        if component == "device":
            groups = groupby(paths, key=lambda path: path.stem)
            devices = [read_device(list(group)) for _, group in groups]
            table(PCIeDevice._fields, devices)
        else:
            headings = tuple(k.replace("_", " ") for k in PCIeFunction._fields)
            table(headings, [read_function(path) for path in paths])
    except (OSError, ValueError) as error:
        raise SystemExit(f"Cannot read PCI {component}s: {error}") from error


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Display SMBIOS processor or memory inventory for BMC comparison."""

import argparse
import platform
import subprocess
from textwrap import dedent
from typing import Iterator, NamedTuple, Sequence

from checkbox_support.parsers import dmidecode

Fields = Sequence["tuple[str, str]"]


class DmiRecord(NamedTuple):
    handle: str
    fields: "dict[str, str]"


def print_fields(records: Sequence[Fields]) -> None:
    """Print labeled fields in Web UI order, separating inventory records."""
    for index, fields in enumerate(records):
        if index:
            print()
        width = max(len(label) for label, _ in fields) + 1
        for label, value in fields:
            safe = "".join(c for c in value if c.isprintable()).strip()
            if safe.lower() in ("", "unknown", "not specified"):
                safe = "N/A"
            print(f"  {label + ':':<{width}}  {safe}")


def dmi_records(output: str, kind: int) -> Iterator[DmiRecord]:
    """Yield SMBIOS handles and Checkbox fields for CPUs or memory devices."""
    title = {4: "Processor Information", 17: "Memory Device"}[kind]
    # Retain the handle before parsing "Handle 0x0020, DMI type 17, 40 bytes".
    for block in ("\n" + output).split("\nHandle ")[1:]:
        header, _, body = block.partition("\n")
        header = "Handle " + header
        handle = dmidecode.HANDLE_RE.match(header)
        if not handle or int(handle["type"]) != kind:
            continue
        name, _, data = body.partition("\n")
        if name != title:
            continue
        lines = ["\t" + line for line in dedent(data).splitlines()]
        record = "\n".join([header, name, *lines])
        devices = dmidecode.parse_dmidecode_output(record)
        if not devices or not devices[0].raw_attributes:
            raise ValueError(f"Missing {title} fields for {header}")
        yield DmiRecord(handle["handle"], devices[0].raw_attributes)


def processor_rows(output: str, architecture: str) -> "list[Fields]":
    rows: "list[Fields]" = []
    for handle, fields in dmi_records(output, 4):
        status = fields.get("status", "")
        if status.lower().startswith("unpopulated"):
            continue
        if not (fields.get("socket_designation") or fields.get("version")):
            raise ValueError(f"Missing processor socket and model at {handle}")
        socket = fields.get("socket_designation", "N/A")
        speed, _, unit = fields.get("max_speed", "").partition(" ")
        family = (
            fields.get("signature", "")
            .partition("Family ")[2]
            .partition(",")[0]
            .strip()
        )
        cores = fields.get("core_count", "")
        kind = fields.get("type", "N/A")
        rows.append(
            [
                ("Id", handle),
                ("Name", socket),
                ("Manufacturer", fields.get("vendor", "N/A")),
                (
                    "MaxSpeedMHz",
                    speed if speed.isdigit() and unit == "MHz" else "N/A",
                ),
                ("Model", fields.get("version", "N/A")),
                ("ProcessorArchitecture", architecture or "N/A"),
                (
                    "ProcessorType",
                    "CPU" if kind == "Central Processor" else kind,
                ),
                ("Socket", socket),
                ("EffectiveFamily", family if family.isdigit() else "N/A"),
                ("TotalCores", cores if cores.isdigit() else "N/A"),
                ("State", status.partition(",")[2].strip() or "N/A"),
            ]
        )
    if not rows:
        raise ValueError("No populated SMBIOS processor records found")
    return rows


def capacity_mib(size: str) -> str:
    number, _, unit = size.partition(" ")
    if not number.isdigit() or unit not in ("kB", "KB", "MB", "GB", "TB"):
        return "N/A"
    # DMTF DSP0134 §7.18 (Memory Device): Size uses binary multiples.
    amount = int(number)
    if unit.upper() == "KB":
        return (
            str(amount // 1024) if amount % 1024 == 0 else str(amount / 1024)
        )
    return str(amount * {"MB": 1, "GB": 1024, "TB": 1024**2}[unit])


def speed(value: str) -> str:
    number, _, unit = value.partition(" ")
    return value if number.isdigit() and unit in ("MHz", "MT/s") else "N/A"


def memory_rows(output: str) -> "list[Fields]":
    rows: "list[Fields]" = []
    for handle, attributes in dmi_records(output, 17):
        fields: "dict[str, str]" = {}
        for key, value in attributes.items():
            value = "".join(c for c in value if c.isprintable()).strip()
            if value.lower() not in ("", "unknown", "not specified"):
                fields[key] = value
        size = fields.get("size", "")
        if size == "No Module Installed":
            continue
        if not (size or fields.get("locator") or fields.get("part_number")):
            raise ValueError(f"Missing memory device information at {handle}")
        locator = fields.get("locator", "N/A")
        configured = fields.get(
            "configured_memory_speed", fields.get("configured_clock_speed", "")
        )
        rows.append(
            [
                ("Id", handle),
                ("Name", locator),
                ("Capacity MiB", capacity_mib(size)),
                ("Manufacture", fields.get("vendor", "N/A")),
                ("Serial Number", fields.get("serial", "N/A")),
                ("Part number", fields.get("part_number", "N/A")),
                ("State", "N/A"),
                ("OperatingSpeed", speed(configured)),
                ("Memory Type", fields.get("type", "N/A")),
                ("Description", fields.get("form", "N/A")),
                ("AllowedSpeed", speed(fields.get("speed", ""))),
                ("Device Locator", locator),
            ]
        )
    if not rows:
        raise ValueError("No populated SMBIOS memory devices found")
    return rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("component", choices=("processor", "memory"))
    return parser.parse_args()


def main() -> None:
    component = parse_args().component
    kind = "4" if component == "processor" else "17"
    try:
        output = subprocess.check_output(
            ["dmidecode", "--type", kind], timeout=30, universal_newlines=True
        )
        if component == "processor":
            rows = processor_rows(output, platform.machine())
        else:
            rows = memory_rows(output)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SystemExit(f"Cannot read {component} inventory: {exc}") from exc
    print_fields(rows)


if __name__ == "__main__":
    main()

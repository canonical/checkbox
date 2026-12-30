#!/usr/bin/env python3
"""Collect local FreeIPMI data once and display individual BMC reports."""

import argparse
import csv
import ipaddress
import json
import os
import subprocess
import sys
from collections import Counter
from contextlib import suppress
from enum import IntEnum
from io import StringIO
from pathlib import Path
from string import hexdigits
from typing import Iterator, NamedTuple

DEVICE = Path("/dev/ipmi0")
DRIVER = ("--driver-type=OPENIPMI", f"--driver-device={DEVICE}")
REPORTS = ("firmware-network", "sensors", "event-log")


class ExitCode(IntEnum):
    CANCELLED = 130


def fields(text: str) -> "dict[str, str]":
    return {
        key.strip().lower(): value.strip()
        for line in text.splitlines()
        for key, sep, value in [line.partition(":")]
        if sep
    }


def format_fields(items: "list[tuple[str, str]]") -> str:
    width = max(len(label) for label, _ in items) + 1
    lines: "list[str]" = []
    for label, value in items:
        safe = "".join(c for c in value if c.isprintable()).strip()
        lines.append(f"  {label + ':':<{width}}  {safe or '-'}")
    return "\n".join(lines)


def read_firmware() -> str:
    output = subprocess.check_output(
        ["bmc-info", *DRIVER], universal_newlines=True, timeout=240
    )
    info = fields(output)
    revision = info.get("firmware revision", "")
    if "." not in revision or not all(
        part.isdigit() for part in revision.split(".")
    ):
        raise ValueError(f"Invalid Firmware Revision in bmc-info: {output}")
    # IPMI v2.0, section 20.1, Get Device ID: auxiliary revision is
    # manufacturer-specific, not a standard firmware patch number.
    # https://www.intel.com/content/www/us/en/products/docs/servers/ipmi/ipmi-home.html
    items = [("Firmware version", revision)]
    auxiliary = info.get("auxiliary firmware revision information")
    if auxiliary:
        items.append(("Auxiliary firmware revision", auxiliary))
    return "Firmware Information\n" + format_fields(items)


def ipv4_address(value: "str | None") -> "ipaddress.IPv4Address | None":
    if value is None:
        return None
    try:
        ip = ipaddress.IPv4Address(value)
    except ValueError:
        return None
    return None if ip.is_unspecified else ip


def lan_channels(text: str) -> "dict[str, dict[str, str]]":
    channels: "dict[str, dict[str, str]]" = {}
    section = None
    for line in text.splitlines():
        line = line.strip()
        lower = line.lower()
        if lower.startswith(("section ", "endsection")):
            name, _, channel = lower.partition("_channel_")
            section = None
            if name == "section lan_conf":
                section = channels.setdefault(channel or "default", {})
        elif section is not None and not line.startswith("#"):
            parts = line.split(maxsplit=1)
            if len(parts) == 2:
                section[parts[0].lower()] = parts[1]
    return channels


def lan_report(ipv4: str) -> str:
    channels = lan_channels(ipv4)
    lines = ["Network Information"]
    complete = False
    for channel, v4 in channels.items():
        if len(channels) > 1:
            lines.append(f"  LAN interface {channel}")
        mac = v4.get("mac_address", "").upper().replace("-", ":")
        octets = mac.split(":")
        valid_mac = len(octets) == 6 and all(
            len(part) == 2 and all(c in hexdigits for c in part)
            for part in octets
        )
        source = v4.get("ip_address_source", "")
        if source.lower() == "use_dhcp":
            source = "DHCP"
        ip = ipv4_address(v4.get("ip_address"))
        # Syntactically valid multicast and broadcast addresses cannot
        # identify the management interface itself.
        if (
            valid_mac
            and source.lower() in {"dhcp", "static", "use_bios", "use_others"}
            and ip
            and not ip.is_multicast
            and int(ip) != 0xFFFFFFFF
        ):
            complete = True
        lines.append(
            format_fields(
                [
                    ("MAC Address", mac),
                    ("V4 Network Mode", source),
                    ("IPv4 Address", str(ip) if ip else ""),
                ]
            )
        )
    if not complete:
        raise ValueError(f"No usable BMC LAN configuration: {ipv4}")
    return "\n".join(lines)


def read_bmc_lan_config() -> str:
    ipv4 = subprocess.check_output(
        ["ipmi-config", *DRIVER, "--checkout", "--section=Lan_Conf"],
        universal_newlines=True,
        timeout=240,
    )
    return lan_report(ipv4)


def csv_records(
    output: str, required: "set[str]"
) -> "Iterator[dict[str, str]]":
    reader = csv.DictReader(StringIO(output), strict=True)
    if not required.issubset(reader.fieldnames or []):
        raise ValueError(
            f"Unexpected FreeIPMI CSV header: {reader.fieldnames}"
        )
    for row in reader:
        if None in row or any(row[key] is None for key in required):
            raise ValueError(f"Incomplete FreeIPMI CSV record: {row}")
        if not row["ID"].strip().isdigit():
            raise ValueError(f"Invalid FreeIPMI record ID: {row}")
        yield {key: row[key].strip() for key in required}


def sensor_rows(output: str) -> "list[tuple[str, str]]":
    rows: "list[tuple[str, str]]" = []
    for row in csv_records(
        output, {"ID", "Name", "Type", "Reading", "Units", "Event"}
    ):
        if not row["Name"]:
            raise ValueError(f"Missing sensor name: {row}")
        value, unit, event = row["Reading"], row["Units"], row["Event"]
        if value in ("", "N/A"):
            value = "N/A"
            if unit in ("", "N/A") and event.endswith("h"):
                event = "0x" + event[:-1]
            if unit in ("", "N/A") and event.startswith("0x"):
                with suppress(ValueError):
                    value = f"0x{int(event, 16):04X}"
        elif unit not in ("", "N/A"):
            whole, _, fraction = value.partition(".")
            if fraction and not fraction.strip("0"):
                value = whole
            unit = {"C": "\u00b0C", "RPM": "Rpm"}.get(unit.upper(), unit)
            value = f"{value} {unit}"
        rows.append((row["Name"], value))
    if not rows:
        raise ValueError(f"No sensor records in ipmi-sensors: {output}")
    return rows


def read_sensors() -> str:
    output = subprocess.check_output(
        [
            "ipmi-sensors",
            *DRIVER,
            "--quiet-cache",
            "--sdr-cache-recreate",
            "--comma-separated-output",
            "--output-event-bitmask",
        ],
        universal_newlines=True,
        timeout=240,
    )
    rows = [("Name", "Reading"), *sensor_rows(output)]
    width = max(len(name) for name, _ in rows) + 4
    return "\n".join(f"{name:<{width}}{value}" for name, value in rows)


def event_usage(info: str, events: str) -> str:
    capacity = fields(info)
    entries = capacity.get("number of log entries", "")
    space, _, unit = capacity.get("free space remaining", "").partition(" ")
    if not entries.isdigit() or not space.isdigit() or unit != "bytes":
        raise ValueError(f"Unexpected ipmi-sel --info output: {info}")
    used, free = int(entries), int(space)
    if free == 0xFFFF:
        raise ValueError("BMC did not report exact SEL free space")
    total = used * 16 + free
    if not total:
        raise ValueError("BMC reported zero SEL capacity")
    counts: "Counter[str]" = Counter()
    if events.strip():
        for row in csv_records(events, {"ID", "Name"}):
            name = row["Name"]
            if name.lower() in ("", "n/a", "unknown", "unnamed"):
                name = "Unnamed"
            counts[name] += 1
    actual = sum(counts.values())
    if actual != used:
        raise ValueError(f"SEL record count: expected {used}, got {actual}")
    lines = [
        f"{name}({count * 16 / total:.2%})" for name, count in counts.items()
    ]
    lines.append(f"Free Space ({free / total:.2%})")
    return "\n".join(lines)


def read_bmc_event_log() -> str:
    command = ["ipmi-sel", *DRIVER, "--quiet-cache"]
    info = subprocess.check_output(
        [*command, "--info"], universal_newlines=True, timeout=240
    )
    events = subprocess.check_output(
        [*command, "--comma-separated-output"],
        universal_newlines=True,
        timeout=240,
    )
    return event_usage(info, events)


def collect(path: Path) -> None:
    with suppress(FileNotFoundError):
        path.unlink()
    if not DEVICE.is_char_device():
        raise ValueError(f"{DEVICE} is missing or not a character device")
    reports = {
        "firmware-network": read_firmware() + "\n\n" + read_bmc_lan_config(),
        "sensors": read_sensors(),
        "event-log": read_bmc_event_log(),
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(reports, stream)


class BMCArguments(NamedTuple):
    action: str
    snapshot: Path


def parse_args(argv: "list[str] | None") -> BMCArguments:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", *REPORTS))
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)
    return BMCArguments(args.action, args.snapshot)


def read_report(path: Path, action: str) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8") as stream:
        snapshot: object = json.load(stream)
    if not isinstance(snapshot, dict):
        raise ValueError("Invalid BMC snapshot; rerun collection")
    reports: "dict[str, object]" = snapshot
    for key in REPORTS:
        value = reports.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Invalid BMC snapshot: missing {key}")
    return str(reports[action])


def main(argv: "list[str] | None" = None) -> None:
    action, path = parse_args(argv)
    print(f"BMC snapshot: {path}")
    try:
        if action == "collect":
            collect(path)
            return
        print(read_report(path, action))
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"{exc}\n{exc.output or ''}") from exc
    except (OSError, ValueError, csv.Error, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"Cannot process BMC information: {exc}") from exc
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        raise SystemExit(ExitCode.CANCELLED)


if __name__ == "__main__":
    main()

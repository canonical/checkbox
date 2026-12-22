#!/usr/bin/env python3
"""Collect BMC information through the local OpenIPMI device."""

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

from bmc_inband_display import show


DEVICE = Path("/dev/ipmi0")


class IPMIQuery(NamedTuple):
    status: int
    firmware: str
    network: str


def query(tool: str, *args: str) -> "subprocess.CompletedProcess[str]":
    result = subprocess.run(
        [
            tool,
            "--driver-type=OPENIPMI",
            f"--driver-device={DEVICE}",
            *args,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        universal_newlines=True,
        timeout=240,
        env={**os.environ, "LC_ALL": "C"},
    )
    if result.returncode:
        print(
            f"Warning: {tool} {' '.join(args)} exited {result.returncode}.",
            file=sys.stderr,
        )
    return result


def save_snapshot(path: Path, data: str) -> None:
    # The privileged collector must not follow a link in the session share.
    with path.open("x", encoding="utf-8") as stream:
        stream.write(data)


def collect(
    sensor_file: "Path | None", event_file: "Path | None"
) -> IPMIQuery:
    if not DEVICE.is_char_device():
        raise ValueError(f"{DEVICE} is missing or not a character device")
    firmware = query("bmc-info")
    ipv4 = query("ipmi-config", "--checkout", "--section=Lan_Conf")
    ipv6 = query(
        "ipmi-config", "--checkout", "--verbose", "--section=Lan6_Conf"
    )
    if not (
        firmware.stdout.strip() or ipv4.stdout.strip() or ipv6.stdout.strip()
    ):
        raise ValueError("No firmware or network data returned by FreeIPMI")
    if sensor_file:
        sensors = query(
            "ipmi-sensors", "--quiet-cache", "--output-event-bitmask"
        )
        if not sensors.returncode:
            save_snapshot(sensor_file, sensors.stdout)
    if event_file:
        info = query("ipmi-sel", "--quiet-cache", "--info")
        if not info.returncode:
            events = query("ipmi-sel", "--quiet-cache")
            if not events.returncode:
                save_snapshot(event_file, info.stdout + "\n" + events.stdout)
    status = int(any(r.returncode for r in (firmware, ipv4, ipv6)))
    return IPMIQuery(status, firmware.stdout, ipv4.stdout + ipv6.stdout)


def sensor_rows(readings: str) -> "list[tuple[str, str]]":
    rows = []
    for line in readings.splitlines():
        fields = [field.strip() for field in line.split("|")]
        if not fields[0].isdigit():
            continue
        if len(fields) != 6 or not fields[1]:
            raise ValueError(f"Unexpected ipmi-sensors record: {line}")
        _, name, _, value, unit, event = fields
        if value in ("", "N/A"):
            value = "N/A"
            if re.fullmatch(r"[\da-fA-F]+h", event):
                event = "0x" + event[:-1]
            if unit in ("", "N/A") and re.fullmatch(r"0x[\da-fA-F]+", event):
                value = event
        elif unit not in ("", "N/A"):
            value = re.sub(r"\.0+$", "", value)
            unit = {"C": "\u00b0C", "RPM": "Rpm"}.get(unit.upper(), unit)
            value = f"{value} {unit}"
        rows.append((name, value))
    if not rows:
        raise ValueError("No IPMI sensor records returned")
    return rows


def show_sensors(path: Path) -> None:
    if not path.is_file():
        raise ValueError("No ipmi-sensors snapshot; check the collection job")
    readings = path.read_text(encoding="utf-8")
    rows = [("Name", "Reading"), *sensor_rows(readings)]
    width = max(len(name) for name, _ in rows) + 4
    for name, value in rows:
        print(f"{name:<{width}}{value}")


def show_events(path: Path) -> None:
    if not path.is_file():
        raise ValueError("No ipmi-sel snapshot; check the collection job")
    snapshot = path.read_text(encoding="utf-8")
    entries = re.search(r"Number of log entries\s*:\s*(\d+)", snapshot)
    space = re.search(r"Free space remaining\s*:\s*(\d+) bytes", snapshot)
    if not entries or not space:
        raise ValueError(
            "Missing SEL capacity information from ipmi-sel --info"
        )

    counts: "Counter[str]" = Counter()
    for line in snapshot.splitlines():
        fields = line.split("|", 4)
        if len(fields) != 5 or not fields[0].strip().isdigit():
            continue
        name = fields[3].strip()
        if name.lower() in ("", "n/a", "unknown", "unnamed"):
            name = "Unnamed"
        counts[name] += 1

    used = int(entries.group(1))
    if sum(counts.values()) != used:
        raise ValueError("SEL record count differs from ipmi-sel --info")
    # SEL records are 16 bytes; 0xffff is not an exact free-byte count.
    free = int(space.group(1))
    if free == 0xFFFF:
        raise ValueError("BMC did not report exact SEL free space")
    total = used * 16 + free
    if not total:
        raise ValueError("BMC reported zero SEL capacity")
    for name, count in counts.items():
        print(f"{name}({count * 16 / total:.2%})")
    print(f"Free Space ({free / total:.2%})")


def main(argv: "list[str] | None" = None) -> int:
    try:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--result-file", type=Path)
        parser.add_argument("--event-file", type=Path)
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--sensor-file", type=Path)
        action.add_argument("--verify-sensors", type=Path)
        action.add_argument("--show-events", type=Path)
        args = parser.parse_args(argv)
        if args.show_events:
            show_events(args.show_events)
            return 0
        if args.verify_sensors:
            show_sensors(args.verify_sensors)
            return 0
        for path in (args.sensor_file, args.event_file, args.result_file):
            if path:
                with suppress(FileNotFoundError):
                    path.unlink()
        result = collect(args.sensor_file, args.event_file)
        if args.result_file:
            save_snapshot(args.result_file, json.dumps(result))
            print("Local BMC query results saved for the following tests.")
            return 0
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Cannot collect BMC information: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    complete = show(result.firmware, result.network)
    return result.status if complete else 1


if __name__ == "__main__":
    sys.exit(main())

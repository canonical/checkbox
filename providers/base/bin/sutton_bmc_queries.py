#!/usr/bin/env python3
"""Collect local IPMI observations and highlight readings for human review."""

import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bmc_cli import QueryError, parse_sensor_details


def number(value):
    if value is None:
        return None
    try:
        result = Decimal(value)
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def assess(text):
    issues = []
    reviews = []
    for row in parse_sensor_details(text):
        name = row["name"]
        reading = row["reading"] or "N/A"
        unit = row["unit"] or ""
        state = row["state"] or "N/A"
        if state.lower() not in ("nominal", "normal", "n/a"):
            issues.append((name, reading, unit, f"BMC state {state}"))
        elif state.lower() == "n/a":
            reviews.append((name, reading, unit, "BMC state unavailable"))
        thresholds = row["thresholds"]
        limits = []
        for key, value in thresholds.items():
            limit = number(value)
            if limit is not None:
                limits.append((key, limit))
        reading_number = number(reading)
        if reading_number is None:
            reviews.append((name, reading, unit, "non-numeric reading"))
            continue
        if not limits:
            reviews.append((name, reading, unit, "no BMC thresholds"))
            continue
        for key, limit in limits:
            if key.startswith("lower") and reading_number < limit:
                reason = f"below {key} {limit} {unit}".strip()
                issues.append((name, reading, unit, reason))
            elif key.startswith("upper") and reading_number > limit:
                reason = f"above {key} {limit} {unit}".strip()
                issues.append((name, reading, unit, reason))
    return issues, reviews


def summarize(records):
    groups = {}
    for name, reading, unit, reason in records:
        groups.setdefault((name, unit, reason), []).append(reading)
    lines = []
    for (name, unit, reason), readings in groups.items():
        numeric = [number(reading) for reading in readings]
        if all(value is not None for value in numeric):
            low, high = min(numeric), max(numeric)
            values = str(low) if low == high else f"{low}-{high}"
        else:
            values = ", ".join(sorted(set(readings))[:3])
            if len(set(readings)) > 3:
                values += ", ..."
        suffix = f" {unit}" if unit else ""
        lines.append(
            f"{name}: {values}{suffix} "
            f"({len(readings)} readings; {reason})"
        )
    return lines


def observe(
    share,
    samples=16,
    interval=60,
    run=subprocess.run,
    clock=time.monotonic,
    sleep=time.sleep,
):
    issues = []
    reviews = []
    start = clock()
    with (share / "bmc-032-queries.log").open("w", encoding="utf-8") as log:

        def query(tool, *options):
            output = run(
                [
                    tool,
                    "--driver-type=OPENIPMI",
                    "--driver-device=/dev/ipmi0",
                    *options,
                ],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
            ).stdout
            log.write(
                f"\n[{datetime.now(timezone.utc).isoformat()}] {tool}\n"
                f"{output}\n"
            )
            log.flush()
            return output

        query("ipmi-sel")
        query("ipmi-fru")
        for index in range(samples):
            sleep(max(0, start + index * interval - clock()))
            output = query(
                "ipmi-sensors",
                "--output-sensor-state",
                "--output-sensor-thresholds",
                "--comma-separated-output",
            )
            found, unknown = assess(output)
            issues.extend(found)
            reviews.extend(unknown)
        query("ipmi-sel")
        query("ipmi-fru")
    return issues, reviews


def main():
    share = os.environ.get("PLAINBOX_SESSION_SHARE")
    if not share:
        print("PLAINBOX_SESSION_SHARE is not set", file=sys.stderr)
        return 2
    try:
        issues, reviews = observe(Path(share))
    except (
        OSError,
        ValueError,
        QueryError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"BMC-032 collection failed: {exc}", file=sys.stderr)
        return 1
    print(f"BMC-032: {len(issues)} alerts, {len(reviews)} review readings")
    for issue in summarize(issues):
        print(f"  ALERT: {issue}")
    for item in summarize(reviews):
        print(f"  REVIEW: {item}")
    print(
        "Inspect the raw sensor, SEL and FRU samples in "
        f"{Path(share) / 'bmc-032-queries.log'}."
    )
    print("Tester must decide the final pass/fail outcome.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

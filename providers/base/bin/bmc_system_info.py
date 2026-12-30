#!/usr/bin/env python3
"""Display local SMBIOS and chassis data for BMC System Info verification."""

import subprocess
from pathlib import Path


DMI_ROOT = Path("/sys/class/dmi/id")


def dmi_value(path: Path) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return "N/A"
    if value.lower() in (
        "",
        "none",
        "unknown",
        "not specified",
        "default string",
        "to be filled by o.e.m.",
        "no asset tag",
    ):
        return "N/A"
    return value


def read_chassis_status() -> "dict[str, str]":
    output = subprocess.check_output(
        [
            "ipmi-chassis",
            "--driver-type=OPENIPMI",
            "--driver-device=/dev/ipmi0",
            "--get-chassis-status",
        ],
        timeout=240,
        universal_newlines=True,
    )
    status: "dict[str, str]" = {}
    for line in output.splitlines():
        key, sep, value = line.partition(":")
        value = value.strip()
        if sep and value.lower() not in ("", "unknown", "reserved", "n/a"):
            status[key.strip().lower()] = value.capitalize()
    if "system power" not in status:
        raise ValueError(
            f"Expected System Power from ipmi-chassis, got: {output}"
        )
    return status


def show_system_info(root: Path) -> None:
    product = dmi_value(root / "product_name")
    serial = dmi_value(root / "product_serial")
    uuid = dmi_value(root / "product_uuid")
    if product == serial == uuid == "N/A":
        raise ValueError("Missing SMBIOS product name, serial and UUID")
    status = read_chassis_status()
    fields = [
        ("Name", product),
        ("Description", "N/A"),
        ("Model", product),
        ("IndicatorLED", status.get("chassis identify state", "N/A")),
        ("Manufacturer", dmi_value(root / "sys_vendor")),
        ("PowerState", status["system power"]),
        ("SerialNumber", serial),
        ("PartNumber", "N/A"),
        ("SystemType", "N/A"),
        ("AssetTag", dmi_value(root / "chassis_asset_tag")),
        ("BiosVersion", dmi_value(root / "bios_version")),
        ("UUID", uuid),
        ("State", "N/A"),
    ]
    width = max(len(label) for label, _ in fields) + 1
    for label, value in fields:
        safe = "".join(c for c in value if c.isprintable()).strip()
        if safe.lower() in ("", "unknown", "not specified"):
            safe = "N/A"
        print(f"  {label + ':':<{width}}  {safe}")


def main(root: Path = DMI_ROOT) -> None:
    try:
        show_system_info(root)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SystemExit(f"Cannot read system information: {exc}") from exc


if __name__ == "__main__":
    main()

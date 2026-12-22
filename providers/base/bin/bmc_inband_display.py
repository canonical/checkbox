#!/usr/bin/env python3
"""Format collected IPMI data without connecting to Ubuntu or the BMC."""

import argparse
import ipaddress
import json
import re
import sys
from pathlib import Path


def address(value: "str | None", version: int) -> "str | None":
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    return str(ip) if ip.version == version and not ip.is_unspecified else None


def lan_channels(text: str) -> "list[dict[int, dict[str, str]]]":
    channels: "dict[str, dict[int, dict[str, str]]]" = {}
    section = None
    for line in text.splitlines():
        line = line.strip()
        # FreeIPMI prefixes read-only IPv6 properties with "##".
        if re.match(r"##\s+IPv6_(?:Dynamic|Static)_Address", line, re.I):
            line = line[2:].strip()
        parts = line.split(maxsplit=1)
        if not parts or line.startswith("#"):
            continue
        key = parts[0].lower()
        if key in ("section", "endsection"):
            section = None
            match = re.fullmatch(
                r"Section\s+Lan(6?)_Conf(?:_Channel_(\d+))?", line, re.I
            )
            if match:
                channel = channels.setdefault(match[2] or "", {})
                section = channel.setdefault(6 if match[1] else 4, {})
        elif section is not None and len(parts) == 2:
            section[key] = parts[1]
    return list(channels.values())


def print_fields(fields: "list[tuple[str, str | None]]") -> None:
    width = max(len(label) for label, _ in fields) + 1
    for label, value in fields:
        safe = "".join(c for c in (value or "") if c.isprintable()).strip()
        print(f"  {label + ':':<{width}}  {safe or '-'}")


def invalid_ipv4_fields(v4: "dict[str, str]") -> "list[str]":
    invalid: "list[str]" = []
    mac = v4.get("mac_address", "").lower().replace("-", ":")
    if (
        not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac)
        or mac == "00:00:00:00:00:00"
        or int(mac[:2], 16) & 1
    ):
        invalid.append("MAC Address")
    sources = {"dhcp", "use_dhcp", "static", "use_bios", "use_others"}
    if v4.get("ip_address_source", "").lower() not in sources:
        invalid.append("V4 Network Mode")
    ip = address(v4.get("ip_address"), 4)
    if (
        not ip
        or ip == "255.255.255.255"
        or ipaddress.IPv4Address(ip).is_multicast
    ):
        invalid.append("IPv4 Address")
    return invalid


def firmware_version(firmware: str) -> str:
    fields = {
        key.strip().lower(): value.strip()
        for line in firmware.splitlines()
        for key, sep, value in [line.partition(":")]
        if sep
    }
    revision = fields.get("firmware revision", "")
    aux = fields.get("auxiliary firmware revision information", "")
    # The auxiliary field is OEM-specific, not a standard IPMI patch number.
    if (
        fields.get("manufacturer id") == "Reserved (0)"
        and fields.get("product id") == "514"
        and re.fullmatch(r"\d+\.\d+", revision)
        and re.fullmatch(r"000000[0-9a-f]{2}h", aux, re.I)
        and aux[:-1] != "00000000"
    ):
        return f"{revision}.{int(aux[:-1], 16):02d}"
    return revision


def ipv6_fields(v6: "dict[str, str]") -> "tuple[str, str]":
    addresses: "dict[str, None]" = {}
    modes: "set[str]" = set()
    unspecified_modes: "set[str]" = set()
    for key, value in v6.items():
        match = re.fullmatch(r"ipv6_(static|dynamic)_address(_\d+)?", key)
        if not match:
            continue
        kind, suffix = match[1], match[2] or ""
        prefix = f"ipv6_{kind}_address"
        if kind == "static":
            if v6.get(f"{prefix}_enable{suffix}") == "No":
                continue
            mode = "Static"
        else:
            source = v6.get(f"{prefix}_source_type{suffix}", "")
            mode = {"DHCPv6": "DHCP", "SLAAC": "SLAAC"}.get(source, "")
            if value == "::" and mode:
                unspecified_modes.add(mode)
        if v6.get(f"{prefix}_status{suffix}") == "Disabled":
            continue
        ip = address(value, 6)
        if ip:
            addresses[ip] = None
            if mode:
                modes.add(mode)
    # Mirror the Dashboard's source label, not an active DHCP lease.
    if (
        not addresses
        and len(unspecified_modes) == 1
        and v6.get("ipv6_ipv4_addressing_enables")
        in {"IPv6_and_IPv4", "IPv6_Only"}
    ):
        return next(iter(unspecified_modes)), "::"
    return ", ".join(sorted(modes)), ", ".join(addresses)


def show(firmware: str, network: str) -> bool:
    revision = firmware_version(firmware)
    channels = lan_channels(network)
    if not channels:
        channels = [{}]
        print("No BMC LAN configuration returned.", file=sys.stderr)
    valid_revision = bool(re.fullmatch(r"\d+(?:\.\d+)+", revision))
    if not valid_revision:
        print("Missing or invalid: Firmware version", file=sys.stderr)
    print("Firmware Information")
    print_fields([("Firmware version", revision)])
    print("\nNetwork Information")
    invalid_channels: "list[list[str]]" = []
    for index, channel in enumerate(channels, 1):
        v4, v6 = channel.get(4, {}), channel.get(6, {})
        invalid_channels.append(invalid_ipv4_fields(v4))
        mode, ipv6 = ipv6_fields(v6)
        source = v4.get("ip_address_source")
        if len(channels) > 1:
            print(f"  LAN interface {index}")
        print_fields(
            [
                ("MAC Address", v4.get("mac_address")),
                (
                    "V4 Network Mode",
                    "DHCP" if source == "Use_DHCP" else source,
                ),
                ("IPv4 Address", address(v4.get("ip_address"), 4)),
                ("V6 Network Mode", mode),
                ("IPv6 Address", ipv6),
            ],
        )
    if all(invalid_channels):
        for index, invalid in enumerate(invalid_channels, 1):
            print(
                f"LAN interface {index} missing or invalid: "
                + ", ".join(invalid),
                file=sys.stderr,
            )
        return False
    return valid_revision


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result_file", type=Path)
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.result_file.read_text(encoding="utf-8"))
        if not (
            isinstance(data, list)
            and len(data) == 3
            and data[0] in (0, 1)
            and all(isinstance(value, str) for value in data[1:])
        ):
            raise ValueError("Invalid BMC query result")
        status, firmware, network = data
    except (OSError, ValueError) as exc:
        print(f"Cannot display BMC information: {exc}", file=sys.stderr)
        return 2
    complete = show(firmware, network)
    if status != 0:
        print("Warning: one or more IPMI queries failed.", file=sys.stderr)
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())

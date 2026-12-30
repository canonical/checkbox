#!/usr/bin/env python3
"""Display BMC firmware and management interfaces from FreeIPMI and SMBIOS."""

import ipaddress
import subprocess
from typing import NamedTuple, Sequence


IPMI_DRIVER = ("--driver-type=OPENIPMI", "--driver-device=/dev/ipmi0")


def attributes(info: str) -> "dict[str, str]":
    """Read single-valued FreeIPMI fields, preserving colons in values."""
    return {
        key.strip(): value.strip()
        for line in info.splitlines()
        for key, separator, value in [line.partition(":")]
        if separator
    }


def table(headings: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """Align inventory columns and keep each record on one line."""
    data = [tuple(" ".join(cell.splitlines()) for cell in row) for row in rows]
    widths = [max(map(len, column)) for column in zip(headings, *data)]
    for row in (headings, *data):
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip())


class ManagementInterface(NamedTuple):
    name: str
    address: "ipaddress.IPv4Address | None"
    mac: str = "N/A"
    hostname: str = "N/A"


def lan_channels(info: str) -> "list[int]":
    channels: "list[int]" = []
    number = ""
    for line in info.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "Channel Number":
            number = value.strip()
        elif key.strip() == "Medium Type" and value.strip() == "802.3 LAN":
            if not number.isdecimal():
                raise ValueError(
                    f"Expected LAN channel number, got {number!r}"
                )
            channel = int(number)
            # IPMI reserves 0xC-0xF for special channel selectors.
            if channel <= 11 and channel not in channels:
                channels.append(channel)
    if not channels:
        raise ValueError("No 802.3 LAN channels reported by bmc-info")
    return channels


def ipv4_address(value: str) -> "ipaddress.IPv4Address | None":
    address = ipaddress.ip_address(value)
    if not isinstance(address, ipaddress.IPv4Address):
        raise ValueError(f"Expected IPv4 address, got {value!r}")
    return None if address.is_unspecified else address


def read_lan_interface(channel: int) -> ManagementInterface:
    output = subprocess.check_output(
        [
            "ipmi-config",
            *IPMI_DRIVER,
            "--checkout",
            "--section=Lan_Conf",
            f"--lan-channel-number={channel}",
        ],
        timeout=60,
        universal_newlines=True,
    )
    fields: "dict[str, str]" = {}
    in_section = False
    for line in output.splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        if parts[0] == "Section":
            if in_section:
                raise ValueError(f"Missing EndSection for channel {channel}")
            in_section = parts[1:] in (
                ["Lan_Conf"],
                [f"Lan_Conf_Channel_{channel}"],
            )
        elif in_section and parts[0] == "EndSection":
            break
        elif in_section and len(parts) >= 2:
            fields[parts[0]] = parts[1]
    else:
        raise ValueError(f"Missing complete Lan_Conf for channel {channel}")
    address = fields.get("IP_Address")
    mac = fields.get("MAC_Address")
    if not address or not mac:
        raise ValueError(
            f"Missing IP_Address or MAC_Address for channel {channel}"
        )
    return ManagementInterface(f"LAN{channel}", ipv4_address(address), mac)


def read_usb_services(guid: str) -> "list[ManagementInterface]":
    output = subprocess.check_output(
        ["dmidecode", "--type", "42"], timeout=30, universal_newlines=True
    )
    services: "list[ManagementInterface]" = []
    # Type 42 nests Redfish protocols under a host interface. Keep the
    # service address separate from the operating system's IPv4 Address.
    for block in output.split("Management Controller Host Interface")[1:]:
        data = "\n".join(
            line.strip()
            for line in block.splitlines()
            if line.startswith((" ", "\t"))
        )
        if attributes(data).get("Device Type") != "USB":
            continue
        for protocol in data.split("\nProtocol ID:"):
            fields = attributes(protocol)
            if (
                fields.get("Service UUID", "").lower() != guid.lower()
                or fields.get("Redfish Service IP Discovery Type") != "Static"
            ):
                continue
            value = fields.get("IPv4 Redfish Service Address")
            if value is None:
                continue
            address = ipv4_address(value)
            if address is not None:
                hostname = fields.get("Redfish Service Hostname") or "N/A"
                services.append(
                    ManagementInterface("USB", address, hostname=hostname)
                )
    return services


def main() -> None:
    try:
        info = subprocess.check_output(
            ["bmc-info", *IPMI_DRIVER], timeout=60, universal_newlines=True
        )
        fields = attributes(info)
        revision = fields.get("Firmware Revision", "")
        major, _, minor = revision.partition(".")
        if not (major.isdigit() and minor.isdigit()):
            raise ValueError(
                f"Invalid bmc-info Firmware Revision: {revision!r}"
            )
        interfaces = [read_lan_interface(n) for n in lan_channels(info)]
        guid = fields.get("Device GUID")
        if guid:
            interfaces.extend(read_usb_services(guid))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SystemExit(f"Cannot read baseboard inventory: {exc}") from exc

    normal = fields.get("Device Available") == "yes (normal operation)"
    print("Baseboard Info")
    for label, value in (
        ("Name", "Manager"),
        ("Description", "BMC"),
        ("FirmwareVersion", revision),
        ("Model", "N/A"),
        ("State", "Enabled" if normal else "N/A"),
        ("PowerState", "On" if normal else "N/A"),
    ):
        print(f"  {label + ':':<18}{value}")
    # IPMI v2.0 section 20.1 (Get Device ID): auxiliary bytes are OEM-defined.
    auxiliary = fields.get("Auxiliary Firmware Revision Information")
    if auxiliary:
        print(f"  Auxiliary Firmware Revision Information: {auxiliary}")

    print("\nNetwork Interfaces Info")
    table(
        (
            "Name",
            "MACAddress",
            "InterfaceEnabled",
            "IPv4Addresses",
            "HostName",
            "FullDuplex",
            "PermanentMACAddress",
            "WWPN",
            "State",
        ),
        [
            (
                interface.name,
                interface.mac,
                "N/A",
                str(interface.address) if interface.address else "N/A",
                interface.hostname,
                "N/A",
                "N/A",
                "N/A",
                "N/A",
            )
            for interface in interfaces
        ],
    )
    print("\nManager/BMC and LAN/USB are labels, not reported names.")
    if normal:
        print("Enabled/On inferred from IPMI: normal operation.")


if __name__ == "__main__":
    main()

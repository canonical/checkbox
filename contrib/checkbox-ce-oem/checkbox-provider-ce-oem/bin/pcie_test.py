#!/usr/bin/env python3
"""Check PCIe links, AER error counters and expected PCI devices in sysfs.

The link checks read the PCI configuration space to find the port type
of each device, and this needs root. The AER check and the presence
check without SPEED:WIDTH do not need root.
"""

import argparse
import collections
import os
import re
import sys
import time

SYSFS_ROOT = "/sys/bus/pci/devices"
EXPECTED_ENV = "PCIE_EXPECTED_DEVICES"
ADDRESS_RE = re.compile(r"^[0-9a-f]{4,}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$")
ID_RE = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{4}$")
ENTRY_PARTS_RE = re.compile(r"^([^x=]*)(?:x([^=]*))?(?:=(.*))?$")
NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")
SPEED_RE = re.compile(r"^(\d+(?:\.\d+)?) GT/s")
VALID_WIDTHS = (1, 2, 4, 8, 12, 16, 32)
LINK_FILES = (
    "current_link_speed",
    "current_link_width",
    "max_link_speed",
    "max_link_width",
)
# PCI Express device/port types, PCI_EXP_TYPE_* in linux/pci_regs.h:
# root port, switch downstream port and PCI/PCI-X to PCIe bridge face
# down a link; endpoint, legacy endpoint, switch upstream port and
# PCIe to PCI/PCI-X bridge face up.
DOWNSTREAM_PORTS = (4, 6, 8)
UPSTREAM_FUNCTIONS = (0, 1, 5, 7)
WAKE_TIMEOUT = 5
# power/runtime_status values in which the link values are not valid
BUSY_STATES = ("suspended", "suspending", "resuming")
AER_FILES = (
    ("device", "fatal", "aer_dev_fatal", "TOTAL_ERR_FATAL"),
    ("device", "non-fatal", "aer_dev_nonfatal", "TOTAL_ERR_NONFATAL"),
    ("device", "correctable", "aer_dev_correctable", "TOTAL_ERR_COR"),
    ("root port", "fatal", "aer_rootport_total_err_fatal", None),
    ("root port", "non-fatal", "aer_rootport_total_err_nonfatal", None),
    ("root port", "correctable", "aer_rootport_total_err_cor", None),
)

Expected = collections.namedtuple("Expected", "key count speed width")
Link = collections.namedtuple(
    "Link", "speed width max_speed max_width parent_speed parent_width"
)


class PcieError(Exception):
    """A finding or a configuration error that fails the check."""


class Unmeasurable(PcieError):
    """The link values of a device cannot be judged."""


# Shared sysfs helpers


def list_devices(sysfs_root):
    """Return the PCI addresses under sysfs_root, sorted.

    A kernel without PCI support has no such directory: no devices.
    """
    if not os.path.isdir(sysfs_root):
        return []
    return sorted(os.listdir(sysfs_root))


def read_attr(sysfs_root, bdf, name):
    """Return the text of one sysfs attribute of a device."""
    with open(os.path.join(sysfs_root, bdf, name)) as attr:
        return attr.read().strip()


def write_attr(sysfs_root, bdf, name, value):
    with open(os.path.join(sysfs_root, bdf, name), "w") as attr:
        attr.write(value)


def read_device_id(sysfs_root, bdf):
    """Return the "vendor:device" ID of a device, e.g. "1234:5678"."""
    # sysfs prints both values as 0x%04x
    return "{}:{}".format(
        read_attr(sysfs_root, bdf, "vendor")[2:],
        read_attr(sysfs_root, bdf, "device")[2:],
    )


def to_id(text):
    """Return text with each character not safe in a job id made "_"."""
    return re.sub(r"[^0-9a-z]", "_", text)


# PCIE_EXPECTED_DEVICES


def parse_entry(entry):
    """Parse one lower-case KEY[xCOUNT][=SPEED:WIDTH] entry."""
    if re.search(r"(?:^|:)0x", entry):
        raise ValueError("write hex without 0x")
    key, count, link = ENTRY_PARTS_RE.match(entry).groups()
    if not (ID_RE.match(key) or ADDRESS_RE.match(key)):
        raise ValueError(
            "KEY must be a vendor:device ID like 1234:5678 or a PCI "
            "address with domain like 0000:01:00.0"
        )
    count = "1" if count is None else count
    if not count.isdigit() or int(count) < 1:
        raise ValueError("COUNT must be a positive integer")
    if ADDRESS_RE.match(key) and int(count) != 1:
        raise ValueError("COUNT must be 1 for a PCI address")
    speed = width = None
    if link is not None:
        speed, _, width = link.partition(":")
        if (
            not NUMBER_RE.match(speed)
            or float(speed) <= 0
            or not width.isdigit()
            or int(width) not in VALID_WIDTHS
        ):
            raise ValueError(
                "SPEED:WIDTH must be a positive speed in GT/s and a width "
                "of 1, 2, 4, 8, 12, 16 or 32, like 8.0:4"
            )
        speed, width = float(speed), int(width)
    return Expected(key, int(count), speed, width)


def parse_expected_devices(text):
    """Parse PCIE_EXPECTED_DEVICES into {key: Expected}."""
    entries = collections.OrderedDict()
    for entry in re.split(r"[\s,]+", text.strip().lower()):
        if not entry:
            continue
        try:
            expected = parse_entry(entry)
        except ValueError as exc:
            raise PcieError(
                "{} entry '{}': {}".format(EXPECTED_ENV, entry, exc)
            )
        if expected.key in entries:
            raise PcieError(
                "{} lists {} twice".format(EXPECTED_ENV, expected.key)
            )
        entries[expected.key] = expected
    return entries


def load_expected_devices():
    """Parse PCIE_EXPECTED_DEVICES from the environment."""
    return parse_expected_devices(os.environ.get(EXPECTED_ENV, ""))


# PCIe links


def port_type(sysfs_root, bdf):
    """Return the PCIe device/port type of bdf, None if it is not PCIe."""
    with open(os.path.join(sysfs_root, bdf, "config"), "rb") as config:
        data = config.read()
    # Without root the kernel gives only the first 64 bytes
    if len(data) < 256:
        raise PcieError(
            "cannot read the PCI capabilities of {}: run as root".format(bdf)
        )
    # Capability list: status bit 4, first pointer at 0x34
    pointer = data[0x34] & 0xFC if data[0x06] & 0x10 else 0
    for _ in range(48):  # stop on a looped list
        if pointer < 0x40:
            break
        if data[pointer] == 0x10:  # PCI Express capability
            return data[pointer + 2] >> 4 & 0xF
        pointer = data[pointer + 1] & 0xFC
    return None


def link_parent(sysfs_root, bdf):
    """Return the address of the port above the PCIe link of bdf.

    Return None when bdf is not the lower end of a PCIe link: a device
    on a root bus, a virtual function, a device without link files, or
    a pair that is not a downstream port above an upstream function
    (inside a switch, the two ends describe two different links).
    """
    path = os.path.realpath(os.path.join(sysfs_root, bdf))
    parent = os.path.basename(os.path.dirname(path))
    if (
        not ADDRESS_RE.match(parent)
        or os.path.exists(os.path.join(path, "physfn"))
        or not os.path.exists(os.path.join(path, LINK_FILES[0]))
    ):
        return None
    if (
        port_type(sysfs_root, parent) in DOWNSTREAM_PORTS
        and port_type(sysfs_root, bdf) in UPSTREAM_FUNCTIONS
    ):
        return parent
    return None


def parse_speed(text):
    """Return the speed in GT/s of "8.0 GT/s PCIe", None for "Unknown"."""
    match = SPEED_RE.match(text)
    return float(match.group(1)) if match else None


def parse_width(text):
    """Return a valid lane count or 0, else None."""
    if text.isdigit() and int(text) in (0,) + VALID_WIDTHS:
        return int(text)
    return None


def format_link(speed, width):
    """Return text like "8.0 GT/s x2"; a value not valid prints as "?"."""
    return "{} GT/s x{}".format(
        "?" if speed is None else speed, "?" if width is None else width
    )


def read_link(sysfs_root, bdf, parent):
    """Read the link of bdf; raise Unmeasurable for a value not valid."""
    values = [read_attr(sysfs_root, bdf, name) for name in LINK_FILES]
    values += [read_attr(sysfs_root, parent, name) for name in LINK_FILES[2:]]
    parsers = (parse_speed, parse_width) * 3
    link = Link(*(parse(text) for parse, text in zip(parsers, values)))
    text = "current {}, maximum {}, parent maximum {}".format(
        format_link(link.speed, link.width),
        format_link(link.max_speed, link.max_width),
        format_link(link.parent_speed, link.parent_width),
    )
    if link.width == 0:
        raise Unmeasurable(
            "the link of {} is down (current width 0): {}".format(bdf, text)
        )
    if None in link or 0 in link:
        raise Unmeasurable(
            "cannot measure the link of {}: {}".format(bdf, text)
        )
    return link


def runtime_status(sysfs_root, bdf):
    """Return the power/runtime_status of bdf, "" when there is none."""
    status = os.path.join(sysfs_root, bdf, "power", "runtime_status")
    if not os.path.exists(status):
        return ""
    return read_attr(sysfs_root, bdf, "power/runtime_status")


def measure_link(sysfs_root, bdf, parent):
    """Read the link of bdf while power/control holds bdf on.

    The link values of a device in runtime suspend are not valid. When
    power/control is not "on", write "on", wait while the device is in
    a BUSY_STATES status, read, then write back the old value.
    """
    if not os.path.exists(os.path.join(sysfs_root, bdf, "power", "control")):
        return read_link(sysfs_root, bdf, parent)
    previous = read_attr(sysfs_root, bdf, "power/control")
    try:
        if previous != "on":
            write_attr(sysfs_root, bdf, "power/control", "on")
        deadline = time.monotonic() + WAKE_TIMEOUT
        while runtime_status(sysfs_root, bdf) in BUSY_STATES:
            if time.monotonic() > deadline:
                raise Unmeasurable(
                    "cannot measure the link of {}: it did not leave "
                    "runtime suspend".format(bdf)
                )
            time.sleep(0.1)
        return read_link(sysfs_root, bdf, parent)
    finally:
        if previous != "on":
            write_attr(sysfs_root, bdf, "power/control", previous)


def link_is_down(sysfs_root, bdf):
    """Return True only when bdf reports current link width 0.

    A device in runtime suspend is not read, because its values are not
    valid. Any other fault returns False, so that link-check reports it.
    """
    if runtime_status(sysfs_root, bdf) in BUSY_STATES:
        return False
    try:
        return read_attr(sysfs_root, bdf, "current_link_width") == "0"
    except OSError:
        return False


def link_expectation(entries, bdf, device_id, link):
    """Return (speed, width, source, declared) of the expected link.

    The order is: the entry for the address, the entry for the
    vendor:device ID, then the lower maximum of the two link ends.
    declared is False for the computed value.
    """
    for key in (bdf, device_id):
        entry = entries.get(key)
        if entry and entry.speed is not None:
            return (
                entry.speed,
                entry.width,
                "{} entry {}".format(EXPECTED_ENV, key),
                True,
            )
    return (
        min(link.max_speed, link.parent_speed),
        min(link.max_width, link.parent_width),
        "computed: lower maximum of the device and the parent",
        False,
    )


def run_link_resource(args):
    seen = set()
    found = 0
    for bdf in list_devices(args.sysfs_root):
        parent = link_parent(args.sysfs_root, bdf)
        # A downstream port has one link: list the lowest address below it
        if parent is None or parent in seen:
            continue
        seen.add(parent)
        # This job does not change power/control. Only width 0 (no link
        # partner) is left out; link-check reports all other faults.
        if link_is_down(args.sysfs_root, bdf):
            print(
                "Note: {} is not listed: the link is down (current width "
                "0)".format(bdf),
                file=sys.stderr,
            )
            continue
        vendor_id, device_id = read_device_id(args.sysfs_root, bdf).split(":")
        print("bdf: {}".format(bdf))
        print("bdf_id: {}".format(to_id(bdf)))
        print("parent: {}".format(parent))
        print("vendor_id: {}".format(vendor_id))
        print("device_id: {}".format(device_id))
        print()
        found += 1
    if args.require_link and not found:
        raise PcieError(
            "no PCIe link with a link partner was found, but the has_pcie "
            "manifest entry says that the platform has PCIe"
        )
    return 0


def run_link_check(args):
    entries = load_expected_devices()
    bdf = args.device
    if not os.path.isdir(os.path.join(args.sysfs_root, bdf)):
        raise PcieError("{} is not on the PCI bus".format(bdf))
    device_id = read_device_id(args.sysfs_root, bdf)
    print("Device:   {} ({})".format(bdf, device_id))
    if args.id and device_id != args.id.lower():
        raise PcieError(
            "the device at {} is {}, not {}".format(bdf, device_id, args.id)
        )
    parent = link_parent(args.sysfs_root, bdf)
    if parent is None:
        raise PcieError("{} is not the lower end of a PCIe link".format(bdf))
    link = measure_link(args.sysfs_root, bdf, parent)
    speed, width, source, declared = link_expectation(
        entries, bdf, device_id, link
    )
    print("Parent:   {}".format(parent))
    print(
        "Maximum:  device {}, parent {}".format(
            format_link(link.max_speed, link.max_width),
            format_link(link.parent_speed, link.parent_width),
        )
    )
    print("Current:  {}".format(format_link(link.speed, link.width)))
    print("Expected: {} ({})".format(format_link(speed, width), source))
    if link.width < width or (declared and link.speed < speed):
        raise PcieError("the link is slower or narrower than expected")
    if link.speed < speed:
        # A device can lower the link speed to save power, for example
        # an idle GPU. Only a speed from an entry fails the check.
        print(
            "Note: the speed is lower than the computed maximum. This "
            "does not fail the check. To fail on speed, add an entry "
            "with SPEED:WIDTH for this device to {}.".format(EXPECTED_ENV)
        )
    print("PASS")
    return 0


# AER error counters


def parse_aer(text, total_name):
    """Return (total, ["NAME count", ...] of non-zero counters).

    An aer_dev_* file has "NAME count" lines and a labelled total line;
    an aer_rootport_total_err_* file (total_name None) is one number.
    """
    if total_name is None:
        return int(text), []
    total = None
    counters = []
    for line in text.splitlines():
        name, count = line.rsplit(None, 1)
        if name == total_name:
            total = int(count)
        elif int(count):
            counters.append("{} {}".format(name, int(count)))
    if total is None:
        raise ValueError("no {} line".format(total_name))
    return total, counters


def run_aer_check(args):
    totals = collections.OrderedDict(
        ((scope, kind), 0) for scope, kind, _, _ in AER_FILES
    )
    devices = 0
    failed = False
    for bdf in list_devices(args.sysfs_root):
        present = [
            aer
            for aer in AER_FILES
            if os.path.exists(os.path.join(args.sysfs_root, bdf, aer[2]))
        ]
        devices += bool(present)
        for scope, kind, name, total_name in present:
            try:
                total, counters = parse_aer(
                    read_attr(args.sysfs_root, bdf, name), total_name
                )
            except (OSError, ValueError) as exc:
                print("{}: cannot read {}: {}".format(bdf, name, exc))
                failed = True
                continue
            totals[scope, kind] += total
            if total:
                detail = ": " + ", ".join(counters) if counters else ""
                print(
                    "{}: {} {} errors {}{}".format(
                        bdf, scope, kind, total, detail
                    )
                )
                failed = failed or kind != "correctable"
    print(
        "Summary: {} devices with AER counters; device fatal {}, "
        "non-fatal {}, correctable {}; root port fatal {}, non-fatal {}, "
        "correctable {}".format(devices, *totals.values())
    )
    if not devices:
        raise PcieError(
            "no PCI device has AER counters (aer_dev_* files): the kernel "
            "or the PCIe controller does not report AER errors"
        )
    if failed:
        raise PcieError("fatal or non-fatal AER errors, or unreadable files")
    print("PASS")
    return 0


# Expected devices


def run_expected_resource(args):
    for entry in load_expected_devices().values():
        print("key: {}".format(entry.key))
        print("key_id: {}".format(to_id(entry.key)))
        print("count: {}".format(entry.count))
        print()
    return 0


def link_meets(sysfs_root, bdf, entry):
    """Print the link of bdf; return True when it meets the entry."""
    try:
        parent = link_parent(sysfs_root, bdf)
        if parent is None:
            print("{}: not the lower end of a PCIe link".format(bdf))
            return False
        link = measure_link(sysfs_root, bdf, parent)
    except (Unmeasurable, OSError) as exc:
        print("{}: not measured: {}".format(bdf, exc))
        return False
    print("{}: current {}".format(bdf, format_link(link.speed, link.width)))
    return link.speed >= entry.speed and link.width >= entry.width


def run_expected_check(args):
    entries = load_expected_devices()
    key = args.key.lower()
    if key not in entries:
        raise PcieError("{} has no entry {}".format(EXPECTED_ENV, key))
    entry = entries[key]
    if ADDRESS_RE.match(key):
        exists = os.path.isdir(os.path.join(args.sysfs_root, key))
        found = [key] if exists else []
    else:
        found = [
            bdf
            for bdf in list_devices(args.sysfs_root)
            if read_device_id(args.sysfs_root, bdf) == key
        ]
    print("Expected: {} device(s) {}".format(entry.count, key))
    print("Found:    {} ({})".format(len(found), " ".join(found) or "none"))
    if entry.speed is not None:
        print(
            "Link:     {} or better".format(
                format_link(entry.speed, entry.width)
            )
        )
        found = [
            bdf for bdf in found if link_meets(args.sysfs_root, bdf, entry)
        ]
        print(
            "Met:      {} ({})".format(len(found), " ".join(found) or "none")
        )
    if len(found) < entry.count:
        raise PcieError("fewer devices than expected")
    print("PASS")
    return 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sysfs-root",
        default=SYSFS_ROOT,
        help="directory of the PCI devices (default: %(default)s)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    sub = subparsers.add_parser(
        "link-resource", help="print one resource record per PCIe link"
    )
    sub.add_argument(
        "--require-link",
        action="store_true",
        help="fail when no link is listed",
    )
    sub.set_defaults(func=run_link_resource)

    sub = subparsers.add_parser(
        "link-check", help="check the speed and width of one link"
    )
    sub.add_argument(
        "--device", required=True, help="PCI address, e.g. 0000:01:00.0"
    )
    sub.add_argument(
        "--id", help="vendor:device ID that must be at the address"
    )
    sub.set_defaults(func=run_link_check)

    sub = subparsers.add_parser(
        "aer-check", help="check the AER error counters of all devices"
    )
    sub.set_defaults(func=run_aer_check)

    sub = subparsers.add_parser(
        "expected-resource",
        help="print one resource record per {} entry".format(EXPECTED_ENV),
    )
    sub.set_defaults(func=run_expected_resource)

    sub = subparsers.add_parser(
        "expected-check", help="check the devices of one entry"
    )
    sub.add_argument(
        "--key", required=True, help="vendor:device ID or PCI address"
    )
    sub.set_defaults(func=run_expected_check)

    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        return args.func(args)
    except (PcieError, OSError) as exc:
        print("FAIL: {}".format(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

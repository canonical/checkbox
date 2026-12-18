#!/usr/bin/env python3
# This file is part of Checkbox.
#
# Copyright 2026 Canonical Ltd.
#
# Checkbox is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 3,
# as published by the Free Software Foundation.
#
# Checkbox is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Checkbox.  If not, see <http://www.gnu.org/licenses/>.

"""Check that the Intel PMC core driver is bound to a device."""

import argparse
from pathlib import Path

DRIVER_DIR = Path("/sys/bus/platform/drivers/intel_pmc_core")
DEBUGFS_DIR = Path("/sys/kernel/debug/pmc_core")
PCH_BRIDGE_DIR = Path("/sys/bus/pci/devices/0000:00:1f.0")
# PCI class 0x0601xx: ISA bridge, i.e. the PCH LPC/eSPI controller
PCH_BRIDGE_CLASS_PREFIX = "0x0601"
CPUINFO = Path("/proc/cpuinfo")
CPU_FIELDS = ("vendor_id", "cpu family", "model", "model name")
TROUBLESHOOTING = """Troubleshooting:
 1. Compare the CPU family/model above with intel_pmc_core_ids in
    drivers/platform/x86/intel/pmc/core.c; if it is missing, try a
    newer or OEM kernel.
 2. Check probe errors: dmesg | grep -i pmc
 3. Check the module ships with this kernel: modinfo intel_pmc_core
 4. For S0ix debugging, see https://github.com/intel/S0ixSelftestTool"""


def get_bound_devices() -> "list[str]":
    """Return the names of the devices bound to intel_pmc_core."""
    if not DRIVER_DIR.is_dir():
        return []
    # Bound devices are symlinks such as "INT33A1:00" or
    # "intel_pmc_core.0"; "module" is the only other symlink.
    return sorted(
        entry.name
        for entry in DRIVER_DIR.iterdir()
        if entry.is_symlink() and entry.name != "module"
    )


def print_cpu_info() -> None:
    """Print the first CPU's identification, used to match the driver."""
    for line in CPUINFO.read_text().splitlines():
        if not line.strip():
            break
        key, _, value = line.partition(":")
        if key.strip() in CPU_FIELDS:
            print(f"{key.strip()}: {value.strip()}")


def has_pch_bridge() -> bool:
    """Return whether 00:1f.0 is a PCH ISA (LPC/eSPI) bridge."""
    class_path = PCH_BRIDGE_DIR / "class"
    if not class_path.is_file():
        print(f"{PCH_BRIDGE_DIR.name} not found")
        return False
    pci_class = class_path.read_text().strip()
    print(f"{PCH_BRIDGE_DIR.name} class: {pci_class}")
    return pci_class.startswith(PCH_BRIDGE_CLASS_PREFIX)


def detect() -> None:
    """Fail unless intel_pmc_core is bound to a device."""
    if not has_pch_bridge():
        print(
            f"Not applicable: expected a PCH ISA bridge (class "
            f"{PCH_BRIDGE_CLASS_PREFIX}xx) at {PCH_BRIDGE_DIR.name}"
        )
        return
    devices = get_bound_devices()
    if not devices:
        print_cpu_info()
        if DRIVER_DIR.is_dir():
            reason = "intel_pmc_core is loaded but not bound to any device"
        else:
            reason = "intel_pmc_core driver is not loaded"
        raise SystemExit(
            f"{reason}. It is required for low power idle analysis; "
            f"the CPU may not be supported by this kernel.\n{TROUBLESHOOTING}"
        )
    print(f"intel_pmc_core is bound to: {', '.join(devices)}")
    try:
        debugfs_available = DEBUGFS_DIR.is_dir()
    except PermissionError:
        debugfs_available = False
    if debugfs_available:
        print(f"{DEBUGFS_DIR} is available for low power idle analysis")
    else:
        print(f"{DEBUGFS_DIR} is not accessible (needs root and debugfs)")


def main(argv: "list[str] | None" = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command")
    subparsers.required = True
    subparsers.add_parser(
        "detect", help="check that intel_pmc_core is bound to a device"
    ).set_defaults(func=detect)
    args = parser.parse_args(argv)
    args.func()


if __name__ == "__main__":
    main()

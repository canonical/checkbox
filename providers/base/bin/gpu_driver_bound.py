#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# All rights reserved.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 3,
# as published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
"""Check that a GPU is bound to a kernel driver that can drive it."""

import argparse
import subprocess
from pathlib import Path

# Drivers that claim a device only to hand it to a VM or keep it unused
PLACEHOLDER_DRIVERS = ("vfio-pci", "pci-stub", "pciback")


def get_bound_driver(device: Path) -> str:
    try:
        return (device / "driver").resolve(strict=True).name
    except FileNotFoundError:
        return ""


def get_candidate_modules(device: Path) -> "list[str]":
    modalias = (device / "modalias").read_text().strip()
    # modprobe exits non-zero when no module matches the alias
    return subprocess.run(
        ["modprobe", "--resolve-alias", modalias],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        universal_newlines=True,
    ).stdout.split()


def is_module_loaded(module: str) -> bool:
    return Path("/sys/module", module.replace("-", "_")).is_dir()


def print_section(title: str, body: str) -> None:
    print(title)
    print("-" * len(title))
    print(body.rstrip())
    print()


def print_device_info(device: Path) -> None:
    lspci = subprocess.check_output(
        ["lspci", "-nnk", "-s", device.name], universal_newlines=True
    )
    print_section(f"lspci information about {device.name}", lspci)


def print_unbound_diagnostics(device: Path) -> None:
    bdf = device.name
    modules = get_candidate_modules(device)
    lines = [
        f"{module}: {'loaded' if is_module_loaded(module) else 'not loaded'}"
        for module in modules
    ]
    print_section(
        f"kernel modules declaring support for {bdf}",
        "\n".join(lines) or "(none)",
    )
    log = subprocess.check_output(
        ["journalctl", "--dmesg", "--boot", "--no-pager"],
        universal_newlines=True,
    )
    messages = [line for line in log.splitlines() if bdf in line]
    print_section(
        f"kernel log messages about {bdf}", "\n".join(messages) or "(none)"
    )


def check_driver_bound(path: str) -> None:
    device = Path("/sys" + path)
    print(f"Checking the kernel driver bound to {device}")
    print()
    if not device.is_dir():
        raise SystemExit(
            f"ERROR: {device} does not exist, the GPU is gone from the PCI "
            "bus. Check that it is not disabled in the BIOS or powered off."
        )
    print_device_info(device)
    driver = get_bound_driver(device)
    if not driver:
        print_unbound_diagnostics(device)
        raise SystemExit(
            f"ERROR: no kernel driver is bound to {device.name}. Check that "
            "a candidate module above is installed and loaded, and the "
            "kernel log for probe errors."
        )
    if driver in PLACEHOLDER_DRIVERS:
        raise SystemExit(
            f"ERROR: {device.name} is bound to {driver}, which only reserves "
            "the device (e.g. for VM passthrough) and cannot drive a GPU. "
            "Expected a GPU driver such as i915, xe, amdgpu or nvidia."
        )
    print(f"{device.name} is bound to the {driver} driver")


def main(argv: "list[str] | None" = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--path", required=True, help="sysfs path of the GPU, without /sys"
    )
    args = parser.parse_args(argv)
    check_driver_bound(args.path)


if __name__ == "__main__":
    main()

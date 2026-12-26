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
"""Sanity checks for the NVIDIA driver as shipped by Ubuntu."""

import argparse
import platform
import shutil
import subprocess
import time
from pathlib import Path

CANONICAL_SIGNER = "Canonical Ltd. Kernel Module Signing"
NVIDIA_PROC_GPUS = Path("/proc/driver/nvidia/gpus")


def print_section(title: str, body: str) -> None:
    print(title)
    print("-" * len(title))
    print(body.rstrip())
    print()


def get_module_field(field: str) -> str:
    try:
        return subprocess.check_output(
            ["modinfo", "-F", field, "nvidia"],
            stderr=subprocess.PIPE,
            universal_newlines=True,
        ).strip()
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or "").strip() or str(error)
        raise SystemExit(
            f"ERROR: could not read nvidia module {field} for kernel "
            f"{platform.release()}: {detail}"
        ) from None
    except FileNotFoundError:
        raise SystemExit(
            "ERROR: modinfo was not found; install kmod to check the "
            "nvidia module signature."
        ) from None


def check_module_signed() -> None:
    filename = get_module_field("filename")
    version = get_module_field("version")
    signer = get_module_field("signer")
    print(f"nvidia module file: {filename}")
    print(f"nvidia module version: {version}")
    print(f"nvidia module signer: {signer or '(none)'}")
    print(f"Expected signer: {CANONICAL_SIGNER}")
    print()
    if CANONICAL_SIGNER in signer:
        print("The nvidia module is signed by Canonical")
        return
    raise SystemExit(
        "ERROR: the nvidia module is not signed by Canonical. Expected it "
        f"to come from linux-modules-nvidia-{version.split('.')[0]}-"
        f"{platform.release()} (or its -open variant), not from a DKMS "
        "build (e.g. a module under updates/dkms)."
    )


def get_drivers_for_device(output: str, syspath: str) -> "list[str]":
    """
    Return the driver packages listed for syspath by `ubuntu-drivers devices`

    >>> out = '''== /sys/devices/pci0000:00/0000:01:00.0 ==
    ... modalias : pci:v000010DEd00001FB8sv00001028sd00000990bc03sc02i00
    ... driver   : nvidia-driver-580 - distro non-free recommended
    ... driver   : xserver-xorg-video-nouveau - distro free builtin
    ...
    ... == /sys/devices/pci0000:00/0000:02:00.0 ==
    ... driver   : nvidia-driver-470 - distro non-free
    ... '''
    >>> get_drivers_for_device(out, "/sys/devices/pci0000:00/0000:01:00.0")
    ['nvidia-driver-580', 'xserver-xorg-video-nouveau']
    >>> get_drivers_for_device(out, "/sys/devices/pci0000:00/0000:03:00.0")
    []
    """
    drivers: "list[str]" = []
    in_block = False
    for line in output.splitlines():
        if line.startswith("== ") and line.endswith(" =="):
            in_block = line[3:-3] == syspath
            continue
        key, _, value = line.partition(":")
        if in_block and key.strip() == "driver" and value.split():
            drivers.append(value.split()[0])
    return drivers


def check_driver_available(path: str) -> None:
    syspath = "/sys" + path
    print(f"Looking for nvidia-driver packages supporting {syspath}")
    print()
    output = subprocess.check_output(
        ["ubuntu-drivers", "devices"], universal_newlines=True
    )
    all_drivers = get_drivers_for_device(output, syspath)
    drivers = [d for d in all_drivers if d.startswith("nvidia-driver-")]
    if not drivers:
        print_section("ubuntu-drivers devices output", output)
        raise SystemExit(
            f"ERROR: no nvidia-driver package supports {syspath}: its "
            "modalias is not listed by any nvidia-driver package (packages "
            f"listed for it: {', '.join(all_drivers) or 'none'})."
        )
    print_section(
        "nvidia-driver packages supporting this device",
        "\n".join(sorted(drivers)),
    )


def is_boot_vga(device: Path) -> bool:
    try:
        return (device / "boot_vga").read_text().strip() == "1"
    except FileNotFoundError:
        # Only VGA class devices expose boot_vga, 3D controllers don't
        return False


def get_runtime_d3_status(bdf: str) -> str:
    """
    Return the "Runtime D3 status" the nvidia driver reports for this GPU,
    or an empty string if the driver doesn't report it
    """
    try:
        text = (NVIDIA_PROC_GPUS / bdf / "power").read_text()
    except FileNotFoundError:
        return ""
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "Runtime D3 status":
            return value.strip()
    return ""


def get_prime_mode() -> "str | None":
    # prime-select comes from nvidia-prime, which nvidia-driver-* only
    # recommends, so it may be missing
    if shutil.which("prime-select") is None:
        return None
    return subprocess.check_output(
        ["prime-select", "query"], universal_newlines=True
    ).strip()


def wait_for_runtime_suspend(device: Path, timeout: int) -> str:
    """
    Poll the runtime PM status of the device until it is suspended or the
    timeout expires, and return the last status read
    """
    status_file = device / "power" / "runtime_status"
    deadline = time.monotonic() + timeout
    while True:
        status = status_file.read_text().strip()
        if status == "suspended" or time.monotonic() >= deadline:
            return status
        time.sleep(1)


def print_runtime_pm_diagnostics(device: Path) -> None:
    control = (device / "power" / "control").read_text().strip()
    print(f"power/control: {control} (runtime PM needs 'auto')")
    print()
    nodes = sorted(str(node) for node in Path("/dev").glob("nvidia*"))
    # fuser returns 1 when no process holds the nodes, which is fine here
    fuser = subprocess.run(
        ["fuser", "-v"] + nodes,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
    )
    print_section(
        "processes keeping the GPU awake by holding NVIDIA device nodes",
        fuser.stdout or "(none)",
    )


def check_runtime_pm(path: str, timeout: int) -> None:
    device = Path("/sys" + path)
    print(f"Checking that {device} runtime suspends (RTD3) when idle")
    print()
    if is_boot_vga(device):
        print("This GPU is the boot VGA device and is expected to stay")
        print("active. Nothing to test.")
        return
    d3_status = get_runtime_d3_status(device.name)
    print(f"Runtime D3 status: {d3_status or '(not reported)'}")
    if not d3_status.startswith("Enabled"):
        print("The nvidia driver doesn't enable runtime D3 for this GPU.")
        print("Nothing to test.")
        return
    prime_mode = get_prime_mode()
    print(f"PRIME mode: {prime_mode or '(prime-select not installed)'}")
    if prime_mode is not None and prime_mode != "on-demand":
        print("PRIME is not in on-demand mode. Nothing to test.")
        return
    print(f"Waiting up to {timeout}s for the GPU to runtime suspend")
    status = wait_for_runtime_suspend(device, timeout)
    if status == "suspended":
        print("The GPU is runtime suspended.")
        return
    print()
    print_runtime_pm_diagnostics(device)
    raise SystemExit(
        f"ERROR: the GPU did not runtime suspend within {timeout}s, its "
        f"runtime_status is still '{status}'. Check the processes listed "
        "above."
    )


def main(argv: "list[str] | None" = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command")
    subparsers.required = True

    subparsers.add_parser(
        "module-signed",
        help="Check that the nvidia kernel module is signed by Canonical",
    )

    available = subparsers.add_parser(
        "driver-available",
        help="Check that an nvidia-driver package supports the GPU",
    )
    available.add_argument(
        "--path", required=True, help="sysfs path of the GPU, without /sys"
    )

    runtime_pm = subparsers.add_parser(
        "runtime-pm",
        help="Check that the GPU runtime suspends (RTD3) when idle",
    )
    runtime_pm.add_argument(
        "--path", required=True, help="sysfs path of the GPU, without /sys"
    )
    runtime_pm.add_argument(
        "--timeout",
        type=int,
        default=60,
        help="seconds to wait for the GPU to suspend (default: %(default)s)",
    )

    args = parser.parse_args(argv)
    if args.command == "module-signed":
        check_module_signed()
    elif args.command == "driver-available":
        check_driver_available(args.path)
    else:
        check_runtime_pm(args.path, args.timeout)


if __name__ == "__main__":
    main()

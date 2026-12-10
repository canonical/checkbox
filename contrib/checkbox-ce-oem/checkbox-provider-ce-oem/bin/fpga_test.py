#!/usr/bin/env python3
# This file is part of Checkbox.
#
# Copyright 2026 Canonical Ltd.
# Written by:
#   Isaac Yang <isaac.yang@canonical.com>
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
# along with Checkbox. If not, see <http://www.gnu.org/licenses/>.

"""
FPGA (programmable logic) load tests for Checkbox.

Two back ends load the FPGA:
- "fpgad": the fpgad snap. The tests use its own CLI only (on Ubuntu Core,
  AppArmor refuses D-Bus calls from unconfined clients). A load resets the
  fpga0 flags to 0, then loads a bitstream file (FPGA_BITSTREAM).
- "deb": the dfx-mgr deb (dfx-mgr-client) and, if installed, xmutil.

A test never passes on an exit code alone (xmutil exits 0 when it fails):
it also reads the package slot, the overlay status and path, the fpga0
state and the new kernel log lines.
"""

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

FPGA0 = "/sys/class/fpga_manager/fpga0"
OVERLAYS = "/sys/kernel/config/device-tree/overlays"
BAD_KERNEL_LINE = re.compile(
    r"Oops|Internal error|[Ff]irmware load .* failed|"
    r"Direct firmware load .* failed"
)


def run(cmd):
    """Run cmd and return (exit code, stdout+stderr)."""
    print("$ " + " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
        )
    except FileNotFoundError:
        print("command not found: {}".format(cmd[0]))
        return 127, ""
    print(proc.stdout.rstrip())
    return proc.returncode, proc.stdout


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def detect_backend():
    """Return "fpgad" if the fpgad snap is installed, else "deb" if
    dfx-mgr-client exists, else "none"."""
    if (
        shutil.which("snap")
        and subprocess.call(
            ["snap", "list", "fpgad"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        == 0
    ):
        return "fpgad"
    if shutil.which("dfx-mgr-client"):
        return "deb"
    return "none"


def fpga_state():
    return read(os.path.join(FPGA0, "state")), read(
        os.path.join(FPGA0, "flags")
    )


def parse_packages(text):
    """Return {accelerator: slotLoc} from a "-listPackage" table."""
    packages = {}
    for line in text.splitlines():
        tokens = line.split()
        if len(tokens) >= 5 and tokens[0].isdigit():
            packages[tokens[-1]] = tokens[3]
    return packages


def list_packages():
    _, out = run(["dfx-mgr-client", "-listPackage"])
    return parse_packages(out)


def loaded_package(packages):
    for name, slot in packages.items():
        if slot == "0":
            return name
    return None


def overlays(package):
    """Return [(folder, status, path)] of the overlays of package."""
    result = []
    for folder in sorted(glob.glob(os.path.join(OVERLAYS, package + "*"))):
        result.append(
            (
                os.path.basename(folder),
                read(os.path.join(folder, "status")),
                read(os.path.join(folder, "path")),
            )
        )
    return result


def kernel_log():
    return subprocess.run(
        ["dmesg"], stdout=subprocess.PIPE, universal_newlines=True
    ).stdout.splitlines()


def bad_kernel_lines(before, after):
    old = set(before)
    return [
        line
        for line in after
        if line not in old and BAD_KERNEL_LINE.search(line)
    ]


class Checker:
    def __init__(self):
        self.failures = []

    def check(self, ok, message):
        print(("PASS: " if ok else "FAIL: ") + message)
        if not ok:
            self.failures.append(message)

    def result(self):
        if self.failures:
            print("\n{} check(s) failed".format(len(self.failures)))
            return 1
        print("\nAll checks passed")
        return 0


def check_loaded(c, package):
    """Package in slot 0, its overlay applied with a path, fpga0 operating."""
    c.check(
        list_packages().get(package) == "0",
        "{} is in slot 0".format(package),
    )
    ovl = overlays(package)
    c.check(
        any(status == "applied" and path for _, status, path in ovl),
        "overlay of {} applied with a path: {}".format(package, ovl),
    )
    state, _ = fpga_state()
    c.check(state == "operating", "fpga0 state is operating: " + state)


def check_unloaded(c, package):
    c.check(
        list_packages().get(package) != "0",
        "{} is not in slot 0".format(package),
    )
    ovl = overlays(package)
    c.check(not ovl, "no overlay of {}: {}".format(package, ovl))


def package_under_test(c):
    package = os.environ.get("FPGA_PACKAGE") or loaded_package(list_packages())
    c.check(
        bool(package),
        "package under test: {} (FPGA_PACKAGE or the package in slot 0)"
        "".format(package),
    )
    return package


def fpgad_load(c, bitstream):
    """Remove the loaded bitstream, reset the fpga0 flags to 0, then load
    the bitstream with fpgad."""
    before = kernel_log()
    # fpgad with dfx-mgr refuses a second load while slot 0 is in use;
    # without dfx-mgr nothing is removed, so the exit code is not checked
    run(["fpgad", "remove", "bitstream"])
    rc, _ = run(["fpgad", "set", "flags", "0"])
    c.check(rc == 0, "fpgad set flags 0 exit code is 0")
    rc, _ = run(["fpgad", "load", "bitstream", bitstream])
    c.check(rc == 0, "fpgad load bitstream exit code is 0")
    after = kernel_log()
    state, flags = fpga_state()
    c.check(state == "operating", "fpga0 state is operating: " + state)
    c.check(flags == "0", "fpga0 flags are 0: " + flags)
    name = os.path.basename(bitstream)
    old = set(before)
    c.check(
        any("writing " + name in line for line in after if line not in old),
        "kernel log shows fpga0 writing " + name,
    )
    bad = bad_kernel_lines(before, after)
    c.check(not bad, "no Oops or firmware error in kernel log: {}".format(bad))


def tool_ready(args):
    c = Checker()
    backend = detect_backend()
    c.check(backend != "none", "FPGA tool found: " + backend)
    if backend == "deb":
        _, out = run(["systemctl", "is-active", "dfx-mgr.service"])
        c.check(out.strip() == "active", "dfx-mgr.service is active")
    elif backend == "fpgad":
        rc, out = run(["fpgad", "status"])
        c.check(rc == 0 and "fpga0" in out, "fpgad status lists fpga0")
        _, out = run(["snap", "connections", "fpgad"])
        # provider-content is optional: a bitstream provider snap fills it
        missing = [
            line.split()[1]
            for line in out.splitlines()[1:]
            if len(line.split()) >= 3
            and line.split()[1].startswith("fpgad:")
            and line.split()[1] != "fpgad:provider-content"
            and line.split()[2] == "-"
        ]
        c.check(
            not missing, "fpgad plugs connected, missing: {}".format(missing)
        )
    return c.result()


def fpga_manager(args):
    c = Checker()
    c.check(os.path.isdir(FPGA0), FPGA0 + " exists")
    state, flags = fpga_state()
    print("fpga0 state: {}, flags: {}".format(state, flags))
    c.check(
        bool(state) and "error" not in state,
        "fpga0 state is not an error: " + state,
    )
    return c.result()


def default_loaded(args):
    c = Checker()
    backend = detect_backend()
    if backend == "deb":
        package = loaded_package(list_packages())
        c.check(bool(package), "a package is in slot 0: {}".format(package))
        if package:
            check_loaded(c, package)
    else:
        if backend == "fpgad":
            run(["fpgad", "status"])
        state, _ = fpga_state()
        c.check(state == "operating", "fpga0 state is operating: " + state)
    return c.result()


def unload_load(args):
    c = Checker()
    package = package_under_test(c)
    if not package:
        return c.result()
    try:
        before = kernel_log()
        run(["dfx-mgr-client", "-unloadByName", package])
        check_unloaded(c, package)
        run(["dfx-mgr-client", "-loadByName", package])
        check_loaded(c, package)
        bad = bad_kernel_lines(before, kernel_log())
        c.check(
            not bad, "no Oops or firmware error in kernel log: {}".format(bad)
        )
    finally:
        if list_packages().get(package) != "0":
            run(["dfx-mgr-client", "-loadByName", package])
    return c.result()


def xmutil_cycle(args):
    c = Checker()
    package = package_under_test(c)
    if not package:
        return c.result()
    try:
        run(["xmutil", "unloadapp"])
        check_unloaded(c, package)
        run(["xmutil", "loadapp", package])
        check_loaded(c, package)
    finally:
        if list_packages().get(package) != "0":
            run(["dfx-mgr-client", "-loadByName", package])
    return c.result()


def load_bitstream(args):
    c = Checker()
    c.check(
        os.path.isfile(args.bitstream),
        "bitstream file exists: " + args.bitstream,
    )
    if not c.failures:
        fpgad_load(c, args.bitstream)
    return c.result()


def normal_user_denied(args):
    c = Checker()
    c.check(
        os.geteuid() != 0,
        "runs as a normal user (uid {})".format(os.geteuid()),
    )
    backend = detect_backend()
    if backend == "deb":
        rc, _ = run(["dfx-mgr-client", "-listPackage"])
        c.check(rc != 0, "dfx-mgr refuses a normal user")
    elif backend == "fpgad":
        _, flags = fpga_state()
        # write the current value back: the FPGA does not change
        rc, _ = run(["fpgad", "set", "flags", flags])
        c.check(
            rc != 0, "fpgad refuses to write fpga0 flags for a normal user"
        )
        c.check(fpga_state()[1] == flags, "fpga0 flags did not change")
    else:
        c.check(False, "FPGA tool found")
    return c.result()


def bad_input(args):
    c = Checker()
    backend = detect_backend()
    state_before, _ = fpga_state()
    if backend == "deb":
        package = loaded_package(list_packages())
        rc, _ = run(["dfx-mgr-client", "invalidCommand"])
        c.check(rc != 0, "dfx-mgr-client rejects an unknown command")
        rc, _ = run(["dfx-mgr-client", "-loadByName", "no-such-package"])
        c.check(rc != 0, "dfx-mgr-client rejects an unknown package")
        _, out = run(["systemctl", "is-active", "dfx-mgr.service"])
        c.check(out.strip() == "active", "dfx-mgr.service is still active")
        c.check(
            loaded_package(list_packages()) == package,
            "package in slot 0 did not change: {}".format(package),
        )
    elif backend == "fpgad":
        missing = os.path.join(
            os.path.dirname(args.bitstream), "does-not-exist.bit.bin"
        )
        rc, _ = run(["fpgad", "load", "bitstream", missing])
        c.check(rc != 0, "fpgad rejects a missing bitstream file")
    else:
        c.check(False, "FPGA tool found")
    state, _ = fpga_state()
    c.check(
        "error" not in state,
        "fpga0 state is not left in error: {} (before: {})".format(
            state, state_before
        ),
    )
    if backend == "fpgad":
        print("\nLoad the bitstream again to restore the FPGA:")
        fpgad_load(c, args.bitstream)
    return c.result()


def resource(args):
    print("backend: " + detect_backend())
    print("bitstream_set: {}".format(bool(os.environ.get("FPGA_BITSTREAM"))))
    print("xmutil: {}".format(bool(shutil.which("xmutil"))))
    print()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = parser.add_subparsers(dest="test", required=True)
    for name, func in (
        ("resource", resource),
        ("tool-ready", tool_ready),
        ("fpga-manager", fpga_manager),
        ("default-loaded", default_loaded),
        ("unload-load", unload_load),
        ("xmutil-cycle", xmutil_cycle),
        ("load-bitstream", load_bitstream),
        ("normal-user-denied", normal_user_denied),
        ("bad-input", bad_input),
    ):
        p = sub.add_parser(name)
        p.set_defaults(func=func)
        if name in ("load-bitstream", "bad-input"):
            p.add_argument(
                "--bitstream", default=os.environ.get("FPGA_BITSTREAM", "")
            )
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

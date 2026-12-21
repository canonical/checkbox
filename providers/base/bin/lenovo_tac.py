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
"""
Tests for the Lenovo Trusted AI Controller (TAC) secure element.

The TAC is reached through the Lenovo "Other Mode" WMI interface, method
ID 99 "GetDataByPackage". The lenovo-wmi-other kernel driver exposes it
as /dev/tacN (Ubuntu linux-iot SAUCE patch).

One write() sends a 1-100 byte request, one read() on the same open file
returns <le32 DataSize><Data>. GET_VERSION returns <le16 base><le16 spec>:
base 1 is an LA1 TAC (key commands 0xCA-0xCE), base 3 is an LA3 TAC
(only clear/enable commands, no key read-back). For every other
command, Data[0] is a status byte (0x00 means success).

A TAC holds up to 8 keys, addressed by key handles 0x8000-0x8007.
PROVISION always takes handle 0x8000; the EC selects a free key and
returns its handle. To test one handle, the lifecycle provisions
throw-away keys until the EC returns that handle, and then clears only
the handles that it created.

GET_KEY locks itself until the next boot after 10 wrong passwords, so
the tests never send GET_KEY with a password that can be wrong.

Handles that hold production keys can be excluded with the environment
variable LENOVO_TAC_IGNORE_HANDLES, a list of "tacN:0x800X" (one node) or
"0x800X" (all nodes) separated by spaces or commas.
"""

import argparse
import contextlib
import os
import re
import struct
import sys
from pathlib import Path

DEV_DIR = Path("/dev")
CHARDEV_GLOB = "tac[0-9]*"
IGNORE_ENV = "LENOVO_TAC_IGNORE_HANDLES"

TAC_BASES = {1: "LA1", 3: "LA3"}

CMD_GET_VERSION = 0x5A
CMD_PROVISION = 0xCA
CMD_GET_KEY = 0xCB
CMD_GET_ID = 0xCC
CMD_CLEAR_KEY = 0xCD

HANDLE_FIRST = 0x8000
HANDLE_LAST = 0x8007
HANDLES = range(HANDLE_FIRST, HANDLE_LAST + 1)
PASSWORD_LEN = 32
ID_LEN = 16
KEY_LEN = 32
MAX_REQUEST = 100
READ_SIZE = 4 + 4096


def find_nodes():
    return sorted(DEV_DIR.glob(CHARDEV_GLOB))


def check_interface():
    nodes = find_nodes()
    if not nodes:
        raise SystemExit(
            "FAIL: no /dev/tac* node; the lenovo_wmi_other driver is not "
            "bound or the kernel lacks the TAC (GetDataByPackage) support"
        )
    for node in nodes:
        print("Found TAC node: {}".format(node))
    print("PASS: TAC interface is available")


def node_path(node):
    """Map "tac0" to /dev/tac0; an absolute path is kept as it is."""
    return DEV_DIR / node


def transact(request, node):
    """Send one request to the TAC and return the response payload."""
    if not 1 <= len(request) <= MAX_REQUEST:
        raise ValueError("request must be 1-{} bytes".format(MAX_REQUEST))
    fd = os.open(node_path(node), os.O_RDWR)
    try:
        os.write(fd, bytes(request))
        raw = os.read(fd, READ_SIZE)
    finally:
        os.close(fd)
    if len(raw) < 4:
        raise SystemExit("FAIL: short response ({} bytes)".format(len(raw)))
    (size,) = struct.unpack_from("<I", raw)
    data = raw[4:]
    if size != len(data):
        raise SystemExit(
            "FAIL: DataSize {} does not match payload length {}".format(
                size, len(data)
            )
        )
    return data


def handle_request(cmd, handle, extra=b""):
    if handle not in HANDLES:
        raise ValueError("handle must be 0x8000-0x8007")
    return bytes([cmd]) + struct.pack("<H", handle) + extra


def get_version(node):
    """Return the TAC hardware base name (LA1/LA3) and the spec version."""
    data = transact(bytes([CMD_GET_VERSION]), node)
    print("GET_VERSION payload: {}".format(data.hex(" ")))
    if len(data) != 4:
        raise SystemExit("FAIL: version payload must be 4 bytes")
    base, spec = struct.unpack("<HH", data)
    name = TAC_BASES.get(base)
    print(
        "TAC hardware base: {} ({}), interface spec 1.{}".format(
            base, name or "unknown", spec
        )
    )
    if name is None:
        raise SystemExit("FAIL: unknown TAC hardware base {}".format(base))
    return name, spec


def require_la1(node):
    name, _ = get_version(node)
    if name != "LA1":
        raise SystemExit(
            "FAIL: {} TAC has no key read-back commands; this test needs "
            "an LA1 TAC".format(name)
        )


def get_id(handle, node):
    """Return the ID stored in a handle, or None if the handle is empty."""
    data = transact(handle_request(CMD_GET_ID, handle), node)
    if data and data[0] == 0 and len(data) >= 1 + ID_LEN:
        return data[1:][:ID_LEN]
    return None


def get_key(handle, password, node):
    data = transact(handle_request(CMD_GET_KEY, handle, password), node)
    if data and data[0] == 0 and len(data) >= 1 + KEY_LEN:
        return data[1:][:KEY_LEN]
    return None


def provision(password, ident, node):
    data = transact(
        handle_request(CMD_PROVISION, HANDLE_FIRST, password + ident), node
    )
    if not data:
        raise SystemExit("FAIL: empty PROVISION response")
    if data[0] == 0x80:
        raise SystemExit("FAIL: PROVISION: no free key (0x80)")
    if data[0] != 0 or len(data) < 3:
        raise SystemExit(
            "FAIL: PROVISION failed, status 0x{:02x} (0x81 also means that "
            "the BIOS sees the TAC as not ready)".format(data[0])
        )
    (got,) = struct.unpack_from("<H", data, 1)
    if got not in HANDLES:
        raise SystemExit(
            "FAIL: PROVISION returned handle 0x{:04x}".format(got)
        )
    return got


def clear_key(handle, node):
    data = transact(handle_request(CMD_CLEAR_KEY, handle), node)
    return bool(data) and data[0] == 0


def show_id(handle, node):
    require_la1(node)
    ident = get_id(handle, node)
    if ident is None:
        print("Handle 0x{:04x}: empty".format(handle))
    else:
        print("Handle 0x{:04x}: ID {}".format(handle, ident.hex()))


def verify_handle(handle, password, ident, node):
    key = get_key(handle, password, node)
    if key is None:
        raise SystemExit("FAIL: GET_KEY failed after provisioning")
    if key == bytes(KEY_LEN):
        raise SystemExit("FAIL: GET_KEY returned an all-zero key")
    if get_key(handle, password, node) != key:
        raise SystemExit("FAIL: GET_KEY is not stable across reads")
    print("GET_KEY returned a stable {}-byte key".format(len(key)))
    if get_id(handle, node) != ident:
        raise SystemExit("FAIL: GET_ID does not match provisioned ID")
    print("GET_ID matches the provisioned ID")


def lifecycle(node, handle):
    """Provision, read back and clear one key handle (destructive)."""
    require_la1(node)
    if get_id(handle, node) is not None:
        raise SystemExit(
            "FAIL: handle 0x{0:04x} of {1} already holds a key; add "
            "'{1}:0x{0:04x}' to {2} if it is a production key".format(
                handle, Path(node).name, IGNORE_ENV
            )
        )
    created = []
    try:
        for _ in HANDLES:
            password = os.urandom(PASSWORD_LEN)
            ident = os.urandom(ID_LEN)
            got = provision(password, ident, node)
            print("Provisioned key, handle 0x{:04x}".format(got))
            if got in created:
                raise SystemExit(
                    "FAIL: handle 0x{:04x} returned twice".format(got)
                )
            created.append(got)
            if got == handle:
                verify_handle(handle, password, ident, node)
                break
        else:
            raise SystemExit(
                "FAIL: the EC never returned handle 0x{:04x}".format(handle)
            )
    finally:
        failed = [h for h in created if not clear_key(h, node)]
    if failed:
        raise SystemExit(
            "FAIL: CLEAR_KEY failed for {}".format(
                ", ".join("0x{:04x}".format(h) for h in failed)
            )
        )
    left = [h for h in created if get_id(h, node) is not None]
    if left:
        raise SystemExit(
            "FAIL: handle(s) {} still hold an ID after CLEAR_KEY".format(
                ", ".join("0x{:04x}".format(h) for h in left)
            )
        )
    print(
        "PASS: TAC key lifecycle on {} handle 0x{:04x} completed".format(
            Path(node).name, handle
        )
    )


def parse_ignore(text):
    """Return a set of (node or None, handle) from the ignore list."""
    ignored = set()
    for token in re.split(r"[\s,]+", text.strip()):
        if not token:
            continue
        node, _, handle = token.rpartition(":")
        if node and not re.fullmatch(r"tac\d+", node):
            raise ValueError("bad node in {}: '{}'".format(IGNORE_ENV, token))
        try:
            value = int(handle, 16)
        except ValueError:
            value = None
        if value not in HANDLES:
            raise ValueError(
                "bad handle in {}: '{}'".format(IGNORE_ENV, token)
            )
        ignored.add((node or None, value))
    return ignored


def base_of(node):
    try:
        with contextlib.redirect_stdout(sys.stderr):
            return get_version(node)[0]
    except (SystemExit, OSError, ValueError) as exc:
        print("{}: {}".format(node, exc), file=sys.stderr)
        return "unknown"


def resource():
    """Print one record per TAC node and handle that is not ignored."""
    try:
        ignored = parse_ignore(os.environ.get(IGNORE_ENV, ""))
    except ValueError as exc:
        raise SystemExit("FAIL: {}".format(exc))
    for path in find_nodes():
        node = path.name
        base = base_of(path)
        for handle in HANDLES:
            if (None, handle) in ignored or (node, handle) in ignored:
                print(
                    "{} handle 0x{:04x}: ignored".format(node, handle),
                    file=sys.stderr,
                )
                continue
            print("node: {}".format(node))
            print("handle: 0x{:04x}".format(handle))
            print("base: {}".format(base))
            print()


def parse_handle(value):
    handle = int(value, 0)
    if handle not in HANDLES:
        raise argparse.ArgumentTypeError("handle must be 0x8000-0x8007")
    return handle


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    sub.add_parser("check-interface", help="check that /dev/tacN exists")
    sub.add_parser("resource", help="print TAC nodes and handles")
    for name, text in (
        ("version", "query the TAC hardware base and spec"),
        ("get-id", "read the ID stored in a handle"),
        ("lifecycle", "provision/read/clear one handle (destructive)"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--node", default="tac0", help="default: tac0")
        if name != "version":
            p.add_argument("--handle", type=parse_handle, default=HANDLE_FIRST)
    args = parser.parse_args(argv)

    if args.command == "check-interface":
        check_interface()
    elif args.command == "resource":
        resource()
    elif args.command == "version":
        get_version(node_path(args.node))
    elif args.command == "get-id":
        show_id(args.handle, node_path(args.node))
    elif args.command == "lifecycle":
        lifecycle(node_path(args.node), args.handle)


if __name__ == "__main__":
    sys.exit(main())

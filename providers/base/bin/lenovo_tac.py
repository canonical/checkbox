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

Code layout:

- TacNode: one /dev/tacN device. It sends a request and reads the
  <le32 DataSize><Data> response, and sends GET_VERSION. This part is the
  same for all TAC hardware bases.
- Tac: one subclass for each hardware base (LA1, LA3, ...). GET_VERSION
  returns the base ID, and Tac.probe() selects the subclass. Each subclass
  keeps the values of its spec (handles, command codes, lengths, status
  values) as class attributes.
- ClearableTac: a base with the clear commands (clear one key, clear
  all keys). LA3 has only these and Enable GenKey.
- KeyStoreTac: a ClearableTac with the key commands (provision, read the
  key, read the ID). Only these bases get the key lifecycle test.
- KeyLifecycle: the destructive key test.

To add a new base, add a subclass of Tac, ClearableTac or KeyStoreTac
(the one with the commands of the base) and set BASE_ID, NAME and the
values of its spec.
The subclass registers itself; no other code changes.

PROVISION cannot select the handle: the EC selects a free key and
returns its handle. To test one handle, KeyLifecycle provisions
throw-away keys until the EC returns that handle, and then clears only
the handles that it created. GET_KEY locks itself until the next boot
after 10 wrong passwords, so the test never sends GET_KEY with a password
that can be wrong.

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

IGNORE_ENV = "LENOVO_TAC_IGNORE_HANDLES"


class TacError(Exception):
    """A TAC check failed. main() reports it as "FAIL: <message>"."""


class TacNode:
    """One /dev/tacN character device (WMI method 99, GetDataByPackage)."""

    DEV_DIR = Path("/dev")
    GLOB = "tac[0-9]*"
    MAX_REQUEST = 100
    READ_SIZE = 4 + 4096
    CMD_GET_VERSION = 0x5A

    def __init__(self, node):
        """node is a name such as "tac0" or an absolute path."""
        self.path = self.DEV_DIR / node

    @property
    def name(self):
        return self.path.name

    def __str__(self):
        return str(self.path)

    @classmethod
    def find(cls):
        return [cls(path) for path in sorted(cls.DEV_DIR.glob(cls.GLOB))]

    def transact(self, request):
        """Send one request and return the Data[] of the response."""
        if not 1 <= len(request) <= self.MAX_REQUEST:
            raise ValueError(
                "request must be 1-{} bytes".format(self.MAX_REQUEST)
            )
        # The ABI needs exactly one write() and one read() on one open file
        fd = os.open(self.path, os.O_RDWR)
        try:
            os.write(fd, bytes(request))
            raw = os.read(fd, self.READ_SIZE)
        finally:
            os.close(fd)
        if len(raw) < 4:
            raise TacError("short response ({} bytes)".format(len(raw)))
        (size,) = struct.unpack_from("<I", raw)
        data = raw[4:]
        if size != len(data):
            raise TacError(
                "DataSize {} does not match payload length {}".format(
                    size, len(data)
                )
            )
        return data

    def read_version(self):
        """Return (base ID, spec minor version) from GET_VERSION."""
        data = self.transact(bytes([self.CMD_GET_VERSION]))
        print("GET_VERSION payload: {}".format(data.hex(" ")))
        if len(data) != 4:
            raise TacError("version payload must be 4 bytes")
        return struct.unpack("<HH", data)


class Tac:
    """A TAC hardware base. Subclasses with a BASE_ID register themselves."""

    BASE_ID = None
    NAME = None
    # The key handles of the base. Each base with a BASE_ID must set it.
    HANDLES = None

    _bases = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.BASE_ID is None:
            return
        if cls.HANDLES is None:
            raise TypeError("TAC base {} has no HANDLES".format(cls.BASE_ID))
        if cls.BASE_ID in Tac._bases:
            raise TypeError("TAC base {} is defined twice".format(cls.BASE_ID))
        Tac._bases[cls.BASE_ID] = cls

    def __init__(self, node, spec):
        self.node = node
        self.spec = spec

    @classmethod
    def probe(cls, node):
        """Return the Tac subclass instance for the base of node."""
        base_id, spec = node.read_version()
        impl = cls._bases.get(base_id)
        print(
            "TAC hardware base: {} ({}), interface spec 1.{}".format(
                base_id, impl.NAME if impl else "unknown", spec
            )
        )
        if impl is None:
            raise TacError("unknown TAC hardware base {}".format(base_id))
        return impl(node, spec)

    @classmethod
    def known_handles(cls):
        """Return the key handles of all the registered bases."""
        handles = set()
        for impl in cls._bases.values():
            handles.update(impl.HANDLES)
        return handles

    def check_handle(self, handle):
        if handle not in self.HANDLES:
            raise TacError(
                "handle 0x{:04x} is not valid for {}, use {}".format(
                    handle, self.NAME, _range(self.HANDLES)
                )
            )


class ClearableTac(Tac):
    """A base with the clear commands. Subclasses set the values below."""

    CMD_CLEAR_KEY = None
    CMD_CLEAR_ALL = None
    STATUS_OK = 0x00

    def _send(self, cmd, handle=None, extra=b""):
        request = bytes([cmd])
        if handle is not None:
            request += struct.pack("<H", handle)
        return self.node.transact(request + extra)

    def _ok(self, data):
        return bool(data) and data[0] == self.STATUS_OK

    def clear_key(self, handle):
        """Clear one key handle. Return True on success."""
        self.check_handle(handle)
        return self._ok(self._send(self.CMD_CLEAR_KEY, handle))

    def clear_all(self):
        """Clear all the key handles (destructive). Return True on success."""
        return self._ok(self._send(self.CMD_CLEAR_ALL))


class KeyStoreTac(ClearableTac):
    """A base with the key commands. Subclasses set the values below."""

    CMD_PROVISION = None
    CMD_GET_KEY = None
    CMD_GET_ID = None
    PROVISION_HANDLE = None
    PASSWORD_LEN = None
    ID_LEN = None
    KEY_LEN = None
    # The PROVISION status codes of the spec: {code: meaning}
    PROVISION_STATUS = {}

    def _payload(self, data, length):
        """Return Data[1..length] on success, else None."""
        if data and data[0] == self.STATUS_OK and len(data) > length:
            return data[1:][:length]
        return None

    def get_id(self, handle):
        """Return the ID stored in a handle, or None if it is empty."""
        self.check_handle(handle)
        return self._payload(self._send(self.CMD_GET_ID, handle), self.ID_LEN)

    def get_key(self, handle, password):
        self.check_handle(handle)
        data = self._send(self.CMD_GET_KEY, handle, password)
        return self._payload(data, self.KEY_LEN)

    def provision(self, password, ident):
        """Store a new key and return the handle that the EC selected."""
        data = self._send(
            self.CMD_PROVISION, self.PROVISION_HANDLE, password + ident
        )
        if not data:
            raise TacError("empty PROVISION response")
        status = data[0]
        if status != self.STATUS_OK:
            raise TacError(
                "PROVISION failed, status 0x{:02x} ({})".format(
                    status,
                    self.PROVISION_STATUS.get(status, "not in the spec"),
                )
            )
        if len(data) < 3:
            raise TacError(
                "short PROVISION response ({} bytes)".format(len(data))
            )
        (handle,) = struct.unpack_from("<H", data, 1)
        if handle not in self.HANDLES:
            raise TacError("PROVISION returned handle 0x{:04x}".format(handle))
        return handle


class TacLA1(KeyStoreTac):
    """LA1 base: TAC Security Software Interface Spec v1.2.2, section 3."""

    BASE_ID = 1
    NAME = "LA1"
    # 0x8000-0x8007, both ends included
    HANDLES = range(0x8000, 0x8007 + 1)
    CMD_PROVISION = 0xCA
    CMD_GET_KEY = 0xCB
    CMD_GET_ID = 0xCC
    CMD_CLEAR_KEY = 0xCD
    CMD_CLEAR_ALL = 0xCE
    PROVISION_HANDLE = 0x8000
    PASSWORD_LEN = 32
    ID_LEN = 16
    KEY_LEN = 32
    PROVISION_STATUS = {
        0x00: "success",
        0x80: "no free key available",
        # The spec says only "other fail". The BIOS also returns 0x81 when
        # it sees the TAC as not ready.
        0x81: "other fail; also returned when the BIOS sees the TAC as "
        "not ready",
    }


class TacLA3(ClearableTac):
    """LA3 base: spec v1.2.2, section 2. No command reads a key back."""

    BASE_ID = 3
    NAME = "LA3"
    # 0x8000-0x8007, both ends included (Clear Key, section 2)
    HANDLES = range(0x8000, 0x8007 + 1)
    CMD_CLEAR_KEY = 0x30
    CMD_CLEAR_ALL = 0x31
    CMD_ENABLE_GENKEY = 0x32

    def enable_genkey(self):
        """Send Enable GenKey. Return True on success."""
        return self._ok(self._send(self.CMD_ENABLE_GENKEY))


def key_store(node):
    tac = Tac.probe(node)
    if not isinstance(tac, KeyStoreTac):
        raise TacError(
            "{} TAC has no key read-back commands; this test needs a TAC "
            "with a key store, such as LA1".format(tac.NAME)
        )
    return tac


class KeyLifecycle:
    """Provision, read back and clear one key handle (destructive)."""

    def __init__(self, tac, handle):
        tac.check_handle(handle)
        self.tac = tac
        self.handle = handle
        self.created = []

    def run(self):
        tac, handle = self.tac, self.handle
        if tac.get_id(handle) is not None:
            raise TacError(
                "handle 0x{0:04x} of {1} already holds a key; add "
                "'{1}:0x{0:04x}' to {2} if it is a production key".format(
                    handle, tac.node.name, IGNORE_ENV
                )
            )
        try:
            self._provision_target()
        finally:
            failed = [h for h in self.created if not tac.clear_key(h)]
        if failed:
            raise TacError("CLEAR_KEY failed for {}".format(_hex(failed)))
        left = [h for h in self.created if tac.get_id(h) is not None]
        if left:
            raise TacError(
                "handle(s) {} still hold an ID after CLEAR_KEY".format(
                    _hex(left)
                )
            )
        print(
            "PASS: TAC key lifecycle on {} handle 0x{:04x} completed".format(
                tac.node.name, handle
            )
        )

    def _provision_target(self):
        tac = self.tac
        for _ in tac.HANDLES:
            password = os.urandom(tac.PASSWORD_LEN)
            ident = os.urandom(tac.ID_LEN)
            got = tac.provision(password, ident)
            print("Provisioned key, handle 0x{:04x}".format(got))
            if got in self.created:
                raise TacError("handle 0x{:04x} returned twice".format(got))
            self.created.append(got)
            if got == self.handle:
                self._verify(password, ident)
                return
        raise TacError(
            "the EC never returned handle 0x{:04x}".format(self.handle)
        )

    def _verify(self, password, ident):
        tac, handle = self.tac, self.handle
        key = tac.get_key(handle, password)
        if key is None:
            raise TacError("GET_KEY failed after provisioning")
        if key == bytes(len(key)):
            raise TacError("GET_KEY returned an all-zero key")
        if tac.get_key(handle, password) != key:
            raise TacError("GET_KEY is not stable across reads")
        print("GET_KEY returned a stable {}-byte key".format(len(key)))
        if tac.get_id(handle) != ident:
            raise TacError("GET_ID does not match provisioned ID")
        print("GET_ID matches the provisioned ID")


def _range(handles):
    return "0x{:04x}-0x{:04x}".format(handles[0], handles[-1])


def _hex(handles):
    return ", ".join("0x{:04x}".format(h) for h in handles)


def check_interface():
    nodes = TacNode.find()
    if not nodes:
        raise TacError(
            "no /dev/tac* node; the lenovo_wmi_other driver is not "
            "bound or the kernel lacks the TAC (GetDataByPackage) support"
        )
    for node in nodes:
        print("Found TAC node: {}".format(node))
    print("PASS: TAC interface is available")


def show_id(node, handle):
    ident = key_store(node).get_id(handle)
    if ident is None:
        print("Handle 0x{:04x}: empty".format(handle))
    else:
        print("Handle 0x{:04x}: ID {}".format(handle, ident.hex()))


def lifecycle(node, handle):
    KeyLifecycle(key_store(node), handle).run()


def parse_ignore(text, handles):
    """Return a set of (node or None, handle) from the ignore list."""
    ignored = set()
    for token in re.split(r"[\s,]+", text.strip()):
        if not token:
            continue
        node, _, handle = token.rpartition(":")
        if node and not re.fullmatch(r"tac\d+", node):
            raise TacError("bad node in {}: '{}'".format(IGNORE_ENV, token))
        try:
            value = int(handle, 16)
        except ValueError:
            value = None
        if value not in handles:
            raise TacError("bad handle in {}: '{}'".format(IGNORE_ENV, token))
        ignored.add((node or None, value))
    return ignored


def probe_quietly(node):
    """Return the Tac of node, or None when it does not answer."""
    try:
        with contextlib.redirect_stdout(sys.stderr):
            return Tac.probe(node)
    except (TacError, OSError, ValueError) as exc:
        print("{}: {}".format(node, exc), file=sys.stderr)
        return None


def resource():
    """Print one record per TAC node and key handle to test."""
    ignored = parse_ignore(os.environ.get(IGNORE_ENV, ""), Tac.known_handles())
    for node in TacNode.find():
        tac = probe_quietly(node)
        if tac is not None and not isinstance(tac, KeyStoreTac):
            print(
                "{}: {} TAC has no key store, no key handles to test".format(
                    node.name, tac.NAME
                ),
                file=sys.stderr,
            )
            continue
        # A TAC that does not answer gets the handles of all known bases,
        # so that its jobs are made and fail instead of being skipped
        handles = tac.HANDLES if tac else sorted(Tac.known_handles())
        for handle in handles:
            if (None, handle) in ignored or (node.name, handle) in ignored:
                print(
                    "{} handle 0x{:04x}: ignored".format(node.name, handle),
                    file=sys.stderr,
                )
                continue
            print("node: {}".format(node.name))
            print("handle: 0x{:04x}".format(handle))
            print("base: {}".format(tac.NAME if tac else "unknown"))
            print()


def parse_handle(value):
    try:
        handle = int(value, 0)
    except ValueError:
        handle = -1
    if not 0 <= handle <= 0xFFFF:
        raise argparse.ArgumentTypeError("handle must be 16-bit, e.g. 0x8000")
    return handle


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    sub.add_parser("check-interface", help="check that /dev/tacN exists")
    sub.add_parser("resource", help="print TAC nodes and key handles")
    for name, text in (
        ("version", "query the TAC hardware base and spec"),
        ("get-id", "read the ID stored in a key handle"),
        ("lifecycle", "provision/read/clear one key handle (destructive)"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--node", default="tac0", help="default: tac0")
        if name != "version":
            p.add_argument("--handle", type=parse_handle, required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "check-interface":
            check_interface()
        elif args.command == "resource":
            resource()
        elif args.command == "version":
            Tac.probe(TacNode(args.node))
        elif args.command == "get-id":
            show_id(TacNode(args.node), args.handle)
        elif args.command == "lifecycle":
            lifecycle(TacNode(args.node), args.handle)
    except TacError as exc:
        raise SystemExit("FAIL: {}".format(exc))


if __name__ == "__main__":
    sys.exit(main())

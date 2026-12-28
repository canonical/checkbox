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
- KeyStoreTac: a ClearableTac with the key commands (GENERATE_KEY, read
  the key, read the ID). Only these bases get the key lifecycle test.
- KeyLifecycle: the destructive key test. It runs on any KeyStoreTac.

To add a new base, add a subclass of Tac, ClearableTac or KeyStoreTac
(the one with the commands of the base) and set BASE_ID, NAME and the
values of its spec.
The subclass registers itself; no other code changes.

GENERATE_KEY cannot select the handle: the request always carries 0x8000,
and the EC stores the key in the lowest free handle and returns it. To
test one handle, KeyLifecycle generates throw-away keys until the EC
returns that handle, checks that each returned handle was the lowest
free one, and then clears only the handles that it created. GET_KEY
locks itself until the next boot after 10 wrong passwords, so the test
never sends GET_KEY with a password that can be wrong.

Handles that hold production keys can be excluded with the environment
variable LENOVO_TAC_IGNORE_HANDLES, a list of "tacN:0x800X" (one node) or
"0x800X" (all nodes) separated by spaces or commas. An ignored handle
that is empty can still get a throw-away key while a higher handle is
tested, because the EC selects the handle; the test clears it again.
"""

import argparse
import contextlib
import os
import struct
import sys
from pathlib import Path
from typing import ClassVar, NamedTuple

IGNORE_ENV = "LENOVO_TAC_IGNORE_HANDLES"


class TacError(Exception):
    """A TAC check failed. main() reports it as "FAIL: <message>"."""


class TacVersion(NamedTuple):
    """The GET_VERSION response."""

    base_id: int
    spec_minor: int


class TacNode:
    """One /dev/tacN character device (WMI method 99, GetDataByPackage)."""

    DEV_DIR: ClassVar[Path] = Path("/dev")
    GLOB: ClassVar[str] = "tac[0-9]*"
    MAX_REQUEST: ClassVar[int] = 100
    READ_SIZE: ClassVar[int] = 4 + 4096
    CMD_GET_VERSION: ClassVar[int] = 0x5A

    def __init__(self, node: "str | Path") -> None:
        """node is a name such as "tac0" or an absolute path."""
        self.path: Path = self.DEV_DIR / node

    @property
    def name(self) -> str:
        return self.path.name

    def __str__(self) -> str:
        return str(self.path)

    @classmethod
    def find(cls) -> "list[TacNode]":
        return [cls(path) for path in sorted(cls.DEV_DIR.glob(cls.GLOB))]

    def transact(self, request: bytes) -> bytes:
        """Send one request and return the Data[] of the response."""
        if not 1 <= len(request) <= self.MAX_REQUEST:
            raise ValueError(
                "request must be 1-{} bytes".format(self.MAX_REQUEST)
            )
        # The ABI needs exactly one write() and one read() on one open file
        fd = os.open(self.path, os.O_RDWR)
        try:
            _ = os.write(fd, request)
            raw = os.read(fd, self.READ_SIZE)
        finally:
            os.close(fd)
        if len(raw) < 4:
            raise TacError("short response ({} bytes)".format(len(raw)))
        size = int.from_bytes(raw[:4], "little")
        data = raw[4:]
        if size != len(data):
            raise TacError(
                "DataSize {} does not match payload length {}".format(
                    size, len(data)
                )
            )
        return data

    def read_version(self) -> TacVersion:
        """Return the base ID and spec minor version from GET_VERSION."""
        data = self.transact(bytes([self.CMD_GET_VERSION]))
        payload = " ".join("{:02x}".format(b) for b in data)
        print("GET_VERSION payload: {}".format(payload))
        if len(data) != 4:
            raise TacError("version payload must be 4 bytes")
        return TacVersion(
            int.from_bytes(data[:2], "little"),
            int.from_bytes(data[2:], "little"),
        )


class Tac:
    """A TAC hardware base. Subclasses with a BASE_ID register themselves."""

    BASE_ID: ClassVar["int | None"] = None
    NAME: ClassVar[str] = "unknown"
    # The key handles of the base. Each base with a BASE_ID must set it.
    HANDLES: ClassVar[range]

    _bases: ClassVar["dict[int, type[Tac]]"] = {}

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if cls.BASE_ID is None:
            return
        if not hasattr(cls, "HANDLES"):
            raise TypeError("TAC base {} has no HANDLES".format(cls.BASE_ID))
        if cls.BASE_ID in Tac._bases:
            raise TypeError("TAC base {} is defined twice".format(cls.BASE_ID))
        Tac._bases[cls.BASE_ID] = cls

    def __init__(self, node: TacNode, spec: int) -> None:
        self.node: TacNode = node
        self.spec: int = spec

    @classmethod
    def probe(cls, node: TacNode) -> "Tac":
        """Return the Tac subclass instance for the base of node."""
        version = node.read_version()
        impl = cls._bases.get(version.base_id)
        print(
            "TAC hardware base: {} ({}), interface spec 1.{}".format(
                version.base_id,
                impl.NAME if impl else "unknown",
                version.spec_minor,
            )
        )
        if impl is None:
            raise TacError(
                "unknown TAC hardware base {}".format(version.base_id)
            )
        return impl(node, version.spec_minor)

    @classmethod
    def known_handles(cls) -> "set[int]":
        """Return the key handles of all the registered bases."""
        handles: "set[int]" = set()
        for impl in cls._bases.values():
            handles.update(impl.HANDLES)
        return handles

    def check_handle(self, handle: int) -> None:
        if handle not in self.HANDLES:
            raise TacError(
                "handle 0x{:04x} is not valid for {}, use {}".format(
                    handle, self.NAME, _range(self.HANDLES)
                )
            )


class ClearableTac(Tac):
    """A base with the clear commands. Subclasses set the values below."""

    CMD_CLEAR_KEY: ClassVar[int]
    CMD_CLEAR_ALL: ClassVar[int]
    STATUS_OK: ClassVar[int] = 0x00

    def _send(
        self, cmd: int, handle: "int | None" = None, extra: bytes = b""
    ) -> bytes:
        request = bytes([cmd])
        if handle is not None:
            request += struct.pack("<H", handle)
        return self.node.transact(request + extra)

    def _ok(self, data: bytes) -> bool:
        return bool(data) and data[0] == self.STATUS_OK

    def clear_key(self, handle: int) -> bool:
        """Clear one key handle. Return True on success."""
        self.check_handle(handle)
        return self._ok(self._send(self.CMD_CLEAR_KEY, handle))

    def clear_all(self) -> bool:
        """Clear all the key handles (destructive). Return True on success."""
        return self._ok(self._send(self.CMD_CLEAR_ALL))


class KeyStoreTac(ClearableTac):
    """
    A base with the key commands, GENERATE_KEY first of all.

    Every base that supports GENERATE_KEY must subclass this class and set
    the values below; KeyLifecycle then tests it.
    """

    CMD_GENERATE_KEY: ClassVar[int]
    CMD_GET_KEY: ClassVar[int]
    CMD_GET_ID: ClassVar[int]
    GENERATE_KEY_HANDLE: ClassVar[int]
    PASSWORD_LEN: ClassVar[int]
    ID_LEN: ClassVar[int]
    KEY_LEN: ClassVar[int]
    # The ID that GET_ID returns (with status OK) for an empty handle
    EMPTY_ID: ClassVar[bytes]
    # The status codes of the spec for each command: {code: meaning}
    GENERATE_KEY_STATUS: ClassVar["dict[int, str]"] = {}
    GET_KEY_STATUS: ClassVar["dict[int, str]"] = {}
    GET_ID_STATUS: ClassVar["dict[int, str]"] = {}

    def _payload(
        self,
        name: str,
        table: "dict[int, str]",
        data: bytes,
        length: int,
        handle: "int | None" = None,
    ) -> bytes:
        """Return Data[1..length]; raise TacError if the command failed."""
        where = "" if handle is None else " on handle 0x{:04x}".format(handle)
        if not data:
            raise TacError("empty {} response{}".format(name, where))
        status = data[0]
        if status != self.STATUS_OK:
            raise TacError(
                "{} failed{}, status 0x{:02x} ({})".format(
                    name,
                    where,
                    status,
                    table.get(status, "not in the spec"),
                )
            )
        if len(data) <= length:
            raise TacError(
                "short {} response ({} bytes)".format(name, len(data))
            )
        return data[1:][:length]

    def get_id(self, handle: int) -> bytes:
        """Return the ID stored in a handle (EMPTY_ID if it is empty)."""
        self.check_handle(handle)
        data = self._send(self.CMD_GET_ID, handle)
        return self._payload(
            "GET_ID", self.GET_ID_STATUS, data, self.ID_LEN, handle
        )

    def is_empty(self, handle: int) -> bool:
        return self.get_id(handle) == self.EMPTY_ID

    def get_key(self, handle: int, password: bytes) -> bytes:
        self.check_handle(handle)
        data = self._send(self.CMD_GET_KEY, handle, password)
        return self._payload(
            "GET_KEY", self.GET_KEY_STATUS, data, self.KEY_LEN, handle
        )

    def generate_key(self, password: bytes, ident: bytes) -> int:
        """
        Store a new key and return the handle that the EC selected.

        The request always carries GENERATE_KEY_HANDLE (the start of the
        key handle range); the EC stores the key in the lowest free
        handle and returns that handle.
        """
        data = self._send(
            self.CMD_GENERATE_KEY, self.GENERATE_KEY_HANDLE, password + ident
        )
        payload = self._payload(
            "GENERATE_KEY", self.GENERATE_KEY_STATUS, data, 2
        )
        handle = int.from_bytes(payload, "little")
        if handle not in self.HANDLES:
            raise TacError(
                "GENERATE_KEY returned handle 0x{:04x}".format(handle)
            )
        return handle


class TacLA1(KeyStoreTac):
    """LA1 base: TAC Security Software Interface Spec v1.2.2, section 3."""

    BASE_ID = 1
    NAME = "LA1"
    # 0x8000-0x8007, both ends included
    HANDLES = range(0x8000, 0x8007 + 1)
    CMD_GENERATE_KEY = 0xCA
    CMD_GET_KEY = 0xCB
    CMD_GET_ID = 0xCC
    CMD_CLEAR_KEY = 0xCD
    CMD_CLEAR_ALL = 0xCE
    # Spec section 3: bytes 1-2 are always 0x8000; the EC selects the handle
    GENERATE_KEY_HANDLE = 0x8000
    PASSWORD_LEN = 32
    ID_LEN = 16
    KEY_LEN = 32
    # Not in the spec: an empty handle returns status 0x00 and an all-0xFF
    # ID (seen on BIOS WACN15WW)
    EMPTY_ID = b"\xff" * 16
    GENERATE_KEY_STATUS = {
        0x00: "success",
        0x80: "no free key available",
        0x81: "other fail, GENERATE_KEY failed",
    }
    GET_KEY_STATUS = {0x00: "success", 0x01: "fail"}
    GET_ID_STATUS = {0x00: "success", 0x01: "fail"}


class TacLA3(ClearableTac):
    """LA3 base: spec v1.2.2, section 2. No command reads a key back."""

    BASE_ID = 3
    NAME = "LA3"
    # 0x8000-0x8007, both ends included (Clear Key, section 2)
    HANDLES = range(0x8000, 0x8007 + 1)
    CMD_CLEAR_KEY = 0x30
    CMD_CLEAR_ALL = 0x31
    CMD_ENABLE_GENKEY: ClassVar[int] = 0x32

    def enable_genkey(self) -> bool:
        """Send Enable GenKey. Return True on success."""
        return self._ok(self._send(self.CMD_ENABLE_GENKEY))


def key_store(node: TacNode) -> KeyStoreTac:
    tac = Tac.probe(node)
    if not isinstance(tac, KeyStoreTac):
        raise TacError(
            "{} TAC has no key read-back commands; this test needs a TAC "
            "with a key store, such as LA1".format(tac.NAME)
        )
    return tac


class KeyLifecycle:
    """
    Generate, read back and clear one key handle (destructive).

    This is the test of the key store of a TAC: it checks that a key made
    with GENERATE_KEY can be read back with GET_KEY and GET_ID and is
    removed by CLEAR_KEY. It uses only the KeyStoreTac interface
    (generate_key, get_key, get_id, clear_key, HANDLES and the lengths),
    so it does not depend on one hardware base.

    A hardware base (LAx) that supports GENERATE_KEY must subclass
    KeyStoreTac and set the command codes and lengths of its spec. Then:

    - the resource job gives its handles "key_store: True",
    - a key-lifecycle job is generated for each of its handles,
    - each job runs this class on that base.

    No change in this class is needed for a new base. A base without
    GENERATE_KEY (such as LA3) subclasses Tac or ClearableTac and gets no
    key-lifecycle job.

    Steps of run():

    1. Fail if the handle already holds a key (it may be a production
       key; it is never changed). A handle is empty when GET_ID returns
       EMPTY_ID; a GET_ID failure fails the test.
    2. Send GENERATE_KEY with a random password and ID until the EC
       returns the handle under test. The EC cannot be told which handle
       to use: it selects the lowest free handle, so throw-away keys are
       made on the free handles before it. Each returned handle must be
       the lowest free handle before the call.
    3. Read the key twice with GET_KEY (with the right password only, so
       the 10-wrong-passwords lock is never hit) and check that it is
       not all zero and is stable, and that GET_ID returns the ID sent.
    4. Always clear every handle that this test created, and check that
       they are empty afterwards.
    """

    def __init__(self, tac: KeyStoreTac, handle: int) -> None:
        tac.check_handle(handle)
        self.tac: KeyStoreTac = tac
        self.handle: int = handle
        self.created: "list[int]" = []

    def run(self) -> None:
        tac, handle = self.tac, self.handle
        if not tac.is_empty(handle):
            raise TacError(
                "handle 0x{0:04x} of {1} already holds a key; add "
                "'{1}:0x{0:04x}' to {2} if it is a production key".format(
                    handle, tac.node.name, IGNORE_ENV
                )
            )
        try:
            self._generate_target()
        finally:
            failed = [h for h in self.created if not tac.clear_key(h)]
        if failed:
            raise TacError("CLEAR_KEY failed for {}".format(_hex(failed)))
        left = [h for h in self.created if not tac.is_empty(h)]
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

    def _lowest_free(self) -> int:
        """Return the handle that the next GENERATE_KEY must fill.

        The GENERATE_KEY input handle is always 0x8000 (spec section 3):
        the EC picks the free handle itself and returns it. Lenovo
        confirmed (FLAG-375) that the EC picks the lowest free handle.
        The test cannot choose the handle, so it uses this rule to know
        which handle a GENERATE_KEY will fill, and checks the returned
        handle against it. A different handle means the EC broke the
        rule, or that it overwrote a key or reported a wrong handle.

        :raises TacError: when no handle is empty.
        """
        for handle in self.tac.HANDLES:
            if self.tac.is_empty(handle):
                return handle
        raise TacError("no free key handle")

    def _generate_target(self) -> None:
        tac = self.tac
        # Ends: each call fills the lowest free handle, which is at or below
        # the empty target; a handle that stays free is caught as a repeat
        while True:
            expected = self._lowest_free()
            password = os.urandom(tac.PASSWORD_LEN)
            ident = os.urandom(tac.ID_LEN)
            got = tac.generate_key(password, ident)
            print("Generated key, handle 0x{:04x}".format(got))
            if got in self.created:
                raise TacError("handle 0x{:04x} returned twice".format(got))
            self.created.append(got)
            if got != expected:
                raise TacError(
                    "GENERATE_KEY returned handle 0x{:04x}, expected the "
                    "lowest free handle 0x{:04x}".format(got, expected)
                )
            if got == self.handle:
                self._verify(password, ident)
                return

    def _verify(self, password: bytes, ident: bytes) -> None:
        tac, handle = self.tac, self.handle
        key = tac.get_key(handle, password)
        if key == bytes(len(key)):
            raise TacError("GET_KEY returned an all-zero key")
        if tac.get_key(handle, password) != key:
            raise TacError("GET_KEY is not stable across reads")
        print("GET_KEY returned a stable {}-byte key".format(len(key)))
        if tac.get_id(handle) != ident:
            raise TacError(
                "GET_ID does not match the ID sent with GENERATE_KEY"
            )
        print("GET_ID matches the ID sent with GENERATE_KEY")


def _range(handles: range) -> str:
    return "0x{:04x}-0x{:04x}".format(handles[0], handles[-1])


def _hex(handles: "list[int]") -> str:
    return ", ".join("0x{:04x}".format(h) for h in handles)


def check_interface() -> None:
    nodes = TacNode.find()
    if not nodes:
        raise TacError(
            "no /dev/tac* node; the lenovo_wmi_other driver is not "
            "bound or the kernel lacks the TAC (GetDataByPackage) support"
        )
    for node in nodes:
        print("Found TAC node: {}".format(node))
    print("PASS: TAC interface is available")


def show_id(node: TacNode, handle: int) -> None:
    tac = key_store(node)
    ident = tac.get_id(handle)
    if ident == tac.EMPTY_ID:
        print("Handle 0x{:04x}: empty".format(handle))
    else:
        print("Handle 0x{:04x}: ID {}".format(handle, ident.hex()))


def lifecycle(node: TacNode, handle: int) -> None:
    KeyLifecycle(key_store(node), handle).run()


def _is_node_name(name: str) -> bool:
    """True for "tac0", "tac12", ..."""
    return name.startswith("tac") and name[3:].isdigit()


def parse_ignore(
    text: str, handles: "set[int] | range"
) -> "set[tuple[str | None, int]]":
    """Return a set of (node or None, handle) from the ignore list.

    text is for example "tac0:0x8000, 0x8007".
    """
    ignored: "set[tuple[str | None, int]]" = set()
    for token in text.replace(",", " ").split():
        node, _, handle = token.rpartition(":")
        if node and not _is_node_name(node):
            raise TacError("bad node in {}: '{}'".format(IGNORE_ENV, token))
        try:
            value = int(handle, 16)
        except ValueError:
            value = None
        if value is None or value not in handles:
            raise TacError("bad handle in {}: '{}'".format(IGNORE_ENV, token))
        ignored.add((node or None, value))
    return ignored


def probe_quietly(node: TacNode) -> "Tac | None":
    """Return the Tac of node, or None when it does not answer."""
    try:
        with contextlib.redirect_stdout(sys.stderr):
            return Tac.probe(node)
    except (TacError, OSError, ValueError) as exc:
        print("{}: {}".format(node, exc), file=sys.stderr)
        return None


def resource() -> None:
    """Print one record per TAC node and key handle."""
    ignored = parse_ignore(os.environ.get(IGNORE_ENV, ""), Tac.known_handles())
    for node in TacNode.find():
        tac = probe_quietly(node)
        key_store = isinstance(tac, KeyStoreTac)
        # A TAC that does not answer is listed with the handles of all
        # known bases; key_store is False, so no key-lifecycle job is made
        handles: "range | list[int]" = (
            tac.HANDLES if tac else sorted(Tac.known_handles())
        )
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
            print("key_store: {}".format(key_store))
            print()


def parse_handle(value: str) -> int:
    try:
        handle = int(value, 0)
    except ValueError:
        handle = -1
    if not 0 <= handle <= 0xFFFF:
        raise argparse.ArgumentTypeError("handle must be 16-bit, e.g. 0x8000")
    return handle


def main(argv: "list[str] | None" = None) -> None:
    parser = argparse.ArgumentParser(
        description="Test the Lenovo Trusted AI Controller (TAC)"
    )
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    _ = sub.add_parser("check-interface", help="check that /dev/tacN exists")
    _ = sub.add_parser("resource", help="print TAC nodes and key handles")
    for name, text in (
        ("version", "query the TAC hardware base and spec"),
        ("get-id", "read the ID stored in a key handle"),
        ("lifecycle", "generate/read/clear one key handle (destructive)"),
    ):
        p = sub.add_parser(name, help=text)
        _ = p.add_argument("--node", required=True, help="e.g. tac0")
        if name != "version":
            _ = p.add_argument("--handle", type=parse_handle, required=True)
    args = parser.parse_args(argv)
    command: str = args.command

    try:
        if command == "check-interface":
            check_interface()
        elif command == "resource":
            resource()
        else:
            node = TacNode(args.node)
            if command == "version":
                _ = Tac.probe(node)
            elif command == "get-id":
                show_id(node, args.handle)
            else:
                lifecycle(node, args.handle)
    except TacError as exc:
        raise SystemExit("FAIL: {}".format(exc))


if __name__ == "__main__":
    main()

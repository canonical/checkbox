import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import lenovo_tac


class FakeTac:
    """In-memory model of the TAC behind WMI method 99 (from the ASL)."""

    def __init__(self, base=1):
        self.base = base
        self.ready = True
        self.handles = {}
        self.request = b""

    def respond(self, req):
        cmd = req[0]
        handle = struct.unpack_from("<H", req, 1)[0] if len(req) >= 3 else 0
        if cmd == 0x5A:
            return struct.pack("<HH", self.base, 2)
        if not self.ready:
            # BIOS TMVR != 1: answers at once, without the EC
            return bytes([0x81, 0, 0]) if cmd == 0xCA else bytes([1, 0])
        if cmd == 0xCA:
            pw, ident = req[3:35], req[35:51]
            free = [s for s in range(0x8000, 0x8008) if s not in self.handles]
            if handle != 0x8000 or not free:
                return bytes([0x81, 0, 0])
            self.handles[free[0]] = (pw, ident, bytes(range(1, 33)))
            return bytes([0]) + struct.pack("<H", free[0])
        if cmd == 0xCB:
            entry = self.handles.get(handle)
            if entry and entry[0] == req[3:35]:
                return bytes([0]) + entry[2]
            return bytes([1]) + bytes(32)
        if cmd == 0xCC:
            entry = self.handles.get(handle)
            return bytes([0]) + entry[1] if entry else bytes([1]) + bytes(16)
        if cmd == 0xCD:
            return bytes([0 if self.handles.pop(handle, None) else 1])
        return bytes([1])

    def write(self, fd, data):
        self.request = data
        return len(data)

    def read(self, fd, size):
        data = self.respond(self.request)
        return struct.pack("<I", len(data)) + data


PROD = (b"p" * 32, b"i" * 16, b"k" * 32)


class LenovoTacTests(unittest.TestCase):
    def setUp(self):
        self.tac = FakeTac()
        for name, value in (
            ("open", lambda *a: 3),
            ("close", lambda fd: None),
            ("write", self.tac.write),
            ("read", self.tac.read),
        ):
            p = patch("lenovo_tac.os." + name, side_effect=value)
            p.start()
            self.addCleanup(p.stop)
        p = patch("sys.stdout", new_callable=io.StringIO)
        self.out = p.start()
        self.addCleanup(p.stop)

    def test_version_unknown_base(self):
        self.tac.base = 4
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.get_version("tac0")
        self.assertIn("unknown", str(cm.exception))

    def test_la3_has_no_key_commands(self):
        self.tac.base = 3
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.lifecycle("/dev/tac0", 0x8000)
        self.assertIn("LA3", str(cm.exception))
        self.assertEqual(self.tac.request, b"\x5a")

    def test_transact_rejects_size_mismatch(self):
        with patch("lenovo_tac.os.read", return_value=b"\x08\0\0\0\1"):
            with self.assertRaises(SystemExit):
                lenovo_tac.transact(b"\x5a", "tac0")

    def test_lifecycle_first_handle(self):
        lenovo_tac.lifecycle("/dev/tac0", 0x8000)
        self.assertEqual(self.tac.handles, {})
        self.assertIn("PASS", self.out.getvalue())

    def test_lifecycle_reaches_target_and_keeps_production_key(self):
        self.tac.handles[0x8000] = PROD
        lenovo_tac.lifecycle("/dev/tac0", 0x8002)
        self.assertEqual(self.tac.handles, {0x8000: PROD})
        self.assertIn("handle 0x8001", self.out.getvalue())

    def test_lifecycle_refuses_handle_with_key(self):
        self.tac.handles[0x8003] = PROD
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.lifecycle("/dev/tac0", 0x8003)
        self.assertIn("tac0:0x8003", str(cm.exception))
        self.assertEqual(self.tac.handles, {0x8003: PROD})

    def test_lifecycle_clears_created_keys_on_failure(self):
        self.tac.handles[0x8000] = PROD
        with patch("lenovo_tac.get_key", return_value=None):
            with self.assertRaises(SystemExit):
                lenovo_tac.lifecycle("/dev/tac0", 0x8001)
        self.assertEqual(self.tac.handles, {0x8000: PROD})

    def test_lifecycle_tac_not_ready(self):
        self.tac.ready = False
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.lifecycle("/dev/tac0", 0x8000)
        self.assertIn("0x81", str(cm.exception))

    def test_resource_skips_ignored_handles(self):
        env = {"LENOVO_TAC_IGNORE_HANDLES": "tac0:0x8000, 0x8007"}
        nodes = [Path("/dev/tac0"), Path("/dev/tac1")]
        with patch.dict("os.environ", env), patch(
            "lenovo_tac.find_nodes", return_value=nodes
        ), patch("sys.stderr", new_callable=io.StringIO):
            lenovo_tac.resource()
        records = self.out.getvalue().strip().split("\n\n")
        self.assertEqual(len(records), 7 + 6)
        self.assertNotIn("node: tac0\nhandle: 0x8000", self.out.getvalue())
        self.assertIn("node: tac1\nhandle: 0x8000\nbase: LA1", records)

    def test_resource_unknown_base_when_tac_silent(self):
        with patch(
            "lenovo_tac.find_nodes", return_value=[Path("/dev/tac0")]
        ), patch("lenovo_tac.os.read", return_value=b""), patch(
            "sys.stderr", new_callable=io.StringIO
        ):
            lenovo_tac.resource()
        self.assertIn("base: unknown", self.out.getvalue())


class LenovoTacHelperTests(unittest.TestCase):
    def test_parse_ignore(self):
        self.assertEqual(
            lenovo_tac.parse_ignore(" tac1:0x8003,0x8000 "),
            {("tac1", 0x8003), (None, 0x8000)},
        )
        for bad in ("0x8008", "tacx:0x8000", "key0"):
            with self.assertRaises(ValueError):
                lenovo_tac.parse_ignore(bad)

    def test_resource_bad_ignore_list_fails(self):
        with patch.dict("os.environ", {"LENOVO_TAC_IGNORE_HANDLES": "0x9000"}):
            with self.assertRaises(SystemExit):
                lenovo_tac.resource()

    def test_find_nodes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("tac1", "tac0", "tacx", "tty0"):
                (Path(tmp) / name).touch()
            with patch("lenovo_tac.DEV_DIR", Path(tmp)):
                self.assertEqual(
                    lenovo_tac.find_nodes(),
                    [Path(tmp) / "tac0", Path(tmp) / "tac1"],
                )
                self.assertEqual(
                    lenovo_tac.node_path("tac0"), Path(tmp) / "tac0"
                )
            self.assertEqual(
                lenovo_tac.node_path("/dev/tac2"), Path("/dev/tac2")
            )

    @patch("lenovo_tac.find_nodes", return_value=[])
    def test_check_interface_without_node(self, _):
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.check_interface()
        self.assertIn("/dev/tac", str(cm.exception))

    @patch("lenovo_tac.lifecycle")
    @patch("lenovo_tac.show_id")
    def test_main_dispatch(self, show, life):
        lenovo_tac.main(["get-id", "--node", "tac1", "--handle", "0x8001"])
        lenovo_tac.main(["lifecycle", "--handle", "0x8007"])
        show.assert_called_once_with(0x8001, Path("/dev/tac1"))
        life.assert_called_once_with(Path("/dev/tac0"), 0x8007)


if __name__ == "__main__":
    unittest.main()

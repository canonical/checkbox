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
            free = [
                s for s in lenovo_tac.TacLA1.HANDLES if s not in self.handles
            ]
            if not free:
                return bytes([0x80, 0, 0])
            if handle != 0x8000:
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
        if cmd in (0xCD, 0x30):
            return bytes([0 if self.handles.pop(handle, None) else 1])
        if cmd in (0xCE, 0x31):
            self.handles.clear()
            return bytes([0])
        if cmd == 0x32:
            return bytes([0])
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
        self.node = lenovo_tac.TacNode("tac0")

    def resource(self, names=("tac0",), env=None):
        nodes = [lenovo_tac.TacNode(n) for n in names]
        with patch.dict("os.environ", env or {}), patch(
            "lenovo_tac.TacNode.find", return_value=nodes
        ), patch("sys.stderr", new_callable=io.StringIO) as err:
            lenovo_tac.resource()
        return self.out.getvalue(), err.getvalue()

    def test_probe_selects_base_class(self):
        self.assertIsInstance(
            lenovo_tac.Tac.probe(self.node), lenovo_tac.TacLA1
        )
        self.tac.base = 3
        self.assertIsInstance(
            lenovo_tac.Tac.probe(self.node), lenovo_tac.TacLA3
        )

    def test_probe_unknown_base(self):
        self.tac.base = 4
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.Tac.probe(self.node)
        self.assertIn("unknown", str(cm.exception))

    def test_new_base_needs_only_a_subclass(self):
        class TacLA5(lenovo_tac.KeyStoreTac):
            BASE_ID = 5
            NAME = "LA5"
            HANDLES = range(0x9000, 0x9001 + 1)

        self.addCleanup(lenovo_tac.Tac._bases.pop, 5)
        self.tac.base = 5
        self.assertIsInstance(lenovo_tac.Tac.probe(self.node), TacLA5)
        out, _ = self.resource()
        self.assertEqual(out.count("base: LA5"), 2)
        self.assertIn("handle: 0x9001", out)
        self.assertIn(0x9001, lenovo_tac.Tac.known_handles())

    def test_base_id_defined_twice(self):
        attrs = {"BASE_ID": 1, "HANDLES": range(0x8000, 0x8000 + 1)}
        with self.assertRaises(TypeError) as cm:
            type("TacDup", (lenovo_tac.Tac,), attrs)
        self.assertIn("twice", str(cm.exception))

    def test_base_without_handles(self):
        with self.assertRaises(TypeError) as cm:
            type("TacLA9", (lenovo_tac.Tac,), {"BASE_ID": 9})
        self.assertIn("no HANDLES", str(cm.exception))
        self.assertNotIn(9, lenovo_tac.Tac._bases)

    def test_la3_has_no_key_commands(self):
        self.tac.base = 3
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.lifecycle(self.node, 0x8000)
        self.assertIn("LA3", str(cm.exception))
        self.assertEqual(self.tac.request, b"\x5a")

    def test_la3_commands(self):
        self.tac.base = 3
        self.tac.handles = {0x8001: PROD, 0x8002: PROD}
        tac = lenovo_tac.Tac.probe(self.node)
        self.assertTrue(tac.clear_key(0x8001))
        self.assertEqual(self.tac.request, b"\x30\x01\x80")
        self.assertFalse(tac.clear_key(0x8001))
        self.assertTrue(tac.clear_all())
        self.assertEqual(self.tac.request, b"\x31")
        self.assertEqual(self.tac.handles, {})
        self.assertTrue(tac.enable_genkey())
        self.assertEqual(self.tac.request, b"\x32")
        with self.assertRaises(lenovo_tac.TacError):
            tac.clear_key(0x8008)

    def test_la1_clear_all(self):
        self.tac.handles = {0x8001: PROD}
        self.assertTrue(lenovo_tac.key_store(self.node).clear_all())
        self.assertEqual(self.tac.request, b"\xce")
        self.assertEqual(self.tac.handles, {})

    def test_transact_rejects_size_mismatch(self):
        with patch("lenovo_tac.os.read", return_value=b"\x08\0\0\0\1"):
            with self.assertRaises(lenovo_tac.TacError):
                self.node.transact(b"\x5a")

    def test_handle_out_of_range(self):
        # 0x8008 is one past the last LA1 key handle (0x8007)
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.lifecycle(self.node, 0x8008)
        self.assertIn("0x8000-0x8007", str(cm.exception))

    def test_lifecycle_first_handle(self):
        lenovo_tac.lifecycle(self.node, 0x8000)
        self.assertEqual(self.tac.handles, {})
        self.assertIn("PASS", self.out.getvalue())

    def test_lifecycle_reaches_target_and_keeps_production_key(self):
        self.tac.handles[0x8000] = PROD
        lenovo_tac.lifecycle(self.node, 0x8002)
        self.assertEqual(self.tac.handles, {0x8000: PROD})
        self.assertIn("handle 0x8001", self.out.getvalue())

    def test_lifecycle_refuses_handle_with_key(self):
        self.tac.handles[0x8003] = PROD
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.lifecycle(self.node, 0x8003)
        self.assertIn("tac0:0x8003", str(cm.exception))
        self.assertEqual(self.tac.handles, {0x8003: PROD})

    def test_lifecycle_clears_created_keys_on_failure(self):
        self.tac.handles[0x8000] = PROD
        with patch.object(lenovo_tac.TacLA1, "get_key", return_value=None):
            with self.assertRaises(lenovo_tac.TacError):
                lenovo_tac.lifecycle(self.node, 0x8001)
        self.assertEqual(self.tac.handles, {0x8000: PROD})

    def test_main_reports_tac_not_ready(self):
        self.tac.ready = False
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.main(["lifecycle", "--handle", "0x8000"])
        self.assertIn("FAIL: PROVISION failed, status 0x81", str(cm.exception))
        self.assertIn("not ready", str(cm.exception))

    def test_provision_status_from_spec(self):
        tac = lenovo_tac.key_store(self.node)
        for handle in lenovo_tac.TacLA1.HANDLES:
            self.tac.handles[handle] = PROD
        with self.assertRaises(lenovo_tac.TacError) as cm:
            tac.provision(PROD[0], PROD[1])
        self.assertIn("status 0x80 (no free key available)", str(cm.exception))
        with patch.object(tac.node, "transact", return_value=b"\x42\0\0"):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                tac.provision(PROD[0], PROD[1])
        self.assertIn("status 0x42 (not in the spec)", str(cm.exception))

    def test_resource_skips_ignored_handles(self):
        env = {"LENOVO_TAC_IGNORE_HANDLES": "tac0:0x8000, 0x8007"}
        out, err = self.resource(("tac0", "tac1"), env)
        records = out.strip().split("\n\n")
        self.assertEqual(len(records), 7 + 6)
        self.assertNotIn("node: tac0\nhandle: 0x8000", out)
        self.assertIn(
            "node: tac1\nhandle: 0x8000\nbase: LA1\nkey_store: True", records
        )
        self.assertIn("tac0 handle 0x8000: ignored", err)

    def test_resource_unknown_base_when_tac_silent(self):
        with patch("lenovo_tac.os.read", return_value=b""):
            out, _ = self.resource()
        self.assertEqual(out.count("base: unknown\nkey_store: False"), 8)

    def test_resource_marks_base_without_key_store(self):
        self.tac.base = 3
        out, _ = self.resource()
        self.assertEqual(out.count("base: LA3\nkey_store: False"), 8)


class LenovoTacHelperTests(unittest.TestCase):
    def test_parse_ignore(self):
        handles = lenovo_tac.TacLA1.HANDLES
        self.assertEqual(
            lenovo_tac.parse_ignore(" tac1:0x8003,0x8000 ", handles),
            {("tac1", 0x8003), (None, 0x8000)},
        )
        # 0x8008 is not a key handle; the last one is 0x8007
        for bad in ("0x8008", "tacx:0x8000", "key0"):
            with self.assertRaises(lenovo_tac.TacError):
                lenovo_tac.parse_ignore(bad, handles)

    def test_resource_bad_ignore_list_fails(self):
        with patch.dict("os.environ", {"LENOVO_TAC_IGNORE_HANDLES": "0x9000"}):
            with self.assertRaises(SystemExit):
                lenovo_tac.main(["resource"])

    def test_find_nodes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("tac1", "tac0", "tacx", "tty0"):
                (Path(tmp) / name).touch()
            with patch.object(lenovo_tac.TacNode, "DEV_DIR", Path(tmp)):
                nodes = lenovo_tac.TacNode.find()
                self.assertEqual([n.name for n in nodes], ["tac0", "tac1"])
                self.assertEqual(
                    lenovo_tac.TacNode("tac0").path, Path(tmp) / "tac0"
                )
            self.assertEqual(
                lenovo_tac.TacNode("/dev/tac2").path, Path("/dev/tac2")
            )

    @patch("lenovo_tac.TacNode.find", return_value=[])
    def test_check_interface_without_node(self, _):
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.main(["check-interface"])
        self.assertIn("/dev/tac", str(cm.exception))

    @patch("lenovo_tac.lifecycle")
    @patch("lenovo_tac.show_id")
    def test_main_dispatch(self, show, life):
        lenovo_tac.main(["get-id", "--node", "tac1", "--handle", "0x8001"])
        lenovo_tac.main(["lifecycle", "--handle", "0x8007"])
        node, handle = show.call_args[0]
        self.assertEqual((node.path, handle), (Path("/dev/tac1"), 0x8001))
        node, handle = life.call_args[0]
        self.assertEqual((node.path, handle), (Path("/dev/tac0"), 0x8007))

    def test_main_rejects_bad_handle(self):
        with patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit):
                lenovo_tac.main(["get-id", "--handle", "zz"])


if __name__ == "__main__":
    unittest.main()

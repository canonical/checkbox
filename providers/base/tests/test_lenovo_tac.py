import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import lenovo_tac


class FakeTac:
    """In-memory model of the TAC behind WMI method 99 (BIOS WACN15WW)."""

    def __init__(self, base: int = 1) -> None:
        self.base: int = base
        # False: the old BIOS (WACN13WW), which fails every key command
        self.ready: bool = True
        self.handles: "dict[int, tuple[bytes, bytes, bytes]]" = {}
        self.request: bytes = b""

    def respond(self, req: bytes) -> bytes:
        cmd = req[0]
        handle = int.from_bytes(req[1:3], "little") if len(req) >= 3 else 0
        if cmd == 0x5A:
            return struct.pack("<HH", self.base, 2)
        if not self.ready:
            # Answers at once, without the EC
            if cmd == 0xCA:
                return bytes([0x81, 0, 0])
            return bytes([1]) + bytes(16 if cmd == 0xCC else 0)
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
            return bytes([0]) + (entry[1] if entry else EMPTY)
        if cmd in (0xCD, 0x30):
            return bytes([0 if self.handles.pop(handle, None) else 1])
        if cmd in (0xCE, 0x31):
            self.handles.clear()
            return bytes([0])
        if cmd == 0x32:
            return bytes([0])
        return bytes([1])

    def write(self, fd: int, data: bytes) -> int:
        self.request = data
        return len(data)

    def read(self, fd: int, size: int) -> bytes:
        data = self.respond(self.request)
        return struct.pack("<I", len(data)) + data


PROD = (b"p" * 32, b"i" * 16, b"k" * 32)
EMPTY = b"\xff" * 16


class LenovoTacTests(unittest.TestCase):
    def __init__(self, method_name: str = "runTest") -> None:
        super().__init__(method_name)
        self.tac: FakeTac = FakeTac()
        self.out: io.StringIO = io.StringIO()
        self.node: lenovo_tac.TacNode = lenovo_tac.TacNode("tac0")

    def setUp(self) -> None:
        for name, value in (
            ("open", lambda *a: 3),
            ("close", lambda fd: None),
            ("write", self.tac.write),
            ("read", self.tac.read),
        ):
            p = patch("lenovo_tac.os." + name, side_effect=value)
            _ = p.start()
            self.addCleanup(p.stop)
        p = patch("sys.stdout", self.out)
        _ = p.start()
        self.addCleanup(p.stop)

    def resource(
        self,
        names: "tuple[str, ...]" = ("tac0",),
        env: "dict[str, str] | None" = None,
    ) -> "tuple[str, str]":
        nodes = [lenovo_tac.TacNode(n) for n in names]
        with patch.dict("os.environ", env or {}), patch(
            "lenovo_tac.TacNode.find", return_value=nodes
        ), patch("sys.stderr", new_callable=io.StringIO) as err:
            lenovo_tac.resource()
        return self.out.getvalue(), err.getvalue()

    def test_probe_selects_base_class(self) -> None:
        self.assertIsInstance(
            lenovo_tac.Tac.probe(self.node), lenovo_tac.TacLA1
        )
        self.tac.base = 3
        self.assertIsInstance(
            lenovo_tac.Tac.probe(self.node), lenovo_tac.TacLA3
        )

    def test_probe_unknown_base(self) -> None:
        self.tac.base = 4
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.Tac.probe(self.node)
        self.assertIn("unknown", str(cm.exception))

    def test_new_base_needs_only_a_subclass(self) -> None:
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

    def test_base_id_defined_twice(self) -> None:
        attrs = {"BASE_ID": 1, "HANDLES": range(0x8000, 0x8000 + 1)}
        with self.assertRaises(TypeError) as cm:
            type("TacDup", (lenovo_tac.Tac,), attrs)
        self.assertIn("twice", str(cm.exception))

    def test_base_without_handles(self) -> None:
        with self.assertRaises(TypeError) as cm:
            type("TacLA9", (lenovo_tac.Tac,), {"BASE_ID": 9})
        self.assertIn("no HANDLES", str(cm.exception))
        self.assertNotIn(9, lenovo_tac.Tac._bases)

    def test_la3_has_no_key_commands(self) -> None:
        self.tac.base = 3
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.lifecycle(self.node, 0x8000)
        self.assertIn("LA3", str(cm.exception))
        self.assertEqual(self.tac.request, b"\x5a")

    def test_la3_commands(self) -> None:
        self.tac.base = 3
        self.tac.handles = {0x8001: PROD, 0x8002: PROD}
        tac = lenovo_tac.TacLA3(self.node, 2)
        self.assertTrue(tac.clear_key(0x8001))
        self.assertEqual(self.tac.request, b"\x30\x01\x80")
        self.assertFalse(tac.clear_key(0x8001))
        self.assertTrue(tac.clear_all())
        self.assertEqual(self.tac.request, b"\x31")
        self.assertEqual(self.tac.handles, {})
        self.assertTrue(tac.enable_genkey())
        self.assertEqual(self.tac.request, b"\x32")
        with self.assertRaises(lenovo_tac.TacError):
            _ = tac.clear_key(0x8008)

    def test_la1_clear_all(self) -> None:
        self.tac.handles = {0x8001: PROD}
        self.assertTrue(lenovo_tac.key_store(self.node).clear_all())
        self.assertEqual(self.tac.request, b"\xce")
        self.assertEqual(self.tac.handles, {})

    def test_transact_rejects_size_mismatch(self) -> None:
        with patch("lenovo_tac.os.read", return_value=b"\x08\0\0\0\1"):
            with self.assertRaises(lenovo_tac.TacError):
                self.node.transact(b"\x5a")

    def test_handle_out_of_range(self) -> None:
        # 0x8008 is one past the last LA1 key handle (0x8007)
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.lifecycle(self.node, 0x8008)
        self.assertIn("0x8000-0x8007", str(cm.exception))

    def test_lifecycle_first_handle(self) -> None:
        lenovo_tac.lifecycle(self.node, 0x8000)
        self.assertEqual(self.tac.handles, {})
        self.assertIn("PASS", self.out.getvalue())

    def test_lifecycle_reaches_target_and_keeps_production_key(self) -> None:
        self.tac.handles[0x8000] = PROD
        lenovo_tac.lifecycle(self.node, 0x8002)
        self.assertEqual(self.tac.handles, {0x8000: PROD})
        self.assertIn("handle 0x8001", self.out.getvalue())

    def test_lifecycle_refuses_handle_with_key(self) -> None:
        self.tac.handles[0x8003] = PROD
        with self.assertRaises(lenovo_tac.TacError) as cm:
            lenovo_tac.lifecycle(self.node, 0x8003)
        self.assertIn("tac0:0x8003", str(cm.exception))
        self.assertEqual(self.tac.handles, {0x8003: PROD})

    def test_lifecycle_clears_created_keys_on_failure(self) -> None:
        self.tac.handles[0x8000] = PROD
        error = lenovo_tac.TacError("GET_KEY failed")
        with patch.object(lenovo_tac.TacLA1, "get_key", side_effect=error):
            with self.assertRaises(lenovo_tac.TacError):
                lenovo_tac.lifecycle(self.node, 0x8001)
        self.assertEqual(self.tac.handles, {0x8000: PROD})

    def test_main_reports_old_bios(self) -> None:
        # The old BIOS fails GET_ID, so the test stops before GENERATE_KEY
        self.tac.ready = False
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.main(
                ["lifecycle", "--node", "tac0", "--handle", "0x8000"]
            )
        self.assertEqual(
            str(cm.exception),
            "FAIL: GET_ID failed on handle 0x8000, status 0x01 (fail)",
        )
        self.assertEqual(self.tac.request, b"\xcc\x00\x80")

    def test_generate_key_status_from_spec(self) -> None:
        tac = lenovo_tac.key_store(self.node)
        for handle in lenovo_tac.TacLA1.HANDLES:
            self.tac.handles[handle] = PROD
        with self.assertRaises(lenovo_tac.TacError) as cm:
            tac.generate_key(PROD[0], PROD[1])
        self.assertIn("status 0x80 (no free key available)", str(cm.exception))
        self.tac.ready = False
        with self.assertRaises(lenovo_tac.TacError) as cm:
            tac.generate_key(PROD[0], PROD[1])
        self.assertIn(
            "status 0x81 (other fail, GENERATE_KEY failed)", str(cm.exception)
        )
        with patch.object(tac.node, "transact", return_value=b"\x42\0\0"):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                tac.generate_key(PROD[0], PROD[1])
        self.assertIn("status 0x42 (not in the spec)", str(cm.exception))

    def test_resource_skips_ignored_handles(self) -> None:
        env = {"LENOVO_TAC_IGNORE_HANDLES": "tac0:0x8000, 0x8007"}
        out, err = self.resource(("tac0", "tac1"), env)
        records = out.strip().split("\n\n")
        self.assertEqual(len(records), 7 + 6)
        self.assertNotIn("node: tac0\nhandle: 0x8000", out)
        self.assertIn(
            "node: tac1\nhandle: 0x8000\nbase: LA1\nkey_store: True", records
        )
        self.assertIn("tac0 handle 0x8000: ignored", err)

    def test_resource_unknown_base_when_tac_silent(self) -> None:
        with patch("lenovo_tac.os.read", return_value=b""):
            out, _ = self.resource()
        self.assertEqual(out.count("base: unknown\nkey_store: False"), 8)

    def test_resource_marks_base_without_key_store(self) -> None:
        self.tac.base = 3
        out, _ = self.resource()
        self.assertEqual(out.count("base: LA3\nkey_store: False"), 8)

    def test_transact_rejects_bad_request_and_short_response(self) -> None:
        with self.assertRaises(ValueError):
            _ = self.node.transact(b"")
        with patch("lenovo_tac.os.read", return_value=b"\x01\0"):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                _ = self.node.transact(b"\x5a")
        self.assertIn("short response (2 bytes)", str(cm.exception))

    def test_version_payload_must_be_4_bytes(self) -> None:
        with patch("lenovo_tac.os.read", return_value=b"\x02\0\0\0\1\0"):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                _ = lenovo_tac.Tac.probe(self.node)
        self.assertIn("4 bytes", str(cm.exception))

    def test_generate_key_rejects_bad_responses(self) -> None:
        tac = lenovo_tac.key_store(self.node)
        for response, error in (
            (b"", "empty GENERATE_KEY response"),
            (b"\0\1", "short GENERATE_KEY response (2 bytes)"),
            (b"\0\0\x90", "returned handle 0x9000"),
        ):
            with patch.object(tac.node, "transact", return_value=response):
                with self.assertRaises(lenovo_tac.TacError) as cm:
                    _ = tac.generate_key(PROD[0], PROD[1])
            self.assertIn(error, str(cm.exception))

    def test_lifecycle_reports_clear_key_failure(self) -> None:
        with patch.object(lenovo_tac.TacLA1, "clear_key", return_value=False):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                lenovo_tac.lifecycle(self.node, 0x8001)
        self.assertIn("CLEAR_KEY failed for 0x8000, 0x8001", str(cm.exception))

    def test_lifecycle_reports_key_left_after_clear(self) -> None:
        # CLEAR_KEY answers success but the key stays
        with patch.object(lenovo_tac.TacLA1, "clear_key", return_value=True):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                lenovo_tac.lifecycle(self.node, 0x8000)
        self.assertIn("0x8000 still hold an ID", str(cm.exception))

    def test_lifecycle_handle_returned_twice(self) -> None:
        with patch.object(
            lenovo_tac.TacLA1, "generate_key", return_value=0x8000
        ), patch.object(lenovo_tac.TacLA1, "clear_key", return_value=True):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                lenovo_tac.lifecycle(self.node, 0x8001)
        self.assertIn("handle 0x8000 returned twice", str(cm.exception))

    def test_lifecycle_needs_lowest_free_handle(self) -> None:
        self.tac.handles[0x8001] = PROD
        with patch.object(
            lenovo_tac.TacLA1, "generate_key", return_value=0x8002
        ), patch.object(lenovo_tac.TacLA1, "clear_key") as clear:
            with self.assertRaises(lenovo_tac.TacError) as cm:
                lenovo_tac.lifecycle(self.node, 0x8002)
        self.assertIn(
            "returned handle 0x8002, expected the lowest free handle 0x8000",
            str(cm.exception),
        )
        clear.assert_called_once_with(0x8002)

    def test_lifecycle_no_free_handle(self) -> None:
        # The target is empty at the start but no handle is free later
        side_effect = [True] + [False] * 8
        with patch.object(
            lenovo_tac.TacLA1, "is_empty", side_effect=side_effect
        ):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                lenovo_tac.lifecycle(self.node, 0x8000)
        self.assertIn("no free key handle", str(cm.exception))

    def test_key_commands_report_status_and_short_reply(self) -> None:
        tac = lenovo_tac.key_store(self.node)
        with self.assertRaises(lenovo_tac.TacError) as cm:
            _ = tac.get_key(0x8003, PROD[0])
        self.assertEqual(
            str(cm.exception),
            "GET_KEY failed on handle 0x8003, status 0x01 (fail)",
        )
        with patch.object(tac.node, "transact", return_value=b"\0" * 16):
            with self.assertRaises(lenovo_tac.TacError) as cm:
                _ = tac.get_id(0x8000)
        self.assertIn("short GET_ID response (16 bytes)", str(cm.exception))

    def test_lifecycle_verifies_key_and_id(self) -> None:
        key, other = b"k" * 32, b"j" * 32
        for name, values, error in (
            ("get_key", [bytes(32)], "all-zero key"),
            ("get_key", [key, other], "not stable"),
            (
                "get_id",
                [EMPTY, EMPTY, b"x" * 16, EMPTY],
                "GET_ID does not match",
            ),
        ):
            with patch.object(lenovo_tac.TacLA1, name, side_effect=values):
                with self.assertRaises(lenovo_tac.TacError) as cm:
                    lenovo_tac.lifecycle(self.node, 0x8000)
            self.assertIn(error, str(cm.exception))
            self.assertEqual(self.tac.handles, {})

    def test_get_id_shows_empty_and_stored_id(self) -> None:
        lenovo_tac.main(["get-id", "--node", "tac0", "--handle", "0x8001"])
        self.tac.handles[0x8001] = PROD
        lenovo_tac.main(["get-id", "--node", "tac0", "--handle", "0x8001"])
        out = self.out.getvalue()
        self.assertIn("Handle 0x8001: empty", out)
        self.assertIn("Handle 0x8001: ID " + PROD[1].hex(), out)

    def test_main_version_and_resource(self) -> None:
        self.tac.base = 3
        lenovo_tac.main(["version", "--node", "tac0"])
        self.assertIn(
            "TAC hardware base: 3 (LA3), interface spec 1.2",
            self.out.getvalue(),
        )
        with patch("lenovo_tac.TacNode.find", return_value=[self.node]), patch(
            "sys.stderr", new_callable=io.StringIO
        ):
            lenovo_tac.main(["resource"])
        self.assertIn(
            "node: tac0\nhandle: 0x8007\nbase: LA3", self.out.getvalue()
        )

    def test_check_interface_lists_nodes(self) -> None:
        with patch("lenovo_tac.TacNode.find", return_value=[self.node]):
            lenovo_tac.main(["check-interface"])
        self.assertIn("Found TAC node: /dev/tac0", self.out.getvalue())
        self.assertIn("PASS", self.out.getvalue())


class LenovoTacHelperTests(unittest.TestCase):
    def test_parse_ignore(self) -> None:
        handles = lenovo_tac.TacLA1.HANDLES
        self.assertEqual(
            lenovo_tac.parse_ignore(" tac1:0x8003,0x8000 ", handles),
            {("tac1", 0x8003), (None, 0x8000)},
        )
        # 0x8008 is not a key handle; the last one is 0x8007
        for bad in ("0x8008", "tacx:0x8000", "key0"):
            with self.assertRaises(lenovo_tac.TacError):
                lenovo_tac.parse_ignore(bad, handles)

    def test_resource_bad_ignore_list_fails(self) -> None:
        with patch.dict("os.environ", {"LENOVO_TAC_IGNORE_HANDLES": "0x9000"}):
            with self.assertRaises(SystemExit):
                lenovo_tac.main(["resource"])

    def test_find_nodes(self) -> None:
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
    def test_check_interface_without_node(self, _: object) -> None:
        with self.assertRaises(SystemExit) as cm:
            lenovo_tac.main(["check-interface"])
        self.assertIn("/dev/tac", str(cm.exception))

    @patch("lenovo_tac.lifecycle")
    @patch("lenovo_tac.show_id")
    def test_main_dispatch(self, show: Mock, life: Mock) -> None:
        lenovo_tac.main(["get-id", "--node", "tac1", "--handle", "0x8001"])
        lenovo_tac.main(["lifecycle", "--node", "tac2", "--handle", "0x8007"])
        node, handle = show.call_args[0]
        self.assertEqual((node.path, handle), (Path("/dev/tac1"), 0x8001))
        node, handle = life.call_args[0]
        self.assertEqual((node.path, handle), (Path("/dev/tac2"), 0x8007))

    def test_main_rejects_bad_arguments(self) -> None:
        with patch("sys.stderr", new_callable=io.StringIO):
            for argv in (
                ["get-id", "--node", "tac0", "--handle", "zz"],
                ["lifecycle", "--handle", "0x8000"],
            ):
                with self.assertRaises(SystemExit):
                    lenovo_tac.main(argv)


if __name__ == "__main__":
    unittest.main()

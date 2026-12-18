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
# along with Checkbox.  If not, see <http://www.gnu.org/licenses/>.

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import fpga_test

LIST_LOADED = """\
ID accelType   Base        slotLoc Accelerator
 1 XRT_FLAT    k24-star... 0       k24-starter-kits
"""
LIST_UNLOADED = """\
ID accelType   Base        slotLoc Accelerator
 1 XRT_FLAT    k24-star... -1      k24-starter-kits
"""
LIST_FPGAD = """\
-- ----------- ----------- ------- -----------
 1 -           -           -       k24_starter_kits.bit.bin
"""
CONNECTIONS = """\
Interface                  Plug                           Slot                 Notes
content[provider-content]  fpgad:provider-content         -                    -
dbus                       fpgad:cli-dbus                 fpgad:daemon-dbus    -
fpga                       fpgad:fpga                     :fpga                -
system-files               fpgad:device-tree-overlays     -                    -
"""  # noqa: E501
WRITE_LINE = (
    "[  635.62] fpga_manager fpga0: writing k24_starter_kits.bit.bin to "
    "Xilinx ZynqMP FPGA Manager"
)
LEAK_LINE = (
    "[ 3516.73] OF: overlay: WARNING: memory leak will occur if overlay "
    "removed, property: /fpga-region/firmware-name"
)
OOPS_LINE = "[  812.01] Internal error: Oops: 0000000096000004 [#1] SMP"
BITSTREAM = "/snap/provider/current/data/k24/k24_starter_kits.bit.bin"


def call(func, argv=None):
    """Run a subcommand quietly and return its exit code."""
    with redirect_stdout(io.StringIO()):
        return fpga_test.main([func] + (argv or []))


class TestParsers(unittest.TestCase):
    def test_parse_packages_deb(self):
        self.assertEqual(
            fpga_test.parse_packages(LIST_LOADED), {"k24-starter-kits": "0"}
        )
        self.assertEqual(
            fpga_test.parse_packages(LIST_UNLOADED),
            {"k24-starter-kits": "-1"},
        )

    def test_parse_packages_fpgad(self):
        self.assertEqual(
            fpga_test.parse_packages(LIST_FPGAD),
            {"k24_starter_kits.bit.bin": "-"},
        )

    def test_loaded_package(self):
        self.assertEqual(fpga_test.loaded_package({"a": "-1", "b": "0"}), "b")
        self.assertIsNone(fpga_test.loaded_package({"a": "-1"}))

    def test_bad_kernel_lines_only_new_errors(self):
        before = [OOPS_LINE]
        after = [OOPS_LINE, LEAK_LINE, WRITE_LINE]
        self.assertEqual(fpga_test.bad_kernel_lines(before, after), [])
        fw = "Direct firmware load for x.bit.bin failed with error -2"
        self.assertEqual(
            fpga_test.bad_kernel_lines([], [WRITE_LINE, fw]), [fw]
        )


class TestDetectBackend(unittest.TestCase):
    @patch("fpga_test.subprocess.call", return_value=0)
    @patch("fpga_test.shutil.which", return_value="/usr/bin/x")
    def test_fpgad_first(self, which, call_):
        self.assertEqual(fpga_test.detect_backend(), "fpgad")

    @patch("fpga_test.subprocess.call", return_value=1)
    @patch("fpga_test.shutil.which", return_value="/usr/bin/x")
    def test_deb(self, which, call_):
        self.assertEqual(fpga_test.detect_backend(), "deb")

    @patch("fpga_test.shutil.which", return_value=None)
    def test_none(self, which):
        self.assertEqual(fpga_test.detect_backend(), "none")


class SysfsTestCase(unittest.TestCase):
    """Fake fpga0 and overlay folders in a temporary directory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fpga0 = os.path.join(tmp.name, "fpga0")
        self.overlays = os.path.join(tmp.name, "overlays")
        os.makedirs(self.fpga0)
        os.makedirs(self.overlays)
        for name, value in (
            ("FPGA0", self.fpga0),
            ("OVERLAYS", self.overlays),
        ):
            patcher = patch.object(fpga_test, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.set_state("operating", "0")

    def set_state(self, state, flags):
        for name, value in (("state", state), ("flags", flags)):
            with open(os.path.join(self.fpga0, name), "w") as f:
                f.write(value + "\n")

    def set_overlay(self, applied):
        folder = os.path.join(self.overlays, "k24-starter-kits_image_1")
        if not applied:
            if os.path.isdir(folder):
                for name in os.listdir(folder):
                    os.remove(os.path.join(folder, name))
                os.rmdir(folder)
            return
        os.makedirs(folder, exist_ok=True)
        for name, value in (
            ("status", "applied"),
            ("path", "k24_starter_kits.dtbo"),
        ):
            with open(os.path.join(folder, name), "w") as f:
                f.write(value)


class TestFpgaManager(SysfsTestCase):
    def test_operating_passes(self):
        self.assertEqual(call("fpga-manager"), 0)

    def test_unknown_state_passes(self):
        self.set_state("unknown", "0")
        self.assertEqual(call("fpga-manager"), 0)

    def test_error_state_fails(self):
        self.set_state("firmware request error: 0xfffffffe", "0")
        self.assertEqual(call("fpga-manager"), 1)


class FakeDfxMgr:
    """Fake dfx-mgr-client: unload and load change the slot and overlay."""

    def __init__(self, test, unload_works=True):
        self.test = test
        self.loaded = True
        self.unload_works = unload_works
        self.calls = []

    def run(self, cmd):
        self.calls.append(cmd)
        if cmd[-1] == "-listPackage":
            return 0, LIST_LOADED if self.loaded else LIST_UNLOADED
        if "-unloadByName" in cmd or cmd[:2] == ["xmutil", "unloadapp"]:
            if self.unload_works:
                self.loaded = False
                self.test.set_overlay(False)
            return 0, ""
        if "-loadByName" in cmd or cmd[:2] == ["xmutil", "loadapp"]:
            self.loaded = True
            self.test.set_overlay(True)
            return 0, ""
        return 0, ""


@patch("fpga_test.kernel_log", return_value=[])
class TestUnloadLoad(SysfsTestCase):
    def setUp(self):
        super().setUp()
        self.set_overlay(True)

    def test_cycle_passes(self, klog):
        fake = FakeDfxMgr(self)
        with patch("fpga_test.run", side_effect=fake.run):
            self.assertEqual(call("unload-load"), 0)
        self.assertIn(
            ["dfx-mgr-client", "-unloadByName", "k24-starter-kits"],
            fake.calls,
        )

    def test_unload_that_does_nothing_fails(self, klog):
        # xmutil with dfx-mgr 2026.1 exits 0 but does not unload
        fake = FakeDfxMgr(self, unload_works=False)
        with patch("fpga_test.run", side_effect=fake.run):
            self.assertEqual(call("xmutil-cycle"), 1)

    def test_kernel_oops_fails(self, klog):
        klog.side_effect = [[], [OOPS_LINE]]
        fake = FakeDfxMgr(self)
        with patch("fpga_test.run", side_effect=fake.run):
            self.assertEqual(call("unload-load"), 1)

    def test_no_package_fails(self, klog):
        with patch("fpga_test.run", return_value=(0, LIST_UNLOADED)):
            self.assertEqual(call("unload-load"), 1)


class TestFpgadLoad(SysfsTestCase):
    def setUp(self):
        super().setUp()
        self.set_state("unknown", "20")
        tmp = tempfile.NamedTemporaryFile(suffix=".bit.bin", delete=False)
        tmp.close()
        self.addCleanup(os.remove, tmp.name)
        self.bitstream = tmp.name
        self.write = WRITE_LINE.replace(
            "k24_starter_kits.bit.bin", os.path.basename(tmp.name)
        )

    def fake_run(self, cmd):
        if cmd[:3] == ["fpgad", "set", "flags"]:
            self.set_state("unknown", cmd[3])
        if cmd[:3] == ["fpgad", "load", "bitstream"]:
            self.set_state("operating", "0")
        return 0, ""

    def test_load_passes(self):
        with patch("fpga_test.run", side_effect=self.fake_run), patch(
            "fpga_test.kernel_log", side_effect=[[], [self.write]]
        ):
            self.assertEqual(
                call("load-bitstream", ["--bitstream", self.bitstream]), 0
            )

    def test_remove_runs_before_load(self):
        with patch("fpga_test.run", side_effect=self.fake_run) as run, patch(
            "fpga_test.kernel_log", side_effect=[[], [self.write]]
        ):
            call("load-bitstream", ["--bitstream", self.bitstream])
        cmds = [c.args[0][:3] for c in run.call_args_list]
        self.assertLess(
            cmds.index(["fpgad", "remove", "bitstream"]),
            cmds.index(["fpgad", "load", "bitstream"]),
        )

    def test_no_write_in_kernel_log_fails(self):
        with patch("fpga_test.run", side_effect=self.fake_run), patch(
            "fpga_test.kernel_log", return_value=[]
        ):
            self.assertEqual(
                call("load-bitstream", ["--bitstream", self.bitstream]), 1
            )

    def test_missing_file_fails(self):
        self.assertEqual(
            call("load-bitstream", ["--bitstream", "/nonexistent.bit.bin"]),
            1,
        )


@patch("fpga_test.detect_backend", return_value="fpgad")
class TestNormalUser(SysfsTestCase):
    @patch("fpga_test.os.geteuid", return_value=1000)
    def test_fpgad_accepts_write_fails(self, uid, backend):
        with patch("fpga_test.run", return_value=(0, "")) as run:
            self.assertEqual(call("normal-user-denied"), 1)
        run.assert_called_once_with(["fpgad", "set", "flags", "0"])

    @patch("fpga_test.os.geteuid", return_value=1000)
    def test_fpgad_refuses_passes(self, uid, backend):
        with patch("fpga_test.run", return_value=(1, "Access denied")):
            self.assertEqual(call("normal-user-denied"), 0)

    @patch("fpga_test.os.geteuid", return_value=0)
    def test_root_fails(self, uid, backend):
        with patch("fpga_test.run", return_value=(1, "")):
            self.assertEqual(call("normal-user-denied"), 1)


class TestToolReady(unittest.TestCase):
    @patch("fpga_test.detect_backend", return_value="fpgad")
    def test_unconnected_plug_fails(self, backend):
        def fake_run(cmd):
            if cmd[1] == "connections":
                return 0, CONNECTIONS
            return 0, "| fpga0 | xlnx,zynqmp-pcap-fpga | operating |"

        with patch("fpga_test.run", side_effect=fake_run):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(fpga_test.main(["tool-ready"]), 1)
        # provider-content is optional, device-tree-overlays is not
        self.assertIn("fpgad:device-tree-overlays", out.getvalue())
        self.assertNotIn("'fpgad:provider-content'", out.getvalue())

    @patch("fpga_test.detect_backend", return_value="none")
    def test_no_tool_fails(self, backend):
        self.assertEqual(call("tool-ready"), 1)


@patch("fpga_test.detect_backend", return_value="deb")
class TestBadInput(SysfsTestCase):
    def test_deb_passes(self, backend):
        def fake_run(cmd):
            if cmd[-1] == "-listPackage":
                return 0, LIST_LOADED
            if cmd[0] == "systemctl":
                return 0, "active\n"
            return 255, "Option not recognized, Try again."

        with patch("fpga_test.run", side_effect=fake_run):
            self.assertEqual(call("bad-input"), 0)


class TestResource(unittest.TestCase):
    @patch("fpga_test.shutil.which", return_value=None)
    @patch("fpga_test.detect_backend", return_value="deb")
    def test_records(self, backend, which):
        out = io.StringIO()
        with patch.dict(os.environ, {"FPGA_BITSTREAM": "/x.bit.bin"}):
            with redirect_stdout(out):
                self.assertEqual(fpga_test.main(["resource"]), 0)
        self.assertEqual(
            out.getvalue(),
            "backend: deb\nbitstream_set: True\nxmutil: False\n\n",
        )


if __name__ == "__main__":
    unittest.main()

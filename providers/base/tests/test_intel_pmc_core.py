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

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import intel_pmc_core

CPUINFO = """processor\t: 0
vendor_id\t: GenuineIntel
cpu family\t: 6
model\t\t: 189
model name\t: Intel(R) Core(TM) Ultra 7 258V
flags\t\t: fpu vme

processor\t: 1
vendor_id\t: GenuineIntel
model name\t: second cpu
"""


class DetectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.driver_dir = self.root / "intel_pmc_core"
        self.debugfs_dir = self.root / "pmc_core"
        cpuinfo = self.root / "cpuinfo"
        cpuinfo.write_text(CPUINFO)
        self.pch_bridge_dir = self.root / "0000:00:1f.0"
        self.pch_bridge_dir.mkdir()
        self.set_pch_class("0x060100")
        for name, value in (
            ("DRIVER_DIR", self.driver_dir),
            ("DEBUGFS_DIR", self.debugfs_dir),
            ("PCH_BRIDGE_DIR", self.pch_bridge_dir),
            ("CPUINFO", cpuinfo),
        ):
            patcher = patch.object(intel_pmc_core, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def set_pch_class(self, pci_class):
        (self.pch_bridge_dir / "class").write_text(f"{pci_class}\n")

    def make_driver_dir(self, *devices):
        """Mimic /sys/bus/platform/drivers/intel_pmc_core."""
        self.driver_dir.mkdir()
        for name in ("bind", "unbind", "uevent"):
            (self.driver_dir / name).touch()
        (self.driver_dir / "module").symlink_to(self.root)
        for device in devices:
            (self.driver_dir / device).symlink_to(self.root)

    def run_detect(self):
        out = io.StringIO()
        with redirect_stdout(out):
            intel_pmc_core.detect()
        return out.getvalue()

    def test_bound_with_debugfs(self):
        self.make_driver_dir("INT33A1:00")
        self.debugfs_dir.mkdir()
        out = self.run_detect()
        self.assertIn("bound to: INT33A1:00\n", out)
        self.assertIn("is available", out)

    def test_bound_without_debugfs(self):
        self.make_driver_dir("intel_pmc_core.0")
        out = self.run_detect()
        self.assertIn("bound to: intel_pmc_core.0\n", out)
        self.assertIn("is not accessible", out)

    def test_bound_debugfs_permission_denied(self):
        self.make_driver_dir("INT33A1:00")
        with patch.object(
            intel_pmc_core,
            "DEBUGFS_DIR",
            Mock(**{"is_dir.side_effect": PermissionError}),
        ):
            out = self.run_detect()
        self.assertIn("is not accessible", out)

    def test_driver_not_loaded(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_detect()
        self.assertIn("driver is not loaded", str(cm.exception))
        self.assertIn("modinfo intel_pmc_core", str(cm.exception))

    def test_not_applicable_without_isa_bridge(self):
        # e.g. a server where 00:1f.0 is not an LPC/eSPI bridge
        self.set_pch_class("0x058000")
        out = self.run_detect()
        self.assertIn("class: 0x058000\n", out)
        self.assertIn("Not applicable", out)

    def test_not_applicable_without_pch_device(self):
        (self.pch_bridge_dir / "class").unlink()
        out = self.run_detect()
        self.assertIn("0000:00:1f.0 not found\n", out)
        self.assertIn("Not applicable", out)

    def test_driver_not_bound_prints_cpu_info(self):
        self.make_driver_dir()
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            intel_pmc_core.detect()
        self.assertIn("not bound to any device", str(cm.exception))
        self.assertEqual(
            out.getvalue(),
            "0000:00:1f.0 class: 0x060100\n"
            "vendor_id: GenuineIntel\n"
            "cpu family: 6\n"
            "model: 189\n"
            "model name: Intel(R) Core(TM) Ultra 7 258V\n",
        )


class MainTests(unittest.TestCase):
    @patch("intel_pmc_core.detect")
    def test_detect(self, mock_detect):
        intel_pmc_core.main(["detect"])
        mock_detect.assert_called_once_with()

    @patch("sys.stderr", new_callable=io.StringIO)
    def test_no_subcommand(self, _stderr):
        with self.assertRaises(SystemExit):
            intel_pmc_core.main([])


if __name__ == "__main__":
    unittest.main()

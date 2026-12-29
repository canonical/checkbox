import doctest
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import nvidia_driver_check
from nvidia_driver_check import (
    check_driver_available,
    check_module_signed,
    check_runtime_pm,
)


def load_tests(loader, tests, ignore):
    tests.addTests(doctest.DocTestSuite(nvidia_driver_check))
    return tests


@patch("builtins.print")
@patch("nvidia_driver_check.platform.release", return_value="6.8.0-1-generic")
@patch("nvidia_driver_check.subprocess.check_output")
class TestModuleSigned(unittest.TestCase):
    FILENAME = "/lib/modules/6.8.0-1-generic/kernel/nvidia-580/nvidia.ko"

    def test_signed_by_canonical(self, mock_check_output, *_):
        mock_check_output.side_effect = [
            self.FILENAME,
            "580.95.05",
            "Canonical Ltd. Kernel Module Signing",
        ]
        check_module_signed()
        mock_check_output.assert_called_with(
            ["modinfo", "-F", "signer", "nvidia"],
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )

    def test_not_signed(self, mock_check_output, _, mock_print):
        mock_check_output.side_effect = [
            "/lib/modules/6.8.0-1-generic/updates/dkms/nvidia.ko",
            "580.95.05",
            "",
        ]
        with self.assertRaises(SystemExit) as cm:
            check_module_signed()
        self.assertIn(
            "linux-modules-nvidia-580-6.8.0-1-generic", str(cm.exception)
        )
        mock_print.assert_any_call("nvidia module signer: (none)")

    def test_module_not_found(self, mock_check_output: Mock, *_) -> None:
        mock_check_output.side_effect = subprocess.CalledProcessError(
            1,
            ["modinfo", "-F", "filename", "nvidia"],
            stderr="modinfo: ERROR: Module nvidia not found.\n",
        )
        with self.assertRaises(SystemExit) as cm:
            check_module_signed()
        self.assertIn("kernel 6.8.0-1-generic", str(cm.exception))
        self.assertIn("Module nvidia not found.", str(cm.exception))
        mock_check_output.assert_called_once()

    def test_modinfo_not_found(self, mock_check_output: Mock, *_) -> None:
        mock_check_output.side_effect = FileNotFoundError
        with self.assertRaises(SystemExit) as cm:
            check_module_signed()
        self.assertIn("modinfo was not found", str(cm.exception))


UBUNTU_DRIVERS_DEVICES = """\
== /sys/devices/pci0000:00/0000:01:00.0 ==
modalias : pci:v000010DEd00001FB8sv00001028sd00000990bc03sc02i00
driver   : nvidia-driver-580 - distro non-free recommended
driver   : xserver-xorg-video-nouveau - distro free builtin

== /sys/devices/pci0000:00/0000:02:00.0 ==
modalias : pci:v000010DEd0000FFFFsv00001028sd00000990bc03sc02i00
driver   : xserver-xorg-video-nouveau - distro free builtin
"""


@patch(
    "nvidia_driver_check.subprocess.check_output",
    return_value=UBUNTU_DRIVERS_DEVICES,
)
class TestDriverAvailable(unittest.TestCase):
    @patch("builtins.print")
    def test_driver_available(self, *_):
        check_driver_available("/devices/pci0000:00/0000:01:00.0")

    @patch("builtins.print")
    def test_only_nouveau_available(self, *_):
        with self.assertRaises(SystemExit) as cm:
            check_driver_available("/devices/pci0000:00/0000:02:00.0")
        self.assertIn(
            "packages listed for it: xserver-xorg-video-nouveau",
            str(cm.exception),
        )


class TestRuntimePm(unittest.TestCase):
    BDF = "0000:01:00.0"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.sys_path = "/devices/pci0000:00/" + self.BDF
        self.device = root / "sys" / self.sys_path.lstrip("/")
        (self.device / "power").mkdir(parents=True)
        (self.device / "power" / "control").write_text("auto\n")
        self.set_runtime_status("suspended")
        proc_gpus = root / "proc"
        (proc_gpus / self.BDF).mkdir(parents=True)
        self.power_file = proc_gpus / self.BDF / "power"
        self.set_d3_status("Enabled (fine-grained)")

        patches = [
            patch.object(nvidia_driver_check, "NVIDIA_PROC_GPUS", proc_gpus),
            patch(
                "nvidia_driver_check.Path",
                side_effect=lambda p: Path(
                    str(p).replace("/sys", str(root / "sys"), 1)
                ),
            ),
            patch("nvidia_driver_check.shutil.which", return_value=None),
            patch("nvidia_driver_check.time.sleep"),
            patch(
                "nvidia_driver_check.subprocess.run",
                return_value=Mock(stdout=""),
            ),
            patch("builtins.print"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def set_runtime_status(self, status):
        (self.device / "power" / "runtime_status").write_text(status + "\n")

    def set_d3_status(self, status):
        self.power_file.write_text(
            "Runtime D3 status:          {}\n"
            "Video Memory:               Off\n".format(status)
        )

    def assert_skipped(self):
        self.set_runtime_status("active")
        check_runtime_pm(self.sys_path, 60)
        nvidia_driver_check.time.sleep.assert_not_called()

    def test_polls_until_suspended(self):
        self.set_runtime_status("active")
        sleep = nvidia_driver_check.time.sleep
        sleep.side_effect = lambda _: self.set_runtime_status("suspended")
        check_runtime_pm(self.sys_path, 60)
        sleep.assert_called_once_with(1)

    @patch("nvidia_driver_check.time.monotonic", side_effect=[0, 1, 61])
    def test_not_suspended_before_timeout(self, _):
        self.set_runtime_status("active")
        with self.assertRaises(SystemExit) as cm:
            check_runtime_pm(self.sys_path, 60)
        self.assertIn("still 'active'", str(cm.exception))
        nvidia_driver_check.subprocess.run.assert_called_once()

    def test_skip_when_runtime_d3_not_supported(self):
        self.set_d3_status("Not supported")
        self.assert_skipped()

    def test_skip_when_proc_file_is_missing(self):
        self.power_file.unlink()
        self.assert_skipped()

    def test_skip_when_d3_status_is_not_reported(self):
        self.power_file.write_text("Video Memory:               Off\n")
        self.assert_skipped()

    def test_skip_when_boot_vga(self):
        (self.device / "boot_vga").write_text("1\n")
        self.assert_skipped()

    @patch(
        "nvidia_driver_check.subprocess.check_output", return_value="nvidia"
    )
    def test_skip_when_prime_mode_is_not_on_demand(self, _):
        nvidia_driver_check.shutil.which.return_value = "/usr/bin/prime-select"
        self.assert_skipped()

    @patch(
        "nvidia_driver_check.subprocess.check_output", return_value="on-demand"
    )
    def test_runs_in_on_demand_mode(self, _):
        nvidia_driver_check.shutil.which.return_value = "/usr/bin/prime-select"
        self.set_runtime_status("active")
        with patch("nvidia_driver_check.time.monotonic", side_effect=[0, 61]):
            with self.assertRaises(SystemExit):
                check_runtime_pm(self.sys_path, 60)


class TestMain(unittest.TestCase):
    PATH = "/devices/pci0000:00/0000:01:00.0"

    @patch("nvidia_driver_check.check_module_signed")
    def test_module_signed(self, mock_check):
        nvidia_driver_check.main(["module-signed"])
        mock_check.assert_called_once_with()

    @patch("nvidia_driver_check.check_driver_available")
    def test_driver_available(self, mock_check):
        nvidia_driver_check.main(["driver-available", "--path", self.PATH])
        mock_check.assert_called_once_with(self.PATH)

    @patch("nvidia_driver_check.check_runtime_pm")
    def test_runtime_pm_default_timeout(self, mock_check):
        nvidia_driver_check.main(["runtime-pm", "--path", self.PATH])
        mock_check.assert_called_once_with(self.PATH, 60)

    @patch("nvidia_driver_check.check_runtime_pm")
    def test_runtime_pm_custom_timeout(self, mock_check):
        nvidia_driver_check.main(
            ["runtime-pm", "--path", self.PATH, "--timeout", "5"]
        )
        mock_check.assert_called_once_with(self.PATH, 5)

    def test_command_is_required(self):
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            nvidia_driver_check.main([])

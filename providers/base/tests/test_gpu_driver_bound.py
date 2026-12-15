import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gpu_driver_bound
from gpu_driver_bound import check_driver_bound


class TestCheckDriverBound(unittest.TestCase):
    BDF = "0000:01:00.0"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = "/devices/pci0000:00/" + self.BDF
        self.device = self.root / "sys" / self.path.lstrip("/")
        self.device.mkdir(parents=True)
        (self.device / "modalias").write_text("pci:v000010DEd00001FB8\n")
        root_patch = patch(
            "gpu_driver_bound.Path",
            side_effect=lambda first, *rest: Path(
                str(self.root) + first, *rest
            ),
        )
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def bind(self, driver):
        driver_dir = self.root / "sys" / "bus" / "pci" / "drivers" / driver
        driver_dir.mkdir(parents=True)
        (self.device / "driver").symlink_to(driver_dir)

    @patch("builtins.print")
    @patch(
        "gpu_driver_bound.subprocess.check_output",
        return_value="01:00.0 3D controller\n",
    )
    def test_bound_driver_passes(self, mock_check_output, mock_print):
        self.bind("nvidia")
        check_driver_bound(self.path)
        mock_check_output.assert_called_once_with(
            ["lspci", "-nnk", "-s", self.BDF], universal_newlines=True
        )
        mock_print.assert_any_call("01:00.0 3D controller")
        mock_print.assert_called_with(
            "0000:01:00.0 is bound to the nvidia driver"
        )

    @patch("builtins.print")
    def test_missing_device_fails(self, _):
        with self.assertRaises(SystemExit) as cm:
            check_driver_bound("/devices/pci0000:00/0000:02:00.0")
        self.assertIn("gone from the PCI bus", str(cm.exception))

    @patch("builtins.print")
    @patch("gpu_driver_bound.subprocess.check_output", return_value="")
    def test_placeholder_driver_fails(self, *_):
        self.bind("vfio-pci")
        with self.assertRaises(SystemExit) as cm:
            check_driver_bound(self.path)
        self.assertIn("bound to vfio-pci", str(cm.exception))

    @patch("builtins.print")
    @patch("gpu_driver_bound.subprocess.check_output", return_value="")
    @patch("gpu_driver_bound.print_unbound_diagnostics")
    def test_dangling_driver_link_counts_as_unbound(self, *_):
        (self.device / "driver").symlink_to(self.root / "gone")
        with self.assertRaises(SystemExit):
            check_driver_bound(self.path)

    @patch("builtins.print")
    @patch("gpu_driver_bound.subprocess.check_output")
    @patch("gpu_driver_bound.subprocess.run")
    def test_unbound_prints_diagnostics(
        self, mock_run, mock_check_output, mock_print
    ):
        (self.root / "sys" / "module" / "nouveau").mkdir(parents=True)
        mock_run.return_value = Mock(stdout="nvidia\nnouveau\n")
        mock_check_output.side_effect = [
            "01:00.0 3D controller\n",
            "kernel: nvidia 0000:01:00.0: probe failed\n"
            "kernel: unrelated message\n",
        ]
        with self.assertRaises(SystemExit) as cm:
            check_driver_bound(self.path)
        self.assertIn("no kernel driver is bound", str(cm.exception))
        mock_run.assert_called_once_with(
            ["modprobe", "--resolve-alias", "pci:v000010DEd00001FB8"],
            stdout=gpu_driver_bound.subprocess.PIPE,
            stderr=gpu_driver_bound.subprocess.DEVNULL,
            universal_newlines=True,
        )
        printed = [call[0][0] for call in mock_print.call_args_list if call[0]]
        self.assertIn("nvidia: not loaded\nnouveau: loaded", printed)
        self.assertIn("kernel: nvidia 0000:01:00.0: probe failed", printed)
        self.assertNotIn("kernel: unrelated message", "\n".join(printed))

    @patch("builtins.print")
    @patch("gpu_driver_bound.subprocess.check_output", return_value="")
    @patch("gpu_driver_bound.subprocess.run")
    def test_unbound_without_candidate_module(
        self, mock_run, mock_check_output, mock_print
    ):
        mock_run.return_value = Mock(stdout="")
        with self.assertRaises(SystemExit):
            check_driver_bound(self.path)
        mock_print.assert_any_call("(none)")


class TestMain(unittest.TestCase):
    @patch("gpu_driver_bound.check_driver_bound")
    def test_main_passes_path(self, mock_check):
        gpu_driver_bound.main(["--path", "/devices/pci0000:00/0000:01:00.0"])
        mock_check.assert_called_once_with("/devices/pci0000:00/0000:01:00.0")

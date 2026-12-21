import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from subprocess import CompletedProcess
from unittest.mock import patch

import optee_helper

INITRAMFS_SUPPLICANT = "352 @tee-supplicant --fs-parent-path /run/mnt/tee-data"
SNAP_SUPPLICANT = (
    "1234 tee-supplicant --fs-parent-path /var/snap/x-test/common/lib/"
    "optee-fs --ta-path /var/snap/x-test/common/lib/optee_armtz "
    "--plugin-path /var/snap/x-test/common/usr/lib/tee-supplicant/plugins"
)


def _proc(returncode=0, stdout="", stderr=""):
    return CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


class TestFindSupplicant(unittest.TestCase):
    @patch("optee_helper.subprocess.run")
    def test_splits_pid_and_cmdline(self, mock_run):
        mock_run.return_value = _proc(stdout=INITRAMFS_SUPPLICANT + "\n")
        self.assertEqual(
            optee_helper._find_supplicant(),
            ("352", "@tee-supplicant --fs-parent-path /run/mnt/tee-data"),
        )


class TestLookupOpteeVersion(unittest.TestCase):
    @patch("optee_helper.subprocess.run")
    def test_found_in_journal(self, mock_run):
        mock_run.return_value = _proc(
            stdout=b"Dec 01 kernel: optee: revision 3.19 (775f68ac)\n"
        )
        self.assertEqual(optee_helper._lookup_optee_version(), "3.19")
        self.assertEqual(mock_run.call_count, 1)

    @patch("optee_helper.subprocess.run")
    def test_version_spelling(self, mock_run):
        mock_run.return_value = _proc(stdout=b"kernel: optee: version 3.19\n")
        self.assertEqual(optee_helper._lookup_optee_version(), "3.19")

    @patch("optee_helper.subprocess.run")
    def test_falls_back_to_dmesg(self, mock_run):
        mock_run.side_effect = [
            _proc(returncode=1, stdout=b"-- No entries --\n", stderr=b""),
            _proc(stdout=b"[    7.98] optee: revision 3.19 (775f68ac)\n"),
        ]
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(optee_helper._lookup_optee_version(), "3.19")
        self.assertEqual(mock_run.call_args[0][0], ["dmesg"])
        self.assertIn("return code 1", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    @patch("optee_helper.subprocess.run")
    def test_not_found_anywhere(self, mock_run):
        mock_run.side_effect = [
            _proc(returncode=1, stdout=b"", stderr=b""),
            OSError("dmesg: not found"),
        ]
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()) as out:
            self.assertIsNone(optee_helper._lookup_optee_version())
        self.assertIn("journalctl", err.getvalue())
        self.assertIn("Cannot run 'dmesg'", err.getvalue())
        self.assertEqual(out.getvalue(), "")


class TestSupplicantServesTaDir(unittest.TestCase):
    def test_snap_supplicant_with_ta_path(self):
        self.assertTrue(
            optee_helper._supplicant_serves_ta_dir(SNAP_SUPPLICANT)
        )

    def test_snap_supplicant_400_with_ta_dir(self):
        self.assertTrue(
            optee_helper._supplicant_serves_ta_dir(
                "tee-supplicant --ta-dir /var/snap/x-test/common/lib/"
                "optee_armtz"
            )
        )

    def test_initramfs_supplicant_without_ta_dir(self):
        self.assertFalse(
            optee_helper._supplicant_serves_ta_dir(INITRAMFS_SUPPLICANT)
        )


@patch.dict(os.environ, {"XTEST": "x-test"})
@patch("optee_helper.stage_ta_for_supplicant")
@patch("optee_helper.install_ta")
# autospec: the mock must reject a call that the real find_ta_path(snap_name)
# would reject, otherwise a wrong call site passes here and fails on the DUT.
@patch(
    "optee_helper.find_ta_path",
    autospec=True,
    return_value="/var/snap/x/optee_armtz",
)
@patch("optee_helper._run_command", return_value=_proc())
@patch("optee_helper.look_up_app", return_value="x-test.xtest")
class TestLaunchXtestTaDelivery(unittest.TestCase):
    @patch(
        "optee_helper._find_supplicant",
        return_value=("352", INITRAMFS_SUPPLICANT),
    )
    @patch("optee_helper._lookup_optee_version", return_value="4.2")
    def test_4x_supplicant_without_ta_dir_stages(self, *_):
        optee_helper.launch_xtest("regression", "4101")
        optee_helper.find_ta_path.assert_called_once_with("x-test")
        optee_helper.stage_ta_for_supplicant.assert_called_once_with(
            "/var/snap/x/optee_armtz", "/proc/352/root"
        )
        optee_helper.install_ta.assert_not_called()

    @patch(
        "optee_helper._find_supplicant", return_value=("1234", SNAP_SUPPLICANT)
    )
    @patch("optee_helper._lookup_optee_version", return_value="4.2")
    def test_4x_snap_supplicant_does_nothing(self, *_):
        optee_helper.launch_xtest("regression", "4101")
        optee_helper.stage_ta_for_supplicant.assert_not_called()
        optee_helper.install_ta.assert_not_called()

    @patch(
        "optee_helper._find_supplicant", return_value=("1234", SNAP_SUPPLICANT)
    )
    @patch("optee_helper._lookup_optee_version", return_value="3.19")
    def test_pre_4x_still_installs(self, *_):
        optee_helper.launch_xtest("regression", "4101")
        optee_helper.install_ta.assert_called_once_with(
            "x-test.xtest", "/var/snap/x/optee_armtz"
        )
        optee_helper.stage_ta_for_supplicant.assert_not_called()


class TestStageTaForSupplicant(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ta_path = os.path.join(self.tmp.name, "optee_armtz")
        os.mkdir(self.ta_path)
        for name in ("b.ta", "a.ta", "version"):
            with open(os.path.join(self.ta_path, name), "w") as fp:
                fp.write(name)
        self.root = os.path.join(self.tmp.name, "root")
        os.mkdir(self.root)

    def test_copies_only_ta_files_into_default_dir_under_root(self):
        with redirect_stdout(io.StringIO()) as out:
            optee_helper.stage_ta_for_supplicant(self.ta_path, self.root)
        dest = os.path.join(self.root, "lib", "optee_armtz")
        self.assertEqual(sorted(os.listdir(dest)), ["a.ta", "b.ta"])
        self.assertIn("Staged 2 TAs into {}".format(dest), out.getvalue())

    def test_repeat_overwrites_without_error(self):
        with redirect_stdout(io.StringIO()):
            optee_helper.stage_ta_for_supplicant(self.ta_path, self.root)
            optee_helper.stage_ta_for_supplicant(self.ta_path, self.root)
        dest = os.path.join(self.root, "lib", "optee_armtz")
        self.assertEqual(sorted(os.listdir(dest)), ["a.ta", "b.ta"])

    def test_unwritable_root_is_reported_not_raised(self):
        not_a_dir = os.path.join(self.tmp.name, "file")
        with open(not_a_dir, "w") as fp:
            fp.write("x")
        with redirect_stdout(io.StringIO()) as out:
            optee_helper.stage_ta_for_supplicant(self.ta_path, not_a_dir)
        self.assertIn("Cannot stage TAs into", out.getvalue())


if __name__ == "__main__":
    unittest.main()

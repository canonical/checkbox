#!/usr/bin/env python3
# Copyright 2024 Canonical Ltd.
# Written by:
#   Hanhsuan Lee <hanhsuan.lee@canonical.com>
#   Zhongning Li <zhongning.li@canonical.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 3,
# as published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.


from io import StringIO
from pathlib import Path, PosixPath
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest as ut
from unittest.mock import MagicMock, patch

import gl_support

TEST_DATA_DIR = Path(__file__).parent / "test_data"


class TestGLSupportTests(ut.TestCase):
    def setUp(self) -> None:
        gl_support.CHECKBOX_RUNTIME = None

    @patch.dict("os.environ", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"})
    @patch("sys.argv", ["gl_support_test.py"])
    @patch("platform.uname")
    @patch("subprocess.check_output")
    def test_happy_path(
        self,
        mock_check_output: MagicMock,
        mock_uname: MagicMock,
    ):
        for arch in "x86_64", "aarch64":
            mock_uname().machine = arch

            with (TEST_DATA_DIR / "glmark2_ok.txt").open() as f:
                mock_check_output.return_value = f.read()
                gl_support.main()

    @patch.dict("os.environ", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"})
    @patch("sys.argv", ["gl_support_test.py"])
    @patch("subprocess.check_output")
    def test_happy_path_es2(
        self,
        mock_check_output: MagicMock,
    ):

        with (TEST_DATA_DIR / "glmark2_es2_ok.txt").open() as f:
            mock_check_output.return_value = f.read()
            gl_support.main()

    @patch.dict("os.environ", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"})
    @patch("sys.argv", ["gl_support_test.py"])
    @patch("subprocess.check_output")
    def test_llvmpipe_path(
        self,
        mock_check_output: MagicMock,
    ):
        with (TEST_DATA_DIR / "glmark2_llvmpipe.txt").open() as f:
            mock_check_output.return_value = f.read()
            self.assertRaises(SystemExit, gl_support.main)

    @patch.dict("os.environ", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"})
    @patch("sys.argv", ["gl_support_test.py"])
    @patch("subprocess.check_output")
    def test_llvmpipe_path_es2(
        self,
        mock_check_output: MagicMock,
    ):
        with (TEST_DATA_DIR / "glmark2_es2_llvmpipe.txt").open() as f:
            mock_check_output.return_value = f.read()
            self.assertRaises(SystemExit, gl_support.main)

    @patch.dict("os.environ", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"})
    @patch("sys.argv", ["gl_support_test.py"])
    @patch("subprocess.check_output")
    def test_version_too_old_path_x86(
        self,
        mock_check_output: MagicMock,
    ):

        with (TEST_DATA_DIR / "glmark2_version_too_old.txt").open() as f:
            mock_check_output.return_value = f.read()
            with self.assertRaises(SystemExit) as ar:
                gl_support.main()
                self.assertEqual(
                    ar.msg,
                    "The minimum required OpenGL version is 3.0, but got 2.1",
                )

    @patch("gl_support.GLSupportTester.pick_glmark2_executable")
    @patch("os.path.exists")
    @patch("os.path.islink")
    @patch("os.unlink")
    @patch("os.symlink")
    @patch("subprocess.check_output")
    def test_cleanup_glmark2_data_symlink(
        self,
        _: MagicMock,
        mock_symlink: MagicMock,
        mock_unlink: MagicMock,
        mock_islink: MagicMock,
        mock_path_exists: MagicMock,
        mock_pick_glmark2_executable: MagicMock,
    ):
        mock_pick_glmark2_executable.return_value = "glmark2"
        tester = gl_support.GLSupportTester()

        for is_snap in (True, False):
            with patch.dict(
                "os.environ",
                {
                    "CHECKBOX_RUNTIME": (
                        "/snap/runtime/path/" if is_snap else ""
                    ),
                    "DISPLAY": ":0",
                    "XDG_SESSION_TYPE": "wayland",
                },
            ):
                mock_islink.return_value = is_snap
                # deb case, the file actually exists
                mock_path_exists.return_value = not is_snap
                # hack for this unittest, since we import gl_support early
                # so the variable assignment was already done during import
                gl_support.CHECKBOX_RUNTIME = PosixPath("/snap/runtime/path/")

                tester.call_glmark2_validate()

                if is_snap:
                    mock_symlink.assert_called_once_with(
                        PosixPath("/snap/runtime/path/usr/share/glmark2"),
                        PosixPath("/usr/share/glmark2"),
                        target_is_directory=True,
                    )

                    mock_unlink.assert_called_once_with(
                        PosixPath("/usr/share/glmark2")
                    )
                else:
                    mock_symlink.assert_not_called()
                    mock_unlink.assert_not_called()

                mock_symlink.reset_mock()
                mock_unlink.reset_mock()
            gl_support.CHECKBOX_RUNTIME = None

    @patch.dict("os.environ", {"XDG_SESSION_TYPE": "tty"}, clear=True)
    @patch("subprocess.check_output")
    def test_bad_session_type_prints_sessions(self, mock_check_output):
        mock_check_output.return_value = "No sessions."
        with patch("sys.stdout", new_callable=StringIO) as out:
            with self.assertRaises(SystemExit) as ar:
                gl_support.GLSupportTester().call_glmark2_validate()
        self.assertIn("Unsupported session type: 'tty'", str(ar.exception))
        self.assertIn("DISPLAY=None", out.getvalue())
        self.assertIn("No sessions.", out.getvalue())

    @patch.dict("os.environ", {"XDG_SESSION_TYPE": "wayland"})
    @patch("gl_support.print_gpu_diagnostics")
    @patch("subprocess.check_output")
    def test_glmark2_failure(self, mock_check_output, mock_diagnostics):
        mock_check_output.side_effect = sp.CalledProcessError(-11, "glmark2")
        with self.assertRaises(SystemExit) as ar:
            gl_support.GLSupportTester().call_glmark2_validate()
        self.assertIn("SIGSEGV", str(ar.exception))
        mock_diagnostics.assert_called_once_with()

    def test_print_gpu_diagnostics(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dri" / "card0").mkdir(parents=True)
            (root / "drm" / "card0" / "device").mkdir(parents=True)
            (root / "i915").mkdir()
            (root / "drm" / "card0" / "device" / "driver").symlink_to(
                root / "i915"
            )
            with patch("sys.stdout", new_callable=StringIO) as out:
                gl_support.print_gpu_diagnostics(
                    root / "dri", root / "drm", root / "cmdline"
                )
        self.assertIn("card0 kernel driver: i915", out.getvalue())

    @patch.dict("os.environ", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"})
    @patch("shutil.which")
    @patch("gl_support.GLSupportTester.pick_glmark2_executable")
    @patch("subprocess.check_output")
    def test_glmark2_cmd_override(
        self,
        mock_check_output: MagicMock,
        mock_pick_exec: MagicMock,
        mock_which: MagicMock,
    ):
        mock_which.return_value = None
        self.assertRaises(
            SystemExit,
            lambda: gl_support.GLSupportTester().call_glmark2_validate(
                "this-doesnt-exist"
            ),
        )

        mock_which.return_value = "/usr/bin/this-exists"
        mock_pick_exec.reset_mock()
        gl_support.GLSupportTester().call_glmark2_validate("this-exists")
        # [0] first call -> [0] first argument -> [0] first list element
        self.assertEqual(mock_check_output.call_args[0][0][0], "this-exists")

    def test_pick_es2_for_all_non_x86(self):
        self.assertEqual(
            gl_support.GLSupportTester().pick_glmark2_executable(
                "wayland", "mips"
            ),
            "glmark2-es2-wayland",
        )
        self.assertEqual(
            gl_support.GLSupportTester().pick_glmark2_executable(
                "x11", "aarch64"
            ),
            "glmark2-es2",
        )

    @patch.dict(
        "os.environ",
        {
            "USER_DEFINED_GL_LD_LIBRARY_PATH": "/opt/gpu-a:/opt/gpu-b",
            "LD_LIBRARY_PATH": "/snap/runtime/usr/lib",
        },
        clear=True,
    )
    def test_build_glmark2_env_prepends_user_path(self):
        env = gl_support.GLSupportTester().build_glmark2_env()
        self.assertEqual(
            env["LD_LIBRARY_PATH"],
            "/opt/gpu-a:/opt/gpu-b:/snap/runtime/usr/lib",
        )

    @patch.dict(
        "os.environ", {"LD_LIBRARY_PATH": "/snap/runtime/usr/lib"}, clear=True
    )
    def test_build_glmark2_env_unchanged_without_user_path(self):
        env = gl_support.GLSupportTester().build_glmark2_env()
        self.assertEqual(env["LD_LIBRARY_PATH"], "/snap/runtime/usr/lib")


if __name__ == "__main__":
    ut.main()

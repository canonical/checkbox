#!/usr/bin/env python3
# Copyright 2025 Canonical Ltd.
# All rights reserved.
#
# Authors:
#   Fernando Bravo <fernando.bravo.hernandez@canonical.com>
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

import unittest
import subprocess
from unittest.mock import Mock, call, mock_open, patch

from kernel_package_resource import get_kernel_package_info, main


class TestKernelPackageResource(unittest.TestCase):

    @patch("kernel_package_resource.get_release_info")
    @patch("kernel_package_resource.get_kernel_snap")
    def test_get_kernel_package_info_core(
        self, mock_get_kernel_snap, mock_get_release_info
    ):
        "Test the function to get the kernel package info on Ubuntu Core"
        mock_get_kernel_snap.return_value = "pc-kernel"
        mock_get_release_info.return_value = {"distributor_id": "Ubuntu Core"}
        result = get_kernel_package_info()
        self.assertEqual(result, ("pc-kernel", "snap"))

    @patch("kernel_package_resource.subprocess.check_output")
    @patch(
        "kernel_package_resource.get_release_info",
        return_value={"distributor_id": "Ubuntu"},
    )
    def test_get_kernel_package_info_non_core(
        self, mock_get_release_info, mock_check_output
    ):
        "Test the function to get the kernel package info on classic"
        mock_check_output.return_value = "installed\tlinux\n"
        result = get_kernel_package_info()
        self.assertEqual(result, ("linux", "deb"))

    @patch("checkbox_ng.support.snap_utils.system.distro.id")
    @patch("checkbox_ng.support.release_info.get_release_file_content")
    @patch("kernel_package_resource.subprocess.check_output")
    @patch("kernel_package_resource.get_kernel_snap", return_value=None)
    def test_strict_snap_on_classic_host(
        self,
        mock_get_kernel_snap,
        mock_check_output,
        mock_release_file,
        mock_distro_id,
    ):
        mock_distro_id.return_value = "ubuntu-core"
        mock_release_file.return_value = 'NAME="Ubuntu"\nVERSION_ID="24.04"\n'
        mock_check_output.return_value = "installed\tlinux\n"

        with patch("builtins.print") as mock_print:
            main()

        self.assertIn(
            "/var/lib/snapd/hostfs/var/lib/dpkg",
            mock_check_output.call_args.args[0],
        )
        mock_print.assert_has_calls(
            [call("name: linux"), call("type: deb"), call("release: 24.04")]
        )

    @patch(
        "kernel_package_resource.get_release_info",
        return_value={"distributor_id": "Ubuntu"},
    )
    @patch("kernel_package_resource.subprocess.check_output")
    def test_missing_kernel_package(
        self, mock_check_output, mock_get_release_info
    ):
        mock_check_output.side_effect = subprocess.CalledProcessError(
            1, "dpkg-query"
        )
        with patch("pathlib.Path.open", mock_open()):
            self.assertEqual(get_kernel_package_info(), (None, "deb"))

    @patch("kernel_package_resource.get_release_info")
    @patch("kernel_package_resource.get_kernel_package_info")
    def test_main(self, mock_get_kernel_package_info, mock_get_release_info):
        "Test the main function"
        mock_get_release_info.return_value = {"release": "22.04"}
        mock_get_kernel_package_info.return_value = ("linux", "deb")
        with patch("builtins.print") as mock_print:
            main()

        mock_print.assert_has_calls(
            [call("name: linux"), call("type: deb"), call("release: 22.04")]
        )

    @patch("kernel_package_resource.get_release_info")
    def test_main_no_release(self, mock_get_release_info):
        "Test the main function with no release"
        mock_get_release_info.return_value = {}
        with self.assertRaises(SystemExit) as cm:
            main()
        self.assertEqual(
            str(cm.exception), "Unable to get release information."
        )

    @patch("kernel_package_resource.get_release_info", Mock())
    @patch("kernel_package_resource.get_kernel_package_info")
    def test_main_no_kernel_package(self, mock_get_kernel_package_info):
        "Test the main function with no kernel package"
        mock_get_kernel_package_info.return_value = (None, None)
        with self.assertRaises(SystemExit) as cm:
            main()
        self.assertEqual(str(cm.exception), "No kernel package found.")

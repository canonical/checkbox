#!/usr/bin/env python3
# Copyright 2023 Canonical Ltd.
# Written by:
#   Nancy Chen <nancy.chen@canonical.com>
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

import os
import tempfile
import unittest
from unittest.mock import patch

import boot_mode_test_snappy
from boot_mode_test_snappy import (
    check_uefi_secure_boot,
    get_bootloader,
    get_uboot_kernel,
    is_pe_image,
    main,
)

GUID = boot_mode_test_snappy.EFI_GLOBAL_VARIABLE_GUID


class TestBootModeTestSnappy(unittest.TestCase):
    def test_get_bootloader(self):
        """Test for get_bootloader function"""
        kdrp_kdrp_k4500_gadget_yaml = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "test_data/kdrp-kdrp-k4500-gadget.yaml",
        )
        self.assertEqual("u-boot", get_bootloader(kdrp_kdrp_k4500_gadget_yaml))

    def test_get_uboot_kernel(self):
        """
        Test if system-backup interface is included in kernel.img file path
        https://snapcraft.io/docs/the-system-backup-interface
        """
        self.assertIn(
            "/var/lib/snapd/hostfs/boot/uboot/", get_uboot_kernel("kernel")
        )


class TestUefiSecureBoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.efivars = os.path.join(self.tmp.name, "efivars")
        os.mkdir(self.efivars)
        patcher = patch.object(
            boot_mode_test_snappy, "EFIVARS_DIR", self.efivars
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        os.mkdir(os.path.join(self.tmp.name, "k_2.snap"))
        self.rel = "k_2.snap\\kernel.img"
        self.boot_kernel = self._write("k_2.snap/kernel.img", b"MZ uki")
        self.snap_kernel = self._write("snap-kernel.img", b"MZ uki")

    def _write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def _set_efivar(self, name, value, guid=GUID):
        self._write(
            "efivars/{}-{}".format(name, guid), b"\x06\x00\x00\x00" + value
        )

    def _set_loaded_image(self, path):
        self._set_efivar(
            "LoaderImageIdentifier",
            (path + "\0").encode("utf-16-le"),
            boot_mode_test_snappy.SYSTEMD_LOADER_GUID,
        )

    def test_is_pe_image(self):
        self.assertTrue(is_pe_image(self.boot_kernel))
        fit = self._write("fit.img", b"\xd0\x0d\xfe\xed")
        self.assertFalse(is_pe_image(fit))

    def test_secure_boot_enabled(self):
        self._set_efivar("SecureBoot", b"\x01")
        check_uefi_secure_boot(self.boot_kernel, self.snap_kernel)

    def test_secure_boot_disabled(self):
        self._set_efivar("SecureBoot", b"\x00")
        with self.assertRaisesRegex(SystemExit, "not enabled"):
            check_uefi_secure_boot(self.boot_kernel, self.snap_kernel)

    def test_missing_efivar(self):
        with self.assertRaisesRegex(SystemExit, "SecureBoot not found"):
            check_uefi_secure_boot(self.boot_kernel, self.snap_kernel)

    def test_booted_image_matches(self):
        self._set_efivar("SecureBoot", b"\x01")
        self._set_loaded_image("/\\uboot\\ubuntu\\{}".format(self.rel))
        check_uefi_secure_boot(self.boot_kernel, self.snap_kernel)

    def test_booted_image_other_revision(self):
        self._set_efivar("SecureBoot", b"\x01")
        self._set_loaded_image("/\\uboot\\ubuntu\\k_1.snap\\kernel.img")
        with self.assertRaisesRegex(SystemExit, "booted image is not"):
            check_uefi_secure_boot(self.boot_kernel, self.snap_kernel)

    def test_kernel_mismatch(self):
        self._set_efivar("SecureBoot", b"\x01")
        other = self._write("other.img", b"MZ other")
        with self.assertRaisesRegex(SystemExit, "do not match"):
            check_uefi_secure_boot(self.boot_kernel, other)

    @patch("boot_mode_test_snappy.get_uboot_kernel")
    @patch("boot_mode_test_snappy.get_bootloader", return_value="u-boot")
    @patch("os.path.exists", side_effect=[True, False])
    def test_main_missing_boot_kernel(self, _exists, _bootloader, mock_k):
        mock_k.return_value = "/missing/kernel.img"
        with patch("sys.argv", ["prog", "gadget", "kernel"]):
            with self.assertRaisesRegex(SystemExit, "not found"):
                main()

    @patch("boot_mode_test_snappy.fitdumpimage")
    @patch("boot_mode_test_snappy.check_uefi_secure_boot")
    @patch("boot_mode_test_snappy.get_uboot_kernel")
    @patch("boot_mode_test_snappy.get_bootloader", return_value="u-boot")
    @patch("os.path.exists", return_value=True)
    def test_main_uboot_uki_uses_uefi_check(
        self, _exists, _bootloader, mock_kernel, mock_uefi, mock_fit
    ):
        mock_kernel.return_value = self.boot_kernel
        with patch("sys.argv", ["prog", "gadget", "kernel"]):
            main()
        mock_uefi.assert_called_once_with(
            self.boot_kernel, "/snap/kernel/current/kernel.img"
        )
        mock_fit.assert_not_called()

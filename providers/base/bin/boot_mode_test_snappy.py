#!/usr/bin/env python3
# Copyright 2018-2019 Canonical Ltd.
# Written by:
#   Jonathan Cave <jonathan.cave@canonical.com>
#   Sylvain Pineau <sylvain.pineau@canonical.com>

import hashlib
import io
import os
import re
import shutil
import sys
import subprocess as sp
import tempfile
from typing import Optional

import yaml

from checkbox_support.snap_utils.system import get_lk_bootimg_path

EFI_GLOBAL_VARIABLE_GUID = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
SYSTEMD_LOADER_GUID = "4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
EFIVARS_DIR = "/sys/firmware/efi/efivars"


def fitdumpimage(filename):
    cmd = f"dumpimage -l {filename}"
    try:
        out = sp.check_output(cmd, shell=True, stderr=sp.STDOUT).decode(
            sys.stdout.encoding
        )
    except sp.CalledProcessError as e:
        raise SystemExit(
            "ERROR: {} failed: {}".format(cmd, e.output.decode().strip())
        )
    buf = io.StringIO(out)

    # first line should identify FIT file
    if not buf.readline().startswith("FIT description"):
        raise SystemExit("ERROR: expected FIT image description")

    # second line contains some metadata, skip it
    buf.readline()

    # from then on should get blocks of text describing the objects that were
    # combined in to the FIT image e.g. kernel, ramdisk, device tree
    image_config_re = re.compile(
        r"(?:^\ Image|Configuration)\ \d+\ \((\S+)\)$"
    )
    configuration_re = re.compile(r"^\ Default Configuration")
    objects = {}
    name = ""
    while True:
        line = buf.readline()
        # stop at end
        if line == "":
            break
        # interested in storing image information
        match = image_config_re.search(line)
        if match:
            name = match.group(1)
            objects[name] = {}
            continue
        # not interested in the default configuration
        if configuration_re.search(line):
            name = ""
            continue
        # while in an image/config section store the info
        if name != "":
            entries = [s.strip() for s in line.split(":", 1)]
            objects[name][entries[0]] = entries[1]
    return objects


def get_bootloader(gadget_yaml):
    """Parse gadget.yaml to get bootloader"""
    bootloader = None
    with open(gadget_yaml) as f:
        data = yaml.load(f, Loader=yaml.SafeLoader)
        for k in data["volumes"].keys():
            if "bootloader" not in data["volumes"][k]:
                continue
            bootloader = data["volumes"][k]["bootloader"]
    if not bootloader:
        raise SystemExit("ERROR: could not find name of bootloader")

    if bootloader not in ("u-boot", "grub", "lk"):
        raise SystemExit(f"ERROR: Unexpected bootloader name {bootloader}")
    print(f"Bootloader is {bootloader}\n")
    return bootloader


def get_uboot_kernel(kernel):
    """Get u-boot kernel path"""
    kernel_rev = os.path.basename(os.path.realpath(f"/snap/{kernel}/current"))
    # update boot kernel path according to
    # https://snapcraft.io/docs/the-system-backup-interface
    return "/var/lib/snapd/hostfs/boot/uboot/{}_{}.snap/kernel.img".format(
        kernel, kernel_rev
    )


def is_pe_image(path: str) -> bool:
    """
    Return True if path is a PE/COFF (EFI) binary, such as a UKI that
    u-boot starts with bootefi, rather than a FIT image.
    """
    with open(path, "rb") as f:
        return f.read(2) == b"MZ"


def read_efivar(
    name: str, guid: str = EFI_GLOBAL_VARIABLE_GUID
) -> Optional[bytes]:
    """
    Return the value of an EFI variable, or None if it does not exist.
    In efivarfs the first 4 bytes are the variable attributes.
    """
    path = os.path.join(EFIVARS_DIR, "{}-{}".format(name, guid))
    try:
        with open(path, "rb") as f:
            return f.read()[4:]
    except FileNotFoundError:
        return None
    except OSError as e:
        raise SystemExit(
            "ERROR: cannot read EFI variable {}: {}".format(name, e)
        )


def sha256sum(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_uefi_secure_boot(boot_kernel: str, snap_kernel: str) -> None:
    """
    Secure Boot check for EBBR u-boot systems (e.g. MediaTek Genio on
    Ubuntu Core) that boot an EFI kernel image (a UKI) through bootefi.
    U-Boot verifies the image against the UEFI db when Secure Boot is on,
    so check that Secure Boot is on and that the booted image is the one
    in the current kernel snap. SecureBoot is 1 only in User or Deployed
    mode, so SetupMode needs no separate check. The chain of trust up to
    U-Boot and the device tree loaded by U-Boot are not covered.
    """
    print("Kernel image is an EFI binary, checking UEFI Secure Boot...\n")
    secure_boot = read_efivar("SecureBoot")
    if secure_boot is None:
        raise SystemExit("ERROR: EFI variable SecureBoot not found")
    print("SecureBoot={}".format(secure_boot[0]))
    if secure_boot[0] != 1:
        raise SystemExit("ERROR: UEFI Secure Boot is not enabled")

    # Set by systemd-stub to the path of the image the firmware loaded
    loaded = read_efivar("LoaderImageIdentifier", SYSTEMD_LOADER_GUID)
    if loaded is not None:
        loaded = loaded.decode("utf-16-le").rstrip("\0")
        print("Booted image: {}".format(loaded))
        expected = "\\" + "\\".join(boot_kernel.split("/")[-2:])
        if not loaded.endswith(expected):
            raise SystemExit(
                "ERROR: booted image is not {}".format(boot_kernel)
            )

    if sha256sum(boot_kernel) != sha256sum(snap_kernel):
        raise SystemExit(
            "ERROR: boot kernel and current snap kernel do not match"
        )
    print("Kernel images in current snap and u-boot match\n")


def main():
    if len(sys.argv) != 3:
        raise SystemExit("ERROR: please supply gadget & kernel name")
    gadget = sys.argv[1]
    kernel = sys.argv[2]

    gadget_yaml = os.path.join("/snap", gadget, "current/meta/gadget.yaml")

    if not os.path.exists(gadget_yaml):
        raise SystemExit(f"ERROR: failed to find gadget.yaml at {gadget_yaml}")

    bootloader = get_bootloader(gadget_yaml)

    if bootloader == "u-boot":
        boot_kernel = get_uboot_kernel(kernel)
        if not os.path.exists(boot_kernel):
            raise SystemExit(f"ERROR: boot kernel {boot_kernel} not found")

        if is_pe_image(boot_kernel):
            check_uefi_secure_boot(
                boot_kernel, f"/snap/{kernel}/current/kernel.img"
            )
            print("Secure Boot appears to be enabled on this system")
            return

        print("Parsing FIT image information...\n")

        boot_objects = fitdumpimage(boot_kernel)

        for obj, attrs in boot_objects.items():
            if obj == "conf":
                continue
            print(f"Checking object {obj}")
            if "Sign value" not in attrs:
                raise SystemExit("ERROR: no sign value found for object")
            print('Found "Sign value"')
            if len(attrs["Sign value"]) != 512:
                raise SystemExit("ERROR: unexpected sign value size")
            if all(s in attrs["Sign algo"] for s in ["sha256", "rsa2048"]):
                print("Found expected signing algorithms")
            else:
                raise SystemExit(
                    "ERROR: unexpected signing algorithms {}".format(
                        attrs["Sign algo"]
                    )
                )
            print()

        # check that all parts of the fit image have
        snap_kernel = f"/snap/{kernel}/current/kernel.img"
        snap_objects = fitdumpimage(snap_kernel)
        if snap_objects != boot_objects:
            raise SystemExit(
                "ERROR: boot kernel and current snap kernel do not match"
            )
        print("Kernel images in current snap and u-boot match\n")

        print("Secure Boot appears to be enabled on this system")

    if bootloader == "lk":
        bootimg_path = get_lk_bootimg_path()
        if bootimg_path == "unknown":
            raise SystemExit("ERROR: lk-boot-env not found")

        # XXX: Assuming FIT format
        bootimg = os.path.basename(bootimg_path)
        print(f"Parsing FIT image information ({bootimg})...\n")

        with tempfile.TemporaryDirectory() as tmpdirname:
            shutil.copy2(bootimg_path, tmpdirname)
            boot_kernel = os.path.join(tmpdirname, bootimg)
            boot_objects = fitdumpimage(boot_kernel)

        for obj, attrs in boot_objects.items():
            if obj != "conf":
                continue
            print(f"Checking object {obj}")
            if "Sign value" not in attrs:
                raise SystemExit("ERROR: no sign value found for object")
            print('Found "Sign value"')
            if len(attrs["Sign value"]) != 512:
                raise SystemExit("ERROR: unexpected sign value size")
            if all(s in attrs["Sign algo"] for s in ["sha256", "rsa2048"]):
                print("Found expected signing algorithms")
            else:
                raise SystemExit(
                    "ERROR: unexpected signing algorithms {}".format(
                        attrs["Sign algo"]
                    )
                )
            print()

        # check that all parts of the fit image have
        snap_kernel = f"/snap/{kernel}/current/boot.img"
        snap_objects = fitdumpimage(snap_kernel)
        if snap_objects != boot_objects:
            raise SystemExit(
                "ERROR: boot kernel and current snap kernel do not match"
            )
        print("Kernel images in current snap and lk snapbootsel match\n")

        print("Secure Boot appears to be enabled on this system")

    if bootloader == "grub":
        cmd = "mokutil --sb-state"
        print("+", cmd, flush=True)
        try:
            out = sp.check_output(cmd, shell=True).decode(sys.stdout.encoding)
        except Exception:
            raise SystemExit(1)
        print(out, flush=True)
        if out != "SecureBoot enabled\n":
            raise SystemExit("ERROR: mokutil reports Secure Boot not in use")

        print("Secure Boot appears to be enabled on this system")


if __name__ == "__main__":
    main()

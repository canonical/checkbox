# Copyright 2022 Canonical Ltd.
# All rights reserved.
#
# Written by:
#   Patrick Chang <patrick.chang@canonical.com>
#   Zhongning Li <zhongning.li@canonical.com>

import argparse
from collections.abc import Sequence
from contextlib import suppress
from os.path import exists
from subprocess import DEVNULL, run

from checkbox_support.snap_utils.system import on_ubuntucore


def get_type() -> str:
    """
    Return the type of image.
    """
    return "core" if on_ubuntucore() else "classic"


def has_desktop_environment(
    desktop_packages: "Sequence[str]" = (
        "ubuntu-desktop",
        "ubuntu-desktop-minimal",
    )
) -> bool:
    """
    Returns whether there's a desktop environment
    """
    if on_ubuntucore():
        # ubuntu core doesn't have a desktop env by default
        return False

    for package in desktop_packages:
        with suppress(Exception):
            # if dpkg fails to start, it could throw something else
            # so we suppress all exceptions here and just return false
            run(
                ["dpkg", "-l", package],
                stdout=DEVNULL,  # else dpkg will wait for "q" to be pressed
                stderr=DEVNULL,
                check=True,
            )
            return True

    return False


def get_source() -> str:
    """
    Return the source of image.
    """
    is_oem_source = False

    if get_type() == "core":
        try:
            with open("/run/mnt/ubuntu-seed/.disk/info") as file:
                lines = file.readlines()
                # Only one timestamp such as 20221021.4 if it's stock image
                # There're three lines in info file if it's oem image
                is_oem_source = len(lines) > 1
        except FileNotFoundError as e:
            print(e)
            return "unknown"
    else:
        is_oem_source = exists("/var/lib/ubuntu_dist_channel")

    return "oem" if is_oem_source else "stock"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-t", "--type", action="store_true")
    parser.add_argument("-s", "--source", action="store_true")
    parser.add_argument("-d", "--detect_desktop", action="store_true")
    args = parser.parse_args()

    # for future maintainers, follow the format
    # and print key-value pairs here
    if args.type:
        print(f"type: {get_type()}")
    if args.source:
        print(f"source: {get_source()}")
    if args.detect_desktop:
        print(f"has_desktop_environment: {has_desktop_environment()}")


if __name__ == "__main__":
    raise SystemExit(main())

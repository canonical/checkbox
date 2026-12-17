#!/usr/bin/env python3
#
# Copyright (C) 2026 Canonical Ltd.
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA 02110-1301, USA.

import argparse
import logging
import re
import sys

from pathlib import Path
from subprocess import check_output
from bluetooth_test import ObexFTPTest

logger = logging.getLogger(__name__)

# bluetoothctl accepts "scan bredr" since BlueZ 5.64, older releases
# (e.g. 5.53 on 20.04) only accept "scan on".
BREDR_SCAN_MIN_VERSION = (5, 64)
# Tries per configured target, retried only after the other targets.
MAX_ATTEMPTS = 2


def get_scan_mode():
    output = check_output(
        ["bluetoothctl", "--version"], universal_newlines=True
    )
    match = re.search(r"(\d+)\.(\d+)", output)
    if match and tuple(map(int, match.groups())) >= BREDR_SCAN_MIN_VERSION:
        return "bredr"
    return "on"


def scan_available_target():
    mode = get_scan_mode()
    logger.info(
        f"Scanning for available OBEX targets with 'scan {mode}' "
        "(up to 30 seconds)..."
    )
    return check_output(
        ["bluetoothctl", "--timeout", "30", "scan", mode],
        universal_newlines=True,
    )


def obex_test(image, address):
    addresses = [addr.strip().upper() for addr in address.split(",")]
    attempts = dict.fromkeys(addresses, 0)
    # A cached device may be gone seconds later, so rescan before every
    # attempt. Peers that already failed are tried after all the others.
    while True:
        scan_raw_data = scan_available_target().upper()
        available_targets = [
            addr
            for addr in addresses
            if addr in scan_raw_data and attempts[addr] < MAX_ATTEMPTS
        ]
        if not available_targets:
            break

        available_targets.sort(key=attempts.get)
        logger.info(
            "Discovered configured OBEX targets: "
            f"{', '.join(available_targets)}"
        )
        target = available_targets[0]
        attempts[target] += 1
        logger.info(f"Host:[{target}]")
        try:
            logger.info(f"OBEX server BTDEVADDR:[{target}]")
            if ObexFTPTest(image, target).send() == 0:
                return True
        except OSError as error:
            logger.error(f"Bluetooth test failed for [{target}]: {error}")

    if any(attempts.values()):
        logger.info("No available BT devices succeeded in OBEX transfer.")
    else:
        logger.info("No available BT devices found in scan.")
    return False


def register_arguments():
    parser = argparse.ArgumentParser(
        description="Send an image over Bluetooth OBEX"
    )
    parser.add_argument(
        "btdevaddr",
        help="comma-separated Bluetooth target addresses",
    )
    parser.add_argument(
        "image",
        help="path to the image to send",
    )
    args = parser.parse_args()
    if not args.btdevaddr.strip():
        parser.error("btdevaddr must not be empty")
    for address in args.btdevaddr.split(","):
        if not re.fullmatch(
            r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", address.strip()
        ):
            parser.error(
                "btdevaddr must contain comma-separated addresses in "
                "AA:BB:CC:DD:EE:FF format"
            )
    if not Path(args.image).is_file():
        parser.error(f"image must be an existing regular file: {args.image}")
    try:
        with open(args.image, "rb"):
            pass
    except OSError as error:
        parser.error(f"image cannot be read: {error}")
    return args


def main():
    args = register_arguments()
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(levelname)s: %(message)s",
    )
    return 0 if obex_test(args.image, args.btdevaddr) else 1


if __name__ == "__main__":
    sys.exit(main())

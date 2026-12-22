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

import os
import sys
import time

from pathlib import Path
from subprocess import CalledProcessError, check_call, check_output


def parse_controller_addresses(output):
    addresses = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) > 1:
            addresses.append(fields[1])
    return addresses


def get_controller_addresses():
    try:
        output = check_output(
            ["bluetoothctl", "list"], universal_newlines=True
        )
    except (OSError, CalledProcessError) as error:
        print(
            f"bluetoothctl controller check failed ({error}); "
            "trying hcitool",
            file=sys.stderr,
        )
    else:
        addresses = parse_controller_addresses(output)
        if addresses:
            return addresses
        print("bluetoothctl found no controllers; trying hcitool")

    try:
        output = check_output(["hcitool", "dev"], universal_newlines=True)
    except (OSError, CalledProcessError) as error:
        print(f"hcitool controller check failed: {error}", file=sys.stderr)
        return []
    return parse_controller_addresses(output)


def main():
    session_share = os.environ.get("PLAINBOX_SESSION_SHARE")
    if not session_share:
        print("PLAINBOX_SESSION_SHARE is required", file=sys.stderr)
        return 1

    rfkill_output = check_output(
        ["rfkill", "list", "bluetooth"], universal_newlines=True
    )
    if "Hard blocked: yes" in rfkill_output:
        print("rfkill shows BT is hard blocked")

    rfkill_output = check_output(
        ["rfkill", "list", "bluetooth"], universal_newlines=True
    )
    if "Soft blocked: yes" in rfkill_output:
        print("rfkill shows BT is soft blocked, removing before testing")
        check_call(["rfkill", "unblock", "bluetooth"])
        time.sleep(3)

    addresses = get_controller_addresses()
    address_output = "\n".join(addresses)
    if addresses:
        address_output += "\n"
    (Path(session_share) / "bluetooth_address").write_text(address_output)
    print("\n".join(addresses))
    if not addresses:
        print("BT hardware not available")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

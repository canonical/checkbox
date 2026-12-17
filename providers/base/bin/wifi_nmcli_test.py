#!/usr/bin/env python3
# Copyright 2017-2024 Canonical Ltd.
# All rights reserved.
#
# Written by:
#   Jonathan Cave <jonathan.cave@canonical.com>
#   Taihsiang Ho <taihsiang.ho@canonical.com>
#   Isaac Yang <isaac.yang@canonical.com>
#   Pierre Equoy <pierre.equoy@canonical.com>
#
# wireless connection tests using nmcli


import argparse
import datetime
import functools
import os
import subprocess as sp
import sys
import shlex
from pathlib import Path
import shutil
import glob
import tempfile

from packaging import version as version_parser

from checkbox_support.helpers.retry import retry
from gateway_ping_test import ping

NETPLAN_DIR = "/lib/netplan"

print = functools.partial(print, flush=True)


def legacy_nmcli():
    cmd = "nmcli -v"
    output = sp.check_output(shlex.split(cmd), universal_newlines=True)
    version = version_parser.parse(output.strip().split()[-1])
    # check if using the 16.04 nmcli because of this bug
    # https://bugs.launchpad.net/plano/+bug/1896806
    return version < version_parser.parse("1.9.9")


def print_head(txt):
    print("##", txt)


def print_cmd(cmd):
    print("+", cmd)


def _get_nm_wireless_connections():
    cmd = "nmcli -t -f TYPE,UUID,NAME,STATE connection"
    print_cmd(cmd)
    output = sp.check_output(shlex.split(cmd), universal_newlines=True)
    connections = {}
    for line in output.splitlines():
        type, uuid, name, state = line.strip().split(":", 3)
        if type == "802-11-wireless":
            connections[name] = {"uuid": uuid, "state": state}
    return connections


def get_nm_activate_connection():
    print_head("Get NM activate connection name")
    connections = _get_nm_wireless_connections()
    for name, value in connections.items():
        state = value["state"]
        uuid = value["uuid"]
        if state == "activated":
            print(f"Activated Connection: {name} {uuid}")
            return uuid
    return ""


def turn_up_connection(uuid):
    # uuid can also be connection name
    print_head("Turn up NM connection")
    cmd = f"nmcli c up {uuid}"
    print(f"Turn up {uuid}")
    activate_uuid = get_nm_activate_connection()
    if uuid == activate_uuid:
        print(f"{uuid} state is already activated")
        return None
    try:
        print_cmd(cmd)
        sp.call(shlex.split(cmd))
    except Exception as e:
        print(f"Can't turn on {uuid}: {str(e)}")


def turn_down_nm_connections():
    print_head("Turn off NM all connections")
    connections = _get_nm_wireless_connections()
    for name, value in connections.items():
        if value["state"] != "activated":
            continue
        uuid = value["uuid"]
        print("Turn down connection", name)
        cmd = f"nmcli c down {uuid}"
        print_cmd(cmd)
        sp.check_call(shlex.split(cmd))
        print(f"{name} {uuid} is down now")
    print()


def turn_down_ap_mode_connections():
    """
    Turn down active wireless connections in AP mode (e.g. a leftover
    hotspot), since an interface in AP mode can't scan for other networks.

    This is best effort: failures only print a warning, so that an nmcli
    that doesn't support these commands doesn't break the test.
    """
    print_head("Turn off NM AP mode connections")
    try:
        connections = _get_nm_wireless_connections()
    except (sp.CalledProcessError, OSError, ValueError) as e:
        print(f"WARNING: can't list NM connections, skipping: {e}")
        return
    for name, value in connections.items():
        if value["state"] != "activated":
            continue
        uuid = value["uuid"]
        try:
            cmd = f"nmcli -t -f 802-11-wireless.mode connection show {uuid}"
            print_cmd(cmd)
            output = sp.check_output(shlex.split(cmd), universal_newlines=True)
            # terse output is "802-11-wireless.mode:ap"; -g isn't available
            # on old nmcli versions
            mode = output.strip().rsplit(":", 1)[-1]
            if mode != "ap":
                continue
            print(f"Connection {name} is in AP mode, turning it down")
            cmd = f"nmcli c down {uuid}"
            print_cmd(cmd)
            sp.check_call(shlex.split(cmd))
        except (sp.CalledProcessError, OSError) as e:
            print(f"WARNING: can't turn down AP mode connection {name}: {e}")
    print()


def delete_test_ap_ssid_connection():
    print_head("Cleaning up TEST_CON connection")
    connections = _get_nm_wireless_connections()
    if "TEST_CON" not in connections:
        print("No TEST_CON connection found, nothing to delete")
        return
    cmd = "nmcli c delete TEST_CON"
    print_cmd(cmd)
    sp.check_call(shlex.split(cmd))
    print("TEST_CON is deleted")


@retry(max_attempts=5, delay=60)
def device_rescan():
    print_head("Calling a rescan")
    # Note: once we don't need xenial support anymore, we can use --rescan on
    #       list_aps and completely remove this function!
    cmd = "nmcli d wifi rescan"
    print_cmd(cmd)
    try:
        sp.check_output(
            shlex.split(cmd), stderr=sp.STDOUT, universal_newlines=True
        )
    except sp.CalledProcessError as e:
        error = e.output
        # the objective here is to trigger a rescan, so if one is already
        # started or was just triggered, we can continue
        print(error)
        if "Scanning not allowed immediately following previous scan" in error:
            pass
        elif "Scanning not allowed while already scanning" in error:
            pass
        else:
            raise

    print()


def list_aps(ifname, essid=None):
    if essid:
        print_head(f"List APs with ESSID: {essid}")
    else:
        print("List all APs")
    aps_dict = {}
    fields = "SSID,CHAN,FREQ,SIGNAL"
    cmd = f"nmcli -t -f {fields} d wifi list ifname {ifname}"
    output = sp.check_output(shlex.split(cmd), universal_newlines=True)
    for line in output.splitlines():
        # lp bug #1723372 - extra line in output on zesty
        if line.strip() == ifname:  # Skip device name line
            continue
        ssid, channel, frequency, signal = line.strip().rsplit(":", 3)
        if essid and ssid != essid:
            continue
        aps_dict[ssid] = {"Chan": channel, "Freq": frequency, "Signal": signal}
    return aps_dict


def show_aps(aps_dict):
    for ssid, values in aps_dict.items():
        print(
            "SSID: {} Chan: {} Freq: {} Signal: {}".format(
                ssid, values["Chan"], values["Freq"], values["Signal"]
            )
        )
    print()


def print_address_info(interface):
    cmd = f"ip address show dev {interface}"
    print_cmd(cmd)
    sp.call(shlex.split(cmd))
    print()


def print_route_info():
    cmd = "ip route"
    print_cmd(cmd)
    sp.call(shlex.split(cmd))
    print()


def perform_ping_test(interface):
    target = None
    cmd = "nmcli --mode tabular --terse --fields IP4.GATEWAY c show TEST_CON"
    print_cmd(cmd)
    output = sp.check_output(shlex.split(cmd), universal_newlines=True)
    target = output.strip()
    print(f"Got gateway address: {target}")

    if target:
        count = 5
        result = ping(target, interface, count, 10)
        if result["received"] != result["transmitted"]:
            raise ValueError(
                "{} packets expected but only {} received".format(
                    count, result["received"]
                )
            )


@retry(max_attempts=5, delay=1)
def wait_for_connected(interface, essid):
    cmd = (
        "nmcli -m tabular -t -f GENERAL.STATE,GENERAL.CONNECTION "
        "d show {}".format(interface)
    )
    print_cmd(cmd)
    output = sp.check_output(shlex.split(cmd), universal_newlines=True)
    print(output)
    # if state is not connected, no ssid will be provided
    state, *ssid = output.strip().splitlines()
    ssid = next(iter(ssid), None)

    if state.startswith("100") and ssid == essid:
        print(f"Reached connected state with ESSID: {essid}")
    elif not state.startswith("100"):
        error_msg = f"State is not connected: {state}"
        raise SystemExit(error_msg)
    elif ssid != essid:
        error_msg = (
            "ERROR: did not reach connected state with ESSID: {}\n"
            "ESSID mismatch:\n  Excepted:{}\n  Actually:{}"
        ).format(essid, ssid, essid)
        raise SystemExit(error_msg)

    print()


def connection(cmd, device):
    print_head("Connection attempt")
    print_cmd(cmd)
    sp.check_call(shlex.split(cmd))

    # Make sure the connection is brought up
    turn_up_connection("TEST_CON")

    print_head("Ensure interface is connected")
    wait_for_connected(device, "TEST_CON")

    print_head("Display address")
    print_address_info(device)

    print_head("Display route table")
    print_route_info()

    print_head("Perform a ping test")
    perform_ping_test(device)
    print("Connection test passed\n")


def open_connection(args):
    # Configure the connection
    # ipv4.dhcp-timeout 30 : ensure plenty of time to get address
    # ipv6.method ignore : I believe that NM can report the device as Connected
    #                      if an IPv6 address is setup. This should ensure in
    #                      this test we are using IPv4
    cmd = (
        "nmcli c add con-name TEST_CON "
        "ifname {} "
        "type wifi "
        "ssid '{}' "
        "-- "
        "ipv4.method auto "
        "ipv4.dhcp-timeout 30 "
        "ipv6.method ignore".format(args.device, args.essid)
    )
    connection(cmd, args.device)


def secured_connection(args):
    # Configure the connection
    # ipv4.dhcp-timeout 30 : ensure plenty of time to get address
    # ipv6.method ignore : I believe that NM can report the device as Connected
    #                      if an IPv6 address is setup. This should ensure in
    #                      this test we are using IPv4
    cmd = (
        "nmcli c add con-name TEST_CON "
        "ifname {} "
        "type wifi "
        "ssid '{}' "
        "-- "
        "wifi-sec.key-mgmt {} "
        "wifi-sec.psk {} "
        "ipv4.method auto "
        "ipv4.dhcp-timeout 30 "
        "ipv6.method ignore".format(
            args.device, args.essid, args.exchange, args.psk
        )
    )
    connection(cmd, args.device)


def hotspot(args):
    print_head("Create Wi-Fi hotspot")
    cmd = (
        "nmcli c add type wifi ifname {} con-name TEST_CON autoconnect no"
        " ssid CHECKBOX_AP".format(args.device)
    )
    print_cmd(cmd)
    retcode = sp.call(shlex.split(cmd))
    if retcode != 0:
        print("Connection creation failed\n")
        return retcode
    cmd = (
        "nmcli c modify TEST_CON 802-11-wireless.mode ap ipv4.method shared"
        " 802-11-wireless.band {}".format(args.band)
    )
    print_cmd(cmd)
    retcode = sp.call(shlex.split(cmd))
    if retcode != 0:
        print("Set band failed\n")
        return retcode
    cmd = (
        "nmcli c modify TEST_CON wifi-sec.key-mgmt wpa-psk "
        'wifi-sec.psk "ubuntu1234"'
    )
    print_cmd(cmd)
    retcode = sp.call(shlex.split(cmd))
    if retcode != 0:
        print("Setting up wifi security failed\n")
        return retcode
    turn_up_connection("TEST_CON")
    if retcode != 0:
        print("Failed to bring up connection\n")
    print()
    return retcode


def print_journal_entries(start):
    print_head("Journal Entries")
    cmd = (
        "journalctl -q --no-pager "
        "-u snap.network-manager.networkmanager.service "
        "-u NetworkManager.service "
        "-u wpa_supplicant.service "
        '--since "{}" '.format(start.strftime("%Y-%m-%d %H:%M:%S"))
    )
    print_cmd(cmd)
    sp.call(shlex.split(cmd))


def parser_args():
    parser = argparse.ArgumentParser(
        description="WiFi connection test using nmcli"
    )

    subparsers = parser.add_subparsers(dest="test_type")
    subparsers.required = True

    parser_scan = subparsers.add_parser(
        "scan", help="Test can scan for networks only"
    )
    parser_scan.add_argument("device", type=str, help="Device name e.g. wlan0")

    parser_open = subparsers.add_parser(
        "open", help="Test connection to an open access point"
    )
    parser_open.add_argument("device", type=str, help="Device name e.g. wlan0")
    parser_open.add_argument("essid", type=str, help="ESSID")
    parser_open.set_defaults(func=open_connection)

    parser_secured = subparsers.add_parser(
        "secured", help="Test connection to a secured access point"
    )
    parser_secured.add_argument(
        "device", type=str, help="Device name e.g. wlan0"
    )
    parser_secured.add_argument("essid", type=str, help="ESSID")
    parser_secured.add_argument("psk", type=str, help="Pre-Shared Key")
    parser_secured.add_argument(
        "--exchange",
        type=str,
        default="wpa-psk",
        help="exchange type (default: %(default)s)",
    )
    parser_secured.set_defaults(func=secured_connection)

    parser_ap = subparsers.add_parser("ap", help="Test creation of a hotspot")
    parser_ap.add_argument("device", type=str, help="Device name e.g. wlan0")
    parser_ap.add_argument("band", type=str, help="Band")
    parser_ap.set_defaults(func=hotspot)

    args = parser.parse_args()

    return args


def backup_netplan_files(backup_dir: str, netplan_dir: str):
    """
    Backup netplan YAML files from /etc/netplan/ to a
    temporary directory, if there are.
    """

    # Find all netplan YAML files
    yaml_files = glob.glob(os.path.join(netplan_dir, "*.yaml"))

    if not yaml_files:
        print("No netplan YAML files found")
        return

    # Create temporary directory
    Path(backup_dir).mkdir(parents=True, exist_ok=True)

    # Copy each file to temp directory
    for yaml_file in yaml_files:
        filename = os.path.basename(yaml_file)
        temp_path = os.path.join(backup_dir, filename)
        shutil.copy2(yaml_file, temp_path)
        # Then copy ownership
        st = os.stat(yaml_file)
        os.chown(temp_path, st.st_uid, st.st_gid)
        print(f"Backed up: {yaml_file} -> {temp_path}")

    print("Netplan files backed up to:", backup_dir)


def restore_netplan_files(backup_dir: str, netplan_dir: str):
    """
    Restore netplan YAML files from backup directory to /etc/netplan/.

    Returns:
        bool: True if restoration successful, False otherwise
    """
    if not backup_dir or not os.path.exists(backup_dir):
        print(f"Backup directory does not exist: {netplan_dir}")
        return

    # Clean up existing netplan files first
    existing_files = glob.glob(os.path.join(netplan_dir, "*.yaml"))
    for existing_file in existing_files:
        os.remove(existing_file)
        print(f"Removed: {existing_file}")

    # Find all YAML files in backup directory
    backup_files = glob.glob(os.path.join(backup_dir, "*.yaml"))

    if not backup_files:
        print("No netplan files found in backup directory")
        return

    # Restore each file
    for backup_file in backup_files:
        filename = os.path.basename(backup_file)
        target_path = os.path.join(netplan_dir, filename)
        shutil.copy2(backup_file, target_path)
        # Then copy ownership
        st = os.stat(backup_file)
        os.chown(target_path, st.st_uid, st.st_gid)
        print(f"Restored: {backup_file} -> {target_path}")

    print("Netplan files restored successfully")
    return


@retry(max_attempts=5, delay=60)
def run():
    args = parser_args()
    start_time = datetime.datetime.now()
    # AP-mode connections are deliberately not restored afterwards, as they
    # would prevent scanning in the tests that follow
    turn_down_ap_mode_connections()
    device_rescan()
    essid = getattr(args, "essid", None)
    aps_dict = list_aps(args.device, essid)
    show_aps(aps_dict)

    if args.test_type == "scan":
        if not aps_dict:
            raise SystemExit("Failed to find any access point.")
        else:
            print(f"Found {len(aps_dict)} access points")
            return

    if not aps_dict:
        raise SystemExit(f"Targed access point: {args.essid} not found")

    if args.func:
        delete_test_ap_ssid_connection()
        activated_uuid = get_nm_activate_connection()
        turn_down_nm_connections()
        try:
            args.func(args)
        except Exception:
            # The test is not required to run as root, but root access is
            # required for journal access so only attempt to print when e.g.
            # running under Remote
            if os.geteuid() == 0:
                print_journal_entries(start_time)
            raise
        finally:
            turn_up_connection(activated_uuid)
            delete_test_ap_ssid_connection()


def main():

    # backup the netplans, because nmcli corrupts them
    # and debsums will complain afterwards
    # This is ugly. Ideally, nmcli should be patched instead
    temp_dir = tempfile.TemporaryDirectory()
    backup_netplan_files(str(temp_dir.name), NETPLAN_DIR)

    try:
        run()
    finally:
        restore_netplan_files(str(temp_dir.name), NETPLAN_DIR)


if __name__ == "__main__":
    sys.exit(main())

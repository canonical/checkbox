#!/usr/bin/env python3

import sys
import dbus
import logging

import checkbox_support.bt_helper as bt_helper
from checkbox_support.bt_helper import BtAdapter
from checkbox_support.helpers.retry import retry

PROP_INTERFACE = "org.freedesktop.DBus.Properties"
UNKNOWN_OBJECT_ERROR = "org.freedesktop.DBus.Error.UnknownObject"


class Rfkill:
    """Settings Rfkill class."""

    RFKILL_INTERFACE = "org.gnome.SettingsDaemon.Rfkill"
    RFKILL_OBJ_PATH = "/org/gnome/SettingsDaemon/Rfkill"

    def __init__(self):
        self._bus = dbus.SessionBus()
        self._obj = self._bus.get_object(
            self.RFKILL_INTERFACE, self.RFKILL_OBJ_PATH
        )
        self._props = dbus.Interface(self._obj, PROP_INTERFACE)

    def set_prop(self, name, value):
        """Set a boolean property on the Settings Rfkill interface."""
        self._props.Set(self.RFKILL_INTERFACE, name, dbus.Boolean(value))

    def get_prop(self, name):
        """Return a boolean property from the Settings Rfkill interface."""
        return bool(self._props.Get(self.RFKILL_INTERFACE, name))


@retry(max_attempts=5, delay=1)
def check_bt_adapter_powered(
    adapter: BtAdapter, target: bool, address: str = "unknown"
):
    """Check that a Bluetooth adapter's Powered state matches target.

    The adapter needs some time to follow the airplane-mode setting, so the
    check is retried for a few seconds. Raise ValueError if the state never
    matches ``target``.

    Blocking the adapter with rfkill can make BlueZ unregister it from D-Bus
    and any query on it then fails with UnknownObject. An adapter that is gone
    is not powered, so this is accepted when ``target`` is False. When
    ``target`` is True the error is raised, so it is retried until the
    adapter is registered again.

    :param address: address of the adapter, read before the adapter could
        disappear, it is used in the messages instead of querying it again
    """
    try:
        bt_adapter_state = adapter.get_bool_prop("Powered")
    except dbus.DBusException as exc:
        if not target and exc.get_dbus_name() == UNKNOWN_OBJECT_ERROR:
            logging.info(
                f"Adapter {address} is not on D-Bus anymore, "
                "it is not powered"
            )
            return
        raise
    if bt_adapter_state != target:
        raise ValueError(
            f"{address} Powered is {bt_adapter_state}, expected {target}"
        )


def bt_state_test():
    """Check that the adapter state follows the airplane-mode setting.

    Toggle the Settings ``BluetoothAirplaneMode`` on and off and verify that
    every Bluetooth adapter's ``Powered`` state follows accordingly, then
    restore the original setting. Return 0 on success and let
    ``check_bt_adapter_powered`` raise ValueError on mismatch.
    """
    rfkill = Rfkill()
    bt_state = rfkill.get_prop("BluetoothAirplaneMode")
    mgr = bt_helper.BtManager()

    # read the addresses now, the adapters can disappear from D-Bus once
    # airplane mode is enabled
    adapters = [
        (adapter.get_string_prop("Address"), adapter)
        for adapter in mgr.get_bt_adapters()
    ]

    logging.info("Enabling Bluetooth airplane mode from Settings...")
    rfkill.set_prop("BluetoothAirplaneMode", True)
    for address, adapter in adapters:
        logging.info(
            f"Checking adapter {address} is powered off in airplane mode..."
        )
        check_bt_adapter_powered(adapter, False, address)
        logging.info(f"Adapter {address} is correctly powered off")

    logging.info("Disabling Bluetooth airplane mode from Settings...")
    rfkill.set_prop("BluetoothAirplaneMode", False)
    for address, adapter in adapters:
        logging.info(
            f"Checking adapter {address} is powered on out of airplane "
            "mode..."
        )
        check_bt_adapter_powered(adapter, True, address)
        logging.info(f"Adapter {address} is correctly powered on")

    logging.info("Restoring original Bluetooth airplane mode setting...")
    rfkill.set_prop("BluetoothAirplaneMode", bt_state)
    logging.info("Bluetooth adapter state matches the Settings UI")
    return 0


def main():
    """Set up logging and run the Bluetooth state alignment test."""
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(levelname)s: %(message)s",
    )

    return bt_state_test()


if __name__ == "__main__":
    sys.exit(main())

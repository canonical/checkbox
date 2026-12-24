#!/usr/bin/env python3

import unittest
import sys
from unittest.mock import patch, MagicMock, Mock

sys.modules["dbus"] = MagicMock()


class FakeDBusException(Exception):
    """Stand-in for dbus.DBusException, which is mocked in these tests."""

    def __init__(self, dbus_name):
        super().__init__(dbus_name)
        self._dbus_name = dbus_name

    def get_dbus_name(self):
        return self._dbus_name


UNKNOWN_OBJECT = "org.freedesktop.DBus.Error.UnknownObject"
sys.modules["dbus"].DBusException = FakeDBusException
sys.modules["dbus.service"] = MagicMock()
sys.modules["dbus.mainloop.glib"] = MagicMock()
sys.modules["gi"] = MagicMock()
sys.modules["gi.repository"] = MagicMock()

from checkbox_support.helpers.retry import mock_retry

from bt_state_test import (
    check_bt_adapter_powered,
    bt_state_test,
    main,
    Rfkill,
)


class TestRfkill(unittest.TestCase):
    """This class provides test cases for the Rfkill helper."""

    def test_set_prop(self):
        rfkill = Rfkill()
        rfkill.set_prop("BluetoothAirplaneMode", True)
        rfkill._props.Set.assert_called_once()

    def test_get_prop(self):
        rfkill = Rfkill()
        rfkill._props.Get.return_value = True
        self.assertTrue(rfkill.get_prop("BluetoothAirplaneMode"))
        rfkill._props.Get.assert_called_once()


@mock_retry()
class TestBtStateTest(unittest.TestCase):
    """This class provides test cases for the BtStateTest."""

    def test_check_bt_adapter_powered_match(self):
        adapter = MagicMock()
        adapter.get_bool_prop.return_value = True
        check_bt_adapter_powered(adapter, True)
        adapter.get_bool_prop.return_value = False
        check_bt_adapter_powered(adapter, False)

    def test_check_bt_adapter_powered_mismatch(self):
        adapter = MagicMock()
        adapter.get_bool_prop.return_value = False
        with self.assertRaises(ValueError):
            check_bt_adapter_powered(adapter, True)

    @patch("bt_state_test.Rfkill")
    @patch("bt_state_test.bt_helper.BtManager")
    @patch("bt_state_test.check_bt_adapter_powered", Mock(return_value=None))
    def test_bt_state_success(self, mock_mgr, mock_rfkill):
        mock_rfkill.return_value.get_prop.return_value = False
        mock_mgr.return_value.get_bt_adapters.return_value = [MagicMock()]
        self.assertEqual(bt_state_test(), 0)

    @patch("bt_state_test.Rfkill")
    @patch("bt_state_test.bt_helper.BtManager")
    @patch("bt_state_test.check_bt_adapter_powered")
    def test_bt_state_power_off_fail(self, mock_check, mock_mgr, mock_rfkill):
        mock_check.side_effect = ValueError("Powered is True, expected False")
        mock_rfkill.return_value.get_prop.return_value = False
        mock_mgr.return_value.get_bt_adapters.return_value = [MagicMock()]
        with self.assertRaises(ValueError):
            bt_state_test()

    @patch("bt_state_test.Rfkill")
    @patch("bt_state_test.bt_helper.BtManager")
    @patch("bt_state_test.check_bt_adapter_powered")
    def test_bt_state_power_on_fail(self, mock_check, mock_mgr, mock_rfkill):
        mock_check.side_effect = [
            None,
            ValueError("Powered is False, expected True"),
        ]
        mock_rfkill.return_value.get_prop.return_value = False
        mock_mgr.return_value.get_bt_adapters.return_value = [MagicMock()]
        with self.assertRaises(ValueError):
            bt_state_test()

    def test_check_bt_adapter_powered_removed_adapter_is_off(self):
        # BlueZ can unregister the adapter once rfkill blocks it, which
        # means it is not powered
        adapter = MagicMock()
        adapter.get_bool_prop.side_effect = FakeDBusException(UNKNOWN_OBJECT)
        check_bt_adapter_powered(adapter, False, "00:11:22:33:44:55")

    def test_check_bt_adapter_powered_removed_adapter_is_not_on(self):
        adapter = MagicMock()
        adapter.get_bool_prop.side_effect = FakeDBusException(UNKNOWN_OBJECT)
        with self.assertRaises(FakeDBusException):
            check_bt_adapter_powered(adapter, True, "00:11:22:33:44:55")

    def test_check_bt_adapter_powered_other_dbus_error_is_raised(self):
        adapter = MagicMock()
        adapter.get_bool_prop.side_effect = FakeDBusException(
            "org.freedesktop.DBus.Error.AccessDenied"
        )
        with self.assertRaises(FakeDBusException):
            check_bt_adapter_powered(adapter, False, "00:11:22:33:44:55")

    def test_check_bt_adapter_powered_mismatch_uses_given_address(self):
        # the address must not be queried again, the adapter may be gone
        adapter = MagicMock()
        adapter.get_bool_prop.return_value = True
        adapter.get_string_prop.side_effect = FakeDBusException(UNKNOWN_OBJECT)
        with self.assertRaisesRegex(ValueError, "00:11:22:33:44:55"):
            check_bt_adapter_powered(adapter, False, "00:11:22:33:44:55")

    @patch("bt_state_test.Rfkill")
    @patch("bt_state_test.bt_helper.BtManager")
    def test_bt_state_adapter_removed_by_airplane_mode(
        self, mock_mgr, mock_rfkill
    ):
        # reproduces https://github.com/canonical/checkbox/issues/3160:
        # once airplane mode is on the adapter is gone from D-Bus and any
        # query on it raises UnknownObject
        rfkill = mock_rfkill.return_value
        rfkill.get_prop.return_value = False
        adapter = MagicMock()
        adapter.get_string_prop.side_effect = [
            "00:11:22:33:44:55",
            FakeDBusException(UNKNOWN_OBJECT),
            FakeDBusException(UNKNOWN_OBJECT),
        ]
        # airplane mode on: adapter is gone, airplane mode off: it is back
        adapter.get_bool_prop.side_effect = [
            FakeDBusException(UNKNOWN_OBJECT),
            True,
        ]
        mock_mgr.return_value.get_bt_adapters.return_value = [adapter]
        self.assertEqual(bt_state_test(), 0)

    @patch("bt_state_test.Rfkill")
    @patch("bt_state_test.bt_helper.BtManager")
    def test_bt_state_adapter_still_powered_in_airplane_mode(
        self, mock_mgr, mock_rfkill
    ):
        # a removed adapter is accepted as off, an adapter that is still
        # powered must keep failing the test
        mock_rfkill.return_value.get_prop.return_value = False
        adapter = MagicMock()
        adapter.get_string_prop.return_value = "00:11:22:33:44:55"
        adapter.get_bool_prop.return_value = True
        mock_mgr.return_value.get_bt_adapters.return_value = [adapter]
        with self.assertRaises(ValueError):
            bt_state_test()

    @patch("bt_state_test.Rfkill")
    @patch("bt_state_test.bt_helper.BtManager")
    def test_bt_state_adapter_never_comes_back(self, mock_mgr, mock_rfkill):
        mock_rfkill.return_value.get_prop.return_value = False
        adapter = MagicMock()
        adapter.get_string_prop.return_value = "00:11:22:33:44:55"
        adapter.get_bool_prop.side_effect = FakeDBusException(UNKNOWN_OBJECT)
        mock_mgr.return_value.get_bt_adapters.return_value = [adapter]
        with self.assertRaises(FakeDBusException):
            bt_state_test()

    @patch("bt_state_test.bt_state_test", Mock(return_value=0))
    def test_main(self):
        self.assertEqual(main(), 0)


if __name__ == "__main__":
    unittest.main()

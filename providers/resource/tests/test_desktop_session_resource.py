"""This module provides test cases for the desktop_session_resource module."""

import os
import unittest
from unittest.mock import call, patch

import desktop_session_resource


class DesktopSessionTests(unittest.TestCase):
    """Tests for the desktop_session_resource module."""

    @patch("desktop_session_resource.resources")
    def test_main(self, mock_resources):
        """
        Test whether the main function calls the resources
        function when requested via CLI.
        """
        desktop_session_resource.main(["resources"])
        mock_resources.assert_called_once_with()

    @patch("builtins.print")
    def test_resources_server(self, mock_print):
        """Test the result faking a server session."""

        server_session = {
            "XDG_SESSION_TYPE": "tty",
        }
        with patch.dict(os.environ, server_session, clear=True):
            desktop_session_resource.resources()

        mock_print.assert_has_calls(
            [
                call("desktop_session: False"),
                call("session_type: tty"),
            ]
        )

    @patch("builtins.print")
    def test_resources_server_empty_desktop(self, mock_print):
        """
        Test a server session where the remote agent exports an empty
        XDG_CURRENT_DESKTOP because no desktop process was found.
        """

        server_session = {
            "XDG_SESSION_TYPE": "",
            "XDG_CURRENT_DESKTOP": "",
        }
        with patch.dict(os.environ, server_session, clear=True):
            desktop_session_resource.resources()

        mock_print.assert_has_calls([call("desktop_session: False")])

    @patch("builtins.print")
    def test_resources_desktop(self, mock_print):
        """Test the result faking a desktop session."""

        server_session = {
            "XDG_SESSION_TYPE": "wayland",
            "XDG_CURRENT_DESKTOP": "hyprland",
        }
        with patch.dict(os.environ, server_session, clear=True):
            desktop_session_resource.resources()

        mock_print.assert_has_calls(
            [
                call("desktop_session: True"),
                call("session_type: wayland"),
            ]
        )

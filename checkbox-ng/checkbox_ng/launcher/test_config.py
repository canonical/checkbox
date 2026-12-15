# This file is part of Checkbox.
#
# Copyright 2023 Canonical Ltd.
# Written by:
#   Massimiliano Girardi <massimiliano.girardi@canonical.com>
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

import contextlib
import io
from argparse import ArgumentParser
from unittest import TestCase, mock
from unittest.mock import MagicMock

from checkbox_ng.launcher.config import CheckConfig, Config, Defaults
from plainbox.impl.config import (
    CONFIG_SPEC,
    Configuration,
    ParametricSection,
)


class ConfigTests(TestCase):
    def test_invoked_no_action_prints_help(self):
        parser = ArgumentParser()
        config = Config()
        config.register_arguments(parser)
        ctx_mock = MagicMock()
        ctx_mock.args = parser.parse_args([])

        with mock.patch.object(parser, "print_help") as mock_help:
            ret_val = config.invoked(ctx_mock)

        mock_help.assert_called_once_with()
        self.assertEqual(ret_val, 1)

    @mock.patch("checkbox_ng.launcher.config.CheckConfig.invoked")
    def test_invoked_dispatches_action(self, mock_check_invoked):
        parser = ArgumentParser()
        config = Config()
        config.register_arguments(parser)
        ctx_mock = MagicMock()
        ctx_mock.args = parser.parse_args(["check"])

        ret_val = config.invoked(ctx_mock)

        mock_check_invoked.assert_called_once_with(ctx_mock)
        self.assertEqual(ret_val, mock_check_invoked.return_value)


class DefaultsTests(TestCase):
    @mock.patch("builtins.print")
    def test_invoked_ok(self, mock_print):
        ctx_mock = MagicMock()
        ctx_mock.args.no_help = False
        ctx_mock.args.no_type_hints = False
        Defaults.invoked(ctx_mock)
        self.assertTrue(mock_print.called)

    @mock.patch("builtins.print")
    def test_invoked_ok_nohelp(self, mock_print):
        ctx_mock = MagicMock()
        ctx_mock.args.no_help = True
        ctx_mock.args.no_type_hints = False
        Defaults.invoked(ctx_mock)
        self.assertTrue(mock_print.called)

    @mock.patch("builtins.print")
    def test_invoked_ok_nohints(self, mock_print):
        ctx_mock = MagicMock()
        ctx_mock.args.no_help = False
        ctx_mock.args.no_type_hints = True
        Defaults.invoked(ctx_mock)
        self.assertTrue(mock_print.called)

    def test_register_arguments(self):
        parser_mock = MagicMock()
        Defaults.register_arguments(parser_mock)

        self.assertTrue(parser_mock.add_argument)

    def test_output_round_trips_to_defaults(self):
        ctx_mock = MagicMock()
        ctx_mock.args.no_help = False
        ctx_mock.args.no_type_hints = False
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            Defaults.invoked(ctx_mock)

        config = Configuration.from_text(output.getvalue(), "defaults")

        self.assertEqual(config.get_problems(), [])
        for section_name, section_spec in CONFIG_SPEC:
            if isinstance(section_spec, ParametricSection):
                continue
            for key, spec in section_spec.items():
                with self.subTest(section=section_name, key=key):
                    self.assertEqual(
                        config.get_value(section_name, key), spec.default
                    )
                    origin = config.get_origin(section_name, key)
                    # unset defaults must be commented out, not written
                    self.assertEqual(bool(origin), spec.default is not None)


class CheckConfigTests(TestCase):
    @mock.patch("builtins.print")
    @mock.patch("checkbox_ng.launcher.config.load_configs")
    def test_invoked_ok(self, mock_load_configs, mock_print):
        args_mock = MagicMock()
        args_mock.args.launcher = None
        # this is the default configuration
        mock_load_configs.return_value = Configuration()

        ret_val = CheckConfig.invoked(args_mock)

        mock_print.assert_any_call("Configuration files:")
        mock_print.assert_any_call("No problems with config(s) found!")
        self.assertEqual(ret_val, 0)

    @mock.patch("builtins.print")
    @mock.patch("checkbox_ng.launcher.config.load_configs")
    def test_invoked_has_problems(self, mock_load_configs, mock_print):
        args_mock = MagicMock()
        args_mock.args.launcher = None
        # this is the default configuration
        conf = Configuration()
        conf.notice_problem("Test problem")
        mock_load_configs.return_value = conf

        ret_val = CheckConfig.invoked(args_mock)

        mock_print.assert_any_call("Configuration files:")
        mock_print.assert_any_call("Problems:")
        mock_print.assert_any_call("- ", "Test problem")
        self.assertEqual(ret_val, 1)

    def test_register_arguments(self):
        parser_mock = MagicMock()
        CheckConfig.register_arguments(parser_mock)

        self.assertTrue(parser_mock.add_argument.called)

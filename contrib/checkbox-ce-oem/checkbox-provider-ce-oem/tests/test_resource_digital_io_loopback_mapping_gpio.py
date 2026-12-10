#!/usr/bin/env python3
import io
import unittest
from unittest.mock import patch

import resource_digital_io_loopback_mapping_gpio as mapping


class TestParseMapping(unittest.TestCase):
    def test_plain_and_inverted_entries(self):
        self.assertEqual(
            mapping.parse_mapping("1:349:1:389 2:350:2:431:inverted"),
            [
                {
                    "DO": "1",
                    "DO_GPIO": "349",
                    "DI": "1",
                    "DI_GPIO": "389",
                    "INVERTED": "false",
                },
                {
                    "DO": "2",
                    "DO_GPIO": "350",
                    "DI": "2",
                    "DI_GPIO": "431",
                    "INVERTED": "true",
                },
            ],
        )

    def test_empty_mapping(self):
        self.assertEqual(mapping.parse_mapping(""), [])

    def test_unknown_option(self):
        with self.assertRaisesRegex(ValueError, 'Unknown option "invert"'):
            mapping.parse_mapping("1:349:1:389:invert")

    def test_malformed_entries(self):
        for entry in ("1:349:1", "1:349::389", "1:349:1:389:inverted:x"):
            with self.subTest(entry=entry):
                with self.assertRaisesRegex(ValueError, "Invalid entry"):
                    mapping.parse_mapping(entry)


class TestMain(unittest.TestCase):
    @patch.dict(
        "os.environ", {"DIGITAL_IO_LOOPBACK_GPIO": "1:349:1:389:inverted"}
    )
    @patch("sys.stdout", new_callable=io.StringIO)
    def test_prints_records(self, stdout):
        mapping.main()
        self.assertEqual(
            stdout.getvalue(),
            "DO: 1\nDO_GPIO: 349\nDI: 1\nDI_GPIO: 389\nINVERTED: true\n\n",
        )

    @patch.dict("os.environ", {"DIGITAL_IO_LOOPBACK_GPIO": "1:349:1:389:x"})
    def test_invalid_mapping_exits(self):
        with self.assertRaises(SystemExit) as ctx:
            mapping.main()
        self.assertIn('Unknown option "x"', str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

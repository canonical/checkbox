import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import bmc_pcie


@patch("sys.argv", ["bmc_pcie.py", "device"])
class TestBMCPCIeDevice(unittest.TestCase):
    def test_device_rows_in_web_ui_format(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for address, ids, header, enabled in (
                ("0000:80:1c.0", "86803f7f", 0x81, "2"),
                ("0000:80:1c.1", "8680447f", 0x81, "0"),
                ("0000:81:00.0", "031a5011", 0, "1"),
                ("0100:83:00.0", "86802b27", 0x80, "0"),
            ):
                path = root / address
                path.mkdir()
                config = bytearray(64)
                config[:4] = bytes.fromhex(ids)
                config[14] = header
                (path / "config").write_bytes(config)
                (path / "enable").write_text(enabled)
            with redirect_stdout(io.StringIO()) as output:
                bmc_pcie.main(root)
            rows = [
                " ".join(s.split()) for s in output.getvalue().splitlines()
            ]
        self.assertEqual(
            rows,
            [
                "Name Description Manufacturer AssetTag DeviceType "
                "FirmwareVersion State",
                "00_80_1C NA 80867F3F NA MultiFunction NA Enabled",
                "00_81_00 NA 1A031150 NA SingleFunction NA Enabled",
                "100_83_00 NA 8086272B NA MultiFunction NA Disabled",
            ],
        )

    def test_unreadable_header_is_not_an_absent_device(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0000:00:00.0"
            path.mkdir()
            (path / "config").write_bytes(b"\xff" * 64)
            (path / "enable").write_text("0")
            with self.assertRaisesRegex(SystemExit, path.name):
                bmc_pcie.main(path.parent)

import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

import pcie_test

GEN3_X4 = ("8.0 GT/s PCIe", "4", "8.0 GT/s PCIe", "4")
ROOT_PORT, UPSTREAM, DOWNSTREAM, ENDPOINT, RC_ENDPOINT = 4, 5, 6, 0, 9
PCIE_BRIDGE = 8  # PCI/PCI-X to PCIe bridge
PORT = "pci0000:00/0000:00:1c.0"
DEV = PORT + "/0000:01:00.0"
ZERO_AER = {
    "aer_dev_fatal": "Undefined 0\nDLP 0\nTOTAL_ERR_FATAL 0",
    "aer_dev_nonfatal": "Undefined 0\nCmpltTO 0\nTOTAL_ERR_NONFATAL 0",
    "aer_dev_correctable": "RxErr 0\nBadTLP 0\nTOTAL_ERR_COR 0",
}


def make_config(ptype=None, size=256):
    """Return PCI config space bytes with a PCI Express capability of
    type ptype behind a power management capability."""
    data = bytearray(size)
    if ptype is not None:
        data[0x06] = 0x10
        data[0x34] = 0x40
        data[0x40:0x42] = b"\x01\x50"
        data[0x50:0x53] = bytes([0x10, 0x00, ptype << 4 | 2])
    return bytes(data)


def read(path):
    with open(path) as f:
        return f.read().strip()


def write(path, value):
    with open(path, "w") as f:
        f.write(value)


class PcieTestCase(unittest.TestCase):
    """Build a fake sysfs tree: real nested device directories under
    devices/ and one symlink per device under bus/, like sysfs does."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "bus")
        self.devices = os.path.join(tmp.name, "devices")
        os.makedirs(self.root)

    def add(
        self,
        path,
        link=None,
        ptype=None,
        config=None,
        vendor="0x4321",
        device="0x1234",
        **files
    ):
        """Add the device at path; link = (cur speed, cur width, max
        speed, max width) as sysfs prints them."""
        real = os.path.join(self.devices, path)
        os.makedirs(real)
        os.symlink(real, os.path.join(self.root, os.path.basename(path)))
        files.update(vendor=vendor, device=device)
        if link:
            files.update(zip(pcie_test.LINK_FILES, link))
        for name, value in files.items():
            os.makedirs(
                os.path.dirname(os.path.join(real, name)), exist_ok=True
            )
            write(os.path.join(real, name), value + "\n")
        if config is None and ptype is not None:
            config = make_config(ptype)
        if config is not None:
            with open(os.path.join(real, "config"), "wb") as f:
                f.write(config)
        return real

    def add_link(self, port_link=GEN3_X4, dev_link=GEN3_X4, **kwargs):
        """Add root port 0000:00:1c.0 and endpoint 0000:01:00.0."""
        self.add(PORT, port_link, ROOT_PORT)
        kwargs.setdefault("ptype", ENDPOINT)
        return self.add(DEV, dev_link, **kwargs)

    def run_main(self, *argv, env=""):
        out = StringIO()
        with mock.patch.dict(os.environ, {"PCIE_EXPECTED_DEVICES": env}):
            with redirect_stdout(out), mock.patch("sys.stderr", StringIO()):
                code = pcie_test.main(["--sysfs-root", self.root] + list(argv))
        return code, out.getvalue()

    def check(self, env="", device="0000:01:00.0", *extra):
        return self.run_main("link-check", "--device", device, *extra, env=env)

    def resource(self, *extra):
        return self.run_main("link-resource", *extra)


class TestParseExpectedDevices(unittest.TestCase):
    parse = staticmethod(pcie_test.parse_expected_devices)

    def assert_rejected(self, entry, message):
        with self.assertRaisesRegex(pcie_test.PcieError, message) as ctx:
            self.parse("1111:2222 " + entry)
        self.assertIn("'{}'".format(entry.lower()), str(ctx.exception))

    def test_id_key_defaults(self):
        entry = self.parse("ABCD:5678")["abcd:5678"]
        self.assertEqual(entry, ("abcd:5678", 1, None, None))

    def test_count_and_link(self):
        entry = self.parse("abcd:5678X2=8.0:1")["abcd:5678"]
        self.assertEqual(entry, ("abcd:5678", 2, 8.0, 1))

    def test_address_key(self):
        entries = self.parse("0000:01:00.0=16:4 0000:02:00.0x1 4320:10e0x2")
        self.assertEqual(entries["0000:01:00.0"], ("0000:01:00.0", 1, 16, 4))
        self.assertEqual(entries["0000:02:00.0"].count, 1)
        self.assertEqual(entries["4320:10e0"].count, 2)

    def test_mixed_separators_keep_order(self):
        entries = self.parse(" 1111:0001, 1111:0002,1111:0003  1111:0004 ")
        self.assertEqual(
            list(entries), ["1111:000{}".format(i) for i in range(1, 5)]
        )

    def test_empty(self):
        self.assertEqual(self.parse(""), {})
        self.assertEqual(self.parse(" , "), {})

    def test_hex_prefix(self):
        for entry in ("0xabcd:0x5678", "abcd:0x5678", "0XABCD:5678"):
            with self.subTest(entry=entry):
                self.assert_rejected(entry, "without 0x")

    def test_bad_key(self):
        for entry in (
            "abcd",
            "abcd:56788",
            "01:00.0",
            "0000:01:00",
            "0000:01:00.8",
            "abcd:5678:8.0:1",
            "=8.0:1",
        ):
            with self.subTest(entry=entry):
                self.assert_rejected(entry, "KEY must be")

    def test_bad_count(self):
        for entry in ("abcd:5678x", "abcd:5678x0", "abcd:5678xx2"):
            with self.subTest(entry=entry):
                self.assert_rejected(entry, "COUNT must be a positive")
        self.assert_rejected("0000:01:00.0x2", "COUNT must be 1")

    def test_bad_link(self):
        for entry in (
            "abcd:5678=8.0",
            "abcd:5678=8.0:",
            "abcd:5678=0:1",
            "abcd:5678=fast:1",
            "abcd:5678=8.0:0",
            "abcd:5678=8.0:3",
            "abcd:5678=8.0:64",
            "abcd:5678=8.0:1:2",
        ):
            with self.subTest(entry=entry):
                self.assert_rejected(entry, "SPEED:WIDTH must be")

    def test_duplicate_key_after_lower_case(self):
        with self.assertRaisesRegex(pcie_test.PcieError, "twice"):
            self.parse("abcd:5678 ABCD:5678=8.0:1")


class TestPortType(PcieTestCase):
    def test_types(self):
        for ptype in (ENDPOINT, ROOT_PORT, UPSTREAM, DOWNSTREAM):
            with self.subTest(ptype=ptype):
                self.setUp()
                self.add(PORT, ptype=ptype)
                self.assertEqual(
                    pcie_test.port_type(self.root, "0000:00:1c.0"), ptype
                )

    def test_not_pcie(self):
        self.add(PORT, config=make_config())
        self.assertIsNone(pcie_test.port_type(self.root, "0000:00:1c.0"))

    def test_looped_capability_list(self):
        config = bytearray(make_config(ROOT_PORT))
        config[0x41] = 0x40  # the first capability points to itself
        self.add(PORT, config=bytes(config))
        self.assertIsNone(pcie_test.port_type(self.root, "0000:00:1c.0"))

    def test_short_read_needs_root(self):
        self.add(PORT, config=make_config(ROOT_PORT)[:64])
        with self.assertRaisesRegex(pcie_test.PcieError, "run as root"):
            pcie_test.port_type(self.root, "0000:00:1c.0")


class TestLinkResource(PcieTestCase):
    def test_record_format(self):
        self.add_link(vendor="0xabcd", device="0x5678")
        code, out = self.resource()
        self.assertEqual(code, 0)
        self.assertEqual(
            out,
            "bdf: 0000:01:00.0\n"
            "bdf_id: 0000_01_00_0\n"
            "parent: 0000:00:1c.0\n"
            "vendor_id: abcd\n"
            "device_id: 5678\n"
            "\n",
        )

    def test_no_links_prints_nothing(self):
        self.add(PORT, GEN3_X4, ROOT_PORT)
        self.assertEqual(self.resource(), (0, ""))

    def test_require_link(self):
        self.add(PORT, GEN3_X4, ROOT_PORT)
        code, out = self.resource("--require-link")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: no PCIe link with a link partner was found", out)
        self.add(DEV, GEN3_X4, ENDPOINT)
        self.assertEqual(self.resource("--require-link")[0], 0)

    def test_no_pci_bus(self):
        os.rmdir(self.root)
        self.assertEqual(self.resource(), (0, ""))
        code, out = self.resource("--require-link")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: no PCIe link with a link partner was found", out)
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: no PCI device has AER counters", out)

    def test_short_config_read_fails(self):
        self.add(PORT, GEN3_X4, config=make_config(ROOT_PORT)[:64])
        self.add(DEV, GEN3_X4, ENDPOINT)
        code, out = self.resource()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: cannot read the PCI capabilities", out)
        self.assertIn("run as root", out)

    def test_width_zero_is_skipped_with_note(self):
        self.add_link(dev_link=("2.5 GT/s PCIe", "0", "8.0 GT/s PCIe", "4"))
        with mock.patch("sys.stderr", StringIO()) as err:
            with redirect_stdout(StringIO()) as out:
                code = pcie_test.main(
                    ["--sysfs-root", self.root, "link-resource"]
                )
        self.assertEqual((code, out.getvalue()), (0, ""))
        self.assertIn("0000:01:00.0 is not listed: the link", err.getvalue())

    def test_values_not_valid_are_listed_and_fail_the_check(self):
        for dev_link in (
            ("8.0 GT/s PCIe", "4", "Unknown", "4"),
            ("Unknown", "4", "8.0 GT/s PCIe", "4"),
            ("8.0 GT/s PCIe", "3", "8.0 GT/s PCIe", "4"),
            ("8.0 GT/s PCIe", "abc", "8.0 GT/s PCIe", "4"),
            ("8.0 GT/s PCIe", "4", "8.0 GT/s PCIe", "255"),
            ("8.0 GT/s PCIe", "4", "8.0 GT/s PCIe", "0"),
            ("0 GT/s PCIe", "4", "8.0 GT/s PCIe", "4"),
        ):
            with self.subTest(dev_link=dev_link):
                self.setUp()
                self.add_link(dev_link=dev_link)
                self.assertIn("bdf: 0000:01:00.0\n", self.resource()[1])
                code, out = self.check()
                self.assertEqual(code, 1)
                self.assertIn("FAIL: cannot measure the link", out)

    def test_unreadable_link_files_are_listed_and_fail_the_check(self):
        for name in ("current_link_width", "max_link_width"):
            with self.subTest(name=name):
                self.setUp()
                os.remove(os.path.join(self.add_link(), name))
                self.assertIn("bdf: 0000:01:00.0\n", self.resource()[1])
                code, out = self.check()
                self.assertEqual(code, 1)
                self.assertIn("FAIL: [Errno 2]", out)

    def test_multi_function_device_is_one_link(self):
        self.add_link()
        self.add(PORT + "/0000:01:00.1", GEN3_X4, ENDPOINT)
        code, out = self.resource()
        self.assertEqual(out.count("bdf: "), 1)
        self.assertIn("bdf: 0000:01:00.0\n", out)

    def test_one_link_per_parent_port(self):
        # ARI: functions above 7 show as other device numbers
        self.add_link()
        self.add(PORT + "/0000:01:01.0", GEN3_X4, ENDPOINT)
        code, out = self.resource()
        self.assertEqual(out.count("bdf: "), 1)
        self.assertIn("bdf: 0000:01:00.0\n", out)

    def test_pci_to_pcie_bridge_is_an_upper_end(self):
        self.add(PORT, GEN3_X4, PCIE_BRIDGE)
        self.add(DEV, GEN3_X4, ENDPOINT)
        self.assertIn("parent: 0000:00:1c.0\n", self.resource()[1])

    def test_virtual_function_is_not_a_link(self):
        self.add_link()
        real = self.add(PORT + "/0000:01:10.0", GEN3_X4, ENDPOINT)
        os.symlink(os.path.join(self.devices, DEV), real + "/physfn")
        code, out = self.resource()
        self.assertEqual(out.count("bdf: "), 1)
        self.assertIn("bdf: 0000:01:00.0\n", out)

    def test_devices_that_are_not_links(self):
        # on the root bus; a device without link files behind a bridge;
        # a device type that does not face up a link
        self.add("pci0000:00/0000:00:02.0", ("Unknown", "0", "Unknown", "255"))
        self.add(PORT, GEN3_X4, ROOT_PORT)
        self.add(DEV, ptype=ENDPOINT)
        self.add("pci0000:00/0000:00:1d.0", GEN3_X4, ROOT_PORT)
        self.add("pci0000:00/0000:00:1d.0/0000:02:00.0", GEN3_X4, RC_ENDPOINT)
        self.assertEqual(self.resource(), (0, ""))

    def test_switch_has_three_links(self):
        self.add(PORT, GEN3_X4, ROOT_PORT)
        self.add(DEV, GEN3_X4, UPSTREAM)
        for port, dev in (("02:01.0", "03:00.0"), ("02:02.0", "04:00.0")):
            path = DEV + "/0000:" + port
            self.add(
                path, ("8.0 GT/s PCIe", "1", "8.0 GT/s PCIe", "4"), DOWNSTREAM
            )
            self.add(
                path + "/0000:" + dev,
                ("8.0 GT/s PCIe", "1", "8.0 GT/s PCIe", "1"),
                ENDPOINT,
            )
        lines = self.resource()[1].splitlines()
        bdfs = [line[5:] for line in lines if line.startswith("bdf: ")]
        parents = [line[8:] for line in lines if line.startswith("parent")]
        self.assertEqual(
            bdfs, ["0000:01:00.0", "0000:03:00.0", "0000:04:00.0"]
        )
        self.assertEqual(
            parents, ["0000:00:1c.0", "0000:02:01.0", "0000:02:02.0"]
        )

    def test_new_host_bridge_below_a_device(self):
        bridge = "pci0000:00/0000:00:0e.0/pci10000:e0"
        self.add("pci0000:00/0000:00:0e.0", ptype=RC_ENDPOINT)
        self.add(bridge + "/10000:e0:06.0", GEN3_X4, ROOT_PORT)
        self.add(bridge + "/10000:e0:06.0/10000:e1:00.0", GEN3_X4, ENDPOINT)
        code, out = self.resource()
        self.assertEqual(out.count("bdf: "), 1)
        self.assertIn("bdf: 10000:e1:00.0\nbdf_id: 10000_e1_00_0\n", out)
        self.assertIn("parent: 10000:e0:06.0\n", out)


class TestRuntimeSuspend(PcieTestCase):
    def setUp(self):
        super().setUp()
        self.real = self.add_link(
            **{"power/runtime_status": "suspended", "power/control": "auto"}
        )
        self.status = os.path.join(self.real, "power", "runtime_status")
        self.control = os.path.join(self.real, "power", "control")

    def wake(self, _):
        self.assertEqual(read(self.control), "on")
        write(self.status, "active")

    def test_device_is_woken_and_restored(self):
        with mock.patch("pcie_test.time.sleep", side_effect=self.wake):
            code, out = self.check()
        self.assertEqual(code, 0)
        self.assertEqual(read(self.control), "auto")

    def test_resource_lists_device_without_reading(self):
        # width 0 of a suspended device is not valid: it is not read
        write(os.path.join(self.real, "current_link_width"), "0")
        with mock.patch("pcie_test.write_attr") as write_attr:
            self.assertIn("bdf: 0000:01:00.0", self.resource()[1])
        write_attr.assert_not_called()
        self.assertEqual(read(self.status), "suspended")

    def test_suspending_is_waited_for(self):
        write(self.status, "suspending")
        with mock.patch(
            "pcie_test.time.sleep", side_effect=self.wake
        ) as sleep:
            code, out = self.check()
        self.assertEqual(code, 0)
        sleep.assert_called_once_with(0.1)
        self.assertEqual(read(self.control), "auto")

    def test_other_status_is_read_without_wait(self):
        for status in ("unsupported", "error", None):
            with self.subTest(status=status):
                if status is None:
                    os.remove(self.status)
                else:
                    write(self.status, status)
                with mock.patch("pcie_test.time.sleep") as sleep:
                    code, out = self.check()
                self.assertEqual(code, 0)
                sleep.assert_not_called()
                self.assertEqual(read(self.control), "auto")

    def test_control_already_on_is_not_written(self):
        write(self.control, "on")
        write(self.status, "active")
        with mock.patch("pcie_test.write_attr") as write_attr:
            self.assertEqual(self.check()[0], 0)
        write(self.status, "suspended")
        with mock.patch("pcie_test.write_attr") as write_attr, mock.patch(
            "pcie_test.time.sleep"
        ), mock.patch("pcie_test.time.monotonic", side_effect=[0, 0, 10]):
            code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("did not leave runtime suspend", out)
        write_attr.assert_not_called()

    def test_restored_when_wake_times_out(self):
        with mock.patch("pcie_test.time.sleep"), mock.patch(
            "pcie_test.time.monotonic", side_effect=[0, 0, 10]
        ):
            code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("did not leave runtime suspend", out)
        self.assertEqual(read(self.control), "auto")

    def test_restored_when_values_not_valid(self):
        write(os.path.join(self.real, "max_link_width"), "255")
        with mock.patch("pcie_test.time.sleep", side_effect=self.wake):
            code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: cannot measure the link", out)
        self.assertEqual(read(self.control), "auto")


class TestLinkCheck(PcieTestCase):
    def test_match_passes(self):
        self.add_link()
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn("Device:   0000:01:00.0 (4321:1234)", out)
        self.assertIn("Parent:   0000:00:1c.0", out)
        self.assertIn("Expected: 8.0 GT/s x4 (computed", out)
        self.assertIn("Current:  8.0 GT/s x4", out)
        self.assertTrue(out.endswith("PASS\n"))

    def test_endpoint_slower_than_port_passes(self):
        slow = ("5.0 GT/s PCIe", "1", "5.0 GT/s PCIe", "1")
        self.add_link(dev_link=slow)
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn("Expected: 5.0 GT/s x1 (computed", out)

    def test_port_slower_than_endpoint_passes(self):
        self.add_link(
            port_link=("8.0 GT/s PCIe", "2", "8.0 GT/s PCIe", "2"),
            dev_link=("8.0 GT/s PCIe", "2", "16.0 GT/s PCIe", "4"),
        )
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn("Expected: 8.0 GT/s x2 (computed", out)

    def test_lower_speed_than_computed_passes_with_note(self):
        self.add_link(dev_link=("2.5 GT/s PCIe", "4", "8.0 GT/s PCIe", "4"))
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn("Current:  2.5 GT/s x4", out)
        self.assertIn("Note: the speed is lower than the computed", out)
        self.assertIn("PASS", out)

    def test_lower_speed_than_entry_fails(self):
        self.add_link(dev_link=("2.5 GT/s PCIe", "4", "8.0 GT/s PCIe", "4"))
        code, out = self.check("4321:1234=8.0:4")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: the link is slower or narrower", out)
        self.assertNotIn("Note:", out)

    def test_downgraded_width_fails(self):
        self.add_link(dev_link=("8.0 GT/s PCIe", "1", "8.0 GT/s PCIe", "4"))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: the link is slower or narrower", out)

    def test_width_zero_fails(self):
        self.add_link(dev_link=("2.5 GT/s PCIe", "0", "8.0 GT/s PCIe", "4"))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: the link of 0000:01:00.0 is down", out)

    def test_width_not_valid_fails(self):
        self.add_link(dev_link=("8.0 GT/s PCIe", "4", "8.0 GT/s PCIe", "255"))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: cannot measure the link of 0000:01:00.0", out)
        self.assertIn("maximum 8.0 GT/s x?", out)

    def test_missing_device_fails(self):
        self.add(PORT, GEN3_X4, ROOT_PORT)
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: 0000:01:00.0 is not on the PCI bus", out)

    def test_other_device_at_address_fails(self):
        self.add_link()
        code, out = self.check("", "0000:01:00.0", "--id", "ABCD:5678")
        self.assertEqual(code, 1)
        self.assertIn("is 4321:1234, not ABCD:5678", out)
        self.assertEqual(
            self.check("", "0000:01:00.0", "--id", "4321:1234")[0], 0
        )

    def test_device_that_is_not_a_link_fails(self):
        self.add(PORT, GEN3_X4, ROOT_PORT)
        code, out = self.check(device="0000:00:1c.0")
        self.assertEqual(code, 1)
        self.assertIn("is not the lower end of a PCIe link", out)

    def test_unreadable_link_file_fails(self):
        real = self.add_link()
        os.remove(os.path.join(real, "max_link_speed"))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: [Errno 2]", out)

    def test_old_kernel_speed_format(self):
        self.add_link(
            port_link=("5 GT/s", "1", "5 GT/s", "1"),
            dev_link=("5 GT/s", "1", "5 GT/s", "1"),
        )
        self.assertEqual(self.check()[0], 0)

    def test_address_entry_wins(self):
        self.add_link(
            dev_link=("8.0 GT/s PCIe", "2", "8.0 GT/s PCIe", "4"),
            vendor="0xabcd",
            device="0x5678",
        )
        code, out = self.check("abcd:5678=16.0:4 0000:01:00.0=8.0:2")
        self.assertEqual(code, 0)
        self.assertIn(
            "8.0 GT/s x2 (PCIE_EXPECTED_DEVICES entry 0000:01:00.0)", out
        )

    def test_id_entry_used_when_address_entry_has_no_link(self):
        self.add_link(
            dev_link=("8.0 GT/s PCIe", "2", "8.0 GT/s PCIe", "4"),
            vendor="0xabcd",
            device="0x5678",
        )
        code, out = self.check("0000:01:00.0 abcd:5678=8.0:2")
        self.assertEqual(code, 0)
        self.assertIn("(PCIE_EXPECTED_DEVICES entry abcd:5678)", out)

    def test_entries_without_link_use_computed(self):
        self.add_link(dev_link=("8.0 GT/s PCIe", "2", "8.0 GT/s PCIe", "4"))
        code, out = self.check("0000:01:00.0 4321:1234x1")
        self.assertEqual(code, 1)
        self.assertIn("Expected: 8.0 GT/s x4 (computed", out)

    def test_entry_above_current_fails(self):
        self.add_link()
        code, out = self.check("0000:01:00.0=16.0:4")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: the link is slower or narrower", out)

    def test_malformed_variable_fails(self):
        self.add_link()
        code, out = self.check("0000:01:00.0=8.0")
        self.assertEqual(code, 1)
        self.assertIn(
            "FAIL: PCIE_EXPECTED_DEVICES entry '0000:01:00.0=8.0'", out
        )


class TestAerCheck(PcieTestCase):
    def add_aer(self, path, **counters):
        files = dict(ZERO_AER)
        files.update(counters)
        return self.add(path, GEN3_X4, **files)

    def test_clean_counters_pass(self):
        self.add_aer(PORT, aer_rootport_total_err_fatal="0")
        self.add_aer(DEV)
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 0)
        self.assertEqual(
            out,
            "Summary: 2 devices with AER counters; device fatal 0, "
            "non-fatal 0, correctable 0; root port fatal 0, non-fatal 0, "
            "correctable 0\nPASS\n",
        )

    def test_fatal_errors_fail(self):
        self.add_aer(
            PORT,
            aer_dev_fatal="Undefined 0\nDLP 2\nSDES 1\nTOTAL_ERR_FATAL 2",
        )
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 1)
        self.assertIn(
            "0000:00:1c.0: device fatal errors 2: DLP 2, SDES 1\n", out
        )
        self.assertIn("device fatal 2, non-fatal 0", out)
        self.assertIn("FAIL: fatal or non-fatal AER errors", out)

    def test_nonfatal_errors_fail(self):
        self.add_aer(PORT, aer_dev_nonfatal="CmpltTO 3\nTOTAL_ERR_NONFATAL 3")
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 1)
        self.assertIn(
            "0000:00:1c.0: device non-fatal errors 3: CmpltTO 3\n", out
        )

    def test_total_line_is_used_not_the_sum(self):
        self.add_aer(
            PORT, aer_dev_nonfatal="TLP 1\nECRC 1\nTOTAL_ERR_NONFATAL 1"
        )
        code, out = self.run_main("aer-check")
        self.assertIn("non-fatal errors 1: TLP 1, ECRC 1\n", out)
        self.assertIn("device fatal 0, non-fatal 1,", out)

    def test_correctable_errors_are_reported_only(self):
        self.add_aer(
            PORT, aer_dev_correctable="RxErr 5\nBadTLP 0\nTOTAL_ERR_COR 5"
        )
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 0)
        self.assertIn(
            "0000:00:1c.0: device correctable errors 5: RxErr 5\n", out
        )
        self.assertIn("device fatal 0, non-fatal 0, correctable 5;", out)
        self.assertTrue(out.endswith("PASS\n"))

    def test_root_port_totals(self):
        for name, code in (
            ("aer_rootport_total_err_fatal", 1),
            ("aer_rootport_total_err_nonfatal", 1),
            ("aer_rootport_total_err_cor", 0),
        ):
            with self.subTest(name=name):
                self.setUp()
                self.add_aer(PORT, **{name: "7"})
                result, out = self.run_main("aer-check")
                self.assertEqual(result, code)
                self.assertIn("0000:00:1c.0: root port ", out)
                self.assertIn(" errors 7\n", out)

    def test_root_port_totals_are_separate(self):
        self.add_aer(PORT, aer_rootport_total_err_cor="9")
        code, out = self.run_main("aer-check")
        self.assertIn(
            "device fatal 0, non-fatal 0, correctable 0; root port fatal 0, "
            "non-fatal 0, correctable 9",
            out,
        )

    def test_no_aer_files_fail(self):
        self.add_link()
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 1)
        self.assertIn("Summary: 0 devices with AER counters", out)
        self.assertIn("FAIL: no PCI device has AER counters", out)

    def test_bad_files_fail(self):
        for name, text in (
            ("aer_dev_correctable", "garbage"),
            ("aer_dev_correctable", "RxErr x\nTOTAL_ERR_COR 0"),
            ("aer_dev_correctable", "RxErr 0"),
            ("aer_rootport_total_err_cor", "many"),
        ):
            with self.subTest(text=text):
                self.setUp()
                self.add_aer(PORT, **{name: text})
                code, out = self.run_main("aer-check")
                self.assertEqual(code, 1)
                self.assertIn("cannot read " + name, out)

    def test_unreadable_file_fails(self):
        real = self.add(PORT, GEN3_X4)
        os.mkdir(os.path.join(real, "aer_dev_fatal"))
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 1)
        self.assertIn("0000:00:1c.0: cannot read aer_dev_fatal", out)

    def test_mixed_devices(self):
        self.add("pci0000:00/0000:00:02.0")
        self.add_aer(PORT)
        code, out = self.run_main("aer-check")
        self.assertEqual(code, 0)
        self.assertIn("Summary: 1 devices with AER counters", out)


class TestExpectedDevices(PcieTestCase):
    def expected_check(self, key, env):
        return self.run_main("expected-check", "--key", key, env=env)

    def test_resource_output(self):
        code, out = self.run_main(
            "expected-resource", env="ABCD:5678x2=8.0:1,0000:01:00.0"
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            out,
            "key: abcd:5678\nkey_id: abcd_5678\ncount: 2\n\n"
            "key: 0000:01:00.0\nkey_id: 0000_01_00_0\ncount: 1\n\n",
        )

    def test_resource_empty_variable(self):
        self.assertEqual(self.run_main("expected-resource"), (0, ""))
        with mock.patch.dict(os.environ, clear=True):
            with redirect_stdout(StringIO()) as out:
                code = pcie_test.main(["expected-resource"])
        self.assertEqual((code, out.getvalue()), (0, ""))

    def test_resource_malformed_variable(self):
        code, out = self.run_main("expected-resource", env="abcd:5678x")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: PCIE_EXPECTED_DEVICES entry 'abcd:5678x'", out)

    def test_id_count_met(self):
        self.add_link(vendor="0xabcd", device="0x5678")
        self.add(PORT + "/0000:01:00.1", vendor="0xabcd", device="0x5678")
        code, out = self.expected_check("ABCD:5678", "abcd:5678x2")
        self.assertEqual(code, 0)
        self.assertIn("Found:    2 (0000:01:00.0 0000:01:00.1)", out)

    def test_id_count_short(self):
        self.add_link(vendor="0xabcd", device="0x5678")
        code, out = self.expected_check("abcd:5678", "abcd:5678x3")
        self.assertEqual(code, 1)
        self.assertIn("Found:    1 (0000:01:00.0)", out)
        self.assertIn("FAIL: fewer devices than expected", out)

    def test_id_missing(self):
        self.add_link()
        code, out = self.expected_check("abcd:5678", "abcd:5678")
        self.assertEqual(code, 1)
        self.assertIn("Found:    0 (none)", out)

    def test_virtual_function_counts_for_presence(self):
        self.add_link(vendor="0xabcd", device="0x5678")
        real = self.add(
            PORT + "/0000:01:00.2",
            GEN3_X4,
            ENDPOINT,
            vendor="0xabcd",
            device="0x5678",
        )
        os.symlink(os.path.join(self.devices, DEV), real + "/physfn")
        self.assertEqual(self.expected_check("abcd:5678", "abcd:5678x2")[0], 0)
        code, out = self.expected_check("abcd:5678", "abcd:5678x2=8.0:4")
        self.assertEqual(code, 1)
        self.assertIn("0000:01:00.2: not the lower end of a PCIe link", out)

    def test_address_key(self):
        self.add_link()
        env = "0000:01:00.0 0000:02:00.0"
        self.assertEqual(self.expected_check("0000:01:00.0", env)[0], 0)
        code, out = self.expected_check("0000:02:00.0", env)
        self.assertEqual(code, 1)
        self.assertIn("Found:    0 (none)", out)

    def test_key_not_in_variable(self):
        self.add_link()
        code, out = self.expected_check("4321:1234", "abcd:5678")
        self.assertEqual(code, 1)
        self.assertIn(
            "FAIL: PCIE_EXPECTED_DEVICES has no entry 4321:1234", out
        )

    def test_link_met(self):
        self.add_link()
        code, out = self.expected_check("4321:1234", "4321:1234=8.0:4")
        self.assertEqual(code, 0)
        self.assertIn("Link:     8.0 GT/s x4 or better", out)
        self.assertIn("0000:01:00.0: current 8.0 GT/s x4", out)
        self.assertIn("Met:      1 (0000:01:00.0)", out)

    def test_link_not_met(self):
        self.add_link(dev_link=("8.0 GT/s PCIe", "2", "8.0 GT/s PCIe", "4"))
        code, out = self.expected_check("0000:01:00.0", "0000:01:00.0=8.0:4")
        self.assertEqual(code, 1)
        self.assertIn("Met:      0 (none)", out)
        self.assertIn("FAIL: fewer devices than expected", out)

    def test_link_not_measurable(self):
        self.add_link(dev_link=("8.0 GT/s PCIe", "0", "8.0 GT/s PCIe", "4"))
        code, out = self.expected_check("4321:1234", "4321:1234=2.5:1")
        self.assertEqual(code, 1)
        self.assertIn(
            "0000:01:00.0: not measured: the link of 0000:01:00.0 is down",
            out,
        )

    def test_unreadable_device_does_not_fail_a_met_count(self):
        self.add_link(vendor="0xabcd", device="0x5678")
        self.add("pci0000:00/0000:00:1d.0", GEN3_X4, ROOT_PORT)
        real = self.add(
            "pci0000:00/0000:00:1d.0/0000:02:00.0",
            GEN3_X4,
            ENDPOINT,
            vendor="0xabcd",
            device="0x5678",
        )
        os.remove(os.path.join(real, "max_link_speed"))
        code, out = self.expected_check("abcd:5678", "abcd:5678=8.0:4")
        self.assertEqual(code, 0)
        self.assertIn("0000:02:00.0: not measured: [Errno 2]", out)
        self.assertIn("Met:      1 (0000:01:00.0)", out)
        code, out = self.expected_check("abcd:5678", "abcd:5678x2=8.0:4")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: fewer devices than expected", out)


class TestMain(PcieTestCase):
    def test_subcommand_is_required(self):
        with redirect_stdout(StringIO()), mock.patch("sys.stderr"):
            with self.assertRaises(SystemExit) as ctx:
                pcie_test.main([])
        self.assertEqual(ctx.exception.code, 2)

    def test_link_check_needs_device(self):
        with mock.patch("sys.stderr"):
            with self.assertRaises(SystemExit) as ctx:
                pcie_test.main(["link-check"])
        self.assertEqual(ctx.exception.code, 2)

    def test_default_sysfs_root(self):
        args = pcie_test.parse_args(["aer-check"])
        self.assertEqual(args.sysfs_root, "/sys/bus/pci/devices")
        self.assertIs(args.func, pcie_test.run_aer_check)

    def test_os_error_fails(self):
        os.remove(os.path.join(self.add_link(), "vendor"))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: [Errno 2]", out)


if __name__ == "__main__":
    unittest.main()

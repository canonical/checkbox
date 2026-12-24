# This file is part of Checkbox.
#
# Copyright 2026 Canonical Ltd.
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
# along with Checkbox. If not, see <http://www.gnu.org/licenses/>.

import io
import unittest
from unittest.mock import MagicMock, patch

import screen_deb_pkg


class FormatSiteTests(unittest.TestCase):
    def test_ppa_launchpad_hosts(self):
        self.assertEqual(
            screen_deb_pkg.format_site(
                "https://ppa.launchpadcontent.net/oem-team/staging/ubuntu"
            ),
            "ppa:oem-team/staging",
        )
        self.assertEqual(
            screen_deb_pkg.format_site(
                "http://ppa.launchpad.net/canonical-oem/ppa/ubuntu"
            ),
            "ppa:canonical-oem/ppa",
        )

    def test_standard_host_and_fallback(self):
        self.assertEqual(
            screen_deb_pkg.format_site("https://oem.archive.canonical.com/"),
            "oem.archive.canonical.com",
        )
        self.assertEqual(
            screen_deb_pkg.format_site("local-repo"),
            "local-repo",
        )


class GetInstalledPackagesTests(unittest.TestCase):
    @patch("screen_deb_pkg.subprocess.check_output")
    def test_filters_installed_and_sorts(self, mock_output):
        mock_output.return_value = (
            "deinstall ok config-files\toldpkg\tamd64\t1.0-1\n"
            "install ok installed\tzlib1g\tamd64\t1:1.3-1\n"
            "install ok installed\tapt\tamd64\t2.8.0\n"
        )
        self.assertEqual(
            screen_deb_pkg.get_installed_packages(),
            [
                screen_deb_pkg.InstalledPackage("apt", "amd64", "2.8.0"),
                screen_deb_pkg.InstalledPackage("zlib1g", "amd64", "1:1.3-1"),
            ],
        )


class GetIndexTargetsTests(unittest.TestCase):
    @patch("screen_deb_pkg.Path.exists")
    @patch("screen_deb_pkg.subprocess.check_output")
    def test_partitions_ubuntu_and_other_targets(
        self, mock_output, mock_exists
    ):
        rows = [
            (
                "Packages",
                "yes",
                "Ubuntu",
                "resolute",
                "http://archive.ubuntu.com/ubuntu",
                "/lists/main",
            ),
            (
                "Packages",
                "yes",
                "Ubuntu",
                "resolute-updates",
                "http://archive.ubuntu.com/ubuntu",
                "/lists/updates",
            ),
            (
                "Packages",
                "yes",
                "Ubuntu",
                "resolute-proposed",
                "http://archive.ubuntu.com/ubuntu",
                "/lists/proposed",
            ),
            (
                "Packages",
                "yes",
                "UbuntuESM",
                "resolute-infra",
                "https://esm.ubuntu.com/infra",
                "/lists/esm",
            ),
            (
                "Packages",
                "yes",
                "LP-PPA",
                "resolute",
                "https://ppa.launchpadcontent.net/owner/ppa/ubuntu",
                "/lists/ppa",
            ),
            (
                "Packages",
                "no",
                "Ubuntu",
                "resolute",
                "http://untrusted.example/ubuntu",
                "/lists/untrusted",
            ),
            (
                "Translations",
                "yes",
                "Ubuntu",
                "resolute",
                "http://archive.ubuntu.com/ubuntu",
                "/lists/i18n",
            ),
            (
                "Packages",
                "yes",
                "Ubuntu",
                "resolute",
                "http://archive.ubuntu.com/ubuntu",
                "/lists/missing",
            ),
        ]
        mock_output.return_value = "\n".join(
            ["\t".join(row) for row in rows] + ["malformed-line"]
        )
        mock_exists.side_effect = [
            True,
            True,
            True,
            True,
            True,
            True,
            False,
        ]

        targets = screen_deb_pkg.get_index_targets()
        self.assertEqual(targets.ubuntu, ["/lists/main", "/lists/updates"])
        self.assertEqual(targets.suites, ["resolute", "resolute-updates"])
        self.assertEqual(
            targets.other,
            [
                screen_deb_pkg.OtherIndexTarget(
                    "archive.ubuntu.com", "/lists/proposed"
                ),
                screen_deb_pkg.OtherIndexTarget(
                    "esm.ubuntu.com", "/lists/esm"
                ),
                screen_deb_pkg.OtherIndexTarget("ppa:owner/ppa", "/lists/ppa"),
                screen_deb_pkg.OtherIndexTarget(
                    "untrusted.example", "/lists/untrusted"
                ),
            ],
        )


class IterPackagesFileTests(unittest.TestCase):
    @patch("screen_deb_pkg.subprocess.Popen")
    def test_parses_stanzas_including_trailing(self, mock_popen):
        proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.stdout = io.StringIO(
            "Package: foo\n"
            "Architecture: amd64\n"
            "Version: 1.0-1\n"
            "\n"
            "Package: bar\n"
            "Architecture: all\n"
            "Version: 2.0-1\n"
        )
        proc.wait.return_value = 0
        mock_popen.return_value = proc

        self.assertEqual(
            list(screen_deb_pkg.iter_packages_file("/lists/main")),
            [
                screen_deb_pkg.InstalledPackage("foo", "amd64", "1.0-1"),
                screen_deb_pkg.InstalledPackage("bar", "all", "2.0-1"),
            ],
        )

    @patch("screen_deb_pkg.subprocess.Popen")
    def test_raises_on_nonzero_exit(self, mock_popen):
        proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.stdout = io.StringIO("")
        proc.wait.return_value = 1
        mock_popen.return_value = proc

        with self.assertRaises(RuntimeError):
            list(screen_deb_pkg.iter_packages_file("/lists/broken"))


class ClassifyPackagesTests(unittest.TestCase):
    @patch("screen_deb_pkg.cmp_versions")
    def test_classifies_exact_not_found_newer_and_older(self, mock_cmp):
        order = {
            "1.0": 1,
            "1.5~oem1": 2,
            "2.0": 3,
            "2.1~oem1": 4,
        }
        mock_cmp.side_effect = lambda a, b: (order[a] > order[b]) - (
            order[a] < order[b]
        )

        installed = [
            screen_deb_pkg.InstalledPackage("exact-old", "amd64", "1.0"),
            screen_deb_pkg.InstalledPackage("oem-only", "all", "1.0"),
            screen_deb_pkg.InstalledPackage("oem-new", "amd64", "2.1~oem1"),
            screen_deb_pkg.InstalledPackage("oem-old", "amd64", "1.5~oem1"),
        ]
        ubuntu_versions = {
            ("exact-old", "amd64"): {"1.0", "2.0"},
            ("oem-new", "amd64"): {"1.0", "2.0"},
            ("oem-old", "amd64"): {"1.0", "2.0"},
        }
        other_sources = {
            ("oem-new", "amd64", "2.1~oem1"): {"oem.archive.canonical.com"},
        }

        summary = screen_deb_pkg.classify_packages(
            installed, ubuntu_versions, other_sources
        )
        self.assertEqual(summary.passed, 1)
        self.assertEqual(
            summary.not_found,
            [
                screen_deb_pkg.NotFoundPackage(
                    "oem-only", "all", "1.0", "local"
                )
            ],
        )
        self.assertEqual(
            summary.newer,
            [
                screen_deb_pkg.VersionMismatchPackage(
                    "oem-new",
                    "amd64",
                    "2.1~oem1",
                    ["1.0", "2.0"],
                    "oem.archive.canonical.com",
                )
            ],
        )
        self.assertEqual(
            summary.older,
            [
                screen_deb_pkg.VersionMismatchPackage(
                    "oem-old",
                    "amd64",
                    "1.5~oem1",
                    ["1.0", "2.0"],
                    "local",
                )
            ],
        )


class RunAndMainTests(unittest.TestCase):
    @patch("screen_deb_pkg.get_index_targets")
    def test_missing_ubuntu_targets_returns_2(self, mock_targets):
        mock_targets.return_value = screen_deb_pkg.AptIndexTargets([], [], [])
        with patch("sys.stderr", new=io.StringIO()) as stderr:
            rc = screen_deb_pkg.run()
        self.assertEqual(rc, 2)
        self.assertIn("sudo apt update", stderr.getvalue())

    @patch("screen_deb_pkg.classify_packages")
    @patch("screen_deb_pkg.load_indexes", return_value=({}, {}))
    @patch("screen_deb_pkg.get_installed_packages")
    @patch("screen_deb_pkg.get_index_targets")
    def test_warnings_only_returns_0(
        self, mock_targets, mock_installed, mock_load, mock_classify
    ):
        mock_targets.return_value = screen_deb_pkg.AptIndexTargets(
            ["/lists/main"],
            [screen_deb_pkg.OtherIndexTarget("ppa:a/b", "/lists/ppa")],
            ["resolute"],
        )
        mock_installed.return_value = [
            screen_deb_pkg.InstalledPackage("bluez", "amd64", "1.0~oem1")
        ]
        mock_classify.return_value = screen_deb_pkg.ScreeningSummary(
            passed=0,
            not_found=[],
            newer=[],
            older=[
                screen_deb_pkg.VersionMismatchPackage(
                    "bluez", "amd64", "1.0~oem1", ["1.0"], "local"
                )
            ],
        )
        with patch("sys.stdout", new=io.StringIO()) as stdout:
            rc = screen_deb_pkg.run(verbose=False)
        self.assertEqual(rc, 0)
        # Non-Ubuntu indexes are skipped in default mode.
        mock_load.assert_called_once_with(["/lists/main"], [])
        out = stdout.getvalue()
        self.assertIn("bluez=1.0~oem1 < 1.0", out)
        self.assertIn("RESULT: PASS WITH WARNINGS", out)

    @patch("screen_deb_pkg.classify_packages")
    @patch("screen_deb_pkg.load_indexes", return_value=({}, {}))
    @patch("screen_deb_pkg.get_installed_packages")
    @patch("screen_deb_pkg.get_index_targets")
    def test_fail_verbose_output_and_exit_1(
        self, mock_targets, mock_installed, mock_load, mock_classify
    ):
        other = [screen_deb_pkg.OtherIndexTarget("oem.example", "/lists/oem")]
        mock_targets.return_value = screen_deb_pkg.AptIndexTargets(
            ["/lists/main"], other, ["resolute"]
        )
        mock_installed.return_value = [
            screen_deb_pkg.InstalledPackage("oem-pkg", "all", "1.0"),
            screen_deb_pkg.InstalledPackage("cloud-init", "all", "2.0~oem1"),
        ]
        mock_classify.return_value = screen_deb_pkg.ScreeningSummary(
            passed=0,
            not_found=[
                screen_deb_pkg.NotFoundPackage(
                    "oem-pkg", "all", "1.0", "local"
                )
            ],
            newer=[
                screen_deb_pkg.VersionMismatchPackage(
                    "cloud-init",
                    "all",
                    "2.0~oem1",
                    ["1.0", "1.5"],
                    "oem.example",
                )
            ],
            older=[],
        )
        with patch(
            "sys.stdout", new=io.StringIO()
        ) as stdout, self.assertRaises(SystemExit) as ctx:
            screen_deb_pkg.main(["-v"])
        self.assertEqual(ctx.exception.code, 1)
        mock_load.assert_called_once_with(["/lists/main"], other)
        out = stdout.getvalue()
        self.assertIn("oem-pkg (all) 1.0 [source: local]", out)
        self.assertIn(
            "cloud-init (all) 2.0~oem1 (Ubuntu has: 1.0, 1.5) "
            "[source: oem.example]",
            out,
        )
        self.assertIn("RESULT: FAIL (2 failed, 0 warnings, 0 passed)", out)

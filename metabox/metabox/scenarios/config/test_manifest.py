# This file is part of Checkbox.
#
# Copyright 2023 Canonical Ltd.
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
import os
import textwrap
from importlib.resources import read_text

from metabox.core.actions import (
    AssertPrinted,
    AssertNotPrinted,
    AssertRetCode,
    Expect,
    Start,
    Put,
    Send,
    MkTree,
    RunCmd,
)
from metabox.core.scenario import Scenario
from metabox.core.utils import tag

from .config_files import test_manifest

conf_wrong = read_text(test_manifest, "wrong.json")

MANIFEST_PATH = "/var/tmp/checkbox-ng/machine-manifest.json"


def assert_manifest_saved(manifest_id, value):
    """
    Check that the manifest file on disk (on the agent in remote mode)
    contains the given manifest entry set to the given value.
    """
    pattern = '^\\s*"{}": {},?$'.format(manifest_id, value)
    return RunCmd(
        "grep -E '{}' {}".format(pattern, MANIFEST_PATH), target="agent"
    )


@tag("manifest", "normal_user")
class ManifestLauncherAuto(Scenario):
    """
    When provided with a manifest in the launcher
    checkbox reads it correctly regardless if
    tests selection was skipped or not
    """

    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        [test plan]
        # filtering to avoid the test being out of bound
        unit = 2021.com.canonical.certification::manifest_test_support
        forced = yes
        [test selection]
        forced = yes
        [manifest]
        2021.com.canonical.certification::manifest_location = 0
    """)

    steps = [AssertPrinted(".*Outcome: job passed.*")]


@tag("manifest", "normal_user")
class ManifestLauncherManual(Scenario):
    """
    When provided with a manifest in the launcher
    checkbox reads it correctly regardless if
    tests selection was skipped or not
    """

    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        [test plan]
        # filtering to avoid the test being out of bound
        forced = yes
        unit = 2021.com.canonical.certification::manifest_test_support
        [manifest]
        2021.com.canonical.certification::manifest_location = 0
    """)

    steps = [
        Expect("tests to run on your system"),
        Send("T"),
        Expect("Location where the manifest"),
        Send("T"),
        Expect("job passed"),
        Expect("job passed"),
        Expect("Test the resolution order of the manifest"),
    ]


@tag("manifest", "normal_user")
class ManifestConfigCacheAuto(Scenario):
    """
    The manifest value is correctly loaded from
    the cache in manual tests
    """

    conf_correct = read_text(test_manifest, "correct.json")

    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        [test plan]
        # filtering to avoid the test being out of bound
        unit = 2021.com.canonical.certification::manifest_test_support
        forced = yes
        [test selection]
        forced = yes
    """)

    steps = [
        MkTree("/var/tmp/checkbox-ng"),
        Put("/var/tmp/checkbox-ng/machine-manifest.json", conf_correct),
        Start(),
        AssertPrinted(".*Outcome: job passed.*"),
    ]


@tag("manifest", "normal_user")
class ManifestConfigCacheManual(Scenario):
    """
    The manifest value is correctly loaded from
    the cache in auto tests
    """

    conf_correct = read_text(test_manifest, "correct.json")

    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        [test plan]
        # filtering to avoid the test being out of bound
        forced = yes
        unit = 2021.com.canonical.certification::manifest_test_support
    """)

    steps = [
        MkTree("/var/tmp/checkbox-ng"),
        Put("/var/tmp/checkbox-ng/machine-manifest.json", conf_correct),
        Start(),
        Expect("tests to run on your system"),
        Send("T"),
        Expect("Location where the manifest"),
        Send("T"),
        Expect("job passed"),
        Expect("job passed"),
        Expect("Test the resolution order of the manifest"),
    ]


@tag("manifest", "normal_user")
class ManifestConfigPrecedenceAuto(Scenario):
    """
    Manifest values should follow the precedence order
    described in the docs in auto tests.
    Namely: launcher overwrites the disk config.
    """

    conf_wrong = read_text(test_manifest, "wrong.json")

    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        [test plan]
        # filtering to avoid the test being out of bound
        unit = 2021.com.canonical.certification::manifest_test_support
        forced = yes
        [test selection]
        forced = yes
        [manifest]
        2021.com.canonical.certification::manifest_location = 0
    """)

    steps = [
        MkTree("/var/tmp/checkbox-ng"),
        Put("/var/tmp/checkbox-ng/machine-manifest.json", conf_wrong),
        Start(),
        AssertPrinted(".*Outcome: job passed.*"),
    ]


@tag("manifest", "normal_user")
class ManifestConfigPrecedenceManual(Scenario):
    """
    Manifest values should follow the precedence order
    described in the docs in manual tests.
    Namely: launcher overwrites the disk config.
    """

    conf_wrong = read_text(test_manifest, "wrong.json")

    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        [test plan]
        # filtering to avoid the test being out of bound
        forced = yes
        unit = 2021.com.canonical.certification::manifest_test_support
        [manifest]
        2021.com.canonical.certification::manifest_location = 0
    """)

    steps = [
        MkTree("/var/tmp/checkbox-ng"),
        Put("/var/tmp/checkbox-ng/machine-manifest.json", conf_wrong),
        Start(),
        Expect("tests to run on your system"),
        Send("T"),
        Expect("Location where the manifest"),
        Send("T"),
        Expect("job passed"),
        Expect("job passed"),
        Expect("Test the resolution order of the manifest"),
    ]


@tag("manifest", "normal_user")
class ManifestLauncherSavedToDisk(Scenario):
    """
    Manifest values set in the launcher are saved to machine-manifest.json,
    even if no job in the selected test plan requires them.
    """

    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        stock_reports = text
        [test plan]
        unit = 2021.com.canonical.certification::config-automated
        forced = yes
        [test selection]
        forced = yes
        [manifest]
        2021.com.canonical.certification::manifest_location = 42
    """)

    steps = [
        Start(),
        AssertRetCode(0),
        assert_manifest_saved(
            "2021.com.canonical.certification::manifest_location", 42
        ),
    ]


@tag("manifest", "normal_user")
class ManifestConfigLocalHomeSavedToDisk(Scenario):
    """
    Manifest values set in ~/.config/checkbox.conf are saved to
    machine-manifest.json, even if no job in the selected test plan
    requires them.
    """

    modes = ["local"]
    checkbox_conf = read_text(test_manifest, "checkbox_home_dir.conf")
    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        stock_reports = text
        [test plan]
        unit = 2021.com.canonical.certification::config-automated
        forced = yes
        [test selection]
        forced = yes
    """)

    steps = [
        MkTree("/home/ubuntu/.config/"),
        Put("/home/ubuntu/.config/checkbox.conf", checkbox_conf),
        Start(),
        AssertRetCode(0),
        assert_manifest_saved(
            "2021.com.canonical.certification::manifest_location", 7
        ),
    ]


@tag("manifest", "normal_user")
class ManifestConfigRemoteHomeSavedToDisk(Scenario):
    """
    Manifest values set in the agent's ~/.config/checkbox.conf are saved to
    the agent's machine-manifest.json, even if no job in the selected test
    plan requires them.
    """

    modes = ["remote"]
    checkbox_conf = read_text(test_manifest, "checkbox_home_dir.conf")
    launcher = textwrap.dedent("""
        [launcher]
        launcher_version = 1
        stock_reports = text
        [test plan]
        unit = 2021.com.canonical.certification::config-automated
        forced = yes
        [test selection]
        forced = yes
    """)

    steps = [
        MkTree("/root/.config/", privileged=True, target="agent"),
        Put("/root/.config/checkbox.conf", checkbox_conf, target="agent"),
        Start(),
        AssertRetCode(0),
        assert_manifest_saved(
            "2021.com.canonical.certification::manifest_location", 7
        ),
    ]

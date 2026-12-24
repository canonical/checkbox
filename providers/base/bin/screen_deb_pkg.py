#!/usr/bin/env python3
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
"""Offline check of installed .deb packages against Ubuntu public apt indexes.

Run ``sudo apt-get update`` before executing this script so the local apt
package lists in /var/lib/apt/lists/ reflect the current Ubuntu archive.
"""

import argparse
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator
from functools import cmp_to_key
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlparse

APT_HELPER = "/usr/lib/apt/apt-helper"
LAUNCHPAD_HOSTS = ("launchpad.net", "launchpadcontent.net")


class InstalledPackage(NamedTuple):
    name: str
    arch: str
    version: str


class OtherIndexTarget(NamedTuple):
    label: str
    filename: str


class AptIndexTargets(NamedTuple):
    ubuntu: "list[str]"
    other: "list[OtherIndexTarget]"
    suites: "list[str]"


class AptIndexData(NamedTuple):
    ubuntu_versions: "dict[tuple[str, str], set[str]]"
    other_sources: "dict[tuple[str, str, str], set[str]]"


class NotFoundPackage(NamedTuple):
    name: str
    arch: str
    version: str
    source: str


class VersionMismatchPackage(NamedTuple):
    name: str
    arch: str
    version: str
    ubuntu_versions: "list[str]"
    source: str


class ScreeningSummary(NamedTuple):
    passed: int
    not_found: "list[NotFoundPackage]"
    newer: "list[VersionMismatchPackage]"
    older: "list[VersionMismatchPackage]"


def get_installed_packages() -> "list[InstalledPackage]":
    out = subprocess.check_output(
        [
            "dpkg-query",
            "-W",
            "-f=${Status}\t${Package}\t${Architecture}\t${Version}\n",
        ],
        universal_newlines=True,
    )
    pkgs: list[InstalledPackage] = []
    for line in out.splitlines():
        status, name, arch, ver = line.split("\t")
        if status == "install ok installed":
            pkgs.append(InstalledPackage(name, arch, ver))
    return sorted(pkgs)


def format_site(site: str) -> str:
    parsed = urlparse(site)
    host = parsed.netloc
    if host.endswith(LAUNCHPAD_HOSTS):
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 3 and parts[2] == "ubuntu":
            return f"ppa:{parts[0]}/{parts[1]}"
    return host or site


def get_index_targets() -> AptIndexTargets:
    fmt = (
        "$(CREATED_BY)\t$(TRUSTED)\t$(ORIGIN)\t"
        "$(SUITE)\t$(SITE)\t$(FILENAME)"
    )
    out = subprocess.check_output(
        ["apt-get", "indextargets", "--format", fmt],
        universal_newlines=True,
    )
    ubuntu_targets: list[str] = []
    other_targets: list[OtherIndexTarget] = []
    suites: set[str] = set()
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 6:
            continue
        created_by, trusted, origin, suite, site, filename = parts
        if created_by != "Packages" or not Path(filename).exists():
            continue
        # Stock Ubuntu disables -proposed by default.
        if (
            trusted == "yes"
            and origin == "Ubuntu"
            and not suite.endswith("-proposed")
        ):
            ubuntu_targets.append(filename)
            suites.add(suite)
        else:
            other_targets.append(OtherIndexTarget(format_site(site), filename))
    return AptIndexTargets(ubuntu_targets, other_targets, sorted(suites))


def iter_packages_file(filename: str) -> "Iterator[InstalledPackage]":
    # Stream apt-helper output to avoid buffering full Packages lists in RAM.
    with subprocess.Popen(
        [APT_HELPER, "cat-file", filename],
        stdout=subprocess.PIPE,
        universal_newlines=True,
        errors="replace",
    ) as proc:
        name = arch = ver = ""
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = str(raw_line)
            if line == "\n":
                if name and arch and ver:
                    yield InstalledPackage(name, arch, ver)
                name = arch = ver = ""
            elif line.startswith("Package: "):
                name = line[9:].strip()
            elif line.startswith("Architecture: "):
                arch = line[14:].strip()
            elif line.startswith("Version: "):
                ver = line[9:].strip()
        if name and arch and ver:
            yield InstalledPackage(name, arch, ver)
        if proc.wait() != 0:
            raise RuntimeError(f"apt-helper failed on {filename}")


def load_indexes(
    ubuntu_targets: "list[str]",
    other_targets: "list[OtherIndexTarget]",
) -> AptIndexData:
    ubuntu_versions: dict[tuple[str, str], set[str]] = defaultdict(set)
    for filename in ubuntu_targets:
        for pkg in iter_packages_file(filename):
            ubuntu_versions[(pkg.name, pkg.arch)].add(pkg.version)

    other_sources: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for target in other_targets:
        for pkg in iter_packages_file(target.filename):
            other_sources[(pkg.name, pkg.arch, pkg.version)].add(target.label)

    return AptIndexData(ubuntu_versions, other_sources)


def cmp_versions(a: str, b: str) -> int:
    if a == b:
        return 0
    rc = subprocess.run(
        ["dpkg", "--compare-versions", a, "gt", b],
        check=False,
    ).returncode
    return 1 if rc == 0 else -1


def sort_versions(versions: "Iterable[str]") -> "list[str]":
    version_list = list(versions)
    if len(version_list) <= 1:
        return version_list
    return sorted(version_list, key=cmp_to_key(cmp_versions))


def classify_packages(
    installed: "list[InstalledPackage]",
    ubuntu_versions: "dict[tuple[str, str], set[str]]",
    other_sources: "dict[tuple[str, str, str], set[str]]",
) -> ScreeningSummary:
    passed = 0
    not_found: list[NotFoundPackage] = []
    newer: list[VersionMismatchPackage] = []
    older: list[VersionMismatchPackage] = []

    for pkg in installed:
        u_vers = ubuntu_versions.get((pkg.name, pkg.arch))
        if u_vers and pkg.version in u_vers:
            passed += 1
            continue

        sources = sorted(
            other_sources.get((pkg.name, pkg.arch, pkg.version), ())
        )
        src_str = ", ".join(sources) if sources else "local"

        if not u_vers:
            not_found.append(
                NotFoundPackage(pkg.name, pkg.arch, pkg.version, src_str)
            )
            continue

        sorted_u = sort_versions(u_vers)
        if cmp_versions(pkg.version, sorted_u[-1]) > 0:
            newer.append(
                VersionMismatchPackage(
                    pkg.name, pkg.arch, pkg.version, sorted_u, src_str
                )
            )
        else:
            older.append(
                VersionMismatchPackage(
                    pkg.name, pkg.arch, pkg.version, sorted_u, src_str
                )
            )

    return ScreeningSummary(passed, not_found, newer, older)


def parse_args(argv: "list[str] | None" = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Check installed packages against Ubuntu public apt indexes."
        )
    )
    _ = parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show architecture, Ubuntu archive versions, and source repo.",
    )
    return parser.parse_args(argv)


def run(verbose: bool = False) -> int:
    t0 = time.monotonic()
    targets = get_index_targets()
    if not targets.ubuntu:
        print(
            "ERROR: No trusted Ubuntu public archive package lists found in "
            "/var/lib/apt/lists/. Run 'sudo apt update' and retry.",
            file=sys.stderr,
        )
        return 2

    installed = get_installed_packages()
    ubuntu_versions, other_sources = load_indexes(
        targets.ubuntu, targets.other if verbose else []
    )
    summary = classify_packages(installed, ubuntu_versions, other_sources)
    elapsed = time.monotonic() - t0

    print(
        "INFO: Checked {} installed packages in {:.2f}s "
        "against Ubuntu public archive suites: {}.".format(
            len(installed), elapsed, ", ".join(targets.suites)
        )
    )

    fail_count = len(summary.not_found) + len(summary.newer)
    if fail_count:
        print(
            f"\nFAIL: {fail_count} installed package(s) are not available "
            "from the Ubuntu public archive."
        )
        print("Stock Ubuntu users cannot install these packages or versions.")
        if summary.not_found:
            print(
                "\n  Not found in Ubuntu public archive "
                f"({len(summary.not_found)}):"
            )
            for item in summary.not_found:
                if verbose:
                    print(
                        f"    {item.name} ({item.arch}) {item.version} "
                        f"[source: {item.source}]"
                    )
                else:
                    print(f"    {item.name}={item.version}")
        if summary.newer:
            print(
                "\n  Installed version is newer than Ubuntu public archive "
                f"({len(summary.newer)}):"
            )
            for item in summary.newer:
                if verbose:
                    print(
                        "    {} ({}) {} (Ubuntu has: {}) [source: {}]".format(
                            item.name,
                            item.arch,
                            item.version,
                            ", ".join(item.ubuntu_versions),
                            item.source,
                        )
                    )
                else:
                    print(
                        f"    {item.name}={item.version} > "
                        f"{item.ubuntu_versions[-1]}"
                    )

    if summary.older:
        print(
            f"\nWARNING: {len(summary.older)} installed package(s) are "
            "older than the current Ubuntu public archive."
        )
        print(
            "Each package may be an outdated public version, or an OEM/local "
            "build whose fix a newer public update could overwrite:"
        )
        for item in summary.older:
            if verbose:
                print(
                    "    {} ({}) {} (Ubuntu has: {}) [source: {}]".format(
                        item.name,
                        item.arch,
                        item.version,
                        ", ".join(item.ubuntu_versions),
                        item.source,
                    )
                )
            else:
                print(
                    f"    {item.name}={item.version} < "
                    f"{item.ubuntu_versions[-1]}"
                )

    if fail_count:
        verdict = "FAIL"
    elif summary.older:
        verdict = "PASS WITH WARNINGS"
    else:
        verdict = "PASS"
    print(
        f"\nRESULT: {verdict} ({fail_count} failed, "
        f"{len(summary.older)} warnings, {summary.passed} passed)"
    )
    return 1 if fail_count else 0


def main(argv: "list[str] | None" = None) -> None:
    args = parse_args(argv)
    rc = run(verbose=bool(args.verbose))
    if rc != 0:
        raise SystemExit(rc)


if __name__ == "__main__":
    main()

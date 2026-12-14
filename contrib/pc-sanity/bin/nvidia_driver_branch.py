#!/usr/bin/env python3
"""Check that the installed NVIDIA driver is from a supported branch."""

import subprocess

SUPPORTED_BRANCHES = {
    "LTSB": "Long Term Support Branch",
    "PB": "Production Branch",
}


def get_support_field(dpkg_status: str) -> "str | None":
    """
    Return the value of the Support field of `dpkg -s` output, or None if
    the field is not present

    >>> get_support_field("Package: nvidia-driver-580\\nSupport: PB\\n")
    'PB'
    >>> get_support_field("Package: nvidia-driver-580\\n") is None
    True
    """
    for line in dpkg_status.splitlines():
        key, _, value = line.partition(":")
        if key == "Support":
            return value.strip()
    return None


def print_section(title: str, body: str) -> None:
    print(title)
    print("-" * len(title))
    print(body.rstrip())
    print()


def get_installed_packages(pattern: str) -> "list[str]":
    # dpkg-query exits non-zero when no package matches the pattern
    output = subprocess.run(
        [
            "dpkg-query",
            "-W",
            "-f",
            "${db:Status-Abbrev} ${Package}\\n",
            pattern,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        universal_newlines=True,
    ).stdout
    return [
        line.split()[1]
        for line in output.splitlines()
        if line.startswith("ii ")
    ]


def check_package(package: str) -> bool:
    dpkg_status = subprocess.check_output(
        ["dpkg", "-s", package], universal_newlines=True
    )
    print_section(f"dpkg status of the {package} package", dpkg_status)
    support = get_support_field(dpkg_status)
    if support is None:
        print(f"ERROR: {package} has no Support field")
        return False
    if support not in SUPPORTED_BRANCHES:
        print(
            f"ERROR: {package} has Support '{support}', expected one of "
            f"{', '.join(sorted(SUPPORTED_BRANCHES))}"
        )
        return False
    print(f"{package} is a {SUPPORTED_BRANCHES[support]} (Support: {support})")
    return True


def main() -> None:
    print("Checking the Support field of the installed nvidia-driver packages")
    print()
    packages = get_installed_packages("nvidia-driver-*")
    if not packages:
        print_section(
            "installed NVIDIA packages",
            "\n".join(get_installed_packages("*nvidia*")) or "(none)",
        )
        raise SystemExit(
            "ERROR: no nvidia-driver-* package is installed, so the driver "
            "branch cannot be checked. The NVIDIA driver may be installed "
            "without its metapackage (e.g. only nvidia-utils-<branch>); "
            "install it with ubuntu-drivers so the nvidia-driver-<branch> "
            "package is installed."
        )
    results = [check_package(package) for package in packages]
    if not all(results):
        raise SystemExit(
            "ERROR: OEM images must ship an nvidia-driver package from a "
            "Long Term Support Branch (LTSB) or Production Branch (PB)"
        )


if __name__ == "__main__":
    main()

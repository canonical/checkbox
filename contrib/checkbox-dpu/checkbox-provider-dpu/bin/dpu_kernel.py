#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# SPDX-License-Identifier: GPL-3.0-only

"""Verify the running kernel release against DPU_EXPECTED_KERNEL."""

import os
import platform
import sys


def main():
    """Return 0 if the kernel matches, 1 if not, 2 for bad input."""
    expected = os.environ.get("DPU_EXPECTED_KERNEL", "")
    if not expected or any(char.isspace() for char in expected):
        print(
            "FAIL: DPU_EXPECTED_KERNEL must contain one nonempty "
            "kernel release without whitespace.",
            file=sys.stderr,
        )
        return 2

    actual = platform.release()
    print("Expected kernel: {}".format(expected))
    print("Running kernel: {}".format(actual))
    if actual != expected:
        print("FAIL: running kernel does not match the expectation.")
        return 1
    print("PASS: running kernel matches the expectation.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

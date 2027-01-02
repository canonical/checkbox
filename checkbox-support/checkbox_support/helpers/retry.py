# This file is part of Checkbox.
#
# Copyright 2024 Canonical Ltd.
# Written by:
#   Pierre Equoy <pierre.equoy@canonical.com>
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
"""
checkbox_support.helpers.retry
=============================================

Utility class providing functionalities to let functions retry with a
delay, backoff and jitter.
"""

import functools
import random
import sys
import time
from collections.abc import Callable
from typing import TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    from typing import ParamSpec, TypeVar

    # this allows type checkers and LSPs to tie param and rtypes together
    # but doesn't actually introduce runtime behavior
    P = ParamSpec("P")
    R = TypeVar("R")


# the correct way to do this after 3.12 is
# def run_with_retry[**P, R](
#    f: "Callable[P, R]", max_attempts: int, delay: float,
#    *args: P.args, **kwargs: P.kwargs
# ) -> R:
def run_with_retry(
    f: "Callable[P, R]",
    max_attempts: int,
    delay: float,
    *args: "P.args",
    **kwargs: "P.kwargs",
) -> "R":
    """
    Run the f function. If it fails, retry for up to max_attempts times, adding
    a backoff and a jitter on top of a delay (in seconds). If none of the runs
    succeed, raise the encountered exception.
    """
    initial_delay = 1
    backoff_factor = 2
    if max_attempts < 1:
        raise ValueError(
            f"max_attempts should be at least 1 ({max_attempts} was used)"
        )
    if delay < 1:
        raise ValueError(f"delay should be at least 1 ({delay} was used)")
    for attempt in range(1, max_attempts + 1):
        attempt_string = (
            f"Attempt {attempt}/{max_attempts} (function '{f.__name__}')"
        )
        print(file=sys.stderr)
        print("=" * len(attempt_string), file=sys.stderr)
        print(attempt_string, file=sys.stderr)
        print("=" * len(attempt_string), file=sys.stderr, flush=True)
        # also flush stdout to prevent messages being printed in the wrong
        # order
        sys.stdout.flush()
        try:
            result = f(*args, **kwargs)
            return result
        except BaseException as e:
            print(f"Attempt {attempt} failed:", file=sys.stderr)
            print(e, file=sys.stderr)
            print(file=sys.stderr, flush=True)
            # also flush stdout to prevent messages being printed in the wrong
            # order
            sys.stdout.flush()
            if attempt >= max_attempts:
                print(
                    "All the attempts have failed!",
                    file=sys.stderr,
                    flush=True,
                )
                # also flush stdout to prevent messages being printed in the
                # wrong order
                sys.stdout.flush()
                raise
            min_delay: float = min(
                initial_delay * (backoff_factor**attempt),
                delay,
            )
            jitter = random.uniform(
                0, delay * 0.5
            )  # Jitter: up to 50% of the delay
            total_delay = min_delay + jitter
            print(
                f"Waiting {total_delay:.2f} seconds before retrying...",
                file=sys.stderr,
                flush=True,
            )
            # also flush stdout to prevent messages being printed in the wrong
            # order
            sys.stdout.flush()
            time.sleep(total_delay)

    # makes the type checker happy without changing the loop
    # without this the inferred rtype is R | None
    # but it should be R
    # because the last loop will guarantee either return or exception
    raise AssertionError("Unreachable")  # pragma: no cover


def retry(max_attempts: int, delay: float):
    """
    Run the decorated function. If it fails, retry for up to max_attempts
    times, adding a backoff and a jitter on top of a delay (in seconds).
    If none of the runs succeed, raise the encountered exception.
    """

    # correct way to annotate after 3.12 is
    # def decorator_retry[**P, R](f: Callable[P, R]):
    def decorator_retry(f: "Callable[P, R]"):
        @functools.wraps(f)
        # after 3.12:
        # def _f(*args: P.args, **kwargs: P.kwargs):
        def _f(*args: "P.args", **kwargs: "P.kwargs") -> "R":
            return run_with_retry(f, max_attempts, delay, *args, **kwargs)

        return _f

    return decorator_retry


def fake_run_with_retry(
    f: "Callable[P, R]",
    max_attempts: int,
    delay: float,
    *args: "P.args",
    **kwargs: "P.kwargs",
):
    return f(*args, **kwargs)


mock_retry = functools.partial(
    patch,
    "checkbox_support.helpers.retry.run_with_retry",
    new=fake_run_with_retry,
)

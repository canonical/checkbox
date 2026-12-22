# This file is part of Checkbox.
#
# Copyright 2024 Canonical Ltd.
# Written by:
#   Massimimliano Girardi <massimiliano.girardi@canonical.com>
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
checkbox_support.helpers.timeout
=============================================

Utility class that provides functionalities connected to placing timeouts on
functions
"""

import multiprocessing
import os
import pickle
import shutil
import subprocess
import traceback
from collections.abc import Callable
from contextlib import suppress
from functools import partial, wraps
from queue import Empty
from typing import TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    # `multiprocessing.Queue` is a function at runtime, typeshed says:
    # "Avoid using `multiprocessing.Queue` as a type annotation;
    # use imports from multiprocessing.queues instead."
    # https://github.com/python/typeshed/blob/main/stdlib/multiprocessing/__init__.pyi
    from multiprocessing.queues import Queue as QueueT  # avoid name clash
    from typing import ParamSpec, TypeVar

    # this allows type checkers and LSPs to tie param and rtypes together
    # but doesn't actually introduce runtime behavior
    P = ParamSpec("P")
    R = TypeVar("R")


# The inner function `_f` in run_with_timeout may be a closure and cannot be
# pickled, so it requires the "fork" start method. Python 3.14 changed the
# default start method on Linux away from "fork", so we request it explicitly.
_fork_context = multiprocessing.get_context("fork")
Process = _fork_context.Process
Queue = _fork_context.Queue


def is_picklable(value: object):
    """
    This function checks if an object is picklable. This is used here because
    to propagate a value via a multiprocessing queue, it has to be picklable.
    If it is not, when using normal Queues (not SimpleQueues), pushing the
    value in the queue will crash the encoder Thread that the Queue contains,
    silently failing the operation.
    """
    with suppress(pickle.PicklingError), suppress(AttributeError):
        _ = pickle.dumps(value)
        return True
    return False


def kill_tree(pid: int):
    """
    Kill a process tree

    This tries to force the shell to what we want instead of letting the system
    decide. This is because `sh` kill doesn't support tree kill (-PID), so we
    would rather avoid it
    """
    if shutil.which("bash"):
        return subprocess.run(["bash", "-c", f"kill -9 -{pid}"], check=False)
    elif shutil.which("zsh"):
        return subprocess.run(["zsh", "-c", f"kill -9 -{pid}"], check=False)
    with suppress(subprocess.CalledProcessError):
        # if SHELL is sh or doesn't support -XX pid, this will fail
        return subprocess.check_call(f"kill -9 -{pid}", shell=True)
    # lets at least kill the direct pid
    return subprocess.run(f"kill -9 {pid}", check=False, shell=True)


# the correct way to do this after 3.12 is
# def run_with_timeout[**P, R](
#     f: Callable[P, R], timeout_s: float, *args: P.args, **kwargs: P.kwargs
# ) -> R:
def run_with_timeout(
    f: "Callable[P, R]",
    timeout_s: float,
    *args: "P.args",
    **kwargs: "P.kwargs",
) -> "R":
    """
    Runs a function with the given args and kwargs. If the function doesn't
    terminate within timeout_s seconds, this raises TimeoutError the function
    and any process it may have started.

    Note: the function, *args and **kwargs must be picklable to use this.
    """
    assert timeout_s > 0, "Timeout must be more than 0"
    result_queue: "QueueT[R]" = Queue()
    exception_queue: "QueueT[BaseException]" = Queue()

    def _f(*args: "P.args", **kwargs: "P.kwargs"):
        os.setsid()
        try:
            result = f(*args, **kwargs)
            if is_picklable(result):
                result_queue.put(result)
            else:
                exception_queue.put(
                    SystemExit(
                        "Function tried to return non-picklable value "
                        "but this is not supported by the timeout decorator.\n"
                        "Returned object:\n" + repr(result)
                    )
                )
            result_queue.close()
            exception_queue.close()
            return
        except BaseException as e:
            error = e

        if is_picklable(error):
            exception_queue.put(error)
            result_queue.close()
            exception_queue.close()
            return
        # raised by pickle.dumps in put when an exception is not
        # pickleable. This raises SystemExit as we can't preserve the
        # exception type, so any exception handler in the function
        # user will not work (or will wrongly handle the exception
        # if we change the type)
        exception_queue.put(
            SystemExit(
                "".join(
                    [
                        "Function failed but the timeout decorator is "
                        "unable to propagate this un-picklable "
                        "exception:\n"
                    ]
                    + traceback.format_exception(type(error), error, None)
                )
            )
        )
        result_queue.close()
        exception_queue.close()

    process = Process(target=_f, args=args, kwargs=kwargs)
    process.start()
    try:
        process.join(timeout_s)
    except BaseException:
        # If an exception is raised in the main process, we will kill the
        # process tree
        assert process.pid
        # non-null guaranteed by .start()
        # this just makes the type checker happy
        kill_tree(process.pid)
        # Re-raise so the parent can exit
        raise

    if process.is_alive():
        # this tries to kill the whole process tree, not just the child.
        assert process.pid
        # non-null guaranteed by .start()
        # this just makes the type checker happy
        kill_tree(process.pid)
        raise TimeoutError(f"Task unable to finish in {timeout_s}s")

    with suppress(Empty):
        return result_queue.get_nowait()
    with suppress(Empty):
        raise exception_queue.get_nowait()

    # unpickling is done in a separate thread, could it be un-scheduled yet?
    with suppress(Empty):
        return result_queue.get(timeout=0.1)
    with suppress(Empty):
        raise exception_queue.get(timeout=0.1)

    # this should never happen, lets crash the program if it does
    raise SystemExit(
        "Function failed to propagate either a value or an exception.\n"
        "It is unclear why this happened or what the underlying function "
        "did."
    )


def timeout(timeout_s: float):
    """
    Lets the decorated function run for up to timeout_s seconds. If the
    function doesn't terminate within the timeout, raises TimeoutError
    """

    def timeout_timeout_s(f: "Callable[P, R]"):
        @wraps(f)
        def _f(*args: "P.args", **kwargs: "P.kwargs"):
            return run_with_timeout(f, timeout_s, *args, **kwargs)

        return _f

    return timeout_timeout_s


def fake_run_with_timeout(
    f: "Callable[P, R]",
    timeout_s: float,
    *args: "P.args",
    **kwargs: "P.kwargs",
) -> "R":
    return f(*args, **kwargs)


mock_timeout = partial(
    patch,
    "checkbox_support.helpers.timeout.run_with_timeout",
    new=fake_run_with_timeout,
)

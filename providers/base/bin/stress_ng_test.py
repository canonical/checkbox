#!/usr/bin/env python3

# Copyright (C) 2020 Canonical Ltd.
#
# Authors
#   Rod Smith <rod.smith@canonical.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 3,
# as published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""
Run CPU, memory, and disk stress tests using the stress-ng binary program.
"""

from argparse import ArgumentParser, RawTextHelpFormatter
from subprocess import (
    CalledProcessError,
    check_output,
    PIPE,
    Popen,
    run,
    STDOUT,
    TimeoutExpired,
)
import os
from pathlib import Path
import resource
import shlex
import shutil
import stat
import sys
from tempfile import TemporaryDirectory
import time
import uuid
import psutil
from checkbox_support.disk_support import Disk

# Upper limit (4 hours) for the memory stressors' variable run time
MAX_VRT_SECONDS = 14400

# Swap filename
my_swap = None


class StressNg:
    """Interface with the external stress-ng binary."""

    # Accepts test parameters, runs the test, and enables access to test
    # results.

    def __init__(
        self,
        stressors,
        wrapper_timeout,
        sng_timeout,
        thread_count=0,
        extra_options="",
        oom_avoid_bytes="10%",
    ):

        self.stressors = stressors
        self.wrapper_timeout = wrapper_timeout
        self.sng_timeout = sng_timeout
        self.extra_options = extra_options
        self.thread_count = thread_count
        self.oom_avoid_bytes = oom_avoid_bytes
        self.results = ""
        self.returncode = 0

    def run(self):
        """Run a stress-ng test, storing results in self.results."""

        stressor_list = "--" + f" {self.thread_count} --".join(self.stressors)
        # LP:1983122 ensure the final stressor in the list is properly defined
        stressor_list = stressor_list + f" {self.thread_count}"

        command = (
            "stress-ng --aggressive --verify --oom-avoid-bytes {} "
            "--timeout {} {} {}"
        ).format(
            self.oom_avoid_bytes,
            self.sng_timeout,
            self.extra_options,
            stressor_list,
        )
        print(f"Running command: {command}")
        time_str = time.strftime("%d %b %H:%M", time.gmtime())
        if len(self.stressors) == 1:
            print(
                "{}: Running stress-ng {} stressor for {:.0f} seconds...".format(  # noqa: E501
                    time_str, self.stressors[0], self.sng_timeout
                )
            )
        else:
            print(
                "{}: Running multiple stress-ng stressors in "
                "parallel for {:.0f}".format(time_str, self.sng_timeout)
            )
            print("seconds...")
        try:
            self.results = check_output(
                shlex.split(command), timeout=self.wrapper_timeout
            ).decode(encoding=sys.stdout.encoding)
        except CalledProcessError as err:
            print(f"** stress-ng exited with code {err.returncode}")
            self.results = err.stdout.decode(encoding="utf-8")
            self.returncode = err.returncode
        except TimeoutExpired:
            print("** stress-ng timed out and was forcefully terminated")
            self.results = ""
            self.returncode = 1
        except KeyboardInterrupt:
            self.results = ""
            print("** stress-ng test was terminated by SIGINT (Ctrl+C)!")
            self.returncode = 1
        except FileNotFoundError:
            print("** stress-ng binary not found!")
            self.results = ""
            self.returncode = 1
        return self.returncode


# Define CPU-related functions...


def stress_cpu(args):
    """Run stress-ng tests on CPUs."""

    retval = 0
    stressors = [
        "af-alg",
        "bsearch",
        "context",
        "cpu",
        "crypt",
        "hsearch",
        "longjmp",
        "lsearch",
        "matrix",
        "qsort",
        "str",
        "stream",
        "tsearch",
        "vecmath",
        "wcs",
    ]
    # Add 10% to runtime; will forcefully terminate if stress-ng
    # fails to return in that time.
    end_time = 1.1 * args.base_time
    print(
        "Estimated total run time is {:.0f} minutes\n".format(
            args.base_time / 60
        )
    )

    test_object = StressNg(
        stressors=stressors,
        sng_timeout=args.base_time,
        wrapper_timeout=end_time,
        extra_options="--metrics-brief --tz --times",
    )
    retval = test_object.run()
    print(test_object.results)
    return retval


# Define memory-related functions...


def num_numa_nodes():
    """Return the number of NUMA nodes supported by the CPU."""

    try:
        return int(
            run(["numactl", "--hardware"], stdout=PIPE).stdout.split()[1]
        )
    except (ValueError, OSError, IndexError):
        return 1


def swap_space_ok(swap_size):
    """Check available swap space."""
    # If swap space is too small, add more. The minimum
    # acceptable amount is defined as the GREATER of the amount specified
    # by the command-line -s/--swap-space option OR the amount specified
    # by the STRESS_NG_MIN_SWAP_SIZE environment variable. Both values are
    # specified in gibibytes (GiB). If neither is specified, a value of 0
    # (no swap required) is assumed.
    # Returns:
    # - True if OK (already or after adding more)
    # - False if insufficient swap space

    all_ok = True
    global my_swap
    min_swap_space = 0

    swap_size = max(os.environ.get("STRESS_NG_MIN_SWAP_SPACE", 0), swap_size)
    print(f"Minimum swap space is set to {swap_size} GiB")
    min_swap_space = swap_size * 1024**3
    swap = psutil.swap_memory()
    if swap.total < min_swap_space:
        print(
            "Swap space too small! Attempting to add more (this may take "
            + "a while)...."
        )
        my_swap = f"/swap-{uuid.uuid1()}.img"
        # Create swap file 10KiB bigger than minimum because there's a 4KiB
        # overhead in the file, so if it were exactly the minimum, it would
        # still be too small....
        try:
            with open(my_swap, "w+b") as f:
                # Swap file zeroed out and increased in size in 1KiB chunks to
                # avoid problems with sparse files and creating temporary RAM
                # use that potentially exceeds available RAM....
                for i in range(int((min_swap_space + 10240) / 1024)):
                    f.write(b"\x00" * 1024)
                f.flush()
        except OSError:
            print("Unable to create temporary swap file! Aborting test!")
            try:
                # In case the file was partially written but errored out
                # (say, because of a lack of disk space)
                os.remove(my_swap)
            except FileNotFoundError:
                # This exception will happen if the file doesn't exist at all
                pass
            all_ok = False
        if all_ok:
            os.chmod(my_swap, stat.S_IRUSR | stat.S_IWUSR)
            run(["mkswap", my_swap])
            run(["swapon", my_swap])
    swap = psutil.swap_memory()
    return swap.total >= min_swap_space


def registered_bytes(arguments: str) -> int:
    """Sum a complete strace iovec array with its trailing vector count."""
    vectors, _, count = arguments.rpartition(", ")
    if not (vectors.startswith("[{") and vectors.endswith("}]")):
        raise ValueError("incomplete iovec array")
    entries = vectors[2:-2].split("}, {")
    if not count.isdecimal() or len(entries) != int(count):
        raise ValueError("iovec count mismatch")
    total = 0
    for entry in entries:
        base, _, length = entry.partition(", iov_len=")
        field, _, address = base.partition("=0x")
        if not (
            field == "iov_base"
            and address
            and all(char in "0123456789abcdefABCDEF" for char in address)
            and length.isdecimal()
        ):
            raise ValueError("invalid iovec")
        total += int(length)
    return total


def verify_pinmem(directory: Path, expected: int) -> bool:
    """Parse strace's decoded syscalls; stress-ng can exit 0 after worker OOM.

    The stressor can also reduce the allocation, so an operation count does
    not prove the requested capacity. Use the kernel-facing vector lengths.
    """
    cycles = 0
    for trace in directory.glob("register.*"):
        ring = None
        for line in trace.read_text().splitlines():
            if not any(
                op in line
                for op in (
                    "IORING_REGISTER_BUFFERS",
                    "IORING_UNREGISTER_BUFFERS",
                )
            ):
                continue
            excerpt = (
                line if len(line) <= 240 else line[:160] + " ... " + line[-75:]
            )
            call, _, result = line.rpartition("=")
            name, _, args = call.rstrip().partition("(")
            if (
                name != "io_uring_register"
                or not args.endswith(")")
                or result.strip() != "0"
            ):
                print(f"{trace.name}: incomplete or failed syscall: {excerpt}")
                return False
            fd, _, rest = args[:-1].partition(", ")
            operation, _, arguments = rest.partition(", ")
            if (
                operation == "IORING_REGISTER_BUFFERS"
                and fd.isdecimal()
                and ring is None
            ):
                try:
                    actual = registered_bytes(arguments)
                except ValueError as exc:
                    print(f"{trace.name}: {exc}: {excerpt}")
                    return False
                print(f"Registered {actual} bytes; expected {expected}")
                if actual != expected:
                    return False
                ring = fd
            elif (
                operation == "IORING_UNREGISTER_BUFFERS"
                and fd == ring
                and arguments == "NULL, 0"
            ):
                ring = None
                cycles += 1
            else:
                print(f"{trace.name}: unexpected pin operation: {excerpt}")
                return False
        if ring is not None:
            print(f"{trace.name}: ring {ring} was not released")
            return False
    if cycles != 1:
        print(f"Expected one decoded pin cycle, found {cycles}")
        for trace in directory.glob("register.*"):
            for line in trace.read_text().splitlines()[-2:]:
                print(f"{trace.name}: {line[:240]}")
    return cycles == 1


def pinmem_cycle(expected: int) -> bool:
    """Require a full registration and release, not just a successful exit."""
    with TemporaryDirectory() as directory:
        command = (
            "strace --kill-on-exit -ff -v -s 0 -e trace=io_uring_register"
            f" -o {shlex.quote(directory + '/register')}"
            " choom -n 1000 -- stress-ng --pinmem 1"
            f" --pinmem-method io-uring --pinmem-bytes {expected}"
            " --pinmem-cycle --pinmem-ops 1 --oom-no-child"
            " --no-oom-adjust --timeout 90"
        )
        try:
            run(shlex.split(command), timeout=120, check=True)
        except (OSError, CalledProcessError, TimeoutExpired) as exc:
            print(f"Cannot complete {expected}-byte pin cycle: {exc}")
            return False
        return verify_pinmem(Path(directory), expected)


def stress_pinmem(gib: int) -> int:
    """Exercise a fixed long-term pin capacity without running other loads."""
    print(f"Platform long-term pinning target: {gib} GiB", flush=True)
    if gib <= 0:
        print("Pin size must be a positive number of GiB")
        return 1
    try:
        headroom = int(os.environ.get("STRESS_NG_PINMEM_HEADROOM_GIB", "8"))
        if headroom < 0:
            raise ValueError
    except ValueError:
        print("STRESS_NG_PINMEM_HEADROOM_GIB must be a non-negative integer")
        return 1
    required = gib + headroom
    print(f"Required headroom: {headroom} GiB; need {required} GiB available")
    if psutil.virtual_memory().available < required * 1024**3:
        print("Insufficient available memory; target not tested")
        return 1
    try:
        unlimited = resource.RLIM_INFINITY
        resource.setrlimit(resource.RLIMIT_MEMLOCK, (unlimited, unlimited))
    except (OSError, ValueError) as exc:
        print(f"Cannot raise the memlock limit: {exc}; target not tested")
        return 1
    print("Checking pinmem tooling and io_uring with a 1 MiB pin", flush=True)
    if not pinmem_cycle(1024**2):
        print("1 MiB control failed; platform target not tested")
        return 1
    if not pinmem_cycle(gib * 1024**3):
        print(f"Could not verify registration and release of {gib} GiB")
        return 1
    return 0


def stress_memory(args):
    """Run stress-ng tests on memory."""

    if args.pinmem_gib is not None:
        return stress_pinmem(args.pinmem_gib)

    retval = 0
    if not swap_space_ok(args.swap_size):
        print(
            "** Swap space unavailable! Please activate swap space "
            + "and re-run this test!"
        )
        return 1

    ram = psutil.virtual_memory()
    total_mem_in_gb = ram.total / (1024**3)

    if args.oom_avoid_bytes is not None:
        oom_avoid_bytes = args.oom_avoid_bytes
    elif total_mem_in_gb > 255:
        oom_avoid_bytes = "5%"
    else:
        oom_avoid_bytes = "10%"
    vrt = min(
        args.base_time + total_mem_in_gb * args.time_per_gig, MAX_VRT_SECONDS
    )
    print(f"Total memory is {total_mem_in_gb:.1f} GiB")
    print(f"Constant run time is {args.base_time} seconds per stressor")
    print(f"Variable run time is {vrt:.0f} seconds per stressor")
    print(f"Number of NUMA nodes is {num_numa_nodes()}")

    # Constant-run-time stressors -- run them for the same length of time on
    # all systems....
    crt_stressors = [
        "bsearch",
        "context",
        "hsearch",
        "lsearch",
        "matrix",
        "memcpy",
        "null",
        "pipe",
        "qsort",
        "str",
        "stream",
        "tsearch",
        "vm-rw",
        "wcs",
        "zero",
        "mlock",
        "mmapfork",
        "mmapmany",
        "mremap",
        "shm-sysv",
        "vm-splice",
    ]

    if num_numa_nodes() > 1:
        crt_stressors.append("numa")

    # Variable-run-time stressors -- run longer on systems with more RAM....
    vrt_stressors = ["malloc", "mincore", "vm", "mmap"]
    # Low-thread-count stressors -- throttle to >8 threads...
    ltc_stressors = ["stack", "bigheap", "brk"]

    est_runtime = (
        len(crt_stressors) * args.base_time + len(vrt_stressors) * vrt
    )
    print(f"Estimated total run time is {est_runtime / 60:.0f} minutes\n")
    for stressor in crt_stressors:
        test_object = StressNg(
            stressors=stressor.split(),
            sng_timeout=args.base_time,
            wrapper_timeout=args.base_time * 2,
            thread_count=0,
            oom_avoid_bytes=oom_avoid_bytes,
        )
        retval = retval | test_object.run()
        print(test_object.results)
    for stressor in vrt_stressors:
        test_object = StressNg(
            stressors=stressor.split(),
            sng_timeout=vrt,
            wrapper_timeout=vrt * 2,
            thread_count=0,
            oom_avoid_bytes=oom_avoid_bytes,
        )
        retval = retval | test_object.run()
        print(test_object.results)
    for stressor in ltc_stressors:
        test_object = StressNg(
            stressors=stressor.split(),
            sng_timeout=vrt,
            wrapper_timeout=vrt * 2,
            thread_count=8,
            oom_avoid_bytes=oom_avoid_bytes,
        )  # throttle to 8 threads
        retval = retval | test_object.run()
        print(test_object.results)
    if my_swap is not None and args.keep_swap is False:
        print("Deleting temporary swap file....")
        cmd = f"swapoff {my_swap}"
        Popen(shlex.split(cmd), stderr=STDOUT, stdout=PIPE).communicate()[0]
        os.remove(my_swap)
    return retval


def stress_disk(args):
    """Run stress-ng tests on disk."""

    disk_stressors = [
        "aio",
        "aiol",
        "chdir",
        "chmod",
        "chown",
        "dentry",
        "dir",
        "fallocate",
        "fiemap",
        "filename",
        "flock",
        "fstat",
        "hdd",
        "ioprio",
        "lease",
        "locka",
        "lockf",
        "lockofd",
        "madvise",
        "mknod",
        "msync",
        "readahead",
        "seal",
        "seek",
        "sync-file",
        "xattr",
    ]

    retval = 0
    if "/dev" not in args.device and args.device != "":
        args.device = "/dev/" + args.device

    test_disk = Disk(args.device)
    if not test_disk.is_block_device():
        print(f"** {args.device} is not a block device! Aborting!")
        return 1
    if test_disk.mount_filesystem(args.simulate):
        est_runtime = len(disk_stressors) * args.base_time
        print(f"Using test directory: '{test_disk.test_dir}'")
        print(
            "Estimated total run time is {:.0f} minutes\n".format(
                est_runtime / 60
            )
        )
        retval = 0
        if not args.simulate:
            for stressor in disk_stressors:
                disk_options = (
                    f"--temp-path {test_disk.test_dir} "
                    + "--hdd-opts dsync --readahead-bytes 16M -k"
                )
                test_object = StressNg(
                    stressors=stressor.split(),
                    sng_timeout=args.base_time,
                    wrapper_timeout=args.base_time * 5,
                    extra_options=disk_options,
                )
                retval = retval | test_object.run()
                print(test_object.results)
        if test_disk.test_dir != "/tmp" and not args.simulate:
            shutil.rmtree(test_disk.test_dir, ignore_errors=True)
    else:
        print("** Unable to find a suitable partition! Aborting!")
        retval = 1

    return retval


# Main program body...


def main():
    """Run a stress_ng-based stress run."""

    parser = ArgumentParser(
        description="Run tests based on stress-ng",
        formatter_class=RawTextHelpFormatter,
    )
    subparsers = parser.add_subparsers()

    # Main cli options
    cpu_parser = subparsers.add_parser("cpu", help=("Run CPU tests"))
    memory_parser = subparsers.add_parser("memory", help=("Run memory tests"))
    disk_parser = subparsers.add_parser("disk", help=("Run disk tests"))

    # CPU parameters
    cpu_parser.add_argument(
        "-b",
        "--base-time",
        type=int,
        default=7200,
        help="Run time, in seconds (default=7200)",
    )

    # Memory parameters
    memory_parser.add_argument(
        "--pinmem-gib",
        type=int,
        help="Run only the io_uring pinmem test, pinning this many GiB",
    )
    memory_parser.add_argument(
        "-b",
        "--base-time",
        type=int,
        help="Base time for each test, in seconds " + "(default=300)",
        default=300,
    )
    memory_parser.add_argument(
        "-t",
        "--time-per-gig",
        type=int,
        help="Extra time per GiB for some stressors,"
        + " in seconds (default=10)",
        default=10,
    )
    memory_parser.add_argument(
        "-s", "--swap-size", type=int, help="swap size in GiB", default=0
    )
    memory_parser.add_argument(
        "-k",
        "--keep-swap",
        action="store_true",
        help="Keep swap file, if added by test",
    )
    memory_parser.add_argument(
        "--oom-avoid-bytes",
        type=str,
        help="OOM avoidance memory (default=10%%, 5%% for >255GB)",
        default=None,
    )

    # Disk parameters
    disk_parser.add_argument(
        "-d",
        "--device",
        type=str,
        required=True,
        help="Disk device (/dev/sda, etc.)",
    )
    disk_parser.add_argument(
        "-b",
        "--base-time",
        type=int,
        help="Time for each test, in seconds " + "(default=240)",
        default=240,
    )
    disk_parser.add_argument(
        "-s",
        "--simulate",
        action="store_true",
        help="Report disk info, but don't run tests",
    )

    cpu_parser.set_defaults(func=stress_cpu)
    memory_parser.set_defaults(func=stress_memory)
    disk_parser.set_defaults(func=stress_disk)

    args = parser.parse_args()

    if shutil.which("stress-ng") is None:
        print("** The stress-ng utility is not installed; exiting!")
        return 1
    if not os.geteuid() == 0:
        print("** This program must be run as root (or via sudo); exiting!")
        return 1

    retval = args.func(args)
    print(f"retval is {retval}")
    print("*" * 62)
    if retval == 0:
        print("* stress-ng test passed!")
    else:
        print("** stress-ng test failed!")
    print("*" * 62)

    return retval


if __name__ == "__main__":
    sys.exit(main())

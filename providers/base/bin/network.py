#!/usr/bin/env python3
"""
Copyright (C) 2012-2026 Canonical Ltd.

Authors
  Jeff Marcom <jeff.marcom@canonical.com>
  Daniel Manrique <roadmr@ubuntu.com>
  Jeff Lane <jeff@ubuntu.com>
  Zhongning Li <zhongning.li@canonical.com>

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License version 3,
as published by the Free Software Foundation.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program.  If not, see <http://www.gnu.org/licenses/>.
"""

import datetime
import fcntl
import ipaddress
import logging
import math
import os
import re
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import typing as t
from argparse import ArgumentParser, Namespace, RawTextHelpFormatter
from collections.abc import Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from subprocess import (
    DEVNULL,
    STDOUT,
    CalledProcessError,
    check_call,
    check_output,
)
from subprocess import run as sp_run

ETH_P_IBOE = 0x8915
SIOCGIFNETMASK = 0x891B

logger = logging.getLogger(__name__)


def finite_float(value: str) -> float:
    """Parse a finite numeric test limit."""
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Test limit must be finite")
    return result


class IPerfPerformanceTest:
    """Measures performance of interface using iperf client
    and target. Calculated speed is measured against theoretical
    throughput of selected interface. With UDP, receiver packet
    loss is checked instead."""

    def __init__(
        self,
        interface: str,
        target: str,
        fail_threshold: float,
        cpu_load_fail_threshold: float,
        iperf3: str,
        num_threads: int,
        reverse: bool,
        # the following are never used anywhere
        # so their types are basically guesswork
        protocol: "t.Literal['tcp', 'udp']" = "tcp",
        data_size: int = 1,
        run_time: "int | None" = None,
        scan_timeout: int = 3600,
        iface_timeout: int = 120,
        interface_speed_override: str = "",
        udp_bandwidth_mbps: "float | None" = None,
        udp_maximum_loss_percent: "float | None" = None,
    ):
        self.iface = Interface(interface)
        self.interface = interface
        self.target = target
        self.protocol = protocol
        self.fail_threshold = fail_threshold
        self.cpu_load_fail_threshold = cpu_load_fail_threshold
        self.iperf3 = iperf3
        self.num_threads = num_threads
        self.data_size = data_size
        self.run_time = run_time
        self.scan_timeout = scan_timeout
        self.iface_timeout = iface_timeout
        self.reverse = reverse
        self.udp_bandwidth_mbps = udp_bandwidth_mbps
        self.udp_maximum_loss_percent = udp_maximum_loss_percent

        # If INTERFACE_SPEED_OVERRIDE specifies a value for this interface,
        # use it instead of the speed reported by ethtool/mii-tool.
        self._max_speed_override: "int | None" = None
        if interface_speed_override:
            for override_iface, speed in parse_interface_speed_override(
                interface_speed_override
            ):
                if override_iface.interface == self.interface:
                    self._max_speed_override = speed
                    logger.warning(
                        f"Using override {speed} for {self.interface}"
                    )
                    break

        self._results: "list[str]" = []
        self._results_lock = threading.Lock()

    @property
    def expected_max_speed(self):
        if self._max_speed_override is not None:
            return self._max_speed_override
        return self.iface.max_speed

    def run_one_thread(self, cmd: str, port_num: int):
        """Run a single test thread, storing the output in self.results[]."""
        cmd = cmd + f" -p {port_num}"
        logger.debug(f"Executing command {cmd}")
        logger.info(f"Connecting to port {port_num} on server....")
        try:
            iperf_return = check_output(
                shlex.split(cmd),
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                timeout=(
                    self.run_time + 30 if self.protocol == "udp" else None
                ),
            )
        except subprocess.TimeoutExpired:
            if self.protocol != "udp":
                raise
            logger.error("UDP client timed out before completing")
            return 124
        except CalledProcessError as iperf_exception:
            if self.protocol == "udp":
                # UDP requires a completed receiver report from every worker.
                # Do not accept partial output from a timed-out client.
                logger.error("UDP client failed: %s", iperf_exception.output)
                return iperf_exception.returncode
            if iperf_exception.returncode != 124:
                # timeout command will return 124 if iperf timed out, so any
                # other return value means something did fail
                if "unable to connect to server" in str(
                    iperf_exception.output
                ):
                    logger.error(
                        f"Unable to connect to server on port {port_num}"
                    )
                    if port_num == 5202:
                        # 5202 is 2nd port in high-speed configs
                        logger.warning("Your iperf3 server is not configured")
                        logger.warning("for high-speed network testing. See")
                        logger.warning("the Self-Test Guide's 'Network")
                        logger.warning("Performance Tuning' appendix for")
                        logger.warning("more information.")
                else:
                    # Unknown error; log it....
                    logger.error(f"Failed executing iperf on port {port_num}.")
                    logger.error(f"Output is '{iperf_exception.output}'")
                return iperf_exception.returncode
            else:
                # this is normal so we "except" this exception and we
                # "pass through" whatever output iperf did manage to produce.
                # When confronted with SIGTERM iperf should stop and output
                # a partial (but usable) result.
                logger.warning("iperf timed out - this should be OK")
                iperf_return = iperf_exception.output
        with self._results_lock:
            self._results.append(iperf_return)

    def summarize_speeds(self):
        """Search self.results[], computing the throughput for each thread
        and returning the total throughput for all threads."""
        total_throughput = 0
        n = 0
        for run in self._results:
            logger.debug(run)
            # iperf3 provides "sender" and "receiver" summaries; remove them
            run = re.sub(r".*(sender|receiver)", "", run)
            speeds = list(map(float, re.findall(r"([\w\.]+)\sMbits/sec", run)))
            if len(speeds) > 0:
                total_throughput = total_throughput + sum(speeds) / len(speeds)
                logger.debug(
                    "Throughput for thread {} is {}".format(
                        n, sum(speeds) / len(speeds)
                    )
                )
                logger.debug(
                    "Min Transfer speed for thread {}: {} Mb/s".format(
                        n, min(speeds)
                    )
                )
                logger.debug(
                    "Max Transfer speed for thread {}: {} Mb/s".format(
                        n, max(speeds)
                    )
                )
                n = n + 1
        return total_throughput

    def summarize_cpu(self):
        """Return the average CPU load of all the threads, as reported by
        iperf3. (Version 2 of iperf does not return CPU loads, in which case
        this function returns 0.)"""
        sum_cpu = 0.0
        avg_cpu = 0.0
        n = 0
        for thread_results in self._results:
            # "CPU Utilization" line present only in iperf3 output
            new_cpu = re.findall(
                r"CPU Utilization.*local/sender\s([\w\.]+)", thread_results
            )
            if new_cpu:
                float_cpu = float(new_cpu[0])
                logger.debug(f"CPU load for thread {n}: {float_cpu}%")
                sum_cpu = sum_cpu + float_cpu
                n = n + 1
            if n > 0:
                avg_cpu = sum_cpu / n
        return avg_cpu

    def verify_udp_loss(self) -> bool:
        """Check receiver counters and loss for every requested worker."""
        if len(self._results) != self.num_threads:
            logger.error("Missing UDP results from one or more workers")
            return False
        for result in self._results:
            logger.debug(result)
            # Match the lost/total receiver summary, for example:
            # [  5] 0.00-30.00 sec ... 0.001 ms 19/2589712 (0.00073%) receiver
            # iperf3 may print tiny percentages as e.g. (3.9e-05%), so
            # accept any percentage text; loss is computed from counters.
            summaries = re.findall(
                r"\s(\d+)/(\d+)\s+\([^)]*%\)\s+receiver\s*$",
                result,
                re.MULTILINE,
            )
            if len(summaries) != 1:
                logger.error(
                    "Expected 1 UDP receiver summary, found %d",
                    len(summaries),
                )
                return False
            lost, total = map(int, summaries[0])
            if total <= 0 or lost >= total:
                logger.error(
                    "UDP receiver reports no received data: "
                    "%s/%s packets lost",
                    lost,
                    total,
                )
                return False
            # Derive loss from counters: the printed percentage is rounded.
            loss = 100 * lost / total
            logger.info(
                "UDP receiver loss: %s/%s packets (%.6f%%); maximum: %s%%",
                lost,
                total,
                loss,
                self.udp_maximum_loss_percent,
            )
            if loss > self.udp_maximum_loss_percent:
                logger.error("UDP receiver loss exceeds the configured limit")
                return False
        return True

    def find_numa(self, device: str):
        """
        Return the NUMA node of the specified network device.

        :param device: device name like eno1
        :return: node int, from /sys/class/net/<device>/device/numa_node
                 returns -1 if unsupported
        """
        filename = Path("/sys/class/net/") / device / "device" / "numa_node"
        try:
            node_num = int(filename.read_text().strip())
        except FileNotFoundError:
            node_num = -1
        # Some systems (that don't support NUMA?) produce a node_num of -1.
        # Later in the script, this will be interpreted to omit the -A option
        # to iperf3, thus disabling NUMA features.
        if node_num == -1:
            logger.warning(
                "WARNING: Could not find the NUMA node "
                + f"associated with {device}!"
            )
        else:
            logger.info(f"NUMA node of {device} is {node_num}....")
        return node_num

    def extract_core_list(self, line: str):
        """
        Extract a list of CPU cores from a line of the form:
        NUMA node# CPU(s):    a-b[,c-d[,...]]
        """
        colon = line.find(":")
        cpu_list = line[colon + 1 :]
        core_list = []  # type: list[int]
        for core_range in cpu_list.split(","):
            # Skip it if the CPU list for the NUMA node is empty....
            core_range = core_range.strip()
            if not core_range:
                logger.error("Empty core range in line: %s", line)
                continue
            # core_range should be of the form "a-b" or "a"
            range_list = core_range.split("-")
            if len(range_list) > 1:
                # core_range was a range ("a-b"), so we must add all cores in
                # that range....
                for i in range(int(range_list[0]), int(range_list[1]) + 1):
                    core_list.append(i)
            elif len(range_list) == 1:
                # core_range was a single CPU, so add just it....
                core_list.append(int(range_list[0]))
            else:
                # Weirdness, so alert the user....
                logger.error("Cannot parse CPU list:")
                logger.error(cpu_list)
        logger.debug(f"Will use CPU cores: {core_list}....")
        return core_list

    def find_cores(self, numa_node: int) -> "list[int]":
        """Return a list of CPU cores tied to the specified NUMA node."""
        numa_return = check_output(
            "lscpu", universal_newlines=True, stderr=STDOUT
        ).split("\n")
        # Note: If numa_node = -1, the below will never find a match, so
        # core_list will remain empty, and later in the script, the -A option
        # to iperf3 will be dropped.
        regex = re.compile(f"NUMA node.*{numa_node}.*CPU")
        core_list = []
        if numa_return:
            for i in numa_return:
                hit = regex.search(i)
                if hit:
                    core_list = self.extract_core_list(i)
        return core_list

    def run(self):
        # if max_speed is 0, assume it's wifi and move on
        if self.protocol != "udp" and self.expected_max_speed == 0:
            logger.warning(
                "No max speed detected, assuming Wireless device "
                + "and continuing with test."
            )

        threads = self.num_threads
        if threads == 1:
            logger.info("Using 1 thread.")
        else:
            logger.info(f"Using {threads} threads.")

        # Alter variables for iperf (2) vs. iperf3 -- Use iperf (2)'s own
        # built-in threading, vs. this script's threading for iperf3. (Note
        # that even with iperf 2, this script creates one separate thread
        # for running iperf -- but only one; within that thread, iperf 2's
        # own multi-threading handles that detail.)
        if self.iperf3:
            executable = "iperf3 -V"
            start_port = 5201
            iperf_threads = 1
            python_threads = threads
            node = self.find_numa(self.interface)
            core_list = self.find_cores(node)
        else:
            executable = "iperf"
            start_port = 5001
            iperf_threads = threads
            python_threads = 1
            core_list = []

        # IN THEORY, limiting the per-thread bit rate should help spread the
        # load across all the threads and prevent huge discrepancies in CPU
        # load, which can lead to test failures. IN PRACTICE, doing so helps,
        # but there are still big differences in per-thread CPU load.
        # Boost the theoretical exact split a bit so that one thread can take
        # up a little slack if another falls behind.

        # NOTE: DO NOT use self.expected_max_speed here!
        # NOTE: thread_bit_rate must be computed with
        # NOTE: the real max speed reported by the kernel
        if self.protocol == "udp":
            executable += " --udp"
            thread_bit_rate = self.udp_bandwidth_mbps / threads
        else:
            thread_bit_rate = int(self.iface.max_speed / threads) + 1000
        logger.debug(f"thread_bit_rate is {thread_bit_rate}")

        # If we set run_time, use that instead to build the command.
        if self.run_time is not None:
            cmd = "{} -b {}M -c {} -t {} -i 1 -f m -P {}".format(
                executable,
                thread_bit_rate,
                self.target,
                self.run_time,
                iperf_threads,
            )
            if self.reverse:
                cmd += " -R"
        else:
            # Because we can vary the data size, we need to vary the timeout as
            # well.  It takes an estimated 15 minutes to send 1GB over 10Mb/s.
            # 802.11b is 11 Mb/s.  So we'll assume 1.2x15 minutes or 18 minutes
            # or 1080 seconds per Gigabit. This will allow for a long period of
            # time without timeout to catch devices that slow down, and also
            # not prematurely end iperf on low-bandwidth devices.
            timeout = 1080 * int(self.data_size)
            cmd = "timeout -k 1 {} {} -b {}M -c {} -n {}G -i 1 -f m -P {}".format(  # noqa: E501
                timeout,
                executable,
                thread_bit_rate,
                self.target,
                self.data_size,
                iperf_threads,
            )

        # Handle threading -- start Python threads (even if just one is
        # used), then use join() to wait for them all to complete....
        t = []  # type: list[threading.Thread]
        self._results.clear()
        for thread_num in range(python_threads):
            if self.iperf3 and len(core_list) > 0:
                core = core_list[thread_num % len(core_list)]
                full_cmd = cmd + f" -A {core}"
            else:
                full_cmd = cmd
            port_num = start_port + thread_num
            t.append(
                threading.Thread(
                    target=self.run_one_thread, args=(full_cmd, port_num)
                )
            )
            t[thread_num].start()
        for thread_num in range(python_threads):
            t[thread_num].join()

        if self.protocol == "udp":
            if not self.verify_udp_loss():
                return 30
            cpu_load = self.summarize_cpu()
            logger.info(
                "Average CPU utilization: %.1f%%; maximum: %s%%",
                cpu_load,
                self.cpu_load_fail_threshold,
            )
            if cpu_load > self.cpu_load_fail_threshold:
                logger.error("CPU load exceeds the configured limit")
                return 30
            logger.debug("Passed UDP benchmark against %s", self.target)
            return

        throughput = self.summarize_speeds()
        if self._max_speed_override is not None:
            logger.warning("!" * 60)
            logger.warning(
                (
                    "INTERFACE_SPEED_OVERRIDE is used for {}: the "
                    "expected maximum speed of {} Mb/s "
                    "is NOT the maximum speed reported by "
                    "the kernel!"
                ).format(self.interface, self.expected_max_speed)
            )
            logger.warning("!" * 60)
        invalid_speed = False
        try:
            percent = throughput / int(self.expected_max_speed) * 100
        except (ZeroDivisionError, TypeError):
            # Catches a condition where the interface functions fine but
            # ethtool fails to properly report max speed. In this case
            # it's up to the reviewer to pass or fail.
            percent = 0
            invalid_speed = True
        logger.info(f"Avg Transfer speed: {throughput} Mb/s")
        if invalid_speed:
            # If we have no link_speed (e.g. wireless interfaces don't
            # report this), then we shouldn't penalize them because
            # the transfer may have been reasonable. So in this case,
            # we'll exit with a pass-warning.
            logger.warning("Unable to obtain maximum speed.")
            logger.warning("Considering the test as passed.")
            return 0
        # Below is guaranteed to not throw an exception because we'll
        # have exited above if it did.
        logger.info(
            "{:03.2f}% of theoretical max {} Mb/s".format(
                percent, int(self.expected_max_speed)
            )
        )

        if self.iperf3:
            cpu_load = self.summarize_cpu()
            logger.info(f"Average CPU utilization: {round(cpu_load, 1)}%")
        else:
            cpu_load = 0
        if (
            percent < self.fail_threshold
            or cpu_load > self.cpu_load_fail_threshold
        ):
            logger.warning(
                "The network test against {} failed because:".format(
                    self.target
                )
            )
            if percent < self.fail_threshold:
                logger.error(f"  Transfer speed: {throughput} Mb/s")
                logger.error(
                    "  {:03.2f}% of theoretical max {} Mb/s\n".format(
                        percent, int(self.expected_max_speed)
                    )
                )
            if cpu_load > self.cpu_load_fail_threshold:
                logger.error(f"  CPU load: {cpu_load}%")
                logger.error(
                    "  CPU load is above {}% maximum\n".format(
                        self.cpu_load_fail_threshold
                    )
                )
            return 30

        logger.debug(f"Passed benchmark against {self.target}")

    def optimize_num_threads(self):
        """Find the approximate optimal number of threads."""
        logger.info(" Optimizing Number of Threads ".center(60, "-"))
        orig_run_time = self.run_time
        orig_scan_timeout = self.scan_timeout
        orig_num_threads = self.num_threads
        self.run_time = 60
        self.scan_timeout = 30
        multiples = [0.5, 1, 1.5, 2]
        max_throughput = 0
        max_multiple = 0.5
        for multiple in multiples:
            self.num_threads = int(orig_num_threads * multiple)
            logger.info(
                f"Testing optimization with {self.num_threads} threads"
            )
            # Disable logging for the test runs that determine the optimum
            # number of threads, since the output becomes too cluttered and
            # confusing if we don't do so....
            logger.disabled = True
            self.run()
            logger.disabled = False

            throughput = self.summarize_speeds()
            logger.info(
                "Found throughput of {} with {} threads".format(
                    int(throughput), self.num_threads
                )
            )
            if throughput > max_throughput:
                max_throughput = throughput
                max_multiple = multiple
        self.run_time = orig_run_time
        self.scan_timeout = orig_scan_timeout
        self.num_threads = int(max_multiple * orig_num_threads)
        logger.info(f"Setting number of threads to {self.num_threads}.")


class StressPerformanceTest:
    def __init__(self, interface, target, iperf3):
        self.interface = interface
        self.target = target
        self.iperf3 = iperf3

    def run(self):
        if self.iperf3:
            iperf_cmd = "timeout -k 1 320 iperf3 -c {} -t 300".format(
                self.target
            )
        else:
            iperf_cmd = "timeout -k 1 320 iperf -c {} -t 300".format(
                self.target
            )
        print("Running iperf...")
        iperf = subprocess.Popen(shlex.split(iperf_cmd))

        ping_cmd = f"ping -I {self.interface} {self.target}"
        ping = subprocess.Popen(shlex.split(ping_cmd), stdout=subprocess.PIPE)
        iperf.communicate()

        ping.terminate()
        out, err = ping.communicate()

        if iperf.returncode != 0:
            return iperf.returncode

        print("Running ping test...")
        result = 0
        time_re = re.compile(r"(?<=time=)[0-9]*")
        for line in out.decode().split("\n"):
            time = time_re.search(line)

            if time and int(time.group()) > 2000:
                print(line)
                print("ICMP packet was delayed by > 2000 ms.")
                result = 1
            if "unreachable" in line.lower():
                print(line)
                result = 1

        return result


class Interface(socket.socket):
    """
    Simple class that provides network interface information.
    """

    def __init__(self, interface: str):

        super().__init__(socket.AF_INET, socket.IPPROTO_ICMP)

        self.interface = interface
        self.dev_path = Path("/sys/class/net") / interface

        if not self.dev_path.exists():
            raise FileNotFoundError("Not such interface: " + interface)

    def _read_data(self, attribute: str):
        try:
            # use .read_text to have file automatically close itself
            return (self.dev_path / attribute).read_text().strip()
        except OSError:
            logger.warning("%s: Attribute not found", attribute)

    @property
    def ipaddress(self):
        freq = struct.pack("256s", self.interface[:15].encode())

        try:
            nic_data = fcntl.ioctl(self.fileno(), ETH_P_IBOE, freq)
        except OSError:
            logger.error("No IP address for %s", self.interface)
            return None
        return socket.inet_ntoa(nic_data[20:24])

    @property
    def netmask(self):
        freq = struct.pack("256s", self.interface.encode())

        try:
            mask_data = fcntl.ioctl(self.fileno(), SIOCGIFNETMASK, freq)
        except OSError:
            logger.error("No netmask for %s", self.interface)
            return None
        return socket.inet_ntoa(mask_data[20:24])

    @property
    def link_speed(self):
        raw = self._read_data("speed")
        if raw is None:
            raise ValueError("Speed value not found for " + self.interface)
        return int(raw)

    @property
    def max_speed(self):
        speeds = [0]
        # parse ethtool output, look for things like:
        # 100baseSX, 40000baseNX, 10000baseT
        try:
            ethinfo = check_output(
                ["ethtool", self.interface],
                universal_newlines=True,
                stderr=STDOUT,
            ).split(" ")
            expression = r"(\\d+)(base)([A-Z]+)|(\d+)(Mb/s)"

            regex = re.compile(expression)
            if ethinfo:
                for i in ethinfo:
                    hit = regex.search(i)
                    if hit:
                        speeds.append(int(re.sub(r"\D", "", hit.group(0))))
        except CalledProcessError as e:
            logger.error("ethtool returned an error!")
            logger.error(e.output)
        except FileNotFoundError:
            logger.warning("ethtool not found! Trying mii-tool")
            # Parse mii-tool data for max speed
            # search for numbers in the line starting with 'capabilities'
            # return largest number as max_speed
            try:
                info = check_output(
                    ["mii-tool", "-v", self.interface],
                    universal_newlines=True,
                    stderr=STDOUT,
                ).split("\n")
                regex = re.compile(r"(\d+)(base)([A-Z]+)")
                speeds = [0]
                for line in filter(lambda c: "capabilities" in c, info):
                    for s in line.split(" "):
                        hit = regex.search(s)
                        if hit:
                            speeds.append(int(re.sub(r"\D", "", hit.group(0))))
            except FileNotFoundError:
                logger.warning("mii-tool not found! Unable to get max speed")
            except CalledProcessError as e:
                logger.error("mii-tool returned an error!")
                logger.error(e.output)
        return max(speeds)

    @property
    def macaddress(self):
        return self._read_data("address")

    @property
    def duplex_mode(self):
        return self._read_data("duplex")

    @property
    def status(self):
        return self._read_data("operstate")

    @property
    def device_name(self):
        return self._read_data("device/label")

    @property
    def ifindex(self):
        return self._read_data("ifindex")

    @property
    def iflink(self):
        return self._read_data("iflink")

    @property
    def phys_switch_id(self):
        return self._read_data("phys_switch_id")


def get_test_parameters(args, environ: "Mapping[str, str]"):
    # Decide the actual values for test parameters, which can come
    # from one of two possible sources: command-line
    # arguments, or environment variables.
    # - If command-line args were given, they take precedence
    # - Next come environment variables, if set.

    params = {"test_target_iperf": ""}

    # See if we have environment variables
    for key in params.keys():
        params[key] = os.environ.get(key.upper(), "")

    # Finally, see if we have the command-line arguments that are the ultimate
    # override.
    if args.target:
        params["test_target_iperf"] = args.target

    return params


def can_ping(the_interface, test_target):
    working_interface = False
    num_loops = 0
    while (not working_interface) and (num_loops < 48):
        working_interface = True

        try:
            sp_run(
                ["ping", "-I", the_interface, "-c", "1", test_target],
                stdout=DEVNULL,
                stderr=DEVNULL,
            )
        except CalledProcessError:
            working_interface = False

        if not working_interface:
            time.sleep(5)
            num_loops += 1

    return working_interface


def run_test(args: Namespace, test_target: str):
    # Ensure that interface is fully up by waiting until it can
    # ping the test server
    logger.info(f"Testing {args.interface} against {test_target}")
    if can_ping(args.interface, test_target):
        logger.info(
            "Have successfully pinged {} on {}".format(
                test_target, args.interface
            )
        )
    else:
        logger.error(
            "Can't ping test server {} on {}".format(
                test_target, args.interface
            )
        )
        return 1

    # Execute requested networking test
    if args.test_type.lower() == "iperf":
        error_number = 0
        iperf_benchmark = IPerfPerformanceTest(
            args.interface,
            test_target,
            args.fail_threshold,
            args.cpu_load_fail_threshold,
            args.iperf3,
            args.num_threads,
            args.reverse,
            protocol=(
                "udp"
                if getattr(args, "udp_bandwidth_mbps", None) is not None
                else "tcp"
            ),
            interface_speed_override=os.environ.get(
                "INTERFACE_SPEED_OVERRIDE", ""
            ),
            udp_bandwidth_mbps=getattr(args, "udp_bandwidth_mbps", None),
            udp_maximum_loss_percent=getattr(
                args, "udp_maximum_loss_percent", None
            ),
        )
        if args.datasize:
            iperf_benchmark.data_size = args.datasize
        if args.runtime:
            iperf_benchmark.run_time = args.runtime
        run_num = 0
        if iperf_benchmark.num_threads == -1:
            if iperf_benchmark.protocol == "udp":
                # The offered rate is explicit; no link-speed optimization.
                iperf_benchmark.num_threads = 1
            else:
                # Below is a really crude initial guesstimate based on our
                # initial testing. This number is optimized (to some extent)
                # by calling optimize_num_threads() below....
                iperf_benchmark.num_threads = math.ceil(
                    iperf_benchmark.iface.link_speed / 10000
                )
                if iperf_benchmark.num_threads > 2:
                    iperf_benchmark.optimize_num_threads()
        while not error_number and run_num < args.num_runs:
            run_num += 1
            logger.info(" Test Run Number %s ".center(60, "-"), run_num)
            error_number = iperf_benchmark.run()
            logger.info("")
    elif args.test_type.lower() == "stress":
        stress_benchmark = StressPerformanceTest(
            args.interface, test_target, args.iperf3
        )
        error_number = stress_benchmark.run()
    else:
        logger.error(f"Unknown test type {args.test_type}")
        return 10
    return error_number


def make_target_list(iface: str, test_targets: str, log_warnings: bool):
    """Convert comma-separated string of test targets into a list form.

    Converts test target list in string form into Python list form, omitting
    entries that are not on the current network segment.
    :param iface:
        Name of network interface device (eth0, etc.)
    :param test_targets:
        Input test targets as string of comma-separated IP addresses or
        hostnames
    :param emit_warnings:
        Whether to log warning messages
    :returns:
        List form of input string, minus invalid values
    """
    test_targets_list = test_targets.split(",")
    try:
        net = ipaddress.IPv4Network(
            "{}/{}".format(
                Interface(iface).ipaddress, Interface(iface).netmask
            ),
            False,
        )
    except ipaddress.AddressValueError as e:
        logger.error(f"Device {iface}: Invalid IP Address")
        logger.error(f"  {e}")
        logger.error("Aborting test now")
        sys.exit(1)
    first_addr = net.network_address + 1
    last_addr = first_addr + net.num_addresses - 2
    return_list = list(test_targets_list)
    for test_target in test_targets_list:
        try:
            test_target_ip = socket.gethostbyname(test_target)
        except OSError:
            test_target_ip = test_target
        if test_target_ip != "0.0.0.0":
            try:
                target = ipaddress.IPv4Address(test_target_ip)
                if (target < first_addr) or (target > last_addr):
                    if log_warnings:
                        logger.warning(
                            "Removing iperf server {} ({}) from ".format(
                                test_target, target
                            )
                        )
                        logger.warning(
                            f"test list since it's not within {net}."
                        )
                    return_list.remove(test_target)
            except ValueError:
                if log_warnings:
                    logger.warning(f"Invalid address: {test_target}; skipping")
                return_list.remove(test_target)
    return_list.reverse()
    if return_list == [""]:
        del return_list[0]
    return return_list


def parse_interface_speed_override(
    interface_speed_override_env_str: str,
) -> "list[tuple[Interface, int]]":
    """Parses the INTERFACE_SPEED_OVERRIDE env var
    This allows the user to manually override the expected maximum speed of an
    interface, instead of allowing the script to use the result from ethtool

    WARNING: This should only be used if there's a real hardware limitation!

    :param config_str: the value of INTERFACE_SPEED_OVERRIDE. They should look
        like interface:speed_in_Mbs
        Example: INTERFACE_SPEED_OVERRIDE=enp1s1:2000,enp2s1:5000 means
                 enp1s1 is only expected to reach 2000Mbps and
                 enp2s1 is only expected to reach 5000Mbps
    """
    iface_speed_pair_strs = interface_speed_override_env_str.strip().split(",")
    if not iface_speed_pair_strs:
        return []

    overrides = []  # type: list[tuple[Interface, int]]
    for pair_str in iface_speed_pair_strs:
        words = pair_str.split(":")
        if len(words) != 2:
            raise SystemExit(
                "Invalid override string, got {}".format(pair_str)
            )

        try:
            iface, speed = Interface(words[0]), int(words[1])
            overrides.append((iface, speed))
        except ValueError:
            raise SystemExit("Failed to parse speed, got {}".format(words[1]))

    return overrides


# Wait until the specified interface comes up, or until iface_timeout.
def wait_for_iface_up(iface: str, timeout: int):
    deadline = time.time() + timeout

    net_if = Interface(iface)
    while time.time() < deadline:
        if net_if.status == "up":
            logger.debug(f"Interface {iface} is up!")
            return True
        logger.debug(f"Interface {iface} not yet up; waiting....")
        # Sleep whether or not interface is up because sometimes the IP
        # address gets assigned after "ip" claims it's up.
        time.sleep(5)

    return False


def get_network_ifaces():
    network_info = {}

    for iface in Path("/sys/class/net/").glob("*"):
        if (
            iface.name == "lo"
            or iface.name.startswith("virbr")
            or iface.name.startswith("lxdbr")
        ):
            continue
        logger.debug("Retrieve the network attribute for %s interface", iface)
        network_if = Interface(iface.name)
        network_info[iface.name] = {
            "status": network_if.status,
            "phys_switch_id": network_if.phys_switch_id,
            "iflink": network_if.iflink,
            "ifindex": network_if.ifindex,
        }

    return network_info


def turn_down_network(iface):
    logger.debug("Shutting down interface:%s", iface)
    try:
        check_call(["ip", "link", "set", "dev", iface, "down"])
        return True
    except CalledProcessError as interface_failure:
        logger.error("Failed to shut down %s:%s", iface, interface_failure)
        return False


def turn_up_network(iface, timeout):
    logger.debug("Restoring interface:%s", iface)
    try:
        check_call(["ip", "link", "set", "dev", iface, "up"])
        if not wait_for_iface_up(iface, timeout):
            return False
        return True
    except CalledProcessError as interface_failure:
        logger.error("Failed to restore %s:%s", iface, interface_failure)
        return False


def check_underspeed(iface):
    # Check for an underspeed link and abort if found,
    # UNLESS --underspeed-ok option was used or max_speed is 0
    # (which indicates a probable WiFi link)
    network_if = Interface(iface)
    if (
        network_if.link_speed < network_if.max_speed
        and network_if.max_speed != 0
    ):
        logger.error(
            f"Detected link speed ({network_if.link_speed}) is lower "
            + f"than detected max speed ({network_if.max_speed})"
        )
        logger.error("Check your device configuration and try again.")
        logger.error("If you want to test despite this under-speed link, use")
        logger.error("the --underspeed-ok option.")
        return True
    return False


def setup_network_ifaces(
    network_info, target_network, underspeed_ok, toggle_status, timeout
):
    logger.debug("Setup network interface")

    target_if_attrs = network_info.pop(target_network)
    # bring up target interface
    if target_if_attrs["status"] == "down" and not turn_up_network(
        target_network, timeout
    ):
        raise SystemExit(f"Failed to bring up {target_network} interface")

    if not underspeed_ok and check_underspeed(target_network):
        raise SystemExit(
            "the network speed is incorrect for {} interface".format(
                target_network
            )
        )

    if (
        target_if_attrs["phys_switch_id"] is not None
        and target_if_attrs["ifindex"] != target_if_attrs["iflink"]
    ):
        # Means it's not a Physical network, but a Linux DSA network
        # Reference:
        # https://www.kernel.org/doc/Documentation/ABI/testing/sysfs-class-net
        conduit_net = [
            iface
            for iface, attr in network_info.items()
            if attr["ifindex"] == target_if_attrs["iflink"]
        ]
        if not conduit_net:
            raise SystemExit("Conduit network interface not found")

        conduit_net = conduit_net[0]
        conduit_if_attrs = network_info.pop(conduit_net)

        # bring up conduit network interface as well
        if conduit_if_attrs["status"] == "down" and not turn_up_network(
            conduit_net, timeout
        ):
            raise SystemExit(
                f"Failed to bring up {conduit_net} conduit interface"
            )

    if toggle_status:
        # Shutdown other network interfaces
        for iface, attrs in network_info.items():
            if attrs["status"] == "up" and not turn_down_network(iface):
                raise SystemExit(f"Failed to shutdown {iface} interface")


def restore_network_ifaces(cur_network_info, origin_network_info, timeout):
    status = True

    logger.debug("Restoring interface")
    for iface, attrs in origin_network_info.items():
        if attrs["status"] != cur_network_info[iface]["status"]:
            if attrs["status"] == "up" and not turn_up_network(iface, timeout):
                status = False
            elif attrs["status"] == "down" and not turn_down_network(iface):
                status = False

    return status


@contextmanager
def interface_test_initialize(
    target_dev, underspeed_ok, dont_toggle_ifaces, recover_timeout
):
    tempfile_route = tempfile.TemporaryFile()
    network_info = get_network_ifaces()
    try:
        # Back up routing table, since network down/up process
        # tends to trash it....
        logger.debug("Backup routing table")
        check_call(
            ["ip", "route", "save", "table", "all"], stdout=tempfile_route
        )
        setup_network_ifaces(
            network_info,
            target_dev,
            underspeed_ok,
            not dont_toggle_ifaces,
            recover_timeout,
        )
        yield

    finally:
        cur_network_info = get_network_ifaces()
        recover_success = restore_network_ifaces(
            cur_network_info, network_info, recover_timeout
        )

        # Restore routing table to original state
        logger.debug("Restore routing table")
        with suppress(CalledProcessError):
            # Harmless "RTNETLINK answers: File exists" messages on stderr

            # This always errors out -- but it works!
            # The problem is virbr0, which has the "linkdown" flag, which the
            # "ip route restore" command can't handle.
            sp_run(
                ["ip", "route", "restore"],
                stdin=tempfile_route,
                stderr=DEVNULL,
            )

        if not recover_success:
            raise CalledProcessError(3, "restore network failed")


def interface_test(args: Namespace):
    if not hasattr(args, "test_type"):
        return

    # Get the actual test data from one of two possible sources
    test_parameters = get_test_parameters(args, os.environ)

    if args.test_type.lower() == "iperf" or args.test_type.lower() == "stress":
        test_targets = test_parameters["test_target_iperf"]
        test_targets_list = make_target_list(
            args.interface, test_targets, True
        )
    else:
        test_targets = ""
        test_targets_list = []

    # Validate that we got reasonable values
    if not test_targets_list:
        # Default values found in config file
        logger.error("Valid target server has not been supplied.")
        logger.error(
            "Configuration settings can be configured 3 different ways:"
        )
        logger.error(
            "1- If calling the script directly, pass the --target option"
        )
        logger.error("2- Define the TEST_TARGET_IPERF environment variable")
        logger.error(
            "3- If running the test via checkbox/plainbox, define the "
        )
        logger.error("target in /etc/xdg/canonical-certification.conf")
        logger.error(
            "Please run with -h to see more details on how to configure"
        )
        sys.exit(1)

    # Testing begins here!
    try:
        error_number = 1
        with interface_test_initialize(
            args.interface,
            args.underspeed_ok,
            args.dont_toggle_ifaces,
            args.iface_timeout,
        ):
            logger.info(
                "Start Iperf testing with %s iperf server", test_targets_list
            )
            logger.info(
                "Checkbox output may be interrupted for a long time, "
                + "but it will come back once the tests are done"
            )
            start_time = datetime.datetime.now()
            first_loop = True
            # Keep testing until a success
            # or we run out of both targets and time
            while test_targets_list:
                test_target = test_targets_list.pop().strip()
                error_number = run_test(args, test_target)
                elapsed_seconds = (
                    datetime.datetime.now() - start_time
                ).seconds
                if (
                    elapsed_seconds > args.scan_timeout and not first_loop
                ) or not error_number:
                    break
                if not test_targets_list:
                    logger.warning(
                        " Exhausted test target list; trying again ".center(
                            60, "="
                        )
                    )
                    test_targets_list = make_target_list(
                        args.interface, test_targets, False
                    )
                    time.sleep(
                        30
                    )  # Wait to give server(s) time to come online
                    first_loop = False

        return error_number
    except CalledProcessError:
        return 3


def interface_info(args: Namespace):

    info_set = ""
    if hasattr(args, "all"):
        info_set = args.all

    for key, value in vars(args).items():
        if value is True or info_set is True:
            key = key.replace("-", "_")
            try:
                print(
                    key + ":",
                    getattr(Interface(args.interface), key),
                    file=sys.stderr,
                )
            except AttributeError:
                pass


def main():

    intro_message = """
Network module

This script provides benchmarking and information for a specified network
interface.

Example NIC information usage:
network.py info -i eth0 --max-speed

For running iperf test:
network.py test -i eth0 -t iperf --target 192.168.0.1
NOTE: The iperf test requires an iperf server running on the same network
segment that the test machine is running on.

Also, you can use iperf3 rather than iperf2 by specifying the -3 or --iperf3
option like so:

network.py test -i eth0 -t iperf -3 --target 192.168.0.1

For UDP, supply an aggregate offered rate and maximum receiver packet loss:
Use --udp-bandwidth-mbps RATE --udp-maximum-loss-percent LOSS with -3.
UDP checks receiver loss instead of the TCP link-speed percentage.
It defaults to one worker; explicit workers divide the offered rate equally and
use server ports 5201 upward. Normal and --reverse modes are supported.
UDP is time-based: use --runtime SECONDS (default 60); --datasize is not
supported. Each client is stopped 30 seconds after its runtime.

Configuration
=============

Configuration can be supplied in three different ways, with the following
priorities:

1- Command-line parameters (see above).
2- Environment variables (example will follow).
3- If run via checkbox/plainbox, /etc/xdg/checkbox-certification.conf
   can have the below-mentioned environment variables defined in the
   [environment] section. An example file is provided and can be simply
   modified with the correct values.

Environment variables
=====================
The variables are:
TEST_TARGET_IPERF

example config file
===================
[environment]
TEST_TARGET_IPERF = iperf-server.example.com


**NOTE**

"""

    parser = ArgumentParser(
        description=intro_message, formatter_class=RawTextHelpFormatter
    )
    subparsers = parser.add_subparsers()

    # Main cli options
    test_parser = subparsers.add_parser(
        "test", help=("Run network performance test")
    )
    info_parser = subparsers.add_parser("info", help=("Gather network info"))

    # Sub test options
    action = test_parser.add_mutually_exclusive_group()

    test_parser.add_argument("-i", "--interface", type=str, required=True)
    test_parser.add_argument(
        "-t",
        "--test_type",
        type=str,
        choices=("iperf", "stress"),
        default="iperf",
        help=("[iperf *Default*]"),
    )
    test_parser.add_argument(
        "-3",
        "--iperf3",
        default=False,
        action="store_true",
        help=(
            "Tells the script to use iperf3 for testing, rather than the "
            "default of iperf2"
        ),
    )
    test_parser.add_argument("--target", type=str)
    test_parser.add_argument(
        "--udp-bandwidth-mbps",
        type=finite_float,
        help=(
            "Run iperf3 UDP at this positive aggregate offered rate in "
            "Mbits/sec and check receiver packet loss. The TCP "
            "--fail-threshold percentage is not applied. Requires --iperf3 "
            "and --udp-maximum-loss-percent; defaults to one worker."
        ),
    )
    test_parser.add_argument(
        "--udp-maximum-loss-percent",
        type=finite_float,
        help=(
            "Maximum UDP receiver packet loss (0..100) for each worker; "
            "requires --udp-bandwidth-mbps. Missing/failed receiver results "
            "fail the test."
        ),
    )
    action.add_argument(
        "--datasize",
        type=str,
        default="1",
        help=(
            "CANNOT BE USED WITH --runtime. Amount of data to send.  For "
            "iperf tests this will direct iperf to send DATASIZE GB of "
            "data to the target."
        ),
    )
    action.add_argument(
        "--runtime",
        type=int,
        default=60,
        help=(
            "CANNOT BE USED WITH --datasize. Send data for *runtime* "
            "seconds.  For iperf tests, this will send data for the amount "
            "of time indicated, rather than until a certain file size is "
            "reached."
        ),
    )
    test_parser.add_argument(
        "--scan-timeout",
        type=int,
        default=60,
        help=(
            "Sets the maximum time, in seconds, the test will scan for "
            "iperf servers before giving up."
        ),
    )
    test_parser.add_argument(
        "--iface-timeout",
        type=int,
        default=120,
        help=(
            "Sets the maximum time, in seconds, the test will wait for "
            "an interface to come up after a test before giving up."
        ),
    )
    test_parser.add_argument(
        "--config",
        type=str,
        default="/etc/checkbox.d/network.cfg",
        help="Supply config file for target/host network parameters",
    )
    test_parser.add_argument(
        "--fail-threshold",
        type=int,
        default=40,
        help=(
            "TCP IPERF Test ONLY. Set the threshold (Percent of maximum "
            "theoretical bandwidth) as a number like 80.  (Default is "
            "%(default)s)"
        ),
    )
    test_parser.add_argument(
        "--cpu-load-fail-threshold",
        type=int,
        default=100,
        help=(
            "(IPERF Test ONLY and meaningful ONLY with --iperf3. Set the "
            "failure threshold (above which the CPU load must not rise) as "
            "a number like 80. (Default is %(default)s)"
        ),
    )
    test_parser.add_argument(
        "--num_runs",
        type=int,
        default=1,
        help=("Number of times to run the test. (Default is %(default)s)"),
    )
    test_parser.add_argument(
        "--debug",
        default=False,
        action="store_true",
        help="Turn on verbose output",
    )
    test_parser.add_argument(
        "--underspeed-ok",
        default=False,
        action="store_true",
        help="Run test even if an underspeed 1ink is detected",
    )
    test_parser.add_argument(
        "--num-threads",
        type=int,
        default=-1,
        help=(
            "Number of threads to use in the test. "
            "(Default: one for UDP; computed from network speed for TCP.)"
        ),
    )
    test_parser.add_argument(
        "--reverse",
        default=False,
        action="store_true",
        help="Run in reverse mode (server sends, client receives)",
    )
    test_parser.add_argument(
        "--dont-toggle-ifaces",
        default=False,
        action="store_true",
        help="Do not turn of other interfaces while testing.",
    )

    # Sub info options
    info_parser.add_argument("-i", "--interface", type=str, required=True)
    info_parser.add_argument("--all", default=False, action="store_true")
    info_parser.add_argument(
        "--duplex-mode", default=False, action="store_true"
    )
    info_parser.add_argument(
        "--link-speed", default=False, action="store_true"
    )
    info_parser.add_argument("--max-speed", default=False, action="store_true")
    info_parser.add_argument("--ipaddress", default=False, action="store_true")
    info_parser.add_argument("--netmask", default=False, action="store_true")
    info_parser.add_argument(
        "--device-name", default=False, action="store_true"
    )
    info_parser.add_argument(
        "--macaddress", default=False, action="store_true"
    )
    info_parser.add_argument(
        "--status",
        default=False,
        action="store_true",
        help=("displays connection status"),
    )
    info_parser.add_argument(
        "--debug",
        default=False,
        action="store_true",
        help="Turn on verbose output",
    )

    test_parser.set_defaults(func=interface_test)
    info_parser.set_defaults(func=interface_info)

    args = parser.parse_args()
    parser_default_datasize = test_parser.get_default("datasize")
    if getattr(args, "udp_bandwidth_mbps", None) is not None:
        if args.test_type != "iperf" or not args.iperf3:
            parser.error("UDP requires --test_type iperf and --iperf3")
        if args.udp_bandwidth_mbps <= 0:
            parser.error("--udp-bandwidth-mbps must be positive")
        if args.udp_maximum_loss_percent is None or not (
            0 <= args.udp_maximum_loss_percent <= 100
        ):
            parser.error("UDP requires --udp-maximum-loss-percent in 0..100")
        if args.num_threads != -1 and args.num_threads < 1:
            parser.error("UDP --num-threads must be positive")
        if args.datasize != parser_default_datasize:
            parser.error("UDP supports --runtime only, not --datasize")
        if args.runtime <= 0 or args.num_runs <= 0:
            parser.error("UDP --runtime and --num_runs must be positive")
    elif getattr(args, "udp_maximum_loss_percent", None) is not None:
        parser.error(
            "--udp-maximum-loss-percent requires --udp-bandwidth-mbps"
        )
    if (
        args.func.__name__ is interface_test
        and not args.cpu_load_fail_threshold != 100
        and not args.iperf3
    ):
        parser.error(
            "--cpu-load-fail-threshold can only be set with --iperf3."
        )

    if args.debug:
        logging.basicConfig(
            level=logging.DEBUG,
            # explicitly hide the logger's name
            # because all of them will say "__main__"
            format="%(asctime)s - %(levelname)s - %(message)s",
            datefmt="%Y-%m-%d,%H:%M:%S",
        )
    else:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(levelname)s - %(message)s",
            datefmt="%Y-%m-%d,%H:%M:%S",
        )

    if "func" not in args:
        parser.print_help()
    else:
        return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

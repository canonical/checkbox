#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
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

import errno
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import mock_open, patch

import cpu_offlining


class FakeCpus:
    """In-memory CPUs, no real sysfs/procfs is ever read or written."""

    def __init__(self, count, interrupts=10):
        self.names = ["cpu{}".format(i) for i in range(count)]
        self.online = set(self.names)
        self.interrupts = interrupts
        self.events = []
        # cpu -> errors raised by its next offline writes
        self.offline_errors = {}
        # offline write succeeds but the cpu stays online
        self.stuck_online = set()

    def offline_cpu(self, cpu):
        self.events.append(("offline", cpu))
        errors = self.offline_errors.get(cpu)
        if errors:
            raise OSError(errors.pop(0), "fake")
        if cpu not in self.stuck_online:
            self.online.discard(cpu)

    def online_cpu(self, cpu):
        self.events.append(("online", cpu))
        self.online.add(cpu)

    def is_cpu_online(self, cpu):
        return cpu in self.online

    def run_main(self):
        # reversed to check the numeric sorting
        paths = ["/sys/devices/system/cpu/" + n for n in reversed(self.names)]
        proc = "header\n" + "irq\n" * self.interrupts
        out, err = io.StringIO(), io.StringIO()
        with patch("cpu_offlining.glob", return_value=paths), patch(
            "cpu_offlining.open", mock_open(read_data=proc), create=True
        ), patch("cpu_offlining.sleep"), patch(
            "cpu_offlining.offline_cpu", self.offline_cpu
        ), patch(
            "cpu_offlining.online_cpu", self.online_cpu
        ), patch(
            "cpu_offlining.is_cpu_online", self.is_cpu_online
        ), redirect_stdout(
            out
        ), redirect_stderr(
            err
        ):
            try:
                return cpu_offlining.main()
            finally:
                self.stdout, self.stderr = out.getvalue(), err.getvalue()

    def writes(self, kind):
        return [c for k, c in self.events if k == kind]


class TestCpuOfflining(unittest.TestCase):
    def test_offline_all_but_reserved_in_numeric_order(self):
        cpus = FakeCpus(12, interrupts=225)  # 2 reserved cpus
        self.assertEqual(cpus.run_main(), 0)
        expected = ["cpu{}".format(i) for i in range(2, 12)]
        self.assertEqual(cpus.writes("offline"), expected)
        self.assertEqual(cpus.writes("online"), expected)
        self.assertIn("turned 10 cores", cpus.stdout)

    def test_enospc_onlines_latest_verified_cpu_then_retries_same(self):
        cpus = FakeCpus(4)
        cpus.offline_errors["cpu3"] = [errno.ENOSPC]
        self.assertEqual(cpus.run_main(), 0)
        self.assertEqual(
            cpus.events,
            [
                ("offline", "cpu1"),
                ("offline", "cpu2"),
                ("offline", "cpu3"),  # ENOSPC
                ("online", "cpu2"),  # make room
                ("offline", "cpu3"),  # same target again
                # legacy final loop covers every target, cpu2 included
                ("online", "cpu1"),
                ("online", "cpu2"),
                ("online", "cpu3"),
            ],
        )
        self.assertNotIn("cpu0", cpus.writes("offline"))
        self.assertIn("turned 3 cores", cpus.stdout)

    def test_repeated_enospc_recovers_in_bounded_steps(self):
        cpus = FakeCpus(4)
        cpus.offline_errors["cpu3"] = [errno.ENOSPC, errno.ENOSPC]
        self.assertEqual(cpus.run_main(), 0)
        self.assertEqual(cpus.writes("online")[:2], ["cpu2", "cpu1"])
        self.assertEqual(cpus.events.count(("offline", "cpu3")), 3)

    def test_enospc_with_exhausted_recoverable_cpus_is_raised(self):
        cpus = FakeCpus(4)
        cpus.offline_errors["cpu3"] = [errno.ENOSPC] * 3
        with self.assertRaises(OSError) as ctx:
            cpus.run_main()
        self.assertEqual(ctx.exception.errno, errno.ENOSPC)
        # cpu2 and cpu1 were recovered, then nothing is left to recover
        self.assertEqual(cpus.events.count(("offline", "cpu3")), 3)

    def test_enospc_without_recoverable_cpu_is_raised(self):
        cpus = FakeCpus(3)
        cpus.offline_errors["cpu1"] = [errno.ENOSPC]
        with self.assertRaises(OSError) as ctx:
            cpus.run_main()
        self.assertEqual(ctx.exception.errno, errno.ENOSPC)
        self.assertEqual(cpus.writes("online"), [])

    def test_other_errors_are_raised_without_recovery(self):
        cpus = FakeCpus(4)
        cpus.offline_errors["cpu3"] = [errno.EBUSY]
        with self.assertRaises(OSError) as ctx:
            cpus.run_main()
        self.assertEqual(ctx.exception.errno, errno.EBUSY)
        self.assertEqual(cpus.writes("online"), [])

    def test_unverified_offline_is_not_recoverable(self):
        cpus = FakeCpus(4)
        cpus.stuck_online.add("cpu2")
        cpus.offline_errors["cpu3"] = [errno.ENOSPC] * 2
        with self.assertRaises(OSError) as ctx:
            cpus.run_main()
        self.assertEqual(ctx.exception.errno, errno.ENOSPC)
        # cpu2 never went offline, so only cpu1 can be recovered
        self.assertEqual(cpus.writes("online"), ["cpu1"])

    def test_offline_failure_is_reported_with_legacy_return_code(self):
        cpus = FakeCpus(3)
        cpus.stuck_online.add("cpu2")
        self.assertEqual(cpus.run_main(), 1)
        self.assertIn("Failed to offline cpu2", cpus.stderr)
        self.assertIn("ARM system", cpus.stderr)
        self.assertEqual(cpus.stdout.splitlines()[0], "cpu2")


if __name__ == "__main__":
    unittest.main()

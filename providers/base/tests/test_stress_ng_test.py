#!/usr/bin/env python3

# Copyright 2024 Canonical Ltd.
# Written by:
#   Pedro Avalos Jimenez <pedro.avalosjimenez@canonical.com>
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

import unittest
from pathlib import Path
from subprocess import CalledProcessError, TimeoutExpired
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, mock_open, patch

from argparse import Namespace

from stress_ng_test import (
    MAX_VRT_SECONDS,
    main,
    num_numa_nodes,
    pinmem_cycle,
    stress_memory,
    swap_space_ok,
    verify_pinmem,
)


class TestPinmem(unittest.TestCase):
    @patch("stress_ng_test.run")
    def test_cycle_checks_traced_command(self, run_mock: MagicMock) -> None:
        def write_trace(
            command: "list[str]", timeout: int, check: bool
        ) -> None:
            self.assertTrue(check)
            self.assertGreater(timeout, 0)
            self.assertIn("--kill-on-exit", command)
            self.assertEqual(
                command[command.index("--pinmem-method") + 1], "io-uring"
            )
            size = command[command.index("--pinmem-bytes") + 1]
            prefix = command[command.index("-o") + 1]
            Path(prefix + ".123").write_text(
                "io_uring_register(5, IORING_REGISTER_BUFFERS, "
                f"[{{iov_base=0x1000, iov_len={size}}}], 1) = 0\n"
                "io_uring_register(5, IORING_UNREGISTER_BUFFERS, "
                "NULL, 0) = 0\n"
            )

        run_mock.side_effect = write_trace
        self.assertTrue(pinmem_cycle(1024**2))
        run_mock.side_effect = CalledProcessError(1, "strace")
        self.assertFalse(pinmem_cycle(1024**2))

    def test_trace_must_prove_one_full_cycle(self) -> None:
        register = (
            "io_uring_register(3, IORING_REGISTER_BUFFERS, "
            "[{iov_base=0x1000, iov_len=4096}, "
            "{iov_base=0x2000, iov_len=4096}], 2) = 0\n"
        )
        release = (
            "io_uring_register(3, IORING_UNREGISTER_BUFFERS, NULL, 0) = 0\n"
        )
        for traces, expected, passed in (
            ([register + release], 8192, True),
            (["+++ killed by SIGKILL +++"], 8192, False),
            (
                [register.replace("= 0\n", "= -1 ENOMEM\n") + release],
                8192,
                False,
            ),
            ([register + register + release], 8192, False),
            ([register + release], 16384, False),
            ([register, release], 8192, False),
            ([register + release.replace("(3,", "(4,")], 8192, False),
            ([register.replace("], 2)", "], 3)") + release], 8192, False),
            ([register.replace("}], 2", "}, ...], 2") + release], 8192, False),
            (
                [
                    register.replace("iov_base=0x2000", "iov_len=4096")
                    + release
                ],
                12288,
                False,
            ),
            ([register.replace("}], 2", "}, 2") + release], 8192, False),
            ([register + release.replace("= 0", "= -1 EINVAL")], 8192, False),
            ([(register + release) * 2], 8192, False),
        ):
            with self.subTest(traces=traces, expected=expected):
                with TemporaryDirectory() as directory:
                    for index, text in enumerate(traces):
                        Path(directory, f"register.{index}").write_text(text)
                    self.assertEqual(
                        verify_pinmem(Path(directory), expected), passed
                    )

    @patch.dict("os.environ", {}, clear=True)
    @patch("stress_ng_test.psutil.virtual_memory")
    @patch("stress_ng_test.resource.setrlimit", side_effect=ValueError)
    @patch("stress_ng_test.pinmem_cycle")
    def test_denied_memlock_prevents_workload(
        self, cycle: MagicMock, limit: MagicMock, memory: MagicMock
    ) -> None:
        memory.return_value.available = 10 * 1024**3
        self.assertNotEqual(stress_memory(Namespace(pinmem_gib=1)), 0)
        limit.assert_called_once()
        cycle.assert_not_called()

    @patch.dict("os.environ", {}, clear=True)
    @patch("stress_ng_test.psutil.virtual_memory")
    @patch("stress_ng_test.resource.setrlimit")
    @patch("stress_ng_test.pinmem_cycle")
    def test_pinmem_mode(
        self,
        cycle_mock: MagicMock,
        limit_mock: MagicMock,
        memory_mock: MagicMock,
    ) -> None:
        memory_mock.return_value.available = 10 * 1024**3
        for gib in (0, -1, 3):
            self.assertNotEqual(stress_memory(Namespace(pinmem_gib=gib)), 0)
        cycle_mock.assert_not_called()
        cycle_mock.return_value = False
        self.assertNotEqual(stress_memory(Namespace(pinmem_gib=2)), 0)
        cycle_mock.assert_called_once_with(1024**2)
        limit_mock.assert_called_once()
        for target_ok in (False, True):
            cycle_mock.reset_mock()
            cycle_mock.side_effect = [True, target_ok]
            self.assertEqual(
                stress_memory(Namespace(pinmem_gib=2)), int(not target_ok)
            )
            self.assertEqual(
                [args[0][0] for args in cycle_mock.call_args_list],
                [1024**2, 2 * 1024**3],
            )

    @patch("stress_ng_test.psutil.virtual_memory")
    @patch("stress_ng_test.resource.setrlimit")
    @patch("stress_ng_test.pinmem_cycle", return_value=True)
    def test_platform_headroom(
        self, cycle: MagicMock, limit: MagicMock, memory: MagicMock
    ) -> None:
        memory.return_value.available = 5 * 1024**3
        for value, allowed in (
            ("2", True),
            ("3", False),
            ("0", True),
            ("-1", False),
            ("", False),
            ("invalid", False),
        ):
            with self.subTest(value=value), patch.dict(
                "os.environ", {"STRESS_NG_PINMEM_HEADROOM_GIB": value}
            ):
                cycle.reset_mock()
                self.assertEqual(
                    stress_memory(Namespace(pinmem_gib=3)), int(not allowed)
                )
                if allowed:
                    cycle.assert_called_with(3 * 1024**3)
                else:
                    cycle.assert_not_called()


class TestMemoryFunctions(unittest.TestCase):
    @patch("stress_ng_test.run")
    def test_num_numa_nodes_success(self, run_mock):
        run_mock.return_value = MagicMock()
        run_mock.return_value.stdout = b"available: 2 nodes (0-1)"
        self.assertEqual(num_numa_nodes(), 2)

    @patch("stress_ng_test.run", side_effect=OSError)
    def test_num_numa_nodes_failure(self, run_mock):
        self.assertEqual(num_numa_nodes(), 1)

    @patch("psutil.swap_memory", return_value=MagicMock(total=1))
    def test_swap_space_ok_success(self, psutil_swap_memory_mock):
        self.assertTrue(swap_space_ok(0))

    @patch("stress_ng_test.run")
    @patch("os.chmod")
    @patch("stress_ng_test.open", new_callable=mock_open)
    @patch("stress_ng_test.range", return_value=[0])
    @patch(
        "psutil.swap_memory",
        side_effect=[MagicMock(total=0), MagicMock(total=1073741824)],
    )
    def test_swap_space_ok_create_swap(
        self,
        psutil_swap_memory_mock,
        open_mock,
        range_mock,
        os_chmod_mock,
        run_mock,
    ):
        self.assertTrue(swap_space_ok(1))

    @patch("stress_ng_test.run")
    @patch("os.chmod")
    @patch("stress_ng_test.open", side_effect=OSError)
    @patch("psutil.swap_memory", return_value=MagicMock(total=0))
    def test_swap_space_ok_remove_swap(
        self, psutil_swap_memory_mock, open_mock, os_chmod_mock, run_mock
    ):
        self.assertFalse(swap_space_ok(1))


@patch("stress_ng_test.StressNg")
@patch("stress_ng_test.num_numa_nodes", return_value=1)
@patch("stress_ng_test.swap_space_ok", return_value=True)
@patch("stress_ng_test.psutil.virtual_memory")
class TestStressMemoryRuntime(unittest.TestCase):
    def _vrt_timeouts(self, mem_gib, stress_ng_mock, virtual_memory_mock):
        virtual_memory_mock.return_value.total = mem_gib * 1024**3
        stress_ng_mock.return_value.run.return_value = 0
        args = Namespace(
            pinmem_gib=None,
            base_time=300,
            time_per_gig=10,
            swap_size=0,
            oom_avoid_bytes=None,
            keep_swap=True,
        )
        stress_memory(args)
        return {
            call[1]["sng_timeout"]
            for call in stress_ng_mock.call_args_list
            if call[1]["sng_timeout"] != args.base_time
        }

    def test_vrt_below_limit_is_calculated(
        self, virtual_memory_mock, swap_mock, numa_mock, stress_ng_mock
    ):
        timeouts = self._vrt_timeouts(64, stress_ng_mock, virtual_memory_mock)
        self.assertEqual(timeouts, {300 + 64 * 10})

    def test_vrt_above_limit_is_capped(
        self, virtual_memory_mock, swap_mock, numa_mock, stress_ng_mock
    ):
        timeouts = self._vrt_timeouts(
            2048, stress_ng_mock, virtual_memory_mock
        )
        self.assertEqual(timeouts, {MAX_VRT_SECONDS})


@patch("os.geteuid", return_value=0)
@patch("shutil.which", return_value="/usr/bin/stress-ng")
class TestMainFunction(unittest.TestCase):
    @patch("sys.argv", ["stress_ng_test.py", "cpu"])
    def test_main_no_stress_ng(self, shutil_which_mock, os_geteuid_mock):
        shutil_which_mock.return_value = None
        self.assertEqual(main(), 1)

    @patch("sys.argv", ["stress_ng_test.py", "cpu"])
    def test_main_not_root(self, shutil_which_mock, os_geteuid_mock):
        os_geteuid_mock.return_value = 1000
        self.assertEqual(main(), 1)

    @patch("stress_ng_test.check_output", side_effect=FileNotFoundError)
    @patch("sys.argv", ["stress_ng_test.py", "cpu"])
    def test_main_stress_ng_not_found(
        self, shutil_which_mock, os_geteuid_mock, check_output_mock
    ):
        self.assertEqual(main(), 1)

    @patch("stress_ng_test.check_output", side_effect=TimeoutExpired(b"", 1))
    @patch("sys.argv", ["stress_ng_test.py", "cpu"])
    def test_main_timeout(
        self, shutil_which_mock, os_geteuid_mock, check_output_mock
    ):
        self.assertEqual(main(), 1)

    @patch("stress_ng_test.check_output", side_effect=KeyboardInterrupt)
    @patch("sys.argv", ["stress_ng_test.py", "cpu"])
    def test_main_keyboard_interrupt(
        self, shutil_which_mock, os_geteuid_mock, check_output_mock
    ):
        self.assertEqual(main(), 1)

    @patch(
        "stress_ng_test.check_output",
        side_effect=CalledProcessError(1, b"", b""),
    )
    @patch("sys.argv", ["stress_ng_test.py", "cpu"])
    def test_main_stress_ng_error(
        self, shutil_which_mock, os_geteuid_mock, check_output_mock
    ):
        self.assertEqual(main(), 1)

    @patch("stress_ng_test.check_output")
    @patch("sys.argv", ["stress_ng_test.py", "cpu"])
    def test_main_stress_cpu_success(
        self, shutil_which_mock, os_geteuid_mock, check_output_mock
    ):
        self.assertEqual(main(), 0)

    @patch("os.remove")
    @patch("stress_ng_test.check_output")
    @patch("stress_ng_test.num_numa_nodes", return_value=1)
    @patch("stress_ng_test.swap_space_ok", return_value=True)
    @patch("sys.argv", ["stress_ng_test.py", "memory"])
    def test_main_stress_memory_success(
        self,
        shutil_which_mock,
        os_geteuid_mock,
        swap_space_ok_mock,
        num_numa_nodes_mock,
        check_output_mock,
        remove_mock,
    ):
        self.assertEqual(main(), 0)

    @patch("os.remove")
    @patch("stress_ng_test.check_output")
    @patch("stress_ng_test.num_numa_nodes", return_value=2)
    @patch("stress_ng_test.swap_space_ok", return_value=True)
    @patch("sys.argv", ["stress_ng_test.py", "memory"])
    def test_main_stress_memory_more_numa_nodes(
        self,
        shutil_which_mock,
        os_geteuid_mock,
        swap_space_ok_mock,
        num_numa_nodes_mock,
        check_output_mock,
        remove_mock,
    ):
        self.assertEqual(main(), 0)

    @patch("os.remove")
    @patch("stress_ng_test.Popen")
    @patch(
        "stress_ng_test.my_swap",
        return_value="/swap-df8a2b5f-d624-4e06-81bd-ec5e31aa213f",
    )
    @patch("stress_ng_test.check_output")
    @patch("stress_ng_test.num_numa_nodes", return_value=1)
    @patch("stress_ng_test.swap_space_ok", return_value=True)
    @patch("sys.argv", ["stress_ng_test.py", "memory"])
    def test_main_stress_memory_delete_swap(
        self,
        shutil_which_mock,
        os_geteuid_mock,
        swap_space_ok_mock,
        num_numa_nodes_mock,
        check_output_mock,
        my_swap_mock,
        popen_mock,
        os_remove_mock,
    ):
        self.assertEqual(main(), 0)

    @patch("stress_ng_test.swap_space_ok", return_value=False)
    @patch("sys.argv", ["stress_ng_test.py", "memory"])
    def test_main_stress_memory_not_enough_swap(
        self, shutil_which_mock, os_geteuid_mock, swap_space_ok_mock
    ):
        self.assertEqual(main(), 1)

    @patch("shutil.rmtree")
    @patch("stress_ng_test.check_output")
    @patch(
        "stress_ng_test.Disk",
        return_value=MagicMock(
            is_block_device=MagicMock(return_value=True),
            mount_filesystem=MagicMock(return_value=True),
        ),
    )
    @patch("sys.argv", ["stress_ng_test.py", "disk", "--device", "/dev/sda"])
    def test_main_stress_disk_success(
        self,
        shutil_which_mock,
        os_geteuid_mock,
        disk_mock,
        check_output_mock,
        rmtree_mock,
    ):
        self.assertEqual(main(), 0)

    @patch("shutil.rmtree")
    @patch("stress_ng_test.check_output")
    @patch(
        "stress_ng_test.Disk",
        return_value=MagicMock(
            is_block_device=MagicMock(return_value=True),
            mount_filesystem=MagicMock(return_value=True),
        ),
    )
    @patch("sys.argv", ["stress_ng_test.py", "disk", "--device", "sda"])
    def test_main_stress_disk_partial_name_success(
        self,
        shutil_which_mock,
        os_geteuid_mock,
        disk_mock,
        check_output_mock,
        rmtree_mock,
    ):
        self.assertEqual(main(), 0)

    @patch(
        "stress_ng_test.Disk",
        return_value=MagicMock(
            is_block_device=MagicMock(return_value=True),
            mount_filesystem=MagicMock(return_value=True),
        ),
    )
    @patch(
        "sys.argv",
        ["stress_ng_test.py", "disk", "--device", "/dev/sda", "--simulate"],
    )
    def test_main_stress_disk_simulate_success(
        self, shutil_which_mock, os_geteuid_mock, disk_mock
    ):
        self.assertEqual(main(), 0)

    @patch(
        "stress_ng_test.Disk",
        return_value=MagicMock(is_block_device=MagicMock(return_value=False)),
    )
    @patch("sys.argv", ["stress_ng_test.py", "disk", "--device", "/dev/sda"])
    def test_main_stress_disk_not_a_block_device(
        self, shutil_which_mock, os_geteuid_mock, disk_mock
    ):
        self.assertEqual(main(), 1)

    @patch(
        "stress_ng_test.Disk",
        return_value=MagicMock(
            is_block_device=MagicMock(return_value=True),
            mount_filesystem=MagicMock(return_value=False),
        ),
    )
    @patch("sys.argv", ["stress_ng_test.py", "disk", "--device", "/dev/sda"])
    def test_main_stress_disk_fail_mount(
        self, shutil_which_mock, os_geteuid_mock, disk_mock
    ):
        self.assertEqual(main(), 1)

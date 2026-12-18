#!/usr/bin/env python3
# This file is part of Checkbox.
#
# Copyright 2026 Canonical Ltd.
# Written by:
#   Isaac Yang <isaac.yang@canonical.com>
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

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import cuda_samples


def make_tree(root, samples, binary_at=None):
    """Create a fake cuda-samples tree.

    samples: list of (category, name); binary_at: callable mapping
    (category, name) to the binary path to create, or None.
    """
    for category, name in samples:
        os.makedirs(
            os.path.join(root, "Samples", category, name), exist_ok=True
        )
        path = binary_at(category, name) if binary_at else None
        if path:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as stream:
                stream.write("#!/bin/sh\n")
            os.chmod(path, 0o755)


class ResolveRootTests(unittest.TestCase):
    def test_env_path_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, [("0_Introduction", "deviceQuery")])
            with patch.dict(os.environ, {"CUDA_SAMPLES_PATH": tmp}):
                self.assertEqual(
                    cuda_samples.resolve_root(), os.path.realpath(tmp)
                )

    def test_explicit_path_wins_over_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, [("0_Introduction", "deviceQuery")])
            with patch.dict(os.environ, {"CUDA_SAMPLES_PATH": "/nonexistent"}):
                self.assertEqual(
                    cuda_samples.resolve_root(tmp), os.path.realpath(tmp)
                )

    def test_no_tree_raises_with_candidates(self):
        with patch.dict(os.environ, {"CUDA_SAMPLES_PATH": "/nonexistent"}):
            with patch.object(cuda_samples.glob, "glob", return_value=[]):
                with self.assertRaises(SystemExit) as ctx:
                    cuda_samples.resolve_root()
        self.assertIn("/nonexistent", str(ctx.exception))
        self.assertIn("prebuilt-only", str(ctx.exception))
        # An explicit CUDA_SAMPLES_PATH is authoritative: no silent
        # fallback to the default roots.
        self.assertNotIn(cuda_samples.CLASSIC_DEFAULT_ROOT, str(ctx.exception))


class DiscoveryTests(unittest.TestCase):
    def test_discover_and_find_binary_all_layouts(self):
        layouts = {
            # Makefile era, binary in the sample dir
            ("0_Introduction", "deviceQuery"): lambda root: os.path.join(
                root,
                "Samples",
                "0_Introduction",
                "deviceQuery",
                "deviceQuery",
            ),
            # Makefile era, binary only in the release dir
            ("1_Utilities", "bandwidthTest"): lambda root: os.path.join(
                root,
                "bin",
                "x86_64",
                "linux",
                "release",
                "bandwidthTest",
            ),
            # cmake era
            ("3_CUDA_Features", "cdpSimplePrint"): lambda root: os.path.join(
                root,
                "build",
                "Samples",
                "3_CUDA_Features",
                "cdpSimplePrint",
                "cdpSimplePrint",
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                list(layouts) + [("2_Concepts_and_Techniques", "notBuilt")],
                binary_at=lambda c, n: (
                    layouts[(c, n)](tmp) if (c, n) in layouts else None
                ),
            )
            with patch.object(
                cuda_samples.platform, "machine", return_value="x86_64"
            ):
                found = {
                    (category, name): cuda_samples.find_binary(
                        tmp, category, name
                    )
                    for category, name in cuda_samples.discover_samples(tmp)
                }
        self.assertEqual(len(found), 4)
        for key, layout in layouts.items():
            self.assertEqual(found[key], layout(tmp))
        self.assertIsNone(found[("2_Concepts_and_Techniques", "notBuilt")])

    def test_nested_platform_category(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [
                    ("0_Introduction", "deviceQuery"),
                    ("8_Platform_Specific/Tegra", "cuDLAHybridMode"),
                ],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            samples = list(cuda_samples.discover_samples(tmp))
            self.assertIn(
                ("8_Platform_Specific/Tegra", "cuDLAHybridMode"), samples
            )
            # The platform dir itself is not a sample.
            self.assertNotIn(("8_Platform_Specific", "Tegra"), samples)
            self.assertTrue(
                cuda_samples.find_binary(
                    tmp, "8_Platform_Specific/Tegra", "cuDLAHybridMode"
                )
            )

    def test_snap_root_is_a_candidate(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(
                cuda_samples.glob,
                "glob",
                return_value=["/snap/tegra-samples/current/cuda-samples"],
            ) as glob_mock:
                self.assertEqual(
                    cuda_samples.candidate_roots(),
                    [
                        cuda_samples.CLASSIC_DEFAULT_ROOT,
                        "/snap/tegra-samples/current/cuda-samples",
                    ],
                )
        glob_mock.assert_called_once_with(cuda_samples.SNAP_ROOT_GLOB)

    def test_build_machinery_dirs_are_not_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [
                    ("0_Introduction", "deviceQuery"),
                    # in-source cmake build drops these everywhere
                    ("0_Introduction", "CMakeFiles"),
                    ("CMakeFiles", "3.28.3"),
                    ("0_Introduction", ".vs"),
                ],
            )
            self.assertEqual(
                list(cuda_samples.discover_samples(tmp)),
                [("0_Introduction", "deviceQuery")],
            )

    def test_non_executable_is_not_a_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(
                tmp, "Samples", "0_Introduction", "deviceQuery", "deviceQuery"
            )
            make_tree(
                tmp,
                [("0_Introduction", "deviceQuery")],
                binary_at=lambda c, n: path,
            )
            os.chmod(path, 0o644)
            self.assertIsNone(
                cuda_samples.find_binary(tmp, "0_Introduction", "deviceQuery")
            )


class ExcludeTests(unittest.TestCase):
    def _load(self, payload):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as stream:
            json.dump(payload, stream)
            stream.flush()
            with patch.dict(
                os.environ, {"CUDA_SAMPLES_EXCLUDE_FILE": stream.name}
            ):
                return cuda_samples.load_excludes()

    def test_valid_file(self):
        excludes = self._load(
            {"excludes": [{"name": "simpleGLES", "reason": "headless"}]}
        )
        self.assertEqual(
            cuda_samples.exclude_reason(
                excludes, "5_Domain_Specific", "simpleGLES"
            ),
            "headless",
        )
        self.assertIsNone(
            cuda_samples.exclude_reason(
                excludes, "0_Introduction", "deviceQuery"
            )
        )

    def test_category_qualified_entry(self):
        excludes = [{"name": "simple", "category": "7_libNVVM", "reason": "x"}]
        self.assertEqual(
            cuda_samples.exclude_reason(excludes, "7_libNVVM", "simple"), "x"
        )
        self.assertIsNone(
            cuda_samples.exclude_reason(excludes, "0_Introduction", "simple")
        )

    def test_invalid_shape_raises(self):
        for payload in (
            [],
            {"excludes": [{"name": "x"}]},
            # unknown key (e.g. a typo for 'category')
            {"excludes": [{"name": "x", "reason": "y", "categorey": "z"}]},
            # non-string values must be rejected, not silently ignored
            {"excludes": [{"name": "x", "reason": "y", "category": 7}]},
            {"excludes": [{"name": 3, "reason": "y"}]},
        ):
            with self.assertRaises(SystemExit):
                self._load(payload)

    def test_explicit_missing_file_raises(self):
        with patch.dict(
            os.environ, {"CUDA_SAMPLES_EXCLUDE_FILE": "/nonexistent.json"}
        ):
            with self.assertRaises(SystemExit):
                cuda_samples.load_excludes()

    def test_missing_default_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PLAINBOX_PROVIDER_DATA": tmp}
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(cuda_samples.load_excludes(), [])

    def test_shipped_default_validates(self):
        data_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
        )
        with patch.dict(
            os.environ, {"PLAINBOX_PROVIDER_DATA": data_dir}, clear=True
        ):
            excludes = cuda_samples.load_excludes()
        names = [entry["name"] for entry in excludes]
        # The default excludes no real test: only ptxgen, a tool that
        # needs an input file. Display samples are in the no-gui
        # list; multi-GPU samples waive themselves at run time.
        self.assertEqual(names, ["ptxgen"])

    def test_shipped_no_gui_list_via_bare_name(self):
        data_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
        )
        env = {
            "PLAINBOX_PROVIDER_DATA": data_dir,
            "CUDA_SAMPLES_EXCLUDE_FILE": "exclude_jobs.no-gui.json",
        }
        with patch.dict(os.environ, env, clear=True):
            names = [e["name"] for e in cuda_samples.load_excludes()]
        self.assertIn("simpleGLES", names)
        self.assertIn("ptxgen", names)
        self.assertNotIn("simpleCUFFT_MGPU", names)

    def test_bare_name_without_provider_data_raises(self):
        env = {"CUDA_SAMPLES_EXCLUDE_FILE": "exclude_jobs.no-gui.json"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(SystemExit):
                cuda_samples.load_excludes()

    def _write_lists(self, data_dir, files):
        os.makedirs(os.path.join(data_dir, "cuda"), exist_ok=True)
        for name, payload in files.items():
            with open(os.path.join(data_dir, "cuda", name), "w") as stream:
                json.dump(payload, stream)

    def _load_from(self, data_dir, name):
        env = {
            "PLAINBOX_PROVIDER_DATA": data_dir,
            "CUDA_SAMPLES_EXCLUDE_FILE": name,
        }
        with patch.dict(os.environ, env, clear=True):
            return cuda_samples.load_excludes()

    def test_include_merges_base_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_lists(
                tmp,
                {
                    "base.json": {"excludes": [{"name": "a", "reason": "r1"}]},
                    "project.json": {
                        "include": "base.json",
                        "excludes": [{"name": "b", "reason": "r2"}],
                    },
                },
            )
            names = [e["name"] for e in self._load_from(tmp, "project.json")]
        self.assertEqual(names, ["a", "b"])

    def test_nested_include_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_lists(
                tmp,
                {
                    "base.json": {"include": "x.json", "excludes": []},
                    "project.json": {
                        "include": "base.json",
                        "excludes": [],
                    },
                },
            )
            with self.assertRaises(SystemExit) as ctx:
                self._load_from(tmp, "project.json")
        self.assertIn("nested include", str(ctx.exception))

    def test_duplicate_across_include_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_lists(
                tmp,
                {
                    "base.json": {"excludes": [{"name": "a", "reason": "r1"}]},
                    "project.json": {
                        "include": "base.json",
                        "excludes": [{"name": "a", "reason": "r2"}],
                    },
                },
            )
            with self.assertRaises(SystemExit) as ctx:
                self._load_from(tmp, "project.json")
        self.assertIn("already covered", str(ctx.exception))

    def test_category_overlap_across_include_raises(self):
        # A category-less base entry matches every category of that
        # name; a qualified own entry would be silently shadowed.
        with tempfile.TemporaryDirectory() as tmp:
            self._write_lists(
                tmp,
                {
                    "base.json": {"excludes": [{"name": "x", "reason": "r1"}]},
                    "project.json": {
                        "include": "base.json",
                        "excludes": [
                            {
                                "name": "x",
                                "category": "1_Utilities",
                                "reason": "r2",
                            }
                        ],
                    },
                },
            )
            with self.assertRaises(SystemExit) as ctx:
                self._load_from(tmp, "project.json")
        self.assertIn("already covered", str(ctx.exception))

    def test_same_name_different_categories_is_allowed(self):
        # Two different samples sharing a leaf name are two entries.
        with tempfile.TemporaryDirectory() as tmp:
            self._write_lists(
                tmp,
                {
                    "base.json": {
                        "excludes": [
                            {
                                "name": "simple",
                                "category": "7_libNVVM",
                                "reason": "r1",
                            }
                        ]
                    },
                    "project.json": {
                        "include": "base.json",
                        "excludes": [
                            {
                                "name": "simple",
                                "category": "0_Introduction",
                                "reason": "r2",
                            }
                        ],
                    },
                },
            )
            self.assertEqual(len(self._load_from(tmp, "project.json")), 2)

    def test_include_with_path_separator_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_lists(
                tmp,
                {
                    "project.json": {
                        "include": "../evil.json",
                        "excludes": [],
                    }
                },
            )
            with self.assertRaises(SystemExit) as ctx:
                self._load_from(tmp, "project.json")
        self.assertIn("bare name", str(ctx.exception))

    def test_unknown_top_level_key_raises(self):
        # Catches typos like "inclde" instead of silently ignoring.
        with tempfile.TemporaryDirectory() as tmp:
            self._write_lists(
                tmp, {"project.json": {"inclde": "x", "excludes": []}}
            )
            with self.assertRaises(SystemExit) as ctx:
                self._load_from(tmp, "project.json")
        self.assertIn("unknown top-level keys", str(ctx.exception))

    @patch("cuda_samples.subprocess.Popen")
    def test_run_exit_2_without_waive_message_fails(self, popen):
        # e.g. an NPP sample that cannot find its input file also
        # exits with the waive code: that must stay a failure.
        popen.return_value.wait.return_value = cuda_samples.EXIT_WAIVED
        popen.return_value.stdout = io.StringIO(
            "teapot_512x512_8u.raw file not found.. exiting\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [("4_CUDA_Libraries", "watershedSegmentationNPP")],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            with patch("sys.stdout", new_callable=io.StringIO) as stdout:
                self.assertEqual(
                    cuda_samples.main(
                        [
                            "--path",
                            tmp,
                            "run",
                            "4_CUDA_Libraries",
                            "watershedSegmentationNPP",
                        ]
                    ),
                    cuda_samples.EXIT_WAIVED,
                )
        self.assertIn("counted as failed", stdout.getvalue())
        self.assertIn("file not found", stdout.getvalue())

    @patch("cuda_samples.subprocess.Popen")
    def test_run_waived_sample_passes_with_a_note(self, popen):
        popen.return_value.wait.return_value = cuda_samples.EXIT_WAIVED
        popen.return_value.stdout = io.StringIO(
            "Two GPUs are required to run simpleCUFFT_MGPU sample code\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [("0_Introduction", "simpleP2P")],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            with patch("sys.stdout", new_callable=io.StringIO) as stdout:
                self.assertEqual(
                    cuda_samples.main(
                        ["--path", tmp, "run", "0_Introduction", "simpleP2P"]
                    ),
                    0,
                )
        self.assertIn("waived itself", stdout.getvalue())


class CppLayoutTests(unittest.TestCase):
    """cuda-samples >= v13.4 keeps the samples in cpp/, not Samples/."""

    def test_cpp_tree_is_resolved_discovered_and_run_from_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = os.path.join(
                tmp, "build", "cpp", "0_Introduction", "vectorAdd", "vectorAdd"
            )
            os.makedirs(
                os.path.join(tmp, "cpp", "0_Introduction", "vectorAdd")
            )
            os.makedirs(os.path.dirname(binary))
            with open(binary, "w") as stream:
                stream.write("#!/bin/sh\n")
            os.chmod(binary, 0o755)
            self.assertEqual(
                cuda_samples.resolve_root(tmp), os.path.realpath(tmp)
            )
            self.assertEqual(
                list(cuda_samples.discover_samples(tmp)),
                [("0_Introduction", "vectorAdd")],
            )
            self.assertEqual(
                cuda_samples.find_binary(tmp, "0_Introduction", "vectorAdd"),
                binary,
            )
            sandbox, run_dir = cuda_samples.make_sandbox(
                tmp, "0_Introduction", "vectorAdd", binary
            )
            try:
                self.assertEqual(
                    run_dir,
                    os.path.join(
                        sandbox, "cpp", "0_Introduction", "vectorAdd"
                    ),
                )
                self.assertTrue(
                    os.path.exists(os.path.join(run_dir, "vectorAdd"))
                )
            finally:
                shutil.rmtree(sandbox)


class VersionTests(unittest.TestCase):
    def test_parse_tag(self):
        self.assertEqual(cuda_samples.parse_tag("v12.5"), (12, 5))
        self.assertEqual(cuda_samples.parse_tag("12.5"), (12, 5))
        self.assertEqual(cuda_samples.parse_tag("v13.2update"), (13, 2))
        self.assertEqual(cuda_samples.parse_tag("v12.5-3-gabc"), (12, 5))
        self.assertIsNone(cuda_samples.parse_tag("master"))

    @patch("cuda_samples.subprocess.check_output")
    def test_cuda_version(self, check_output):
        check_output.return_value = (
            "| NVIDIA-SMI 540.5.0  Driver Version: 540.5.0"
            "  CUDA Version: 12.6     |"
        )
        self.assertEqual(cuda_samples.cuda_version(), (12, 6))

    @patch("cuda_samples.subprocess.check_output")
    def test_cuda_version_unparseable_raises(self, check_output):
        check_output.return_value = "garbage"
        with self.assertRaises(SystemExit):
            cuda_samples.cuda_version()

    @patch("cuda_samples.cuda_version", return_value=(12, 6))
    @patch("cuda_samples._git")
    def test_version_match_ok(self, git, _version):
        git.side_effect = ["v12.5", "v12.5\nv13.0\nv9.2"]
        cuda_samples.check_version_match("/tree")

    @patch("cuda_samples.cuda_version", return_value=(12, 6))
    @patch("cuda_samples._git")
    def test_version_mismatch_raises(self, git, _version):
        git.side_effect = ["v13.0-3-gabc", "v12.5\nv13.0\nv9.2"]
        with self.assertRaises(SystemExit) as ctx:
            cuda_samples.check_version_match("/tree")
        self.assertIn("expected v12.5", str(ctx.exception))

    @patch("cuda_samples._git")
    def test_non_git_tree_is_skipped_with_reason(self, git):
        git.side_effect = RuntimeError("not a git repository")
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cuda_samples.check_version_match("/tree")
        self.assertIn("skipping the version match", stdout.getvalue())
        # The underlying git error is surfaced for triage, not hidden.
        self.assertIn("not a git repository", stdout.getvalue())

    @patch("cuda_samples._git")
    def test_broken_git_checkout_fails_readiness(self, git):
        # A tree WITH .git must not silently skip the check.
        git.side_effect = RuntimeError("fatal: bad object HEAD")
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, ".git"))
            with self.assertRaises(SystemExit) as ctx:
                cuda_samples.check_version_match(tmp)
        self.assertIn("bad object HEAD", str(ctx.exception))

    @patch("cuda_samples.cuda_version", return_value=(13, 0))
    @patch("cuda_samples._git")
    def test_tag_incomplete_clone_prints_inconclusive_note(
        self, git, _version
    ):
        # current == newest tag in the clone but < CUDA version: a
        # --single-branch clone cannot prove there is no newer tag.
        git.side_effect = ["v12.5", "v12.5\nv9.2"]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cuda_samples.check_version_match("/tree")
        self.assertIn("inconclusive", stdout.getvalue())

    @patch("cuda_samples.subprocess.run")
    def test_git_uses_safe_directory(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = "v12.5\n"
        cuda_samples._git("/tree", "describe", "--tags")
        argv = run.call_args[0][0]
        self.assertEqual(
            argv[:5], ["git", "-c", "safe.directory=/tree", "-C", "/tree"]
        )

    @patch("cuda_samples.cuda_version", return_value=(9, 0))
    @patch("cuda_samples._git")
    def test_no_tag_below_cuda_version_raises(self, git, _version):
        git.side_effect = ["v12.5", "v12.5\nv13.0"]
        with self.assertRaises(SystemExit) as ctx:
            cuda_samples.check_version_match("/tree")
        self.assertIn("<= CUDA version 9.0", str(ctx.exception))


class CommandTests(unittest.TestCase):
    def test_list_emits_skip_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [
                    ("0_Introduction", "deviceQuery"),
                    ("5_Domain_Specific", "simpleGLES"),
                    ("6_Performance", "notBuiltSample"),
                ],
                binary_at=lambda c, n: (
                    None
                    if n == "notBuiltSample"
                    else os.path.join(tmp, "Samples", c, n, n)
                ),
            )
            excludes = [{"name": "simpleGLES", "reason": "headless"}]
            with patch.object(
                cuda_samples, "load_excludes", return_value=excludes
            ):
                with patch("sys.stdout", new_callable=io.StringIO) as stdout:
                    cuda_samples.main(["--path", tmp, "list"])
        records = [
            dict(
                line.split(": ", 1) if ": " in line else (line[:-1], "")
                for line in block.splitlines()
            )
            for block in stdout.getvalue().strip().split("\n\n")
        ]
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["name"], "deviceQuery")
        self.assertEqual(records[0]["skip"], "False")
        self.assertEqual(records[0]["skip_reason"], "")
        self.assertTrue(records[0]["path"])
        self.assertEqual(records[1]["name"], "simpleGLES")
        self.assertEqual(records[1]["skip"], "True")
        self.assertEqual(records[1]["skip_reason"], "headless")
        # A sample that is present but not built is a visible skip too.
        self.assertEqual(records[2]["name"], "notBuiltSample")
        self.assertEqual(records[2]["skip"], "True")
        self.assertEqual(
            records[2]["skip_reason"], cuda_samples.NOT_BUILT_GENERIC
        )
        self.assertEqual(records[2]["path"], "")

    def test_not_built_reason_comes_from_the_build_output(self):
        lines = [
            "OpenGL not found - will not build sample 'nbody'",
            "Will not build sample simpleIPC - not supported on aarch64",
        ]
        self.assertEqual(
            cuda_samples.not_built_reason(lines, "simpleIPC"),
            "not built by the tree's build: Will not build sample "
            "simpleIPC - not supported on aarch64",
        )
        self.assertIn(
            "OpenGL not found", cuda_samples.not_built_reason(lines, "nbody")
        )
        self.assertIn(
            "aarch64", cuda_samples.not_built_reason(lines, "SimpleIPC")
        )
        # A name inside a longer name is not a match.
        self.assertEqual(
            cuda_samples.not_built_reason(lines, "simple"),
            cuda_samples.NOT_BUILT_GENERIC,
        )
        self.assertEqual(
            cuda_samples.not_built_reason(lines, "nbody_opengles"),
            cuda_samples.NOT_BUILT_GENERIC,
        )

    def test_load_not_built_reasons_reads_the_optional_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(cuda_samples.load_not_built_reasons(tmp), [])
            path = os.path.join(tmp, cuda_samples.NOT_BUILT_REASONS_FILE)
            with open(path, "w") as stream:
                stream.write("MPI not found - will not build 'simpleMPI'\n\n")
            self.assertEqual(
                cuda_samples.load_not_built_reasons(tmp),
                ["MPI not found - will not build 'simpleMPI'"],
            )

    def test_run_missing_binary_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, [("0_Introduction", "deviceQuery")])
            with self.assertRaises(SystemExit) as ctx:
                cuda_samples.main(
                    ["--path", tmp, "run", "0_Introduction", "deviceQuery"]
                )
        self.assertIn("No built binary", str(ctx.exception))

    @patch("cuda_samples.os.killpg")
    @patch("cuda_samples.subprocess.Popen")
    def test_run_timeout_kills_process_group(self, popen, killpg):
        proc = popen.return_value
        proc.pid = 1234
        # SIGKILL may not reap a process stuck in uninterruptible
        # sleep: the post-kill wait must be bounded and swallowed.
        proc.wait.side_effect = [
            subprocess.TimeoutExpired("deviceQuery", 300),
            subprocess.TimeoutExpired("deviceQuery", 10),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [("0_Introduction", "deviceQuery")],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            self.assertEqual(
                cuda_samples.main(
                    ["--path", tmp, "run", "0_Introduction", "deviceQuery"]
                ),
                1,
            )
        killpg.assert_called_once_with(1234, cuda_samples.signal.SIGKILL)
        self.assertTrue(popen.call_args[1]["start_new_session"])
        self.assertEqual(proc.wait.call_count, 2)
        self.assertIsNotNone(proc.wait.call_args_list[1][1].get("timeout"))

    @patch("cuda_samples.subprocess.Popen")
    def test_run_unexecutable_binary_is_readable_error(self, popen):
        popen.side_effect = OSError("Exec format error")
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [("0_Introduction", "deviceQuery")],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            with self.assertRaises(SystemExit) as ctx:
                cuda_samples.main(
                    ["--path", tmp, "run", "0_Introduction", "deviceQuery"]
                )
        self.assertIn("Cannot execute", str(ctx.exception))
        self.assertIn("deviceQuery", str(ctx.exception))

    def test_snap_run_app_only_for_snap_trees(self):
        with patch("cuda_samples.os.path.exists", return_value=True):
            self.assertEqual(
                cuda_samples.snap_run_app("/snap/my-samples/x1/cuda-samples"),
                "/snap/bin/my-samples.run",
            )
            self.assertIsNone(
                cuda_samples.snap_run_app("/opt/nvidia/cuda-samples")
            )
        # A snap that ships no run app keeps the direct execution path.
        with patch("cuda_samples.os.path.exists", return_value=False):
            self.assertIsNone(
                cuda_samples.snap_run_app("/snap/my-samples/x1/cuda-samples")
            )

    @patch("cuda_samples.subprocess.Popen")
    def test_run_snap_tree_goes_through_the_snap_app(self, popen):
        popen.return_value.wait.return_value = 0
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [("0_Introduction", "deviceQuery")],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            with patch.object(
                cuda_samples, "snap_run_app", return_value="/snap/bin/s.run"
            ):
                with patch.object(cuda_samples, "make_sandbox") as sandbox:
                    self.assertEqual(
                        cuda_samples.main(
                            [
                                "--path",
                                tmp,
                                "run",
                                "0_Introduction",
                                "deviceQuery",
                            ]
                        ),
                        0,
                    )
        sandbox.assert_not_called()
        self.assertEqual(
            popen.call_args[0][0],
            ["/snap/bin/s.run", "0_Introduction", "deviceQuery"],
        )
        self.assertIsNone(popen.call_args[1]["cwd"])

    @patch("cuda_samples.subprocess.Popen")
    def test_run_propagates_exit_code_and_uses_sandbox(self, popen):
        popen.return_value.wait.return_value = 7
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [("0_Introduction", "deviceQuery")],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            self.assertEqual(
                cuda_samples.main(
                    ["--path", tmp, "run", "0_Introduction", "deviceQuery"]
                ),
                7,
            )
            cwd = popen.call_args[1]["cwd"]
            # The sample runs in a disposable copy, NOT the tree (which
            # may be root-owned and must never be written to)...
            self.assertTrue(
                cwd.endswith(
                    os.path.join("Samples", "0_Introduction", "deviceQuery")
                )
            )
            self.assertFalse(cwd.startswith(os.path.realpath(tmp)))
        # ...and the sandbox is removed afterwards.
        self.assertFalse(os.path.exists(cwd))

    def test_make_sandbox_mirrors_tree_and_links_common(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [("4_CUDA_Libraries", "boxFilterNPP")],
                binary_at=lambda c, n: os.path.join(tmp, "Samples", c, n, n),
            )
            os.makedirs(os.path.join(tmp, "Common", "data"))
            sandbox, run_dir = cuda_samples.make_sandbox(
                tmp, "4_CUDA_Libraries", "boxFilterNPP"
            )
            try:
                # The sample dir is a writable copy at the same depth,
                # and Common resolves via the tree-shaped climb.
                self.assertTrue(
                    os.path.isfile(os.path.join(run_dir, "boxFilterNPP"))
                )
                self.assertTrue(
                    os.path.isdir(
                        os.path.join(run_dir, "..", "..", "..", "Common")
                    )
                )
            finally:
                shutil.rmtree(sandbox)

    def test_make_sandbox_overlays_out_of_source_sidecars(self):
        # An out-of-source cmake build keeps runtime sidecar files
        # (kernel .fatbin/.ptx, nvrtc header dirs) beside the binary
        # under build/; sdkFindFilePath resolves them relative to the
        # working directory, so the sandbox must carry them over.
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "Samples", "0_Introduction", "mmDrv")
            os.makedirs(source)
            with open(os.path.join(source, "mmDrv.cpp"), "w") as f:
                f.write("int main;")
            bin_dir = os.path.join(
                tmp, "build", "Samples", "0_Introduction", "mmDrv"
            )
            os.makedirs(os.path.join(bin_dir, "CMakeFiles"))
            os.makedirs(os.path.join(bin_dir, "cooperative_groups"))
            binary = os.path.join(bin_dir, "mmDrv")
            for name in ("mmDrv", "mm_kernel64.fatbin"):
                with open(os.path.join(bin_dir, name), "w") as f:
                    f.write("x")
            os.chmod(binary, 0o755)
            sandbox, run_dir = cuda_samples.make_sandbox(
                tmp, "0_Introduction", "mmDrv", binary
            )
            try:
                # Source file, sidecar file, and sidecar dir are all
                # present; the cmake build machinery is not.
                for expected in (
                    "mmDrv.cpp",
                    "mm_kernel64.fatbin",
                    "cooperative_groups",
                ):
                    self.assertTrue(
                        os.path.exists(os.path.join(run_dir, expected)),
                        expected,
                    )
                self.assertFalse(
                    os.path.exists(os.path.join(run_dir, "CMakeFiles"))
                )
            finally:
                shutil.rmtree(sandbox)

    def test_make_sandbox_in_source_binary_needs_no_overlay(self):
        # Make-era trees build the binary inside the sample source
        # dir; the overlay must be a no-op there (same directory).
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "Samples", "0_Introduction", "vecAdd")
            os.makedirs(source)
            binary = os.path.join(source, "vecAdd")
            with open(binary, "w") as f:
                f.write("x")
            os.chmod(binary, 0o755)
            sandbox, run_dir = cuda_samples.make_sandbox(
                tmp, "0_Introduction", "vecAdd", binary
            )
            try:
                self.assertTrue(
                    os.path.isfile(os.path.join(run_dir, "vecAdd"))
                )
            finally:
                shutil.rmtree(sandbox)

    def test_run_timeout_env_must_be_numeric(self):
        with patch.dict(os.environ, {"CUDA_SAMPLES_TIMEOUT": "fast"}):
            with self.assertRaises(SystemExit):
                cuda_samples.run_timeout()

    def test_no_subcommand_is_an_error(self):
        # add_subparsers(required=True) needs Python 3.7; the manual
        # check must keep behaving the same way (usage error, exit 2).
        with patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as ctx:
                cuda_samples.main([])
        self.assertEqual(ctx.exception.code, 2)

    def test_readiness_unbuilt_tree_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, [("0_Introduction", "deviceQuery")])
            with self.assertRaises(SystemExit) as ctx:
                cuda_samples.main(["--path", tmp, "readiness"])
        self.assertIn("prebuilt-only", str(ctx.exception))

    def test_readiness_mostly_unbuilt_tree_raises(self):
        # 1 built vs 2 unbuilt: the tree looks partially built.
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [
                    ("0_Introduction", "deviceQuery"),
                    ("0_Introduction", "asyncAPI"),
                    ("1_Utilities", "topologyQuery"),
                ],
                binary_at=lambda c, n: (
                    os.path.join(tmp, "Samples", c, n, n)
                    if n == "deviceQuery"
                    else None
                ),
            )
            with patch.object(cuda_samples, "load_excludes", return_value=[]):
                with self.assertRaises(SystemExit) as ctx:
                    cuda_samples.main(["--path", tmp, "readiness"])
        self.assertIn("partially built", str(ctx.exception))


class TemplateGateTests(unittest.TestCase):
    def test_yaml_requires_gate_is_per_record(self):
        """The template's skip gate must hold per record.

        Plainbox splits an unparenthesized 'a and b' requires
        expression and evaluates each side existentially across ALL
        records, which would let every excluded sample run as long as
        any runnable sample exists.  The parenthesized form is
        evaluated whole, per record.  Evaluate the actual expression
        from jobs.yaml through the real evaluator to pin this down.
        """
        try:
            from plainbox.impl.resource import Resource, ResourceExpression
        except ImportError:
            self.skipTest("plainbox not installed")
        import yaml

        jobs_yaml = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "units",
            "cuda",
            "jobs.yaml",
        )
        with open(jobs_yaml) as stream:
            line = next(
                expr.strip()
                for unit in yaml.safe_load_all(stream)
                for expr in unit.get("requires", [])
                if "cuda_samples_resource.name" in expr
            )
        self.assertTrue(
            line.startswith("(") and line.endswith(")"),
            "the requires gate must be parenthesized: {}".format(line),
        )
        expr = ResourceExpression(
            line.format(name="simpleGLES", category="5_Domain_Specific")
        )
        excluded = Resource(
            {
                "name": "simpleGLES",
                "category": "5_Domain_Specific",
                "skip": "True",
            }
        )
        runnable = Resource(
            {
                "name": "deviceQuery",
                "category": "0_Introduction",
                "skip": "False",
            }
        )
        # A runnable record elsewhere must NOT unlock the excluded job.
        self.assertFalse(expr.evaluate([excluded, runnable]))
        not_excluded = Resource(
            {
                "name": "simpleGLES",
                "category": "5_Domain_Specific",
                "skip": "False",
            }
        )
        self.assertTrue(expr.evaluate([not_excluded, runnable]))


if __name__ == "__main__":
    unittest.main()

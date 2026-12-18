# This file is part of Checkbox.
#
# Copyright 2023 Canonical Ltd.
# Written by:
#   Massimiliano Girardi <massimiliano.girardi@canonical.com>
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

import textwrap
import datetime
import json

from functools import partial
from unittest import TestCase

from unittest.mock import patch, Mock, MagicMock, mock_open, call

from io import StringIO

from plainbox.impl.unit.job import JobDefinition
from plainbox.impl.unit.parametric_template import ParametricTemplateUnit
from plainbox.impl.unit.template import TemplateUnit

from checkbox_ng.launcher.subcommands import (
    Run,
    Expand,
    Launcher,
    ListBootstrapped,
    List,
    Show,
    IncompatibleJobError,
    ResumeInstead,
    GoBack,
    IJobResult,
    request_comment,
    generate_resume_candidate_description,
    get_testplan_id_by_id,
    print_objs,
)


class TestParametricTemplateCommands(TestCase):
    def setUp(self):
        self.provider = Mock(
            namespace="com.canonical.plainbox",
            gettext_domain=None,
            get_translated_data=Mock(side_effect=lambda text: text),
        )
        self.provider.name = "com.canonical.plainbox:inline"
        self.template = ParametricTemplateUnit(
            {
                "unit": "parametric template",
                "template-id": "inline",
                "parameters": [{"name": "first"}, {"name": "second"}],
                "id": "test-{name}",
                "summary": "Test {name}",
                "plugin": "shell",
                "command": "echo {name}",
            },
            provider=self.provider,
        )
        self.jobs = self.template.instantiate_jobs()
        self.provider.unit_list = [self.template] + self.jobs
        self.sa = Mock(
            get_selected_providers=Mock(return_value=[self.provider]),
            get_test_plans=Mock(return_value=["plan"]),
            get_static_todo_list=Mock(
                return_value=[job.id for job in self.jobs]
            ),
            get_dynamic_todo_list=Mock(return_value=[]),
            get_job=Mock(
                side_effect=lambda job_id: next(
                    job for job in self.jobs if job.id == job_id
                )
            ),
            get_job_state=Mock(
                return_value=Mock(effective_certification_status="non-blocker")
            ),
            _context=Mock(
                state=Mock(unit_list=self.provider.unit_list),
                unit_list=self.provider.unit_list,
                _test_plan_list=[Mock()],
            ),
        )
        self.ctx = Mock(
            sa=self.sa,
            args=Mock(
                TEST_PLAN="plan",
                exact=False,
                format="json",
                GROUP="all-jobs",
                attrs=False,
            ),
        )

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.TestPlanUnitSupport")
    @patch("checkbox_ng.launcher.subcommands.select_units")
    def test_expand_concrete_definitions_and_source(
        self, select_units, support, stdout
    ):
        select_units.return_value = self.provider.unit_list
        support.return_value.override_list = []
        Expand().invoked(self.ctx)
        definitions = json.loads(stdout.getvalue())
        jobs = [unit for unit in definitions if unit["unit"] == "job"]
        templates = [
            unit
            for unit in definitions
            if unit["unit"] == "parametric template"
        ]
        self.assertEqual(len(jobs), 2)
        self.assertEqual(len(templates), 1)
        self.assertEqual(
            [unit["command"] for unit in jobs],
            ["echo first", "echo second"],
        )
        self.assertEqual(
            templates[0]["id"], "com.canonical.plainbox::test-{name}"
        )

    @patch("sys.stdout", new_callable=StringIO)
    def test_list_concrete_definitions_and_source(self, stdout):
        self.ctx.args.format = "{unit_type}: {full_id} {summary}\\n"
        List().invoked(self.ctx)
        output = stdout.getvalue()
        self.assertIn(
            "job: com.canonical.plainbox::test-first Test first", output
        )
        self.assertIn(
            "job: com.canonical.plainbox::test-second Test second", output
        )
        self.assertIn("com.canonical.plainbox::inline Test {name}", output)

    @patch("sys.stdout", new_callable=StringIO)
    def test_list_json_concrete_jobs_and_source(self, stdout):
        self.ctx.args.attrs = True
        List().invoked(self.ctx)
        objects = json.loads(stdout.getvalue())
        jobs = [obj for obj in objects if obj["unit"] == "job"]
        templates = [
            obj for obj in objects if obj["unit"] == "parametric template"
        ]
        self.assertEqual(len(jobs), 2)
        self.assertEqual(len(templates), 1)
        self.assertEqual(
            {job["id"]: job["command"] for job in jobs},
            {
                "com.canonical.plainbox::test-first": "echo first",
                "com.canonical.plainbox::test-second": "echo second",
            },
        )
        self.assertEqual(
            templates[0]["template_id"], "com.canonical.plainbox::inline"
        )
        self.assertEqual(
            templates[0]["id"], "com.canonical.plainbox::test-{name}"
        )

    @patch("sys.stdout", new_callable=StringIO)
    def test_show_concrete_definition(self, stdout):
        self.ctx.args.IDs = ["test-first"]
        Show().invoked(self.ctx)
        self.assertIn("id: test-first", stdout.getvalue())
        self.assertIn("summary: Test first", stdout.getvalue())
        self.assertIn("command: echo first", stdout.getvalue())
        self.assertNotIn("parameters:", stdout.getvalue())

    @patch("sys.stdout", new_callable=StringIO)
    def test_show_source_unchanged(self, stdout):
        source = "unit: parametric template\nid: test-{name}\ncommand: echo {name}\n"
        obj = Mock(
            _impl=self.template,
            attrs={"origin": "/path/to/inline.yaml:1-3"},
        )
        with patch("builtins.open", mock_open(read_data=source)):
            Show()._print_obj(obj)
        self.assertIn(source, stdout.getvalue())

    @patch("sys.stdout", new_callable=StringIO)
    def test_list_parametric_sources(self, stdout):
        self.ctx.args.GROUP = "parametric template"
        self.ctx.args.format = None
        List().invoked(self.ctx)
        self.assertEqual(
            stdout.getvalue(),
            "parametric template 'com.canonical.plainbox::inline'\n",
        )

    @patch("checkbox_ng.launcher.subcommands.Show._print_obj")
    def test_show_source_by_template_id(self, print_obj):
        self.ctx.args.IDs = ["inline"]
        Show().invoked(self.ctx)
        self.assertIs(print_obj.call_args[0][0]._impl, self.template)

    @patch("sys.stdout", new_callable=StringIO)
    def test_list_bootstrapped_concrete_jobs(self, stdout):
        ListBootstrapped().invoked(self.ctx)
        jobs = json.loads(stdout.getvalue())
        self.assertEqual(
            [job["id"] for job in jobs], ["test-first", "test-second"]
        )
        self.assertEqual(
            [job["command"] for job in jobs],
            ["echo first", "echo second"],
        )


class TestSharedFunctions(TestCase):
    def make_unit_mock(self, **kwargs):
        to_r = MagicMock(**kwargs)
        try:
            # name is a kwarg of mock, so we need to set it manually
            to_r.name = kwargs["name"]
        except KeyError:
            pass
        return to_r

    def get_test_tree(self):
        # made this uniform as the function should be able to handle any valid
        # unit tree
        return self.make_unit_mock(
            group="service",
            children=[
                self.make_unit_mock(
                    group="exporter",
                    children=None,
                    name="exporter name",
                    attrs={"id": "exporter id"},
                ),
                self.make_unit_mock(
                    group="job",
                    name="job name",
                    children=None,
                    attrs={"id": "job id"},
                ),
                self.make_unit_mock(
                    group="template",
                    name="template name",
                    children=None,
                    attrs={"id": "template id"},
                ),
            ],
        )

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test_print_objs_nojson(self, mock_explorer, stdout_mock):
        mock_explorer().get_object_tree.return_value = self.get_test_tree()

        print_objs(group="job", sa=MagicMock(), show_attrs=True)
        printed = stdout_mock.getvalue()
        self.assertIn("job name", printed)
        self.assertIn("job id", printed)
        self.assertNotIn("exporter id", printed)
        self.assertNotIn("exporter id", printed)

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test_print_objs_json(self, mock_explorer, stdout_mock):
        mock_explorer().get_object_tree.return_value = self.get_test_tree()
        print_objs(
            group="job", sa=MagicMock(), show_attrs=True, json_repr=True
        )
        printed = stdout_mock.getvalue()
        self.assertIn("job name", printed)
        self.assertIn("job id", printed)
        self.assertNotIn("exporter id", printed)
        self.assertNotIn("exporter id", printed)

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test_print_objs_json_print_all(self, mock_explorer, stdout_mock):
        mock_explorer().get_object_tree.return_value = self.get_test_tree()
        print_objs(
            group=None, sa=MagicMock(), show_attrs=False, json_repr=True
        )
        printed = stdout_mock.getvalue()
        self.assertIn("job name", printed)
        self.assertNotIn(
            "job id", printed
        )  # job id is an attr, so shouldnt be here
        self.assertIn("exporter name", printed)
        self.assertNotIn("exporter id", printed)  # same for exporter id

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test_print_objs_json_print_all_jobs(self, mock_explorer, stdout_mock):
        mock_explorer().get_object_tree.return_value = self.get_test_tree()
        print_objs(
            group="all-jobs", sa=MagicMock(), show_attrs=False, json_repr=True
        )
        printed = stdout_mock.getvalue()
        self.assertIn("job name", printed)
        self.assertIn("template name", printed)
        self.assertNotIn("exporter name", printed)


class TestLauncher(TestCase):
    @patch(
        "checkbox_ng.launcher.subcommands.open",
        new_callable=mock_open,
        read_data=textwrap.dedent("""
            [launcher]
            app_id = "appid"
            app_version = 0
            session_title = "session_title"
            session_desc = "description"
            """),
    )
    def test_start_new_session_ok(self, _):
        self_mock = MagicMock()
        self_mock.is_interactive = True
        self_mock._interactively_pick_test_plan.return_value = "test plan id"
        self_mock.ctx.args.launcher = "launcher_path.conf"
        self_mock.ctx.args.message = None

        def configuration_get_value(tl_key, sl_key):
            configuration = {
                "launcher": {
                    "app_id": "appid",
                    "app_version": 0,
                    "session_title": "session_title",
                    "session_desc": "description",
                },
                "agent": {"normal_user": "ubuntu"},
                "test plan": {"forced": False, "unit": "some unit"},
            }
            return configuration[tl_key][sl_key]

        self_mock.configuration.get_value = configuration_get_value

        Launcher._start_new_session(self_mock)

    @patch("checkbox_ng.launcher.subcommands.open")
    def test_start_new_session_ok_no_launcher(self, mock_open):
        self_mock = MagicMock()
        self_mock.is_interactive = True
        self_mock._interactively_pick_test_plan.return_value = "test plan id"
        self_mock.ctx.args.launcher = "launcher_path.conf"
        self_mock.ctx.args.message = None
        mock_open.side_effect = FileNotFoundError

        def configuration_get_value(tl_key, sl_key):
            configuration = {
                "launcher": {
                    "app_id": "appid",
                    "app_version": 0,
                    "session_title": "session_title",
                    "session_desc": "description",
                },
                "agent": {"normal_user": "ubuntu"},
                "test plan": {"forced": False, "unit": "some unit"},
            }
            return configuration[tl_key][sl_key]

        self_mock.configuration.get_value = configuration_get_value

        Launcher._start_new_session(self_mock)

    @patch("checkbox_ng.launcher.subcommands.detect_restart_strategy")
    @patch("os.getenv")
    @patch("sys.argv")
    @patch("os.path.abspath")
    def test__configure_restart(
        self, abspath_mock, sys_argv_mock, mock_getenv, mock_rs
    ):
        tested_self = Mock()
        ctx_mock = Mock()
        mock_getenv.return_value = ""
        sys_argv_mock.__getitem__.return_value = "unittest"
        abspath_mock.return_value = "launcher_path"

        Launcher._configure_restart(tested_self, ctx_mock)
        (get_restart_cmd_f,) = (
            ctx_mock.sa.configure_application_restart.call_args[0]
        )
        restart_cmd = get_restart_cmd_f("session_id")
        self.assertEqual(
            restart_cmd,
            ["unittest launcher launcher_path --resume session_id"],
        )

    @patch("checkbox_ng.launcher.subcommands.detect_restart_strategy")
    @patch("os.getenv")
    @patch("sys.argv")
    @patch("os.path.abspath")
    def test__configure_restart_snap(
        self, abspath_mock, sys_argv_mock, mock_getenv, mock_rs
    ):
        tested_self = Mock()
        ctx_mock = Mock()
        mock_getenv.return_value = "snap_name"
        sys_argv_mock.__getitem__.return_value = "unittest"
        abspath_mock.return_value = "launcher_path"

        Launcher._configure_restart(tested_self, ctx_mock)
        (get_restart_cmd_f,) = (
            ctx_mock.sa.configure_application_restart.call_args[0]
        )
        restart_cmd = get_restart_cmd_f("session_id")
        self.assertEqual(
            restart_cmd,
            [
                "/snap/bin/snap_name.checkbox-cli launcher "
                "launcher_path --resume session_id"
            ],
        )

    @patch("checkbox_ng.launcher.subcommands.ResumeMenu")
    def test__manually_resume_session_delete(self, resume_menu_mock):
        self_mock = MagicMock()
        resume_menu_mock().run().action = "delete"

        # delete something, the check should see that the entries list is
        # empty and return false as there is nothing to maybe resume
        self.assertFalse(Launcher._manually_resume_session(self_mock, []))

    @patch("checkbox_ng.launcher.subcommands.ResumeMenu")
    def test__manually_resume_session(self, resume_menu_mock):
        self_mock = MagicMock()
        resume_menu_mock().run().session_id = "nonempty"

        # the user has selected something from the list, we notice
        self.assertTrue(Launcher._manually_resume_session(self_mock, []))
        # and we try to resume the session
        self.assertTrue(self_mock._resume_session_via_resume_params.called)

    @patch("checkbox_ng.launcher.subcommands.ResumeMenu")
    def test__manually_resume_session_empty_id(self, resume_menu_mock):
        self_mock = MagicMock()
        resume_menu_mock().run().session_id = ""

        self.assertFalse(Launcher._manually_resume_session(self_mock, []))

    @patch("checkbox_ng.launcher.subcommands.Configuration")
    @patch("checkbox_ng.launcher.subcommands.load_configs")
    def test_load_configs_from_app_blob(
        self, load_config_mock, configuration_mock
    ):
        self_mock = MagicMock()
        app_blob = {"launcher": textwrap.dedent("""
                [launcher]
                launcher_version = 1
                """)}

        Launcher.load_configs_from_app_blob(self_mock, app_blob)

        self.assertTrue(configuration_mock.from_text.called)
        self.assertTrue(load_config_mock.called)
        self.assertTrue(self_mock.sa.use_alternate_configuration.called)

    @patch("checkbox_ng.launcher.subcommands.Configuration")
    @patch("checkbox_ng.launcher.subcommands.load_configs")
    def test_load_configs_from_app_blob_no_launcher(
        self, load_config_mock, configuration_mock
    ):
        self_mock = MagicMock()
        app_blob = {}

        Launcher.load_configs_from_app_blob(self_mock, app_blob)

        self.assertFalse(configuration_mock.from_text.called)
        self.assertTrue(load_config_mock.called)
        self.assertTrue(self_mock.sa.use_alternate_configuration.called)

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_pass(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            Launcher._resume_session, self_mock
        )
        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        resume_params_mock = MagicMock()
        resume_params_mock.action = "pass"

        Launcher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_PASS)

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.request_comment")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_fail_cert_blocker(
        self, request_comment_mock, memory_job_result_mock
    ):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            Launcher._resume_session, self_mock
        )
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "blocker"
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        resume_params_mock = MagicMock()
        resume_params_mock.action = "fail"
        resume_params_mock.comments = None

        Launcher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_FAIL)
        # given that no comment was in resume_params, the resume procedure asks for it
        self.assertTrue(request_comment_mock.called)

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_fail_non_blocker(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            Launcher._resume_session, self_mock
        )
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "non-blocker"
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        resume_params_mock = MagicMock()
        resume_params_mock.action = "fail"

        Launcher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_FAIL)

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.request_comment")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_crash_cert_blocker(
        self, request_comment_mock, memory_job_result_mock
    ):
        self_mock = MagicMock()
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "blocker"
        )
        self_mock.sa.setting_up.return_value = False

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        Launcher._resume_session(
            self_mock, "session_id", IJobResult.OUTCOME_CRASH, None
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_CRASH)
        # given that no comment was in resume_params, the resume procedure asks for it
        self.assertTrue(request_comment_mock.called)

    def test_bootstrap(self):
        self_mock = MagicMock()

        Launcher.bootstrap(self_mock)

        self.assertTrue(self_mock.sa.start_bootstrap.called)
        self.assertTrue(self_mock._run_bootstrap_jobs.called)
        self.assertTrue(self_mock.sa.finish_bootstrap.called)

    def test_setup(self):
        self_mock = MagicMock()
        self_mock._run_setup_jobs.return_value = ["failed1"]

        failed = Launcher.setup(self_mock)

        self.assertTrue(self_mock.sa.start_setup.called)
        self_mock._save_manifest.assert_called_once_with(interactive=False)
        self_mock.configuration.get_value.assert_called_once_with(
            "test selection", "forced"
        )
        self.assertTrue(self_mock._run_setup_jobs.called)
        self.assertTrue(self_mock.sa.finish_setup.called)
        self.assertEqual(failed, ["failed1"])

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_crash_non_blocker(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "non-blocker"
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        Launcher._resume_session(
            self_mock, "session_id", IJobResult.OUTCOME_CRASH, None
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_CRASH)

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.request_comment")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_skip_blocker(
        self, request_comment_mock, memory_job_result_mock
    ):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            Launcher._resume_session, self_mock
        )
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "blocker"
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        resume_params_mock = MagicMock()
        resume_params_mock.action = "skip"
        resume_params_mock.comments = None

        Launcher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(
            result_dict["outcome"], IJobResult.OUTCOME_MANUAL_SKIP
        )
        # given that no comment was in resume_params, the resume procedure asks for it
        self.assertTrue(request_comment_mock.called)

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_skip_non_blocker(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            Launcher._resume_session, self_mock
        )
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "non-blocker"
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        resume_params_mock = MagicMock()
        resume_params_mock.action = "skip"

        Launcher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(
            result_dict["outcome"], IJobResult.OUTCOME_MANUAL_SKIP
        )

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_rerun(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            Launcher._resume_session, self_mock
        )
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "non-blocker"
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        resume_params_mock = MagicMock()
        resume_params_mock.action = "rerun"

        Launcher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        # we don't use job result of rerun jobs
        self.assertFalse(self_mock.sa.use_job_result.called)

    @patch("checkbox_ng.launcher.subcommands.MemoryJobResult")
    @patch("checkbox_ng.launcher.subcommands.newline_join", new=MagicMock())
    def test__resume_session_autocalculate_outcome(
        self, memory_job_result_mock
    ):
        self_mock = MagicMock()
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "non-blocker"
        )
        self_mock._get_autoresume_outcome_last_job.return_value = (
            IJobResult.OUTCOME_CRASH
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = []
        session_metadata_mock.app_blob = b'{"testplan_id" : "testplan_id"}'

        Launcher._resume_session(self_mock, "session_id", None, None)

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_CRASH)

    def test__get_autoresume_outcome_last_job_noreturn(self):
        self_mock = MagicMock()
        job_state = self_mock.sa.get_job_state()
        job_state.job.flags = "noreturn"
        job_state.result.outcome = None
        job_state.result.comments = None

        metadata_mock = MagicMock()
        metadata_mock.running_job_name = "running_metadata_job_name"

        outcome = Launcher._get_autoresume_outcome_last_job(
            self_mock, metadata_mock
        )

        self.assertEqual(outcome, IJobResult.OUTCOME_PASS)

    def test__get_autoresume_outcome_last_job_crashed(self):
        self_mock = MagicMock()
        job_state = self_mock.sa.get_job_state()
        job_state.job.flags = ""
        job_state.result.outcome = None
        job_state.result.comments = None

        metadata_mock = MagicMock()
        metadata_mock.running_job_name = "running_metadata_job_name"

        outcome = Launcher._get_autoresume_outcome_last_job(
            self_mock, metadata_mock
        )

        self.assertEqual(outcome, IJobResult.OUTCOME_CRASH)

    def test__get_autoresume_outcome_last_job_already_set(self):
        self_mock = MagicMock()
        job_state = self_mock.sa.get_job_state()
        job_state.job.flags = ""
        job_state.result.outcome = IJobResult.OUTCOME_PASS
        job_state.result.comments = "Pre resume comment"

        metadata_mock = MagicMock()
        metadata_mock.running_job_name = "running_metadata_job_name"

        outcome = Launcher._get_autoresume_outcome_last_job(
            self_mock, metadata_mock
        )

        self.assertEqual(outcome, IJobResult.OUTCOME_PASS)

    def test__resumed_session(self):
        self_mock = MagicMock()

        with Launcher._resumed_session(self_mock, "session_id"):
            self.assertTrue(self_mock.sa.prepare_resume_session.called)
            self.assertFalse(self_mock.ctx.reset_sa.called)
        self.assertTrue(self_mock.ctx.reset_sa.called)

    def test__should_autoresume_last_run_no_candidate(self):
        self_mock = MagicMock()

        self.assertFalse(Launcher._should_autoresume_last_run(self_mock, []))

    @patch("os.getenv", return_value="checkbox22")
    @patch("checkbox_ng.launcher.subcommands.input")
    @patch("checkbox_ng.launcher.subcommands._logger")
    def test__should_autoresume_last_run_incompatible_session_snaps(
        self, _logger_mock, input_mock, os_getenv_mock
    ):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            Launcher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")

        self_mock.sa.prepare_resume_session.side_effect = IncompatibleJobError

        self.assertFalse(
            Launcher._should_autoresume_last_run(self_mock, [session_mock])
        )
        # very important here that we print errors and stop because else the
        # user is left wondering why the session didn't autoresume
        self.assertTrue(_logger_mock.error.called)
        self.assertTrue(input_mock.called)

    @patch("os.getenv", return_value=None)
    @patch("checkbox_ng.launcher.subcommands.input")
    @patch("checkbox_ng.launcher.subcommands._logger")
    def test__should_autoresume_last_run_incompatible_session_debs(
        self, _logger_mock, input_mock, os_getenv_mock
    ):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            Launcher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")

        self_mock.sa.prepare_resume_session.side_effect = IncompatibleJobError

        self.assertFalse(
            Launcher._should_autoresume_last_run(self_mock, [session_mock])
        )
        # very important here that we print errors and stop because else the
        # user is left wondering why the session didn't autoresume
        self.assertTrue(_logger_mock.error.called)
        self.assertTrue(input_mock.called)

    def test__should_autoresume_last_run_no_testplan(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            Launcher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")
        metadata_mock = MagicMock(app_blob=b"{}")
        self_mock.sa.prepare_resume_session.return_value = metadata_mock

        self.assertFalse(
            Launcher._should_autoresume_last_run(self_mock, [session_mock])
        )

    def test__should_autoresume_last_run_no_running_job_name(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            Launcher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")
        metadata_mock = MagicMock(
            app_blob=b'{"testplan_id" : "testplan_id"}', running_job_name=None
        )
        self_mock.sa.prepare_resume_session.return_value = metadata_mock

        self.assertFalse(
            Launcher._should_autoresume_last_run(self_mock, [session_mock])
        )

    def test__should_autoresume_last_run_manual_job(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            Launcher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")
        metadata_mock = MagicMock(
            app_blob=b'{"testplan_id" : "testplan_id"}',
            running_job_name="running_job_name",
        )
        self_mock.sa.prepare_resume_session.return_value = metadata_mock
        job_state_mock = self_mock.sa.get_job_state()
        job_state_mock.job.plugin = "user-interact"

        self.assertFalse(
            Launcher._should_autoresume_last_run(self_mock, [session_mock])
        )

    def test__should_autoresume_last_run_yes(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            Launcher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")
        metadata_mock = MagicMock(
            app_blob=b'{"testplan_id" : "testplan_id"}',
            running_job_name="running_job_name",
        )
        self_mock.sa.prepare_resume_session.return_value = metadata_mock
        job_state_mock = self_mock.sa.get_job_state()
        job_state_mock.job.plugin = "shell"

        self.assertTrue(
            Launcher._should_autoresume_last_run(self_mock, [session_mock])
        )

    def test__auto_resume_session_from_ctx(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="session_to_resume")
        self_mock.ctx.args.session_id = "session_to_resume"

        self.assertTrue(
            Launcher._auto_resume_session(self_mock, [resume_candidate_mock])
        )
        self.assertTrue(self_mock._resume_session.called)

    def test__auto_resume_session_from_ctx_unknown_session(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="some_other_session")
        self_mock.ctx.args.session_id = "session_to_resume"

        with self.assertRaises(RuntimeError):
            self.assertTrue(
                Launcher._auto_resume_session(
                    self_mock, [resume_candidate_mock]
                )
            )

    def test__auto_resume_session_autoresume(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="session_to_resume")
        # session id wasn't provided directly via the cli
        self_mock.ctx.args.session_id = None
        # --clear-old-sessions wasn't used
        self_mock.ctx.args.clear_old_sessions = False
        self_mock._should_autoresume_last_run.return_value = True

        self.assertTrue(
            Launcher._auto_resume_session(self_mock, [resume_candidate_mock])
        )
        self.assertTrue(self_mock._resume_session.called)

    def test__auto_resume_session_no_autoresume_on_clear(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="session_to_resume")
        # session id wasn't provided directly via the cli
        self_mock.ctx.args.session_id = None
        # --clear-old-sessions was used, so we don't autoresume
        self_mock.ctx.args.clear_old_sessions = True

        self.assertFalse(
            Launcher._auto_resume_session(self_mock, [resume_candidate_mock])
        )
        self.assertFalse(self_mock._resume_session.called)

    def test__auto_resume_session_no_autoresume(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="session_to_resume")
        self_mock.ctx.args.session_id = None
        self_mock._should_autoresume_last_run.return_value = False

        self.assertFalse(
            Launcher._auto_resume_session(self_mock, [resume_candidate_mock])
        )
        self.assertFalse(self_mock._resume_session.called)

    @patch("checkbox_ng.launcher.subcommands.load_configs")
    @patch("checkbox_ng.launcher.subcommands.Colorizer", new=MagicMock())
    def test_invoked_resume(self, load_config_mock):
        self_mock = MagicMock()
        self_mock._auto_resume_session.return_value = False
        self_mock._manually_resume_session.side_effect = [False, True]
        self_mock._pick_jobs_to_run.side_effect = ResumeInstead()
        self_mock._maybe_auto_rerun_jobs.return_value = False

        ctx_mock = MagicMock()
        ctx_mock.args.verify = False
        ctx_mock.args.version = False
        ctx_mock.args.verbose = False
        ctx_mock.args.debug = False
        ctx_mock.sa.get_resumable_sessions.return_value = []
        ctx_mock.sa.get_static_todo_list.return_value = False

        load_config_mock.return_value.get_value.return_value = "normal"

        Launcher.invoked(self_mock, ctx_mock)

    def test__save_manifest_no_or_empty_manifest_repr(self):
        launcher = Launcher()
        ctx_mock = MagicMock()
        launcher.ctx = ctx_mock

        cases = [
            ("None", None),
            ("Empty", {}),
        ]

        for case_name, manifest_repr in cases:
            with self.subTest(case=case_name):
                ctx_mock.sa.reset_mock()
                ctx_mock.sa.get_manifest_repr.return_value = manifest_repr
                launcher._save_manifest(interactive=True)
                # launcher manifest values must still be saved
                ctx_mock.sa.save_manifest.assert_called_once_with({})

    @patch("checkbox_ng.launcher.subcommands.ManifestBrowser")
    def test__save_manifest_interactive_with_visible_manifests(
        self, mock_browser_class
    ):

        launcher = Launcher()
        ctx_mock = MagicMock()
        launcher.ctx = ctx_mock

        manifest_repr = {
            "section1": [
                {"id": "visible1", "value": 0, "hidden": False},
                {"id": "visible2", "value": False, "hidden": False},
            ]
        }
        ctx_mock.sa.get_manifest_repr.return_value = manifest_repr

        mock_browser = MagicMock()
        mock_browser.run.return_value = {
            "visible1": 5,
            "visible2": True,
        }
        mock_browser_class.return_value = mock_browser
        mock_browser_class.has_visible_manifests.return_value = True

        launcher._save_manifest(interactive=True)

        ctx_mock.sa.save_manifest.assert_called_with(
            {"visible1": 5, "visible2": True}
        )

    @patch("checkbox_ng.launcher.subcommands.ManifestBrowser")
    def test__save_manifest_interactive_no_visible_manifests(
        self, mock_browser_class
    ):
        launcher = Launcher()
        ctx_mock = MagicMock()
        launcher.ctx = ctx_mock

        manifest_repr = {
            "section1": [
                {"id": "hidden1", "value": True, "hidden": True},
                {"id": "hidden2", "value": 2, "hidden": True},
            ]
        }
        ctx_mock.sa.get_manifest_repr.return_value = manifest_repr
        mock_browser_class.has_visible_manifests.return_value = False
        mock_browser_class.get_flattened_values.return_value = {
            "hidden1": True,
            "hidden2": 2,
        }

        launcher._save_manifest(interactive=True)

        ctx_mock.sa.save_manifest.assert_called_with(
            {"hidden1": True, "hidden2": 2}
        )

    @patch("checkbox_ng.launcher.subcommands.ManifestBrowser")
    def test__save_manifest_non_interactive(self, mock_browser_class):
        launcher = Launcher()
        ctx_mock = MagicMock()
        launcher.ctx = ctx_mock

        manifest_repr = {
            "section1": [
                {"id": "manifest1", "value": False, "hidden": False},
                {"id": "manifest2", "value": 7, "hidden": True},
            ]
        }
        ctx_mock.sa.get_manifest_repr.return_value = manifest_repr
        mock_browser_class.get_flattened_values.return_value = {
            "manifest1": False,
            "manifest2": 7,
        }

        launcher._save_manifest(interactive=False)

        ctx_mock.sa.save_manifest.assert_called_with(
            {"manifest1": False, "manifest2": 7}
        )

    @patch("checkbox_ng.launcher.subcommands.CategoryBrowser")
    def test__pick_jobs_to_run_saves_manifest_after_selection(
        self, category_browser_mock
    ):
        # The manifest must be saved only after the user's alternate
        # selection has been applied, so the manifest prompts are computed
        # from the jobs the user actually kept, not the full test plan.
        self_mock = MagicMock()
        self_mock.configuration.get_value.return_value = False
        self_mock.sa.get_static_todo_list.return_value = ["job1", "job2"]
        self_mock._generate_job_infos.return_value = ["info1", "info2"]
        # The user deselects job2, keeping only job1.
        category_browser_mock.return_value.run.return_value = {"job1"}

        manager = Mock()
        manager.attach_mock(
            self_mock.sa.use_alternate_selection, "use_alternate_selection"
        )
        manager.attach_mock(self_mock._save_manifest, "save_manifest")

        Launcher._pick_jobs_to_run(self_mock)

        self_mock.sa.use_alternate_selection.assert_called_once_with(["job1"])
        self_mock._save_manifest.assert_called_once_with(interactive=True)
        self.assertEqual(
            [mock_call[0] for mock_call in manager.mock_calls],
            ["use_alternate_selection", "save_manifest"],
        )

    @patch("checkbox_ng.launcher.subcommands.CategoryBrowser")
    def test__pick_jobs_to_run_no_deselection_skips_selection(
        self, category_browser_mock
    ):
        # When the user keeps every job there is no alternate selection to
        # apply, but the manifest still has to be saved.
        self_mock = MagicMock()
        self_mock.configuration.get_value.return_value = False
        self_mock.sa.get_static_todo_list.return_value = ["job1", "job2"]
        self_mock._generate_job_infos.return_value = ["info1", "info2"]
        category_browser_mock.return_value.run.return_value = {"job1", "job2"}

        Launcher._pick_jobs_to_run(self_mock)

        self.assertFalse(self_mock.sa.use_alternate_selection.called)
        self_mock._save_manifest.assert_called_once_with(interactive=True)

    @patch("checkbox_ng.launcher.subcommands.CategoryBrowser")
    def test__pick_jobs_to_run_manifest_go_back(self, category_browser_mock):
        # When the operator presses Back on the manifest screen, the full job
        # list is restored and the test selection screen is shown again with
        # the previous selection.
        self_mock = MagicMock()
        self_mock.configuration.get_value.return_value = False
        self_mock.sa.get_static_todo_list.return_value = ["job1", "job2"]
        self_mock._generate_job_infos.return_value = ["info1", "info2"]
        category_browser_mock.return_value.run.return_value = {"job1"}
        # First manifest attempt is aborted, second one succeeds.
        self_mock._save_manifest.side_effect = [GoBack(), None]

        Launcher._pick_jobs_to_run(self_mock)

        self_mock.sa.remove_all_filters.assert_called_once_with()
        # the displayed (launcher-filtered) jobs are re-applied
        self.assertEqual(
            self_mock.sa.use_alternate_selection.call_args_list,
            [call(["job1"]), call(["job1", "job2"]), call(["job1"])],
        )
        self.assertEqual(category_browser_mock.call_count, 2)
        # the first render starts with no selection, the second one restores
        # the jobs that were kept
        self.assertIsNone(category_browser_mock.call_args_list[0][0][2])
        self.assertEqual(
            category_browser_mock.call_args_list[1][0][2], {"job1"}
        )
        self.assertEqual(self_mock._save_manifest.call_count, 2)

    @patch("checkbox_ng.launcher.subcommands.load_configs")
    @patch("checkbox_ng.launcher.subcommands.Colorizer", new=MagicMock())
    def test_invoked_go_back_to_test_plan(self, load_config_mock):
        # A GoBack from job selection abandons the bootstrapped session and
        # returns to the test plan selection screen.
        self_mock = MagicMock()
        self_mock._auto_resume_session.return_value = False
        self_mock._pick_jobs_to_run.side_effect = [GoBack(), None]
        self_mock._maybe_auto_rerun_jobs.return_value = False

        ctx_mock = MagicMock()
        ctx_mock.args.verify = False
        ctx_mock.args.version = False
        ctx_mock.args.verbose = False
        ctx_mock.args.debug = False
        ctx_mock.sa.get_resumable_sessions.return_value = []
        ctx_mock.sa.get_static_todo_list.return_value = False

        load_config_mock.return_value.get_value.return_value = "normal"

        Launcher.invoked(self_mock, ctx_mock)

        self_mock.sa.finalize_session.assert_called_once_with()
        self.assertEqual(self_mock._start_new_session.call_count, 2)
        self.assertEqual(
            self_mock._select_test_plan_and_continue.call_count, 2
        )

    @patch("checkbox_ng.launcher.subcommands.load_configs")
    @patch("checkbox_ng.launcher.subcommands.Colorizer", new=MagicMock())
    def test_invoked_go_back_from_setup_manifest(self, load_config_mock):
        # A GoBack from the manifest shown while setting up abandons the
        # session and returns to the test plan selection screen.
        self_mock = MagicMock()
        self_mock._auto_resume_session.return_value = False
        self_mock._select_test_plan_and_continue.side_effect = [
            GoBack(),
            None,
        ]
        self_mock._maybe_auto_rerun_jobs.return_value = False

        ctx_mock = MagicMock()
        ctx_mock.args.verify = False
        ctx_mock.args.version = False
        ctx_mock.args.verbose = False
        ctx_mock.args.debug = False
        ctx_mock.sa.get_resumable_sessions.return_value = []
        ctx_mock.sa.get_static_todo_list.return_value = False

        load_config_mock.return_value.get_value.return_value = "normal"

        Launcher.invoked(self_mock, ctx_mock)

        self_mock.sa.finalize_session.assert_called_once_with()
        self.assertEqual(self_mock._start_new_session.call_count, 2)
        self.assertEqual(
            self_mock._select_test_plan_and_continue.call_count, 2
        )
        self_mock._pick_jobs_to_run.assert_called_once_with()

    def test__select_test_plan_and_continue_automated_ok(self):
        self_mock = MagicMock()

        def get_value(*args):
            if args == ("test plan", "forced"):
                return True
            elif args == ("test plan", "unit"):
                return "test_plan_id"
            elif args == ("launcher", "session_desc"):
                return "description"
            raise AssertionError("Unknown config")

        self_mock.configuration.get_value = get_value
        self_mock.ctx.args.launcher = None
        self_mock.ctx.args.message = None
        self_mock.sa.get_test_plans.return_value = ["test_plan_id"]
        self_mock.setup.return_value = []  # no job failed during setup

        Launcher._select_test_plan_and_continue(self_mock)

        self.assertTrue(self_mock.sa.select_test_plan.called)

    def test__select_test_plan_and_continue_remembers_selection(self):
        # The interactively selected test plan is stored so it can be
        # re-selected when the operator comes back from the test selection.
        self_mock = MagicMock()
        self_mock.configuration.get_value.return_value = False
        self_mock._interactively_pick_test_plan.return_value = "test_plan_id"
        self_mock.ctx.args.launcher = None
        self_mock.ctx.args.message = None

        Launcher._select_test_plan_and_continue(self_mock)

        self.assertEqual(self_mock._selected_test_plan, "test_plan_id")

    @patch("checkbox_ng.launcher.subcommands.TestPlanBrowser")
    def test__interactively_pick_test_plan_restores_selection(
        self, test_plan_browser_mock
    ):
        # When a test plan was previously selected, it is passed to the
        # browser so it shows up pre-selected.
        self_mock = MagicMock()
        self_mock._selected_test_plan = "previous_tp"
        self_mock.configuration.get_value.return_value = []
        self_mock._generate_tp_infos.return_value = [
            {"id": "previous_tp", "name": "Previous"}
        ]
        self_mock.resume_candidates = []

        Launcher._interactively_pick_test_plan(self_mock)

        self.assertEqual(test_plan_browser_mock.call_args[0][2], "previous_tp")


@patch("os.makedirs", new=MagicMock())
class TestLauncherReturnCodes(TestCase):
    def setUp(self):
        self.launcher = Launcher()
        self.launcher._maybe_rerun_jobs = Mock(return_value=False)
        self.launcher._auto_resume_session = Mock(return_value=False)
        self.launcher._resume_session_via_resume_params = Mock(
            return_value=False
        )
        self.launcher._start_new_session = Mock()
        self.launcher._select_test_plan_and_continue = Mock()
        self.launcher._pick_jobs_to_run = Mock()
        self.launcher._export_results = Mock()
        self.ctx = Mock()
        self.ctx.args = Mock(version=False, verify=False, launcher="")
        self.ctx.sa = Mock(
            get_resumable_sessions=Mock(return_value=[]),
            get_dynamic_todo_list=Mock(return_value=[]),
        )
        self.sa = self.ctx.sa

    def test_invoke_returns_0_on_no_fails(self):
        mock_results = {"fail": 0, "crash": 0, "pass": 1}
        self.ctx.sa.get_summary = Mock(return_value=mock_results)
        self.assertEqual(self.launcher.invoked(self.ctx), 0)

    def test_invoke_returns_1_on_fail(self):
        mock_results = {"fail": 1, "crash": 0, "pass": 1}
        self.ctx.sa.get_summary = Mock(return_value=mock_results)
        self.assertEqual(self.launcher.invoked(self.ctx), 1)

    def test_invoke_returns_1_on_crash(self):
        mock_results = {"fail": 0, "crash": 1, "pass": 1}
        self.ctx.sa.get_summary = Mock(return_value=mock_results)
        self.assertEqual(self.launcher.invoked(self.ctx), 1)

    def test_invoke_returns_0_on_no_tests(self):
        mock_results = {"fail": 0, "crash": 0, "pass": 0}
        self.ctx.sa.get_summary = Mock(return_value=mock_results)
        self.assertEqual(self.launcher.invoked(self.ctx), 0)

    def test_invoke_returns_1_on_many_diff_outcomes(self):
        mock_results = {"fail": 6, "crash": 7, "pass": 8}
        self.ctx.sa.get_summary = Mock(return_value=mock_results)
        self.assertEqual(self.launcher.invoked(self.ctx), 1)


class TestListBootstrapped(TestCase):
    def setUp(self):
        self.launcher = ListBootstrapped()
        self.ctx = Mock()
        self.ctx.args = Mock(TEST_PLAN="", format="")

        def identity(self, name):
            return self._raw_data[name]

        job_1 = Mock(
            _raw_data={
                "id": "namespace1::test-job1",
                "summary": "fake-job1",
                "plugin": "manual",
                "description": "fake-description1",
                "certification_status": "non-blocker",
            },
            id="namespace1::test-job1",
            partial_id="test-job1",
        )
        job_2 = Mock(
            _raw_data={
                "id": "namespace2::test-job2",
                "summary": "fake-job2",
                "plugin": "shell",
                "command": "ls",
                "certification_status": "non-blocker",
            },
            id="namespace2::test-job2",
            partial_id="test-job2",
        )
        job_1.get_record_value = partial(identity, job_1)
        job_2.get_record_value = partial(identity, job_2)
        self.ctx.sa = Mock(
            start_new_session=Mock(),
            get_test_plans=Mock(return_value=["test-plan1", "test-plan2"]),
            select_test_plan=Mock(),
            bootstrap=Mock(),
            get_static_todo_list=Mock(return_value=["test-job1", "test-job2"]),
            get_job=Mock(side_effect=[job_1, job_2]),
            get_job_state=Mock(
                return_value=Mock(effective_certification_status="blocker")
            ),
            get_resumable_sessions=Mock(return_value=[]),
            get_dynamic_todo_list=Mock(return_value=[]),
        )

    def test_invoke_test_plan_not_found(self):
        self.ctx.args.TEST_PLAN = "test-plan3"

        with self.assertRaisesRegex(SystemExit, "Test plan not found"):
            self.launcher.invoked(self.ctx)

    @patch("sys.stdout", new_callable=StringIO)
    def test_invoke_print_output_format(self, stdout):
        self.ctx.args.TEST_PLAN = "test-plan1"
        self.ctx.args.format = "?"

        expected_out = (
            "Available fields are:\ncertification_status, command, "
            "description, full_id, id, plugin, summary\n"
        )
        self.launcher.invoked(self.ctx)
        self.assertEqual(stdout.getvalue(), expected_out)

    @patch("sys.stdout", new_callable=StringIO)
    def test_invoke_print_output_standard_format(self, stdout):
        self.ctx.args.TEST_PLAN = "test-plan1"
        self.ctx.args.format = "{full_id}\n"

        expected_out = "namespace1::test-job1\n" "namespace2::test-job2\n"
        self.launcher.invoked(self.ctx)
        self.assertEqual(stdout.getvalue(), expected_out)

    @patch("sys.stdout", new_callable=StringIO)
    def test_invoke_print_output_customized_format(self, stdout):
        self.ctx.args.TEST_PLAN = "test-plan1"
        self.ctx.args.format = (
            "id: {id}\nplugin: {plugin}\nsummary: {summary}\n"
            "certification blocker: {certification_status}\n\n"
        )

        expected_out = (
            "id: test-job1\n"
            "plugin: manual\n"
            "summary: fake-job1\n"
            "certification blocker: blocker\n\n"
            "id: test-job2\n"
            "plugin: shell\n"
            "summary: fake-job2\n"
            "certification blocker: blocker\n\n"
        )
        self.launcher.invoked(self.ctx)
        self.assertEqual(stdout.getvalue(), expected_out)


class TestExpand(TestCase):
    def make_unit(self, **kwargs):
        unit = Mock(partial_id=kwargs["id"], is_parametric=False, **kwargs)
        unit._raw_data.copy.return_value = kwargs
        return unit

    def setUp(self):
        self.launcher = Expand()
        self.ctx = Mock()
        self.ctx.args = Mock(TEST_PLAN="", format="")

        selected_1 = self.make_unit(
            unit="manifest entry",
            id="some",
            is_hidden=False,
        )
        selected_2 = self.make_unit(
            unit="manifest entry",
            id="other",
            is_hidden=False,
        )
        not_selected = self.make_unit(unit="manifest entry", id="not_selected")
        # hidden manifests are not hidden in the expose output
        hidden = self.make_unit(
            unit="manifest entry", id="_hidden", is_hidden=True
        )

        self.ctx.sa = Mock(
            start_new_session=Mock(),
            get_test_plans=Mock(return_value=["test-plan1", "test-plan2"]),
            select_test_plan=Mock(),
            # get_resumable_sessions=Mock(return_value=[]),
            _context=Mock(
                state=Mock(unit_list=[]),
                _test_plan_list=[Mock()],
                unit_list=[
                    selected_1,
                    selected_2,
                    not_selected,
                    hidden,
                ],
            ),
        )

    def test_register_arguments(self):
        parser_mock = Mock()
        self.launcher.register_arguments(parser_mock)
        self.assertTrue(parser_mock.add_argument.called)

    def test_invoke__test_plan_not_found(self):
        self.ctx.args.TEST_PLAN = "test-plan3"

        with self.assertRaisesRegex(SystemExit, "Test plan not found"):
            self.launcher.invoked(self.ctx)

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.TestPlanUnitSupport")
    @patch("checkbox_ng.launcher.subcommands.select_units")
    def test_invoke__text(self, mock_select_units, mock_tpus, stdout):
        template1 = TemplateUnit(
            {
                "template-id": "test-template",
                "id": "test-{res}",
                "template-summary": "Test Template Summary",
                "requires": "manifest.some == 'True'\nmanifest._hidden == 'False'",
            }
        )
        job1 = JobDefinition(
            {
                "id": "job1",
                "requires": "manifest.other == 'Other'",
            }
        )
        mock_select_units.return_value = [job1, template1]
        self.ctx.args.TEST_PLAN = "test-plan1"
        self.launcher.invoked(self.ctx)
        self.assertIn("Template 'test-template'", stdout.getvalue())
        self.assertIn("Manifest 'some'", stdout.getvalue())
        self.assertIn("Manifest 'other'", stdout.getvalue())
        self.assertIn("Manifest '_hidden'", stdout.getvalue())
        self.assertNotIn("Manifest 'not_selected'", stdout.getvalue())

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.TestPlanUnitSupport")
    @patch("checkbox_ng.launcher.subcommands.select_units")
    def test_invoke__json(self, mock_select_units, mock_tpus, stdout):
        template1 = TemplateUnit(
            {
                "template-id": "test-template",
                "id": "test-{res}",
                "template-summary": "Test Template Summary",
                "requires": "manifest.some == 'True'\nmanifest._hidden == 'False'",
            }
        )
        job1 = JobDefinition(
            {
                "id": "job1",
                "requires": "manifest.other == 'Other'",
            }
        )

        mock_select_units.return_value = [job1, template1]
        self.ctx.args.TEST_PLAN = "test-plan1"
        self.ctx.args.format = "json"
        self.launcher.invoked(self.ctx)
        self.assertIn('"template-id": "test-template"', stdout.getvalue())
        self.assertIn('"id": "some"', stdout.getvalue())
        self.assertIn('"id": "other"', stdout.getvalue())
        self.assertIn('"id": "_hidden"', stdout.getvalue())
        self.assertNotIn('"id": "not_selected"', stdout.getvalue())

    @patch("sys.stdout", new_callable=StringIO)
    @patch("checkbox_ng.launcher.subcommands.TestPlanUnitSupport")
    @patch("checkbox_ng.launcher.subcommands.select_units")
    def test_invoke__yaml_requires(self, mock_select_units, mock_tpus, stdout):
        # yaml units have list requires instead of a string
        job1 = JobDefinition(
            {
                "id": "job1",
                "requires": [
                    "manifest.some == 'True'",
                    "manifest.other == 'True'",
                ],
            }
        )

        mock_select_units.return_value = [job1]
        self.ctx.args.TEST_PLAN = "test-plan1"
        self.launcher.invoked(self.ctx)
        self.assertIn("Manifest 'some'", stdout.getvalue())
        self.assertIn("Manifest 'other'", stdout.getvalue())
        self.assertNotIn("Manifest 'not_selected'", stdout.getvalue())

    def test_get_effective_certificate_status(self):
        job1 = JobDefinition(
            {
                "id": "job1",
            }
        )
        job2 = JobDefinition(
            {
                "id": "job2",
            }
        )
        template1 = TemplateUnit(
            {
                "template-id": "template1",
                "id": "job-{res}",
            }
        )
        self.launcher.override_list = [
            (
                "^job1$",
                [
                    ("certification_status", "blocker"),
                ],
            ),
            (
                "^job2$",
                [
                    (
                        "certification_status",
                        "blocker",
                    ),  # Usually inline override
                    (
                        "certification_status",
                        "non-blocker",
                    ),  # Usually top level section override
                ],
            ),
        ]
        self.assertEqual(
            self.launcher.get_effective_certification_status(job1), "blocker"
        )
        self.assertEqual(
            self.launcher.get_effective_certification_status(job2),
            "non-blocker",
        )
        self.assertEqual(
            self.launcher.get_effective_certification_status(template1),
            "non-blocker",
        )

    def test_get_effective_certificate_status_no_override(self):
        job1 = JobDefinition(
            {
                "id": "job1",
            }
        )
        template1 = TemplateUnit(
            {
                "template-id": "template1",
                "id": "job-{res}",
            }
        )
        self.launcher.override_list = []
        self.assertEqual(
            self.launcher.get_effective_certification_status(job1),
            "non-blocker",
        )
        self.assertEqual(
            self.launcher.get_effective_certification_status(template1),
            "non-blocker",
        )

    def test_get_effective_certificate_status_no_certification_override(self):
        job1 = JobDefinition(
            {
                "id": "job1",
            }
        )
        template1 = TemplateUnit(
            {
                "template-id": "template1",
                "id": "job-{res}",
            }
        )
        self.launcher.override_list = [
            (
                "^job1$",
                [
                    ("category_id", "com.canonical.certification::test"),
                ],
            ),
        ]
        self.assertEqual(
            self.launcher.get_effective_certification_status(job1),
            "non-blocker",
        )
        self.assertEqual(
            self.launcher.get_effective_certification_status(template1),
            "non-blocker",
        )


class TestUtilsFunctions(TestCase):
    @patch("checkbox_ng.launcher.subcommands.Colorizer", new=MagicMock())
    @patch("builtins.print")
    @patch("builtins.input")
    def test_request_comment(self, input_mock, print_mock):
        input_mock.side_effect = ["", "failure"]

        comment = request_comment("Job Name")

        self.assertEqual(comment, "failure")

    def test_generate_resume_candidate_description_default_time(self):
        candidate_mock = MagicMock()
        candidate_mock.metadata.app_blob = b'{ "testplan_id" : "123" }'
        candidate_mock.metadata.title = "Title"
        candidate_mock.metadata.last_job_start_time = None
        candidate_mock.metadata.running_job_name = "Test"

        description = generate_resume_candidate_description(candidate_mock)

        self.assertIn("Unknown", description)
        self.assertIn("123", description)
        self.assertIn("Title", description)
        self.assertIn("Test", description)

    def test_generate_resume_candidate_description(self):
        candidate_mock = MagicMock()
        candidate_mock.metadata.app_blob = b'{ "testplan_id" : "123" }'
        candidate_mock.metadata.title = "Title"
        candidate_mock.metadata.last_job_start_time = 1
        # let's create a real point in time that we can verify on the screen
        date = datetime.datetime(2023, 1, 1, tzinfo=datetime.timezone.utc)
        candidate_mock.metadata.last_job_start_time = date.timestamp()
        candidate_mock.metadata.running_job_name = "Test"

        description = generate_resume_candidate_description(candidate_mock)

        self.assertIn("2023", description)
        self.assertIn("123", description)
        self.assertIn("Title", description)
        self.assertIn("Test", description)

    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test_multiple_relevant_found_raises_system_exit(
        self, mock_explorer_class
    ):
        mock_unit1 = MagicMock()
        mock_unit1.name = "namespace1::some"
        mock_unit2 = MagicMock()
        mock_unit2.name = "namespace2::some"

        mock_root = MagicMock()
        mock_root.find_children_by_name.return_value = {
            "key": [mock_unit1, mock_unit2]
        }
        mock_explorer_instance = mock_explorer_class()
        mock_explorer_instance.get_object_tree.return_value = mock_root

        with self.assertRaises(SystemExit):
            get_testplan_id_by_id(
                ["namespace1::some", "namespace2::some"],
                "some",
                MagicMock(),
                exact=False,
            )

    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test_single_relevant_found_returns_name(self, mock_explorer_class):
        mock_unit = MagicMock()
        mock_unit.name = "namespace1::some"

        mock_root = MagicMock()
        mock_root.find_children_by_name.return_value = {"some": [mock_unit]}
        mock_explorer_instance = mock_explorer_class()
        mock_explorer_instance.get_object_tree.return_value = mock_root

        result = get_testplan_id_by_id(
            ["namespace1::some"], "some", MagicMock(), exact=False
        )
        self.assertEqual(result, "namespace1::some")

    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test_no_relevant_found_returns_original_id(self, mock_explorer_class):
        mock_root = MagicMock()
        mock_root.find_children_by_name.return_value = {}
        mock_explorer_instance = mock_explorer_class()
        mock_explorer_instance.get_object_tree.return_value = mock_root

        result = get_testplan_id_by_id([], "some", MagicMock(), exact=False)
        self.assertEqual(result, "some")


class TestRun(TestCase):
    def called_once(self, mock):
        self.assertTrue(mock.called)
        self.assertEqual(mock.call_count, 1)

    def test_just_run_test_plan_calls_setup(self):
        self_mock = MagicMock()
        tp_id = "com.canonical.certification::some-tp"
        Run.just_run_test_plan(self_mock, tp_id)
        self.called_once(self_mock.sa.select_test_plan)
        self.called_once(self_mock.setup)
        self.called_once(self_mock.sa.bootstrap)

    def test_setup_starts_and_ends_setup_and_runs_jobs(self):
        self_mock = MagicMock()
        setup_jobs = ["job1", "job2"]
        self_mock.sa.start_setup.return_value = setup_jobs
        Run.setup(self_mock)
        self.called_once(self_mock.sa.start_setup)
        self.called_once(self_mock._run_jobs)
        self.called_once(self_mock.sa.finish_setup)

    @patch("checkbox_ng.launcher.subcommands.Explorer")
    def test__get_relevant_units(self, explorer_mock):
        self_mock = MagicMock()
        root = explorer_mock().get_object_tree()
        should_find = [
            "com.canonical.certification::some",
            "2021.com.canonica.certification::some",
        ]

        def find_children_by_name(pattern):
            if pattern == ["some"]:
                to_r = [MagicMock(), MagicMock()]
                to_r[0].name = should_find[0]
                to_r[1].name = should_find[1]
                return {"some": to_r}
            return {x: [] for x in pattern}

        root.find_children_by_name = find_children_by_name
        found_ids = Run._get_relevant_units(
            self_mock, ["other2.*", "some", "other1.*"], exact=False
        )

        # we expect the relevant unit function to leave unfound values the same
        # and all in the same order
        self.assertEqual(found_ids, ["other2.*", *should_find, "other1.*"])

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

from functools import partial
from unittest import TestCase

from unittest.mock import patch, Mock, MagicMock, mock_open

from checkbox_ng.launcher.local import (
    IncompatibleJobError,
    IJobResult,
    LegacyLauncher,
    ResumeInstead,
)
from plainbox.impl.config import Configuration


class TestLauncher(TestCase):
    @patch(
        "checkbox_ng.launcher.local.open",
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

        LegacyLauncher._start_new_session(self_mock)

    @patch("checkbox_ng.launcher.local.open")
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

        LegacyLauncher._start_new_session(self_mock)

    @patch("checkbox_ng.launcher.local.detect_restart_strategy")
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

        LegacyLauncher._configure_restart(tested_self, ctx_mock)
        (get_restart_cmd_f,) = (
            ctx_mock.sa.configure_application_restart.call_args[0]
        )
        restart_cmd = get_restart_cmd_f("session_id")
        self.assertEqual(
            restart_cmd,
            ["unittest launcher launcher_path --resume session_id"],
        )

    @patch("checkbox_ng.launcher.local.detect_restart_strategy")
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

        LegacyLauncher._configure_restart(tested_self, ctx_mock)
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

    @patch("checkbox_ng.launcher.local.ResumeMenu")
    def test__manually_resume_session_delete(self, resume_menu_mock):
        self_mock = MagicMock()
        resume_menu_mock().run().action = "delete"

        # delete something, the check should see that the entries list is
        # empty and return false as there is nothing to maybe resume
        self.assertFalse(LegacyLauncher._manually_resume_session(self_mock, []))

    @patch("checkbox_ng.launcher.local.ResumeMenu")
    def test__manually_resume_session(self, resume_menu_mock):
        self_mock = MagicMock()
        resume_menu_mock().run().session_id = "nonempty"

        # the user has selected something from the list, we notice
        self.assertTrue(LegacyLauncher._manually_resume_session(self_mock, []))
        # and we try to resume the session
        self.assertTrue(self_mock._resume_session_via_resume_params.called)

    @patch("checkbox_ng.launcher.local.ResumeMenu")
    def test__manually_resume_session_empty_id(self, resume_menu_mock):
        self_mock = MagicMock()
        resume_menu_mock().run().session_id = ""

        self.assertFalse(LegacyLauncher._manually_resume_session(self_mock, []))

    @patch("checkbox_ng.launcher.local.Configuration")
    @patch("checkbox_ng.launcher.local.load_configs")
    def test_load_configs_from_app_blob(
        self, load_config_mock, configuration_mock
    ):
        self_mock = MagicMock()
        app_blob = {"launcher": textwrap.dedent("""
                [launcher]
                launcher_version = 1
                """)}

        LegacyLauncher.load_configs_from_app_blob(self_mock, app_blob)

        self.assertTrue(configuration_mock.from_text.called)
        self.assertTrue(load_config_mock.called)
        self.assertTrue(self_mock.sa.use_alternate_configuration.called)

    @patch("checkbox_ng.launcher.local.Configuration")
    @patch("checkbox_ng.launcher.local.load_configs")
    def test_load_configs_from_app_blob_no_launcher(
        self, load_config_mock, configuration_mock
    ):
        self_mock = MagicMock()
        app_blob = {}

        LegacyLauncher.load_configs_from_app_blob(self_mock, app_blob)

        self.assertFalse(configuration_mock.from_text.called)
        self.assertTrue(load_config_mock.called)
        self.assertTrue(self_mock.sa.use_alternate_configuration.called)

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
    def test__resume_session_pass(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            LegacyLauncher._resume_session, self_mock
        )
        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        resume_params_mock = MagicMock()
        resume_params_mock.action = "pass"

        LegacyLauncher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_PASS)

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.request_comment")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
    def test__resume_session_fail_cert_blocker(
        self, request_comment_mock, memory_job_result_mock
    ):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            LegacyLauncher._resume_session, self_mock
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

        LegacyLauncher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_FAIL)
        # given that no comment was in resume_params, the resume procedure asks for it
        self.assertTrue(request_comment_mock.called)

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
    def test__resume_session_fail_non_blocker(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            LegacyLauncher._resume_session, self_mock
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

        LegacyLauncher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_FAIL)

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.request_comment")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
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

        LegacyLauncher._resume_session(
            self_mock, "session_id", IJobResult.OUTCOME_CRASH, None
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_CRASH)
        # given that no comment was in resume_params, the resume procedure asks for it
        self.assertTrue(request_comment_mock.called)

    def test_bootstrap(self):
        self_mock = MagicMock()

        LegacyLauncher.bootstrap(self_mock)

        self.assertTrue(self_mock.sa.start_bootstrap.called)
        self.assertTrue(self_mock._run_bootstrap_jobs.called)
        self.assertTrue(self_mock.sa.finish_bootstrap.called)

    def test_setup(self):
        self_mock = MagicMock()
        self_mock._run_setup_jobs.return_value = ["failed1"]

        failed = LegacyLauncher.setup(self_mock)

        self.assertTrue(self_mock.sa.start_setup.called)
        self_mock._save_manifest.assert_called_once_with(interactive=False)
        self_mock.configuration.get_value.assert_called_once_with(
            "test selection", "forced"
        )
        self.assertTrue(self_mock._run_setup_jobs.called)
        self.assertTrue(self_mock.sa.finish_setup.called)
        self.assertEqual(failed, ["failed1"])

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
    def test__resume_session_crash_non_blocker(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock.sa.get_job_state.return_value.effective_certification_status = (
            "non-blocker"
        )

        session_metadata_mock = (
            self_mock.sa.prepare_resume_session.return_value
        )
        session_metadata_mock.flags = ["testplanless"]

        LegacyLauncher._resume_session(
            self_mock, "session_id", IJobResult.OUTCOME_CRASH, None
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(result_dict["outcome"], IJobResult.OUTCOME_CRASH)

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.request_comment")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
    def test__resume_session_skip_blocker(
        self, request_comment_mock, memory_job_result_mock
    ):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            LegacyLauncher._resume_session, self_mock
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

        LegacyLauncher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(
            result_dict["outcome"], IJobResult.OUTCOME_MANUAL_SKIP
        )
        # given that no comment was in resume_params, the resume procedure asks for it
        self.assertTrue(request_comment_mock.called)

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
    def test__resume_session_skip_non_blocker(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            LegacyLauncher._resume_session, self_mock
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

        LegacyLauncher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        args, _ = memory_job_result_mock.call_args_list[-1]
        result_dict, *_ = args
        self.assertEqual(
            result_dict["outcome"], IJobResult.OUTCOME_MANUAL_SKIP
        )

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
    def test__resume_session_rerun(self, memory_job_result_mock):
        self_mock = MagicMock()
        self_mock._resume_session = partial(
            LegacyLauncher._resume_session, self_mock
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

        LegacyLauncher._resume_session_via_resume_params(
            self_mock, resume_params_mock
        )

        # we don't use job result of rerun jobs
        self.assertFalse(self_mock.sa.use_job_result.called)

    @patch("checkbox_ng.launcher.local.MemoryJobResult")
    @patch("checkbox_ng.launcher.local.newline_join", new=MagicMock())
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

        LegacyLauncher._resume_session(self_mock, "session_id", None, None)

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

        outcome = LegacyLauncher._get_autoresume_outcome_last_job(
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

        outcome = LegacyLauncher._get_autoresume_outcome_last_job(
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

        outcome = LegacyLauncher._get_autoresume_outcome_last_job(
            self_mock, metadata_mock
        )

        self.assertEqual(outcome, IJobResult.OUTCOME_PASS)

    def test__resumed_session(self):
        self_mock = MagicMock()

        with LegacyLauncher._resumed_session(self_mock, "session_id"):
            self.assertTrue(self_mock.sa.prepare_resume_session.called)
            self.assertFalse(self_mock.ctx.reset_sa.called)
        self.assertTrue(self_mock.ctx.reset_sa.called)

    def test__should_autoresume_last_run_no_candidate(self):
        self_mock = MagicMock()

        self.assertFalse(
            LegacyLauncher._should_autoresume_last_run(self_mock, [])
        )

    @patch("os.getenv", return_value="checkbox22")
    @patch("checkbox_ng.launcher.local.input")
    @patch("checkbox_ng.launcher.local._logger")
    def test__should_autoresume_last_run_incompatible_session_snaps(
        self, _logger_mock, input_mock, os_getenv_mock
    ):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            LegacyLauncher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")

        self_mock.sa.prepare_resume_session.side_effect = IncompatibleJobError

        self.assertFalse(
            LegacyLauncher._should_autoresume_last_run(
                self_mock, [session_mock]
            )
        )
        # very important here that we print errors and stop because else the
        # user is left wondering why the session didn't autoresume
        self.assertTrue(_logger_mock.error.called)
        self.assertTrue(input_mock.called)

    @patch("os.getenv", return_value=None)
    @patch("checkbox_ng.launcher.local.input")
    @patch("checkbox_ng.launcher.local._logger")
    def test__should_autoresume_last_run_incompatible_session_debs(
        self, _logger_mock, input_mock, os_getenv_mock
    ):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            LegacyLauncher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")

        self_mock.sa.prepare_resume_session.side_effect = IncompatibleJobError

        self.assertFalse(
            LegacyLauncher._should_autoresume_last_run(
                self_mock, [session_mock]
            )
        )
        # very important here that we print errors and stop because else the
        # user is left wondering why the session didn't autoresume
        self.assertTrue(_logger_mock.error.called)
        self.assertTrue(input_mock.called)

    def test__should_autoresume_last_run_no_testplan(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            LegacyLauncher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")
        metadata_mock = MagicMock(app_blob=b"{}")
        self_mock.sa.prepare_resume_session.return_value = metadata_mock

        self.assertFalse(
            LegacyLauncher._should_autoresume_last_run(
                self_mock, [session_mock]
            )
        )

    def test__should_autoresume_last_run_no_running_job_name(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            LegacyLauncher._resumed_session, self_mock
        )
        session_mock = MagicMock(id="session_id")
        metadata_mock = MagicMock(
            app_blob=b'{"testplan_id" : "testplan_id"}', running_job_name=None
        )
        self_mock.sa.prepare_resume_session.return_value = metadata_mock

        self.assertFalse(
            LegacyLauncher._should_autoresume_last_run(
                self_mock, [session_mock]
            )
        )

    def test__should_autoresume_last_run_manual_job(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            LegacyLauncher._resumed_session, self_mock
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
            LegacyLauncher._should_autoresume_last_run(
                self_mock, [session_mock]
            )
        )

    def test__should_autoresume_last_run_yes(self):
        self_mock = MagicMock()
        self_mock._resumed_session = partial(
            LegacyLauncher._resumed_session, self_mock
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
            LegacyLauncher._should_autoresume_last_run(
                self_mock, [session_mock]
            )
        )

    def test__auto_resume_session_from_ctx(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="session_to_resume")
        self_mock.ctx.args.session_id = "session_to_resume"

        self.assertTrue(
            LegacyLauncher._auto_resume_session(
                self_mock, [resume_candidate_mock]
            )
        )
        self.assertTrue(self_mock._resume_session.called)

    def test__auto_resume_session_from_ctx_unknown_session(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="some_other_session")
        self_mock.ctx.args.session_id = "session_to_resume"

        with self.assertRaises(RuntimeError):
            self.assertTrue(
                LegacyLauncher._auto_resume_session(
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
            LegacyLauncher._auto_resume_session(
                self_mock, [resume_candidate_mock]
            )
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
            LegacyLauncher._auto_resume_session(
                self_mock, [resume_candidate_mock]
            )
        )
        self.assertFalse(self_mock._resume_session.called)

    def test__auto_resume_session_no_autoresume(self):
        self_mock = MagicMock()
        resume_candidate_mock = MagicMock(id="session_to_resume")
        self_mock.ctx.args.session_id = None
        self_mock._should_autoresume_last_run.return_value = False

        self.assertFalse(
            LegacyLauncher._auto_resume_session(
                self_mock, [resume_candidate_mock]
            )
        )
        self.assertFalse(self_mock._resume_session.called)

    @patch("checkbox_ng.launcher.local.load_configs")
    @patch("checkbox_ng.launcher.local.Colorizer", new=MagicMock())
    @patch("checkbox_ng.launcher.local.time.sleep", new=Mock())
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

        LegacyLauncher.invoked(self_mock, ctx_mock)

    def test__save_manifest_no_or_empty_manifest_repr(self):
        launcher = LegacyLauncher()
        ctx_mock = MagicMock()
        launcher.ctx = ctx_mock

        cases = [
            ("None", None),
            ("Empty", {}),
        ]

        for case_name, manifest_repr in cases:
            with self.subTest(case=case_name):
                ctx_mock.sa.get_manifest_repr.return_value = manifest_repr
                launcher._save_manifest(interactive=True)
                self.assertEqual(ctx_mock.sa.save_manifest.call_count, 0)

    @patch("checkbox_ng.launcher.local.ManifestBrowser")
    def test__save_manifest_interactive_with_visible_manifests(
        self, mock_browser_class
    ):

        launcher = LegacyLauncher()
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

    @patch("checkbox_ng.launcher.local.ManifestBrowser")
    def test__save_manifest_interactive_no_visible_manifests(
        self, mock_browser_class
    ):
        launcher = LegacyLauncher()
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

    @patch("checkbox_ng.launcher.local.ManifestBrowser")
    def test__save_manifest_non_interactive(self, mock_browser_class):
        launcher = LegacyLauncher()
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

    @patch("checkbox_ng.launcher.local.CategoryBrowser")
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

        LegacyLauncher._pick_jobs_to_run(self_mock)

        self_mock.sa.use_alternate_selection.assert_called_once_with(["job1"])
        self_mock._save_manifest.assert_called_once_with(interactive=True)
        self.assertEqual(
            [mock_call[0] for mock_call in manager.mock_calls],
            ["use_alternate_selection", "save_manifest"],
        )

    @patch("checkbox_ng.launcher.local.CategoryBrowser")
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

        LegacyLauncher._pick_jobs_to_run(self_mock)

        self.assertFalse(self_mock.sa.use_alternate_selection.called)
        self_mock._save_manifest.assert_called_once_with(interactive=True)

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

        LegacyLauncher._select_test_plan_and_continue(self_mock)

        self.assertTrue(self_mock.sa.select_test_plan.called)


@patch("os.makedirs", new=MagicMock())
@patch("checkbox_ng.launcher.local.time.sleep", new=Mock())
class TestLauncherReturnCodes(TestCase):
    def setUp(self):
        load_configs_mock = patch(
            "checkbox_ng.launcher.local.load_configs",
            return_value=Configuration(),
        )
        load_configs_mock.start()
        self.addCleanup(load_configs_mock.stop)
        self.launcher = LegacyLauncher()
        self.launcher._configure_restart = Mock()
        self.launcher._prepare_transports = Mock()
        self.launcher._maybe_rerun_jobs = Mock(return_value=False)
        self.launcher._maybe_auto_rerun_jobs = Mock(return_value=False)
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

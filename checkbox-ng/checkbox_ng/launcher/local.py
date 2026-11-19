import contextlib
import fnmatch
import gettext
import json
import logging
import os
import shlex
import socket
import sys
import time
from argparse import SUPPRESS
from functools import lru_cache

from checkbox_ng.config import load_configs
from checkbox_ng.launcher.controller import RemoteController
from checkbox_ng.launcher.run import Action, NormalUI
from checkbox_ng.launcher.stages import MainLoopStage, ReportsStage
from checkbox_ng.resume_menu import ResumeMenu
from checkbox_ng.urwid_ui import (
    CategoryBrowser,
    ManifestBrowser,
    ReRunBrowser,
    ResumeInstead,
    TestPlanBrowser,
)
from checkbox_ng.user_utils import guess_normal_user
from checkbox_ng.utils import (
    generate_resume_candidate_description,
    newline_join,
    request_comment,
)
from plainbox.abc import IJobResult
from plainbox.impl.color import Colorizer
from plainbox.impl.config import Configuration
from plainbox.impl.execution import UnifiedRunner
from plainbox.impl.result import MemoryJobResult
from plainbox.impl.secure.sudo_broker import sudo_password_provider
from plainbox.impl.session import SessionMetaData
from plainbox.impl.session.assistant import SA_RESTARTABLE, SessionAssistant
from plainbox.impl.session.restart import detect_restart_strategy
from plainbox.impl.session.resume import (
    CorruptedSessionError,
    IncompatibleJobError,
)
from plainbox.impl.session.storage import WellKnownDirsHelper

_ = gettext.gettext

_logger = logging.getLogger("checkbox-ng.launcher.local")


class LegacyLauncher(MainLoopStage, ReportsStage):
    @property
    def sa(self) -> SessionAssistant:
        return self.ctx.sa

    @property
    def C(self):
        return self._C

    def get_sa_api_version(self):
        # value of this never changed and was a part of configuration/launcher
        # that the operator could provide. Nobody used it so let's use the
        # value it is right now.
        return "0.99"

    def get_sa_api_flags(self):
        # the goal of flags was to fine tune clients of the core of checkbox,
        # but since there is one program using the core of checkbox (called
        # checkbox), we can hardcode those
        return [SA_RESTARTABLE]

    def invoked(self, ctx):
        if ctx.args.version:
            import checkbox_ng

            print(checkbox_ng.__version__)
            return
        if ctx.args.verify:
            # validation is always run, so if there were any errors the program
            # exited by now, so validation passed
            print(_("Launcher seems valid."))
            return

        print("Checkbox local has been deprecated and will be removed soon")
        print("Refrain from using this in production")
        if os.getenv("DISABLE_LEGACY_CHECKBOX_BROWNOUT", "0") == "0":
            time.sleep(5)

        self.configuration = load_configs(ctx.args.launcher)
        logging_level = {
            "normal": logging.WARNING,
            "verbose": logging.INFO,
            "debug": logging.DEBUG,
        }[self.configuration.get_value("ui", "verbosity")]
        if not ctx.args.verbose and not ctx.args.debug:
            # Command line args take precendence
            logging.basicConfig(level=logging_level)
        try:
            self._C = Colorizer()
            self.ctx = ctx
            # now we have all the correct flags and options, so we need to
            # replace the previously built SA with the defaults
            self._configure_restart(ctx)
            self._prepare_transports()
            self.resume_candidates = list(ctx.sa.get_resumable_sessions())
            if not self._auto_resume_session(self.resume_candidates):
                something_got_chosen = False
                ctx.sa.use_alternate_configuration(self.configuration)
                self._start_new_session()
                while not something_got_chosen:
                    try:
                        self._select_test_plan_and_continue()
                        self._pick_jobs_to_run()
                        something_got_chosen = True
                    except ResumeInstead:
                        # if resume is done, the old session will be finalized
                        # and the resumed session will now be the current
                        something_got_chosen = self._manually_resume_session(
                            self.resume_candidates
                        )

            if not self.sa.get_static_todo_list():
                return 0
            if "submission_files" in self.configuration.get_value(
                "launcher", "stock_reports"
            ):
                print(f"Reports will be saved to: {self.base_dir}")
            # we initialize the nb of attempts for all the selected jobs...
            for job_id in self.sa.get_dynamic_todo_list():
                job_state = self.sa.get_job_state(job_id)
                job_state.attempts = self.configuration.get_value(
                    "ui", "max_attempts"
                )
            # ... before running them
            self._run_jobs(self.sa.get_dynamic_todo_list())
            if self.is_interactive and not self.configuration.get_value(
                "ui", "auto_retry"
            ):
                while True:
                    if not self._maybe_rerun_jobs():
                        break
            elif self.configuration.get_value("ui", "auto_retry"):
                while True:
                    if not self._maybe_auto_rerun_jobs():
                        break
            self._export_results()
            ctx.sa.finalize_session()
            failed = ctx.sa.get_summary()["fail"] != 0
            crashed = ctx.sa.get_summary()["crash"] != 0
            return 0 if not failed and not crashed else 1
        except KeyboardInterrupt:
            return 1

    @property
    def is_interactive(self):
        """
        Flag indicating that this is an interactive invocation.

        We can then interact with the user when we encounter OUTCOME_UNDECIDED.
        """
        return (
            self.configuration.get_value("ui", "type") == "interactive"
            and sys.stdin.isatty()
            and sys.stdout.isatty()
        )

    def _configure_restart(self, ctx):
        try:
            _ = detect_restart_strategy(session_type="local")
        except LookupError as exc:
            _logger.warning(exc)
            _logger.warning(gettext.gettext("Automatic restart disabled!"))
            return

        snap_name = os.getenv("SNAP_NAME")
        if snap_name:
            # NOTE: This implies that any snap wishing to include a
            # Checkbox snap to be autostarted creates a snapcraft
            # app called "checkbox-cli"
            respawn_cmd = [f"/snap/bin/{snap_name}.checkbox-cli"]
        else:
            respawn_cmd = [sys.argv[0]]  # entry-point to checkbox
        respawn_cmd.append("launcher")
        if ctx.args.launcher:
            respawn_cmd.append(os.path.abspath(ctx.args.launcher))
        respawn_cmd.append("--resume")

        def join_cmd(args):
            try:
                return shlex.join(args)
            except AttributeError:
                return " ".join(shlex.quote(x) for x in args)

        ctx.sa.configure_application_restart(
            lambda session_id: [join_cmd(respawn_cmd + [session_id])]
        )

    @contextlib.contextmanager
    def _resumed_session(self, session_id):
        """
        Used to temporarily resume a session to inspect it, abandoning it
        before exiting the context
        """
        try:
            # reload the list of resumable_session in SA
            yield self.sa.prepare_resume_session(session_id)
        finally:
            self.ctx.reset_sa()

    def _should_autoresume_last_run(self, resume_candidates):
        try:
            last_abandoned_session = resume_candidates[0]
        except IndexError:
            return False
        try:
            with self._resumed_session(last_abandoned_session.id) as metadata:
                app_blob = json.loads(metadata.app_blob.decode("UTF-8"))

                if not app_blob.get("testplan_id"):
                    return False

                self.sa.select_test_plan(app_blob["testplan_id"])
                if SessionMetaData.FLAG_SETTING_UP in self.sa._metadata.flags:
                    return True
                self.sa.bootstrap()

                if not metadata.running_job_name:
                    return False

                job_state = self.sa.get_job_state(metadata.running_job_name)
                if job_state.job.plugin != "shell":
                    return False
                return True
        except (CorruptedSessionError, IncompatibleJobError) as ije:
            # last resumable session is incompatible, produce a helpful log
            _logger.error(
                "Checkbox tried to resume last session (%s), but the "
                "content of Checkbox Providers has changed.",
                last_abandoned_session.id,
            )
            _logger.error(str(ije))
            _logger.error(
                "To resume it either revert the latest Checkbox snap refresh"
            )
            _logger.error(
                "or roll back the relevant provider debian package first"
            )

            input("\nPress enter to start Checkbox.")
            return False

    def _auto_resume_session(self, resume_candidates):
        """
        Check if there was a request to auto-resume a session.

        The ID of the session to be resumed is kept in the object, in the
        args context.
        Returns True if a session was resumed, False otherwise.
        Can raises various exceptions if there are problem with resuming
        the session.
        """
        if self.ctx.args.session_id:
            requested_sessions = [
                s
                for s in resume_candidates
                if (s.id == self.ctx.args.session_id)
            ]
            if requested_sessions:
                # session_ids are unique, so there should be only 1
                self._resume_session(
                    requested_sessions[0].id, IJobResult.OUTCOME_UNDECIDED
                )
                return True
            else:
                raise RuntimeError("Requested session is not resumable!")
        elif self.ctx.args.clear_old_sessions:
            return False
        elif self._should_autoresume_last_run(resume_candidates):
            last_session = resume_candidates[0]
            self._resume_session(last_session.id, None)
            return True
        return False

    def _manually_resume_session(self, resume_candidates):
        """
        Run the interactive resume menu.
        Returns True if a session was resumed, False otherwise.
        """
        entries = [
            (
                candidate.id,
                generate_resume_candidate_description(candidate),
                candidate.metadata.remaining_todo_jobs,
            )
            for candidate in resume_candidates
        ]
        while True:
            # let's loop until someone selects something else than "delete"
            # in other words, after each delete action let's go back to the
            # resume menu

            resume_params = ResumeMenu(entries).run()
            if resume_params.action == "delete":
                self.sa.delete_sessions([resume_params.session_id])
                self.resume_candidates = list(self.sa.get_resumable_sessions())

                # the entries list is just a copy of the resume_candidates,
                # and it's not updated when we delete a session, so we need
                # to update it manually
                entries = [
                    en for en in entries if en[0] != resume_params.session_id
                ]

                if not entries:
                    # if everything got deleted let's go back to the test plan
                    # selection menu
                    return False
            else:
                break

        if resume_params.session_id:
            self.sa.finalize_session()
            self._resume_session_via_resume_params(resume_params)
            return True
        return False

    def _run_resume_ui_loop(self, resume_candidates):
        for candidate in resume_candidates:
            cmd = self._pick_action_cmd(
                [
                    Action("r", _("resume this session"), "resume"),
                    Action("n", _("next session"), "next"),
                    Action("c", _("create new session"), "create"),
                    Action("d", _("delete old sessions"), "delete"),
                ],
                _("Do you want to resume session {0!a}?").format(candidate.id),
            )
            if cmd == "next":
                continue
            elif cmd == "create" or cmd is None:
                return False
            elif cmd == "resume":
                self._resume_session(candidate)
                return True
            elif cmd == "delete":
                ids = [candidate.id for candidate in resume_candidates]
                self._delete_old_sessions(ids)
                return False

    def _resume_session_via_resume_params(self, resume_params):
        if resume_params.action:
            outcome = {
                "pass": IJobResult.OUTCOME_PASS,
                "fail": IJobResult.OUTCOME_FAIL,
                "skip": IJobResult.OUTCOME_MANUAL_SKIP,
                "rerun": IJobResult.OUTCOME_UNDECIDED,
            }[resume_params.action]
        else:
            outcome = None
        return self._resume_session(
            resume_params.session_id, outcome, resume_params.comments
        )

    def _get_autoresume_outcome_last_job(self, metadata):
        """
        Calculates the result of the latest running job given its flags. This
        is used to automatically resume a session and assign an outcome to the
        job that interrupted the session. If the interruption is due to a
        noreturn job (for example, reboot), the job will be marked as passed,
        else, if the job made Checkbox crash, it will be marked as crash. If
        the job has a recorded outcome (so the session was interrupted after
        assigning the outcome and before starting a new job) it will be used
        instead.
        """
        job_state = self.sa.get_job_state(metadata.running_job_name)
        if job_state.result.outcome:
            return job_state.result.outcome
        elif "noreturn" in (job_state.job.flags or set()):
            return IJobResult.OUTCOME_PASS
        return IJobResult.OUTCOME_CRASH

    def load_configs_from_app_blob(self, app_blob):
        """
        Load the configs taking into consideration the app_blob. This recovers
        the original launcher that was provided to the session and loads the
        configs from disk
        """
        if "launcher" in app_blob:
            resumed_launcher = Configuration.from_text(
                app_blob["launcher"], "Resume launcher"
            )
        else:
            resumed_launcher = Configuration()
        config = load_configs(cfg=resumed_launcher)
        self.sa.use_alternate_configuration(config)

    def _resume_session(
        self, session_id: str, outcome: "IJobResult|None", comments=[]
    ):
        """
        Resumes the session with the given session_id assigning to the latest
        running job the given outcome. If outcome is not provided it will be
        calculated from the function _get_autoresume_outcome_last_job. The
        function calling this function expects the session to be ready (post
        bootstrap for sessions with a testplan)
        """
        metadata = self.sa.prepare_resume_session(session_id)
        if "testplanless" not in metadata.flags:
            app_blob = json.loads(metadata.app_blob.decode("UTF-8"))
            test_plan_id = app_blob["testplan_id"]
            self.load_configs_from_app_blob(app_blob)
            self.sa.select_test_plan(test_plan_id)
            # when setting up, the testplan is not yet bootstrapped, we have to
            # resume setting up after use_job_result
            if self.sa.setting_up():
                # prepare the session to re-start bootstrapping
                self.sa.resume_setup()
            else:
                self.sa.bootstrap()

            if outcome is None:
                outcome = self._get_autoresume_outcome_last_job(metadata)

        # If there are more jobs to run, resume the session and modify the
        # last job result.
        if metadata.remaining_todo_jobs:
            last_job = metadata.running_job_name
            is_cert_blocker = (
                self.sa.get_job_state(last_job).effective_certification_status
                == "blocker"
            )
            # If we resumed maybe not rerun the same, probably broken job
            result_dict = {"comments": comments, "outcome": outcome}
            if outcome == IJobResult.OUTCOME_PASS:
                result_dict["comments"] = newline_join(
                    result_dict["comments"], "Passed after resuming execution"
                )

            elif outcome == IJobResult.OUTCOME_FAIL:
                if is_cert_blocker and not comments:
                    result_dict["comments"] = request_comment("why it failed")
                else:
                    result_dict["comments"] = newline_join(
                        result_dict["comments"],
                        "Failed after resuming execution",
                    )
            elif outcome == IJobResult.OUTCOME_MANUAL_SKIP:
                if is_cert_blocker and not comments:
                    result_dict["comments"] = request_comment(
                        "why you want to skip it"
                    )
                else:
                    result_dict["comments"] = newline_join(
                        result_dict["comments"],
                        "Skipped after resuming execution",
                    )
            elif outcome == IJobResult.OUTCOME_CRASH:
                if is_cert_blocker and not comments:
                    result_dict["comments"] = request_comment("why it failed")
                else:
                    result_dict["comments"] = newline_join(
                        result_dict["comments"],
                        "Crashed after resuming execution",
                    )
            elif outcome == IJobResult.OUTCOME_UNDECIDED:
                # if we don't call use_job_result it means we'll rerun the job
                return
            else:
                raise ValueError(f"Unsupported outcome for resume {outcome}")
            result = MemoryJobResult(result_dict)
            self.sa.use_job_result(last_job, result)
        if self.sa.setting_up():
            self.setup()
            self.bootstrap()
        if "testplanless" not in metadata.flags:
            self.sa.update_app_blob(json.dumps(app_blob).encode("UTF-8"))

    def bootstrap(self):
        bs_jobs = self.sa.start_bootstrap()
        self._run_bootstrap_jobs(bs_jobs)
        self.sa.finish_bootstrap()

    def setup(self):
        setup_jobs = self.sa.start_setup()
        self._save_manifest(
            interactive=not self.configuration.get_value(
                "test selection", "forced"
            )
        )
        failed_setups = self._run_setup_jobs(setup_jobs)
        self.sa.finish_setup()
        return failed_setups

    @lru_cache(maxsize=1)
    def get_normal_user(self):
        return (
            self.configuration.get_value("agent", "normal_user")
            or guess_normal_user()
        )

    def _start_new_session(self):
        print(_("Preparing..."))
        title = self.ctx.args.title or self.configuration.get_value(
            "launcher", "session_title"
        )
        title = title or self.configuration.get_value("launcher", "app_id")
        app_version = self.configuration.get_value("launcher", "app_version")
        if app_version:
            title += f" {app_version}"
        runner_kwargs = {
            "normal_user_provider": self.get_normal_user,
            "password_provider": sudo_password_provider.get_sudo_password,
            "stdin": None,
        }
        self.sa.start_new_session(title, UnifiedRunner, runner_kwargs)

    def _select_test_plan_and_continue(self):
        if self.configuration.get_value("test plan", "forced"):
            tp_id = self.configuration.get_value("test plan", "unit")
            if not tp_id:
                _logger.error(
                    _(
                        "The test plan selection was forced but no unit was provided"
                    )
                )
                raise SystemExit(1)
            if tp_id not in self.sa.get_test_plans():
                _logger.error(_('The test plan "%s" is not available!'), tp_id)
                raise SystemExit(1)
        elif not self.is_interactive:
            # XXX: this maybe somewhat redundant with validation
            _logger.error(
                _(
                    "Non-interactive session without test plan specified in the "
                    "launcher!"
                )
            )
            raise SystemExit(1)
        else:
            tp_id = self._interactively_pick_test_plan()
            if tp_id is None:
                raise SystemExit(_("No test plan selected."))
        self.sa.select_test_plan(tp_id)
        description = self.ctx.args.message or self.configuration.get_value(
            "launcher", "session_desc"
        )
        app_blob = {"testplan_id": tp_id, "description": description}
        if self.ctx.args.launcher:
            try:
                with open(self.ctx.args.launcher) as f:
                    app_blob["launcher"] = f.read()
            except FileNotFoundError:
                pass
        self.sa.update_app_blob(json.dumps(app_blob).encode("UTF-8"))
        self.setup()
        self.bootstrap()

    def _delete_old_sessions(self, ids):
        completed_ids = [s[0] for s in self.sa.get_old_sessions()]
        self.sa.delete_sessions(completed_ids + ids)

    def _interactively_pick_test_plan(self):
        test_plan_ids = self.sa.get_test_plans()
        filtered_tp_ids = set()
        for filter in self.configuration.get_value("test plan", "filter"):
            filtered_tp_ids.update(fnmatch.filter(test_plan_ids, filter))
        tp_info_list = self._generate_tp_infos(filtered_tp_ids)
        if not tp_info_list:
            print(self.C.RED(_("There were no test plans to select from!")))
            return
        selected_tp = TestPlanBrowser(
            _("Select test plan"),
            tp_info_list,
            self.configuration.get_value("test plan", "unit"),
            len(self.resume_candidates),
        ).run()
        return selected_tp

    def _strtobool(self, val):
        return val.lower() in ("y", "yes", "t", "true", "on", "1")

    def _save_manifest(self, interactive):
        manifest_repr = self.sa.get_manifest_repr()
        if not manifest_repr:
            _logger.info("Skipping saving of the manifest")
            return

        if interactive and ManifestBrowser.has_visible_manifests(
            manifest_repr
        ):
            # Ask the user the values
            to_save_manifest = ManifestBrowser(
                "System Manifest:", manifest_repr
            ).run()
        else:
            # Use the one provided in repr (either non-interactive or no visible manifests)
            to_save_manifest = ManifestBrowser.get_flattened_values(
                manifest_repr
            )

        self.sa.save_manifest(to_save_manifest)

    def _pick_jobs_to_run(self):
        if self.configuration.get_value("test selection", "forced"):
            if self.configuration.manifest:
                self._save_manifest(interactive=False)
            # by default all tests are selected; so we're done here
            return
        job_list = [
            self.sa.get_job(job_id)
            for job_id in self.sa.get_static_todo_list()
        ]
        if not job_list:
            print(self.C.RED(_("There were no tests to select from!")))
            return
        test_info_list = self._generate_job_infos(job_list)
        wanted_set = CategoryBrowser(
            _("Choose tests to run on your system:"), test_info_list
        ).run()
        # no need to set an alternate selection if the job list has not changed
        if len(test_info_list) != len(wanted_set):
            # NOTE: tree.selection is correct but ordered badly. To retain
            # the original ordering we should just treat it as a mask and
            # use it to filter jobs from get_static_todo_list.
            job_id_list = [
                job_id
                for job_id in self.sa.get_static_todo_list()
                if job_id in wanted_set
            ]
            self.sa.use_alternate_selection(job_id_list)
        # Save the manifest only after the alternate selection has been
        # applied, so the manifest prompts cover the jobs the user kept
        # rather than the whole test plan.
        self._save_manifest(interactive=True)

    def _handle_last_job_after_resume(self, last_job):
        if last_job is None:
            return
        if self.ctx.args.session_id:
            # session_id is present only if auto-resume is used
            result_dict = {
                "outcome": IJobResult.OUTCOME_PASS,
                "comments": _("Automatically passed after resuming execution"),
            }
            session_share = WellKnownDirsHelper.session_share(
                self.sa.get_session_id()
            )
            result_path = os.path.join(session_share, "__result")
            if os.path.exists(result_path):
                try:
                    with open(result_path) as f:
                        result_dict = json.load(f)
                        # the only really important field in the result is
                        # 'outcome' so let's make sure it doesn't contain
                        # anything stupid
                        if result_dict.get("outcome") not in [
                            "pass",
                            "fail",
                            "skip",
                        ]:
                            result_dict["outcome"] = IJobResult.OUTCOME_PASS
                except json.JSONDecodeError as e:
                    pass
            print(
                _(
                    "Automatically resuming session. "
                    "Outcome of the previous job: {}".format(
                        result_dict["outcome"]
                    )
                )
            )
            result = MemoryJobResult(result_dict)
            self.sa.use_job_result(last_job, result)
            return

        print(
            _("Previous session run tried to execute job: {}").format(last_job)
        )
        last_job_cert_status = self.sa.get_job_state(
            last_job
        ).effective_certification_status
        result_dict = {"outcome": IJobResult.OUTCOME_NONE, "comments": ""}
        while True:
            cmd = self._pick_action_cmd(
                [
                    Action("c", _("add comment"), "comment"),
                    Action("s", _("skip that job"), "skip"),
                    Action("p", _("mark it as passed and continue"), "pass"),
                    Action("f", _("mark it as failed and continue"), "fail"),
                    Action("r", _("run it again"), "run"),
                ],
                _("What do you want to do with that job?"),
            )
            if cmd == "skip" or cmd is None:
                if (
                    last_job_cert_status == "blocker"
                    and not result_dict["comments"]
                ):
                    print(
                        self.C.RED(
                            _(
                                "This job is required in order to issue a certificate."
                            )
                        )
                    )
                    print(
                        self.C.RED(
                            _(
                                "Please add a comment to explain why you want to skip it."
                            )
                        )
                    )
                    continue
                else:
                    if not result_dict["comments"]:
                        result_dict["comments"] = _(
                            "Skipped after resuming execution"
                        )
                    result_dict["outcome"] = IJobResult.OUTCOME_MANUAL_SKIP
                    result = MemoryJobResult(result_dict)
                    break
            elif cmd == "pass":
                if not result_dict["comments"]:
                    result_dict["comments"] = _(
                        "Passed after resuming execution"
                    )
                result_dict["outcome"] = IJobResult.OUTCOME_PASS
                result = MemoryJobResult(result_dict)
                break
            elif cmd == "fail":
                if (
                    last_job_cert_status == "blocker"
                    and not result_dict["comments"]
                ):
                    print(
                        self.C.RED(
                            _(
                                "This job is required in order to issue a certificate."
                            )
                        )
                    )
                    print(
                        self.C.RED(
                            _("Please add a comment to explain why it failed.")
                        )
                    )
                    continue
                else:
                    if not result_dict["comments"]:
                        result_dict["comments"] = _(
                            "Failed after resuming execution"
                        )
                    result_dict["outcome"] = IJobResult.OUTCOME_FAIL
                    result = MemoryJobResult(result_dict)
                    break
            elif cmd == "comment":
                new_comment = input(
                    self.C.BLUE(_("Please enter your comments:") + "\n")
                )
                if new_comment:
                    result_dict["comments"] += new_comment + "\n"
                continue
            elif cmd == "run":
                result = None
                break
        if result:
            self.sa.use_job_result(last_job, result)

    def _maybe_auto_rerun_jobs(self):
        rerun_candidates = self.sa.get_rerun_candidates("auto")
        # bail-out early if no job qualifies for rerunning
        if not rerun_candidates:
            return False
        # we wait before retrying
        delay = self.configuration.get_value("ui", "delay_before_retry")
        _logger.info(
            _(
                "Waiting {} seconds before retrying failed"
                " jobs...".format(delay)
            )
        )
        time.sleep(delay)
        candidates = self.sa.prepare_rerun_candidates(rerun_candidates)
        self._run_jobs(candidates)
        return True

    def _maybe_rerun_jobs(self):
        # create a list of jobs that qualify for rerunning
        rerun_candidates = self.sa.get_rerun_candidates("manual")
        # bail-out early if no job qualifies for rerunning
        if not rerun_candidates:
            return False
        test_info_list = self._generate_job_infos(rerun_candidates)
        wanted_set = ReRunBrowser(
            _("Select jobs to re-run"), test_info_list, rerun_candidates
        ).run()
        if not wanted_set:
            # nothing selected - nothing to run
            return False
        rerun_candidates = [self.sa.get_job(job_id) for job_id in wanted_set]
        rerun_candidates = self.sa.prepare_rerun_candidates(rerun_candidates)
        # include resource jobs that selected jobs depend on
        self._run_jobs(rerun_candidates)
        return True

    def _get_ui_for_job(self, job):
        class CheckboxUI(NormalUI):
            def considering_job(self, job, job_state):
                pass

        show_out = True
        output = self.configuration.get_value("ui", "output")
        if output == "hide-resource-and-attachment":
            if job.plugin in ("local", "resource", "attachment"):
                show_out = False
        elif output in ["hide", "hide-automated"]:
            if job.plugin in ("shell", "local", "resource", "attachment"):
                show_out = False
        if "suppress-output" in job.get_flag_set():
            show_out = False
        if "use-chunked-io" in job.get_flag_set():
            show_out = True
        if self.ctx.args.dont_suppress_output:
            show_out = True
        return CheckboxUI(self.C.c, show_cmd_output=show_out)

    def register_arguments(self, parser):
        parser.add_argument(
            "launcher",
            metavar=_("LAUNCHER"),
            nargs="?",
            help=_("launcher definition file to use"),
        )
        parser.add_argument(
            "--resume", dest="session_id", metavar="SESSION_ID", help=SUPPRESS
        )
        parser.add_argument(
            "--verify",
            action="store_true",
            help=_("only validate the launcher"),
        )
        parser.add_argument(
            "--title",
            action="store",
            metavar="SESSION_NAME",
            help=_("title of the session to use"),
        )
        parser.add_argument(
            "-m", "--message", help=_("submission description")
        )
        parser.add_argument(
            "--dont-suppress-output",
            action="store_true",
            default=False,
            help=_("Absolutely always show command output"),
        )
        # the next to options are and should be exact copies of what the
        # top-level command offers - this is here so when someone launches
        # checkbox-cli through launcher, they have those options available
        parser.add_argument(
            "-v",
            "--verbose",
            action="store_true",
            help=_("print more logging from checkbox"),
        )
        parser.add_argument(
            "--debug",
            action="store_true",
            help=_("print debug messages from checkbox"),
        )
        parser.add_argument(
            "--clear-cache",
            action="store_true",
            help=_("remove cached results from the system"),
        )
        parser.add_argument(
            "--clear-old-sessions",
            action="store_true",
            help=_("remove previous sessions' data"),
        )
        parser.add_argument(
            "--version",
            action="store_true",
            help=_("show program's version information and exit"),
        )


class ControllerLauncher(RemoteController):
    def register_arguments(self, parser):
        parser.set_defaults(host="127.0.0.1")
        parser.add_argument(
            "launcher", nargs="?", help=_("launcher definition file to use")
        )
        parser.add_argument(
            "--port", type=int, default=18871, help=_("port to connect to")
        )
        parser.add_argument(
            "-u", "--user", help=_("normal user to run non-root jobs")
        )
        parser.add_argument(
            "--clean",
            action="store_true",
            help=(
                "Start a session from a clean slate (reset the agent and "
                "don't try to resume)"
            ),
        )
        parser.add_argument(
            "--version",
            action="store_true",
            help="Prints the version and exits",
        )

    def start_agent_help(self):
        snap_name = os.getenv("SNAP")
        if snap_name:
            return f"snap start {snap_name}"
        starter_name = sys.argv[0]
        return f"{starter_name} run-agent"

    def invoked(self, ctx):
        if ctx.args.version:
            import checkbox_ng

            print(checkbox_ng.__version__)
            return

        try:
            with socket.create_connection(
                (ctx.args.host, ctx.args.port), timeout=1
            ):
                pass
        except OSError:

            raise SystemExit(
                "Checkbox agent is not running on this host. "
                f"Start it with '{self.start_agent_help()}'."
            )
        return super().invoked(ctx)


class Launcher:
    def __new__(cls, *args, **kwargs):
        if os.getenv("ENABLE_LEGACY_CHECKBOX_LOCAL", "0") == "1":
            return LegacyLauncher(*args, **kwargs)
        return ControllerLauncher(*args, **kwargs)

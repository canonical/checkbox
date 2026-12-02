# This file is part of Checkbox.
#
# Copyright 2016-2023 Canonical Ltd.
# Written by:
#   Maciej Kisielewski <maciej.kisielewski@canonical.com>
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
Definition of sub-command classes for checkbox-cli
"""

import contextlib
import gettext
import itertools
import json
import logging
import operator
import os
import re
import sys
import tarfile
from argparse import ArgumentTypeError, RawDescriptionHelpFormatter
from collections import defaultdict
from functools import lru_cache
from string import Formatter
from tempfile import TemporaryDirectory

from checkbox_ng.config import load_configs
from checkbox_ng.launcher.local import Launcher
from checkbox_ng.launcher.run import NormalUI
from checkbox_ng.launcher.stages import MainLoopStage
from checkbox_ng.launcher.startprovider import (
    IQN,
    EmptyProviderSkeleton,
    ProviderSkeleton,
)
from checkbox_ng.user_utils import guess_normal_user
from plainbox.impl.color import Colorizer
from plainbox.impl.execution import UnifiedRunner
from plainbox.impl.highlevel import Explorer
from plainbox.impl.runner import slugify
from plainbox.impl.secure.qualifiers import select_units
from plainbox.impl.secure.sudo_broker import sudo_password_provider
from plainbox.impl.session.restart import detect_restart_strategy
from plainbox.impl.transport import (
    SECURE_ID_PATTERN,
    TransportError,
    get_all_transports,
)
from plainbox.impl.unit.testplan import TestPlanUnitSupport
from plainbox.impl.unit.unit import Unit

_ = Launcher
_ = gettext.gettext

_logger = logging.getLogger("checkbox-ng.launcher.subcommands")


class Submit:
    def register_arguments(self, parser):
        def secureid(secure_id):
            if not re.match(SECURE_ID_PATTERN, secure_id):
                raise ArgumentTypeError(
                    _("must be 15-character (or more) alphanumeric string")
                )
            return secure_id

        parser.add_argument(
            "secure_id",
            metavar=_("SECURE-ID"),
            type=secureid,
            help=_("associate submission with a machine using this SECURE-ID"),
        )
        parser.add_argument(
            "submission",
            metavar=_("SUBMISSION"),
            help=_("The path to the results file"),
        )
        parser.add_argument(
            "-s",
            "--staging",
            action="store_true",
            help=_("Use staging environment"),
        )
        parser.add_argument(
            "-m", "--message", help=_("Submission description")
        )

    def invoked(self, ctx):
        transport_cls = None
        mode = "rb"
        options_string = f"secure_id={ctx.args.secure_id}"
        submission_file = ctx.args.submission
        c3_url = "https://certification.canonical.com"
        if ctx.args.staging:
            c3_url = "https://certification.staging.canonical.com"
        elif os.getenv("C3_URL"):
            c3_url = os.getenv("C3_URL", "").rstrip("/")
        url = "{}/api/v2/submissions/upload/?secure_id={}".format(
            c3_url, ctx.args.secure_id
        )
        from checkbox_ng.certification import SubmissionServiceTransport

        transport_cls = SubmissionServiceTransport
        transport = transport_cls(url, options_string)
        if ctx.args.message:
            tmpdir = TemporaryDirectory()
            with tarfile.open(ctx.args.submission) as tar:
                tar.extractall(tmpdir.name)
            with open(os.path.join(tmpdir.name, "submission.json")) as f:
                json_payload = json.load(f)
            with open(os.path.join(tmpdir.name, "submission.json"), "w") as f:
                json_payload["description"] = ctx.args.message
                json.dump(json_payload, f, sort_keys=True, indent=4)
            new_subm_file = os.path.join(
                tmpdir.name, os.path.basename(ctx.args.submission)
            )
            with tarfile.open(new_subm_file, mode="w:xz") as tar:
                tar.add(tmpdir.name, arcname="")
            submission_file = new_subm_file
        try:
            with open(submission_file, mode) as subm_file:
                result = transport.send(subm_file)
        except (TransportError, OSError) as exc:
            raise SystemExit(exc)
        else:
            if result and "url" in result:
                # TRANSLATORS: Do not translate the {} format marker.
                print(
                    _("Successfully sent, submission status" " at {0}").format(
                        result["url"]
                    )
                )
            elif result and "status_url" in result:
                # TRANSLATORS: Do not translate the {} format marker.
                print(
                    _("Successfully sent, submission status" " at {0}").format(
                        result["status_url"]
                    )
                )
            else:
                # TRANSLATORS: Do not translate the {} format marker.
                print(
                    _("Successfully sent, server response" ": {0}").format(
                        result
                    )
                )


class StartProvider:
    def register_arguments(self, parser):
        parser.add_argument(
            "name",
            metavar=_("name"),
            type=IQN,
            # TRANSLATORS: please keep the YYYY.example... text unchanged or at
            # the very least translate only YYYY and some-name. In either case
            # some-name must be a reasonably-ASCII string (should be safe for a
            # portable directory name)
            help=_("provider name, eg: YYYY.example.org:some-name"),
        )
        parser.add_argument(
            "--empty",
            action="store_const",
            const=EmptyProviderSkeleton,
            default=ProviderSkeleton,
            dest="skeleton",
            help=_("create an empty provider"),
        )

    def invoked(self, ctx):
        ctx.args.skeleton(ctx.args.name).instantiate(
            ".",
            name=ctx.args.name,
            gettext_domain=re.sub("[.:]", "_", ctx.args.name),
        )


class CheckboxUI(NormalUI):
    def considering_job(self, job, job_state):
        pass


class Run(MainLoopStage):
    def register_arguments(self, parser):
        parser.add_argument(
            "PATTERN",
            nargs="*",
            help=_("run jobs matching the given regular expression"),
        )
        parser.add_argument(
            "--non-interactive",
            action="store_true",
            help=_("skip tests that require interactivity"),
        )
        parser.add_argument(
            "-f",
            "--output-format",
            default="com.canonical.plainbox::text",
            metavar=_("FORMAT"),
            help=_(
                "save test results in the specified FORMAT"
                " (pass ? for a list of choices)"
            ),
        )
        parser.add_argument(
            "-p",
            "--output-options",
            default="",
            metavar=_("OPTIONS"),
            help=_(
                "comma-separated list of options for the export mechanism"
                " (pass ? for a list of choices)"
            ),
        )
        parser.add_argument(
            "-o",
            "--output-file",
            default="-",
            metavar=_("FILE"),  # type=FileType("wb"),
            help=_(
                "save test results to the specified FILE"
                " (or to stdout if FILE is -)"
            ),
        )
        parser.add_argument(
            "-t",
            "--transport",
            metavar=_("TRANSPORT"),
            choices=[_("?")] + list(get_all_transports().keys()),
            help=_(
                "use TRANSPORT to send results somewhere"
                " (pass ? for a list of choices)"
            ),
        )
        parser.add_argument(
            "--transport-where",
            metavar=_("WHERE"),
            help=_("where to send data using the selected transport"),
        )
        parser.add_argument(
            "--transport-options",
            metavar=_("OPTIONS"),
            help=_(
                "comma-separated list of key-value options (k=v) to "
                "be passed to the transport"
            ),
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
            "--exact",
            action="store_true",
            help="only expand the test-plan fully qualified ID that exactly matches",
        )

    @property
    def C(self):
        return self._C

    @property
    def sa(self):
        return self.ctx.sa

    @property
    def is_interactive(self):
        """
        Flag indicating that this is an interactive invocation.

        We can then interact with the user when we encounter OUTCOME_UNDECIDED.
        """
        return (
            sys.stdin.isatty()
            and sys.stdout.isatty()
            and not self.ctx.args.non_interactive
        )

    def _get_relevant_units(self, patterns, exact=False):
        if exact:
            return patterns
        providers = self.sa.get_selected_providers()
        root = Explorer(providers).get_object_tree()
        # here handle the patterns one by one to not change the order
        matching_units = [
            root.find_children_by_name([pattern]) for pattern in patterns
        ]
        all_ids = [
            [pattern] if not matches else [match.name for match in matches]
            for matching_unit in matching_units
            for (pattern, matches) in matching_unit.items()
        ]
        all_ids = [id for all_id in all_ids for id in all_id]
        return all_ids

    def invoked(self, ctx):
        try:
            self._C = Colorizer()
            self.ctx = ctx

            self._configure_restart()
            config = load_configs()
            self.sa.use_alternate_configuration(config)
            self.sa.start_new_session(
                self.ctx.args.title or "checkbox-run", UnifiedRunner
            )
            tps = self.sa.get_test_plans()
            self._configure_report()
            selection = self._get_relevant_units(
                ctx.args.PATTERN, ctx.args.exact
            )
            submission_message = self.ctx.args.message
            if len(selection) == 1 and selection[0] in tps:
                self.ctx.sa.update_app_blob(
                    json.dumps(
                        {
                            "testplan_id": selection[0],
                            "description": submission_message,
                        }
                    ).encode("UTF-8")
                )
                self.just_run_test_plan(selection[0])
            else:
                self.ctx.sa.update_app_blob(
                    json.dumps({"description": submission_message}).encode(
                        "UTF-8"
                    )
                )
                self.sa.hand_pick_jobs(selection)
                print(self.C.header(_("Running Selected Jobs")))
                self._run_jobs(self.sa.get_dynamic_todo_list())
                # there might have been new jobs instantiated
                while True:
                    self.sa.hand_pick_jobs(selection)
                    todos = self.sa.get_dynamic_todo_list()
                    if not todos:
                        break
                    self._run_jobs(self.sa.get_dynamic_todo_list())
            self.sa.finalize_session()
            self._print_results()
            return 0 if self.sa.get_summary()["fail"] == 0 else 1
        except KeyboardInterrupt:
            return 1

    def setup(self):
        setup_jobs = self.sa.start_setup()
        self._run_jobs(setup_jobs)
        self.sa.finish_setup()

    def just_run_test_plan(self, tp_id):
        self.sa.select_test_plan(tp_id)
        self.setup()
        self.sa.bootstrap()
        print(self.C.header(_("Running Selected Test Plan")))
        self._run_jobs(self.sa.get_dynamic_todo_list())

    def _configure_report(self):
        """Configure transport and exporter."""
        if self.ctx.args.output_format == "?":
            print_objs("exporter", self.ctx.sa)
            raise SystemExit(0)
        if self.ctx.args.transport == "?":
            print(", ".join(get_all_transports()))
            raise SystemExit(0)
        if not self.ctx.args.transport:
            if self.ctx.args.transport_where:
                _logger.error(
                    _("--transport-where is useless without --transport")
                )
                raise SystemExit(1)
            if self.ctx.args.transport_options:
                _logger.error(
                    _("--transport-options is useless without --transport")
                )
                raise SystemExit(1)
            if self.ctx.args.output_file != "-":
                self.transport = "file"
                self.transport_where = self.ctx.args.output_file
                self.transport_options = ""
            else:
                self.transport = "stream"
                self.transport_where = "stdout"
                self.transport_options = ""
        else:
            if self.ctx.args.transport not in get_all_transports():
                _logger.error(
                    "The selected transport %r is not available",
                    self.ctx.args.transport,
                )
                raise SystemExit(1)
            self.transport = self.ctx.args.transport
            self.transport_where = self.ctx.args.transport_where
            self.transport_options = self.ctx.args.transport_options
        self.exporter = self.ctx.args.output_format
        self.exporter_opts = self.ctx.args.output_options

    def _print_results(self):
        all_transports = get_all_transports()
        transport = get_all_transports()[self.transport](
            self.transport_where, self.transport_options
        )
        print(self.C.header(_("Results")))
        if self.transport == "file":
            print(_("Saving results to {}").format(self.transport_where))
        elif self.transport == "certification":
            print(_("Sending results to {}").format(self.transport_where))
        self.sa.export_to_transport(
            self.exporter, transport, self.exporter_opts
        )

    def _configure_restart(self):
        strategy = detect_restart_strategy(session_type="local")
        snap_name = os.getenv("SNAP_NAME")
        if snap_name:
            # NOTE: This implies that any snap wishing to include a
            # Checkbox snap to be autostarted creates a snapcraft
            # app called "checkbox-cli"
            respawn_cmd = f"/snap/bin/{snap_name}.checkbox-cli"
        else:
            respawn_cmd = sys.argv[0]  # entry-point to checkbox
        respawn_cmd += " --resume {}"  # interpolate with session_id
        self.sa.configure_application_restart(
            lambda session_id: [respawn_cmd.format(session_id)]
        )


class List:
    def register_arguments(self, parser):
        parser.add_argument(
            "GROUP",
            nargs="?",
            choices=Explorer.OBJECT_TYPES,
            help=_("list objects from the specified group"),
        )
        parser.add_argument(
            "-a",
            "--attrs",
            default=False,
            action="store_true",
            help=_("show object attributes"),
        )
        parser.add_argument(
            "-f",
            "--format",
            type=str,
            help=_(
                "output format, as passed to print function. "
                "Use '?' to list possible values. "
                "Use 'json' to print all objects as a json"
            ),
        )

    def invoked(self, ctx):
        # print_objs supports json-printing all-jobs, so we can forward the
        # query if json is requested
        if ctx.args.GROUP == "all-jobs" and ctx.args.format != "json":
            if ctx.args.attrs:
                print_objs("job", ctx.sa, True)

                def filter_fun(u):
                    return u.attrs["template_unit"] == "job"

                print_objs("template", ctx.sa, True, filter_fun)
                print_objs("parametric template", ctx.sa, True)
            jobs = get_all_jobs(ctx.sa)
            if ctx.args.format == "?":
                all_keys = set()
                for job in jobs:
                    all_keys.update(job.keys())
                print(_("Available fields are:"))
                print(", ".join(sorted(list(all_keys))))
                return
            if not ctx.args.format:
                # setting default in parser.add_argument would apply to all
                # the list invocations. We want default to be present only for
                # the 'all-jobs' group.
                ctx.args.format = "id: {full_id}\n{_summary}\n"
            for job in jobs:
                unescaped = ctx.args.format.replace("\\n", "\n").replace(
                    "\\t", "\t"
                )

                class DefaultKeyedDict(defaultdict):
                    def __missing__(self, key):
                        return _("<missing {}>").format(key)

                # formatters are allowed to use special field 'unit_type' so
                # let's add it to the job representation
                assert "unit_type" not in job.keys()
                if job.get("unit") == "parametric template":
                    job["unit_type"] = "parametric template"
                elif job.get("template_unit") == "job":
                    job["unit_type"] = "template_job"
                else:
                    job["unit_type"] = "job"
                print(
                    Formatter().vformat(
                        unescaped, (), DefaultKeyedDict(None, job)
                    ),
                    end="",
                )
            return
        elif ctx.args.format and ctx.args.format != "json":
            print(_("--format applies only to 'all-jobs' group.  Ignoring..."))
        print_objs(
            ctx.args.GROUP,
            ctx.sa,
            ctx.args.attrs,
            json_repr=ctx.args.format == "json",
        )


class Expand:
    def __init__(self):
        self.override_list = []

    @property
    def sa(self):
        return self.ctx.sa

    def register_arguments(self, parser):
        parser.formatter_class = RawDescriptionHelpFormatter
        parser.description = (
            "Expand a given test plan: display all the jobs, templates and "
            "manifest entries that are defined in this test plan and that "
            " would be executed if ran. This is useful to visualize the full "
            "list of units called for complex test plans that consist of many "
            "nested parts with different 'include' and 'exclude' sections.\n\n"
            "NOTE: the elements listed here are not sorted by execution "
            "order. To see the execution order, please use the "
            "'list-bootstrapped' command instead."
        )
        parser.add_argument(
            "TEST_PLAN", help=_("test-plan ID or fully qualified ID to expand")
        )
        parser.add_argument(
            "-f",
            "--format",
            type=str,
            default="text",
            help=_("output format: 'text' or 'json' (default: %(default)s)"),
        )
        parser.add_argument(
            "--exact",
            action="store_true",
            help="only expand the test-plan that exactly matches the fully qualified ID",
        )

    def _get_relevant_manifest_units(self, jobs_and_templates_list):
        """
        Get all manifest units that are cited in the jobs_and_templates_list
        resource expressions
        """
        # get all manifest units
        manifest_units = filter(
            lambda unit: unit.unit == "manifest entry",
            self.sa._context.unit_list,
        )
        # get all jobs/templates that have a requires and do require a manifest
        # entry
        job_requires = []
        for unit in jobs_and_templates_list:
            requires = unit.get_record_value("requires")
            # yaml units have a list requires, pxu units a string
            if isinstance(requires, list):
                requires = "\n".join(requires)
            if requires and "manifest" in requires:
                job_requires.append(requires)

        # only return manifest entries that are actually required by any job in
        # the list
        # Note: This doesn't take into consideration the manifest namespace so
        #       it may be inaccurate (overinclusive) when manifests are aliased
        return filter(
            lambda manifest_unit: any(
                f"manifest.{manifest_unit.partial_id}" in require
                for require in job_requires
            ),
            manifest_units,
        )

    def invoked(self, ctx):
        self.ctx = ctx
        session_title = f"checkbox-expand-{ctx.args.TEST_PLAN}"
        self.sa.start_new_session(session_title)
        tps = self.sa.get_test_plans()
        testplan_id = get_testplan_id_by_id(
            tps, ctx.args.TEST_PLAN, self.sa, ctx.args.exact
        )
        if testplan_id not in tps:
            raise SystemExit("Test plan not found")
        self.sa.select_test_plan(testplan_id)
        all_jobs_and_templates = [
            unit
            for unit in self.sa._context.state.unit_list
            if unit.unit in ["job", "template", "parametric template"]
        ]
        tp = self.sa._context._test_plan_list[0]
        tp_us = TestPlanUnitSupport(tp)
        self.override_list = tp_us.override_list

        jobs_and_templates_list = select_units(
            all_jobs_and_templates,
            [tp.get_mandatory_qualifier()] + [tp.get_qualifier()],
        )
        relevant_manifest_units = self._get_relevant_manifest_units(
            jobs_and_templates_list
        )

        units_to_print = itertools.chain(
            relevant_manifest_units, iter(jobs_and_templates_list)
        )
        obj_list = []
        for unit in units_to_print:
            obj = (
                {
                    field: unit.get_record_value(field)
                    for field in unit._raw_data
                }
                if unit.is_parametric
                else unit._raw_data.copy()
            )
            obj["unit"] = unit.unit
            obj["id"] = unit.id  # To get the fully qualified id
            # these two don't make sense for manifest units
            if unit.unit != "manifest entry":
                obj["certification-status"] = (
                    self.get_effective_certification_status(unit)
                )
                if unit.template_id:
                    obj["template-id"] = unit.template_id
            obj_list.append(obj)

        obj_list.sort(key=lambda x: x.get("template-id", x["id"]) or x["id"])

        if ctx.args.format == "json":
            json.dump(obj_list, sys.stdout, sort_keys=True)
        else:
            for obj in obj_list:
                if obj["unit"] == "template":
                    print("Template '{}'".format(obj["template-id"]))
                elif obj["unit"] == "parametric template":
                    print(
                        "Parametric template '{}'".format(obj["template-id"])
                    )
                elif obj["unit"] == "manifest entry":
                    print("Manifest '{}'".format(obj["id"]))
                elif obj["unit"] == "job":
                    print("Job '{}'".format(obj["id"]))
                else:
                    raise AssertionError(
                        "Unknown unit type {}".format(obj["unit"])
                    )

    # TODO: This function is a duplicate of
    # plainbox.impl.session.state.SessionDeviceContext._override_update()
    # which itself uses JobState.apply_overrides(). The reason is in expand,
    # we cannot use anything from the job or the session state. This should
    # probably be refactored, given that the overrides are available at test
    # plan level and should not be part of the job state to begin with...
    def get_effective_certification_status(self, unit):
        if unit.unit in ("template", "parametric template"):
            unit_id = unit.template_id
        else:
            unit_id = unit.id
        for regex, override_field_list in self.override_list:
            if re.match(regex, unit_id):
                with contextlib.suppress(IndexError):
                    cert_overrides = [
                        value
                        for (field, value) in override_field_list
                        if field == "certification_status"
                    ]
                    # highest priority is last, list is in "inverse dept" order
                    return cert_overrides[-1]
        if hasattr(unit, "certification_status"):
            return unit.certification_status
        return "non-blocker"


class ListBootstrapped:
    @property
    def sa(self):
        return self.ctx.sa

    @lru_cache(maxsize=1)
    def get_normal_user(self):
        return self.ctx.args.normal_user or guess_normal_user()

    def register_arguments(self, parser):
        parser.add_argument(
            "--exact",
            action="store_true",
            help="only bootstrap test-plan that exactly match fully qualified ID",
        )
        parser.add_argument("TEST_PLAN", help=_("test-plan id to bootstrap"))
        parser.add_argument(
            "-f",
            "--format",
            type=str,
            default="{full_id}\n",
            help=_(
                "output format, as passed to print function. "
                "Use '?' to list possible values. "
                "Use 'json' to print all objects as a json"
            ),
        )
        parser.add_argument(
            "--normal-user",
            help="Normal non-root user to use during bootstrap",
        )

    def invoked(self, ctx):
        self.ctx = ctx
        runner_kwargs = {
            "normal_user_provider": self.get_normal_user,
            "password_provider": sudo_password_provider.get_sudo_password,
            "stdin": None,
        }
        self.sa.start_new_session(
            "checkbox-listing-ephemeral", UnifiedRunner, runner_kwargs
        )

        tps = self.sa.get_test_plans()
        testplan_id = get_testplan_id_by_id(
            tps, ctx.args.TEST_PLAN, self.sa, ctx.args.exact
        )
        if testplan_id not in tps:
            raise SystemExit("Test plan not found")
        self.sa.select_test_plan(testplan_id)
        self.sa.bootstrap()

        jobs = []
        for job in self.sa.get_static_todo_list():
            job_unit = self.sa.get_job(job)

            # use get_record_value to apply template expansions else all values
            # beside id and partial_id would be un-templated in the output
            attrs = {
                field: job_unit.get_record_value(field)
                for field in job_unit._raw_data
            }
            attrs["full_id"] = job_unit.id
            attrs["id"] = job_unit.partial_id
            attrs["certification_status"] = self.ctx.sa.get_job_state(
                job
            ).effective_certification_status

            jobs.append(attrs)
        if ctx.args.format == "?":
            all_keys = set()
            for job in jobs:
                all_keys.update(job.keys())
            print(_("Available fields are:"))
            print(", ".join(sorted(list(all_keys))))
            return
        if ctx.args.format == "json":
            json.dump(jobs, sys.stdout)
        elif ctx.args.format:
            for job in jobs:
                unescaped = ctx.args.format.replace("\\n", "\n").replace(
                    "\\t", "\t"
                )

                class DefaultKeyedDict(defaultdict):
                    def __missing__(self, key):
                        return _("<missing {}>").format(key)

                print(
                    Formatter().vformat(
                        unescaped, (), DefaultKeyedDict(None, job)
                    ),
                    end="",
                )
        else:
            for job_id in jobs:
                print(job_id)


class TestPlanExport:
    @property
    def sa(self):
        return self.ctx.sa

    def register_arguments(self, parser):
        parser.add_argument("TEST_PLAN", help=_("test-plan id to bootstrap"))
        parser.add_argument("-n", "--nofake", action="store_true")

    def invoked(self, ctx):
        self.ctx = ctx
        if ctx.args.nofake:
            self.sa.start_new_session("tp-export-ephemeral")
        else:
            from plainbox.impl.execution import FakeJobRunner

            self.sa.start_new_session("tp-export-ephemeral", FakeJobRunner)
            self.sa._context.state._fake_resources = True
        tps = self.sa.get_test_plans()
        if ctx.args.TEST_PLAN not in tps:
            raise SystemExit("Test plan not found")
        self.sa.select_test_plan(ctx.args.TEST_PLAN)
        self.sa.bootstrap()
        path = self.sa.export_to_file(
            "com.canonical.plainbox::tp-export",
            [],
            self.sa._manager.storage.location,
            slugify(self.sa._manager.test_plans[0].name),
        )
        print(path)


def get_testplan_id_by_id(tps, testplan_id, sa, exact=False):
    """
    Searches for a testplan that matches the given testplan_id

    The input id may not match the testplan id because it is missing the
    namespace. When the search is not exact, this searches any test plan that
    has the same id ignoring the namespace.
    """
    if exact:
        return testplan_id
    if testplan_id in tps:
        # no need to search for the testplan id
        return testplan_id
    providers = sa.get_selected_providers()
    root = Explorer(providers).get_object_tree()

    relevant = root.find_children_by_name([testplan_id], exact).values()
    relevant = [unit for units in relevant for unit in units]
    if len(relevant) > 1:
        raise SystemExit(
            "More than one testplan match the id {}. Use either:\n- {}".format(
                testplan_id, "\n- ".join(unit.name for unit in relevant)
            )
        )
    if relevant:
        return relevant[0].name
    return testplan_id  # parent will fail


def get_all_jobs(sa):
    providers = sa.get_selected_providers()
    root = Explorer(providers).get_object_tree()

    def get_jobs(obj):
        jobs = []
        if obj.group == "parametric template":
            attrs = dict(obj._impl._raw_data)
            attrs["full_id"] = obj.name
            jobs.append(attrs)
        if obj.group == "job" or (
            obj.group == "template" and obj.attrs["template_unit"] == "job"
        ):
            unit = obj._impl
            attrs = (
                {
                    field: unit.get_record_value(field)
                    for field in unit._raw_data
                }
                if unit.is_parametric
                else dict(unit._raw_data.copy())
            )
            attrs["full_id"] = obj.name
            jobs.append(attrs)
        for child in obj.children:
            jobs += get_jobs(child)
        return jobs

    return sorted(get_jobs(root), key=operator.itemgetter("full_id"))


def print_objs(group, sa, show_attrs=False, filter_fun=None, json_repr=False):
    # note: group is unit type (including internal units like File)
    providers = sa.get_selected_providers()
    obj = Explorer(providers).get_object_tree()

    def _show(obj, indent):
        if group is None or obj.group == group:
            # object must satisfy filter_fun (if supplied) to be printed
            if filter_fun and not filter_fun(obj):
                return
            # Display the object name and group
            print(f"{indent}{obj.group} {obj.name!r}")
            indent += "  "
            if show_attrs:
                for key, value in obj.attrs.items():
                    print(f"{indent}{key:15}: {value!r}")
        if obj.children:
            if group is None:
                print("{}{}".format(indent, _("children")))
                indent += "  "
            for child in obj.children:
                _show(child, indent)

    if not json_repr:
        return _show(obj, "")

    assert not filter_fun, "The json exporter doesn't support filtering"

    # all-jobs also includes sources that generate jobs.
    # note: if group is none, everything should be printed
    groups = (
        {group}
        if group != "all-jobs"
        else {"job", "template", "parametric template"}
    )

    to_print = []
    childrens = obj.children
    while childrens:
        obj = childrens.pop()
        childrens += obj.children or []
        if group and obj.group not in groups:
            continue
        obj_repr = {"unit": obj.group, "name": obj.name}
        if show_attrs:
            obj_repr.update(obj.attrs)
        to_print.append(obj_repr)
    json.dump(to_print, sys.stdout)


class Show:
    def register_arguments(self, parser):
        parser.add_argument(
            "IDs", nargs="+", help=_("Show the definitions of objects")
        )
        parser.add_argument(
            "--exact",
            action="store_true",
            help=_(
                "Only show units that exactly match the fully qualified ID"
            ),
        )

    def invoked(self, ctx):
        providers = ctx.sa.get_selected_providers()
        self._searched_names = ctx.args.IDs
        root = Explorer(providers).get_object_tree()
        relevant = root.find_children_by_name(ctx.args.IDs, ctx.args.exact)

        failed = [id for id, founds in relevant.items() if not founds]
        to_prints = [unit for units in relevant.values() for unit in units]

        for to_print in to_prints:
            self._print_obj(to_print)

        if failed:
            raise SystemExit("Failed to find: {}".format(", ".join(failed)))

    def _print_obj(self, obj):
        if isinstance(obj._impl, Unit) and obj._impl.is_parametric:
            unit = obj._impl
            print("origin:", unit.origin)
            for field in unit._raw_data:
                print("{}: {}".format(field, unit.get_record_value(field)))
            print()
            return
        if "origin" in obj.attrs:
            try:
                print("origin:", obj.attrs["origin"])
                path, line_range = obj.attrs["origin"].rsplit(":", maxsplit=1)
                start_index, end_index = (
                    int(i) for i in line_range.split("-")
                )
                with open(path, encoding="utf-8") as pxu:
                    # origin uses human-like numbering (starts with 1), so we need
                    # to substract 1. The range in origin is inclusive,
                    # so the end_index is right
                    record = pxu.readlines()[start_index - 1 : end_index]
                    print("".join(record))
            except (ValueError, KeyError):
                print(
                    "Could not read the record for {}!".format(obj.attrs["id"])
                )
            except OSError as exc:
                print(
                    "Could not read '{}' containing record for '{}'!".format(
                        path, obj.attrs["id"]
                    )
                )
        else:
            # provider and service does not have origin
            for k, v in obj.attrs.items():
                print(f"{k}: {v}")

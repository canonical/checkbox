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

import json
from functools import partial
from io import StringIO
from unittest import TestCase
from unittest.mock import MagicMock, Mock, mock_open, patch

from checkbox_ng.launcher.subcommands import (
    Expand,
    List,
    ListBootstrapped,
    Run,
    Show,
    get_testplan_id_by_id,
    print_objs,
)
from plainbox.impl.unit.job import JobDefinition
from plainbox.impl.unit.parametric_template import ParametricTemplateUnit
from plainbox.impl.unit.template import TemplateUnit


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

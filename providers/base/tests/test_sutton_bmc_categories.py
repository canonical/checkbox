import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

import yaml
from plainbox.impl.depmgr import DependencySolver
from plainbox.impl.exporter import SessionStateExporterBase
from plainbox.impl.job import JobDefinition
from plainbox.impl.result import IJobResult
from plainbox.impl.result import MemoryJobResult
from plainbox.impl.session import SessionState
from plainbox.impl.unit.category import CategoryUnit


class SuttonBmcCategoryTests(TestCase):
    class Exporter(SessionStateExporterBase):
        def dump(self, data, stream):
            pass

    def test_bmc_credentials_are_collected_before_independent_checks(self):
        units_dir = Path(__file__).resolve().parents[1] / "units/sutton-bmc"
        with (units_dir / "jobs.yaml").open(encoding="utf-8") as stream:
            definitions = {
                job["id"]: job for job in yaml.safe_load_all(stream)
            }
        with (units_dir / "test-plan.yaml").open(encoding="utf-8") as stream:
            plan = yaml.safe_load(stream)
        ids = [
            "sutton-bmc/credentials",
            "sutton-bmc/dashboard",
            "sutton-bmc/sensors",
            "sutton-bmc/inventory",
        ]
        self.assertEqual(plan["include"][:4], ids)
        self.assertEqual(definitions[ids[0]]["plugin"], "shell")
        self.assertEqual(
            definitions[ids[0]]["command"],
            "bmc_cli.py credentials --password-stdin --tls-name megarac.com",
        )
        for before, after, subcommand in zip(
            ids, ids[1:], ("dashboard", "sensor", "inventory")
        ):
            self.assertEqual(definitions[after]["after"], [before])
            self.assertIn(
                "bmc_cli.py {} --saved-credentials".format(subcommand),
                definitions[after]["command"],
            )
            self.assertNotIn("--password-stdin", definitions[after]["command"])
            self.assertNotIn(
                "--certificate-sha256", definitions[after]["command"]
            )
            self.assertNotIn(
                "BMC_FINGERPRINT", definitions[after].get("environ", [])
            )
            self.assertEqual(
                definitions[after]["plugin"], "user-interact-verify"
            )

    def test_network_restoration_is_runnable_after_failed_query(self):
        units_dir = Path(__file__).resolve().parents[1] / "units/sutton-bmc"
        with (units_dir / "jobs.yaml").open(encoding="utf-8") as stream:
            definitions = {
                job["id"]: job for job in yaml.safe_load_all(stream)
            }
        query_id = "sutton-bmc/ipmi_network_isolation"
        restore_id = "sutton-bmc/ipmi_network_restoration"
        self.assertEqual(definitions[restore_id]["plugin"], "manual")
        self.assertEqual(definitions[restore_id]["after"], [query_id])
        self.assertEqual(
            definitions[restore_id]["group"], definitions[query_id]["group"]
        )

        jobs = [
            JobDefinition(definitions[job_id])
            for job_id in (query_id, "sutton-bmc/user_guide", restore_id)
        ]
        session = SessionState(jobs)
        self.assertEqual(session.update_desired_job_list(jobs), [])
        self.assertEqual(
            [job.id for job in session.run_list],
            [query_id, restore_id, "sutton-bmc/user_guide"],
        )
        session.update_job_result(
            jobs[0], MemoryJobResult({"outcome": IJobResult.OUTCOME_FAIL})
        )
        self.assertTrue(session.job_state_map[restore_id].can_start())

    def test_network_query_failure_notifies_tester_to_restore(self):
        units_dir = Path(__file__).resolve().parents[1] / "units/sutton-bmc"
        with (units_dir / "jobs.yaml").open(encoding="utf-8") as stream:
            definitions = {
                job["id"]: job for job in yaml.safe_load_all(stream)
            }
        command = definitions["sutton-bmc/ipmi_network_isolation"][
            "command"
        ].replace("/dev/ipmi0", "/dev/null")
        with tempfile.TemporaryDirectory() as temp_dir:
            for name, status in (("bmc-info", 0), ("ipmi-sensors", 1)):
                tool = Path(temp_dir) / name
                tool.write_text("#!/bin/sh\nexit {}\n".format(status))
                tool.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = temp_dir + os.pathsep + os.defpath
            result = subprocess.run(
                ["sh", "-c", command],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("ipmi-sensors:", result.stdout)
        self.assertIn("Restore BMC network", result.stderr)

    def test_reboot_baselines_run_next_to_their_comparisons(self):
        units_dir = Path(__file__).resolve().parents[1] / "units/sutton-bmc"
        with (units_dir / "jobs.yaml").open(encoding="utf-8") as stream:
            definitions = {
                job["id"]: job for job in yaml.safe_load_all(stream)
            }

        cold_before = "sutton-bmc/ipmi_pre_cold_boot"
        cold_after = "sutton-bmc/ipmi_cold_boot"
        warm_before = "sutton-bmc/ipmi_pre_reboot"
        warm_after = "sutton-bmc/ipmi_reboot"
        self.assertEqual(
            definitions[cold_before]["group"],
            definitions[cold_after]["group"],
        )
        self.assertEqual(
            definitions[warm_before]["group"],
            definitions[warm_after]["group"],
        )
        self.assertNotEqual(
            definitions[cold_before]["group"],
            definitions[warm_before]["group"],
        )
        for before, after in (
            (cold_before, cold_after),
            (warm_before, warm_after),
        ):
            self.assertEqual(definitions[after]["after"], [before])

        selected = [
            cold_before,
            "sutton-bmc/user_guide",
            cold_after,
            warm_before,
            "sutton-bmc/ast_driver",
            warm_after,
        ]
        # RTC resources are outside this selection; keep the ordering edges.
        jobs = [
            JobDefinition(
                {
                    key: value
                    for key, value in definitions[job_id].items()
                    if key != "requires"
                }
            )
            for job_id in selected
        ]
        ordered = DependencySolver.resolve_dependencies(jobs)
        ids = [job.id for job in ordered]
        self.assertEqual(ids.index(cold_after), ids.index(cold_before) + 1)
        self.assertEqual(ids.index(warm_after), ids.index(warm_before) + 1)

    def test_plan_jobs_have_expected_submission_categories(self):
        units_dir = Path(__file__).resolve().parents[1] / "units/sutton-bmc"

        def units(filename):
            with (units_dir / filename).open(encoding="utf-8") as stream:
                return list(yaml.safe_load_all(stream))

        self.assertFalse(list(units_dir.glob("*.pxu")))
        plan = units("test-plan.yaml")[0]
        job_records = units("jobs.yaml")
        categories = units("category.yaml")
        job_by_id = {job["id"]: job for job in job_records}
        plan_ids = plan["include"]
        self.assertEqual(len(plan_ids), 35)
        self.assertEqual(set(plan_ids), set(job_by_id))
        self.assertEqual([job["id"] for job in job_records], plan_ids)
        self.assertIn(
            "ipmi-chassis",
            job_by_id["sutton-bmc/ipmi_network_isolation"]["command"],
        )
        self.assertTrue(
            all(
                not job_id.split("/", 1)[1][:3].isdigit()
                for job_id in plan_ids
            )
        )
        before = "sutton-bmc/ipmi_pre_cold_boot"
        after = "sutton-bmc/ipmi_cold_boot"
        self.assertEqual(plan_ids.index(after), plan_ids.index(before) + 1)
        self.assertEqual(job_by_id[after]["after"], [before])
        self.assertIn(
            "sutton_bmc_boot.py ipmi-cold-boot before",
            job_by_id[before]["command"],
        )
        self.assertEqual(
            job_by_id[after]["command"],
            "sutton_bmc_boot.py ipmi-cold-boot after",
        )
        warm_before = "sutton-bmc/ipmi_pre_reboot"
        warm_after = "sutton-bmc/ipmi_reboot"
        self.assertEqual(
            plan_ids.index(warm_after), plan_ids.index(warm_before) + 1
        )
        self.assertEqual(job_by_id[warm_after]["after"], [warm_before])
        self.assertIn(
            "sutton_bmc_boot.py ipmi-reboot before",
            job_by_id[warm_before]["command"],
        )
        self.assertEqual(
            job_by_id[warm_after]["command"],
            "sutton_bmc_boot.py ipmi-reboot after",
        )
        self.assertEqual(
            job_by_id[before]["flags"],
            ["preserve-locale", "noreturn", "autorestart"],
        )
        self.assertEqual(
            job_by_id[before]["requires"],
            ["rtc.state == 'supported'", "rtc.wakealarm == 'supported'"],
        )

        category_names = {
            "info": "info",
            "documentation": "documentation",
            "installation": "installation",
            "graphics": "graphics",
            "remote-control": "remote-control",
            "in-band-ipmi": "in-band-ipmi",
            "power-management": "power-management",
        }
        self.assertEqual(
            [category["id"] for category in categories], list(category_names)
        )
        category_units = [
            CategoryUnit({"id": category["id"], "name": category["name"]})
            for category in categories
        ]
        jobs = [JobDefinition(job_by_id[job_id]) for job_id in plan_ids]
        session = SessionState(category_units + jobs)
        for job in jobs:
            session.update_job_result(
                job, MemoryJobResult({"outcome": "pass"})
            )
        exporter = self.Exporter(
            [SessionStateExporterBase.OPTION_WITH_CATEGORY_MAP]
        )
        submission = exporter.get_session_data_subset(
            SimpleNamespace(state=session)
        )

        self.assertEqual(submission["category_map"], category_names)
        expected_categories = (
            ["info"] * 4
            + ["documentation"]
            + ["installation"] * 7
            + ["graphics"] * 5
            + ["remote-control"] * 5
            + ["in-band-ipmi"] * 4
            + ["power-management"] * 9
        )
        self.assertEqual(
            [job_by_id[job_id]["category_id"] for job_id in plan_ids],
            expected_categories,
        )
        self.assertEqual(
            [
                submission["result_map"][job_id]["category_id"]
                for job_id in plan_ids
            ],
            expected_categories,
        )

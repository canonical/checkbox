from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from plainbox.impl.exporter import SessionStateExporterBase
from plainbox.impl.job import JobDefinition
from plainbox.impl.result import MemoryJobResult
from plainbox.impl.secure.rfc822 import load_rfc822_records
from plainbox.impl.session import SessionState
from plainbox.impl.unit.category import CategoryUnit


class SuttonBmcCategoryTests(TestCase):
    class Exporter(SessionStateExporterBase):
        def dump(self, data, stream):
            pass

    def test_plan_jobs_have_expected_submission_categories(self):
        units_dir = Path(__file__).resolve().parents[1] / "units/sutton-bmc"

        def records(filename):
            with (units_dir / filename).open(encoding="utf-8") as stream:
                return [record.data for record in load_rfc822_records(stream)]

        plan = records("test-plan.pxu")[0]
        job_records = records("jobs.pxu")
        categories = records("category.pxu")
        job_by_id = {job["id"]: job for job in job_records}
        plan_ids = plan["include"].splitlines()
        self.assertEqual(len(plan_ids), 33)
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
        self.assertEqual(job_by_id[after]["after"], before)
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
        self.assertEqual(job_by_id[warm_after]["after"], warm_before)
        self.assertIn(
            "sutton_bmc_boot.py ipmi-reboot before",
            job_by_id[warm_before]["command"],
        )
        self.assertEqual(
            job_by_id[warm_after]["command"],
            "sutton_bmc_boot.py ipmi-reboot after",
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
            CategoryUnit({"id": category["id"], "name": category["_name"]})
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
            ["info"] * 3
            + ["documentation"]
            + ["installation"] * 7
            + ["graphics"] * 5
            + ["remote-control"] * 5
            + ["in-band-ipmi"] * 3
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

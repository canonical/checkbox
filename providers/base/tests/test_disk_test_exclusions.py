import unittest
from pathlib import Path
from types import SimpleNamespace

import yaml

from plainbox.impl.resource import (
    ExpressionFailedError,
    Resource,
    ResourceProgram,
)
from plainbox.impl.secure.rfc822 import load_rfc822_records


class TestDiskTestExclusions(unittest.TestCase):
    @staticmethod
    def _normalize(doc):
        """Flatten the list fields of a yaml unit into rfc822-style strings."""
        return {
            key: "\n".join(value) if isinstance(value, list) else value
            for key, value in doc.items()
        }

    def test_os_disk_cannot_satisfy_excluded_disk_requirement(self):
        units = Path(__file__).resolve().parents[1] / "units"
        covered_jobs = {
            "disk/stats_{name}",
            "disk/smart_{name}",
            "disk/read_performance_{name}",
            "disk/storage_device_{name}",
            "disk/fstrim_{name}",
            "disk/disk_stress_ng_{name}",
            "disk/disk_stress_ng_sru_{name}",
            "disk/disk_cpu_load_{name}",
            "benchmarks/disk/hdparm-read_{name}",
            "benchmarks/disk/hdparm-cache-read_{name}",
        }
        found_jobs = set()
        resources = {
            "device": [
                Resource({"name": "sda", "ignore_test": "False"}),
                Resource({"name": "sdg", "ignore_test": "True"}),
            ],
        }
        for path in (
            "disk/jobs.yaml",
            "benchmarks/jobs.pxu",
        ):
            with (units / path).open() as stream:
                if path.endswith(".yaml"):
                    records = [
                        SimpleNamespace(data=self._normalize(doc))
                        for doc in yaml.safe_load_all(stream)
                        if doc
                    ]
                else:
                    records = list(load_rfc822_records(stream))
            for record in records:
                job_id = record.data.get("id")
                if job_id not in covered_jobs:
                    continue
                found_jobs.add(job_id)
                with self.subTest(job=job_id):
                    self.assertEqual(
                        record.data.get("template-resource"), "device"
                    )
                    requirements = record.data.get("requires", "")
                    guard = next(
                        (
                            line
                            for line in requirements.splitlines()
                            if "device.ignore_test" in line
                        ),
                        "",
                    )
                    self.assertTrue(guard, "Missing disk exclusion guard")
                    allowed = ResourceProgram(guard.format(name="sda"))
                    self.assertTrue(allowed.evaluate_or_raise(resources))
                    self.assertTrue(
                        allowed.evaluate_or_raise(
                            {"device": [Resource({"name": "sda"})]}
                        )
                    )
                    excluded = ResourceProgram(guard.format(name="sdg"))
                    with self.assertRaises(ExpressionFailedError):
                        excluded.evaluate_or_raise(resources)
        self.assertEqual(found_jobs, covered_jobs)


if __name__ == "__main__":
    unittest.main()

import io
import os
import subprocess
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from sutton_bmc_queries import assess, main, observe, summarize

HEADER = (
    "ID,Name,Type,State,Reading,Units,Event,Lower NR,"
    "Lower C,Lower NC,Upper NC,Upper C,Upper NR\n"
)


def sensor(name, state, reading, lower="N/A", upper="N/A"):
    return (
        f"1,{name},Temperature,{state},{reading},C,N/A,"
        f"N/A,N/A,{lower},{upper},N/A,N/A\n"
    )


class SuttonBmcQueryTests(TestCase):
    def test_outside_bmc_threshold_and_critical_state_are_reported(self):
        readings = HEADER + sensor(
            "CPU temp", "Critical", "96.00", "10.00", "90.00"
        )
        issues, reviews = assess(readings)
        self.assertIn("CPU temp", "\n".join(summarize(issues)))
        self.assertIn("96.00", "\n".join(summarize(issues)))
        self.assertIn("90.00", "\n".join(summarize(issues)))
        self.assertFalse(reviews)

    def test_missing_threshold_is_for_human_review_not_failure(self):
        readings = HEADER + sensor("DIMM temp", "Nominal", "0.00")
        issues, reviews = assess(readings)
        self.assertFalse(issues)
        self.assertIn("DIMM temp", "\n".join(summarize(reviews)))

    def test_missing_state_and_nonnumeric_reading_require_review(self):
        readings = HEADER + sensor("Memory", "N/A", "N/A", "10", "90")
        issues, reviews = assess(readings)
        self.assertFalse(issues)
        self.assertIn("BMC state unavailable", "\n".join(summarize(reviews)))
        self.assertIn("non-numeric reading", "\n".join(summarize(reviews)))

    def test_below_lower_threshold_is_reported_as_alert(self):
        issues, reviews = assess(
            HEADER + sensor("CPU temp", "Nominal", "4", "10", "90")
        )
        self.assertEqual(reviews, [])
        self.assertIn("below lower_non_critical", "\n".join(summarize(issues)))

    def test_repeated_readings_have_one_summary_with_range_and_count(self):
        readings = [
            ("CPU temp", "96.00", "C", "above upper_critical 90.00 C"),
            ("CPU temp", "98.00", "C", "above upper_critical 90.00 C"),
        ]
        self.assertEqual(
            summarize(readings),
            [
                "CPU temp: 96.00-98.00 C (2 readings; "
                "above upper_critical 90.00 C)"
            ],
        )

    def test_nonnumeric_readings_are_grouped_without_duplicating_values(self):
        readings = [
            ("Memory", value, "", "non-numeric reading")
            for value in ("N/A", "N/A", "unknown", "bad", "offline")
        ]
        summary = summarize(readings)[0]
        self.assertIn("5 readings", summary)
        self.assertIn(", ...", summary)
        self.assertEqual(summary.count("N/A"), 1)

    def test_observation_collects_each_sample_and_both_endpoints(self):
        with TemporaryDirectory() as tmp:
            calls = []
            now = [0]

            def clock():
                return now[0]

            def sleep(seconds):
                now[0] += seconds

            def run(args, **kwargs):
                calls.append((now[0], args[0]))
                if args[0] == "ipmi-sensors":
                    self.assertIn("--comma-separated-output", args)
                output = (
                    HEADER
                    + sensor("CPU temp", "Nominal", "53.00", "10.00", "90.00")
                    if args[0] == "ipmi-sensors"
                    else "read-only output\n"
                )
                return SimpleNamespace(stdout=output)

            issues, reviews = observe(
                Path(tmp),
                samples=3,
                interval=60,
                run=run,
                clock=clock,
                sleep=sleep,
            )
            self.assertEqual(issues, [])
            self.assertEqual(reviews, [])
            self.assertEqual(
                calls,
                [
                    (0, "ipmi-sel"),
                    (0, "ipmi-fru"),
                    (0, "ipmi-sensors"),
                    (60, "ipmi-sensors"),
                    (120, "ipmi-sensors"),
                    (120, "ipmi-sel"),
                    (120, "ipmi-fru"),
                ],
            )
            self.assertIn(
                "CPU temp", (Path(tmp) / "bmc-032-queries.log").read_text()
            )

    def test_query_failure_is_not_reported_as_success(self):
        with TemporaryDirectory() as tmp:

            def fail(args, **kwargs):
                raise subprocess.CalledProcessError(1, args)

            with self.assertRaises(subprocess.CalledProcessError):
                observe(Path(tmp), samples=1, run=fail)

    def test_suspicious_reading_is_shown_for_tester_decision(self):
        output = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch.dict(os.environ, {"PLAINBOX_SESSION_SHARE": "/tmp"})
            )
            stack.enter_context(
                patch(
                    "sutton_bmc_queries.observe",
                    return_value=(
                        [("CPU temp", "96", "C", "above upper_critical 90 C")],
                        [("DIMM temp", "0", "C", "no BMC thresholds")],
                    ),
                )
            )
            stack.enter_context(redirect_stdout(output))
            status = main()
        self.assertEqual(status, 0)
        self.assertIn("ALERT: CPU temp: 96 C", output.getvalue())
        self.assertIn("REVIEW: DIMM temp: 0 C", output.getvalue())
        self.assertIn("Tester must decide", output.getvalue())

    def test_identical_repeated_reviews_appear_once_in_output(self):
        output = io.StringIO()
        readings = [("DIMM temp", "0", "C", "no BMC thresholds")] * 16
        with ExitStack() as stack:
            stack.enter_context(
                patch.dict(os.environ, {"PLAINBOX_SESSION_SHARE": "/tmp"})
            )
            stack.enter_context(
                patch(
                    "sutton_bmc_queries.observe",
                    return_value=([], readings),
                )
            )
            stack.enter_context(redirect_stdout(output))
            self.assertEqual(main(), 0)
        self.assertEqual(output.getvalue().count("REVIEW: DIMM temp"), 1)
        self.assertIn("16 readings", output.getvalue())

    def test_missing_session_and_collection_failure_are_not_success(self):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch.dict(os.environ, {"PLAINBOX_SESSION_SHARE": ""})
            )
            stack.enter_context(redirect_stderr(stderr))
            self.assertEqual(main(), 2)
        self.assertIn("PLAINBOX_SESSION_SHARE is not set", stderr.getvalue())
        with TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with ExitStack() as stack:
                stack.enter_context(
                    patch.dict(os.environ, {"PLAINBOX_SESSION_SHARE": tmp})
                )
                stack.enter_context(
                    patch(
                        "sutton_bmc_queries.observe",
                        side_effect=OSError("cannot read BMC"),
                    )
                )
                stack.enter_context(redirect_stderr(stderr))
                self.assertEqual(main(), 1)
            self.assertIn("cannot read BMC", stderr.getvalue())

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import compare_high_level_testplans as chlt

SRU = "com.canonical.certification::sru"
SRU_SERVER = "com.canonical.certification::sru-server"
DESKTOP = "com.canonical.certification::client-cert-desktop-24-04"


class HasWarning(unittest.TestCase):
    def test_sru_server_warning_is_not_sru_warning(self):
        body = "## WARNING: This modifies {}".format(SRU_SERVER)
        self.assertFalse(chlt.has_warning(body, SRU))
        self.assertTrue(chlt.has_warning(body, SRU_SERVER))

    def test_missing(self):
        self.assertFalse(chlt.has_warning("", SRU))


class Compare(unittest.TestCase):
    def run_compare(self, branch, main, body):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, content in (("branch", branch), ("main", main)):
                paths.append(os.path.join(tmp, name))
                with open(paths[-1], "w") as fp:
                    json.dump(content, fp)
            with redirect_stdout(io.StringIO()) as out:
                rc = chlt.compare(*paths, body)
        return rc, out.getvalue()

    def test_no_difference(self):
        rc, _ = self.run_compare({SRU: [1]}, {SRU: [1]}, "")
        self.assertEqual(rc, 0)

    def test_difference_without_warning(self):
        rc, out = self.run_compare({DESKTOP: [2]}, {DESKTOP: [1]}, "")
        self.assertEqual(rc, 1)
        self.assertIn("## WARNING: This modifies " + DESKTOP, out)

    def test_difference_with_warning(self):
        body = "## WARNING: This modifies " + DESKTOP
        rc, _ = self.run_compare({DESKTOP: [2]}, {DESKTOP: [1]}, body)
        self.assertEqual(rc, 0)

    def test_only_unwarned_plans_are_reported(self):
        body = "## WARNING: This modifies " + SRU
        rc, out = self.run_compare(
            {SRU: [2], DESKTOP: [2]}, {SRU: [1], DESKTOP: [1]}, body
        )
        self.assertEqual(rc, 1)
        self.assertIn("  ## WARNING: This modifies " + DESKTOP, out)
        self.assertNotIn("  ## WARNING: This modifies " + SRU, out)


class Main(unittest.TestCase):
    def test_reads_pr_body_from_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            branch = os.path.join(tmp, "branch.json")
            main = os.path.join(tmp, "main.json")
            for path, content in ((branch, [2]), (main, [1])):
                with open(path, "w") as fp:
                    json.dump({DESKTOP: content}, fp)
            body = "## WARNING: This modifies " + DESKTOP
            with redirect_stdout(io.StringIO()):
                with patch.dict(os.environ, {"PR_BODY": body}):
                    self.assertEqual(chlt.main([branch, main]), 0)
                with patch.dict(os.environ, {}, clear=True):
                    self.assertEqual(chlt.main([branch, main]), 1)

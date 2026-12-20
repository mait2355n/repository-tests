"""The user-facing command verifies the installation without loading the test suite."""

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from semantic_guard.cli import main
from semantic_guard.quality import run_quality_checks

GUIDE = "https://github.com/mait2355n/repository-tests/tree/main/criterion-loom"


class InstallationTests(unittest.TestCase):
    def call(self, *args):
        with redirect_stdout(io.StringIO()) as output:
            code = main(["verify", *args])
        return code, json.loads(output.getvalue())

    def test_installation_check_has_no_suite_dependency(self):
        code, report = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(set(report), {"schemas", "kernel", "ok"})
        self.assertTrue(report["ok"])
        self.assertTrue(report["schemas"]["ok"])
        self.assertTrue(report["kernel"]["ok"])

    def test_current_check_still_detects_an_invalid_installation(self):
        with patch(
            "semantic_guard.quality.verify.verify_v2_schemas",
            return_value={"ok": False},
        ):
            code, report = self.call()
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])

    def test_old_flags_fail_explicitly_and_link_to_the_suite(self):
        for argv in (
            ["--fixtures"],
            ["--metamorphic"],
            ["--fixtures", "--metamorphic"],
        ):
            with self.subTest(argv=argv):
                code, report = self.call(*argv)
                self.assertEqual(code, 2)
                self.assertFalse(report["ok"])
                self.assertEqual(report["code"], "regression_suite_moved")
                self.assertEqual(report["guide"], GUIDE)
                self.assertNotIn("fixtures", report)
                self.assertNotIn("metamorphic", report)

    def test_python_call_does_not_turn_a_skipped_suite_into_success(self):
        for name in ("include_fixtures", "include_metamorphic"):
            with self.subTest(name=name):
                report = run_quality_checks(**{name: True})
                self.assertFalse(report["ok"])
                self.assertEqual(report["guide"], GUIDE)

    def test_help_only_offers_supported_installation_checks(self):
        with redirect_stdout(io.StringIO()) as output:
            code = main(["verify", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("schemas", output.getvalue())
        self.assertNotIn("--fixtures", output.getvalue())
        self.assertNotIn("--metamorphic", output.getvalue())


if __name__ == "__main__":
    unittest.main()

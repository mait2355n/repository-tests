from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from semantic_guard.quality import (
    run_quality_checks,
    verify_kernel_integrity,
    verify_v2_schemas,
)
from semantic_guard.review import run_independent_review


class TestReviewFacade(unittest.TestCase):
    def test_plan_dry_run_codex_and_claude_are_candidate_only(self) -> None:
        payload = {"candidate": "目的: テスト用の要求。"}
        for backend in ("codex", "claude"):
            with self.subTest(backend=backend):
                res = run_independent_review("plan", payload, backend=backend, mcp_mode=False)
                self.assertFalse(res["executed"])
                self.assertEqual(res["authority"], "candidate_only")
                self.assertEqual(res["execution_status"], "dry_run")

    def test_mcp_mode_rejects_command_backend_and_unsafe_options(self) -> None:
        payload = {"candidate": "text"}
        res_cmd = run_independent_review(
            "plan",
            payload,
            backend="command",
            agent_command=["echo", "hi"],
            mcp_mode=True,
        )
        self.assertEqual(res_cmd["execution_status"], "input_error")
        self.assertEqual(res_cmd["authority"], "candidate_only")
        self.assertFalse(res_cmd["executed"])

        res_timeout = run_independent_review(
            "plan", payload, timeout_seconds=-5, mcp_mode=True
        )
        self.assertEqual(res_timeout["execution_status"], "input_error")

        res_model = run_independent_review(
            "plan", payload, model="--evil-flag", mcp_mode=True
        )
        self.assertEqual(res_model["execution_status"], "input_error")

        with tempfile.TemporaryDirectory() as outside_dir:
            res_dir = run_independent_review(
                "plan", payload, working_directory=outside_dir, mcp_mode=True
            )
            self.assertEqual(res_dir["execution_status"], "input_error")

    def test_status_without_job_id_returns_input_error(self) -> None:
        res = run_independent_review("status", job_id="")
        self.assertEqual(res["execution_status"], "input_error")
        self.assertEqual(res["authority"], "candidate_only")

    def test_unknown_action_returns_input_error(self) -> None:
        res = run_independent_review("delete_everything")
        self.assertEqual(res["execution_status"], "input_error")
        self.assertEqual(res["authority"], "candidate_only")


class TestQualityChecks(unittest.TestCase):
    def test_v2_schemas_and_kernel_integrity_pass(self) -> None:
        schemas = verify_v2_schemas()
        self.assertTrue(schemas["ok"], schemas["errors"])
        self.assertEqual(schemas["schema_count"], 3)

        kernel = verify_kernel_integrity()
        self.assertTrue(kernel["ok"], kernel["errors"])
        self.assertGreaterEqual(kernel["total_theorems"], 287)

        summary = run_quality_checks()
        self.assertTrue(summary["ok"])


if __name__ == "__main__":
    unittest.main()

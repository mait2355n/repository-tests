"""Execute the published preview examples and exercise the MCP result path locally."""

import asyncio
import json
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch

from mcp.server.fastmcp.exceptions import ToolError
from semantic_guard.interfaces import mcp_v2
from semantic_guard.review import ReviewJobStore, run_independent_review
from semantic_guard_workflow.runtime.review import run_codex_exec_review

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "skills/semantic-implementation/references/mcp-contract.md"


def blocks(path, language):
    return re.findall(
        r"```" + language + r"\n(.*?)\n```", path.read_text(encoding="utf-8"), re.DOTALL
    )


def review(**args):
    _, out = asyncio.run(mcp_v2.mcp.call_tool("independent_review", args))
    return out


class ReviewExamples(unittest.TestCase):
    def test_start_requires_explicit_execution_before_job_admission(self):
        payload = {"phase": "audit_plan", "candidate": "確認用の本文"}
        with patch.object(
            ReviewJobStore, "start", return_value={"job_id": "unexpected"}
        ) as start:
            for backend in ("codex", "claude"):
                for opts in ({}, {"execute": False}):
                    with self.subTest(backend=backend, opts=opts):
                        outcome = review(
                            action="start", backend=backend, payload=payload, **opts
                        )
                        self.assertEqual(outcome["state"], "input_error")
                        self.assertIsNone(outcome["job_id"])
                        self.assertTrue(outcome["done"])
                        self.assertFalse(outcome["running"])
                        self.assertFalse(outcome["review_received"])
                        self.assertEqual(outcome["authority"], "candidate_only")
                        self.assertIn("execute=true", outcome["errors"][0])
            start.assert_not_called()

    def test_execute_is_a_boolean_not_a_coercible_value(self):
        payload = {"candidate": "確認用の本文"}
        with patch.object(
            ReviewJobStore, "start", return_value={"job_id": "unexpected"}
        ) as start:
            for value in ("true", "false", "yes", 1, 0, None):
                with self.subTest(value=value):
                    reply = run_independent_review("start", payload, execute=value)
                    self.assertIsNone(reply["job_id"])
                    self.assertEqual(reply["state"], "input_error")
                    with self.assertRaises(ToolError):
                        review(action="start", payload=payload, execute=value)
            start.assert_not_called()

    def test_preview_never_runs_and_run_stays_dry_without_execution(self):
        args = {"payload": {"candidate": "確認用の本文"}}
        runner = Mock(side_effect=AssertionError("preview tried to run a reviewer"))
        with (
            patch.object(ReviewJobStore, "start") as start,
            patch(
                "semantic_guard.review.isolated.run_codex_exec_review",
                partial(run_codex_exec_review, runner=runner),
            ),
        ):
            for opts in (
                {"action": "plan", "execute": True},
                {"action": "run"},
                {"action": "run", "execute": False},
            ):
                with self.subTest(opts=opts):
                    result = review(**args, **opts)
                    self.assertFalse(result["executed"])
                    self.assertEqual(result["execution_status"], "dry_run")
            start.assert_not_called()

        runner.assert_not_called()

    def test_cli_previews_match_the_guides(self):
        for language in ("getting-started.md", "local-integration.md"):
            guide = ROOT / "docs" / language
            with self.subTest(guide=language), tempfile.TemporaryDirectory() as work:
                (payload,) = (
                    json.loads(x)
                    for x in blocks(guide, "json")
                    if '"phase": "audit_plan"' in x
                )
                (line,) = (
                    x
                    for x in blocks(guide, "sh")
                    if x.startswith("semantic-guard review ")
                )
                args = shlex.split(line)
                self.assertEqual(
                    args,
                    [
                        "semantic-guard",
                        "review",
                        "--action",
                        "plan",
                        "--file",
                        "review-input.json",
                    ],
                )
                (Path(work) / args[-1]).write_text(
                    json.dumps(payload), encoding="utf-8"
                )
                cli = Path(sys.executable).with_name(
                    "semantic-guard" + Path(sys.executable).suffix
                )
                result = json.loads(
                    subprocess.check_output([str(cli), *args[1:]], cwd=work)
                )
                self.assertEqual(result["execution_status"], "dry_run")
                self.assertFalse(result["executed"])
                self.assertFalse(result["valid"])
                self.assertEqual(result["authority"], "candidate_only")
                self.assertTrue(result["command"])
                self.assertIn(payload["candidate"], result["prompt"])

    def test_mcp_preview_and_poll_on_the_same_server(self):
        (preview,) = (
            json.loads(x) for x in blocks(GUIDE, "json") if '"action": "plan"' in x
        )
        (poll,) = (
            json.loads(x) for x in blocks(GUIDE, "json") if "<returned job_id>" in x
        )
        response = {
            "schema_version": "candidate-gap-review/v2",
            "review_status": "no_supplement_needed",
            "missing_aspects": [],
            "questionable_assumptions": [],
            "possible_counter_conditions": [],
            "supplement_proposals": [],
            "rule_item_reviews": [],
            "human_decision_needed": [],
        }
        calls = []

        def local_review(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(
                command, 0, stdout=json.dumps(response), stderr=""
            )

        class LocalJobs(ReviewJobStore):
            def start(self, request, **kwargs):
                return super().start(request, runner=local_review, **kwargs)

        with patch.object(mcp_v2, "_review_jobs", LocalJobs()):
            plan = review(**preview)
            self.assertEqual(plan["execution_status"], "dry_run")
            self.assertFalse(plan["executed"])
            self.assertIn(preview["payload"]["candidate"], plan["prompt"])
            self.assertEqual(calls, [])
            start = review(**{**preview, "action": "start", "execute": True})
            self.assertTrue(start["job_id"])
            poll["job_id"] = start["job_id"]
            deadline = time.monotonic() + 5
            while True:
                result = review(**poll)
                if result["done"]:
                    break
                self.assertTrue(result["running"])
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.01)
            self.assertEqual(len(calls), 1)
            self.assertTrue(result["review_received"])
            self.assertTrue(result["valid"])
            self.assertEqual(result["authority"], "candidate_only")
            self.assertEqual(result["review_result"]["review"], response)
            self.assertIsNone(
                review(**{**poll, "include_result": False})["review_result"]
            )

        with patch.object(mcp_v2, "_review_jobs", LocalJobs()):
            self.assertEqual(review(**poll)["state"], "not_found")
            self.assertEqual(len(calls), 1)

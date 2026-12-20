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
from pathlib import Path
from unittest.mock import patch

from semantic_guard.interfaces import mcp_v2
from semantic_guard.review import ReviewJobStore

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

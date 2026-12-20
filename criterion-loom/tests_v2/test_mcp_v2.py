from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from semantic_guard.core import validate_audit_envelope
from semantic_guard.evidence import capture_command_receipt
from semantic_guard.interfaces.mcp_v2 import EXPECTED_TOOL_NAMES, mcp

RECORDED_AT = "2026-12-20T00:00:00Z"


def _call(name: str, args: dict) -> dict:
    _, payload = asyncio.run(mcp.call_tool(name, args))
    return payload


class TestUnifiedMcpV2(unittest.TestCase):
    def test_exact_eight_tools_registered(self) -> None:
        tools = {tool.name for tool in asyncio.run(mcp.list_tools())}
        self.assertEqual(len(tools), 8)
        self.assertEqual(tools, EXPECTED_TOOL_NAMES)

    def test_all_eight_tools_callable(self) -> None:
        spec_env = _call(
            "audit_spec",
            {"text": "横一列で、Aの次の項目はどれですか？", "mode": "direction_binding", "recorded_at": RECORDED_AT},
        )
        validate_audit_envelope(spec_env)
        self.assertEqual(spec_env["disposition"], "warn")
        self.assertEqual(spec_env["human_decisions_required"], [])
        self.assertEqual(
            [e["span"] for e in spec_env["evidence"] if "span" in e],
            [{"start": 0, "end": 18, "excerpt": "横一列で、Aの次の項目はどれですか？"}],
        )

        plan_env = _call(
            "audit_plan",
            {"plan": "目的: テスト計画。対象外: 本番切替。", "recorded_at": RECORDED_AT},
        )
        validate_audit_envelope(plan_env)

        change_env = _call(
            "audit_change",
            {
                "diff": "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a=1\n+a=2\n",
                "intent": "Update src/a.py",
                "declared_scope": ["src/"],
                "recorded_at": RECORDED_AT,
            },
        )
        validate_audit_envelope(change_env)

        rec = capture_command_receipt([sys.executable, "-c", "print('mcp-ok')"])
        done_env = _call(
            "audit_completion",
            {"summary": "完了。残余リスク: なし。", "receipts": [rec], "recorded_at": RECORDED_AT},
        )
        validate_audit_envelope(done_env)
        ob_exec = next(ob for ob in done_env["obligations"] if ob["obligation_id"] == "ob.completion.observed-execution")
        self.assertEqual(ob_exec["state"], "satisfied")

        inv_env = _call(
            "audit_claims",
            {
                "kind": "invalidation",
                "payload": {"edges": [["spec", "plan"]], "changed": ["spec"]},
                "use_lean": False,
                "recorded_at": RECORDED_AT,
            },
        )
        validate_audit_envelope(inv_env)
        self.assertEqual(inv_env["governance"]["invalidated_targets"], ["plan", "spec"])

        repair_env = _call(
            "audit_repair_and_trace",
            {
                "mode": "repair",
                "before_envelope": spec_env,
                "after_envelope": spec_env,
                "recorded_at": RECORDED_AT,
            },
        )
        validate_audit_envelope(repair_env)

        rev = _call(
            "independent_review",
            {"action": "plan", "payload": {"candidate": "test"}, "backend": "codex"},
        )
        self.assertEqual(rev["authority"], "candidate_only")
        self.assertFalse(rev["executed"])

        packet = _call(
            "acceptance_packet",
            {
                "action": "build",
                "payload": {
                    "original_request": "ship",
                    "envelopes": [done_env],
                    "receipts": [rec],
                    "residual_risks": ["none"],
                },
            },
        )
        self.assertEqual(packet["schema_version"], "semantic-guard-acceptance-packet/v2")
        val_res = _call(
            "acceptance_packet",
            {"action": "validate", "payload": packet, "strict": True},
        )
        self.assertTrue(val_res["valid"])

        schema_res = _call("acceptance_packet", {"action": "schema", "schema_name": "audit-envelope"})
        self.assertEqual(schema_res["properties"]["schema_version"]["const"], "semantic-guard-audit/v2")

    def test_mcp_security_boundaries(self) -> None:
        # command backend rejected
        rev = _call(
            "independent_review",
            {"action": "plan", "payload": {"candidate": "x"}, "backend": "command"},
        )
        self.assertEqual(rev["execution_status"], "input_error")
        self.assertEqual(rev["authority"], "candidate_only")

        # repo_root outside server cwd / SEMANTIC_GUARD_WORKDIR_ROOTS rejected
        with tempfile.TemporaryDirectory() as outside:
            with self.assertRaises(Exception):
                _call("audit_change", {"repo_root": outside})


if __name__ == "__main__":
    unittest.main()

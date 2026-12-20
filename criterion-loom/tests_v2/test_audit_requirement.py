from __future__ import annotations

import hashlib
import unittest

from semantic_guard.audit import audit_requirement_v2
from semantic_guard.core import validate_audit_envelope

RECORDED_AT = "2026-12-20T00:00:00Z"

COMPLETE_REQ = """\
Purpose: Retain deterministic audit results for review.
User: Developer
Scenario: When an audit command finishes
Expected result: The system writes the audit result JSON.
Acceptance criteria: The output validates against the schema.
Verification method: Automated schema validation test.
Evidence: Saved test log artifact.
"""

INCOMPLETE_REQ = """\
Purpose: Make things better and faster.
"""


class TestAuditRequirementV2(unittest.TestCase):
    def test_complete_requirement_produces_valid_v2_envelope(self) -> None:
        env = audit_requirement_v2(COMPLETE_REQ, recorded_at=RECORDED_AT)
        validate_audit_envelope(env)
        self.assertEqual(env["audit_kind"], "requirement-relation")
        self.assertEqual(env["acceptance"]["status"], "pending")
        self.assertTrue(env["obligations"])
        self.assertEqual(env["evidence"][0]["tier"], "structured_doc")

    def test_incomplete_requirement_never_passes_silently(self) -> None:
        env = audit_requirement_v2(INCOMPLETE_REQ, recorded_at=RECORDED_AT)
        validate_audit_envelope(env)
        self.assertIn(env["disposition"], {"warn", "block"})
        self.assertTrue(env["unknowns"] or env["findings"])

    def test_llm_candidate_bundle_stays_candidate_only(self) -> None:
        digest = hashlib.sha256(INCOMPLETE_REQ.encode("utf-8")).hexdigest()
        bundle = {
            "schema_version": "semantic-guard-llm-candidates/v0",
            "bundle_id": "bundle.test-001",
            "source_digest": {"algorithm": "sha256", "value": digest},
            "model_id": "test-model",
            "model_version": "1.0",
            "prompt_profile_id": "test-prompt",
            "prompt_profile_version": "1.0",
            "relations": [],
            "scopes": [],
            "diagnostics": [],
        }
        env = audit_requirement_v2(
            INCOMPLETE_REQ,
            llm_candidate_bundle=bundle,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        llm_evidence = [e for e in env["evidence"] if e["tier"] == "llm_candidate"]
        self.assertTrue(llm_evidence)
        # LLM candidate evidence must never be listed as sole support of a satisfied obligation.
        ev_by_id = {e["evidence_id"]: e["tier"] for e in env["evidence"]}
        for ob in env["obligations"]:
            if ob["state"] == "satisfied":
                self.assertTrue(
                    any(ev_by_id[eid] == "structured_doc" for eid in ob["supporting_evidence_ids"])
                )
        self.assertIn(env["disposition"], {"warn", "block"})


if __name__ == "__main__":
    unittest.main()

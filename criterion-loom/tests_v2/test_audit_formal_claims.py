from __future__ import annotations

import unittest
from unittest import mock

from semantic_guard.audit import (
    audit_claim_scope_v2,
    audit_invalidation_v2,
    audit_production_v2,
)
from semantic_guard.core import validate_audit_envelope
from semantic_guard.formal import KernelResult, KernelUnavailableError

RECORDED_AT = "2026-12-20T00:00:00Z"
FP = "a" * 64


class TestAuditFormalClaimsV2(unittest.TestCase):
    def test_claim_scope_clean_broken_held_and_unavailable(self) -> None:
        clean = KernelResult(
            operation="claim_scope",
            output={"consistent": True, "broken_links": [], "held": []},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=clean):
            env = audit_claim_scope_v2({"text": "提案pを採る。"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(env["evidence"][0]["tier"], "formal_lean")

        broken = KernelResult(
            operation="claim_scope",
            output={"consistent": False, "broken_links": [1], "held": []},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=broken):
            env_broken = audit_claim_scope_v2({"text": "broken"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env_broken)
        self.assertEqual(env_broken["disposition"], "block")
        self.assertEqual(env_broken["obligations"][0]["state"], "refuted")

        held = KernelResult(
            operation="claim_scope",
            output={"consistent": True, "broken_links": [], "held": ["s1"]},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=held):
            env_held = audit_claim_scope_v2({"text": "ambiguous"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env_held)
        self.assertEqual(env_held["disposition"], "warn")
        self.assertEqual(env_held["obligations"][0]["state"], "unproved")

        with mock.patch(
            "semantic_guard.audit.formal_claims.run_kernel",
            side_effect=KernelUnavailableError("unavailable"),
        ):
            env_unavail = audit_claim_scope_v2({"text": "x"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env_unavail)
        self.assertEqual(env_unavail["disposition"], "warn")
        self.assertEqual(env_unavail["obligations"][0]["state"], "unproved")

    def test_production_shared_and_missing_and_unavailable(self) -> None:
        flagged = KernelResult(
            operation="production",
            output={
                "claims": [{"id": "c1", "checks": [{"id": "chk1", "relation": "shared"}]}],
                "usage": {"missing": [["a", "b"]], "probe_only": [], "review": ["poster"]},
            },
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=flagged):
            env = audit_production_v2({"ids": ["a", "b"]}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(env["obligations"][0]["state"], "refuted")
        self.assertEqual(env["governance"]["invalidated_targets"], ["poster"])
        self.assertEqual(len(env["findings"]), 2)

        with mock.patch(
            "semantic_guard.audit.formal_claims.run_kernel",
            side_effect=KernelUnavailableError("unavailable"),
        ):
            env_unavail = audit_production_v2({"ids": ["a"]}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env_unavail)
        self.assertEqual(env_unavail["disposition"], "warn")
        self.assertEqual(env_unavail["obligations"][0]["state"], "unproved")

    def test_invalidation_lean_and_python_mirror(self) -> None:
        edges = [("req.1", "plan.1"), ("plan.1", "diff.1"), ("diff.1", "done.1")]
        lean_res = KernelResult(
            operation="epistemic_invalidation",
            output={"changed": ["req.1"], "invalidated": ["diff.1", "done.1", "plan.1", "req.1"]},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=lean_res):
            env_lean = audit_invalidation_v2(edges, ["req.1"], recorded_at=RECORDED_AT)
        validate_audit_envelope(env_lean)
        self.assertEqual(env_lean["disposition"], "pass")
        self.assertEqual(env_lean["evidence"][0]["tier"], "formal_lean")
        self.assertEqual(
            env_lean["governance"]["invalidated_targets"],
            ["diff.1", "done.1", "plan.1", "req.1"],
        )

        # Fallback to honest Python BFS mirror when Lean is unavailable
        with mock.patch(
            "semantic_guard.audit.formal_claims.run_kernel",
            side_effect=KernelUnavailableError("unavailable"),
        ):
            env_py = audit_invalidation_v2(edges, ["req.1"], recorded_at=RECORDED_AT)
        validate_audit_envelope(env_py)
        self.assertEqual(env_py["disposition"], "warn")
        self.assertEqual(env_py["obligations"][0]["state"], "unproved")
        self.assertEqual(env_py["evidence"][0]["tier"], "structured_doc")
        self.assertEqual(
            env_py["governance"]["invalidated_targets"],
            ["diff.1", "done.1", "plan.1", "req.1"],
        )


if __name__ == "__main__":
    unittest.main()

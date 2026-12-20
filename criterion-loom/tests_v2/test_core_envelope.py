from __future__ import annotations

import copy
import hashlib
import unittest

from semantic_guard.core import (
    ContentDigest,
    Disposition,
    EpistemicInvariantError,
    EvidenceItem,
    EvidenceTier,
    Finality,
    ObligationState,
    ObligationVerdict,
    StrictSchemaError,
    SubjectRef,
    build_audit_envelope,
    load_v2_schema,
    map_span_to_original,
    matches_pattern,
    normalize_text,
    sha256_canonical,
    strict_json_loads,
    tier_satisfies,
    validate_audit_envelope,
)


def _subject() -> SubjectRef:
    return SubjectRef(
        subject_id="req.sample-001",
        subject_kind="requirement",
        digest=ContentDigest(value=hashlib.sha256(b"sample").hexdigest()),
        label="Sample requirement",
    )


class TestCoreEnvelope(unittest.TestCase):
    def test_valid_envelope_roundtrip(self) -> None:
        ev = EvidenceItem(
            evidence_id="ev.tool.1",
            tier=EvidenceTier.OBSERVED_TOOL,
            summary="pytest passed",
            source_ref="receipt:r1",
            digest=ContentDigest(value=hashlib.sha256(b"ok").hexdigest()),
        )
        ob = ObligationVerdict(
            obligation_id="ob.tests-passed",
            description="Automated tests executed successfully",
            state=ObligationState.SATISFIED,
            finality=Finality.TERMINAL,
            required_min_tier=EvidenceTier.OBSERVED_TOOL,
            blocking=True,
            supporting_evidence_ids=("ev.tool.1",),
            reason="Verified receipt exit_code=0",
        )
        env = build_audit_envelope(
            audit_kind="completion-check",
            subject=_subject(),
            evidence=(ev,),
            obligations=(ob,),
            recorded_at="2026-12-20T00:00:00Z",
        )
        self.assertEqual(env["schema_version"], "semantic-guard-audit/v2")
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(env["acceptance"]["status"], "pending")
        verified = validate_audit_envelope(env)
        self.assertEqual(verified["envelope_digest"], env["envelope_digest"])

    def test_digest_tampering_rejected(self) -> None:
        env = build_audit_envelope(
            audit_kind="spec-check",
            subject=_subject(),
            recorded_at="2026-12-20T00:00:00Z",
        )
        tampered = copy.deepcopy(env)
        tampered["limitations"] = ["injected"]
        with self.assertRaises(EpistemicInvariantError):
            validate_audit_envelope(tampered)

    def test_weak_evidence_cannot_satisfy_observed_obligation(self) -> None:
        for weak_tier in (
            EvidenceTier.SELF_REPORT,
            EvidenceTier.LLM_CANDIDATE,
            EvidenceTier.NLP_SIGNAL,
            EvidenceTier.STRUCTURED_DOC,
        ):
            ev = EvidenceItem(
                evidence_id="ev.weak.1",
                tier=weak_tier,
                summary="claims tests passed",
                source_ref="chat:msg1",
            )
            ob = ObligationVerdict(
                obligation_id="ob.tests-passed",
                description="Tests actually ran",
                state=ObligationState.SATISFIED,
                finality=Finality.TERMINAL,
                required_min_tier=EvidenceTier.OBSERVED_TOOL,
                blocking=True,
                supporting_evidence_ids=("ev.weak.1",),
            )
            with self.subTest(weak_tier=weak_tier.value):
                self.assertFalse(tier_satisfies(weak_tier, EvidenceTier.OBSERVED_TOOL))
                with self.assertRaises(EpistemicInvariantError):
                    build_audit_envelope(
                        audit_kind="completion-check",
                        subject=_subject(),
                        evidence=(ev,),
                        obligations=(ob,),
                    )

    def test_satisfied_without_evidence_rejected(self) -> None:
        ob = ObligationVerdict(
            obligation_id="ob.empty",
            description="No evidence",
            state=ObligationState.SATISFIED,
            finality=Finality.TERMINAL,
            required_min_tier=EvidenceTier.SELF_REPORT,
            blocking=False,
        )
        with self.assertRaises(EpistemicInvariantError):
            build_audit_envelope(
                audit_kind="spec-check",
                subject=_subject(),
                obligations=(ob,),
            )

    def test_engine_cannot_emit_accepted_status(self) -> None:
        env = build_audit_envelope(
            audit_kind="spec-check",
            subject=_subject(),
            recorded_at="2026-12-20T00:00:00Z",
        )
        material = copy.deepcopy(env)
        material.pop("envelope_digest")
        material["acceptance"]["status"] = "accepted"
        material["envelope_digest"] = {
            "algorithm": "sha256",
            "value": sha256_canonical(material),
        }
        with self.assertRaises(EpistemicInvariantError):
            validate_audit_envelope(material)

    def test_pass_rejected_when_blocking_obligation_refuted_or_unproved(self) -> None:
        for state in (ObligationState.REFUTED, ObligationState.UNPROVED, ObligationState.CONFLICT):
            ob = ObligationVerdict(
                obligation_id="ob.block",
                description="Must hold",
                state=state,
                finality=Finality.PROVISIONAL,
                required_min_tier=EvidenceTier.OBSERVED_GIT,
                blocking=True,
            )
            with self.subTest(state=state.value):
                with self.assertRaises(EpistemicInvariantError):
                    build_audit_envelope(
                        audit_kind="diff-check",
                        subject=_subject(),
                        obligations=(ob,),
                        disposition=Disposition.PASS,
                    )

    def test_schemas_loadable(self) -> None:
        self.assertEqual(
            load_v2_schema("audit-envelope")["properties"]["schema_version"]["const"],
            "semantic-guard-audit/v2",
        )
        self.assertEqual(
            load_v2_schema("execution-receipt")["properties"]["schema_version"]["const"],
            "semantic-guard-execution-receipt/v2",
        )


class TestStrictJsonAndSchema(unittest.TestCase):
    def test_reject_duplicate_keys(self) -> None:
        with self.assertRaises(StrictSchemaError):
            strict_json_loads('{"a": 1, "a": 2}')

    def test_reject_nan_and_infinity(self) -> None:
        for bad in ('{"x": NaN}', '{"x": Infinity}', '{"x": -Infinity}'):
            with self.subTest(bad=bad):
                with self.assertRaises(StrictSchemaError):
                    strict_json_loads(bad)

    def test_reject_excessive_nesting(self) -> None:
        payload = "[" * 80 + "]" * 80
        with self.assertRaises(StrictSchemaError):
            strict_json_loads(payload, max_depth=32)

    def test_reject_trailing_newline_pattern_spoofing(self) -> None:
        pat = "^sha256:[0-9a-f]+$"
        self.assertTrue(matches_pattern(pat, "sha256:abcdef01"))
        self.assertFalse(matches_pattern(pat, "sha256:abcdef01\n"))


class TestTextNormalization(unittest.TestCase):
    def test_bom_zwsp_fullwidth_halfwidth_dakuten_crlf(self) -> None:
        original = "\ufeffＡＢ\u200bＣ\r\nﾊﾟｿｺﾝ か\u3099 完了"
        norm = normalize_text(original)
        self.assertNotIn("\ufeff", norm.normalized)
        self.assertNotIn("\u200b", norm.normalized)
        self.assertNotIn("\r", norm.normalized)
        self.assertIn("ABC", norm.normalized)
        self.assertIn("パソコン", norm.normalized)
        self.assertIn("が", norm.normalized)

        abc_start = norm.normalized.index("ABC")
        self.assertEqual(norm.original_excerpt(abc_start, abc_start + 3), "ＡＢ\u200bＣ")

        pc_start = norm.normalized.index("パソコン")
        self.assertEqual(norm.original_excerpt(pc_start, pc_start + 4), "ﾊﾟｿｺﾝ")

        ga_start = norm.normalized.index("が")
        self.assertEqual(norm.original_excerpt(ga_start, ga_start + 1), "か\u3099")

        # Idempotent
        self.assertEqual(normalize_text(norm.normalized).normalized, norm.normalized)

    def test_map_span_empty_and_out_of_bounds(self) -> None:
        norm = normalize_text("テスト")
        self.assertEqual(map_span_to_original(norm, 0, 0), (0, 0))
        with self.assertRaises(ValueError):
            map_span_to_original(norm, 0, 10)


if __name__ == "__main__":
    unittest.main()

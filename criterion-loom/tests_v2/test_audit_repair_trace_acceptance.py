from __future__ import annotations

import copy
import hashlib
import sys
import unittest

from semantic_guard.audit import (
    AcceptancePacketError,
    audit_lifecycle_trace_v2,
    audit_repair_cycle_v2,
    build_acceptance_packet_v2,
    validate_acceptance_packet_v2,
)
from semantic_guard.core import (
    ContentDigest,
    Disposition,
    EvidenceItem,
    EvidenceTier,
    Finality,
    ObligationState,
    ObligationVerdict,
    SubjectRef,
    build_audit_envelope,
    validate_audit_envelope,
)
from semantic_guard.core.strict_schema import sha256_canonical
from semantic_guard.evidence import capture_command_receipt


def _make_env(
    *,
    audit_id: str,
    kind: str,
    recorded_at: str,
    states: dict[str, ObligationState],
    disposition: Disposition | None = None,
) -> dict:
    ev = EvidenceItem(
        evidence_id="ev.doc.1",
        tier=EvidenceTier.STRUCTURED_DOC,
        summary="doc evidence",
        source_ref="doc:1",
    )
    obs = []
    for oid, st in states.items():
        obs.append(
            ObligationVerdict(
                obligation_id=oid,
                description=f"Obligation {oid}",
                state=st,
                finality=Finality.TERMINAL if st != ObligationState.UNPROVED else Finality.PROVISIONAL,
                required_min_tier=EvidenceTier.STRUCTURED_DOC,
                blocking=True,
                supporting_evidence_ids=("ev.doc.1",) if st == ObligationState.SATISFIED else (),
                contradicting_evidence_ids=("ev.doc.1",) if st == ObligationState.REFUTED else (),
            )
        )
    return build_audit_envelope(
        audit_id=audit_id,
        audit_kind=kind,
        subject=SubjectRef(
            subject_id=f"sub.{audit_id}",
            subject_kind=kind,
            digest=ContentDigest(value=hashlib.sha256(audit_id.encode()).hexdigest()),
        ),
        evidence=(ev,),
        obligations=obs,
        disposition=disposition,
        recorded_at=recorded_at,
    )


class TestRepairCycleAndTraceV2(unittest.TestCase):
    def test_repair_improved_persisted_regressed_and_omitted(self) -> None:
        before = _make_env(
            audit_id="audit.before",
            kind="change",
            recorded_at="2026-12-20T01:00:00Z",
            states={"ob.a": ObligationState.REFUTED, "ob.b": ObligationState.SATISFIED},
        )
        improved_after = _make_env(
            audit_id="audit.after.ok",
            kind="change",
            recorded_at="2026-12-20T02:00:00Z",
            states={"ob.a": ObligationState.SATISFIED, "ob.b": ObligationState.SATISFIED},
        )
        res_ok = audit_repair_cycle_v2(before, improved_after, repair_note="fixed ob.a")
        validate_audit_envelope(res_ok)
        self.assertEqual(res_ok["disposition"], "pass")
        self.assertEqual(res_ok["evidence"][0]["metadata"]["repair_effect"], "improved")

        persisted_after = _make_env(
            audit_id="audit.after.same",
            kind="change",
            recorded_at="2026-12-20T02:00:00Z",
            states={"ob.a": ObligationState.REFUTED, "ob.b": ObligationState.SATISFIED},
        )
        res_same = audit_repair_cycle_v2(before, persisted_after)
        validate_audit_envelope(res_same)
        self.assertEqual(res_same["disposition"], "warn")
        self.assertEqual(res_same["evidence"][0]["metadata"]["repair_effect"], "unchanged")

        regressed_after = _make_env(
            audit_id="audit.after.reg",
            kind="change",
            recorded_at="2026-12-20T02:00:00Z",
            states={"ob.a": ObligationState.SATISFIED, "ob.b": ObligationState.REFUTED},
        )
        res_reg = audit_repair_cycle_v2(before, regressed_after)
        validate_audit_envelope(res_reg)
        self.assertEqual(res_reg["disposition"], "block")
        self.assertEqual(res_reg["evidence"][0]["metadata"]["repair_effect"], "regressed")

        omitted_after = _make_env(
            audit_id="audit.after.omit",
            kind="change",
            recorded_at="2026-12-20T02:00:00Z",
            states={"ob.b": ObligationState.SATISFIED},
        )
        res_omit = audit_repair_cycle_v2(before, omitted_after)
        validate_audit_envelope(res_omit)
        self.assertEqual(res_omit["disposition"], "block")
        self.assertEqual(res_omit["evidence"][0]["metadata"]["repair_effect"], "invalid_omission")

    def test_lifecycle_trace_flags_stale_downstream_stage(self) -> None:
        stages = {
            "spec": _make_env(
                audit_id="audit.spec",
                kind="spec",
                recorded_at="2026-12-20T05:00:00Z",
                states={"ob.s": ObligationState.SATISFIED},
            ),
            "plan": _make_env(
                audit_id="audit.plan",
                kind="plan",
                recorded_at="2026-12-20T03:00:00Z",
                states={"ob.p": ObligationState.SATISFIED},
            ),
            "change": _make_env(
                audit_id="audit.change",
                kind="change",
                recorded_at="2026-12-20T06:00:00Z",
                states={"ob.c": ObligationState.SATISFIED},
            ),
        }
        trace = audit_lifecycle_trace_v2(
            stages,
            dependency_edges=[("spec", "plan"), ("plan", "change")],
            changed_stages=["spec"],
            use_lean=False,
            recorded_at="2026-12-20T07:00:00Z",
        )
        validate_audit_envelope(trace)
        self.assertEqual(trace["disposition"], "block")
        self.assertEqual(
            trace["governance"]["invalidated_targets"],
            ["change", "plan", "spec"],
        )
        req_ob = next(ob for ob in trace["obligations"] if ob["obligation_id"] == "ob.trace.requalification")
        self.assertEqual(req_ob["state"], "refuted")
        self.assertIn("plan", req_ob["reason"])


class TestAcceptancePacketV2(unittest.TestCase):
    def test_build_validate_tamper_and_incomplete_decision(self) -> None:
        env = _make_env(
            audit_id="audit.1",
            kind="completion",
            recorded_at="2026-12-20T01:00:00Z",
            states={"ob.1": ObligationState.SATISFIED},
        )
        rec = capture_command_receipt([sys.executable, "-c", "print('ok')"])
        packet = build_acceptance_packet_v2(
            original_request="Ship v2",
            artifact_kind="change",
            artifact_reference="v2-architecture",
            artifact_summary="Phase 3 complete",
            envelopes=[env],
            receipts=[rec],
            residual_risks=["Lean live build not yet run on Windows host."],
            created_at="2026-12-20T02:00:00Z",
        )
        verified = validate_acceptance_packet_v2(packet, strict=True)
        self.assertEqual(verified["final_human_decision"]["status"], "pending")

        # Tamper detection
        tampered = copy.deepcopy(packet)
        tampered["residual_risks"] = []
        with self.assertRaises(AcceptancePacketError):
            validate_acceptance_packet_v2(tampered)

        # Decided status without rationale / actor / timestamp rejected
        incomplete = copy.deepcopy(packet)
        incomplete.pop("packet_digest")
        incomplete["final_human_decision"] = {
            "status": "accept",
            "decided_by": "",
            "decided_at": "",
            "rationale": "",
        }
        incomplete["packet_digest"] = {"algorithm": "sha256", "value": sha256_canonical(incomplete)}
        with self.assertRaises(AcceptancePacketError):
            validate_acceptance_packet_v2(incomplete)


if __name__ == "__main__":
    unittest.main()

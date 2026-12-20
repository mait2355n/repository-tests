from __future__ import annotations

import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from semantic_guard.audit import audit_direction_binding_v2, build_acceptance_packet_v2
from semantic_guard.core import EpistemicInvariantError, validate_audit_envelope
from semantic_guard.core.normalization import normalize_text
from semantic_guard.nlp import (
    AnalysisAttempt,
    NormalizedMorphologyProvider,
    ProviderAuthority,
    ProviderRequest,
    TokenCandidate,
)
from semantic_guard.nlp.direction import _original_span

RECORDED_AT = "2026-12-20T00:00:00Z"
NON_SCALAR_BOUND = "横一列を左から右へ辿るとき、Aの次の項目はどれですか？"
NON_SCALAR_MISSING = "横一列で、Aの次の項目はどれですか？"
OUTSIDE_REGISTRY = "手続の手順で、Aの次の項目はどれですか？"
QUOTED_DIRECTION = "横一列を「左から右へ」辿るとき、Aの次の項目はどれですか？"


class _FakeMorphologyProvider:
    stage = "morphology"
    provider_id = "fake-sudachi"
    provider_version = "1.0"
    resource_version = "dict-fixture"
    split_mode = "C"

    def __init__(self) -> None:
        self.last_text = ""

    def analyze(self, request: ProviderRequest) -> AnalysisAttempt:
        self.last_text = request.text
        tokens = []
        for match in re.finditer(r"左から右|右から左|横一列|体重|重い|軽い|\s+|.", request.text, re.DOTALL):
            surface = match.group(0)
            tokens.append(
                TokenCandidate(
                    surface=surface,
                    lemma=surface,
                    normalized=surface,
                    part_of_speech=("名詞", "普通名詞", "一般"),
                    start=match.start(),
                    end=match.end(),
                    features={"split_mode": self.split_mode},
                )
            )
        return AnalysisAttempt(
            stage=self.stage,
            provider_id=self.provider_id,
            provider_version=self.provider_version,
            resource_version=self.resource_version,
            status="ok",
            authority=ProviderAuthority(),
            requested_capabilities=request.requested_capabilities,
            fulfilled_capabilities=request.requested_capabilities,
            covered_spans=request.target_spans,
            tokens=tuple(tokens),
        )


class TestOriginalSpan(unittest.TestCase):
    def test_second_occurrence_is_not_replaced_by_the_first_match(self) -> None:
        text = normalize_text("左から右へ。\r\n左から\u200b右へ。")
        start = len("左から右へ。\n")
        span = _original_span(
            {"start": start, "end": start + len("左から右へ"), "excerpt": "左から右へ"},
            text,
            normalize_text(""),
        )
        self.assertEqual(span.start, len("左から右へ。\r\n"))
        self.assertEqual(span.end, len(text.original) - 1)
        self.assertEqual(span.excerpt, "左から\u200b右へ")

    def test_invisible_only_text_changes_the_context_separator(self) -> None:
        span = _original_span(
            {"start": 0, "end": 3, "excerpt": "重い順"},
            normalize_text("\ufeff"),
            normalize_text("\u200b重い順"),
        )
        self.assertEqual((span.start, span.end, span.excerpt), (3, 6, "重い順"))

    def test_shortened_evidence_excerpt_keeps_the_full_original_extent(self) -> None:
        original = "語" * 239 + "㍍" + "の続き"
        text = normalize_text(original)
        span = _original_span(
            {"start": 0, "end": len(text.normalized), "excerpt": "語" * 239 + "メ"},
            text,
            normalize_text(""),
        )
        self.assertEqual((span.start, span.end, span.excerpt), (0, len(original), original))

    def test_invalid_evidence_never_falls_back_to_an_unrelated_slice(self) -> None:
        text = normalize_text("左")
        context = normalize_text("右")
        for start, end, excerpt in (
            (-1, 1, "左"),
            (False, 1, "左"),
            (0, True, "左"),
            (0, 0, ""),
            (0, 1, "右"),
            (0, 3, "左\n右"),
            (2, 4, "右"),
        ):
            with self.subTest(start=start, end=end, excerpt=excerpt), self.assertRaises(ValueError):
                _original_span({"start": start, "end": end, "excerpt": excerpt}, text, context)


class TestIndeterminateDirections(unittest.TestCase):
    def _audit(self, text: str, *, context: str = "", morphology: bool = True) -> dict:
        provider = NormalizedMorphologyProvider(_FakeMorphologyProvider()) if morphology else None
        env = audit_direction_binding_v2(
            text, context=context, morphology_provider=provider, recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(env["findings"], [])
        (obligation,) = env["obligations"]
        self.assertEqual((obligation["state"], obligation["finality"]), ("unproved", "provisional"))
        self.assertEqual(obligation["supporting_evidence_ids"], [])
        self.assertEqual(obligation["contradicting_evidence_ids"], [])
        self.assertEqual(env["acceptance"]["status"], "pending")
        return env

    def _check_spans(self, env: dict, expected: list[tuple[int, str]]) -> None:
        (unknown,) = env["unknowns"]
        self.assertEqual(unknown["unknown_id"], "unknown.direction.indeterminate")
        located = [item for item in env["evidence"] if "span" in item]
        self.assertEqual(
            [item["span"] for item in located],
            [
                {"start": start, "end": start + len(original), "excerpt": original}
                for start, original in expected
            ],
        )
        for item in located:
            self.assertEqual(item["metadata"]["unknown_id"], unknown["unknown_id"])
            self.assertEqual(item["source_ref"], env["evidence"][0]["source_ref"])
            self.assertEqual(item["tier"], "structured_doc")

    def test_indeterminate_is_unassigned_without_a_manual_review_or_a_menu(self) -> None:
        env = self._audit(QUOTED_DIRECTION)
        (unknown,) = env["unknowns"]
        self.assertEqual(unknown["reason"], "quoted_block_or_unbalanced_source_scope")
        self.assertEqual(unknown["owner"], "unassigned")
        self.assertEqual(env["human_decisions_required"], [])
        packet = build_acceptance_packet_v2(envelopes=[env])
        self.assertEqual(packet["human_decisions_required"], [])
        self.assertEqual(packet["open_unknowns"][0]["unknown_id"], unknown["unknown_id"])
        self.assertEqual(packet["final_human_decision"]["status"], "pending")

    def test_quote_keeps_the_question_without_adjacent_text_or_context(self) -> None:
        prefix = "\ufeffメモ㍍カ\u3099。\r\n"
        for question in (QUOTED_DIRECTION, "横一列を『左から\u200b右へ』辿るとき、Ａの次の項目はどれですか？"):
            with self.subTest(question=question):
                env = self._audit(prefix + question + "\n後書き。", context="補足の記録。")
                self._check_spans(env, [(len(prefix), question)])
                self.assertNotIn("後書き", str(env))
                self.assertNotIn("補足の記録", str(env))

    def test_distinct_occurrences_survive_multiple_questions(self) -> None:
        question = NON_SCALAR_MISSING
        for sep in ("\r\n", "　 ", "\n\t"):
            with self.subTest(separator=repr(sep)):
                env = self._audit(question + sep + question)
                self.assertEqual(env["unknowns"][0]["reason"], "multiple_questions")
                self._check_spans(env, [(0, question), (len(question + sep), question)])

    def test_fenced_duplicate_cannot_steal_the_live_question_location(self) -> None:
        prefix = "~~~\n" + QUOTED_DIRECTION + "\n~~~\n"
        env = self._audit(prefix + QUOTED_DIRECTION)
        self._check_spans(env, [(len(prefix), QUOTED_DIRECTION)])

    def test_a_long_quoted_clause_extends_past_the_internal_excerpt_limit(self) -> None:
        question = QUOTED_DIRECTION.replace("左から", "左" + " " * 242 + "から")
        self._check_spans(self._audit(question), [(0, question)])

    def test_context_separator_is_not_part_of_an_unterminated_question(self) -> None:
        question = OUTSIDE_REGISTRY.removesuffix("？")
        env = self._audit(question, context="関係のない補足。")
        self._check_spans(env, [(0, question)])

    def test_unsupported_order_unregistered_axis_and_unresolved_frame(self) -> None:
        prefix = "説明。"
        for question in (
            "体重が重い順ではなく軽い順に並べたとき、基準の次に体重が重いものはどれですか？",
            OUTSIDE_REGISTRY,
            "円周上を右回りに辿るとき、Aの次の印はどれですか？",
        ):
            with self.subTest(question=question):
                env = self._audit(prefix + question)
                self._check_spans(env, [(len(prefix), question)])

    def test_without_morphology_only_locate_source_candidates_in_the_request(self) -> None:
        env = self._audit(NON_SCALAR_BOUND, morphology=False)
        self._check_spans(env, [(0, NON_SCALAR_BOUND)])
        for text in ("", "資料の表題。", "「" + NON_SCALAR_BOUND + "」と書いてある。"):
            with self.subTest(text=text):
                env = self._audit(text, context=QUOTED_DIRECTION, morphology=False)
                self._check_spans(env, [])
                self.assertEqual(env["human_decisions_required"], [])

    def test_source_excerpt_is_covered_by_the_envelope_digest(self) -> None:
        env = self._audit(QUOTED_DIRECTION)
        self._check_spans(env, [(0, QUOTED_DIRECTION)])
        item = next(e for e in env["evidence"] if "span" in e)
        item["span"]["excerpt"] = "別の文"
        with self.assertRaises(EpistemicInvariantError):
            validate_audit_envelope(env)


class TestAuditDirectionV2(unittest.TestCase):
    def test_direction_schema_does_not_require_a_separate_v1_result_schema(self) -> None:
        from semantic_guard import schema_access
        from semantic_guard.public_contract import load_public_schema

        name = "direction-binding-audit"
        source = schema_access.schema_path(f"{name}.schema.json")
        with TemporaryDirectory() as directory:
            package = Path(directory) / "semantic_guard"
            schemas = package / "schemas"
            schemas.mkdir(parents=True)
            (schemas / source.name).write_bytes(source.read_bytes())
            with patch.object(schema_access, "__file__", str(package / "schema_access.py")):
                self.assertTrue(load_public_schema(name)["$id"].endswith(source.name))
                with self.assertRaises(FileNotFoundError):
                    load_public_schema("audit-result")
                with self.assertRaises(ValueError):
                    load_public_schema("../direction-binding-audit")

    def test_explicit_direction_bound_passes_with_pending_acceptance(self) -> None:
        provider = NormalizedMorphologyProvider(_FakeMorphologyProvider())
        env = audit_direction_binding_v2(
            NON_SCALAR_BOUND,
            morphology_provider=provider,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["audit_kind"], "direction-binding")
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(env["acceptance"]["status"], "pending")
        self.assertEqual(env["obligations"][0]["state"], "satisfied")
        tiers = {item["tier"] for item in env["evidence"]}
        self.assertIn("nlp_signal", tiers)

    def test_missing_direction_reports_gap_warn_and_human_decision(self) -> None:
        provider = NormalizedMorphologyProvider(_FakeMorphologyProvider())
        env = audit_direction_binding_v2(
            NON_SCALAR_MISSING,
            morphology_provider=provider,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(env["obligations"][0]["state"], "refuted")
        self.assertTrue(env["findings"])
        self.assertTrue(env["human_decisions_required"])
        self.assertEqual(
            env["findings"][0]["spans"],
            [{"start": 0, "end": len(NON_SCALAR_MISSING), "excerpt": NON_SCALAR_MISSING}],
        )
        for span in env["findings"][0]["spans"]:
            self.assertEqual(NON_SCALAR_MISSING[span["start"] : span["end"]], span["excerpt"])

    def test_unregistered_successor_is_indeterminate_warn(self) -> None:
        provider = NormalizedMorphologyProvider(_FakeMorphologyProvider())
        env = audit_direction_binding_v2(
            OUTSIDE_REGISTRY,
            morphology_provider=provider,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(env["obligations"][0]["state"], "unproved")
        self.assertTrue(env["unknowns"])

    def test_without_morphology_provider_fails_closed(self) -> None:
        env = audit_direction_binding_v2(NON_SCALAR_BOUND, recorded_at=RECORDED_AT)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(env["obligations"][0]["state"], "unproved")

    def test_bom_and_zwsp_do_not_break_bound_or_gap_spans(self) -> None:
        fake = _FakeMorphologyProvider()
        provider = NormalizedMorphologyProvider(fake)

        bom_bound = "\ufeff横一列を左から\u200b右へ辿るとき、Aの次の項目はどれですか？"
        env_bound = audit_direction_binding_v2(
            bom_bound,
            morphology_provider=provider,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env_bound)
        self.assertNotIn("\ufeff", fake.last_text)
        self.assertNotIn("\u200b", fake.last_text)
        self.assertEqual(env_bound["disposition"], "pass")
        self.assertEqual(env_bound["obligations"][0]["state"], "satisfied")
        self.assertTrue(env_bound["evidence"][0]["metadata"]["normalization_applied"])

        bom_missing = "\ufeff横一列\u200bで、Aの次の項目はどれですか？"
        env_missing = audit_direction_binding_v2(
            bom_missing,
            morphology_provider=provider,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env_missing)
        self.assertEqual(env_missing["disposition"], "warn")
        self.assertEqual(env_missing["obligations"][0]["state"], "refuted")
        self.assertEqual(
            env_missing["findings"][0]["spans"],
            [{"start": 1, "end": len(bom_missing), "excerpt": bom_missing[1:]}],
        )
        for span in env_missing["findings"][0]["spans"]:
            self.assertEqual(bom_missing[span["start"] : span["end"]], span["excerpt"])

    def test_scalar_gap_only_points_to_the_original_question(self) -> None:
        prefix = "\ufeff前文カ\u3099㍍。\r\n"
        question = "基準の次に体\u200b重が重いものはどれですか？"
        env = audit_direction_binding_v2(
            prefix + question,
            context="補足の記録。",
            morphology_provider=NormalizedMorphologyProvider(_FakeMorphologyProvider()),
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(
            env["findings"][0]["spans"],
            [{"start": len(prefix), "end": len(prefix + question), "excerpt": question}],
        )

    def test_conflict_identifies_both_directions_with_their_original_offsets(self) -> None:
        prefix = "資料㍍。\r\n"
        question = "横一列を左から\u200b右へ又は右から左へ辿るとき、Ａの次の項目はどれですか？"
        text = prefix + question
        env = audit_direction_binding_v2(
            text,
            morphology_provider=NormalizedMorphologyProvider(_FakeMorphologyProvider()),
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "block")
        self.assertEqual(
            env["findings"][0]["spans"],
            [
                {"start": text.index(part), "end": text.index(part) + len(part), "excerpt": part}
                for part in (question, "左から\u200b右へ", "右から左へ")
            ],
        )

    def test_context_header_uses_the_original_text_and_separator_length(self) -> None:
        prefix = "\ufeff前文㍍。\r\n"
        question = "体重が軽い順に並べたとき、この5人の中で、Cの次に体重が重い人は誰でしょうか？"
        text = prefix + question
        context = "\ufeff並び順：重\u200bい順\r\nA：50kg\nB：60kg\nC：70kg\nD：80kg\nE：90kg\n"
        combined = text + "\n" + context
        env = audit_direction_binding_v2(
            text,
            context=context,
            morphology_provider=NormalizedMorphologyProvider(_FakeMorphologyProvider()),
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "block")
        self.assertEqual(
            env["findings"][0]["spans"],
            [
                {"start": combined.index(part), "end": combined.index(part) + len(part), "excerpt": part}
                for part in (question, "体重が軽い順", "重\u200bい順")
            ],
        )


if __name__ == "__main__":
    unittest.main()

"""End-to-end counterexamples for Japanese decisions and their source readings."""

from __future__ import annotations

import asyncio
import copy
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from semantic_guard.audit import audit_claim_scope_v2
from semantic_guard.core import validate_audit_envelope
from semantic_guard.formal import KernelUnavailableError
from semantic_guard.interfaces.cli_v2 import main
from semantic_guard.interfaces.mcp_v2 import mcp

EXAMPLES = Path(__file__).resolve().parents[1] / "skills" / "semantic-implementation" / "examples"
PAIR = "提案pを採る。提案qを採る。"
TEXT = PAIR + "二つ目の決定を撤回する。"
TRIPLE = PAIR + "提案rを採る。"
DISPUTE = TRIPLE + "二つ目の提案pを撤回する。"


def withdrawal():
    return json.loads((EXAMPLES / "withdrawal.json").read_text(encoding="utf-8"))


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = main(["claims", "--kind", "claim_scope", *args])
    return status, out.getvalue(), err.getvalue()


def source_evidence(env):
    return next(e for e in env["evidence"] if e["tier"] == "nlp_signal")["metadata"]


def result(env):
    return next(e for e in env["evidence"] if e["tier"] == "formal_lean")["metadata"]["kernel_output"][
        "reviews"
    ][0]


def decisions(view):
    return {row["subject"]: row["sign"] for row in view["decisions"]}


def assessments(view):
    return {(row["subject"], row["version"]): row for row in view["assessments"]}


def two_sources(first, second, *, actors=("user", "user")):
    # One explicit clause per source. Specify the reading independently of
    # the production parser, including the two distinct zero offsets.
    sources, frames = [], []
    for i, (text, op, voice, subject, sign) in enumerate((first, second)):
        sources.append({"id": f"doc{i}", "actor": actors[i], "text": text})
        frames.append(
            {
                "source": i,
                "start": 0,
                "stop": len(text),
                "exact": text,
                "voice": voice,
                "op": op,
                "subject": subject,
                "sign": sign,
                "period": "current",
                "version": 0,
                "ordinal": 0,
                "immediate": False,
            }
        )
    return {"reviews": [{"sources": sources, "frames": frames, "subjects": ["p"]}]}


VOTE = ("提案pを採る。", "vote", "self", "p", "support")
PREFACE = ("次は上司の発言だ。", "preface", "reported", "", "")
CONDITION = ("ただし予算が下りた場合だけだ。", "hold", "self", "", "")


class SourceChecks(unittest.TestCase):
    def test_empty_summary_never_hides_a_wrong_ordinal(self):
        data = withdrawal()
        review = data["reviews"][0]
        review["subjects"] = []
        review["frames"][2]["ordinal"] = 1
        with patch("semantic_guard.audit.formal_claims.run_kernel") as replay:
            self.assert_rejected(data, "ordinal")
            replay.assert_not_called()

    def test_source_checks_the_named_and_numbered_reference_independently(self):
        from semantic_guard.audit.decision_source import check_decision_sources

        for text in (DISPUTE, TRIPLE + "２番目のp案の決定を保留に訂正する。"):
            check = check_decision_sources({"text": text})
            frames = check.reviews[0]["frames"]
            self.assertEqual((frames[-1]["ordinal"], frames[-1]["subject"]), (2, "p"))
            self.assertEqual(check.literal_reviews, [0])
            for field, value in [("subject", "q"), ("ordinal", 1), ("sign", "exclude"), ("version", 1)]:
                bad = copy.deepcopy(frames)
                bad[-1][field] = value
                with (
                    self.subTest(text=text, field=field),
                    patch("semantic_guard.nlp.japanese_decisions.parse", return_value=bad),
                    patch("semantic_guard.audit.formal_claims.run_kernel") as replay,
                ):
                    env = self.assert_rejected({"text": text}, field)
                    self.assertEqual(source_evidence(env)["issues"][0]["code"], "literal_mismatch")
                    replay.assert_not_called()

    def test_source_checks_scope_even_when_previous_speech_was_quoted(self):
        from semantic_guard.audit.decision_source import check_decision_sources

        for text, field, value in (
            ("本文には提案pを採る。", "label", "表紙"),
            ("文案pを採る。", "target_kind", "proposal"),
            ("提案pを採る。", "target_kind", "wording"),
            ("提案pを採る。提案pの採用を撤回する。", "sign", "exclude"),
            ("本文には提案pを採る。表紙には一つ目の提案pを撤回する。", "label", "本文"),
            ("部長は「提案xを採る」と言った。" + DISPUTE, "ordinal", 1),
        ):
            reading = check_decision_sources({"text": text})
            bad = copy.deepcopy(reading.reviews[0]["frames"])
            bad[-1][field] = value
            with (
                self.subTest(text=text, field=field),
                patch("semantic_guard.nlp.japanese_decisions.parse", return_value=bad),
                patch("semantic_guard.audit.formal_claims.run_kernel") as replay,
            ):
                self.assert_rejected({"text": text}, field)
                replay.assert_not_called()
        annotated = two_sources(("文案pを採る。", "vote", "self", "p", "support"), VOTE)
        annotated["reviews"][0]["frames"][0]["target_kind"] = "proposal"
        self.assert_rejected(annotated, "target_kind")

    def assert_rejected(self, payload, field):
        original = copy.deepcopy(payload)
        env = audit_claim_scope_v2(payload)
        self.assertEqual(payload, original)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "block")
        self.assertEqual(env["acceptance"]["status"], "pending")
        self.assertFalse(any(e["tier"] == "formal_lean" for e in env["evidence"]))
        self.assertIn(field, {issue["field"] for issue in source_evidence(env)["issues"]})
        return env

    def test_wrong_ordinal_with_unchanged_exact_quote(self):
        data = withdrawal()
        self.assertEqual(data["reviews"][0]["sources"][0]["text"], TEXT)
        data["reviews"][0]["frames"][2]["ordinal"] = 1
        env = self.assert_rejected(data, "ordinal")
        issue = source_evidence(env)["issues"][0]
        self.assertEqual((issue["review"], issue["source"], issue["start"], issue["stop"]), (0, 0, 14, 26))
        self.assertEqual((issue["expected"], issue["supplied"]), (2, 1))

    def test_changing_one_field_cannot_move_or_invert_a_decision(self):
        for n, field, value in [
            (0, "op", "mention"),
            (1, "subject", "p"),
            (0, "voice", "other"),
            (0, "period", "past"),
            (0, "version", 2),
            (1, "sign", "exclude"),
            (1, "exact", "提案pを採る。"),
            (1, "start", 0),
            (2, "stop", 25),
            (2, "immediate", True),
            (2, "ordinal", 0),
            (2, "op", "maintain"),
        ]:
            with self.subTest(n=n, field=field):
                data = withdrawal()
                data["reviews"][0]["frames"][n][field] = value
                self.assert_rejected(data, field)

    def test_missing_duplicate_and_reordered_frames(self):
        for indices in ([0, 1], [0, 2], [0, 0, 1, 2], [1, 0, 2], []):
            with self.subTest(indices=indices):
                data = withdrawal()
                rev = data["reviews"][0]
                rev["frames"] = [rev["frames"][i] for i in indices]
                env = audit_claim_scope_v2(data)
                self.assertEqual(env["disposition"], "block")
                self.assertTrue(source_evidence(env)["issues"])

    def test_multiple_reviews_and_hidden_subject(self):
        data = withdrawal()
        data["reviews"].append(copy.deepcopy(data["reviews"][0]))
        bad = data["reviews"][1]
        bad["subjects"] = ["p"]
        bad["frames"][2]["ordinal"] = 1
        env = self.assert_rejected(data, "ordinal")
        self.assertEqual(source_evidence(env)["issues"][0]["review"], 1)

    def test_an_unsupported_reading_is_not_a_missing_kernel(self):
        with patch(
            "semantic_guard.audit.formal_claims.run_kernel", side_effect=KernelUnavailableError("offline")
        ):
            env = audit_claim_scope_v2({"text": TEXT})
            self.assertEqual(env["disposition"], "warn")
            self.assertEqual(env["obligations"][0]["state"], "unproved")
            self.assertEqual(source_evidence(env)["reviews"][0]["frames"][2]["ordinal"], 2)
            data = withdrawal()
            data["reviews"][0]["frames"][2]["ordinal"] = 1
            self.assert_rejected(data, "ordinal")

    def test_no_malformed_json_fallback(self):
        for raw in ('{"text":"提案pを採る。"', '{"text":"p","text":"q"}', "[]", "null", "42", "true", ""):
            with self.subTest(raw=raw):
                code, out, err = cli("--text", raw)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err)
                self.assertNotIn("Traceback", err)

    def test_adjacent_sources_cannot_strip_a_preface_or_a_condition(self):
        self.assert_rejected(two_sources(PREFACE, VOTE), "voice")
        removed = two_sources(VOTE, CONDITION)
        removed["reviews"][0]["frames"].pop()
        self.assert_rejected(removed, "frame_count")

    def test_a_negated_withdrawal_cannot_become_a_positive_one(self):
        data = withdrawal()
        review = data["reviews"][0]
        tail = "二つ目の決定を撤回しない。"
        review["sources"][0]["text"] = PAIR + tail
        review["frames"][2].update(exact=tail, stop=len(PAIR + tail))
        self.assert_rejected(data, "op")

    def test_questions_cannot_be_trimmed_into_votes(self):
        data = withdrawal()
        rev = data["reviews"][0]
        rev["sources"][0]["text"] = TEXT.replace("採る。", "採る？", 1)
        rev["frames"][0].update(stop=6, exact="提案pを採る")
        self.assert_rejected(data, "op")

    def test_reported_speaker_and_later_adoption(self):
        data = two_sources(
            ("部長は「提案pを採らない」と言った。", "quote", "quotation", "p", "exclude"),
            ("私は同じ結論だ。", "adopt", "self", "p", "exclude"),
        )
        frames = data["reviews"][0]["frames"]
        frames[0]["reported_by"] = {"start": 0, "stop": 2, "exact": "部長"}
        for i in (0, 1):
            wrong = copy.deepcopy(data)
            wrong["reviews"][0]["frames"][i]["sign"] = "support"
            with self.subTest(changed=i):
                self.assert_rejected(wrong, "sign")
        for f in frames:
            f["sign"] = "support"
        self.assert_rejected(data, "sign")
        for f in frames:
            f["sign"] = "exclude"
        frames[0]["reported_by"]["start"] = False
        self.assert_rejected(data, "reported_by")

    def test_parser_fault_is_independently_observable(self):
        # Challenge the extraction path, without supplying an annotated input.
        frames = withdrawal()["reviews"][0]["frames"]
        for field, value, index in [("ordinal", 1, 2), ("sign", "exclude", 1), ("subject", "q", 0)]:
            bad = copy.deepcopy(frames)
            bad[index][field] = value
            with (
                self.subTest(field=field),
                patch("semantic_guard.nlp.japanese_decisions.parse", return_value=bad),
                patch("semantic_guard.audit.formal_claims.run_kernel") as replay,
            ):
                self.assert_rejected({"text": TEXT}, field)
                replay.assert_not_called()
        with patch("semantic_guard.nlp.japanese_decisions.parse", return_value=frames[:2]):
            self.assert_rejected({"text": TEXT}, "frame_count")

    def test_earlier_context_and_missing_correction_cannot_be_dropped(self):
        data = withdrawal()
        data["reviews"][0]["sources"][0]["text"] += "訂正する。提案pを採らない。"
        self.assert_rejected(data, "frame_count")

    def test_invalid_inputs_do_not_reach_lean(self):
        for bad in (
            {"text": TEXT, "through_end": 1},
            {"reviews": [{**withdrawal()["reviews"][0], "through_end": "false"}]},
            {"text": ""},
            {"text": 2},
            {"text": "あ" * 1201},
            {"text": TEXT, "reviews": []},
            {"reviews": []},
            {"reviews": [{"sources": []}]},
            {"reviews": [[]]},
        ):
            with (
                self.subTest(keys=bad.keys()),
                patch("semantic_guard.audit.formal_claims.run_kernel") as replay,
            ):
                with self.assertRaises(ValueError):
                    audit_claim_scope_v2(bad)
                replay.assert_not_called()

    def test_no_coercion_of_boolean_index(self):
        data = withdrawal()
        data["reviews"][0]["frames"][0]["source"] = False
        self.assert_rejected(data, "source")

    def test_mcp_and_cli_detect_tampering_without_compiler(self):
        data = withdrawal()
        data["reviews"][0]["frames"][-1]["ordinal"] = 1
        with patch("semantic_guard.audit.formal_claims.run_kernel") as replay:
            code, out, err = cli("--text", json.dumps(data), "--fail-on", "block")
            self.assertEqual((code, err), (3, ""))
            _, reply = asyncio.run(mcp.call_tool("audit_claims", {"kind": "claim_scope", "payload": data}))
            replay.assert_not_called()
        self.assertEqual(reply["disposition"], "block")
        self.assertEqual(source_evidence(json.loads(out)), source_evidence(reply))

    def test_extraction_to_lean_is_a_separate_observation(self):
        with patch(
            "semantic_guard.audit.formal_claims.run_kernel", side_effect=KernelUnavailableError()
        ) as replay:
            code, out, err = cli("--text", TEXT, "--fail-on", "warn")
            self.assertEqual((code, err), (3, ""))
            env = json.loads(out)
            validate_audit_envelope(env)
            self.assertEqual(replay.call_args.args[0], "claim_scope")
            reviews = replay.call_args.args[1]["reviews"]
            self.assertEqual(reviews[0]["frames"], withdrawal()["reviews"][0]["frames"])
            self.assertEqual(reviews[0]["sources"][0]["text"], TEXT)
            self.assertEqual(env["obligations"][0]["reason"], "formal_kernel_unavailable")
            self.assertEqual(env["evidence"][0]["tier"], "nlp_signal")
            self.assertNotIn(TEXT, out)

    def test_structured_input_without_decision_frames_is_preserved(self):
        for payload in ({"text": "開いてる", "rows": [], "edits": []}, {"events": [], "through_end": True}):
            expected = copy.deepcopy(payload)
            with patch(
                "semantic_guard.audit.formal_claims.run_kernel", side_effect=KernelUnavailableError()
            ) as replay:
                audit_claim_scope_v2(payload)
                self.assertEqual(payload, expected)
                self.assertEqual(replay.call_args.args[1], expected)


class NativeDecisionChecks(unittest.TestCase):
    """The real kernel is built in the Lean job. Python-only jobs keep the checks above."""

    @classmethod
    def setUpClass(cls):
        from semantic_guard.formal import (
            build_native_kernel,
            cache_destination,
            find_lean_toolchain,
            kernel_fingerprint,
        )

        if not cache_destination(kernel_fingerprint()).is_dir():
            if find_lean_toolchain() is None:
                raise unittest.SkipTest("Native decision replay requires Lean 4.36.0")
            build_native_kernel()

    def replay(self, text, expected="pass"):
        env = audit_claim_scope_v2({"text": text})
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], expected, (text, env["findings"], env["unknowns"]))
        self.assertEqual(env["acceptance"]["status"], "pending")
        self.assertEqual([e["tier"] for e in env["evidence"]], ["formal_lean", "nlp_signal"])
        self.assertEqual(env["obligations"][0]["required_min_tier"], "formal_lean")
        self.assertEqual(env["obligations"][1]["required_min_tier"], "nlp_signal")
        return result(env)

    def test_cli_text_file_and_mcp_real_replay(self):
        _, reply = asyncio.run(
            mcp.call_tool("audit_claims", {"kind": "claim_scope", "payload": {"text": TEXT}})
        )
        for args in (
            ("--text", TEXT),
            ("--file", str(EXAMPLES / "withdrawal.json")),
            ("--text", json.dumps({"text": TEXT})),
        ):
            code, out, err = cli(*args)
            self.assertEqual((code, err), (0, ""))
            env = json.loads(out)
            validate_audit_envelope(env)
            self.assertEqual(env["disposition"], "pass")
            self.assertEqual(result(env), result(reply))
            self.assertEqual(decisions(result(env)), {"p": "support", "q": None})
            self.assertEqual(result(env)["links"][-1]["basis"], [1])
        self.assertEqual(source_evidence(reply)["mode"], "extracted")

    def test_summary_selection_preserves_assessments_and_withdrawal_basis(self):
        for subjects in (["p", "q"], ["p"], []):
            with self.subTest(subjects=subjects):
                payload = withdrawal()
                payload["reviews"][0]["subjects"] = subjects
                env = audit_claim_scope_v2(payload)
                self.assertEqual(env["disposition"], "pass")
                view = result(env)
                self.assertEqual([d["subject"] for d in view["decisions"]], subjects)
                detail = assessments(view)
                self.assertEqual(set(detail), {("p", 0), ("q", 0)})
                self.assertEqual(detail["p", 0]["verdict"], "accepted")
                self.assertEqual(detail["q", 0]["verdict"], "unknown")
                self.assertEqual(detail["q", 0]["reasons"], ["withdrawn"])
                self.assertEqual(detail["q", 0]["basis"], [2])
                self.assertEqual(view["links"][-1]["basis"], [1])

    def test_number_and_name_disagree_without_changing_either_vote(self):
        for tail in ("二つ目の提案pを撤回する。", "２番目のp案の決定を保留に訂正する。"):
            view = self.replay(TRIPLE + tail, "warn")
            self.assertEqual(decisions(view), {"p": None, "q": None, "r": "support"})
            self.assertCountEqual(view["held"], ["p", "q"])
            self.assertEqual([slot["state"] for slot in view["slots"]], ["current"] * 3)
            self.assertEqual(view["links"][-1]["effect"], "unresolved")
            self.assertCountEqual(view["links"][-1]["basis"], [0, 1])
            rows = assessments(view)
            for name in ("p", "q"):
                self.assertEqual(rows[name, 0]["verdict"], "held")
                self.assertEqual(rows[name, 0]["reasons"], ["differentMatter"])
                self.assertIn(3, rows[name, 0]["basis"])
            self.assertEqual(rows["r", 0]["verdict"], "accepted")
        match = self.replay(TRIPLE + "二つ目の提案qを撤回する。")
        self.assertEqual(decisions(match), {"p": "support", "q": None, "r": "support"})
        self.assertEqual(match["links"][-1]["basis"], [1])

    def test_dispute_with_quotation_retirement_and_two_issues(self):
        prefix = "部長は「提案xを採る」と言った。" + TRIPLE
        view = self.replay(prefix + "二つ目の決定を撤回する。二つ目の提案pを撤回する。", "warn")
        self.assertCountEqual(view["held"], ["p", "q"])
        self.assertCountEqual(view["links"][-1]["basis"], [1, 4])
        self.assertEqual(decisions(view), {"x": None, "p": None, "q": None, "r": "support"})
        self.assertEqual(view["slots"][1]["state"], "withdrawn")
        for name in ("p", "q"):
            self.assertCountEqual(assessments(view)[name, 0]["reasons"], ["differentMatter", "inactivePrior"])

    def test_dispute_through_cli_and_mcp(self):
        code, out, err = cli("--text", DISPUTE, "--fail-on", "warn")
        self.assertEqual((code, err), (3, ""))
        _, mcp_env = asyncio.run(
            mcp.call_tool("audit_claims", {"kind": "claim_scope", "payload": {"text": DISPUTE}})
        )
        self.assertEqual(result(json.loads(out)), result(mcp_env))
        self.assertEqual(mcp_env["acceptance"]["status"], "pending")
        self.assertEqual(mcp_env["disposition"], "warn")
        self.assertEqual(source_evidence(mcp_env)["issues"], [])
        self.assertEqual(decisions(result(mcp_env)), {"p": None, "q": None, "r": "support"})

    def test_explicit_hold_unresolved_and_withdrawn_are_distinct(self):
        for text, status, name, verdict, reason in (
            ("提案pを保留する。", "pass", "p", "held", "explicit_hold"),
            (PAIR + "やっぱり後のほうはナシで。", "warn", "q", "held", "unresolved"),
            (PAIR + "提案pの採用を撤回する。", "pass", "p", "unknown", "withdrawn"),
            (PAIR + "提案pを採らない。", "warn", "p", "conflict", "conflict"),
        ):
            with self.subTest(text=text):
                view = self.replay(text, status)
                row = assessments(view)[name, 0]
                self.assertEqual(decisions(view)[name], None)
                self.assertEqual((row["verdict"], row["reasons"]), (verdict, [reason]))
                self.assertIn(len(view["links"]) - 1, row["basis"])
                if status == "pass":
                    self.assertFalse(view["held"])

    def test_correction_to_hold_keeps_ordinal_and_other_occurrences(self):
        old = "提案pを採る。提案pを採る。提案qを採る。"
        view = self.replay(old + "一つ目の決定を保留に訂正する。")
        self.assertEqual(decisions(view), {"p": None, "q": "support"})
        self.assertEqual([s["state"] for s in view["slots"]], ["suspended", "current", "current"])
        self.assertEqual(view["links"][-1]["basis"], [0])
        self.assertEqual(assessments(view)["p", 0]["reasons"], ["explicit_hold"])
        corrected = self.replay(old + "一つ目の決定を保留に訂正する。一つ目の決定を撤回する。")
        self.assertEqual(decisions(corrected), {"p": "support", "q": "support"})
        self.assertEqual(corrected["links"][-1]["basis"], [3])
        self.assertEqual([s["original"] for s in corrected["slots"]], [0, 1, 2])

    def test_version_dispute_does_not_spread_to_the_third_edition(self):
        votes = "".join(f"提案pの第{n}版を採る。" for n in (1, 2, 3))
        view = self.replay(votes + "二つ目の提案pの第1版を撤回する。", "warn")
        rows = assessments(view)
        self.assertEqual([rows["p", n]["verdict"] for n in (1, 2, 3)], ["held", "held", "accepted"])
        self.assertCountEqual(view["links"][-1]["basis"], [0, 1])
        self.assertIsNone(decisions(view)["p"])

    def test_repeating_a_withdrawal_keeps_the_unrelated_decision(self):
        view = self.replay(TEXT + "二つ目の決定を撤回する。", "warn")
        self.assertEqual(decisions(view), {"p": "support", "q": None})
        self.assertEqual(view["held"], ["q"])
        self.assertEqual(assessments(view)["q", 0]["reasons"], ["inactivePrior"])
        self.assertEqual(view["links"][-1]["basis"], [2])
        self.assertEqual(view["slots"][1]["state"], "withdrawn")

    def test_fresh_hold_and_correction_have_different_histories(self):
        standalone = self.replay("提案pを採る。提案pを保留する。二つ目の決定を撤回する。")
        self.assertEqual(decisions(standalone), {"p": "support"})
        self.assertEqual([s["state"] for s in standalone["slots"]], ["current", "withdrawn"])
        corrected = self.replay("提案pを採る。一つ目の決定を保留に訂正する。一つ目の決定を撤回する。")
        self.assertEqual(decisions(corrected), {"p": None})
        self.assertEqual(assessments(corrected)["p", 0]["reasons"], ["withdrawn"])
        self.assertEqual([s["basis"] for s in corrected["links"]], [[], [0], [1]])
        negative = self.replay(TRIPLE + "二つ目の提案qを不採用に訂正する。")
        self.assertEqual(assessments(negative)["q", 0]["verdict"], "rejected")
        self.assertEqual(decisions(negative), {"p": "support", "q": "exclude", "r": "support"})

    def test_attributed_hold_is_not_counted_and_an_owned_hold_can_be_corrected(self):
        text = "提案pを保留する。今のは部長の発言だ。提案qを採る。一つ目の決定を撤回する。"
        view = self.replay(text)
        self.assertEqual([s["state"] for s in view["slots"]], ["attributed", "withdrawn"])
        self.assertEqual(view["links"][-1]["basis"], [2])
        self.assertEqual(assessments(view)["p", 0]["verdict"], "unknown")
        view = self.replay("提案pを保留する。訂正する。やっぱり採る。")
        self.assertEqual(decisions(view), {"p": "support"})
        self.assertEqual(view["links"][-1]["basis"], [0])

    def test_mixed_reviews_keep_coverage_and_ambiguity_local(self):
        previous, current = withdrawal(), withdrawal()
        previous["reviews"][0]["through_end"] = False
        data = {"reviews": previous["reviews"] + current["reviews"]}
        env = audit_claim_scope_v2(data)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        first, second = env["evidence"][0]["metadata"]["kernel_output"]["reviews"]
        self.assertEqual(decisions(first), {"p": None, "q": None})
        self.assertEqual(decisions(second), {"p": "support", "q": None})
        self.assertEqual(assessments(first)["q", 0]["verdict"], "unconfirmed")
        self.assertEqual(assessments(second)["q", 0]["verdict"], "unknown")

    def test_numbered_changes_across_orders_stances_and_editions(self):
        """The ordinal selects an occurrence. The description can only agree or dispute it."""
        from itertools import permutations, product

        from semantic_guard.audit.decision_source import check_decision_sources
        from semantic_guard.formal import run_kernel

        actions = {
            "撤回する": "unknown",
            "保留に訂正する": "held",
            "採用に訂正する": "accepted",
            "不採用に訂正する": "rejected",
        }
        orders = [*permutations("pqr"), ("pの第1版", "pの第2版", "pの第3版")]
        for names, signs, action in product(orders, product((False, True), repeat=3), actions):
            identities = []
            for name in names:
                subject, _, edition = name.partition("の第")
                identities.append((subject, int(edition.removesuffix("版")) if edition else 0))
            votes = "".join(
                f"提案{name}を{'採る' if sign else '採らない'}。"
                for name, sign in zip(names, signs, strict=True)
            )
            cases, reviews = [], []
            for position, named in product(range(3), repeat=2):
                text = votes + "一二三"[position] + f"つ目の提案{names[named]}を{action}。"
                expected = ["accepted" if sign else "rejected" for sign in signs]
                if position == named:
                    expected[position] = actions[action]
                else:
                    expected[position] = expected[named] = "held"
                reading = check_decision_sources({"text": text})
                self.assertEqual(reading.literal_reviews, [0], text)
                self.assertFalse(reading.issues, text)
                reviews.extend(reading.reviews)
                cases.append((text, expected, {position, named}))
            output = run_kernel("claim_scope", {"reviews": reviews}).output
            for view, (text, expected, affected) in zip(output["reviews"], cases, strict=True):
                self.assertTrue(view["consistent"], text)
                self.assertEqual([row["verdict"] for row in view["assessments"]], expected, text)
                self.assertCountEqual(view["links"][-1]["basis"], affected, text)
                disputed = len(affected) == 2
                cancel = action == "撤回する"
                effect = "unresolved" if disputed else ("cancel" if cancel else "revise")
                self.assertEqual(view["links"][-1]["effect"], effect, text)
                self.assertEqual(view["links"][-1]["atFrame"], 3, text)
                rows = zip(identities, view["slots"], view["assessments"], strict=True)
                for i, (identity, slot, assessment) in enumerate(rows):
                    for item in (slot, assessment):
                        self.assertEqual((item["subject"], item["version"]), identity, text)
                        self.assertEqual(item["target_kind"], "proposal", text)
                        self.assertIsNone(item["purpose"], text)
                    changed = i in affected and not disputed
                    latest = 3 if changed else i
                    self.assertEqual((slot["original"], slot["latest"]), (i, latest), text)
                    basis = [i, 3] if disputed and i in affected else [latest]
                    self.assertCountEqual(assessment["basis"], basis, text)
                    state = "current"
                    sign = "support" if signs[i] else "exclude"
                    if changed:
                        if cancel:
                            state = "withdrawn"
                        elif action == "保留に訂正する":
                            state, sign = "suspended", ""
                        else:
                            sign = "support" if action == "採用に訂正する" else "exclude"
                    self.assertEqual((slot["state"], slot["sign"]), (state, sign), text)
                if len(affected) == 2:
                    self.assertEqual([s["state"] for s in view["slots"]], ["current"] * 3, text)
                    self.assertEqual(
                        [a["reasons"] for a in view["assessments"]],
                        [["differentMatter"] if i in affected else [] for i in range(3)],
                        text,
                    )

    def test_mention_order_is_independent_of_edition_number(self):
        votes = "提案pの第3版を採る。提案pの第2版を採らない。提案pの第1版を採る。"
        first = self.replay(votes + "一つ目の提案pの第3版を撤回する。")
        second = self.replay(votes + "二つ目の提案pの第2版の不採用の決定を撤回する。")
        disputed = self.replay(votes + "一つ目の提案pの第1版を撤回する。", "warn")
        for view, basis, verdicts in (
            (first, [0], {3: "unknown", 2: "rejected", 1: "accepted"}),
            (second, [1], {3: "accepted", 2: "unknown", 1: "accepted"}),
            (disputed, [0, 2], {3: "held", 2: "rejected", 1: "held"}),
        ):
            self.assertCountEqual(view["links"][-1]["basis"], basis)
            self.assertCountEqual(
                [(a["subject"], a["version"], a["verdict"]) for a in view["assessments"]],
                [("p", edition, verdict) for edition, verdict in verdicts.items()],
            )

    def test_withdrawal_keeps_only_independent_evidence_for_the_other_stance(self):
        opposing = "提案pを採る。提案pを採らない。"
        for old, ordinal, remaining in (("採用", 0, "exclude"), ("不採用", 1, "support")):
            view = self.replay(opposing + f"提案pの{old}を撤回する。")
            self.assertEqual(decisions(view), {"p": remaining})
            self.assertEqual(view["links"][-1]["basis"], [ordinal])
            self.assertEqual(assessments(view)["p", 0]["basis"], [1 - ordinal])
        ambiguous = self.replay("提案pを採る。提案pを採る。提案pの採用を撤回する。", "warn")
        self.assertEqual(assessments(ambiguous)["p", 0]["reasons"], ["ambiguousPrior"])
        self.assertEqual([s["state"] for s in ambiguous["slots"]], ["current", "current"])
        opposite = self.replay(opposing + "二つ目の提案pの採用を撤回する。", "warn")
        self.assertEqual([s["state"] for s in opposite["slots"]], ["current", "current"])

    def test_mismatched_polarity_does_not_block_an_unrelated_wording(self):
        view = self.replay("文案pを採る。提案pを採らない。提案pの採用を撤回する。", "warn")
        self.assertEqual(
            {a["target_kind"]: a["verdict"] for a in view["assessments"]},
            {"wording": "accepted", "proposal": "held"},
        )

    def test_past_negated_quoted_or_questioned_hold_is_not_a_current_stance(self):
        for tail in (
            "提案pはまだ決めていなかった。",
            "提案pを保留しない。",
            "二つ目の提案pを保留に訂正しない。",
            "「二つ目の提案pを保留に訂正する」と彼が言った。",
            "二つ目の提案pを保留に訂正する？",
            "二つ目の提案pを撤回しない。",
            "二つ目の提案pを撤回する？",
        ):
            with self.subTest(tail=tail):
                view = self.replay(PAIR + tail)
                self.assertEqual(decisions(view), {"p": "support", "q": "support"})
                self.assertFalse(view["held"])
                self.assertEqual(len(view["slots"]), 2)

    def test_partial_history_cannot_state_a_current_verdict(self):
        annotated = withdrawal()
        annotated["reviews"][0]["through_end"] = False
        for data in ({"text": TEXT, "through_end": False}, annotated):
            env = audit_claim_scope_v2(data)
            validate_audit_envelope(env)
            self.assertEqual(env["disposition"], "warn")
            self.assertIn("unknown.claim-scope.partial-history", {x["unknown_id"] for x in env["unknowns"]})
            view = result(env)
            self.assertEqual(decisions(view), {"p": None, "q": None})
            self.assertEqual([s["state"] for s in view["slots"]], ["current", "withdrawn"])
            self.assertEqual({a["verdict"] for a in view["assessments"]}, {"unconfirmed"})
            self.assertCountEqual(
                [(a["subject"], a["reasons"]) for a in view["assessments"]],
                [("p", ["partial_history"]), ("q", ["partial_history", "withdrawn"])],
            )
            self.assertFalse(source_evidence(env)["reviews"][0]["through_end"])
        self.assertEqual(decisions(self.replay(TEXT)), {"p": "support", "q": None})

    def test_older_review_producers_can_call_the_new_kernel_without_coverage(self):
        # A running MCP process may still produce the previous review JSON.
        # Exercise Lean directly so the new Python default cannot mask a break.
        from semantic_guard.formal import run_kernel

        legacy = withdrawal()
        self.assertNotIn("through_end", legacy["reviews"][0])
        view = run_kernel("claim_scope", legacy).output["reviews"][0]
        self.assertEqual(view, self.replay(TEXT))
        legacy["reviews"][0]["through_end"] = False
        incomplete = run_kernel("claim_scope", legacy).output["reviews"][0]
        self.assertEqual({a["verdict"] for a in incomplete["assessments"]}, {"unconfirmed"})

    def test_uncached_source_replay_agrees_with_native_decisions(self):
        from tempfile import TemporaryDirectory

        from semantic_guard.formal import find_lean_toolchain

        native = self.replay(DISPUTE, "warn")
        with TemporaryDirectory() as cache:
            env = audit_claim_scope_v2({"text": DISPUTE}, cache_root=Path(cache))
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        if find_lean_toolchain() is None:
            self.assertEqual(env["obligations"][0]["reason"], "formal_kernel_unavailable")
            self.assertEqual([e["tier"] for e in env["evidence"]], ["nlp_signal"])
        else:
            self.assertEqual(env["evidence"][0]["tier"], "formal_lean", env["obligations"])
            self.assertEqual(env["evidence"][0]["metadata"]["mode"], "source")
            self.assertEqual(result(env), native)

    def test_unlocated_ordinal_cannot_give_a_current_versioned_verdict(self):
        view = self.replay("提案pの第1版を採る。三つ目の決定を撤回する。", "warn")
        self.assertEqual(view["held"], [""])
        self.assertEqual(assessments(view)["p", 1]["verdict"], "held")
        self.assertEqual(assessments(view)["p", 1]["reasons"], ["missingPrior"])

    def test_same_label_cannot_transfer_a_judgment_between_uses_or_targets(self):
        uses = "本文には提案pを採る。表紙には提案pを採らない。"
        distinct = self.replay(uses)
        self.assertEqual(
            {(a["purpose"], a["verdict"]) for a in distinct["assessments"]},
            {("本文", "accepted"), ("表紙", "rejected")},
        )
        self.assertIsNone(decisions(distinct)["p"])
        selected = self.replay(uses + "表紙には提案pを撤回する。")
        self.assertEqual(selected["links"][-1]["basis"], [1])
        self.assertEqual([s["state"] for s in selected["slots"]], ["current", "withdrawn"])
        wrong = self.replay("本文には提案pを採る。表紙には提案pを撤回する。", "warn")
        self.assertEqual(wrong["slots"][0]["state"], "current")
        self.assertEqual(
            {a["purpose"]: a["verdict"] for a in wrong["assessments"]}, {"本文": "accepted", "表紙": "held"}
        )
        wording = self.replay("文案pを採る。提案pを採る。提案pを撤回する。")
        self.assertEqual(
            {a["target_kind"]: a["verdict"] for a in wording["assessments"]},
            {"wording": "accepted", "proposal": "unknown"},
        )
        self.assertIsNone(decisions(wording)["p"])
        self.assertEqual(wording["links"][-1]["basis"], [1])
        wrong = self.replay("文案pを採る。提案qを採る。一つ目の提案pを撤回する。", "warn")
        self.assertEqual(decisions(wrong), {"p": None, "q": "support"})
        self.assertEqual(wrong["slots"][0]["state"], "current")
        self.assertEqual(
            [a["reasons"] for a in wrong["assessments"] if a["subject"] == "p"],
            [["differentMatter"], ["differentMatter"]],
        )

    def test_unknown_actor_and_hidden_projection_cannot_authorize_a_change(self):
        data = withdrawal()
        data["reviews"][0]["sources"][0]["actor"] = "unknown"
        env = audit_claim_scope_v2(data)
        self.assertEqual(env["disposition"], "warn")
        self.assertFalse(result(env)["slots"])
        self.assertEqual({a["verdict"] for a in result(env)["assessments"]}, {"unknown"})
        data = withdrawal()
        rev = data["reviews"][0]
        rev["subjects"] = ["p"]
        rev["sources"][0]["text"] = PAIR + "二つ目の提案pを撤回する。"
        rev["frames"][-1].update(
            subject="p", exact="二つ目の提案pを撤回する。", stop=len(rev["sources"][0]["text"])
        )
        env = audit_claim_scope_v2(data)
        self.assertEqual(env["disposition"], "warn")
        self.assertCountEqual(result(env)["held"], ["p", "q"])
        self.assertEqual(decisions(result(env)), {"p": None})
        self.assertIn("ordinal", env["unknowns"][0]["question"])

    def test_ordinal_changes_and_retired_occurrences_keep_their_number(self):
        for ordinal in ("二つ目", "２番目", "第2", "二件目"):
            view = self.replay(PAIR + ordinal + "の決定を撤回する。")
            self.assertEqual(decisions(view), {"p": "support", "q": None})
        self.assertEqual(
            decisions(self.replay(TEXT.replace("二つ目", "一つ目"))), {"p": None, "q": "support"}
        )
        view = self.replay(
            "提案pを採る。提案qを採らない。提案rを採る。一つ目の決定を撤回する。２番目の決定を撤回する。"
        )
        self.assertEqual(decisions(view), {"p": None, "q": None, "r": "support"})
        self.assertEqual(view["links"][-1]["basis"], [1])

    def test_position_and_version_even_when_final_sign_is_identical(self):
        view = self.replay("提案pの第1版を採る。提案pの第2版を採る。二つ目の決定を撤回する。")
        self.assertEqual(decisions(view), {"p": "support"})
        self.assertEqual(
            [(s["version"], s["state"]) for s in view["slots"]], [(1, "current"), (2, "withdrawn")]
        )
        self.assertEqual(view["links"][-1]["basis"], [1])
        again = self.replay(TEXT.replace("q", "p"))
        self.assertEqual([s["state"] for s in again["slots"]], ["current", "withdrawn"])

    def test_quotation_attribution_negation_and_questions(self):
        view = self.replay("部長は「提案pを採る」と言った。提案qを採る。一つ目の決定を撤回する。")
        self.assertEqual([(s["subject"], s["state"]) for s in view["slots"]], [("q", "withdrawn")])
        self.assertEqual(view["links"][-1]["basis"], [1])
        self.assertEqual(
            decisions(self.replay("部長は「提案pを採らない」と言った。私は同じ結論だ。")), {"p": "exclude"}
        )
        self.assertEqual(decisions(self.replay("提案pを採らない。その決定を撤回しない。")), {"p": "exclude"})
        for phrase in (
            "二つ目の決定を撤回しない。",
            "二つ目の決定を撤回する？",
            "「二つ目の決定を撤回する」と彼が言った。",
        ):
            self.assertEqual(decisions(self.replay(PAIR + phrase)), {"p": "support", "q": "support"})

    def test_correction_and_independent_labels(self):
        view = self.replay("提案pを採る。訂正する。提案pを採らない。")
        self.assertEqual(decisions(view), {"p": "exclude"})
        self.assertEqual(view["links"][-1]["basis"], [0])
        separate = self.replay("提案pを採る。提案p2を採らない。提案p2についての判断を取り消す。")
        self.assertEqual(decisions(separate), {"p": "support", "p2": None})
        mapped = self.replay("青い札はp案で、赤い札はq案だ。今回は青い札を採る。もう一方は外す。")
        self.assertEqual(decisions(mapped), {"p": "support", "q": "exclude"})

    def test_relative_references_and_holds(self):
        group = self.replay(
            "提案rを採る。提案pと提案qは、前者を採用し、後者を不採用にする。後者の決定を撤回する。"
        )
        self.assertEqual(decisions(group), {"r": "support", "p": "support", "q": None})
        self.assertEqual(group["links"][-1]["basis"], [2])
        for s in (
            "三つ目の決定を撤回する。",
            "どちらかの決定を撤回する。",
            "やっぱり後のほうはナシで。",
            "提案rを採る。後者を撤回する。",
        ):
            unknown = self.replay(PAIR + s, "warn")
            self.assertTrue(unknown["held"])
            self.assertNotIn("withdrawn", [x["state"] for x in unknown["slots"]])
            self.assertCountEqual(
                [x["subject"] for x in unknown["decisions"]],
                ["p", "q", "r"] if "提案r" in s else ["p", "q"],
            )
            self.assertTrue(all(x["sign"] is None for x in unknown["decisions"]))

    def test_other_event_protocol(self):
        data = json.loads((EXAMPLES / "dependent-claims.json").read_text(encoding="utf-8"))
        env = audit_claim_scope_v2(data)
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(len(env["evidence"]), 1)
        output = env["evidence"][0]["metadata"]["kernel_output"]
        self.assertEqual(output["changes"], [{"chosen": "near", "held": [], "id": "fix", "state": "applied"}])
        self.assertCountEqual(
            [(row["id"], row["state"]) for row in output["claims"]],
            [("open", "active"), ("near", "withdrawn"), ("guide", "affected")],
        )

    def test_ambiguous_retraction_of_a_retraction(self):
        history = self.replay(TEXT + "いや、撤回しない。", "warn")
        self.assertTrue(history["held"])
        self.assertEqual(history["links"][-1]["effect"], "unresolved")
        self.assertEqual(history["slots"][1]["state"], "withdrawn")

    def test_no_ordinal_renumbering_after_an_earlier_quotation(self):
        view = self.replay("「提案pを採る」と彼が言った。提案qを採る。二つ目の決定を撤回する。", "warn")
        self.assertEqual([s["state"] for s in view["slots"]], ["current"])
        self.assertTrue(view["held"])

    def test_restart_withdraws_the_matching_old_sign_only(self):
        view = self.replay("提案pを採る。提案pの採用を取り消し、今回は不採用にする。")
        self.assertEqual(decisions(view), {"p": "exclude"})
        self.assertEqual([row["state"] for row in view["slots"]], ["withdrawn", "current"])
        self.assertEqual([row["basis"] for row in view["links"]], [[], [0], [1]])
        held = self.replay("提案pを採らない。提案pの採用を取り消し、今回は不採用にする。", "warn")
        self.assertTrue(held["held"])

    def test_conflict_is_not_an_ordinary_withdrawal(self):
        env = audit_claim_scope_v2({"text": "提案pを採る。提案pを採らない。"})
        self.assertEqual(env["disposition"], "warn")
        self.assertIn("unknown.claim-scope.conflicting-votes", {x["unknown_id"] for x in env["unknowns"]})
        self.assertEqual(decisions(result(env)), {"p": None})
        self.assertEqual(decisions(self.replay("提案pを採る。その決定を撤回する。")), {"p": None})

    def test_same_actor_context_ends_at_speaker_change(self):
        report = two_sources(PREFACE, ("提案pを採る。", "report", "other", "", ""))
        held = two_sources(VOTE, CONDITION)
        for data in (report, held):
            env = audit_claim_scope_v2(data)
            self.assertEqual(env["disposition"], "warn")
            self.assertEqual(decisions(result(env)), {"p": None})
        independent = two_sources(PREFACE, VOTE, actors=("external", "user"))
        env = audit_claim_scope_v2(independent)
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(decisions(result(env)), {"p": "support"})
        other = two_sources(VOTE, ("ただし提案qは予算が下りた場合だけだ。", "hold", "self", "q", ""))
        self.assertEqual(decisions(result(audit_claim_scope_v2(other))), {"p": "support"})

    def test_terminal_full_stop_can_be_omitted_but_not_the_occurrence(self):
        data = withdrawal()
        frame = data["reviews"][0]["frames"][2]
        frame.update(stop=25, exact="二つ目の決定を撤回する")
        env = audit_claim_scope_v2(data)
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(source_evidence(env)["reviews"][0]["frames"][2]["stop"], 25)
        self.assertEqual(decisions(result(env)), {"p": "support", "q": None})

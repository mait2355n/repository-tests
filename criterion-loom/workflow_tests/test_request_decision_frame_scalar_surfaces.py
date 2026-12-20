from __future__ import annotations

import unittest

from jsonschema import validate

from semantic_guard_workflow.decision_frame_scales import SCALE_SPECS
from semantic_guard_workflow.models import load_audit_result_schema
from semantic_guard_workflow.request_audit import audit_request
from semantic_guard_workflow.request_decision_frame import (
    DECISION_FRAME_SCHEMA_VERSION,
    PRECONDITION_ORDER_DIRECTION_RULE_ID,
)
from workflow_tests.test_request_decision_frame_generalized import (
    RegisteredScaleSignalProvider,
)

HEIGHT_QUESTION = "基準の次に身長が高いものはどれですか？"
BODY_WEIGHT_QUESTION = "基準の次に体重が重いものはどれですか？"
HEIGHT_ROWS = "低位：150cm\n基準：170cm\n高位：190cm\n"

# These examples are independent of SCALE_SPECS. The generated cases below
# would otherwise follow a mistaken registry change, including a reversed pole.
# Scores here increase with the named attribute (no rank numbers).
AXIS_EXAMPLES = (
    # axis, measure names, example unit, larger, smaller
    ("body_weight", ("体重",), "kg", "重い", "軽い"),
    ("weight", ("重量", "重さ"), "kg", "重い", "軽い"),
    ("mass", ("質量",), "kg", "重い", "軽い"),
    ("stature", ("身長",), "cm", "高い", "低い"),
    ("generic_height", ("高さ",), "cm", "高い", "低い"),
    ("elevation", ("標高",), "m", "高い", "低い"),
    ("score", ("点数", "得点", "スコア"), "点", "高い", "低い"),
    ("academic_performance", ("成績",), "点", "高い", "低い"),
    ("price", ("価格", "値段"), "円", "高い", "安い"),
    ("fee", ("料金",), "円", "高い", "安い"),
    ("cost", ("費用", "コスト"), "円", "高い", "低い"),
    ("population", ("人口",), "人", "多い", "少ない"),
    ("people_count", ("人数",), "人", "多い", "少ない"),
    ("case_count", ("件数",), "件", "多い", "少ない"),
    ("item_count", ("個数",), "個", "多い", "少ない"),
    ("quantity", ("数量",), "個", "多い", "少ない"),
    ("vote_count", ("票数",), "票", "多い", "少ない"),
    ("occurrence_count", ("回数",), "回", "多い", "少ない"),
    ("inventory_count", ("在庫数",), "個", "多い", "少ない"),
    ("distance", ("距離",), "km", "長い", "短い"),
    ("elapsed_time", ("所要時間",), "分", "長い", "短い"),
    ("processing_time", ("処理時間",), "秒", "長い", "短い"),
    ("response_time", ("応答時間",), "ms", "長い", "短い"),
    ("wait_time", ("待ち時間",), "分", "長い", "短い"),
    ("period", ("期間",), "日", "長い", "短い"),
    ("generic_time", ("時間",), "分", "長い", "短い"),
    ("speed", ("速度", "速さ"), "km/h", "速い", "遅い"),
    ("age", ("年齢",), "歳", "高い", "低い"),
    ("temperature", ("温度",), "℃", "高い", "低い"),
    ("air_temperature", ("気温",), "℃", "高い", "低い"),
    ("water_temperature", ("水温",), "℃", "高い", "低い"),
    ("body_temperature", ("体温",), "℃", "高い", "低い"),
    ("generic_size", ("大きさ",), "cm", "大きい", "小さい"),
    ("capacity", ("容量",), "L", "大きい", "小さい"),
    ("volume", ("体積",), "cm³", "大きい", "小さい"),
    ("area", ("面積",), "m²", "広い", "狭い"),
    ("spaciousness", ("広さ",), "m²", "広い", "狭い"),
    ("evaluation", ("評価",), "点", "高い", "低い"),
    ("evaluation_value", ("評価値",), "点", "高い", "低い"),
    ("evaluation_score", ("評価点",), "点", "高い", "低い"),
    ("rating", ("レーティング",), "点", "高い", "低い"),
    ("satisfaction", ("満足度",), "点", "高い", "低い"),
    ("priority", ("優先度",), "点", "高い", "低い"),
    ("importance", ("重要度",), "点", "高い", "低い"),
    ("difficulty", ("難易度",), "点", "高い", "低い"),
    ("risk", ("危険度",), "点", "高い", "低い"),
    ("urgency", ("緊急度",), "点", "高い", "低い"),
    ("confidence", ("信頼度",), "点", "高い", "低い"),
    ("strength", ("強度", "強さ"), "MPa", "高い", "低い"),
)


class RequestDecisionFrameScalarSurfaceTests(unittest.TestCase):
    def test_measure_axis_and_order_agree_with_independent_examples(self) -> None:
        self.assertCountEqual(
            [(axis, name) for axis, names, *_ in AXIS_EXAMPLES for name in names],
            [(a.axis_id, n) for scale in SCALE_SPECS for a in scale.axes for n in a.measure_terms],
        )
        values = {"stature": (150, 170, 190), "body_temperature": (36, 37, 38)}
        for axis, names, unit, high, low in AXIS_EXAMPLES:
            a, b, c = values.get(axis, (10, 20, 30))
            rows = [f"低位：{a}{unit}", f"基準：{b}{unit}", f"高位：{c}{unit}"]
            for name in names:
                question = f"基準の次に{name}が{high}ものはどれですか？"
                for order, term, data, direction in (
                    ("昇順", low, rows, "scale_low_pole_first"),
                    ("降順", high, rows[::-1], "scale_high_pole_first"),
                ):
                    for prefix in (
                        f"{name}の並び順：{order}\n" + "\n".join(data) + "\n",
                        f"{name}が{term}順に並べたとき、",
                    ):
                        with self.subTest(axis=axis, prefix=prefix):
                            frame = self._frame(self._audit(prefix + question))
                            self.assertEqual(frame["status"], "direction_bound")
                            self.assertEqual(frame["operation"]["order_axis_id"], axis)
                            self.assertEqual(frame["operation"]["measure"], name)
                            self.assertEqual(frame["operation"]["comparison_pole"], "high")
                            self.assertEqual(frame["direction_binding"]["direction"], direction)

    def test_arrangement_conditional_nara_binds_directly(self) -> None:
        result = self._audit("身長が高い順に並べるなら、" + HEIGHT_QUESTION)
        frame = self._frame(result)

        self.assertEqual(frame["status"], "direction_bound")
        self.assertEqual(
            frame["direction_binding"]["direction"],
            "scale_high_pole_first",
        )
        self.assertNotIn(
            PRECONDITION_ORDER_DIRECTION_RULE_ID,
            self._rule_ids(result),
        )
        self.assertEqual(
            result["details"]["decision_frame_summary"]["schema_version"],
            DECISION_FRAME_SCHEMA_VERSION,
        )
        validate(instance=result, schema=load_audit_result_schema())

    def test_explicit_ascending_and_descending_bind_every_registered_axis(self) -> None:
        cases = (
            ("昇", "scale_low_pole_first"),
            ("降", "scale_high_pole_first"),
        )
        for scale in SCALE_SPECS:
            for axis in scale.axes:
                for measure in axis.measure_terms:
                    question = (
                        f"基準の次に{measure}が"
                        f"{scale.canonical_high_term}ものはどれですか？"
                    )
                    for order_term, direction in cases:
                        text = f"{measure}の{order_term}順に並べたとき、{question}"
                        with self.subTest(
                            scale=scale.scale_id,
                            axis=axis.axis_id,
                            measure=measure,
                            order_term=order_term,
                        ):
                            result = self._audit(text)
                            frame = self._frame(result)
                            binding = frame["direction_binding"]
                            self.assertEqual(frame["status"], "direction_bound")
                            self.assertEqual(binding["direction"], direction)
                            self.assertEqual(
                                binding["accepted_evidence"][0]["order_axis_id"],
                                axis.axis_id,
                            )
                            self.assertEqual(
                                binding["accepted_evidence"][0]["axis_resolution"],
                                "explicit_measure",
                            )

    def test_ascending_and_descending_headers_require_an_explicit_axis(self) -> None:
        # Keep the row text fixed across unlike axes to isolate header binding.
        # This test makes no claim that cm can measure a price or a population.
        for scale in SCALE_SPECS:
            for axis in scale.axes:
                for measure in axis.measure_terms:
                    question = (
                        f"基準の次に{measure}が"
                        f"{scale.canonical_high_term}ものはどれですか？"
                    )
                    for order_term, direction in (
                        ("昇", "scale_low_pole_first"),
                        ("降", "scale_high_pole_first"),
                    ):
                        with self.subTest(
                            axis=axis.axis_id,
                            measure=measure,
                            order_term=order_term,
                        ):
                            result = self._audit(
                                f"{measure}の並び順：{order_term}順\n"
                                + HEIGHT_ROWS
                                + question
                            )
                            frame = self._frame(result)
                            self.assertEqual(frame["status"], "direction_bound")
                            self.assertEqual(
                                frame["direction_binding"]["direction"],
                                direction,
                            )

        for text in (
            "並び順：昇順\n" + HEIGHT_ROWS + HEIGHT_QUESTION,
            "並び順：降順\n" + HEIGHT_ROWS + HEIGHT_QUESTION,
            "標高の並び順：昇順\n" + HEIGHT_ROWS + HEIGHT_QUESTION,
            "身長の並び順：昇順\n" + HEIGHT_QUESTION,
            "身長の並び順：昇順\nX：150cm\nY：190cm\n" + HEIGHT_QUESTION,
        ):
            with self.subTest(text=text):
                frame = self._frame(self._audit(text))
                self.assertEqual(frame["status"], "direction_unbound")
                self.assertEqual(frame["direction_binding"]["status"], "missing")

    def test_pole_origin_surfaces_bind_every_registered_axis_and_term(self) -> None:
        for scale in SCALE_SPECS:
            for axis in scale.axes:
                for measure in axis.measure_terms:
                    question = (
                        f"基準の次に{measure}が"
                        f"{scale.canonical_high_term}ものはどれですか？"
                    )
                    families = (
                        (scale.high_terms, "ものから順に", "scale_high_pole_first"),
                        (scale.low_terms, "ものから順に", "scale_low_pole_first"),
                        (scale.high_terms, "方から", "scale_high_pole_first"),
                        (scale.low_terms, "方から", "scale_low_pole_first"),
                    )
                    for terms, suffix, direction in families:
                        for term in terms:
                            text = f"{measure}が{term}{suffix}並べたとき、{question}"
                            with self.subTest(
                                scale=scale.scale_id,
                                axis=axis.axis_id,
                                measure=measure,
                                term=term,
                                suffix=suffix,
                            ):
                                frame = self._frame(self._audit(text))
                                binding = frame["direction_binding"]
                                self.assertEqual(frame["status"], "direction_bound")
                                self.assertEqual(binding["direction"], direction)
                                self.assertEqual(
                                    binding["accepted_evidence"][0]["order_axis_id"],
                                    axis.axis_id,
                                )
                                self.assertEqual(
                                    binding["accepted_evidence"][0]["axis_resolution"],
                                    "explicit_measure",
                                )

    def test_bare_direction_surfaces_remain_unbound(self) -> None:
        cases = (
            "昇順に並べたとき、" + HEIGHT_QUESTION,
            "降順に並べたとき、" + HEIGHT_QUESTION,
            "高いものから順に並べたとき、" + HEIGHT_QUESTION,
            "重い方から並べたとき、" + BODY_WEIGHT_QUESTION,
        )
        for text in cases:
            with self.subTest(text=text):
                result = self._audit(text)
                frame = self._frame(result)
                self.assertEqual(frame["status"], "direction_unbound")
                self.assertEqual(frame["direction_binding"]["accepted_evidence"], [])
                self.assertIn(
                    PRECONDITION_ORDER_DIRECTION_RULE_ID,
                    self._rule_ids(result),
                )

    def test_new_surfaces_preserve_nonbinding_boundaries(self) -> None:
        cases = (
            (
                "標高の昇順に並べたとき、" + HEIGHT_QUESTION,
                "different_order_axis",
            ),
            (
                "体重の降順に並べたとき、" + HEIGHT_QUESTION,
                "different_scale",
            ),
            (
                "標高が高いものから順に並べたとき、" + HEIGHT_QUESTION,
                "different_order_axis",
            ),
            (
                "この3個を身長が高い順に並べるなら、この5個の中で、" + HEIGHT_QUESTION,
                "different_candidate_set",
            ),
            (
                "この3個を身長が高い方から並べるなら、"
                "この5個の中で、" + HEIGHT_QUESTION,
                "different_candidate_set",
            ),
            (
                "「身長が高いものから順」で並べたとき、" + HEIGHT_QUESTION,
                "quoted_or_code_example",
            ),
            (
                "「身長の降順」で並べたとき、" + HEIGHT_QUESTION,
                "quoted_or_code_example",
            ),
            (
                "身長の昇順に並べたときではなく、" + HEIGHT_QUESTION,
                "negated",
            ),
            (
                "身長が低いものから順に並べたときではなく、" + HEIGHT_QUESTION,
                "negated",
            ),
            (
                "身長が高い方から選ぶなら、" + HEIGHT_QUESTION,
                "unsupported_binding_form",
            ),
        )
        for text, reason in cases:
            with self.subTest(reason=reason, text=text):
                result = self._audit(text)
                frame = self._frame(result)
                binding = frame["direction_binding"]
                self.assertEqual(frame["status"], "direction_unbound")
                self.assertEqual(binding["accepted_evidence"], [])
                self.assertTrue(
                    any(
                        item.get("rejection_reasons") == [reason]
                        for item in binding["rejected_evidence"]
                    )
                )

    def test_historical_new_surface_does_not_become_a_live_frame(self) -> None:
        result = self._audit("旧版では身長が低い方から並べたとき、" + HEIGHT_QUESTION)
        summary = result["details"]["decision_frame_summary"]

        self.assertEqual(summary["status"], "not_applicable")
        self.assertEqual(summary["frames"], [])
        self.assertNotIn(
            PRECONDITION_ORDER_DIRECTION_RULE_ID,
            self._rule_ids(result),
        )

    def test_new_surface_conflict_uses_the_existing_primary_rule(self) -> None:
        text = (
            "身長の並び順：降順\n"
            + HEIGHT_ROWS
            + "身長が低いものから順に並べたとき、"
            + HEIGHT_QUESTION
        )
        result = self._audit(text)
        frame = self._frame(result)

        self.assertEqual(frame["status"], "direction_conflict")
        self.assertEqual(frame["direction_binding"]["status"], "conflict")
        self.assertEqual(len(frame["direction_binding"]["accepted_evidence"]), 2)
        self.assertIn(
            PRECONDITION_ORDER_DIRECTION_RULE_ID,
            self._rule_ids(result),
        )
        validate(instance=result, schema=load_audit_result_schema())

    @staticmethod
    def _audit(text: str) -> dict[str, object]:
        return audit_request(
            text,
            morphology_provider=RegisteredScaleSignalProvider(),
        )

    @staticmethod
    def _frame(result: dict[str, object]) -> dict[str, object]:
        return result["details"]["decision_frame_summary"]["frames"][0]

    @staticmethod
    def _rule_ids(result: dict[str, object]) -> set[str]:
        return {str(item.get("rule_id", "")) for item in result["findings"]}


if __name__ == "__main__":
    unittest.main()

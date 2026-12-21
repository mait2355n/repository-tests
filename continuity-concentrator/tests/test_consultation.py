"""Synthetic statements with explicit authors, targets and question boundaries."""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import jsonschema

from continuity_concentrator.cli import main
from continuity_concentrator.consultation import resume_consultation
from continuity_concentrator.paths import schema_path
from continuity_concentrator.records import ContinuityError


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/consultation.json"
PAST = "以前の案・現状未確認"


class ConsultationTests(unittest.TestCase):
    def setUp(self):
        self.source = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def preview(self, document):
        return resume_consultation(json.dumps(document), "demo", "map")

    def invalid(self, document):
        with self.assertRaises(ContinuityError) as error:
            self.preview(document)
        self.assertEqual(error.exception.code, "invalid_consultation")

    def test_withdraw_one_of_two_identical_ideas_and_quote_the_corrected_proposal(self):
        data = self.preview(self.source)
        self.assertEqual(data["successor"], {
            "目的": "散歩道の分岐を見つけやすくする", "未決の問い": "地図にどの目印を載せる？",
            "比較中の案": [{"案": "橋", "発案者": "編集者", "発言": "e1"},
                      {"案": "水車", "発案者": "製図係", "発言": "e5"}]})
        self.assertEqual(data[PAST], [{"案": "井戸", "発案者": "未確認", "発言": "e7"}])
        evidence = data["evidence"]
        self.assertEqual((evidence["source"], evidence["through"]), ("地図の打合せ・第2稿", "e8"))
        self.assertEqual([(e["act"], e["by"], e["target"]) for e in evidence["events"] if "target" in e],
                         [("withdraw", "案内係", "e2"), ("correct", "製図係", "e3"), ("quote", "編集者", "e5")])

    def test_unverified_tail_never_reopens_withdrawn_or_superseded_proposals(self):
        data = self.preview(dict(self.source, tail_verified=False))
        self.assertEqual(data["successor"], {})
        self.assertEqual([option["発言"] for option in data[PAST]], ["e1", "e5", "e7"])
        self.assertFalse(data["evidence"]["tail_verified"])

    def test_current_comparison_can_have_a_proposer_who_is_unknown(self):
        events = self.source["events"]
        del events[3]  # Both speakers still propose the bridge.
        events[-2]["by"] = None
        events[-1].update(compare=["e1", "e2", "e7"], previous=[])
        data = self.preview(self.source)
        self.assertEqual(data[PAST], [])
        self.assertEqual([(item["案"], item["発案者"]) for item in data["successor"]["比較中の案"]],
                         [("橋", "編集者"), ("橋", "案内係"), ("井戸", "未確認")])

    def test_explicit_owner_decisions_are_scoped_and_keep_their_polarity(self):
        events = self.source["events"]
        decision = {"id": "d", "act": "adopt", "by": "編集者", "scope": "目印", "idea": "c", "target": "e5"}
        events.insert(-1, decision)
        self.invalid(self.source)  # The same question cannot be both settled and open.
        events[-1].update(scope="用紙", question="紙の厚さは？", compare=[], previous=[])
        data = self.preview(self.source)
        self.assertEqual(data["successor"]["比較中の案"], [])
        self.assertEqual(data["evidence"]["events"][-2], decision)
        for change in ({"by": "製図係"}, {"target": "e3"}, {"target": "e6"},
                       {"idea": "a"}, {"idea": "d", "target": "e7"}):
            with self.subTest(change=change):
                events[-2] = dict(decision, **change)
                self.invalid(self.source)
        events[-2] = dict(decision, act="reject")
        events[-1].update(scope="目印", question="ほかの目印は？", compare=["e1"])
        data = self.preview(self.source)
        self.assertEqual(data["evidence"]["events"][-2]["act"], "reject")
        self.assertEqual([item["発言"] for item in data["successor"]["比較中の案"]], ["e1"])
        events[-1]["compare"].append("e5")
        self.invalid(self.source)

    def test_unresolved_targets_and_inconsistent_claims_are_held(self):
        for index, change in [
            (3, {"by": "編集者"}), (3, {"target": "e1"}), (3, {"target": ["e1", "e2"]}),
            (4, {"scope": "用紙"}), (4, {"by": "編集者"}), (4, {"target": "e6"}),
            (5, {"target": "e3"}), (5, {"label": "水門"}), (6, {"id": "e1"}),
            (6, {"idea": "b"}), (7, {"by": "案内係"}), (7, {"compare": ["e2"]}),
            (7, {"compare": ["e3"]}), (7, {"compare": ["e6"]}), (7, {"compare": ["e7"]}),
            (7, {"compare": ["e1", "e1"]}), (7, {"adopt": "e5"}), (7, {"previous": ["e2"]}),
        ]:
            with self.subTest(index=index, change=change):
                source = copy.deepcopy(self.source)
                source["events"][index].update(change)
                self.invalid(source)

    def test_missing_evidence_wrong_topic_or_incomplete_question(self):
        for change in ({"source": ""}, {"project_id": "other"}, {"topic_id": "other"}, {"through": "e7"},
                       {"tail_verified": 1}, {"tail_verified": None}, {"events": []}, {"decision": "adopt"},
                       {"events": self.source["events"][:-1]}, {"events": [None]}):
            with self.subTest(change=change):
                self.invalid(dict(self.source, **change))
        for field in ("compare", "previous", "question"):
            source = copy.deepcopy(self.source)
            del source["events"][-1][field]
            self.invalid(source)

    def test_ideographic_spaces_are_preserved_inside_prose_only(self):
        events = self.source["events"]
        events[4]["label"] = events[5]["label"] = "北の　水車"
        events[-1].update(purpose="散歩道　分岐の案内", question="橋　それとも水車？")
        view = self.preview(self.source)["successor"]
        self.assertEqual(view["比較中の案"][1]["案"], "北の　水車")
        self.assertEqual(view["目的"], "散歩道　分岐の案内")
        self.assertEqual(view["未決の問い"], "橋　それとも水車？")
        events[5]["label"] = "北の 水車"
        self.invalid(self.source)  # A quotation must still match exactly.
        events[5]["label"] = events[4]["label"]
        for index, field in ((0, "label"), (-1, "purpose"), (-1, "question")):
            for value in ("　橋", "橋　", "橋\t川", "橋\n川", "橋\x00川", "橋\u200b川"):
                with self.subTest(field=field, value=value):
                    source = copy.deepcopy(self.source)
                    source["events"][index][field] = value
                    self.invalid(source)
        source = copy.deepcopy(self.source)
        source["events"][0]["id"] = source["events"][-1]["compare"][0] = "e　1"
        self.invalid(source)
        self.invalid(dict(self.source, source="地図　資料"))

    def test_consultation_uses_utf8_bytes_even_with_other_standard_stream_encodings(self):
        command = [sys.executable, "-B", "-m", "continuity_concentrator.cli", "resume-consultation",
                   "--project", "demo", "--topic", "map", "--file"]
        raw = EXAMPLE.read_bytes()
        escaped = json.dumps(self.source, ensure_ascii=True).encode("ascii")
        expected = None
        for encoding in ("utf-8", "ascii", "cp932"):
            for name, body in (("file", None), ("stdin", raw), ("escaped", escaped),
                               ("invalid", raw.replace("井戸".encode("utf-8"), b"\xff"))):
                with self.subTest(encoding=encoding, name=name):
                    result = subprocess.run(
                        [*command, str(EXAMPLE) if body is None else "-"], input=body,
                        capture_output=True, env=dict(os.environ, PYTHONIOENCODING=encoding))
                    self.assertEqual(result.stderr, b"")
                    response = json.loads(result.stdout.decode("utf-8"))
                    if name == "invalid":
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(response["error"]["code"], "input_or_output_error")
                        self.assertIsNone(response["data"])
                    else:
                        self.assertEqual(result.returncode, 0)
                        self.assertEqual(response["data"]["successor"]["未決の問い"], "地図にどの目印を載せる？")
                        if expected is None:
                            expected = result.stdout
                        self.assertEqual(result.stdout, expected)

    def test_direct_cli_call_keeps_text_only_streams(self):
        input_stream = io.StringIO(EXAMPLE.read_text(encoding="utf-8"))
        output = io.StringIO()
        with patch.object(sys, "stdin", input_stream), patch.object(sys, "stdout", output):
            status = main(["resume-consultation", "--project", "demo", "--topic", "map", "--file", "-"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue())["data"], self.preview(self.source))

    def test_cli_reads_only_the_supplied_json_and_enforces_the_complete_result_budget(self):
        schema = json.loads(schema_path("continuity-result-v1.schema.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temp:
            store = Path(temp) / "absent"

            def run(*args, text=None, error=None):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "continuity_concentrator.cli", "resume-consultation",
                     "--project", "demo", "--topic", "map", "--file", "-" if text is not None else str(EXAMPLE),
                     *args], cwd=temp, input=text, text=True, capture_output=True,
                    env=dict(os.environ, CONTINUITY_STORE=str(store)))
                self.assertEqual(result.returncode, 1 if error else 0, result.stderr)
                self.assertEqual(result.stderr, "")
                response = json.loads(result.stdout)
                jsonschema.validate(response, schema)
                self.assertEqual(response["operation"], "resume_consultation")
                if error:
                    self.assertEqual(response["error"]["code"], error)
                    self.assertIsNone(response["data"])
                self.assertFalse(store.exists())
                return result.stdout

            output = run()
            size = len(output.rstrip("\n").encode("utf-8"))
            raw = EXAMPLE.read_text(encoding="utf-8")
            self.assertEqual(run("--max-bytes", str(size), text=raw), output)
            run("--max-bytes", str(size - 1), error="budget_too_small")
            run(text=raw.replace('"tail_verified": true', '"tail_verified": false, "tail_verified": true'),
                error="invalid_consultation")
            run(text="{", error="invalid_consultation")
            run(text=json.dumps(dict(self.source, topic_id="other")), error="invalid_consultation")

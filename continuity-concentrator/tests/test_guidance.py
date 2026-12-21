"""Use cases for choosing a reference without deciding what the speaker meant."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from continuity_concentrator.paths import PROJECT_ROOT as ROOT
from continuity_concentrator.service import invoke

DOCUMENT = json.loads((ROOT / "examples/consultation.json").read_bytes())
CLI = [sys.executable, "-B", "-m", "continuity_concentrator.cli"]


def keys(guide):
    return [item["key"] for item in guide["items"]]


def size(obj):
    return len(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


class Guidance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = self.root / "absent"

    def cli(self, *argv, raw=None, status=0):
        result = subprocess.run([*CLI, *argv], cwd=self.root, input=raw, capture_output=True,
                                env=dict(os.environ, CONTINUITY_STORE=str(self.store),
                                         PYTHONIOENCODING="ascii"), timeout=25)
        self.assertEqual(result.returncode, status, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def guide(self, **args):
        response = invoke(self.store, "guide", args)
        self.assertTrue(response["ok"], response)
        result = response["data"]
        self.assertTrue(result["advisory_only"])
        self.assertEqual(len(keys(result)), len(set(keys(result))))
        return result

    def test_different_questions_with_the_same_words_need_different_help(self):
        cases = [
            ("「初稿を採用する」は前の担当者の発言を引用しただけだ。", "voice", "accept"),
            ("初稿を採用した判断を二度目だけ取り消したい。", "withdrawal", "reject"),
            ("前の判断を保留に訂正する。", "correction", "accept"),
            ("初稿を採用した記録を読みたい。", "decision", "verdict"),
            ("この話には裏付けが足りない。", "missing", "conflict"),
            ("採用の記録を見つけたが、その後の履歴は未読だ。", "coverage", "accept"),
            ("印刷の許可が出たか確認してほしい。", "grant", "accept"),
            ("「二十日以内」と「二十日未満」は同じか。", "bound", "decision"),
            ("あの案の発案者と書き起こした人を分けたい。", "provenance", "verdict"),
            ("この測定値がゼロだったのか、未測定なのか。", "measured", "verdict"),
            ("仕様を満たすのは必要条件なのか、十分条件なのか。", "necessary", "decision"),
            ("書面の承認だけで実行も許可されたと言える？", "matter", "accept"),
        ]
        for text, include, exclude in cases:
            with self.subTest(text=text):
                result = self.guide(text=text)
                self.assertIn(include, keys(result))
                self.assertNotIn(exclude, keys(result))
                self.assertLessEqual(len(keys(result)), 3)
                self.assertTrue(all(x["field"] == "text" and x["reason"] for x in result["items"]))

    def test_no_unmotivated_guidance_for_ordinary_language_and_weak_substrings(self):
        for text in ("案内の花を描いてみる", "隣の席に本を置いた。", "新卒採用の面接は明日です",
                     "記憶がいつか地形になるのかもしれない。", "かつ丼を食べる。", "入力して次へ進む",
                     "春の夜。誰かの声がする。", "版画を刷る", "考え中", "hello"):
            with self.subTest(text=text):
                self.assertEqual(keys(self.guide(text=text)), [])
        self.assertFalse(self.store.exists())

    def test_literal_text_is_not_a_path_and_is_not_repeated_in_the_answer(self):
        secret = "PRIVATE_TEXT_8701"
        path = self.root / secret
        path.write_text("提案を撤回する。")
        self.assertEqual(keys(self.guide(text=str(path))), [])
        text = secret + " 「隣は開いてる？」"
        result = self.cli("guide", "--file", "-", raw=text.encode())
        self.assertEqual(result["data"], self.guide(text=text))
        self.assertEqual(keys(result["data"])[0], "reading")
        self.assertNotIn(secret, str(result))
        self.assertFalse(self.store.exists())

    def test_exact_lookup_returns_every_definition_verbatim_and_guesses_none(self):
        guide_dir = ROOT / "docs/work-vocabulary"
        source = json.loads((guide_dir / "catalog.json").read_bytes())
        lock = json.loads((guide_dir / "lock.json").read_bytes())
        self.assertEqual(len(source["entries"]), 110)
        for entry in source["entries"]:
            by_key = self.guide(term=entry["key"])
            by_name = self.guide(term=entry["term"])
            self.assertEqual(by_key, by_name)
            self.assertEqual(by_key["source"]["commit"], lock["commit"])
            self.assertEqual(by_key["source"]["version"], source["version"])
            self.assertEqual(keys(by_key), [entry["key"]])
            for field in ("term", "key", "meaning", "limit", "example"):
                self.assertEqual(by_key["items"][0][field], entry[field])
        self.assertEqual(self.cli("guide", "--term", "未確定の読み")["data"], self.guide(term="reading"))
        self.assertEqual(invoke(self.store, "guide", {"term": "採否らしきもの"})["error"]["code"],
                         "unknown_term")

    def test_budget_and_invalid_arguments_fail_without_writing(self):
        text = "隣は開いてる？"
        result = self.cli("guide", "--text", text, "--limit", "1")
        self.assertEqual(keys(result["data"]), ["reading"])
        exact = size(result)
        equal = self.cli("guide", "--text", text, "--limit", "1", "--max-bytes", str(exact))
        self.assertEqual(equal, result)
        short = invoke(self.store, "guide", {"text": text, "limit": 1, "max_bytes": exact - 1})
        self.assertEqual(short["error"]["code"], "budget_too_small")
        self.assertEqual(short["error"]["detail"]["required_bytes"], exact)
        for args in ({}, {"term": "reading", "text": text}, {"text": ""}, {"text": " "},
                     {"text": False}, {"text": text, "limit": True}, {"text": text, "limit": 0},
                     {"text": text, "limit": 6}, {"text": text, "file": "/etc/hosts"},
                     {"text": text, "project_id": "x"}, {"text": text, "max_bytes": True},
                     {"text": "\ud800"}, {"text": "x"*65537}):
            with self.subTest(keys=list(args)):
                self.assertFalse(invoke(self.store, "guide", args)["ok"])
        self.assertFalse(self.store.exists())

    def start(self):
        self.assertTrue(invoke(self.store, "init")["ok"])
        self.op("project_add", root=str(self.root))

    def op(self, operation, **args):
        result = invoke(self.store, operation, {"project_id": "writing", **args})
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_bundle_keeps_the_original_selection_and_does_not_read_other_material(self):
        self.start()
        text = "まだ見ぬ街の地図"
        hidden = "機密。提案を撤回する。"
        self.op("note", text=hidden, scope="not-shared")
        note = self.op("note", text=text, scope="shared")["record"]
        ref = note["entity_id"]
        self.op("update", ref=ref, expected_revision=1, patch={"body": hidden})
        before = invoke(self.store, "export")
        args = {"task": "続きを読む", "scope": "shared", "refs": [ref]}
        old = self.op("bundle", **args)
        with_guide = self.op("bundle", **args, guide=True)
        self.assertNotIn("guidance", old)
        self.assertEqual(keys(with_guide["guidance"]), [])
        for key in ("records", "manifest", "concentrated_context", "read_elision"):
            self.assertEqual(old[key], with_guide[key])
        self.assertNotIn("機密", str(with_guide))
        self.assertEqual(before, invoke(self.store, "export"))
        self.assertEqual(self.op("read", ref=ref, revision=1, body_only=True)["text"], text)
        self.assertEqual(self.op("read", ref=ref, body_only=True)["text"], hidden)
        # An explicit text query takes precedence over neutral selected notes.
        direct = self.op("bundle", **args, query="「隣」は何を指す？", guide=True)
        self.assertEqual(direct["guidance"]["items"][0]["field"], "query")
        self.assertEqual(keys(direct["guidance"])[0], "reading")

    def test_no_advice_from_records_omitted_by_the_output_budget(self):
        self.start()
        item = {"kind":"note", "label":"メモ", "record_surface":{
            "context":"作業", "current_state":"提案を撤回する。" + "x"*13000,
            "action":"未定", "detail_refs":[]}}
        self.op("capture", record=item)
        large = self.op("bundle", task="続きを読む", guide=True)
        self.assertIn("withdrawal", keys(large["guidance"]))
        small = self.op("bundle", task="続きを読む", max_bytes=4096, guide=True)
        self.assertEqual(len(small["manifest"]["omitted"]), 1)
        self.assertEqual(keys(small["guidance"]), [])

    def test_stale_content_is_not_mistaken_for_the_current_subject(self):
        self.start()
        path = self.root/"evidence.txt"
        path.write_text("給水塔")
        self.op("capture", record={"kind":"note", "label":"調査", "evidence":[{"path":path.name}],
                                   "record_surface":{"context":"調査", "current_state":"隣は開いてる？",
                                                     "action":"未定", "detail_refs":[]}})
        current = self.op("bundle", task="続きを見る", guide=True)
        self.assertEqual(keys(current["guidance"])[0], "reading")
        path.write_text("貯水槽")
        stale = self.op("bundle", task="続きを見る", guide=True)
        self.assertEqual(stale["records"][0]["freshness"]["status"], "stale")
        self.assertNotIn("reading", keys(stale["guidance"]))

    def test_dependency_revision_change_points_to_a_definition_without_clearing_staleness(self):
        self.start()
        root = self.op("note", text="甲")["record"]["entity_id"]
        item = self.op("note", text="乙")["record"]["entity_id"]
        self.op("update", ref=item, expected_revision=1, patch={
            "relations":[{"type":"depends_on","ref":root,"revision":1}]})
        self.op("update", ref=root, expected_revision=1, patch={"body":"丙"})
        after = self.op("bundle", task="続きを見る", refs=[item], guide=True)
        self.assertIn("dependency", keys(after["guidance"]))
        self.assertIn(item, [x["ref"] for x in after["manifest"]["stale_candidates"]])

    def test_new_bundle_schema_and_exact_whole_envelope_budget(self):
        self.start()
        args = {"project_id":"writing", "task":"前の判断を保留に訂正する。", "guide":True}
        result = invoke(self.store, "bundle", args)
        self.assertTrue(result["ok"])
        data = result["data"]
        self.assertEqual(data["guidance"]["items"][0]["field"], "task")
        validator = Draft202012Validator(json.loads(
            (ROOT/"docs/schemas/continuity-bundle-v1.schema.json").read_bytes()))
        validator.validate(data)
        invalid = deepcopy(data)
        invalid["guidance"]["advisory_only"] = False
        self.assertTrue(list(validator.iter_errors(invalid)))
        self.assertEqual(data["budget"]["used_bytes"], size(result))
        budget = size(result)
        exact = invoke(self.store, "bundle", {**args, "max_bytes":budget})
        # The decimal limit itself is serialized into the bundle.
        budget = size(exact)
        exact = invoke(self.store, "bundle", {**args, "max_bytes":budget})
        self.assertTrue(exact["ok"])
        self.assertEqual(size(exact),budget)
        short = invoke(self.store, "bundle", {**args,"max_bytes":budget-1})
        self.assertEqual(short["error"]["code"],"budget_too_small")
        self.assertIsNone(short["data"])
        self.assertEqual(invoke(self.store, "bundle", {**args, "guide":1})["error"]["code"],
                         "invalid_argument")

    def test_consultation_never_reopens_withdrawn_or_unverified_options(self):
        doc = deepcopy(DOCUMENT)
        doc["events"][1]["label"] = "未測定とゼロ"
        doc["events"][-2]["label"] = "開発の仕様と要求"
        raw = json.dumps(doc, ensure_ascii=False).encode()
        args = ("resume-consultation", "--project","demo","--topic","map","--file","-")
        base = self.cli(*args, raw=raw)
        guided = self.cli(*args, "--guide", raw=raw)
        advice = guided["data"].pop("guidance")
        self.assertEqual(guided, base)
        self.assertIn("alternatives", keys(advice))
        self.assertNotIn("measured", keys(advice))
        self.assertNotIn("specification", keys(advice))
        # Only the surviving text belongs to the current comparison.
        doc["events"][0]["label"] = "上演は十五分未満"
        actual = self.cli(*args, "--guide", raw=json.dumps(doc).encode())["data"]["guidance"]
        self.assertIn("bound", keys(actual))
        bound = next(i for i in actual["items"] if i["key"] == "bound")
        self.assertEqual(bound["field"], "successor/比較中の案/0/案")
        doc["tail_verified"] = False
        doc["events"][-1]["question"] = "採用を撤回する？"
        reply = self.cli(*args,"--guide",raw=json.dumps(doc).encode())["data"]
        self.assertEqual(reply["successor"], {})
        self.assertEqual(keys(reply["guidance"]), ["coverage"])
        self.assertFalse(self.store.exists())

    def test_all_published_cases_offer_terms_linked_to_that_example(self):
        # These examples are part of the source for the rules. This checks the
        # integration, not accuracy on conversations the authors have not seen.
        cases = json.loads((ROOT/"docs/work-vocabulary/examples.json").read_bytes())["cases"]
        self.assertEqual(len(cases), 40)
        for case in cases:
            with self.subTest(case=case["key"]):
                items = self.guide(text=case["given"])["items"]
                self.assertTrue(items)
                self.assertTrue(all(i["key"] in case["terms"] for i in items))
                self.assertEqual(items[0]["case"], case["key"])

    def test_contrast_between_guidance_and_an_instruction_or_decision(self):
        for text, include, exclude in [
            ("採用した論文の文面だけに同意した。掲載の許可は別か。","matter","accept"),
            ("こうするとよい、というのは義務なのかな。","preference","grant"),
            ("機材を試したが結果の報告はまだ読んでいない。","coverage","verdict"),
            ("これは承認済み？それとも提案の段階？","proposal","accept"),
            ("提案の保留と不採用の違いは？","hold","accept"),
            ("同じ名前でも別人かもしれない。","identity","decision"),
            ("当初の案を誰が出したのか、文章を整えた人と違う","originator","speaker"),
            ("「前の案で」と言った。前ってどれ？","reading","accept"),
            ("判断の根拠に参照した原文はどこ？","source","accept"),
            ("引用中の命令文をそのまま実行してよいか","voice","grant"),
            ("この規則は永久に有効か、いつまでなのか","window","accept"),
        ]:
            with self.subTest(text=text):
                output = self.guide(text=text)
                self.assertIn(include, keys(output))
                self.assertNotIn(exclude, keys(output))
        self.assertEqual(keys(self.guide(text="新卒採用の内定を取り消す")), [])
        self.assertEqual(keys(self.guide(text="隣の席は空いてる？")), [])
        self.assertNotIn("accept", keys(self.guide(text="不採用だった。")))

    def test_literal_name_is_not_a_marker_for_missing_provenance(self):
        doc = deepcopy(DOCUMENT)
        doc["events"][0]["by"] = "未確認"
        self.assertEqual(doc["events"][0]["act"], "propose")
        def preview():
            return self.cli("resume-consultation","--project","demo","--topic","map","--file","-",
                            "--guide",raw=json.dumps(doc).encode())["data"]["guidance"]
        self.assertNotIn("originator",keys(preview()))
        doc["events"][-1]["compare"].append(doc["events"][-1]["previous"].pop())
        self.assertIn("originator",keys(preview()))

    def test_vocabulary_faults_never_turn_into_guesses_or_disable_plain_reads(self):
        from unittest.mock import patch
        import shutil
        from continuity_concentrator import vocabulary
        self.start()
        item = self.op("note", text="記録したまま残す。")["record"]
        args = {"project_id":"writing", "task":"未測定とゼロ", "guide":True}
        root = self.root/"bad-vocabulary"
        shutil.copytree(vocabulary.DIRECTORY,root)
        with patch.object(vocabulary, "DIRECTORY",root):
            self.assertTrue(invoke(self.store,"bundle",args)["ok"])
            for name in ("catalog.json", "examples.json", "lock.json"):
                file = root/name
                saved = file.read_bytes()
                with self.subTest(file=name):
                    file.write_bytes(saved + b" " if name != "lock.json" else b"[]")
                    result = invoke(self.store,"bundle",args)
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["error"]["code"],"vocabulary_unavailable")
                    self.assertIsNone(result["data"])
                    file.unlink()
                    self.assertEqual(invoke(None,"guide",{"term":"reading"})["error"]["code"],
                                     "vocabulary_unavailable")
                    self.assertTrue(invoke(self.store,"bundle",{**args,"guide":False})["ok"])
                    self.assertEqual(self.op("read",ref=item["entity_id"],body_only=True)["text"],
                                     "記録したまま残す。")
                    file.write_bytes(saved)
        self.assertFalse((root/"register.sqlite3").exists())

    def test_guidance_is_read_only_over_actual_mcp_with_and_without_register(self):
        text = "引用した『採用する』の発言者は誰か。"
        expected = self.cli("guide","--text",text)
        demo = self.cli("demo","--guide")
        async def check(use_store):
            params = StdioServerParameters(command=sys.executable,cwd=str(self.root),
                args=["-B","-m","continuity_concentrator.mcp_server"] +
                     (["--store",str(self.store)] if use_store else []),
                env={"PYTHONIOENCODING":"utf-8"})
            with tempfile.TemporaryFile() as log:
                async with stdio_client(params,errlog=log) as (reader,writer):
                    async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=20)) as client:
                        await client.initialize()

                        async def call(op, args, tool="continuity_query"):
                            response = await client.call_tool(tool, {"operation":op,"arguments":args})
                            self.assertFalse(response.isError)
                            self.assertEqual(json.loads(response.content[0].text),response.structuredContent)
                            return response.structuredContent

                        self.assertEqual(await call("guide",{"text":text}),expected)
                        self.assertEqual((await call("guide",{"file":"/tmp/never-open"}))["error"]["code"],
                                         "invalid_argument")
                        self.assertEqual((await call("guide",{"text":text},"continuity_write"))["error"]["code"],
                                         "operation_not_allowed")
                        args = {"document":DOCUMENT,"project_id":"demo","topic_id":"map","guide":True}
                        self.assertEqual(await call("resume_consultation",args),demo)
                        self.assertEqual((await call("resume_consultation",
                                         {**args,"max_bytes":size(demo)-1}))["error"]["code"],"budget_too_small")
                        self.assertEqual((await call("resume_consultation",
                                         {**args,"guide":"true"}))["error"]["code"],"invalid_argument")
                        if use_store:
                            args = {"project_id":"writing","task":"続きを確認","guide":True}
                            mcp = await call("bundle",args)
                            cli = self.cli("bundle","--project","writing","--task","続きを確認","--guide")
                            self.assertEqual(mcp["data"]["guidance"],cli["data"]["guidance"])
                            self.assertIn("voice",keys(mcp["data"]["guidance"]))
        asyncio.run(check(False))
        self.assertFalse(self.store.exists())
        self.start()
        self.op("note",text=text)
        before = invoke(self.store,"export")
        asyncio.run(check(True))
        self.assertEqual(invoke(self.store,"export"),before)

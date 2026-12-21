"""Unstructured writing and a later reader must not acquire an invented decision."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from continuity_concentrator.service import invoke


TEXT = "  世界の端は、\r\n地形になるのかもしれない。\n「案にしよう」は引用。\t \r\n"


class FreeNotes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = self.root / "data"
        self.assertTrue(invoke(self.store, "init")["ok"])
        self.op("project_add", root=str(self.root))

    def op(self, kind, **args):
        result = invoke(self.store, kind, {"project_id": "writing", **args})
        self.assertTrue(result["ok"], result)
        return result["data"]

    def cli(self, *args, data=None, code=0):
        run = subprocess.run([sys.executable, "-B", "-m", "continuity_concentrator.cli",
                              *args, "--store", str(self.store), "--project", "writing"],
                             input=data, cwd=self.root, capture_output=True,
                             env=dict(os.environ, PYTHONIOENCODING="ascii"), timeout=25)
        self.assertEqual(run.returncode, code, run.stderr or run.stdout)
        return json.loads(run.stdout)

    def test_stdin_literal_read_after_restart_and_correction(self):
        saved = self.cli("note", "--file", "-", "--author", "作家", data=TEXT.encode())
        ref = saved["data"]["record"]["entity_id"]
        record = self.op("read", ref=ref)["record"]
        self.assertEqual((record["body"], record["author"], record["kind"], record["status"]),
                         (TEXT, "作家", "note", "draft"))
        self.assertEqual((record["relations"], record["contracts"], record["required"]), ([], [], False))
        self.assertNotIn("案にしよう", record["record_surface"]["action"])
        self.assertEqual(self.op("search", query="地形")["results"][0]["entity_id"], ref)
        self.op("update", ref=ref, expected_revision=1,
                patch={"body": "別の文章", "record_surface": {"current_state": "後の解釈"}})
        old = self.cli("read", ref, "--body", "--revision", "1")["data"]
        self.assertEqual((old["text"], old["revision"], old["not_live_source"]), (TEXT, 1, True))
        line = self.cli("read", ref, "--body", "--revision", "1",
                        "--start-line", "2", "--line-count", "1")["data"]
        self.assertEqual((line["text"], line["start_line"], line["end_line"], line["next_line"]),
                         ("地形になるのかもしれない。\n", 2, 2, 3))
        self.assertNotIn("後の解釈", str(old))
        self.assertEqual(self.op("read", ref=ref, body_only=True)["text"], "別の文章")

    def test_same_words_do_not_merge_speakers_or_establish_attribution(self):
        refs = []
        for metadata in [{}, {"author": "甲"}, {"author": "乙"}]:
            saved = self.op("note", text="同じ", **metadata)["record"]
            refs.append(saved["entity_id"])
        self.assertEqual(len(set(refs)), 3)
        self.assertEqual([self.op("read", ref=r)["record"]["author"] for r in refs],
                         ["unspecified", "甲", "乙"])

    def test_no_input_parser_or_automatic_file_resolution(self):
        path = self.root / "fragment"
        raw = '\ufeff{"status":"confirmed","action":"do it"}\r\n'
        path.write_bytes(raw.encode())
        saved = self.cli("note", "--file", str(path), "--scope", "story", "--label", "夜")["data"]["record"]
        record = self.op("read", ref=saved["handle"])["record"]
        self.assertEqual((record["body"], record["label"], record["scope"], record["status"]),
                         (raw, "夜", "story", "draft"))
        other = self.cli("note", "--text", str(path))["data"]["record"]
        self.assertEqual(self.op("read", ref=other["handle"], body_only=True)["text"], str(path))

    def test_rejects_invalid_and_prescriptive_payloads_without_writing(self):
        for values in ({"text": None}, {"text": " \t\n"}, {"text": "x", "status": "confirmed"},
                       {"text": "x", "author": ""}, {"text": "あ" * 349526}, {"text": "x", "file": "x"}):
            with self.subTest(keys=list(values)):
                result = invoke(self.store, "note", {"project_id": "writing", **values})
                self.assertFalse(result["ok"])
        self.assertFalse(self.cli("note", "--file", "-", data=b"\xff", code=1)["ok"])
        self.assertEqual(self.op("search")["matched"], 0)

    def test_stdio_separates_note_writes_and_reverse_reads(self):
        async def session_test():
            server = StdioServerParameters(
                command=sys.executable, cwd=str(self.root), env=dict(os.environ),
                args=["-B", "-m", "continuity_concentrator.mcp_server", "--store", str(self.store)])
            with tempfile.TemporaryFile() as log:
                async with stdio_client(server, errlog=log) as (read, write):
                    async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=20)) as client:
                        await client.initialize()

                        async def run(tool, op, **kwargs):
                            reply = await client.call_tool("continuity_" + tool, {
                                "operation": op, "arguments": {"project_id": "writing", **kwargs}})
                            return reply.structuredContent

                        denied = await run("query", "note", text="do not save")
                        self.assertEqual(denied["error"]["code"], "operation_not_allowed")
                        created = await run("write", "note", text=TEXT)
                        self.assertTrue(created["ok"], created)
                        ref = created["data"]["record"]["entity_id"]
                        note = self.op("note", text="この一文を使った")["record"]["entity_id"]
                        self.op("update", ref=note, expected_revision=1,
                                patch={"relations": [{"type": "derived_from", "ref": ref, "revision": 1}]})
                        denied = await run("write", "dependents", ref=ref)
                        self.assertEqual(denied["error"]["code"], "operation_not_allowed")
                        uses = await run("query", "dependents", ref=ref)
                        self.assertEqual(uses["data"]["dependents"][0]["ref"], note)
                        self.assertEqual(uses["data"]["root"]["author"], "unspecified")
                        self.assertEqual(self.cli("dependents", ref), uses)
                        return ref

        saved = asyncio.run(session_test())
        self.assertEqual(self.cli("read", saved, "--body")["data"]["text"], TEXT)
        self.assertEqual(self.op("search")["matched"], 2)

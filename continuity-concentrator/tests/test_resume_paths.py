"""Resume from a saved reference or live evidence via CLI and real MCP stdio."""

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


BRIDGE = "71000000-0000-4000-8000-000000000001"
MILL = "71000000-0000-4000-8000-000000000002"
TOWER = "71000000-0000-4000-8000-000000000003"
SOURCE = "編集者の「橋」から製図係の「水車」へ、さらに案内係の「塔」へ。分岐の目印を見直した。\r\n"


class ResumePathTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        root = self.base / "地図"
        root.mkdir()
        (root / "発言.txt").write_bytes(SOURCE.encode("utf-8"))
        self.store = self.base / "store"
        self.cli("init")
        self.cli("project-add", "--project", "demo", "--root", str(root))
        self.capture(BRIDGE, "編集者", "橋")

    def cli(self, operation, *args, document=None, expect_success=True):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "continuity_concentrator.cli",
             operation, "--store", str(self.store), *args],
            input=json.dumps(document).encode() if document is not None else None,
            cwd=self.base, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
            capture_output=True, timeout=30)
        response = json.loads(result.stdout.decode("utf-8"))
        if expect_success:
            self.assertTrue(response["ok"], response)
        self.assertEqual(result.returncode, 0 if response["ok"] else 1, result.stderr)
        return response

    def capture(self, ref, author, state, previous=None):
        record = {
            "entity_id": ref, "kind": "decision", "label": "目印", "status": "confirmed",
            "author": author, "evidence": [{"path": "発言.txt"}],
            "record_surface": {"context": "散歩道の分岐", "current_state": state,
                               "action": "地図の配置を確かめる", "detail_refs": ["発言.txt"]},
        }
        if previous:
            record["relations"] = [{"type": "supersedes", "ref": previous}]
        self.cli("capture", "--project", "demo", "--file", "-", document=record)

    async def queries(self, operation, *requests):
        params = StdioServerParameters(
            command=sys.executable, cwd=str(self.base), env=dict(os.environ),
            args=["-B", "-m", "continuity_concentrator.mcp_server", "--store", str(self.store)])
        responses = []
        with tempfile.TemporaryFile() as log:
            async with stdio_client(params, errlog=log) as (reader, writer):
                async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=20)) as session:
                    await session.initialize()
                    for request in requests:
                        reply = await session.call_tool("continuity_query", {
                            "operation": operation, "arguments": {"project_id": "demo", **request}})
                        responses.append(reply.structuredContent)
        return responses

    def test_saved_ref_follows_superseded_intermediate_to_current_author(self):
        self.capture(MILL, "製図係", "水車", BRIDGE)
        args = ("bundle", "--project", "demo", "--task", "再開", "--ref", BRIDGE)
        control = self.cli(*args)["data"]
        self.assertEqual([row["entity_id"] for row in control["records"]], [MILL])
        self.cli("update", "--project", "demo", MILL, "--expect", "1", "--file", "-",
                 document={"status": "superseded"})
        # Capture after the update, so both links pin the actual target revision.
        self.capture(TOWER, "案内係", "塔", MILL)
        mcp, = asyncio.run(self.queries("bundle", {"task": "再開", "refs": [BRIDGE]}))
        for channel, response in (("CLI", self.cli(*args)), ("MCP", mcp)):
            with self.subTest(channel=channel):
                self.assertTrue(response["ok"], response)
                data = response["data"]
                self.assertEqual([(r["entity_id"], r["author"], r["record_surface"]["current_state"])
                                  for r in data["records"]], [(TOWER, "案内係", "塔")])
                self.assertCountEqual([(s["from"], s["to"]) for s in data["manifest"]["substitutions"]],
                                      [(BRIDGE, MILL), (MILL, TOWER)])

    def test_live_evidence_fits_exact_envelope_but_not_one_byte_less(self):
        args = ("read", "--project", "demo", BRIDGE, "--evidence-index", "0")
        full = self.cli(*args)
        self.assertEqual(full["data"]["source"]["text"], SOURCE)
        size = len(json.dumps(full, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":")).encode("utf-8"))
        self.assertGreater(size, 512)
        limits = (size, size - 1)
        cli = [self.cli(*args, "--max-bytes", str(n), expect_success=False) for n in limits]
        mcp = asyncio.run(self.queries("read", *(
            {"ref": BRIDGE, "evidence_index": 0, "max_bytes": n} for n in limits)))
        for channel, (exact, short) in (("CLI", cli), ("MCP", mcp)):
            with self.subTest(channel=channel, limit=size):
                self.assertTrue(exact["ok"], exact)
                self.assertEqual(exact, full)
            with self.subTest(channel=channel, limit=size - 1):
                self.assertFalse(short["ok"], short)
                self.assertIsNone(short["data"])
                self.assertIn(short["error"]["code"], {"budget_insufficient", "budget_too_small"})

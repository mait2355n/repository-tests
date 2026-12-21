"""A new user can preview a real example before choosing or creating a register."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from continuity_concentrator import __version__


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/consultation.json"
CLI = [sys.executable, "-B", "-m", "continuity_concentrator.cli"]
SERVER = [sys.executable, "-B", "-m", "continuity_concentrator.mcp_server"]
PAST = "以前の案・現状未確認"


class StartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = self.root / "absent"
        self.env = dict(os.environ, CONTINUITY_STORE=str(self.store), PYTHONIOENCODING="ascii")
        self.source = json.loads(EXAMPLE.read_bytes())

    def cli(self, *args, data=None, status=0):
        r = subprocess.run([*CLI, *args], input=data, cwd=self.root, env=self.env,
                           capture_output=True, timeout=20)
        self.assertEqual(r.returncode, status, (r.stdout, r.stderr))
        self.assertEqual(r.stderr, b"")
        return json.loads(r.stdout.decode("utf-8"))

    def test_cli_and_mcp_report_the_package_and_plugin_version_without_a_store(self):
        version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
        plugin = ROOT / "plugins/continuity-concentrator/.codex-plugin/plugin.json"
        self.assertEqual(json.loads(plugin.read_bytes())["version"], version)
        self.assertEqual(__version__, version)
        for command, name in ((CLI, "continuity-concentrator"), (SERVER, "continuity-concentrator-mcp")):
            result = subprocess.run([*command, "--version"], capture_output=True, env=self.env,
                                    cwd=self.root, timeout=20, check=True)
            self.assertEqual(result.stdout.strip(), f"{name} {version}".encode("ascii"))
        self.assertFalse(self.store.exists())

    def test_demo_survives_an_unrelated_working_directory_and_does_not_use_a_store(self):
        folder = self.root / "examples"
        folder.mkdir()
        (folder / "consultation.json").write_text("{}", encoding="utf-8")
        demo = self.cli("demo")
        self.assertTrue(demo["ok"])
        self.assertEqual(demo["operation"], "resume_consultation")
        self.assertEqual(demo["data"]["successor"]["比較中の案"], [
            {"案": "橋", "発案者": "編集者", "発言": "e1"},
            {"案": "水車", "発案者": "製図係", "発言": "e5"},
        ])
        self.assertEqual(demo["data"][PAST], [{"案": "井戸", "発案者": "未確認", "発言": "e7"}])
        self.assertEqual(demo, self.cli("resume-consultation", "--project", "demo", "--topic",
                                       "map", "--file", "-", data=EXAMPLE.read_bytes()))
        self.assertFalse(self.store.exists())

    def test_supplied_documents_over_stdio_work_without_register_or_file_access(self):
        demo = self.cli("demo")
        size = len(json.dumps(demo, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
        args = {"project_id": "demo", "topic_id": "map", "document": self.source}

        async def check():
            params = StdioServerParameters(command=SERVER[0], args=SERVER[1:], cwd=str(self.root),
                                           env={"PYTHONIOENCODING": "utf-8"})
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()

                async def call(values, *, tool="continuity_query", op="resume_consultation"):
                    result = await client.call_tool(tool, {"operation": op, "arguments": values})
                    self.assertFalse(result.isError, result)
                    self.assertEqual(json.loads(result.content[0].text), result.structuredContent)
                    return result.structuredContent

                self.assertEqual(await call(args), demo)
                self.assertEqual(await call({**args, "document": EXAMPLE.read_text("utf-8"), "max_bytes": size}), demo)
                small = await call({**args, "max_bytes": size-1})
                self.assertEqual(small["error"]["code"], "budget_too_small")
                self.assertEqual(small["error"]["detail"]["required_bytes"], size)
                tail = await call({**args, "document": {**self.source, "tail_verified": False}})
                self.assertEqual(tail["data"]["successor"], {})
                self.assertEqual([i["発言"] for i in tail["data"][PAST]], ["e1","e5","e7"])
                for change, code in [
                    ({"file": str(EXAMPLE)}, "invalid_argument"),
                    ({"store": str(self.store)}, "invalid_argument"),
                    ({"project_id": "different"}, "invalid_consultation"),
                    ({"topic_id": "other"}, "invalid_consultation"),
                    ({"document": str(EXAMPLE)}, "invalid_consultation"),
                    ({"document": '{"owner":"a","owner":"b"}'}, "invalid_consultation"),
                    ({"max_bytes": True}, "invalid_argument"),
                ]:
                    bad = await call({**args, **change})
                    self.assertFalse(bad["ok"])
                    self.assertIsNone(bad["data"])
                    self.assertEqual(bad["error"]["code"], code)
                refused = await call(args, tool="continuity_write")
                self.assertEqual(refused["error"]["code"], "operation_not_allowed")
                self.assertEqual((await call({}, op="projects"))["error"]["code"], "store_not_configured")
        asyncio.run(check())
        self.assertFalse(self.store.exists())

    def test_json_author_and_text_round_trip_over_utf8_despite_ascii_streams(self):
        self.cli("init")
        self.cli("project-add", "--project", "demo", "--root", str(self.root))
        for escaped in (False, True):
            with self.subTest(escaped=escaped):
                text = "𠮷田の案\u0085橋か水車か\u2028見直し"
                record = {"author":"𠮷田","kind":"decision","label":"相談の目印","body":text,
                          "record_surface":{"context":"地図","current_state":text,"action":"再考","detail_refs":[]}}
                raw = json.dumps(record, ensure_ascii=escaped).encode("utf-8")
                result = self.cli("capture","--project","demo","--file","-",data=raw)
                rid = result["data"]["records"][0]["entity_id"]
                current = self.cli("read","--project","demo",rid)["data"]["record"]
                self.assertEqual((current["body"],current["author"]), (text,"𠮷田"))
                self.assertEqual(current["record_surface"]["current_state"], text)
        index = self.cli("search", "--project", "demo", "--query", "目印")
        self.assertEqual(index["data"]["matched"], 2)
        duplicate = self.cli("capture","--project","demo","--file","-",
                             data=b'{"author":"A","author":"B"}',status=1)
        self.assertEqual(duplicate["error"]["code"], "input_or_output_error")
        self.assertEqual(self.cli("search","--project","demo")["data"]["matched"], 2)

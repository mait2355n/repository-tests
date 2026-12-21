"""Independent v1 MCP stdio use cases, with no production expected-value helpers.

Each server is a real subprocess launched outside the source checkout. Original
sources and stores live only in TemporaryDirectory. Byte budgets apply to the
versioned application envelope, not the surrounding MCP protocol messages.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


SPEC_ID = "21000000-0000-4000-8000-000000000001"
DECISION_ID = "21000000-0000-4000-8000-000000000002"
DEBT_ID = "21000000-0000-4000-8000-000000000003"
INFERENCE_ID = "21000000-0000-4000-8000-000000000004"
POLICY = "仕様: 失敗時は2回まで再試行する。\n判断: 最初の失敗理由を保持する。\n未解決: 二重送信の境界試験。\n"


def application_bytes(value: dict) -> int:
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8"))


def authored_records() -> list[dict]:
    # Input construction is local to this test. The oracle below independently
    # spells out required facts and forbidden promotions instead of echoing it.
    records = []
    rows = (
        (SPEC_ID, "specification", "confirmed", "再試行は2回まで。"),
        (DECISION_ID, "decision", "confirmed", "最初の失敗理由を保持する。最後の例外だけに置換する案は棄却した。"),
        (DEBT_ID, "debt", "open", "二重送信になる境界条件は未検証。"),
        (INFERENCE_ID, "note", "inferred", "負荷時には待機間隔が足りない可能性。"),
    )
    for entity_id, kind, status, state in rows:
        records.append({
            "entity_id": entity_id, "label": "決済送信の継続", "kind": kind,
            "status": status, "scope": "payments", "author": "mcp-case-author",
            "record_surface": {"context": "決済送信の再開", "current_state": state,
                               "action": "二重送信の境界試験を追加する。", "detail_refs": ["判断.md"]},
            "evidence": [{"path": "判断.md"}],
        })
    records[0]["required"] = True
    records[0]["contracts"] = ["3回目の再試行を禁止する。"]
    records[1]["relations"] = [{"type": "depends_on", "ref": SPEC_ID}]
    records[3]["uncertainty"] = [{"kind": "inferred", "claim": "負荷時の待機間隔は実測していない。"}]
    return records


class OperationalMcpV1Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.project = self.base / "原資料"
        self.project.mkdir()
        self.source = self.project / "判断.md"
        self.source.write_bytes(POLICY.encode("utf-8"))
        self.foreign_cwd = self.base / "別の起動場所"
        self.foreign_cwd.mkdir()
        self.store = self.base / "register"

    @asynccontextmanager
    async def server(self, *, binding: str = "argument", store: Path | None = None,
                     environment_store: Path | None = None):
        selected_store = self.store if store is None else store
        environment = dict(os.environ)
        environment.pop("CONTINUITY_STORE", None)
        environment["PYTHONUNBUFFERED"] = "1"
        arguments = ["-m", "continuity_concentrator.mcp_server"]
        if environment_store is not None:
            environment["CONTINUITY_STORE"] = str(environment_store)
        if binding == "argument":
            arguments += ["--store", str(selected_store)]
        elif binding == "environment":
            environment["CONTINUITY_STORE"] = str(selected_store)
        elif binding == "user-store":
            arguments += ["--user-store"]
            environment["CONTINUITY_STORE"] = str(selected_store)
        elif binding != "unconfigured":
            raise AssertionError(f"Unknown test binding {binding}")
        parameters = StdioServerParameters(command=sys.executable, args=arguments,
                                          cwd=str(self.foreign_cwd), env=environment)
        failure = None
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errlog:
            async with stdio_client(parameters, errlog=errlog) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream,
                                         read_timeout_seconds=timedelta(seconds=15)) as session:
                    await session.initialize()
                    try:
                        yield session
                    except Exception as error:
                        # Close the transport before re-raising the test failure;
                        # otherwise anyio nests assertions in task-group errors.
                        failure = error
        if failure is not None:
            raise failure

    async def call(self, session: ClientSession, operation: str, arguments: dict | None = None,
                   *, write: bool = False, error: str | None = None) -> dict:
        result = await session.call_tool("continuity_write" if write else "continuity_query",
                                         {"operation": operation, "arguments": arguments or {}})
        self.assertFalse(result.isError, result)
        response = result.structuredContent
        self.assertIsInstance(response, dict, result)
        self.assertEqual(set(response), {"schema_version", "ok", "operation", "data", "error"})
        self.assertEqual(response["schema_version"], "continuity-result/v1")
        self.assertEqual(response["operation"], operation.replace("-", "_"))
        if error is not None:
            self.assertFalse(response["ok"], response)
            self.assertIsNone(response["data"])
            self.assertEqual(response["error"]["code"], error)
            self.assertEqual(set(response["error"]), {"code", "message", "detail", "hint"})
            self.assertTrue(response["error"]["message"])
            self.assertTrue(response["error"]["hint"])
        else:
            self.assertTrue(response["ok"], response)
            self.assertIsNone(response["error"])
        return response

    async def initialize_project(self, session: ClientSession) -> None:
        await self.call(session, "init", write=True)
        added = await self.call(session, "project_add", {"project_id": "payments", "root": str(self.project)}, write=True)
        self.assertEqual(added["data"]["project_id"], "payments")
        self.assertEqual(added["data"]["root"], str(self.project.resolve()))

    async def test_plugin_user_store_binding_waits_for_explicit_initialization(self):
        async with self.server(binding="user-store") as session:
            await self.call(session, "projects", error="store_not_initialized")
            self.assertFalse(self.store.exists())
            await self.initialize_project(session)
        async with self.server(binding="user-store") as session:
            result = await self.call(session, "projects")
            self.assertEqual(result["data"]["projects"][0]["project_id"], "payments")

    async def test_compact_selection_reviewed_update_and_tool_boundaries(self):
        async with self.server() as session:
            await self.initialize_project(session)
            await self.capture_case(session)
            index = await self.call(session, "search", {"project_id": "payments", "view": "index"})
            self.assertNotIn("record_surface", index["data"]["results"][0])
            self.source.write_bytes(POLICY.replace("2回", "3回").encode("utf-8"))
            args = {"project_id": "payments", "refs": [SPEC_ID, DECISION_ID]}
            diff = await self.call(session, "source_changes", args)
            self.assertEqual(len(diff["data"]["sources"]), 1)
            source = diff["data"]["sources"][0]
            self.assertEqual(len(source["owners"]), 2)
            update = {"project_id": "payments", "ref": SPEC_ID, "expected_revision": 1,
                      "patch": {"record_surface": {"current_state": "再試行は3回まで。"},
                                "contracts": ["4回目の再試行を禁止する。"]},
                      "refresh_evidence": True,
                      "expected_source_hashes": {"判断.md": source["current_sha256"]}}
            await self.call(session, "update", update, error="operation_not_allowed")
            await self.call(session, "source_changes", args, write=True, error="operation_not_allowed")
            self.source.write_bytes(b"changed after observation\n")
            await self.call(session, "update", update, write=True, error="source_changed")
            self.source.write_bytes(POLICY.replace("2回", "3回").encode("utf-8"))
            result = await self.call(session, "update", update, write=True)
            self.assertEqual(result["data"]["record"]["revision"], 2)
            await self.call(session, "update", update, write=True, error="revision_conflict")
            record = await self.call(session, "read", {"project_id": "payments", "ref": SPEC_ID})
            self.assertTrue(record["data"]["record"]["required"])

    async def capture_case(self, session: ClientSession) -> None:
        captured = await self.call(session, "capture", {"project_id": "payments", "record": authored_records()}, write=True)
        self.assertEqual({r["entity_id"] for r in captured["data"]["records"]},
                         {SPEC_ID, DECISION_ID, DEBT_ID, INFERENCE_ID})
        self.assertEqual({r["revision"] for r in captured["data"]["records"]}, {1})

    async def recovery_bundle(self, session: ClientSession) -> dict:
        response = await self.call(session, "bundle", {
            "project_id": "payments", "task": "二重送信の境界試験から再開する",
            "scope": "payments", "refs": [SPEC_ID, DECISION_ID, DEBT_ID, INFERENCE_ID],
            "required_kinds": ["specification", "decision", "debt"], "max_bytes": 24000,
        })
        self.assertEqual(response["data"]["budget"]["used_bytes"], application_bytes(response))
        self.assertLessEqual(application_bytes(response), 24000)
        return response

    def assert_recovery_facts(self, response: dict, *, debt_resolved: bool = False) -> None:
        self.assertTrue(response["ok"])
        data = response["data"]
        self.assertEqual(data["schema_version"], "continuity-bundle/v1")
        records = {r["entity_id"]: r for r in data["records"]}
        self.assertTrue({SPEC_ID, DECISION_ID, DEBT_ID, INFERENCE_ID}.issubset(records))
        self.assertEqual(records[SPEC_ID]["record_surface"]["current_state"], "再試行は2回まで。")
        self.assertEqual(records[SPEC_ID]["contracts"], ["3回目の再試行を禁止する。"])
        self.assertEqual(records[DECISION_ID]["record_surface"]["current_state"],
                         "最初の失敗理由を保持する。最後の例外だけに置換する案は棄却した。")
        self.assertEqual(records[INFERENCE_ID]["status"], "inferred")
        self.assertIn(INFERENCE_ID, {r["ref"] for r in data["manifest"]["inferred"]})
        self.assertIn("inferred", data["read_elision"]["active_reasons"])
        self.assertNotIn("human_acceptance", data)
        self.assertEqual(records[SPEC_ID]["author"], "mcp-case-author")
        self.assertEqual(records[SPEC_ID]["evidence"][0]["path"], "判断.md")
        self.assertEqual(records[SPEC_ID]["evidence"][0]["sha256"], hashlib.sha256(POLICY.encode("utf-8")).hexdigest())
        self.assertNotIn("text", records[SPEC_ID]["evidence"][0])
        if debt_resolved:
            self.assertEqual(records[DEBT_ID]["status"], "resolved")
            self.assertEqual(records[DEBT_ID]["revision"], 2)
            self.assertEqual(records[DEBT_ID]["record_surface"]["current_state"], "二重送信の境界試験を追加して再現を防いだ。")
            self.assertEqual(data["manifest"]["debt"], [])
        else:
            self.assertEqual(records[DEBT_ID]["status"], "open")
            self.assertEqual(records[DEBT_ID]["revision"], 1)
            debt = next(item for item in data["manifest"]["debt"] if item["ref"] == DEBT_ID)
            self.assertEqual(debt["current_state"], "二重送信になる境界条件は未検証。")
            self.assertEqual(debt["action"], "二重送信の境界試験を追加する。")

    async def test_stdio_lifecycle_restarts_updates_and_preserves_old_revision(self) -> None:
        original_source = self.source.read_bytes()
        async with self.server() as session:
            await self.initialize_project(session)
            imported = await self.call(session, "ingest", {"project_id": "payments", "patterns": ["判断.md"]}, write=True)
            self.assertEqual(imported["data"]["source_count"], 1)
            self.assertEqual(imported["data"]["records"][0]["status"], "draft")
            source_id = imported["data"]["records"][0]["entity_id"]
            await self.capture_case(session)
            self.assert_recovery_facts(await self.recovery_bundle(session))
        self.assertEqual(self.source.read_bytes(), original_source)

        # A new process has no prior request-local Python state to reuse.
        async with self.server() as session:
            self.assert_recovery_facts(await self.recovery_bundle(session))
            old = await self.call(session, "read", {"project_id": "payments", "ref": DEBT_ID, "revision": 1})
            self.assertEqual(old["data"]["record"]["status"], "open")
            self.assertEqual(old["data"]["record"]["evidence"][0]["text"], POLICY)
            self.assertTrue(old["data"]["not_live_source"])
            update = authored_records()[2]
            update["status"] = "resolved"
            update["record_surface"]["current_state"] = "二重送信の境界試験を追加して再現を防いだ。"
            update["record_surface"]["action"] = "再試行の負荷試験へ進む。"
            await self.call(session, "capture", {"project_id": "payments", "record": update, "expected_revision": 1}, write=True)
            self.assert_recovery_facts(await self.recovery_bundle(session), debt_resolved=True)
            history = await self.call(session, "history", {"project_id": "payments", "ref": DEBT_ID})
            self.assertEqual([r["revision"] for r in history["data"]["revisions"]], [1, 2])
            self.assertEqual([r["status"] for r in history["data"]["revisions"]], ["open", "resolved"])
            self.assertEqual(history["data"]["revisions"][0]["record_surface"]["current_state"], "二重送信になる境界条件は未検証。")
            self.assertEqual((await self.call(session, "read", {"project_id": "payments", "ref": DEBT_ID, "revision": 1}))["data"], old["data"])
            source = await self.call(session, "read", {"project_id": "payments", "ref": source_id})
            self.assertEqual(source["data"]["record"]["body"].encode("utf-8"), original_source)
            await self.call(session, "capture", {"project_id": "payments", "record": update, "expected_revision": 1},
                            write=True, error="revision_conflict")
        self.assertEqual(self.source.read_bytes(), original_source)

    async def test_public_recovery_oracle_rejects_missing_content_and_false_resolution(self) -> None:
        async with self.server() as session:
            await self.initialize_project(session)
            await self.capture_case(session)
            good = await self.recovery_bundle(session)
        self.assert_recovery_facts(good)
        # Deliberately corrupt actual received wire data, keeping schema-shaped
        # metadata intact. These are detection challenges, not product helpers.
        no_content = copy.deepcopy(good)
        next(r for r in no_content["data"]["records"] if r["entity_id"] == DECISION_ID)["record_surface"]["current_state"] = ""
        with self.assertRaises(AssertionError):
            self.assert_recovery_facts(no_content)
        false_resolution = copy.deepcopy(good)
        false_resolution["data"]["manifest"]["debt"][0]["current_state"] = "確認済み。"
        with self.assertRaises(AssertionError):
            self.assert_recovery_facts(false_resolution)
        promoted = copy.deepcopy(good)
        next(r for r in promoted["data"]["records"] if r["entity_id"] == INFERENCE_ID)["status"] = "confirmed"
        with self.assertRaises(AssertionError):
            self.assert_recovery_facts(promoted)

    async def test_live_hash_change_with_unchanged_mtime_stales_and_refuses_read(self) -> None:
        async with self.server() as session:
            await self.initialize_project(session)
            await self.capture_case(session)
            current = await self.call(session, "check", {"project_id": "payments"})
            self.assertEqual({r["freshness"] for r in current["data"]["records"]}, {"current"})
            before = self.source.stat()
            changed = POLICY.replace("2回", "3回")
            self.source.write_bytes(changed.encode("utf-8"))
            os.utime(self.source, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(self.source.stat().st_mtime_ns, before.st_mtime_ns)
            stale = await self.call(session, "check", {"project_id": "payments"})
            spec = next(r for r in stale["data"]["records"] if r["ref"] == SPEC_ID)
            self.assertEqual(spec["freshness"], "stale")
            self.assertEqual(spec["evidence"][0]["status"], "changed")
            response = await self.recovery_bundle(session)
            self.assert_recovery_facts(response)
            candidates = {r["ref"] for r in response["data"]["manifest"]["stale_candidates"]}
            self.assertTrue({SPEC_ID, DECISION_ID}.issubset(candidates))
            self.assertIn("stale_candidates", response["data"]["read_elision"]["active_reasons"])
            await self.call(session, "read", {"project_id": "payments", "ref": SPEC_ID, "evidence_index": 0}, error="source_changed")
            live = await self.call(session, "read", {"project_id": "payments", "ref": SPEC_ID, "evidence_index": 0,
                                                     "allow_changed": True, "line_count": 1})
            self.assertEqual(live["data"]["source"]["text"], "仕様: 失敗時は3回まで再試行する。\n")
            self.assertEqual(live["data"]["source"]["expected_sha256"], hashlib.sha256(POLICY.encode("utf-8")).hexdigest())
            self.assertEqual(live["data"]["source"]["current_sha256"], hashlib.sha256(changed.encode("utf-8")).hexdigest())
            stored = await self.call(session, "read", {"project_id": "payments", "ref": SPEC_ID})
            self.assertEqual(stored["data"]["record"]["evidence"][0]["text"], POLICY)

    async def test_tool_annotations_and_store_binding_reject_mutation_through_query(self) -> None:
        other_store = self.base / "unrequested-store"
        async with self.server() as session:
            listed = {tool.name: tool for tool in (await session.list_tools()).tools}
            for name, readonly in (("continuity_query", True), ("continuity_write", False)):
                self.assertIn(name, listed)
                self.assertIs(listed[name].annotations.readOnlyHint, readonly)
                self.assertFalse(listed[name].annotations.destructiveHint)
                self.assertFalse(listed[name].annotations.openWorldHint)
                self.assertEqual(set(listed[name].inputSchema["required"]), {"operation", "arguments"})
            await self.initialize_project(session)
            before = (await self.call(session, "export"))["data"]
            await self.call(session, "capture", {"project_id": "payments", "record": authored_records()[0]}, error="operation_not_allowed")
            await self.call(session, "init", error="operation_not_allowed")
            await self.call(session, "projects", write=True, error="operation_not_allowed")
            await self.call(session, "projects", {"store": str(other_store)}, error="invalid_argument")
            await self.call(session, "init", {"store": str(other_store)}, write=True, error="invalid_argument")
            self.assertEqual((await self.call(session, "export"))["data"], before)
            projects = (await self.call(session, "projects"))["data"]["projects"]
            self.assertEqual([p["project_id"] for p in projects], ["payments"])
        self.assertFalse(other_store.exists())

    async def test_environment_binding_and_explicit_argument_precedence(self) -> None:
        environment_store = self.base / "environment-store"
        async with self.server(binding="environment", store=environment_store) as session:
            await self.initialize_project(session)
        self.assertTrue((environment_store / "register.sqlite3").is_file())
        self.assertFalse(self.store.exists())
        async with self.server(environment_store=environment_store) as session:
            await self.call(session, "init", write=True)
            self.assertEqual((await self.call(session, "projects"))["data"]["projects"], [])
        async with self.server(binding="environment", store=environment_store) as session:
            self.assertEqual([p["project_id"] for p in (await self.call(session, "projects"))["data"]["projects"]], ["payments"])

    async def test_unconfigured_server_errors_without_creating_store(self) -> None:
        async with self.server(binding="unconfigured") as session:
            self.assertIn("continuity_query", [tool.name for tool in (await session.list_tools()).tools])
            await self.call(session, "projects", error="store_not_configured")
            await self.call(session, "init", write=True, error="store_not_configured")
        self.assertFalse(self.store.exists())
        self.assertEqual(list(self.foreign_cwd.iterdir()), [])

    async def test_wrong_primitives_have_mcp_or_application_errors_and_leave_no_record(self) -> None:
        async with self.server() as session:
            await self.initialize_project(session)
            for tool, arguments in (
                ("continuity_query", {"operation": [], "arguments": {}}),
                ("continuity_query", {"operation": "projects", "arguments": []}),
                ("continuity_write", {"operation": "init"}),
            ):
                result = await session.call_tool(tool, arguments)
                self.assertTrue(result.isError, result)
            await self.call(session, "search", {"project_id": "payments", "limit": True}, error="invalid_argument")
            await self.call(session, "bundle", {"project_id": "payments", "task": "再開", "refs": False}, error="invalid_argument")
            await self.call(session, "capture", {"project_id": "payments", "record": "not-an-object"},
                            write=True, error="invalid_argument")
            self.assertEqual((await self.call(session, "search", {"project_id": "payments"}))["data"]["matched"], 0)


if __name__ == "__main__":
    unittest.main()

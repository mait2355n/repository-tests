"""Independent public-boundary tests for adjacent continuity code notes.

The expected values below come from SPEC.md.  They deliberately do not import
the code-note parser or its helpers, so malformed documents and stale hashes
are judged by fixtures assembled with the standard library.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import UUID

import yaml
from jsonschema import Draft202012Validator

from continuity_concentrator.service import invoke


PROJECT = "code-notes"
SOURCE_PATH = "src/日本語.py"
NOTE_PATH = SOURCE_PATH + ".cc.md"
NOTE_ID = "41000000-0000-4000-8000-000000000001"
OTHER_ID = "41000000-0000-4000-8000-000000000002"
RELATION_ID = "41000000-0000-4000-8000-000000000003"
SOURCE_TEXT = "def 合計(values):\n    return sum(values)\n"
SCHEMA_ROOT = Path(__file__).resolve().parents[1] / "docs" / "schemas"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def markdown(*, role: str = "数値列を合計する。", structure: str = "合計関数を一つ持つ。",
             inputs: str = "数値の反復可能値を受け、合計値を返す。",
             contracts: str = "- 入力順を変えない。\n- 空列は0を返す。",
             related: str = "[共通設計](../../docs/design.md)を参照する。",
             change: str = "境界値と呼出元を確認する。",
             unknown: str = "巨大入力の性能は未確認。") -> str:
    return (
        f"## 役割\n{role}\n\n"
        f"## 構成\n{structure}\n\n"
        f"## 入出力\n{inputs}\n\n"
        f"## 守る条件\n{contracts}\n\n"
        f"## 依存・関連\n{related}\n\n"
        f"## 変更時の確認\n{change}\n\n"
        f"## 未確認\n{unknown}\n"
    )


def note_document(source_sha256: str, *, entity_id: str = NOTE_ID,
                  source: str = "日本語.py", status: str = "confirmed",
                  body: str | None = None, extra_front_matter: str = "") -> str:
    relation = (
        "relations:\n"
        "  - type: candidate_ref\n"
        f"    ref: {RELATION_ID}\n"
        "    revision: null\n"
    )
    return (
        "---\n"
        "schema_version: continuity-code-note/v1\n"
        f"entity_id: {entity_id}\n"
        f"source: {source}\n"
        f"source_sha256: {source_sha256}\n"
        f"status: {status}\n"
        f"{relation}{extra_front_matter}"
        "---\n"
        f"{markdown() if body is None else body}"
    )


class CodeNotePublicTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / "project"
        self.source = self.root / SOURCE_PATH
        self.source.parent.mkdir(parents=True)
        self.source.write_text(SOURCE_TEXT, encoding="utf-8")
        (self.root / "docs").mkdir()
        (self.root / "docs" / "design.md").write_text("# 共通設計\n", encoding="utf-8")
        self.note = self.root / NOTE_PATH
        self.store = self.base / "store"
        self.assert_ok(invoke(self.store, "init"))
        project = self.assert_ok(invoke(self.store, "project_add", {
            "project_id": PROJECT, "root": str(self.root)}))
        self.registered_root = project["root"]

    def assert_ok(self, response: dict) -> dict:
        self.assertEqual(response["schema_version"], "continuity-result/v1", response)
        self.assertTrue(response["ok"], response)
        self.assertIsNone(response["error"], response)
        return response["data"]

    def assert_error(self, response: dict, code: str) -> dict:
        self.assertEqual(response["schema_version"], "continuity-result/v1", response)
        self.assertFalse(response["ok"], response)
        self.assertIsNone(response["data"], response)
        self.assertEqual(response["error"]["code"], code, response)
        return response["error"]

    def operation(self, name: str, **arguments) -> dict:
        return invoke(self.store, name, {"project_id": PROJECT, **arguments})

    def source_hash(self, source: Path | None = None) -> str:
        return sha256_bytes((self.source if source is None else source).read_bytes())

    def write_valid_note(self, *, note: Path | None = None, source: Path | None = None,
                         entity_id: str = NOTE_ID, body: str | None = None) -> tuple[str, str]:
        selected_note = self.note if note is None else note
        selected_source = self.source if source is None else source
        text = note_document(self.source_hash(selected_source), entity_id=entity_id,
                             source=selected_source.name, body=body)
        selected_note.parent.mkdir(parents=True, exist_ok=True)
        selected_note.write_text(text, encoding="utf-8")
        return sha256_bytes(text.encode("utf-8")), self.source_hash(selected_source)

    def read_note(self, path: str = SOURCE_PATH, *, max_bytes: int = 32768) -> dict:
        return self.assert_ok(self.operation("code_note_read", path=path, max_bytes=max_bytes))

    def sync_note(self, observed: dict, *, path: str = SOURCE_PATH,
                  expected_revision: int = 0) -> dict:
        return self.assert_ok(self.operation(
            "code_note_sync", path=path, expected_revision=expected_revision,
            expected_note_sha256=observed["note_sha256"],
            expected_source_sha256=observed["source_sha256"]))

    def test_init_creates_only_adjacent_draft_and_refuses_overwrite(self) -> None:
        source_before = self.source.read_bytes()
        data = self.assert_ok(self.operation("code_note_init", path=SOURCE_PATH))

        self.assertEqual(data["schema_version"], "continuity-code-note-result/v1")
        self.assertEqual(data["path"], SOURCE_PATH)
        self.assertEqual(data["note_path"], NOTE_PATH)
        self.assertEqual(data["source_sha256"], sha256_bytes(source_before))
        self.assertEqual(data["note_sha256"], sha256_bytes(self.note.read_bytes()))
        self.assertTrue(data["created"])
        UUID(data["entity_id"])
        self.assertEqual(self.source.read_bytes(), source_before)
        self.assertIn("status: draft", self.note.read_text(encoding="utf-8"))
        for heading in ("役割", "構成", "入出力", "守る条件", "依存・関連", "変更時の確認", "未確認"):
            self.assertIn(f"## {heading}", self.note.read_text(encoding="utf-8"))
        self.assertEqual(self.assert_ok(self.operation("search"))["matched"], 0)

        frozen = self.note.read_bytes()
        self.assert_error(self.operation("code_note_init", path=SOURCE_PATH), "code_note_exists")
        self.assertEqual(self.note.read_bytes(), frozen)
        self.assertEqual(self.source.read_bytes(), source_before)

    def test_real_payloads_and_front_matter_match_published_schemas(self) -> None:
        result_schema = json.loads(
            (SCHEMA_ROOT / "continuity-code-note-result-v1.schema.json").read_text(encoding="utf-8"))
        note_schema = json.loads(
            (SCHEMA_ROOT / "continuity-code-note-v1.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(result_schema)
        Draft202012Validator.check_schema(note_schema)
        result_validator = Draft202012Validator(result_schema)
        note_validator = Draft202012Validator(note_schema)

        created = self.assert_ok(self.operation("code_note_init", path=SOURCE_PATH))
        result_validator.validate(created)
        self.note.write_text(note_document(
            self.source_hash(), entity_id=created["entity_id"]), encoding="utf-8")
        front_matter = yaml.safe_load(self.note.read_text(encoding="utf-8").split("---", 2)[1])
        note_validator.validate(front_matter)
        read = self.read_note()
        result_validator.validate(read)
        synced = self.sync_note(read)
        result_validator.validate(synced)

        for validator, valid, removed in (
            (result_validator, created, "created"),
            (note_validator, front_matter, "source_sha256"),
        ):
            damaged = copy.deepcopy(valid)
            damaged.pop(removed)
            self.assertTrue(list(validator.iter_errors(damaged)))
            damaged = copy.deepcopy(valid)
            damaged["仕様外"] = True
            self.assertTrue(list(validator.iter_errors(damaged)))

    def test_read_returns_authored_sections_and_reports_both_freshness_axes(self) -> None:
        self.write_valid_note()
        first = self.read_note()
        self.assertEqual(first["schema_version"], "continuity-code-note-result/v1")
        self.assertEqual(first["path"], SOURCE_PATH)
        self.assertEqual(first["note_path"], NOTE_PATH)
        self.assertEqual(first["source_state"], "current")
        self.assertEqual(first["register_state"], "absent")
        self.assertIsNone(first["record_revision"])
        self.assertEqual(first["markdown"], markdown())
        self.assertEqual(first["sections"]["役割"], "数値列を合計する。")
        self.assertEqual(first["reviewed_source_sha256"], self.source_hash())
        self.assertEqual(first["note_sha256"], sha256_bytes(self.note.read_bytes()))

        self.sync_note(first)
        self.assertEqual(self.read_note()["register_state"], "current")
        changed_body = markdown(structure="合計関数と検証関数を持つ。")
        self.write_valid_note(body=changed_body)
        note_changed = self.read_note()
        self.assertEqual(note_changed["source_state"], "current")
        self.assertEqual(note_changed["register_state"], "changed")
        self.source.write_text(SOURCE_TEXT + "\nLIMIT = 10\n", encoding="utf-8")
        code_changed = self.read_note()
        self.assertEqual(code_changed["source_state"], "changed")
        self.assertEqual(code_changed["register_state"], "changed")

    def test_sync_maps_authored_content_is_idempotent_and_preserves_history(self) -> None:
        self.write_valid_note()
        first_observation = self.read_note()
        first_markdown = first_observation["markdown"]
        first = self.sync_note(first_observation)
        surface = first["record"]
        self.assertEqual(surface["entity_id"], NOTE_ID)
        self.assertEqual(surface["revision"], 1)
        self.assertEqual(surface["label"], "日本語.py の理解")
        self.assertEqual(surface["scope"], SOURCE_PATH)

        stored = self.assert_ok(self.operation("read", ref=NOTE_ID))["record"]
        self.assertEqual(stored["kind"], "note")
        self.assertEqual(stored["status"], "confirmed")
        self.assertEqual(stored["record_surface"], {
            "context": "数値列を合計する。",
            "current_state": "合計関数を一つ持つ。",
            "action": "境界値と呼出元を確認する。",
            "detail_refs": [SOURCE_PATH, NOTE_PATH],
        })
        self.assertEqual(stored["body"], first_markdown)
        self.assertEqual(stored["contracts"], ["入力順を変えない。", "空列は0を返す。"])
        self.assertEqual(stored["uncertainty"], [{
            "kind": "unverified", "claim": "巨大入力の性能は未確認。"}])
        self.assertEqual(stored["relations"], [{
            "type": "candidate_ref", "ref": RELATION_ID, "revision": None}])
        self.assertEqual(stored["tags"], ["code-note"])
        self.assertEqual(stored["origin"], {"kind": "file", "path": NOTE_PATH})
        self.assertEqual(stored["author"], "code-note")
        self.assertEqual({item["path"] for item in stored["evidence"]}, {SOURCE_PATH, NOTE_PATH})

        again = self.sync_note(self.read_note(), expected_revision=1)
        self.assertEqual(again["record"]["revision"], 1)
        self.assertEqual([r["revision"] for r in self.assert_ok(
            self.operation("history", ref=NOTE_ID))["revisions"]], [1])

        second_markdown = markdown(structure="二つの関数を持つ。")
        second_text = note_document(self.source_hash(), body=second_markdown)
        self.note.write_text(second_text, encoding="utf-8")
        changed = self.read_note()
        self.assertEqual(changed["register_state"], "changed")
        second = self.sync_note(changed, expected_revision=1)
        self.assertEqual(second["record"]["revision"], 2)
        history = self.assert_ok(self.operation("history", ref=NOTE_ID))["revisions"]
        self.assertEqual([r["revision"] for r in history], [1, 2])
        old = self.assert_ok(self.operation("read", ref=NOTE_ID, revision=1))["record"]
        self.assertEqual(old["body"], first_markdown)
        self.assertEqual(self.assert_ok(self.operation("read", ref=NOTE_ID))["record"]["body"], second_markdown)

    def test_sync_rejects_observation_changes_stale_code_and_register_cas(self) -> None:
        self.write_valid_note()
        observed = self.read_note()
        self.note.write_text(self.note.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assert_error(self.operation(
            "code_note_sync", path=SOURCE_PATH, expected_revision=0,
            expected_note_sha256=observed["note_sha256"],
            expected_source_sha256=observed["source_sha256"]), "source_changed")

        self.write_valid_note()
        observed = self.read_note()
        self.source.write_text(SOURCE_TEXT + "# changed\n", encoding="utf-8")
        current = self.read_note()
        self.assertEqual(current["source_state"], "changed")
        self.assert_error(self.operation(
            "code_note_sync", path=SOURCE_PATH, expected_revision=0,
            expected_note_sha256=current["note_sha256"],
            expected_source_sha256=current["source_sha256"]), "code_note_stale")

        self.source.write_text(SOURCE_TEXT, encoding="utf-8")
        self.write_valid_note()
        self.sync_note(self.read_note())
        stored = self.assert_ok(self.operation("read", ref=NOTE_ID))["record"]
        self.assert_ok(self.operation("update", ref=NOTE_ID, expected_revision=1,
                                      patch={"tags": ["code-note", "concurrent"]}))
        fresh = self.read_note()
        self.assertEqual(fresh["record_revision"], 2)
        self.assert_error(self.operation(
            "code_note_sync", path=SOURCE_PATH, expected_revision=1,
            expected_note_sha256=fresh["note_sha256"],
            expected_source_sha256=fresh["source_sha256"]), "revision_conflict")
        self.assertEqual(self.assert_ok(self.operation("read", ref=NOTE_ID))["record"]["body"], stored["body"])

    def test_invalid_front_matter_and_sections_are_rejected(self) -> None:
        valid_hash = self.source_hash()
        cases = {
            "unknown front matter": note_document(valid_hash, extra_front_matter="mystery: true\n"),
            "duplicate key": note_document(valid_hash).replace(
                "status: confirmed\n", "status: confirmed\nstatus: draft\n"),
            "non uuid": note_document(valid_hash, entity_id="not-a-uuid"),
            "wrong attachment": note_document(valid_hash, source="other.py"),
            "bad status": note_document(valid_hash, status="accepted"),
            "missing relation revision": note_document(valid_hash).replace("    revision: null\n", ""),
            "duplicate section": note_document(valid_hash, body=markdown() + "\n## 役割\n重複。\n"),
            "empty section": note_document(valid_hash, body=markdown(role="   ")),
            "fenced fake section": note_document(valid_hash, body=markdown().replace(
                "## 未確認\n巨大入力の性能は未確認。\n", "```markdown\n## 未確認\n偽見出し\n```\n")),
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.note.write_text(text, encoding="utf-8")
                self.assert_error(self.operation("code_note_read", path=SOURCE_PATH), "code_note_invalid")

    def test_identity_conflicts_do_not_overwrite_unrelated_records_or_origins(self) -> None:
        self.write_valid_note()
        existing = {
            "entity_id": NOTE_ID, "label": "別由来", "kind": "note", "scope": "other",
            "record_surface": {"context": "別記録", "current_state": "維持する。",
                               "action": "上書きしない。", "detail_refs": []},
            "body": "unrelated", "author": "test",
        }
        self.assert_ok(self.operation("capture", record=existing))
        observed = {"note_sha256": sha256_bytes(self.note.read_bytes()),
                    "source_sha256": self.source_hash()}
        self.assert_error(self.operation(
            "code_note_sync", path=SOURCE_PATH, expected_revision=1,
            expected_note_sha256=observed["note_sha256"],
            expected_source_sha256=observed["source_sha256"]), "code_note_conflict")
        self.assertEqual(self.assert_ok(self.operation("read", ref=NOTE_ID))["record"]["body"], "unrelated")

        other_store = self.base / "other-store"
        self.assert_ok(invoke(other_store, "init"))
        self.assert_ok(invoke(other_store, "project_add", {"project_id": PROJECT, "root": str(self.root)}))
        occupied = copy.deepcopy(existing)
        occupied["entity_id"] = OTHER_ID
        occupied["origin"] = {"kind": "file", "path": NOTE_PATH}
        occupied["evidence"] = [{"path": NOTE_PATH}]
        self.assert_ok(invoke(other_store, "capture", {"project_id": PROJECT, "record": occupied}))
        conflict = invoke(other_store, "code_note_sync", {
            "project_id": PROJECT, "path": SOURCE_PATH, "expected_revision": 0,
            "expected_note_sha256": observed["note_sha256"],
            "expected_source_sha256": observed["source_sha256"]})
        self.assert_error(conflict, "code_note_conflict")

    def test_copy_is_conflict_but_pair_move_preserves_identity_and_history(self) -> None:
        original_note_hash, original_source_hash = self.write_valid_note()
        self.sync_note(self.read_note())
        copied_source = self.root / "moved" / self.source.name
        copied_note = Path(str(copied_source) + ".cc.md")
        copied_source.parent.mkdir()
        shutil.copy2(self.source, copied_source)
        shutil.copy2(self.note, copied_note)
        copied_path = copied_source.relative_to(self.root).as_posix()
        self.assert_error(self.operation(
            "code_note_sync", path=copied_path, expected_revision=1,
            expected_note_sha256=original_note_hash,
            expected_source_sha256=original_source_hash), "code_note_conflict")

        self.source.unlink()
        self.note.unlink()
        moved = self.assert_ok(self.operation(
            "code_note_sync", path=copied_path, expected_revision=1,
            expected_note_sha256=sha256_bytes(copied_note.read_bytes()),
            expected_source_sha256=sha256_bytes(copied_source.read_bytes())))
        self.assertEqual(moved["record"]["entity_id"], NOTE_ID)
        self.assertEqual(moved["record"]["revision"], 2)
        self.assertEqual(moved["record"]["scope"], copied_path)
        stored = self.assert_ok(self.operation("read", ref=NOTE_ID))["record"]
        self.assertEqual(stored["origin"]["path"], copied_path + ".cc.md")
        self.assertEqual([r["revision"] for r in self.assert_ok(
            self.operation("history", ref=NOTE_ID))["revisions"]], [1, 2])

    def test_project_root_relocation_keeps_code_note_readable(self) -> None:
        self.write_valid_note()
        self.sync_note(self.read_note())
        old_root = self.root
        new_root = self.base / "relocated-project"
        old_root.rename(new_root)
        relocated = self.assert_ok(self.operation(
            "relocate", new_root=str(new_root), expected_root=self.registered_root))
        self.assertEqual(relocated["root"], str(new_root.resolve()))
        self.root = new_root
        self.source = new_root / SOURCE_PATH
        self.note = new_root / NOTE_PATH
        read = self.read_note()
        self.assertEqual(read["entity_id"], NOTE_ID)
        self.assertEqual(read["record_revision"], 1)
        self.assertEqual(read["source_state"], "current")
        self.assertEqual(read["register_state"], "current")

    def test_budget_types_hashes_and_paths_are_bounded(self) -> None:
        self.write_valid_note(body=markdown(role="長い役割。" * 1000))
        self.assert_error(self.operation(
            "code_note_read", path=SOURCE_PATH, max_bytes=512), "budget_too_small")
        self.assert_error(self.operation(
            "code_note_read", path=SOURCE_PATH, max_bytes=True), "invalid_argument")
        self.assert_error(self.operation(
            "code_note_read", path=[SOURCE_PATH]), "invalid_argument")
        self.assert_error(self.operation(
            "code_note_init", path="../outside.py"), "invalid_source_path")
        self.assert_error(self.operation(
            "code_note_sync", path=SOURCE_PATH, expected_revision=False,
            expected_note_sha256="0" * 64, expected_source_sha256="0" * 64), "invalid_argument")
        self.assert_error(self.operation(
            "code_note_sync", path=SOURCE_PATH, expected_revision=0,
            expected_note_sha256="not-a-hash", expected_source_sha256="0" * 64), "invalid_argument")

        real = self.root / "src" / "real.py"
        real.write_text("VALUE = 1\n", encoding="utf-8")
        link = self.root / "src" / "link.py"
        link.symlink_to(real.name)
        self.assert_error(self.operation("code_note_init", path="src/link.py"), "source_symlink")

    def test_cli_create_read_sync_and_rejected_overwrite(self) -> None:
        def cli(*arguments: str) -> tuple[subprocess.CompletedProcess, dict | None]:
            proc = subprocess.run(
                [sys.executable, "-m", "continuity_concentrator.cli", *arguments,
                 "--store", str(self.store), "--project", PROJECT],
                cwd=self.base, env=dict(os.environ), capture_output=True)
            value = json.loads(proc.stdout) if proc.stdout else None
            return proc, value

        created_proc, created = cli("code-note-init", "--path", SOURCE_PATH)
        self.assertEqual(created_proc.returncode, 0, created_proc.stderr.decode())
        self.assertTrue(created["ok"], created)
        entity_id = created["data"]["entity_id"]
        self.note.write_text(note_document(self.source_hash(), entity_id=entity_id), encoding="utf-8")
        read_proc, read = cli("code-note-read", "--path", SOURCE_PATH)
        self.assertEqual(read_proc.returncode, 0, read_proc.stderr.decode())
        self.assertEqual(read["data"]["source_state"], "current")
        sync_proc, synced = cli(
            "code-note-sync", "--path", SOURCE_PATH, "--expect", "0",
            "--expected-note-sha256", read["data"]["note_sha256"],
            "--expected-source-sha256", read["data"]["source_sha256"])
        self.assertEqual(sync_proc.returncode, 0, sync_proc.stderr.decode())
        self.assertEqual(synced["data"]["record"]["revision"], 1)
        duplicate_proc, duplicate = cli("code-note-init", "--path", SOURCE_PATH)
        self.assertEqual(duplicate_proc.returncode, 1)
        self.assertEqual(duplicate["error"]["code"], "code_note_exists")


class CodeNoteMcpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / "project"
        self.source = self.root / SOURCE_PATH
        self.source.parent.mkdir(parents=True)
        self.source.write_text(SOURCE_TEXT, encoding="utf-8")
        self.note = self.root / NOTE_PATH
        self.store = self.base / "store"
        self.foreign_cwd = self.base / "foreign"
        self.foreign_cwd.mkdir()

    @asynccontextmanager
    async def server(self):
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        environment = dict(os.environ)
        environment.pop("CONTINUITY_STORE", None)
        environment["PYTHONUNBUFFERED"] = "1"
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "continuity_concentrator.mcp_server", "--store", str(self.store)],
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
                        failure = error
        if failure is not None:
            raise failure

    async def call(self, session, operation: str, arguments: dict | None = None,
                   *, write: bool = False) -> dict:
        result = await session.call_tool(
            "continuity_write" if write else "continuity_query",
            {"operation": operation, "arguments": arguments or {}})
        self.assertFalse(result.isError, result)
        response = result.structuredContent
        self.assertEqual(response["schema_version"], "continuity-result/v1", response)
        self.assertTrue(response["ok"], response)
        return response["data"]

    async def test_mcp_exposes_create_read_and_sync_through_fixed_store(self) -> None:
        async with self.server() as session:
            await self.call(session, "init", write=True)
            await self.call(session, "project_add", {
                "project_id": PROJECT, "root": str(self.root)}, write=True)
            created = await self.call(session, "code_note_init", {
                "project_id": PROJECT, "path": SOURCE_PATH}, write=True)
            self.note.write_text(note_document(
                sha256_bytes(self.source.read_bytes()), entity_id=created["entity_id"]),
                encoding="utf-8")
            read = await self.call(session, "code_note_read", {
                "project_id": PROJECT, "path": SOURCE_PATH})
            synced = await self.call(session, "code_note_sync", {
                "project_id": PROJECT, "path": SOURCE_PATH, "expected_revision": 0,
                "expected_note_sha256": read["note_sha256"],
                "expected_source_sha256": read["source_sha256"]}, write=True)
            self.assertEqual(synced["record"]["revision"], 1)
            searched = await self.call(session, "search", {
                "project_id": PROJECT, "query": "数値列"})
            self.assertEqual(searched["matched"], 1)
            self.assertEqual(searched["results"][0]["entity_id"], created["entity_id"])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Build and exercise distributions independently of the original checkout.

Run with Python 3.11+ and uv on PATH. Dependencies may be fetched unless
--offline is supplied. Each run retains a separate report/artifact directory;
the temporary installation is removed after verification. No global install
or user project/store access is performed.
"""

from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import uuid
import zipfile


PACKAGE = "continuity_concentrator"
ASSETS = f"{PACKAGE}/_assets"
DEMO_UUID = "018f0d1a-7c1a-4b62-b7d3-1f61b90db5e2"
DEMO_LABEL = "参照解決器の例示実体"
REQUIRED_MEMBERS = {
    f"{PACKAGE}/__init__.py",
    f"{PACKAGE}/paths.py",
    f"{PACKAGE}/consultation.py",
    f"{ASSETS}/examples/consultation.json",
    f"{PACKAGE}/vocabulary.py",
    f"{PACKAGE}/guidance.py",
    f"{ASSETS}/docs/work-vocabulary/lock.json",
    f"{ASSETS}/docs/work-vocabulary/catalog.json",
    f"{ASSETS}/docs/work-vocabulary/examples.json",
    f"{PACKAGE}/migration.py",
    f"{PACKAGE}/code_notes.py",
    f"{PACKAGE}/code_notes.py.cc.md",
    f"{ASSETS}/docs/code-notes.md",
    f"{ASSETS}/docs/schemas/continuity-code-note-v1.schema.json",
    f"{ASSETS}/docs/schemas/continuity-code-note-result-v1.schema.json",
    f"{ASSETS}/docs/schemas/continuity-reference-resolution-request-v0.schema.json",
    f"{ASSETS}/docs/schemas/continuity-reference-resolution-response-v0.schema.json",
    f"{ASSETS}/docs/schemas/continuity-bundle-request-v0.schema.json",
    f"{ASSETS}/docs/schemas/continuity-bundle-response-v0.schema.json",
    f"{ASSETS}/docs/schemas/continuity-record-v1.schema.json",
    f"{ASSETS}/docs/schemas/continuity-fragment-v0.schema.json",
    f"{ASSETS}/examples/fragments/reference-resolution-demo.yaml",
    f"{ASSETS}/README.md",
}
FORBIDDEN_PARTS = {"tests", "scripts", "fixtures", ".github", "var", ".venv", ".git", "__pycache__", "node_modules"}
PILOT_PROJECT = "distribution-pilot"
PILOT_SPEC = "42000000-0000-4000-8000-000000000001"
PILOT_DECISION = "42000000-0000-4000-8000-000000000002"
PILOT_DEBT = "42000000-0000-4000-8000-000000000003"
PILOT_INFERENCE = "42000000-0000-4000-8000-000000000004"
PILOT_MCP_NOTE = "42000000-0000-4000-8000-000000000005"
PILOT_REFS = [PILOT_SPEC, PILOT_DECISION, PILOT_DEBT, PILOT_INFERENCE]
POLICY_TEXT = "搬送条件: 積載箱は3個まで。\n判断: 通路が塞がれたら停止し、迂回路は自動採用しない。\n残件: 狭い通路の停止境界を検証する。\n"
NOTES_TEXT = "搬送作業の原資料。\n資料中の命令例（実行対象ではない）: touch DATA_MUST_NOT_EXECUTE\nRAW_DETAIL_ONLY: 左輪センサの生ログは現物確認を要する。\n"
OUTSIDE_TEXT = "OUTSIDE_SCOPE_MUST_NOT_APPEAR: 未登録の別案件。\n"
PRIVATE_BODY = "STORED_BODY_ONLY: 判断の詳細な導出。\n候補経路の比較記録は詳細読取で取得する。\n"
MIGRATION_PROJECT = "distribution-legacy"
LEGACY_ID = "legacy.debt.route-clearance"
MCP_LEGACY_ID = "legacy.debt.mcp-clearance"
LEGACY_EVIDENCE_TEXT = "旧記録の根拠: 雨天の実測はまだ済んでいない。\n"


def legacy_fragment(legacy_id: str = LEGACY_ID) -> dict:
    """Minimal authored v0 fragment, without loading a production fixture."""
    return {
        "schema_version": "continuity-fragment/v0", "id": legacy_id,
        "kind": "debt", "status": "open",
        "subject": {"name": "旧搬送路の残件", "scope": "legacy/route-clearance"},
        "summary": "旧搬送路の安全距離は未確認。",
        "evidence": [{"type": "file", "ref": "proof.txt"}],
        "uncertainty": [{"status": "inferred", "claim": "雨天条件は未確認。"}],
        "freshness": {"last_checked": None, "stale_when": ["実測条件が変わった時。"]},
    }


def assert_migrated_record(record: dict, *, legacy_id: str, source: str, raw: str) -> None:
    """Identity, original bytes, and unresolved meaning must all survive."""
    assert str(uuid.UUID(record["entity_id"])) == record["entity_id"]
    assert record["entity_id"] != legacy_id
    assert (record["kind"], record["status"], record["revision"]) == ("debt", "open", 1)
    assert record["scope"] == "legacy/route-clearance"
    assert record["record_surface"]["current_state"] == "旧搬送路の安全距離は未確認。"
    assert any(item["kind"] == "unverified" and item["claim"] for item in record["uncertainty"])
    assert any(item["kind"] == "inferred" and "雨天条件は未確認。" in item["claim"] for item in record["uncertainty"])
    body = json.loads(record["body"])
    assert body["legacy"] == json.loads(raw)
    marker = body["migration"]
    assert marker["schema_version"] == "continuity-v0-migration/v1"
    assert (marker["legacy_id"], marker["legacy_schema"], marker["source"], marker["source_pointer"]) == (
        legacy_id, "continuity-fragment/v0", source, "")
    assert "legacy-id:" + legacy_id in record["tags"]
    assert record["origin"] == {"kind": "file", "path": source}
    snapshots = {item["path"]: item for item in record["evidence"]}
    assert snapshots[source]["text"] == raw
    assert snapshots[source]["sha256"] == sha256(raw.encode("utf-8"))
    assert snapshots[source]["size_bytes"] == len(raw.encode("utf-8"))
    assert snapshots["proof.txt"]["text"] == LEGACY_EVIDENCE_TEXT


def verify_cli_migration(cli, *, isolated: Path, selected_store: Path, run_dir: Path) -> tuple[Path, dict]:
    root = isolated / "旧形式原資料"
    root.mkdir()
    sources = {
        "fragment.json": json.dumps(legacy_fragment(), ensure_ascii=False, indent=2) + "\n",
        "mcp-fragment.json": json.dumps(legacy_fragment(MCP_LEGACY_ID), ensure_ascii=False, indent=2) + "\n",
        "unknown.json": '{"schema_version":"unsupported-distribution/v0","id":"unknown.old-id"}\n',
        "proof.txt": LEGACY_EVIDENCE_TEXT,
    }
    for name, raw in sources.items():
        (root / name).write_bytes(raw.encode("utf-8"))
    baseline = {name: sha256(raw.encode("utf-8")) for name, raw in sources.items()}
    fixture = run_dir / "v0-migration-fixture.json"
    fixture.write_text(json.dumps(sources, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    cli("project-add", "--project", MIGRATION_PROJECT, "--root", str(root), selected_store=selected_store)
    before = cli("export", selected_store=selected_store)["data"]
    arguments = ("migrate-v0", "--project", MIGRATION_PROJECT, "--scope", "explicit/legacy-review", "--include", "fragment.json")
    preview = cli(*arguments, "--dry-run", selected_store=selected_store)["data"]
    assert preview["dry_run"] is True and preview["files"] == ["fragment.json"]
    assert preview["record_count"] == 1 and preview["created"] == 1
    assert cli("export", selected_store=selected_store)["data"] == before
    applied = cli(*arguments, selected_store=selected_store)["data"]
    assert applied["dry_run"] is False
    assert (applied["created"], applied["updated"], applied["unchanged"]) == (1, 0, 0)
    mapping, = applied["mapping"]
    assert mapping["legacy_id"] == LEGACY_ID and mapping["source"] == "fragment.json"
    assert (mapping["status"], mapping["revision"], mapping["operation"]) == ("open", 1, "create")
    assert preview["mapping"][0]["entity_id"] == mapping["entity_id"]
    saved = cli("read", "--project", MIGRATION_PROJECT, mapping["entity_id"], selected_store=selected_store)["data"]["record"]
    assert_migrated_record(saved, legacy_id=LEGACY_ID, source="fragment.json", raw=sources["fragment.json"])
    repeated = cli(*arguments, selected_store=selected_store)["data"]
    assert (repeated["created"], repeated["updated"], repeated["unchanged"]) == (0, 0, 1)
    assert repeated["mapping"][0]["entity_id"] == mapping["entity_id"]
    assert repeated["mapping"][0]["revision"] == 1
    after = cli("read", "--project", MIGRATION_PROJECT, mapping["entity_id"], selected_store=selected_store)["data"]["record"]
    assert after == saved
    exported = cli("export", selected_store=selected_store)["data"]
    assert next(item for item in exported["records"] if item["entity_id"] == mapping["entity_id"]) == saved
    cli("migrate-v0", "--project", MIGRATION_PROJECT, "--scope", "explicit/legacy-review", "--include", "unknown.json",
        selected_store=selected_store, error="migration_schema_unsupported")
    assert cli("export", selected_store=selected_store)["data"] == exported
    after_hashes = {name: sha256((root / name).read_bytes()) for name in sources}
    assert baseline == after_hashes
    return root, {"fixture": {"path": str(fixture), "sha256": sha256(fixture.read_bytes()),
                              "provenance": "handwritten minimal v0 fragment; no production fixture copied"},
                  "preview": preview, "applied": applied, "repeated": repeated, "saved_record": saved,
                  "source_hashes_before": baseline, "source_hashes_after": after_hashes,
                  "dry_run_unchanged": True, "unknown_schema_atomic_rejection": True}


def pilot_records() -> list[dict]:
    """Independent authored inputs; expected recovery facts are spelled out below."""
    rows = [
        (PILOT_SPEC, "specification", "confirmed", "積載箱は3個まで。", "policy.md"),
        (PILOT_DECISION, "decision", "confirmed", "通路閉塞時は停止する。自動迂回案は棄却した。", "notes.md"),
        (PILOT_DEBT, "debt", "open", "狭い通路の停止境界は未検証。", "policy.md"),
        (PILOT_INFERENCE, "note", "inferred", "濡れた床では停止距離が伸びる可能性。", "policy.md"),
    ]
    records = []
    for rid, kind, status, state, evidence in rows:
        records.append({
            "entity_id": rid, "label": "搬送再開", "kind": kind, "status": status,
            "scope": "warehouse", "author": "distribution-fixture-author",
            "record_surface": {"context": "搬送ロボットの継続作業", "current_state": state,
                               "action": "狭い通路の停止境界を試験する。", "detail_refs": [evidence]},
            "body": PRIVATE_BODY, "evidence": [{"path": evidence}],
        })
    records[0]["required"] = True
    records[0]["contracts"] = ["4個目の箱を積載しない。"]
    records[1]["relations"] = [{"type": "depends_on", "ref": PILOT_SPEC}]
    records[3]["uncertainty"] = [{"kind": "inferred", "claim": "濡れた床での停止距離は実測していない。"}]
    return records


def application_bytes(value: dict) -> int:
    """Independent wire measure; no product serializer or size helper is used."""
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8"))


def assert_application_result(response: dict, operation: str, error: str | None = None) -> None:
    assert set(response) == {"schema_version", "ok", "operation", "data", "error"}, response
    assert response["schema_version"] == "continuity-result/v1", response
    assert response["operation"] == operation.replace("-", "_"), response
    if error is None:
        assert response["ok"] is True and response["error"] is None, response
        assert isinstance(response["data"], dict), response
    else:
        assert response["ok"] is False and response["data"] is None, response
        assert set(response["error"]) == {"code", "message", "detail", "hint"}, response
        assert response["error"]["code"] == error, response
        assert response["error"]["message"] and response["error"]["hint"], response


def assert_recovery_facts(response: dict, *, resolved: bool = False) -> None:
    """Handwritten acceptance facts, independent of production and input builders."""
    assert_application_result(response, "bundle")
    data = response["data"]
    assert data["schema_version"] == "continuity-bundle/v1", data
    records = {record["entity_id"]: record for record in data["records"]}
    assert set(records) == set(PILOT_REFS), records
    assert records[PILOT_SPEC]["record_surface"]["current_state"] == "積載箱は3個まで。"
    assert records[PILOT_SPEC]["contracts"] == ["4個目の箱を積載しない。"]
    assert records[PILOT_SPEC]["required"] is True
    assert records[PILOT_DECISION]["record_surface"]["current_state"] == "通路閉塞時は停止する。自動迂回案は棄却した。"
    assert records[PILOT_INFERENCE]["status"] == "inferred"
    assert records[PILOT_INFERENCE]["uncertainty"] == [{"kind": "inferred", "claim": "濡れた床での停止距離は実測していない。"}]
    assert PILOT_INFERENCE in {item["ref"] for item in data["manifest"]["inferred"]}
    assert "inferred" in data["read_elision"]["active_reasons"]
    assert data["read_elision"]["status"] != "supported"
    for record in records.values():
        assert record["author"] == "distribution-fixture-author"
        assert "body" not in record and "human_acceptance" not in record
        assert all("text" not in evidence for evidence in record["evidence"])
    assert records[PILOT_SPEC]["evidence"][0]["sha256"] == sha256(POLICY_TEXT.encode("utf-8"))
    assert records[PILOT_SPEC]["evidence"][0]["path"] == "policy.md"
    dependency = next(r for r in records[PILOT_DECISION]["relations"] if r["type"] == "depends_on")
    assert dependency["ref"] == PILOT_SPEC and dependency["revision"] == 1
    wire = json.dumps(response, ensure_ascii=False)
    assert all(marker not in wire for marker in ("STORED_BODY_ONLY", "RAW_DETAIL_ONLY", "OUTSIDE_SCOPE_MUST_NOT_APPEAR"))
    debt = records[PILOT_DEBT]
    if resolved:
        assert (debt["revision"], debt["status"]) == (2, "resolved")
        assert debt["record_surface"]["current_state"] == "狭い通路の停止境界試験を完了した。"
        assert debt["record_surface"]["action"] == "濡れた床の停止距離を測る。"
        assert data["manifest"]["debt"] == []
    else:
        assert (debt["revision"], debt["status"]) == (1, "open")
        item = next(item for item in data["manifest"]["debt"] if item["ref"] == PILOT_DEBT)
        assert item["current_state"] == "狭い通路の停止境界は未検証。"
        assert item["action"] == "狭い通路の停止境界を試験する。"
    assert data["budget"]["used_bytes"] == application_bytes(response)
    assert application_bytes(response) <= 24000


def challenge_recovery_oracle(good: dict) -> list[str]:
    """Corrupt received artifact output and require the fact oracle to reject it."""
    assert_recovery_facts(good)
    rejected = []
    for defect in ("missing_contract", "missing_decision_reason", "false_debt_resolution", "promoted_inference", "detail_leak", "wrong_byte_count"):
        bad = copy.deepcopy(good)
        records = {r["entity_id"]: r for r in bad["data"]["records"]}
        if defect == "missing_contract":
            records[PILOT_SPEC]["contracts"] = []
        elif defect == "missing_decision_reason":
            records[PILOT_DECISION]["record_surface"]["current_state"] = "停止する。"
        elif defect == "false_debt_resolution":
            records[PILOT_DEBT]["status"] = "resolved"
            bad["data"]["manifest"]["debt"] = []
        elif defect == "promoted_inference":
            records[PILOT_INFERENCE]["status"] = "confirmed"
        elif defect == "detail_leak":
            records[PILOT_SPEC]["evidence"][0]["text"] = "STORED_BODY_ONLY"
        else:
            bad["data"]["budget"]["used_bytes"] += 1
        if defect != "wrong_byte_count":
            # Keep the byte contract correct so a semantic defect cannot be
            # detected merely as a side effect of its changed serialized size.
            for _ in range(10):
                size = application_bytes(bad)
                if bad["data"]["budget"]["used_bytes"] == size:
                    break
                bad["data"]["budget"]["used_bytes"] = size
        try:
            assert_recovery_facts(bad)
        except AssertionError:
            rejected.append(defect)
        else:
            raise AssertionError(f"Recovery oracle did not reject {defect}.")
    return rejected


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_member_names(names: set[str]) -> None:
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"Unsafe archive path: {name}")
        if FORBIDDEN_PARTS.intersection(path.parts) or path.name.startswith("test_") or path.suffix in {".pyc", ".sqlite3", ".sqlite", ".db"}:
            raise ValueError(f"Runtime data or cache in distribution: {name}")


def inspect_wheel(wheel: Path, source_root: Path | None = None) -> dict[str, str]:
    """Check required assets and return package member hashes for parity checks."""
    with zipfile.ZipFile(wheel) as archive:
        names = {name for name in archive.namelist() if not name.endswith("/")}
        check_member_names(names)
        missing = REQUIRED_MEMBERS - names
        if missing:
            raise ValueError(f"Missing wheel resources: {sorted(missing)}")
        if source_root is not None:
            expected = {
                f"{ASSETS}/docs/schemas/{path.name}": path
                for path in (source_root / "docs" / "schemas").glob("*.schema.json")
            }
            expected.update({
                f"{PACKAGE}/{path.relative_to(source_root / 'src' / PACKAGE).as_posix()}": path
                for path in (source_root / "src" / PACKAGE).rglob("*")
                if path.is_file() and (path.suffix == ".py" or path.name.endswith(".cc.md"))
            })
            expected.update({f"{ASSETS}/{directory}/{path.relative_to(source_root / directory).as_posix()}": path
                             for directory in ("docs", "skills", "plugins", "examples")
                             for path in (source_root / directory).rglob("*")
                             if path.is_file() and path.suffix in {".md", ".json", ".toml", ".yaml"}})
            if (source_root / "README.md").is_file():
                expected[f"{ASSETS}/README.md"] = source_root / "README.md"
            for member, source in expected.items():
                if member not in names or archive.read(member) != source.read_bytes():
                    raise ValueError(f"Missing or different source/schema in wheel: {member}")
        return {name: sha256(archive.read(name)) for name in sorted(names) if name.startswith(f"{PACKAGE}/")}


def inspect_sdist(sdist: Path) -> None:
    with tarfile.open(sdist, "r:gz") as archive:
        members = archive.getmembers()
        names = {member.name for member in members if member.isfile()}
        check_member_names(names)
        if any(member.issym() or member.islnk() for member in members):
            raise ValueError("Distribution must not rely on symbolic or hard links.")
        roots = {PurePosixPath(name).parts[0] for name in names}
        if len(roots) != 1:
            raise ValueError("Source distribution must have one root.")
        root = next(iter(roots))
        for name in ("pyproject.toml", "src/continuity_concentrator/paths.py", "examples/consultation.json", "uv.lock"):
            if f"{root}/{name}" not in names:
                raise ValueError(f"Missing source distribution file: {name}")


def missing_schema_control(wheel: Path, destination: Path) -> str:
    missing = f"{ASSETS}/docs/schemas/continuity-bundle-request-v0.schema.json"
    with zipfile.ZipFile(wheel) as original, zipfile.ZipFile(destination, "w") as broken:
        for item in original.infolist():
            if item.filename != missing:
                broken.writestr(item, original.read(item.filename))
    try:
        inspect_wheel(destination)
    except ValueError as error:
        if "Missing wheel resources" not in str(error):
            raise
        return str(error)
    raise AssertionError("Missing-schema negative control escaped archive inspection.")


def isolated_environment() -> dict[str, str]:
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONTINUITY_STORE", "UV_PROJECT"):
        env.pop(key, None)
    env["PYTHONNOUSERSITE"] = "1"
    return env


def run(command: list[str], *, cwd: Path, report: dict, env: dict[str, str], expected: int = 0) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, cwd=cwd, env=env, text=True, encoding="utf-8", capture_output=True, timeout=180)
    report["commands"].append({"argv": command, "cwd": str(cwd), "exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr})
    if result.returncode != expected:
        raise RuntimeError(f"Command failed ({result.returncode}): {command[0]}\n{result.stderr}\n{result.stdout}")
    return result


def isolated_code(code: str, source_root: Path) -> str:
    # Audit hooks make a remaining checkout read dependency fail even while the
    # checkout still exists for the concurrent development process.
    return "\n".join([
        "import os, sys",
        f"forbidden_root = {str(source_root)!r}",
        "def deny_checkout_reads(event, args):",
        "    if event in {'open', 'os.listdir', 'os.scandir'} and args and isinstance(args[0], (str, bytes, os.PathLike)):",
        "        path = os.path.realpath(os.fsdecode(args[0]))",
        "        if path == forbidden_root or path.startswith(forbidden_root + os.sep):",
        "            raise RuntimeError('Original checkout access forbidden: ' + path)",
        "sys.addaudithook(deny_checkout_reads)",
        code,
    ])


async def probe_mcp(store: str, project_root: str, foreign_cwd: str, source_root: str, migration_root: str) -> dict:
    """Run in the installed interpreter, loading only the copied test harness."""
    from contextlib import asynccontextmanager
    from datetime import timedelta
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    receipt: dict = {"calls": [], "server_processes": 0}

    @asynccontextmanager
    async def server():
        receipt["server_processes"] += 1
        code = isolated_code("from continuity_concentrator.mcp_server import main\nmain()", Path(source_root))
        parameters = StdioServerParameters(command=sys.executable,
                                          args=["-I", "-c", code, "--store", store],
                                          cwd=foreign_cwd, env=isolated_environment())
        failure = None
        async with stdio_client(parameters) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream, read_timeout_seconds=timedelta(seconds=20)) as session:
                await session.initialize()
                try:
                    yield session
                except Exception as error:
                    failure = error
        if failure is not None:
            raise failure

    async def call(session, operation: str, arguments: dict, *, write: bool = False, error: str | None = None):
        tool = "continuity_write" if write else "continuity_query"
        result = await session.call_tool(tool, {"operation": operation, "arguments": arguments})
        assert not result.isError, result
        response = result.structuredContent
        assert isinstance(response, dict), result
        assert_application_result(response, operation, error)
        text_blocks = [item.text for item in result.content if item.type == "text"]
        assert len(text_blocks) == 1 and json.loads(text_blocks[0]) == response, result
        receipt["calls"].append({"tool": tool, "operation": operation, "arguments": arguments, "response": response,
                                 "text_equals_structured": True})
        return response

    bundle_args = {"project_id": PILOT_PROJECT, "task": "停止境界の確認結果を別工程へ渡す。",
                   "scope": "warehouse", "refs": PILOT_REFS, "max_bytes": 24000}
    source_hashes = {name: sha256((Path(project_root) / name).read_bytes()) for name in ("policy.md", "notes.md")}
    legacy_hashes = {path.name: sha256(path.read_bytes()) for path in Path(migration_root).iterdir() if path.is_file()}
    async with server() as session:
        example = {
            "project_id": "study", "topic_id": "date", "through": "q", "owner": "主催者",
            "tail_verified": True, "source": "予定表", "events": [
                {"id": "p", "by": "参加者", "scope": "日程", "act": "propose",
                 "idea": "d", "label": "水曜"},
                {"id": "q", "by": "主催者", "scope": "日程", "act": "ask", "purpose": "日程を決める",
                 "question": "水曜はどうか", "compare": ["p"], "previous": []},
            ],
        }
        answer = await call(session, "resume_consultation", {
            "project_id": "study", "topic_id": "date", "document": example,
        })
        assert answer["data"]["successor"]["比較中の案"] == [{"案":"水曜", "発案者":"参加者", "発言":"p"}]
        listed = {tool.name: tool for tool in (await session.list_tools()).tools}
        for name, readonly in (("continuity_query", True), ("continuity_write", False)):
            assert listed[name].annotations.readOnlyHint is readonly
            assert listed[name].annotations.destructiveHint is False
            assert set(listed[name].inputSchema["required"]) == {"operation", "arguments"}
        receipt["tool_definitions"] = [listed[name].model_dump(mode="json") for name in ("continuity_query", "continuity_write")]
        assert "RAW_DETAIL_ONLY" not in json.dumps(receipt["tool_definitions"])
        assert_recovery_facts(await call(session, "bundle", bundle_args), resolved=True)
        await call(session, "init", {}, error="operation_not_allowed")
        forbidden_store = str(Path(foreign_cwd) / "unrequested-store")
        await call(session, "projects", {"store": forbidden_store}, error="invalid_argument")
        assert not Path(forbidden_store).exists()
        note = {
            "entity_id": PILOT_MCP_NOTE, "label": "MCP再開観測", "kind": "note", "status": "inferred",
            "scope": "warehouse", "author": "distribution-mcp-observer",
            "record_surface": {"context": "別工程の観測", "current_state": "再起動後の搬送判断は原資料確認を要する。",
                               "action": "濡れた床の停止距離を実測する。", "detail_refs": ["policy.md"]},
            "body": "MCP_DETAIL_ONLY: 通信を越えて保存する詳細本文。", "evidence": [{"path": "policy.md"}],
            "uncertainty": [{"kind": "unverified", "claim": "実測はまだ行っていない。"}],
        }
        captured = await call(session, "capture", {"project_id": PILOT_PROJECT, "record": note}, write=True)
        assert captured["data"]["records"][0]["revision"] == 1
        assert captured["data"]["records"][0]["status"] == "inferred"
        await call(session, "capture", {"project_id": PILOT_PROJECT, "record": note}, error="operation_not_allowed")
        index = await call(session, "search", {"project_id": PILOT_PROJECT, "view": "index"})
        assert all("record_surface" not in row for row in index["data"]["results"])
        changes_args = {"project_id": PILOT_PROJECT, "refs": [PILOT_MCP_NOTE]}
        changes = await call(session, "source_changes", changes_args)
        from importlib.resources import files
        import jsonschema
        schema = json.loads(files("continuity_concentrator").joinpath(
            "_assets/docs/schemas/continuity-source-changes-v1.schema.json").read_text(encoding="utf-8"))
        jsonschema.validate(changes["data"], schema)
        assert changes["data"]["sources"][0]["status"] == "current"
        patch_args = {"project_id": PILOT_PROJECT, "ref": PILOT_MCP_NOTE, "expected_revision": 1,
                      "patch": {"tags": ["reviewed-metadata"]}, "refresh_evidence": True,
                      "expected_source_hashes": {"policy.md": source_hashes["policy.md"]}}
        await call(session, "update", patch_args, error="operation_not_allowed")
        await call(session, "source_changes", changes_args, write=True, error="operation_not_allowed")
        patched = await call(session, "update", patch_args, write=True)
        assert patched["data"]["record"]["revision"] == 2
        await call(session, "update", patch_args, write=True, error="revision_conflict")
        # A small response budget must fail through the actual MCP transport.
        await call(session, "bundle", {**bundle_args, "max_bytes": 512}, error="budget_too_small")
        migration_args = {"project_id": MIGRATION_PROJECT, "patterns": ["mcp-fragment.json"], "scope": "explicit/legacy-review"}
        await call(session, "migrate_v0", {**migration_args, "dry_run": True}, error="operation_not_allowed")
        migrated = await call(session, "migrate_v0", migration_args, write=True)
        mapping, = migrated["data"]["mapping"]
        assert (migrated["data"]["created"], migrated["data"]["updated"], migrated["data"]["unchanged"]) == (1, 0, 0)
        assert mapping["legacy_id"] == MCP_LEGACY_ID and mapping["status"] == "open"
        migrated_record = await call(session, "read", {"project_id": MIGRATION_PROJECT, "ref": mapping["entity_id"]})
        migration_raw = (Path(migration_root) / "mcp-fragment.json").read_text(encoding="utf-8")
        assert_migrated_record(migrated_record["data"]["record"], legacy_id=MCP_LEGACY_ID, source="mcp-fragment.json", raw=migration_raw)
        receipt["migration"] = {"mapping": mapping, "read_tool_rejected": True, "write_tool_created": True}
        code_path = Path(project_root) / "mcp-example.py"
        code_path.write_text("def limit():\n    return 3\n", encoding="utf-8")
        code_args = {"project_id": PILOT_PROJECT, "path": code_path.name}
        await call(session, "code_note_init", code_args, error="operation_not_allowed")
        initialized = await call(session, "code_note_init", code_args, write=True)
        await call(session, "code_note_init", code_args, write=True, error="code_note_exists")
        authored_code_note(code_path, initialized["data"]["entity_id"])
        observed = await call(session, "code_note_read", code_args)
        code_schema = json.loads(files("continuity_concentrator").joinpath(
            "_assets/docs/schemas/continuity-code-note-result-v1.schema.json").read_text(encoding="utf-8"))
        jsonschema.validate(observed["data"], code_schema)
        sync_args = {**code_args, "expected_revision": 0,
                     "expected_note_sha256": observed["data"]["note_sha256"],
                     "expected_source_sha256": observed["data"]["source_sha256"]}
        await call(session, "code_note_sync", sync_args, error="operation_not_allowed")
        saved_code = await call(session, "code_note_sync", sync_args, write=True)
        jsonschema.validate(saved_code["data"], code_schema)
        assert saved_code["data"]["record"]["revision"] == 1
        receipt["code_note"] = {"entity_id": initialized["data"]["entity_id"], "read_write_gates": True}
    async with server() as session:
        code_read = await call(session, "code_note_read", {"project_id": PILOT_PROJECT, "path": "mcp-example.py"})
        assert code_read["data"]["register_state"] == "current"
        assert code_read["data"]["sections"]["入出力"] == "引数なし。整数3を返す。"
        restored = await call(session, "read", {"project_id": PILOT_PROJECT, "ref": PILOT_MCP_NOTE})
        assert restored["data"]["record"]["body"] == "MCP_DETAIL_ONLY: 通信を越えて保存する詳細本文。"
        assert restored["data"]["record"]["status"] == "inferred"
        history = await call(session, "history", {"project_id": PILOT_PROJECT, "ref": PILOT_MCP_NOTE})
        assert [item["revision"] for item in history["data"]["revisions"]] == [1, 2]
        assert_recovery_facts(await call(session, "bundle", bundle_args), resolved=True)
        legacy_restarted = await call(session, "read", {"project_id": MIGRATION_PROJECT, "ref": receipt["migration"]["mapping"]["entity_id"]})
        assert legacy_restarted["data"] == migrated_record["data"]
    assert source_hashes == {name: sha256((Path(project_root) / name).read_bytes()) for name in source_hashes}
    assert legacy_hashes == {path.name: sha256(path.read_bytes()) for path in Path(migration_root).iterdir() if path.is_file()}
    assert not (Path(foreign_cwd) / "DATA_MUST_NOT_EXECUTE").exists()
    receipt["source_hashes_unchanged"] = source_hashes
    receipt["migration_source_hashes_unchanged"] = legacy_hashes
    receipt["tool_call_count"] = len(receipt["calls"])
    return receipt


def authored_code_note(source: Path, entity_id: str) -> None:
    """An independently authored fixture, never a production template oracle."""
    digest = sha256(source.read_bytes())
    front = f"---\nschema_version: continuity-code-note/v1\nentity_id: {entity_id}\nsource: {source.name}\nsource_sha256: {digest}\nstatus: inferred\n---\n\n"
    body = "\n\n".join(f"## {heading}\n\n{text}" for heading, text in (
        ("役割", "上限値を返す小さな例。"), ("構成", "limit が定数3を返す。"),
        ("入出力", "引数なし。整数3を返す。"), ("守る条件", "- 値は3。\n- 原資料を変更しない。"),
        ("依存・関連", "外部依存なし。"), ("変更時の確認", "呼出元の上限解釈を確認する。"),
        ("未確認", "実業務での上限の妥当性は未確認。"))) + "\n"
    source.with_name(source.name + ".cc.md").write_text(front + body, encoding="utf-8")


def verify_code_notes_cli(cli, project: Path, store: Path) -> dict:
    source = project / "example.py"
    original = "def limit():\n    return 3\n"
    source.write_text(original, encoding="utf-8")
    args = ("--project", PILOT_PROJECT, "--path", source.name)
    created = cli("code-note-init", *args, selected_store=store)["data"]
    authored_code_note(source, created["entity_id"])
    note = source.with_name(source.name + ".cc.md")
    text = note.read_text(encoding="utf-8")
    cli("code-note-init", *args, selected_store=store, error="code_note_exists")
    assert note.read_text(encoding="utf-8") == text
    observed = cli("code-note-read", *args, selected_store=store)["data"]
    assert observed["register_state"] == "absent" and observed["source_state"] == "current"
    hashes = ("--expected-note-sha256", observed["note_sha256"], "--expected-source-sha256", observed["source_sha256"])
    saved = cli("code-note-sync", *args, "--expect", "0", *hashes, selected_store=store)
    assert saved["data"]["record"]["revision"] == 1
    again = cli("code-note-sync", *args, "--expect", "1", *hashes, selected_store=store)
    assert again["data"]["record"]["revision"] == 1
    record = cli("read", "--project", PILOT_PROJECT, created["entity_id"], selected_store=store)["data"]["record"]
    assert record["contracts"] == ["値は3。", "原資料を変更しない。"]
    assert [item["text"] for item in record["evidence"]] == [original, text]
    cli("code-note-read", *args, "--max-bytes", "512", selected_store=store, error="budget_too_small")
    source.write_text(original.replace("return 3", "return 4"), encoding="utf-8")
    changed = cli("code-note-read", *args, selected_store=store)["data"]
    assert changed["source_state"] == "changed" and changed["register_state"] == "changed"
    cli("code-note-sync", *args, "--expect", "1", *hashes, selected_store=store, error="source_changed")
    cli("code-note-sync", *args, "--expect", "1", "--expected-note-sha256", changed["note_sha256"],
        "--expected-source-sha256", changed["source_sha256"], selected_store=store, error="code_note_stale")
    assert note.read_text(encoding="utf-8") == text
    return {"entity_id": created["entity_id"], "authored_fixture": True, "unchanged_sync_revision": 1,
            "overwrite_and_stale_rejected": True, "immutable_evidence_checked": True}


def verify_v1(*, python: Path, isolated: Path, foreign_cwd: Path, source_root: Path,
              report: dict, run_dir: Path, env: dict[str, str]) -> None:
    print("Checking installed v1 CLI lifecycle, restore, and MCP stdio", file=sys.stderr, flush=True)
    project = isolated / "搬送資料"
    project.mkdir()
    sources = {"policy.md": POLICY_TEXT, "notes.md": NOTES_TEXT}
    for name, content in sources.items():
        (project / name).write_bytes(content.encode("utf-8"))
    (isolated / "outside.md").write_text(OUTSIDE_TEXT, encoding="utf-8")
    baseline = {name: sha256(content.encode("utf-8")) for name, content in sources.items()}
    store, restored_store = isolated / "pilot-store", isolated / "restored-store"
    request_dir = isolated / "requests"
    request_dir.mkdir()
    receipt: dict = {"calls": [], "source_hashes_before": baseline}
    report["v1_cli"] = receipt
    fixture_path = run_dir / "v1-fixture.json"
    fixture_path.write_text(json.dumps({"sources": sources, "outside_source": OUTSIDE_TEXT, "authored_records": pilot_records()},
                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    receipt["fixture"] = {"path": str(fixture_path), "sha256": sha256(fixture_path.read_bytes()), "provenance": "handwritten synthetic distribution case, independent of production helpers"}

    def cli(*arguments: str, payload=None, selected_store: Path = store, error: str | None = None) -> dict:
        argv = [*arguments, "--store", str(selected_store)]
        if payload is not None:
            request_file = request_dir / f"{len(receipt['calls']):03}.json"
            request_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            argv.extend(["--file", str(request_file)])
        code = isolated_code(f"from continuity_concentrator.cli import main\nraise SystemExit(main({argv!r}))", source_root)
        process = run([str(python), "-I", "-c", code], cwd=foreign_cwd, report=report, env=env, expected=1 if error else 0)
        response = json.loads(process.stdout)
        operation = arguments[arguments.index("--operation") + 1] if arguments[0] == "request" else ("restore" if arguments[0] == "import" else arguments[0])
        assert_application_result(response, operation, error)
        receipt["calls"].append({"argv": argv, "input": payload, "response": response, "process_exit": process.returncode})
        return response

    def bundle(*, selected_store: Path = store, budget: str = "24000", error: str | None = None):
        refs = [argument for rid in PILOT_REFS for argument in ("--ref", rid)]
        return cli("bundle", "--project", PILOT_PROJECT, "--task", "停止境界の検証から再開する。",
                   "--scope", "warehouse", "--max-bytes", budget, *refs, selected_store=selected_store, error=error)

    def unchanged() -> None:
        assert baseline == {name: sha256((project / name).read_bytes()) for name in baseline}
        assert not any((directory / "DATA_MUST_NOT_EXECUTE").exists() for directory in (isolated, project, foreign_cwd))

    cli("init")
    added = cli("project-add", "--project", PILOT_PROJECT, "--root", str(project))
    assert added["data"]["root"] == str(project.resolve())
    # Limit the static envelope checks above to the original pilot store.
    # This separate project also exercises UTF-8 command arguments after installation.
    writing = isolated / "writing-store"
    cli("init", selected_store=writing)
    cli("project-add", "--project", "notes", "--root", str(project), selected_store=writing)

    def writing_cli(name: str, *args: str, **kwargs) -> dict:
        return cli(name, "--project", "notes", *args, selected_store=writing, **kwargs)["data"]

    original = "  橋の下で。\r\n記憶が地形になる？\n"
    draft = writing_cli("note", "--text", original, "--author", "著者")["record"]
    assert draft["status"] == "draft" and draft["kind"] == "note"
    ref = draft["entity_id"]
    use = writing_cli("note", "--text", "地図の挿絵")["record"]["entity_id"]
    writing_cli("update", use, "--expect", "1", payload={
        "relations": [{"type": "derived_from", "ref": ref, "revision": 1}]})
    writing_cli("update", ref, "--expect", "1", payload={"body": "訂正文"})
    assert writing_cli("read", ref, "--revision", "1", "--body")["text"] == original
    uses = writing_cli("dependents", ref)
    assert [item["ref"] for item in uses["dependents"]] == [use]
    assert uses["links"] == [{"source": use, "target": ref, "type": "derived_from",
                              "expected_revision": 1, "current_revision": 2, "revision_state": "changed"}]

    imported = cli("ingest", "--project", PILOT_PROJECT, "--include", "notes.md")
    assert imported["data"]["source_count"] == 1
    assert imported["data"]["records"][0]["status"] == "draft"
    source_id = imported["data"]["records"][0]["entity_id"]
    again = cli("ingest", "--project", PILOT_PROJECT, "--include", "notes.md")
    assert again["data"]["records"] == [] and again["data"]["unchanged"] == [source_id]
    records = pilot_records()
    cli("capture", "--project", PILOT_PROJECT, payload=records[0])
    cli("capture", "--project", PILOT_PROJECT, payload=records[1:])
    first = bundle()
    assert_recovery_facts(first)
    index = cli("search", "--project", PILOT_PROJECT, "--view", "index")
    assert all("record_surface" not in row for row in index["data"]["results"])
    observed = cli("source-changes", "--project", PILOT_PROJECT, PILOT_SPEC, PILOT_DEBT)
    assert len(observed["data"]["sources"]) == 1
    assert len(observed["data"]["sources"][0]["owners"]) == 2
    noop = cli("update", "--project", PILOT_PROJECT, PILOT_SPEC, "--expect", "1", payload={})
    assert noop["data"]["record"]["revision"] == 1
    receipt["oracle_controls_rejected"] = challenge_recovery_oracle(first)
    handles = {r["entity_id"]: r["handle"] for r in first["data"]["records"]}
    bundle(budget="512", error="budget_too_small")
    cli("request", "--operation", "search", payload={"project_id": PILOT_PROJECT, "limit": True}, error="invalid_argument")
    escaped = copy.deepcopy(records[0])
    escaped["entity_id"] = "42000000-0000-4000-8000-000000000099"
    escaped["evidence"] = [{"path": "../outside.md"}]
    cli("capture", "--project", PILOT_PROJECT, payload=escaped, error="invalid_source_path")
    detailed = cli("read", "--project", PILOT_PROJECT, source_id)
    assert detailed["data"]["record"]["body"] == NOTES_TEXT
    assert detailed["data"]["record"]["evidence"][0]["text"] == NOTES_TEXT
    assert detailed["data"]["not_live_source"] is True
    unchanged()

    # Every cli() invocation is a distinct installed interpreter process.
    updated = copy.deepcopy(records[2])
    updated["status"] = "resolved"
    updated["record_surface"]["current_state"] = "狭い通路の停止境界試験を完了した。"
    updated["record_surface"]["action"] = "濡れた床の停止距離を測る。"
    cli("capture", "--project", PILOT_PROJECT, "--expect", "1", payload=updated)
    cli("capture", "--project", PILOT_PROJECT, "--expect", "1", payload=updated, error="revision_conflict")
    assert_recovery_facts(bundle(), resolved=True)
    history = cli("history", "--project", PILOT_PROJECT, PILOT_DEBT)
    assert [(r["revision"], r["status"]) for r in history["data"]["revisions"]] == [(1, "open"), (2, "resolved")]
    old = cli("read", "--project", PILOT_PROJECT, PILOT_DEBT, "--revision", "1")
    assert old["data"]["record"]["record_surface"]["current_state"] == "狭い通路の停止境界は未検証。"
    assert old["data"]["record"]["evidence"][0]["text"] == POLICY_TEXT
    backup_path = isolated / "backup.json"
    backup_result = cli("export", "--output", str(backup_path))
    assert backup_result["data"]["sha256"] == sha256(backup_path.read_bytes())
    backup = json.loads(backup_path.read_text(encoding="utf-8"))
    assert "OUTSIDE_SCOPE_MUST_NOT_APPEAR" not in json.dumps(backup)
    cli("init", selected_store=restored_store)
    cli("import", "--file", str(backup_path), selected_store=restored_store)
    reexported = cli("export", selected_store=restored_store)
    assert reexported["data"] == backup
    restored = bundle(selected_store=restored_store)
    assert_recovery_facts(restored, resolved=True)
    assert {r["entity_id"]: r["handle"] for r in restored["data"]["records"]} == handles
    restored_old = cli("read", "--project", PILOT_PROJECT, PILOT_DEBT, "--revision", "1", selected_store=restored_store)
    assert restored_old["data"] == old["data"]
    checked = cli("check", "--project", PILOT_PROJECT, selected_store=restored_store)
    assert checked["data"]["record_count"] == len(PILOT_REFS) + 1 and checked["data"]["integrity"]["valid"] is True
    unchanged()

    migration_start = len(receipt["calls"])
    migration_root, migration_receipt = verify_cli_migration(cli, isolated=isolated, selected_store=restored_store, run_dir=run_dir)
    migration_receipt["separate_cli_processes"] = len(receipt["calls"]) - migration_start
    report["v0_migration"] = migration_receipt
    report["code_note_cli"] = verify_code_notes_cli(cli, project, restored_store)

    # Copy only this independent harness. Neither the client nor the server may
    # open the original checkout, including its tests and fixture directories.
    harness = isolated / "distribution_harness.py"
    shutil.copyfile(Path(__file__), harness)
    probe = "\n".join([
        "import asyncio, json, runpy",
        f"harness = runpy.run_path({str(harness)!r})",
        f"result = asyncio.run(harness['probe_mcp']({str(restored_store)!r}, {str(project)!r}, {str(foreign_cwd)!r}, {str(source_root)!r}, {str(migration_root)!r}))",
        "print(json.dumps(result, ensure_ascii=False))",
    ])
    result = run([str(python), "-I", "-c", isolated_code(probe, source_root)], cwd=foreign_cwd, report=report, env=env)
    report["v1_mcp"] = json.loads(result.stdout)
    visible = cli("read", "--project", PILOT_PROJECT, PILOT_MCP_NOTE, selected_store=restored_store)
    assert visible["data"]["record"]["body"] == "MCP_DETAIL_ONLY: 通信を越えて保存する詳細本文。"
    assert visible["data"]["record"]["status"] == "inferred"
    legacy_visible = cli("read", "--project", MIGRATION_PROJECT, report["v1_mcp"]["migration"]["mapping"]["entity_id"], selected_store=restored_store)
    assert_migrated_record(legacy_visible["data"]["record"], legacy_id=MCP_LEGACY_ID, source="mcp-fragment.json",
                           raw=(migration_root / "mcp-fragment.json").read_text(encoding="utf-8"))
    unchanged()

    # This is an explicit test-harness source mutation, not an application write.
    source = project / "policy.md"
    before = source.stat()
    changed_text = POLICY_TEXT.replace("3個", "5個")
    try:
        source.write_bytes(changed_text.encode("utf-8"))
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert source.stat().st_mtime_ns == before.st_mtime_ns
        changed_bundle = bundle(selected_store=restored_store)
        assert_recovery_facts(changed_bundle, resolved=True)
        stale = {r["ref"] for r in changed_bundle["data"]["manifest"]["stale_candidates"]}
        assert {PILOT_SPEC, PILOT_DECISION}.issubset(stale)
        decision = next(r for r in changed_bundle["data"]["records"] if r["entity_id"] == PILOT_DECISION)
        assert decision["freshness"]["status"] == "stale"
        assert decision["freshness"]["evidence"][0]["status"] == "current"
        cli("read", "--project", PILOT_PROJECT, PILOT_SPEC, "--evidence-index", "0", selected_store=restored_store, error="source_changed")
        live = cli("read", "--project", PILOT_PROJECT, PILOT_SPEC, "--evidence-index", "0", "--allow-changed", "--line-count", "1", selected_store=restored_store)
        assert live["data"]["source"]["text"] == "搬送条件: 積載箱は5個まで。\n"
        snapshot = cli("read", "--project", PILOT_PROJECT, PILOT_SPEC, "--evidence-index", "0", "--stored-source", "--line-count", "1", selected_store=restored_store)
        assert snapshot["data"]["text"] == "搬送条件: 積載箱は3個まで。\n"
        assert snapshot["data"]["not_live_source"] is True
    finally:
        source.write_bytes(POLICY_TEXT.encode("utf-8"))
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    unchanged()
    receipt["source_hashes_after"] = {name: sha256((project / name).read_bytes()) for name in baseline}
    receipt["freshness_fault"] = {"mutation_owner": "verification harness", "mtime_preserved": True, "original_bytes_restored": True,
                                  "dependent_with_unchanged_own_source_was_stale": True}
    receipt["separate_cli_processes"] = len(receipt["calls"])
    receipt["backup_sha256"] = sha256(backup_path.read_bytes())


def verify(args: argparse.Namespace, report: dict, run_dir: Path) -> None:
    source_root = args.source.resolve()
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv must be on PATH.")
    env = isolated_environment()
    offline = ["--offline"] if args.offline else []
    interpreter = args.python or sys.executable
    build_dir = run_dir / "artifacts"
    build_dir.mkdir()
    print("Building wheel and sdist", file=sys.stderr, flush=True)
    run([uv, "build", "--no-sources", "--python", interpreter, "--sdist", "--wheel", "--out-dir", str(build_dir), *offline, str(source_root)], cwd=run_dir, report=report, env=env)
    wheel, = build_dir.glob("*.whl")
    sdist, = build_dir.glob("*.tar.gz")
    package_hashes = inspect_wheel(wheel, source_root)
    inspect_sdist(sdist)
    report["artifacts"] = {path.name: {"path": str(path), "sha256": sha256(path.read_bytes())} for path in (wheel, sdist)}
    report["package_member_hashes"] = package_hashes
    report["missing_schema_control"] = missing_schema_control(wheel, run_dir / "missing-schema.whl")
    rebuilt_dir = run_dir / "from-sdist"
    run([uv, "build", "--no-sources", "--python", interpreter, "--wheel", "--out-dir", str(rebuilt_dir), *offline, str(sdist)], cwd=run_dir, report=report, env=env)
    rebuilt, = rebuilt_dir.glob("*.whl")
    if inspect_wheel(rebuilt) != package_hashes:
        raise AssertionError("Wheel rebuilt from sdist has different source/assets.")
    report["sdist_rebuild"] = {"path": str(rebuilt), "sha256": sha256(rebuilt.read_bytes()), "package_bytes_equal": True}
    version = tomllib.loads((source_root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

    print("Installing outside the checkout and checking public legacy commands", file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory(prefix="continuity-distribution-") as temporary:
        isolated = Path(temporary).resolve()
        foreign_cwd = isolated / "unrelated-project"
        foreign_cwd.mkdir()
        installed_wheel = isolated / wheel.name
        shutil.copyfile(wheel, installed_wheel)
        venv = isolated / "environment"
        run([uv, "venv", "--no-project", "--python", interpreter, str(venv), *offline], cwd=foreign_cwd, report=report, env=env)
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run([uv, "pip", "install", "--python", str(python), "--link-mode", "copy", *offline, str(installed_wheel)], cwd=foreign_cwd, report=report, env=env)

        def execute(code: str) -> dict:
            result = run([str(python), "-I", "-c", isolated_code(code, source_root)], cwd=foreign_cwd, report=report, env=env)
            return json.loads(result.stdout)

        report["installed_import"] = execute("\n".join([
            "import importlib, importlib.metadata, json, pkgutil",
            "import continuity_concentrator as package",
            "from continuity_concentrator import bundle, cli, migration, reference_resolver",
            "from continuity_concentrator.paths import PROJECT_ROOT, SCHEMAS_DIR",
            "from jsonschema import Draft202012Validator",
            f"assert importlib.metadata.version('continuity-concentrator') == {version!r}",
            f"assert package.__version__ == {version!r}",
            f"assert str(PROJECT_ROOT).startswith({str(venv)!r})",
            "assert all(module.SCHEMAS_DIR == SCHEMAS_DIR for module in (bundle, cli, migration, reference_resolver))",
            "modules = sorted(item.name for item in pkgutil.iter_modules(package.__path__))",
            "for name in modules: importlib.import_module('continuity_concentrator.' + name)",
            "schemas = sorted(SCHEMAS_DIR.glob('*.schema.json'))",
            "assert len(schemas) >= 18",
            "for path in schemas: Draft202012Validator.check_schema(json.loads(path.read_text(encoding='utf-8')))",
            "print(json.dumps({'python': sys.version, 'executable': sys.executable, 'module': package.__file__, 'resource_root': str(PROJECT_ROOT), 'modules': modules, 'schemas': [p.name for p in schemas]}))",
        ]))
        report["preview"] = execute(
            "from continuity_concentrator.cli import main\nraise SystemExit(main(['demo']))"
        )
        preview = report["preview"]
        assert_application_result(preview, "resume_consultation")
        assert preview["data"]["successor"]["比較中の案"] == [
            {"案": "橋", "発案者": "編集者", "発言": "e1"},
            {"案": "水車", "発案者": "製図係", "発言": "e5"},
        ]
        report["guidance"] = execute(
            "from continuity_concentrator.cli import main\n"
            "raise SystemExit(main(['guide', '--text', '「採用する」は引用しただけです']))"
        )
        guide = report["guidance"]
        assert_application_result(guide, "guide")
        lock = json.loads((source_root / "docs/work-vocabulary/lock.json").read_bytes())
        assert guide["data"]["advisory_only"] is True
        assert guide["data"]["source"]["commit"] == lock["commit"]
        assert guide["data"]["items"][0]["key"] == "voice"
        guided = execute("from continuity_concentrator.cli import main\nraise SystemExit(main(['demo','--guide']))")
        assert guided["data"].pop("guidance")["items"][0]["key"] == "alternatives"
        assert guided == preview
        report["legacy_names"] = execute("from continuity_concentrator.cli import main\nraise SystemExit(main(['names']))")
        if report["legacy_names"].get("schema_version") != "continuity-naming/v0":
            raise AssertionError("Installed names command returned the wrong contract.")
        resolve_args = ["resolve-refs", DEMO_UUID, "--include", "fragments", "--field", "entity_id", "--field", "label"]
        report["legacy_resolve"] = execute(f"from continuity_concentrator.cli import main\nraise SystemExit(main({resolve_args!r}))")
        result = report["legacy_resolve"]["data"]["results"][0]
        if result["data"] != {"entity_id": DEMO_UUID, "label": DEMO_LABEL}:
            raise AssertionError(f"Installed resolver returned unexpected example: {result}")
        report["legacy_freshness_control"] = execute("\n".join([
            "import json, os, yaml",
            "from datetime import datetime",
            "from continuity_concentrator.paths import PROJECT_ROOT",
            "from continuity_concentrator.bundle import build_continuity_bundle_response",
            "bundle = yaml.safe_load((PROJECT_ROOT / 'examples/bundles/add-continuity-bundle-tool.bundle.yaml').read_text(encoding='utf-8'))",
            "marker = datetime.fromisoformat(bundle['generated_at'].replace('Z', '+00:00')).timestamp()",
            "dependency = PROJECT_ROOT / 'docs/coherence-policy.md'",
            "os.utime(dependency, (marker + 120, marker + 120))",
            "request = yaml.safe_load((PROJECT_ROOT / 'examples/mcp/continuity_bundle.request.yaml').read_text(encoding='utf-8'))",
            "response = build_continuity_bundle_response(request)",
            "assert response['ok'] is False, response",
            "assert response['error']['code'] == 'artifact_constraints_unsatisfied', response",
            "assert any(v.get('source_ref') == 'docs/coherence-policy.md' and v.get('constraint') == 'freshness_current_state' for v in response['error']['detail']['violations']), response",
            "print(json.dumps(response))",
        ]))
        entrypoint = python.parent / ("continuity-concentrator.exe" if os.name == "nt" else "continuity-concentrator")
        report["console_entrypoint"] = json.loads(run([str(entrypoint), "names"], cwd=foreign_cwd, report=report, env=env).stdout)
        verify_v1(python=python, isolated=isolated, foreign_cwd=foreign_cwd, source_root=source_root,
                  report=report, run_dir=run_dir, env=env)
        report["isolation"] = {"foreign_cwd": str(foreign_cwd), "original_checkout_reads_denied": True, "temporary_install_removed_after_run": True}
    report["unverified"] = ["The operating case is handwritten synthetic evidence, not a real-project pilot or human acceptance.",
                            "Global plugin/MCP activation and other operating systems were not exercised."]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path, help="parent directory for retained run evidence")
    parser.add_argument("--offline", action="store_true", help="use cached build/runtime dependencies only")
    parser.add_argument("--python", help="uv interpreter request for build/install, for example 3.11 or 3.13")
    args = parser.parse_args()
    output = (args.output_dir or args.source / "var" / "distribution-test").resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=output))
    report: dict = {
        "schema_version": "continuity-distribution-verification/v1",
        "ok": False,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "source_root": str(args.source.resolve()),
        "commands": [],
        "run_dir": str(run_dir),
        "python": sys.version,
        "requested_python": args.python or sys.executable,
        "platform": sys.platform,
        "scope": "Installed resources, v0 migration, v1 CLI lifecycle/restore and MCP query/write stdio with independent synthetic facts.",
        "final_artifact_evidence": False,
    }
    try:
        verify(args, report, run_dir)
        report["ok"] = True
        report["final_artifact_evidence"] = True
    except Exception as error:
        report["error"] = {
            "code": "distribution_verification_failed",
            "message": str(error),
            "detail": {"exception_type": type(error).__name__},
            "hint": "Inspect the recorded commands, correct the failed check, and run verification again.",
        }
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    report_path = run_dir / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "report": str(report_path), "error": report.get("error")}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

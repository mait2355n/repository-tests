"""Register use cases: restart, revisions, rejected inputs, contention, recovery.

Expected continuity facts are handwritten. Faults challenge the transaction at
the actual SQLite boundary; these tests do not claim CLI or packaged evidence.
"""
from __future__ import annotations

import copy
import json
import multiprocessing
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator, FormatChecker

from continuity_concentrator.records import (
    ContinuityError, canonical_json, identity, json_bytes, normalize_record,
)
from continuity_concentrator.register import Register


A = "018f0d1a-7c1a-4b62-b7d3-1f61b90db5e2"
B = "018f0d1a-7c1a-4b62-b7d3-1f61b90db5e3"
C = "018f0d1a-7c1a-4b62-b7d3-1f61b90db5e4"
OBSERVED = "2026-09-07T09:00:00+09:00"
SNAPSHOT = {
    "path": "docs/design.md", "text": "abc", "size_bytes": 3,
    "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    "observed_at": OBSERVED,
}


def specimen(entity_id=A, **changes):
    record = {
        "entity_id": entity_id, "label": "保存境界", "kind": "specification",
        "record_surface": {"context": "次担当へ保存契約を渡す", "current_state": "失敗時は全件を戻す",
                           "action": "故障後に原本を確認する", "detail_refs": ["docs/design.md"]},
        "contracts": ["旧版を消さない"],
        "uncertainty": [{"kind": "unverified", "claim": "停電後の実機復旧は未検証"}],
        "evidence": [copy.deepcopy(SNAPSHOT)],
    }
    record.update(changes)
    return record


def concurrent_update(store, barrier, result_queue, text):
    register = Register(Path(store))
    record = register.get(A)
    record["body"] = text
    barrier.wait(timeout=15)
    try:
        saved = register.put(record, project_id="pilot", expected_revision=1)
        result_queue.put(("ok", saved["revision"], text))
    except ContinuityError as error:
        result_queue.put((error.code, None, text))


def crash_mid_batch(store):
    register = Register(Path(store))
    insert = register._insert_record

    def crash(connection, record):
        insert(connection, record)
        os._exit(19)

    register._insert_record = crash
    register.put_many([specimen(B), specimen(C)], project_id="pilot")


def concurrent_source_insert(store, barrier, result_queue, entity_id):
    register = Register(Path(store))
    record = specimen(entity_id, kind="source", origin={"kind": "file", "path": "docs/design.md"})
    barrier.wait(timeout=15)
    try:
        saved = register.put(record, project_id="pilot")
        result_queue.put(("ok", saved["entity_id"]))
    except ContinuityError as error:
        result_queue.put((error.code, entity_id))


class RecordNormalizationTests(unittest.TestCase):
    def assert_code(self, code, callback):
        with self.assertRaises(ContinuityError) as raised:
            callback()
        self.assertEqual(code, raised.exception.code)

    def test_unicode_canonical_budget_and_strict_json(self):
        self.assertEqual('{"a":"決定","b":false}', canonical_json({"b": False, "a": "決定"}))
        self.assertEqual(24, json_bytes({"b": False, "a": "決定"}))
        with self.assertRaises(ValueError):
            canonical_json({"not_json": float("nan")})

    def test_normalization_preserves_meaning_and_reference_kind(self):
        source = specimen(status="confirmed", relations=[
            {"type": "candidate_ref", "ref": "別の仮説・" + B},
            {"type": "derived_from", "ref": B.upper()},
        ])
        normalized = normalize_record(source, "pilot")
        self.assertEqual("continuity-record/v1", normalized["schema_version"])
        self.assertEqual("confirmed", normalized["status"])
        self.assertEqual("unverified", normalized["uncertainty"][0]["kind"])
        self.assertEqual([{"type": "candidate_ref", "ref": B, "revision": None},
                          {"type": "derived_from", "ref": B, "revision": None}], normalized["relations"])
        self.assertEqual("unspecified", normalized["author"])
        self.assertFalse(normalized["required"])
        self.assertEqual(SNAPSHOT, normalized["evidence"][0])
        normalized["evidence"][0]["text"] = "mutated copy"
        self.assertEqual("abc", source["evidence"][0]["text"])

    def test_uuid_identity_is_not_label_path_or_hash(self):
        self.assertEqual(A, identity("契約・保存・" + A.upper()))
        for value in ("保存境界", "docs/design.md", "@012345678901", "・" + A, True, A.replace("-", "")):
            with self.subTest(value=value):
                self.assert_code("reference_invalid", lambda: identity(value))
        self.assert_code("record_invalid", lambda: normalize_record(specimen(entity_id="表示・" + A), "pilot"))

    def test_relation_revision_default_preserves_old_inputs_without_resolving(self):
        normalized = normalize_record(specimen(relations=[{"type": "depends_on", "ref": B}]), "pilot")
        self.assertIsNone(normalized["relations"][0]["revision"])
        pinned = normalize_record(specimen(relations=[{"type": "depends_on", "ref": B, "revision": 7}]), "pilot")
        self.assertEqual(7, pinned["relations"][0]["revision"])
        for value in (False, True, 0, 1.0, "1"):
            with self.subTest(value=value):
                self.assert_code("record_invalid", lambda: normalize_record(
                    specimen(relations=[{"type": "depends_on", "ref": B, "revision": value}]), "pilot"))

    def test_unknown_fields_and_wrong_primitives_are_rejected(self):
        invalid_changes = [
            {"unexpected": 1}, {"schema_version": "continuity-record/v0"}, {"label": "  "},
            {"label": False}, {"kind": []}, {"status": {}}, {"required": 1}, {"body": None},
            {"contracts": "旧版を消さない"}, {"contracts": [False]}, {"tags": [1]},
            {"project_id": "other"}, {"scope": "x" * 501}, {"revision": False}, {"revision": 0},
            {"revision": 1.0}, {"created_at": "2026-09-07"},
            {"record_surface": {"context": "a", "current_state": "b", "action": "c"}},
            {"uncertainty": [{"kind": "confirmed", "claim": "x"}]},
            {"relations": [{"type": "conflicts_with", "ref": "not-uuid"}]},
            {"body": chr(0xD800)},
        ]
        for changes in invalid_changes:
            with self.subTest(fields=list(changes)):
                with self.assertRaises(ContinuityError):
                    normalize_record(specimen(**changes), "pilot")

    def test_snapshot_hash_size_path_timestamp_and_bounds_are_real_constraints(self):
        for change in ({"text": "abd"}, {"size_bytes": True}, {"size_bytes": 4}, {"path": "../secret"},
                       {"path": "/private/file"}, {"path": "docs//design.md"}, {"path": "docs/./design.md"},
                       {"observed_at": "2026-09-07T09:00:00"}, {"sha256": SNAPSHOT["sha256"].upper()}):
            with self.subTest(change=change):
                self.assert_code("record_invalid", lambda: normalize_record(specimen(evidence=[dict(SNAPSHOT, **change)]), "pilot"))
        self.assert_code("record_invalid", lambda: normalize_record(specimen(evidence=[{"path": "docs/a.md"}]), "pilot"))
        self.assert_code("record_invalid", lambda: normalize_record(specimen(body="漢" * 349526), "pilot"))
        self.assert_code("record_invalid", lambda: normalize_record(specimen(evidence=[SNAPSHOT] * 101), "pilot"))
        self.assert_code("record_invalid", lambda: normalize_record(specimen(contracts=["x"] * 201), "pilot"))
        self.assertEqual("", normalize_record(specimen(body=""), "pilot")["body"])

    def test_metadata_validated_but_not_caller_controlled(self):
        normalized = normalize_record(specimen(revision=12, created_at=OBSERVED, updated_at=OBSERVED), "pilot")
        self.assertFalse({"revision", "created_at", "updated_at"} & normalized.keys())
        without_id = specimen()
        del without_id["entity_id"]
        self.assertNotEqual(normalize_record(without_id, "pilot")["entity_id"], normalize_record(without_id, "pilot")["entity_id"])

    def test_published_schema_accepts_normalized_record_and_rejects_bad_shapes(self):
        schema_path = Path(__file__).resolve().parents[1] / "docs/schemas/continuity-record-v1.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        record = normalize_record(specimen(), "pilot")
        self.assertEqual([], list(validator.iter_errors(record)))
        saved = dict(record, revision=1, created_at=OBSERVED, updated_at=OBSERVED)
        self.assertEqual([], list(validator.iter_errors(saved)))
        for change in ({"revision": False}, {"entity_id": "label"}, {"unexpected": 1},
                       {"evidence": [{"path": "docs/a.md"}]}):
            with self.subTest(change=change):
                self.assertTrue(list(validator.iter_errors(dict(saved, **change))))


class RegisterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project_root = self.root / "project"
        self.project_root.mkdir()
        self.register = Register(self.root / "store")
        self.initial = self.register.initialize()
        self.project = self.register.add_project("pilot", self.project_root, "試験案件")

    def assert_code(self, code, callback):
        with self.assertRaises(ContinuityError) as raised:
            callback()
        self.assertEqual(code, raised.exception.code)

    def test_constructor_and_reads_never_initialize(self):
        missing = Register(self.root / "missing")
        self.assertFalse(missing.store.exists())
        for callback in (missing.projects, lambda: missing.get(A), missing.export_data):
            self.assert_code("store_not_initialized", callback)
        self.assertFalse(missing.store.exists())
        self.assertEqual(self.initial, self.register.initialize())

    def test_incompatible_schema_is_rejected_without_rewriting(self):
        with closing(sqlite3.connect(self.register.path)) as connection:
            connection.execute("PRAGMA user_version = 9")
        self.assert_code("store_version_incompatible", self.register.initialize)
        self.assert_code("store_version_incompatible", self.register.projects)
        with closing(sqlite3.connect(self.register.path)) as connection:
            self.assertEqual(9, connection.execute("PRAGMA user_version").fetchone()[0])

    def test_idempotent_project_and_explicit_binding_conflict(self):
        self.assertEqual(self.project, self.register.add_project("pilot", self.project_root))
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.assert_code("project_binding_conflict", lambda: self.register.add_project("pilot", elsewhere))
        self.assert_code("project_not_found", lambda: self.register.put(specimen(), project_id="unknown"))
        self.assert_code("project_id_invalid", lambda: self.register.add_project("../bad", elsewhere))

    def test_persistent_revision_history_and_noop_retry(self):
        first = self.register.put(specimen(body="初版"), project_id="pilot")
        second = self.register.put(dict(first, body="修正版", status="resolved"), project_id="pilot", expected_revision=1)
        reopened = Register(self.register.store)
        self.assertEqual(2, reopened.get("保存境界・" + A)["revision"])
        self.assertEqual("修正版", reopened.get(A)["body"])
        self.assertEqual("初版", reopened.get(A, revision=1)["body"])
        self.assertEqual(first["created_at"], second["created_at"])
        self.assertEqual(["初版", "修正版"], [item["body"] for item in reopened.history(A)])
        self.assertEqual(second, reopened.put(second, project_id="pilot", expected_revision=2))
        self.assertEqual(2, len(reopened.history(A)))
        second["record_surface"]["current_state"] = "呼出側だけを変更"
        self.assertEqual("失敗時は全件を戻す", reopened.get(A)["record_surface"]["current_state"])

    def test_missing_stale_boolean_revision_cannot_overwrite(self):
        first = self.register.put(specimen(), project_id="pilot")
        self.assert_code("expected_revision_required", lambda: self.register.put(first, project_id="pilot"))
        self.assert_code("revision_conflict", lambda: self.register.put(first, project_id="pilot", expected_revision=2))
        for wrong in (False, True, 0, 1.0):
            self.assert_code("record_invalid", lambda: self.register.put(first, project_id="pilot", expected_revision=wrong))
        self.assert_code("revision_conflict", lambda: self.register.put(specimen(B), project_id="pilot", expected_revision=1))
        self.assertEqual([first], self.register.history(A))

    def test_equal_labels_and_bytes_do_not_merge_identity_or_projects(self):
        records = self.register.put_many([specimen(), specimen(B)], project_id="pilot")
        self.assertEqual(2, len(self.register.list_records("pilot")))
        self.assertEqual([A, B], [record["entity_id"] for record in records])
        self.assert_code("reference_invalid", lambda: self.register.get("保存境界"))
        self.register.add_project("other", self.project_root)
        self.assert_code("record_project_conflict", lambda: self.register.put(specimen(), project_id="other", expected_revision=1))
        self.assert_code("record_project_conflict", lambda: self.register.get(A, project_id="other"))

    def test_batch_validation_and_cas_failure_leave_no_partial_records(self):
        self.register.put(specimen(), project_id="pilot")
        before = self.register.export_data()
        self.assert_code("record_invalid", lambda: self.register.put_many([specimen(B), specimen(C, required=1)], project_id="pilot"))
        self.assert_code("revision_conflict", lambda: self.register.put_many([specimen(B), specimen(body="bad update")], project_id="pilot", expected_revisions={A: 3}))
        self.assert_code("batch_identity_duplicate", lambda: self.register.put_many([specimen(B), specimen(B)], project_id="pilot"))
        self.assertEqual(before, self.register.export_data())

    def test_failure_after_actual_sql_insert_rolls_back_whole_batch(self):
        before = self.register.export_data()
        original = self.register._insert_record
        count = 0

        def fail_after_second_insert(connection, record):
            nonlocal count
            original(connection, record)
            count += 1
            if count == 2:
                raise sqlite3.OperationalError("injected storage failure")

        with patch.object(self.register, "_insert_record", side_effect=fail_after_second_insert):
            self.assert_code("store_error", lambda: self.register.put_many([specimen(), specimen(B)], project_id="pilot"))
        self.assertEqual(2, count)
        self.assertEqual(before, Register(self.register.store).export_data())

    def test_two_processes_with_same_expected_revision_have_one_winner(self):
        first = self.register.put(specimen(), project_id="pilot")
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        results = ctx.Queue()
        processes = [ctx.Process(target=concurrent_update, args=(str(self.register.store), barrier, results, text))
                     for text in ("担当甲の変更", "担当乙の変更")]
        for process in processes:
            process.start()
        for process in processes:
            process.join(25)
            if process.is_alive():
                process.terminate()
                process.join()
            self.assertEqual(0, process.exitcode)
        observed = [results.get(timeout=3) for _ in processes]
        self.assertEqual(["ok", "revision_conflict"], sorted(item[0] for item in observed))
        winner = next(item[2] for item in observed if item[0] == "ok")
        history = self.register.history(A)
        self.assertEqual([1, 2], [record["revision"] for record in history])
        self.assertEqual(first, history[0])
        self.assertEqual(winner, history[1]["body"])
        results.close()

    def test_concurrent_first_ingest_rejects_duplicate_locator_atomically(self):
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        results = ctx.Queue()
        processes = [ctx.Process(target=concurrent_source_insert,
                                 args=(str(self.register.store), barrier, results, entity_id)) for entity_id in (A, B)]
        for process in processes:
            process.start()
        for process in processes:
            process.join(25)
            if process.is_alive():
                process.terminate()
                process.join()
            self.assertEqual(0, process.exitcode)
        observed = [results.get(timeout=3) for _ in processes]
        self.assertEqual(["ok", "source_locator_conflict"], sorted(item[0] for item in observed))
        winner = next(item[1] for item in observed if item[0] == "ok")
        self.assertEqual([winner], [item["entity_id"] for item in self.register.list_records("pilot")])
        results.close()

    def test_latest_source_locator_uniqueness_allows_history_and_atomic_moves(self):
        origin = {"kind": "file", "path": "a.md"}
        first = self.register.put(specimen(kind="source", origin=origin), project_id="pilot")
        self.assert_code("source_locator_conflict", lambda: self.register.put_many([
            specimen(B, kind="source", origin=origin), specimen(C)], project_id="pilot"))
        self.assertEqual([first], self.register.list_records("pilot"))
        # One batch moves the old entity and reuses its released locator.
        self.register.put_many([dict(first, origin={"kind": "file", "path": "b.md"}),
                                specimen(B, kind="source", origin=origin)],
                               project_id="pilot", expected_revisions={A: 1})
        self.assertEqual("a.md", self.register.get(A, revision=1)["origin"]["path"])
        self.assertEqual("b.md", self.register.get(A)["origin"]["path"])
        self.assertEqual("a.md", self.register.get(B)["origin"]["path"])
        # Authored claims may cite the same origin without becoming source identity.
        self.register.put(specimen(C, origin=origin), project_id="pilot")
        self.assertEqual(3, len(self.register.list_records("pilot")))

    def test_backup_preserves_relation_observation_and_rejects_latest_locator_collision(self):
        first = self.register.put(specimen(kind="source", origin={"kind": "file", "path": "a.md"},
            relations=[{"type": "depends_on", "ref": B, "revision": 7}, {"type": "candidate_ref", "ref": C}]), project_id="pilot")
        self.register.put(specimen(B, kind="source", origin={"kind": "file", "path": "b.md"}), project_id="pilot")
        backup = self.register.export_data()
        restore = Register(self.root / "restored")
        restore.initialize()
        damaged = copy.deepcopy(backup)
        damaged["records"][1]["origin"]["path"] = "a.md"
        self.assert_code("source_locator_conflict", lambda: restore.import_data(damaged))
        self.assertEqual([], restore.projects())
        restore.import_data(backup)
        self.assertEqual(first["relations"], restore.get(A)["relations"])
        self.assertEqual(7, restore.get(A)["relations"][0]["revision"])
        self.assertIsNone(restore.get(A)["relations"][1]["revision"])

    def test_process_exit_mid_transaction_is_recovered_without_partial_batch(self):
        first = self.register.put(specimen(), project_id="pilot")
        ctx = multiprocessing.get_context("spawn")
        process = ctx.Process(target=crash_mid_batch, args=(str(self.register.store),))
        process.start()
        process.join(20)
        if process.is_alive():
            process.terminate()
            process.join()
        self.assertEqual(19, process.exitcode)
        self.assertEqual([first], Register(self.register.store).list_records("pilot"))

    def test_history_is_immutable_even_for_accidental_sql_updates(self):
        first = self.register.put(specimen(), project_id="pilot")
        with closing(sqlite3.connect(self.register.path)) as connection:
            for statement in ("UPDATE records SET revision=7", "DELETE FROM records"):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)
        self.assertEqual([first], self.register.history(A))

    def test_export_rejects_corrupt_committed_history_instead_of_blessing_backup(self):
        first = self.register.put(specimen(), project_id="pilot")
        damaged = dict(first, revision=3)
        # A manually tampered SQLite file must not be exported as valid backup.
        with closing(sqlite3.connect(self.register.path)) as connection:
            connection.execute("INSERT INTO records VALUES (?, ?, ?, ?)",
                               (A, 3, "pilot", canonical_json(damaged)))
            connection.commit()
        self.assert_code("store_corrupt", self.register.export_data)

    def test_integrity_reads_all_revisions_and_rejects_damaged_old_snapshot(self):
        first = self.register.put(specimen(), project_id="pilot")
        self.register.put(dict(first, body="current version"), project_id="pilot", expected_revision=1)
        before = self.register.export_data()
        report = self.register.check_integrity()
        self.assertTrue(report["valid"])
        self.assertEqual(("ok", 1, 1, 2, 0), (report["sqlite_integrity"], report["project_count"],
                         report["record_count"], report["revision_count"], report["project_history_count"]))
        self.assertEqual(before, self.register.export_data())
        damaged = copy.deepcopy(first)
        damaged["evidence"][0]["text"] = "tampered old evidence"
        with closing(sqlite3.connect(self.register.path)) as connection:
            connection.execute("DROP TRIGGER records_immutable_update")
            connection.execute("UPDATE records SET payload=? WHERE entity_id=? AND revision=1", (canonical_json(damaged), A))
            connection.commit()
        self.assertEqual("current version", self.register.get(A)["body"])
        self.assert_code("store_corrupt", self.register.check_integrity)
        self.assert_code("store_corrupt", self.register.export_data)

    def test_integrity_checks_database_keys_against_record_payload(self):
        self.register.put(specimen(), project_id="pilot")
        with closing(sqlite3.connect(self.register.path)) as connection:
            connection.execute("DROP TRIGGER records_immutable_update")
            connection.execute("UPDATE records SET entity_id=? WHERE entity_id=?", (B, A))
            connection.commit()
        self.assert_code("store_corrupt", self.register.check_integrity)

    def test_integrity_rejects_incompatible_database_version(self):
        with closing(sqlite3.connect(self.register.path)) as connection:
            connection.execute("PRAGMA user_version=2")
        self.assert_code("store_version_incompatible", self.register.check_integrity)

    def test_handle_is_store_qualified_and_collision_is_not_first_match(self):
        self.register.put_many([specimen(), specimen(B)], project_id="pilot")
        handle = self.register.handle(A)
        self.assertRegex(handle, r"^@[0-9a-f]{12}$")
        self.assertEqual(A, self.register.get(handle)["entity_id"])
        other = Register(self.root / "other-store")
        other.initialize()
        other.add_project("pilot", self.project_root)
        other.put(specimen(), project_id="pilot")
        self.assertNotEqual(handle, other.handle(A))
        self.assert_code("record_not_found", lambda: other.get(handle))
        with patch.object(self.register, "_make_handle", return_value="@000000000000"):
            self.assert_code("handle_collision", lambda: self.register.get("@000000000000"))
            self.assert_code("handle_collision", lambda: self.register.handle(A))

    def test_relocation_has_cas_history_and_no_record_identity_change(self):
        record = self.register.put(specimen(), project_id="pilot")
        destination = self.root / "moved"
        destination.mkdir()
        old_root = self.project["root"]
        moved = self.register.relocate_project("pilot", destination, expected_root=old_root)
        self.assertEqual(str(destination), moved["root"])
        self.assertEqual(record, self.register.get(A))
        self.assert_code("project_root_conflict", lambda: self.register.relocate_project("pilot", self.project_root, expected_root=old_root))
        backup = self.register.export_data()
        self.assertEqual(1, len(backup["project_history"]))
        move = backup["project_history"][0]
        self.assertEqual((1, old_root, str(destination)), (move["sequence"], move["old_root"], move["new_root"]))
        self.register.relocate_project("pilot", destination, expected_root=str(destination))
        self.assertEqual(backup, self.register.export_data())

    def test_backup_restore_is_lossless_including_deleted_source_and_handles(self):
        first = self.register.put(specimen(), project_id="pilot")
        second = self.register.put(dict(first, body="結果を追記"), project_id="pilot", expected_revision=1)
        destination = self.root / "moved"
        destination.mkdir()
        self.register.relocate_project("pilot", destination, expected_root=self.project["root"])
        backup = self.register.export_data()
        handle = self.register.handle(A)
        # Sources need not still exist for preservation of already-observed evidence.
        destination.rmdir()
        restore = Register(self.root / "restored")
        restore.initialize()
        receipt = restore.import_data(json.loads(canonical_json(backup)))
        self.assertEqual((1, 1, 2), (receipt["project_count"], receipt["record_count"], receipt["revision_count"]))
        self.assertEqual(backup, restore.export_data())
        self.assertEqual(handle, restore.handle(A))
        self.assertEqual("abc", restore.get(A, revision=1)["evidence"][0]["text"])
        self.assertEqual(second, restore.get(handle))
        self.assert_code("store_not_empty", lambda: restore.import_data(backup))

    def test_invalid_backup_rejected_before_any_binding_or_identity_change(self):
        first = self.register.put(specimen(), project_id="pilot")
        self.register.put(dict(first, body="revision two"), project_id="pilot", expected_revision=1)
        valid = self.register.export_data()
        restore = Register(self.root / "restored")
        initial = restore.initialize()
        faults = []
        gap = copy.deepcopy(valid)
        gap["records"][1]["revision"] = 3
        faults.append(gap)
        corrupt_snapshot = copy.deepcopy(valid)
        corrupt_snapshot["records"][0]["evidence"][0]["text"] = "changed"
        faults.append(corrupt_snapshot)
        unknown_project = copy.deepcopy(valid)
        unknown_project["records"][0]["project_id"] = "absent"
        faults.append(unknown_project)
        missing_default = copy.deepcopy(valid)
        del missing_default["records"][0]["required"]
        faults.append(missing_default)
        cross_project = copy.deepcopy(valid)
        cross_project["projects"].append(dict(valid["projects"][0], project_id="other"))
        cross_project["records"][1]["project_id"] = "other"
        faults.append(cross_project)
        for backup in faults:
            with self.subTest(fault=faults.index(backup)):
                self.assert_code("backup_invalid", lambda: restore.import_data(backup))
                self.assertEqual([], restore.projects())
                self.assertEqual(initial["store_id"], restore.initialize()["store_id"])

    def test_failure_during_restore_rolls_back_identity_projects_and_records(self):
        self.register.put_many([specimen(), specimen(B)], project_id="pilot")
        restore = Register(self.root / "restored")
        restore.initialize()
        before = restore.export_data()
        original = restore._insert_record

        def injected_failure(connection, record):
            original(connection, record)
            raise sqlite3.OperationalError("injected restore failure")

        with patch.object(restore, "_insert_record", side_effect=injected_failure):
            self.assert_code("store_error", lambda: restore.import_data(self.register.export_data()))
        self.assertEqual(before, restore.export_data())

    def test_relocation_clock_changes_preserve_exportable_history(self):
        created = "2026-09-08T10:00:00+00:00"
        cases = {
            "initial_backward": [("2026-09-08T09:59:59+00:00", created)],
            "initial_equal": [(created, created)],
            "initial_forward": [("2026-09-08T11:00:00+00:00", "2026-09-08T11:00:00+00:00")],
            "subsequent_backward": [
                ("2026-09-08T11:00:00+00:00", "2026-09-08T11:00:00+00:00"),
                ("2026-09-08T10:30:00+00:00", "2026-09-08T11:00:00+00:00")],
            "subsequent_equal": [
                ("2026-09-08T11:00:00+00:00", "2026-09-08T11:00:00+00:00"),
                ("2026-09-08T11:00:00+00:00", "2026-09-08T11:00:00+00:00")],
            "subsequent_forward": [
                ("2026-09-08T11:00:00+00:00", "2026-09-08T11:00:00+00:00"),
                ("2026-09-08T12:00:00+00:00", "2026-09-08T12:00:00+00:00")],
        }
        for case, moves in cases.items():
            with self.subTest(case=case):
                register = Register(self.root / case / "store")
                register.initialize()
                with patch("continuity_concentrator.register.utc_now", return_value=created):
                    project = register.add_project("clock", self.project_root)
                for sequence, (observed, expected) in enumerate(moves, 1):
                    destination = self.root / case / str(sequence)
                    destination.mkdir()
                    with patch("continuity_concentrator.register.utc_now", return_value=observed):
                        project = register.relocate_project("clock", destination, expected_root=project["root"])
                    backup = register.export_data()
                    self.assertEqual(expected, backup["project_history"][-1]["relocated_at"])
                    self.assertEqual(sequence, register.check_integrity()["project_history_count"])
                restored = Register(self.root / case / "restored")
                restored.initialize()
                restored.import_data(backup)
                self.assertEqual(backup, restored.export_data())


if __name__ == "__main__":
    unittest.main()

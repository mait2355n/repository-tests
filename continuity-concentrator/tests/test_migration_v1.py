"""Independent v0 migration facts, retries, graph limits and transaction faults."""
from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from continuity_concentrator.migration import migrate_v0
from continuity_concentrator.records import ContinuityError
from continuity_concentrator.register import Register


UUID_RECORD = "018f0d1a-7c1a-4b62-b7d3-1f61b90db5e2"
WHEN = "2026-06-25T00:00:00+09:00"


def fragment(old_id="spec.save", **changes):
    record = {"schema_version": "continuity-fragment/v0", "id": old_id, "kind": "spec", "status": "confirmed",
              "subject": {"name": "保存契約", "scope": "project/storage"}, "summary": "更新失敗では全件を戻す。",
              "contracts": ["旧版を削除しない。"], "non_goals": ["人間受理を自動化しない。"],
              "rationale": ["担当交代の後にも判断理由を辿れるようにする。"],
              "evidence": [{"type": "file", "ref": "spec.md"}],
              "uncertainty": [{"status": "inferred", "claim": "停電後にも復旧できる筈だが未検証。"}],
              "freshness": {"last_checked": WHEN, "stale_when": ["spec.md changes."]}}
    record.update(changes)
    return record


def relation(old_id="rel.dep", **changes):
    record = {"schema_version": "continuity-relation/v0", "id": old_id, "kind": "relation", "type": "depends_on",
              "status": "confirmed", "source": "spec.save", "target": "spec.backup", "reason": "保存は復元契約に依存する。",
              "effect": "復元契約の変更時は保存処理を再確認する。", "evidence_refs": ["spec.md"]}
    record.update(changes)
    return record


def surface():
    return {"context": "復帰時の契約", "current_state": "根拠は旧版のもの", "action": "根拠を再読する",
            "detail_refs": ["spec.md"]}


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "spec.md").write_text("Handwritten source evidence.\n", encoding="utf-8")
        self.register = Register(self.root / "store")
        self.register.initialize()
        self.register.add_project("pilot", self.project)

    def write(self, name, record):
        text = "# 原文の注釈も残す\n" + yaml.safe_dump(record, allow_unicode=True, sort_keys=False)
        (self.project / name).write_text(text, encoding="utf-8")
        return text

    def migrate(self, patterns=None, **kwargs):
        return migrate_v0(self.register, "pilot", patterns or ["*.yaml"], scope="explicit/fallback", **kwargs)

    def assert_code(self, code, callback):
        with self.assertRaises(ContinuityError) as raised:
            callback()
        self.assertEqual(code, raised.exception.code)

    def test_literal_structure_snapshot_uncertainty_non_goals_and_uuid_preserved(self):
        original = fragment(UUID_RECORD)
        raw = self.write("fragment.yaml", original)
        receipt = self.migrate()
        self.assertEqual(UUID_RECORD, receipt["mapping"][0]["entity_id"])
        record = self.register.get(UUID_RECORD)
        self.assertEqual("specification", record["kind"])
        self.assertEqual("confirmed", record["status"])
        self.assertEqual("project/storage", record["scope"])
        self.assertIn("判断理由を辿れる", record["record_surface"]["context"])
        self.assertIn("Legacy non-goal: 人間受理を自動化しない。", record["contracts"])
        self.assertTrue(any(item["kind"] == "inferred" and "停電" in item["claim"] for item in record["uncertainty"]))
        self.assertTrue(any("not re-established" in item["claim"] for item in record["uncertainty"]))
        self.assertEqual(original, json.loads(record["body"])["legacy"])
        snapshots = {item["path"]: item for item in record["evidence"]}
        self.assertEqual(raw, snapshots["fragment.yaml"]["text"])
        self.assertEqual("Handwritten source evidence.\n", snapshots["spec.md"]["text"])
        self.assertEqual(raw, (self.project / "fragment.yaml").read_text(encoding="utf-8"))

    def test_dry_run_does_not_write_and_semantic_old_ids_get_stable_mapping(self):
        self.write("fragment.yaml", fragment())
        before = self.register.export_data()
        preview = self.migrate(dry_run=True)
        self.assertEqual(before, self.register.export_data())
        applied = self.migrate()
        self.assertEqual(preview["mapping"][0]["entity_id"], applied["mapping"][0]["entity_id"])
        self.assertNotEqual("spec.save", applied["mapping"][0]["entity_id"])
        self.assertEqual("spec.save", applied["mapping"][0]["legacy_id"])

    def test_repeat_is_noop_and_changed_source_keeps_previous_revision(self):
        original = fragment()
        raw_first = self.write("fragment.yaml", original)
        first = self.migrate()
        entity_id = first["mapping"][0]["entity_id"]
        saved_first = self.register.get(entity_id)
        second = self.migrate()
        self.assertEqual((0, 0, 1), (second["created"], second["updated"], second["unchanged"]))
        self.assertEqual(saved_first, self.register.get(entity_id))
        self.write("fragment.yaml", dict(original, summary="改訂された保存契約。"))
        third = self.migrate()
        self.assertEqual((0, 1, 0), (third["created"], third["updated"], third["unchanged"]))
        self.assertEqual("改訂された保存契約。", self.register.get(entity_id)["record_surface"]["current_state"])
        self.assertEqual(2, len(self.register.history(entity_id)))
        old_snapshot = next(item for item in self.register.get(entity_id, revision=1)["evidence"] if item["path"] == "fragment.yaml")
        self.assertEqual(raw_first, old_snapshot["text"])

    def test_each_debt_item_becomes_independent_record_with_complete_original(self):
        debt = {"schema_version": "continuity-debt/v0", "task": "保存系の再開", "recorded_at": WHEN,
                "items": [{"id": "debt.open", "kind": "missing_verification", "summary": "実機試験は残る。",
                           "impact": "停電復旧の保証は未確定。", "next_action": "実機で確かめる。", "status": "open"},
                          {"id": "debt.closed", "kind": "missing_contract", "summary": "型契約は決まった。",
                           "impact": "schemaで検査できる。", "next_action": "変更時に更新する。", "status": "closed"}]}
        raw = self.write("debt.yaml", debt)
        result = self.migrate()
        self.assertEqual(2, result["record_count"])
        mapping = {item["legacy_id"]: item for item in result["mapping"]}
        self.assertEqual("open", mapping["debt.open"]["status"])
        self.assertEqual("resolved", mapping["debt.closed"]["status"])
        for item in result["mapping"]:
            record = self.register.get(item["entity_id"])
            self.assertEqual("debt", record["kind"])
            self.assertEqual("explicit/fallback", record["scope"])
            self.assertEqual(raw, record["evidence"][0]["text"])
            self.assertEqual(debt, json.loads(record["body"])["legacy"])
        self.assertEqual(2, self.migrate()["unchanged"])

    def test_two_pass_edges_keep_unobserved_revision_and_do_not_promote_related(self):
        self.write("a.yaml", fragment(related=["spec.backup", "not.defined"]))
        self.write("b.yaml", fragment("spec.backup", status="draft"))
        self.write("r.yaml", relation())
        result = self.migrate()
        mapping = {item["legacy_id"]: item["entity_id"] for item in result["mapping"]}
        source = self.register.get(mapping["spec.save"])
        self.assertEqual([{"type": "depends_on", "ref": mapping["spec.backup"], "revision": None}], source["relations"])
        self.assertEqual("draft", self.register.get(mapping["spec.backup"])["status"])
        self.assertTrue(any(item["ref"] == "not.defined" for item in result["unresolved"]))
        self.assertTrue(any(item["kind"] == "missing" for item in source["uncertainty"]))
        self.assertIn("r.yaml", [item["path"] for item in source["evidence"]])
        self.assertEqual(3, self.migrate()["unchanged"])
        self.assert_code("migration_selection_incomplete", lambda: self.migrate(["a.yaml", "b.yaml"]))

    def test_unsupported_or_unconfirmed_edges_stay_notes(self):
        self.write("a.yaml", fragment())
        self.write("b.yaml", fragment("spec.backup"))
        self.write("r.yaml", relation(type="contains"))
        self.write("s.yaml", relation("rel.inferred", status="inferred"))
        self.write("t.yaml", relation("rel.unknown", target="schema.undefined"))
        result = self.migrate()
        mapping = {item["legacy_id"]: item["entity_id"] for item in result["mapping"]}
        self.assertEqual([], self.register.get(mapping["spec.save"])["relations"])
        self.assertEqual(3, sum(item["reason"] == "legacy_edge_not_projected" for item in result["unresolved"]))
        self.assertEqual("inferred", self.register.get(mapping["rel.inferred"])["status"])

    def test_duplicate_ids_unknown_schemas_and_ambiguous_yaml_are_atomic_rejections(self):
        self.write("a.yaml", fragment())
        self.write("b.yaml", fragment())
        self.assert_code("migration_identity_ambiguous", self.migrate)
        (self.project / "b.yaml").write_text("schema_version: invented/v0\nid: x\n", encoding="utf-8")
        self.assert_code("migration_schema_unsupported", self.migrate)
        (self.project / "b.yaml").write_text("id: one\nid: two\nschema_version: continuity-fragment/v0\n", encoding="utf-8")
        self.assert_code("migration_input_invalid", self.migrate)
        self.assertEqual([], self.register.list_records("pilot"))

    def test_unknown_fields_missing_scope_and_missing_docs_do_not_commit(self):
        self.write("a.yaml", fragment(entity_id=UUID_RECORD))
        self.assert_code("migration_schema_invalid", self.migrate)
        self.write("a.yaml", fragment())
        self.assert_code("migration_scope_required", lambda: migrate_v0(self.register, "pilot", ["a.yaml"], scope=""))
        self.write("b.yaml", fragment("spec.second", evidence=[{"type": "file", "ref": "missing.md"}]))
        self.assert_code("source_missing", self.migrate)
        self.assertEqual([], self.register.list_records("pilot"))

    def test_manual_edits_and_existing_unrelated_uuid_are_not_overwritten(self):
        self.write("a.yaml", fragment(UUID_RECORD))
        result = self.migrate()
        saved = self.register.get(UUID_RECORD)
        edited = copy.deepcopy(saved)
        edited["record_surface"]["current_state"] = "担当が修正した現行契約。"
        self.register.put(edited, project_id="pilot", expected_revision=1)
        self.assert_code("migration_record_modified", self.migrate)
        self.assertEqual("担当が修正した現行契約。", self.register.get(UUID_RECORD)["record_surface"]["current_state"])

    def test_existing_uuid_without_migration_provenance_cannot_be_adopted(self):
        self.register.put({"entity_id": UUID_RECORD, "label": "既存の正本", "kind": "specification", "record_surface": surface()},
                          project_id="pilot")
        before = self.register.export_data()
        self.write("a.yaml", fragment(UUID_RECORD))
        self.assert_code("migration_identity_conflict", self.migrate)
        self.assertEqual(before, self.register.export_data())

    def test_uuid_reference_case_is_identity_not_display_label(self):
        self.write("a.yaml", fragment())
        self.write("b.yaml", fragment(UUID_RECORD))
        self.write("r.yaml", relation(target="呼称だけ異なる・" + UUID_RECORD.upper()))
        result = self.migrate()
        mapping = {item["legacy_id"]: item["entity_id"] for item in result["mapping"]}
        self.assertEqual(UUID_RECORD, self.register.get(mapping["spec.save"])["relations"][0]["ref"])

    def test_removed_debt_is_reported_and_does_not_silently_close_existing_debt(self):
        items = [{"id": name, "kind": "missing", "summary": "未解決", "impact": "再開を阻む", "next_action": "調べる", "status": "open"}
                 for name in ("debt.one", "debt.two")]
        original = {"schema_version": "continuity-debt/v0", "task": "再開", "recorded_at": WHEN, "items": items}
        self.write("d.yaml", original)
        result = self.migrate()
        mapping = {item["legacy_id"]: item["entity_id"] for item in result["mapping"]}
        self.write("d.yaml", dict(original, items=[items[0]]))
        repeated = self.migrate()
        self.assertEqual("open", self.register.get(mapping["debt.two"])["status"])
        self.assertTrue(any(item["legacy_id"] == "debt.two" and item["reason"] ==
                            "legacy_identity_removed_from_source_existing_revision_retained" for item in repeated["unresolved"]))

    def test_commit_failure_rolls_back_every_record(self):
        self.write("a.yaml", fragment())
        self.write("b.yaml", fragment("spec.second"))
        before = self.register.export_data()
        insert = self.register._insert_record

        def fail_after_write(connection, record):
            insert(connection, record)
            raise sqlite3.OperationalError("injected migration storage failure")

        with patch.object(self.register, "_insert_record", side_effect=fail_after_write):
            self.assert_code("store_error", self.migrate)
        self.assertEqual(before, self.register.export_data())

    def test_node_folio_atlas_view_and_activation_surfaces_remain_literal(self):
        node = {"schema_version": "continuity-node/v0", "id": "node.project", "kind": "project", "status": "active",
                "scope": "original/node", "summary": "旧時点の全体", **surface()}
        folio = {"schema_version": "continuity-folio/v0", "id": "folio.one", "title": "旧Folio", "status": "active",
                 "generated_at": WHEN, "atlas_ref": "atlas.one", "target": {"kind": "repository", "ref": "/old/root", "name": "old"},
                 "record_surface": surface(), "attachments": [], "freshness": {"last_checked": None, "stale_when": []},
                 "generation": {"mode": "manual", "source_batch_ref": None, "review_status": "provisional"}}
        atlas = {"schema_version": "continuity-atlas/v0", "id": "atlas.one", "title": "旧Atlas", "status": "draft",
                 "generated_at": WHEN, "purpose": "旧資料集合", "scope": {"kind": "project", "ref": "old", "summary": "旧範囲"},
                 "record_surface": surface(), "folio_refs": ["folio.one"], "source_batch_ref": None}
        view = {"schema_version": "continuity-view/v0", "id": "view.one", "kind": "view", "status": "draft", "purpose": "旧読取面",
                "scope": "original/view", "entry_node": "node.project", "node_refs": ["node.project"], "relation_refs": [], **surface()}
        decision = {"schema_version": "activation-decision-record/v0", "decision_id": "activation.pending", "decision_owner": "human",
                    "selected_path": None, "decision_status": "pending", "basis": ["spec.md"], "commands_to_run": [],
                    "commands_executed": False, "post_activation_checks": [], "rollback": [], "residual_risk": ["未実行"],
                    "record_surface": surface(), "evidence": [], "pending_decision": True, "error": None}
        for name, record in (("n.yaml", node), ("f.yaml", folio), ("a.yaml", atlas), ("v.yaml", view), ("d.yaml", decision)):
            self.write(name, record)
        result = self.migrate()
        mapping = {item["legacy_id"]: item for item in result["mapping"]}
        self.assertEqual("draft", mapping["node.project"]["status"])
        self.assertEqual("draft", mapping["folio.one"]["status"])
        self.assertEqual("open", mapping["activation.pending"]["status"])
        saved = self.register.get(mapping["activation.pending"]["entity_id"])
        self.assertTrue(json.loads(saved["body"])["legacy"]["pending_decision"])
        self.assertEqual("根拠は旧版のもの", saved["record_surface"]["current_state"])
        self.assertEqual("explicit/fallback", self.register.get(mapping["atlas.one"]["entity_id"])["scope"])

    def test_explicit_file_evidence_without_extension_is_snapshotted(self):
        (self.project / "LICENSE").write_text("Retain this exact license.\n", encoding="utf-8")
        original = fragment(evidence=[{"type": "file", "ref": "LICENSE"}])
        self.write("fragment.yaml", original)
        first = self.migrate()
        saved = self.register.get(first["mapping"][0]["entity_id"])
        snapshots = {item["path"]: item for item in saved["evidence"]}
        self.assertEqual("Retain this exact license.\n", snapshots["LICENSE"]["text"])
        self.assertIn("LICENSE", saved["record_surface"]["detail_refs"])
        self.assertEqual(original, json.loads(saved["body"])["legacy"])
        self.assertEqual(1, self.migrate()["unchanged"])
        (self.project / "LICENSE").unlink()
        self.assertEqual("Retain this exact license.\n", self.register.get(saved["entity_id"])["evidence"][1]["text"])

    def test_missing_explicit_file_without_extension_rejects_whole_batch(self):
        self.write("a.yaml", fragment("spec.valid"))
        self.write("b.yaml", fragment("spec.missing", evidence=[{"type": "file", "ref": "MISSING"}]))
        before = self.register.export_data()
        self.assert_code("source_missing", self.migrate)
        self.assertEqual(before, self.register.export_data())

    def test_explicit_nonfile_and_unknown_evidence_kinds_preserve_meaning(self):
        for kind, ref, expected_paths in (
            ("command", "python scripts/verify.py", ["fragment.yaml"]),
            ("url", "www.example.test/review.md", ["fragment.yaml"]),
            ("custom-evidence", "spec.md", ["fragment.yaml", "spec.md"]),
            ("doc", "spec.md", ["fragment.yaml", "spec.md"]),
        ):
            with self.subTest(kind=kind):
                original = fragment("spec." + kind, evidence=[{"type": kind, "ref": ref}])
                self.write("fragment.yaml", original)
                result = self.migrate()
                saved = self.register.get(result["mapping"][0]["entity_id"])
                self.assertEqual(expected_paths, [item["path"] for item in saved["evidence"]])
                self.assertIn(ref, saved["record_surface"]["detail_refs"])
                self.assertEqual(original, json.loads(saved["body"])["legacy"])

    def test_command_attachment_is_preserved_without_reading_its_duplicate_detail_ref(self):
        command = "python scripts/verify.py"
        original = {"schema_version": "continuity-folio/v0", "id": "folio.command", "title": "旧Folio", "status": "active",
                    "generated_at": WHEN, "atlas_ref": "atlas.one", "target": {"kind": "repository", "ref": "/old/root", "name": "old"},
                    "record_surface": dict(surface(), detail_refs=[command, "spec.md"]),
                    "attachments": [{"kind": "command", "ref": command, "summary": "未実行の検証コマンド"}],
                    "freshness": {"last_checked": None, "stale_when": []},
                    "generation": {"mode": "manual", "source_batch_ref": None, "review_status": "provisional"}}
        self.write("folio.yaml", original)
        result = self.migrate()
        saved = self.register.get(result["mapping"][0]["entity_id"])
        self.assertEqual(["folio.yaml", "spec.md"], [item["path"] for item in saved["evidence"]])
        self.assertIn(command, saved["record_surface"]["detail_refs"])
        self.assertEqual(original, json.loads(saved["body"])["legacy"])

    def test_activation_retains_declared_file_as_evidence(self):
        node = {"schema_version": "continuity-node/v0", "id": "node.project", "kind": "project", "status": "active",
                "scope": "original/node", "summary": "旧時点の全体", **surface()}
        folio = {"schema_version": "continuity-folio/v0", "id": "folio.one", "title": "旧Folio", "status": "active",
                 "generated_at": WHEN, "atlas_ref": "atlas.one", "target": {"kind": "repository", "ref": "/old/root", "name": "old"},
                 "record_surface": surface(), "attachments": [], "freshness": {"last_checked": None, "stale_when": []},
                 "generation": {"mode": "manual", "source_batch_ref": None, "review_status": "provisional"}}
        atlas = {"schema_version": "continuity-atlas/v0", "id": "atlas.one", "title": "旧Atlas", "status": "draft",
                 "generated_at": WHEN, "purpose": "旧資料集合", "scope": {"kind": "project", "ref": "old", "summary": "旧範囲"},
                 "record_surface": surface(), "folio_refs": ["folio.one"], "source_batch_ref": None}
        view = {"schema_version": "continuity-view/v0", "id": "view.one", "kind": "view", "status": "draft", "purpose": "旧読取面",
                "scope": "original/view", "entry_node": "node.project", "node_refs": ["node.project"], "relation_refs": [], **surface()}
        decision = {"schema_version": "activation-decision-record/v0", "decision_id": "activation.pending", "decision_owner": "human",
                    "selected_path": None, "decision_status": "pending", "basis": ["spec.md"], "commands_to_run": [],
                    "commands_executed": False, "post_activation_checks": [], "rollback": [], "residual_risk": ["未実行"],
                    "record_surface": surface(), "evidence": [{"evidence_source": "LICENSE", "acquired_at": WHEN,
                        "evidence_kind": "file", "summary": "許諾根拠", "inference_status": "confirmed"}],
                    "pending_decision": True, "error": None}
        (self.project / "LICENSE").write_text("Original license terms.\n", encoding="utf-8")
        for name, record in (("n.yaml", node), ("f.yaml", folio), ("a.yaml", atlas), ("v.yaml", view), ("d.yaml", decision)):
            self.write(name, record)
        result = self.migrate()
        mapping = {item["legacy_id"]: item for item in result["mapping"]}
        self.assertEqual("draft", mapping["node.project"]["status"])
        self.assertEqual("draft", mapping["folio.one"]["status"])
        self.assertEqual("open", mapping["activation.pending"]["status"])
        saved = self.register.get(mapping["activation.pending"]["entity_id"])
        self.assertTrue(json.loads(saved["body"])["legacy"]["pending_decision"])
        self.assertEqual("Original license terms.\n", next(item["text"] for item in saved["evidence"] if item["path"] == "LICENSE"))
        self.assertEqual("根拠は旧版のもの", saved["record_surface"]["current_state"])
        self.assertEqual("explicit/fallback", self.register.get(mapping["atlas.one"]["entity_id"])["scope"])


if __name__ == "__main__":
    unittest.main()

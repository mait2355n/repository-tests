"""Maintenance use cases: sparse edits must preserve unrequested information."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import copy
import jsonschema

from continuity_concentrator.service import invoke
from continuity_concentrator.register import Register

RID = "31000000-0000-4000-8000-000000000001"
OTHER = "31000000-0000-4000-8000-000000000002"
MISSING = "31000000-0000-4000-8000-000000000099"


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "sources"
        self.root.mkdir()
        self.source = self.root / "規則.py"
        self.source.write_text("LIMIT = 2\n", encoding="utf-8")
        self.store = self.base / "store"
        self.call("init")
        self.call("project_add", project_id="case", root=str(self.root))
        self.call("capture", project_id="case", record={
            "entity_id": RID, "label": "回数制限", "kind": "source", "required": True,
            "record_surface": {"context": "再試行回数", "current_state": "上限2回。" * 100,
                               "action": "第三回を拒む。", "detail_refs": ["規則.py"]},
            "body": "KEEP_BODY", "contracts": ["KEEP_CONTRACT"], "tags": ["retry"],
            "origin": {"kind": "file", "path": "規則.py"},
            "evidence": [{"path": "規則.py"}], "author": "case-author"})
        self.before = Register(self.store).get(RID, project_id="case")

    def call(self, op, error=None, **args):
        value = invoke(self.store, op, args)
        if error:
            self.assertFalse(value["ok"], value)
            self.assertEqual(value["error"]["code"], error, value)
        else:
            self.assertTrue(value["ok"], value)
        return value["data"] if not error else value

    def update(self, patch_value=None, **kw):
        return self.call("update", project_id="case", ref=RID, expected_revision=1,
                         patch={} if patch_value is None else patch_value, **kw)

    def test_index_preserves_ranking_but_omits_explanation(self):
        full = self.call("search", project_id="case", query="retry")
        index = self.call("search", project_id="case", query="retry", view="index", max_bytes=1000)
        for key in ("entity_id", "score", "selection_reason", "revision"):
            self.assertEqual(index["results"][0][key], full["results"][0][key])
        self.assertEqual(index["results"][0]["context"], "再試行回数")
        self.assertNotIn("record_surface", index["results"][0])
        self.assertNotIn("第三回", json.dumps(index, ensure_ascii=False))
        self.call("search", project_id="case", query="retry", max_bytes=1000, error="budget_too_small")
        self.call("search", project_id="case", view="all", error="invalid_argument")

    def test_sparse_edit_preserves_all_omitted_fields_and_history(self):
        result = self.update({"record_surface": {"action": "上限の変更を検証する。"}})
        self.assertEqual(result["record"]["revision"], 2)
        after = Register(self.store).get(RID, project_id="case")
        for key in self.before:
            if key not in {"revision", "updated_at", "record_surface"}:
                self.assertEqual(after[key], self.before[key], key)
        self.assertEqual(after["record_surface"]["current_state"], self.before["record_surface"]["current_state"])
        self.assertEqual(Register(self.store).get(RID, project_id="case", revision=1), self.before)
        self.update({"body": "bad"}, error="revision_conflict")
        self.assertEqual(Register(self.store).get(RID, project_id="case"), after)

    def test_noop_and_explicit_clear(self):
        self.assertEqual(self.update()["record"]["revision"], 1)
        self.update({"contracts": []})
        self.assertEqual(Register(self.store).get(RID)["contracts"], [])

    def test_identity_metadata_and_malformed_patches_rejected(self):
        for patch_value in ({"entity_id": OTHER}, {"project_id": "x"}, {"revision": 2},
                            {"schema_version": "x"}, {"record_surface": {"unknown": "x"}}, [],
                            {"evidence": [{"path": "規則.py"}]}):
            with self.subTest(patch=patch_value):
                result = invoke(self.store, "update", {"project_id": "case", "ref": RID,
                    "expected_revision": 1, "patch": patch_value})
                self.assertFalse(result["ok"], result)
                self.assertEqual(Register(self.store).get(RID), self.before)
        self.call("update", project_id="case", ref=RID, patch={}, error="invalid_argument")

    def test_diff_observation_then_reviewed_refresh(self):
        self.source.write_text("LIMIT = 3\n", encoding="utf-8")
        diff = self.call("source_changes", project_id="case", refs=[RID, MISSING])
        self.assertEqual(diff["schema_version"], "continuity-source-changes/v1")
        self.assertEqual(diff["missing"], [MISSING])
        source = diff["sources"][0]
        self.assertEqual(source["status"], "changed")
        self.assertIn("-LIMIT = 2", source["diff"]["text"])
        self.assertIn("+LIMIT = 3", source["diff"]["text"])
        self.update({"record_surface": {"current_state": "上限3回。"}}, refresh_evidence=True,
                    expected_source_hashes={source["path"]: source["current_sha256"]})
        after = Register(self.store).get(RID)
        self.assertEqual(after["evidence"][0]["text"], "LIMIT = 3\n")
        self.assertEqual(after["body"], "KEEP_BODY")
        self.assertEqual(after["origin"], self.before["origin"])
        self.assertEqual(self.call("source_changes", project_id="case", refs=[RID])["sources"][0]["status"], "current")

    def test_refresh_requires_exact_observed_hash_coverage_and_no_intervening_change(self):
        for hashes in (None, {}, {"規則.py": "0" * 64}, {"規則.py": "bad"},
                       {"規則.py": self.before["evidence"][0]["sha256"], "extra": "0" * 64}):
            result = invoke(self.store, "update", {"project_id": "case", "ref": RID,
                "expected_revision": 1, "patch": {}, "refresh_evidence": True,
                "expected_source_hashes": hashes})
            self.assertFalse(result["ok"], result)
            self.assertEqual(Register(self.store).get(RID), self.before)
        hashes = {"規則.py": self.before["evidence"][0]["sha256"]}
        self.source.write_text("LIMIT = 99\n", encoding="utf-8")
        self.update(refresh_evidence=True, expected_source_hashes=hashes, error="source_changed")
        self.update(expected_source_hashes=hashes, error="invalid_argument")
        self.assertEqual(Register(self.store).get(RID), self.before)

    def test_current_refresh_is_noop_and_patch_cannot_sneak_path_only_snapshot(self):
        hashes = {"規則.py": self.before["evidence"][0]["sha256"]}
        self.assertEqual(self.update(refresh_evidence=True, expected_source_hashes=hashes)["record"]["revision"], 1)

    def test_relation_revision_is_explicit_and_omitted_edges_survive(self):
        relation = {"type": "depends_on", "ref": OTHER}
        self.update({"relations": [relation]}, error="invalid_argument")
        self.update({"relations": [{**relation, "revision": None}]})
        self.call("update", project_id="case", ref=RID, expected_revision=2,
                  patch={"tags": ["updated"]})
        self.assertEqual(Register(self.store).get(RID)["relations"], [{**relation, "revision": None}])

    def test_refresh_preserves_distinct_observations_of_identical_bytes(self):
        second = copy.deepcopy(self.before["evidence"][0])
        second["observed_at"] = "2020-01-01T00:00:00+00:00"
        record = copy.deepcopy(self.before)
        record.update(entity_id=OTHER, kind="note", origin=None,
                      evidence=[record["evidence"][0], second])
        self.call("capture", project_id="case", record=record)
        before = Register(self.store).get(OTHER)
        response = self.call("update", project_id="case", ref=OTHER, expected_revision=1,
            patch={}, refresh_evidence=True,
            expected_source_hashes={"規則.py": second["sha256"]})
        self.assertEqual(response["record"]["revision"], 1)
        self.assertEqual(Register(self.store).get(OTHER), before)

    def test_source_schema_rejects_lost_disclosure_and_partial_diff(self):
        path = Path(__file__).resolve().parents[1] / "docs/schemas/continuity-source-changes-v1.schema.json"
        schema = json.loads(path.read_text())
        self.source.write_text("LIMIT = 5\n", encoding="utf-8")
        response = self.call("source_changes", project_id="case", refs=[RID])
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(response, schema)
        for field in ("owners", "diff", "expected_sha256"):
            damaged = copy.deepcopy(response)
            del damaged["sources"][0][field]
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(damaged, schema)
        damaged = copy.deepcopy(response)
        damaged["sources"][0]["diff"] = None
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(damaged, schema)

    def test_concurrent_record_edit_rejected_at_commit(self):
        original_put = Register.put_many
        def competing_write(register, payloads, **kwargs):
            competing = dict(self.before, body="other writer")
            original_put(register, [competing], project_id="case", expected_revisions={RID: 1})
            return original_put(register, payloads, **kwargs)
        with patch.object(Register, "put_many", competing_write):
            self.update({"body": "loser"}, error="revision_conflict")
        self.assertEqual(Register(self.store).get(RID)["body"], "other writer")

    def test_refresh_rechecks_source_after_insert_and_rolls_back(self):
        self.source.write_text("LIMIT = 3\n", encoding="utf-8")
        observed = hashlib.sha256(self.source.read_bytes()).hexdigest()
        original_insert = Register._insert_record

        def source_changes_after_insert(connection, record):
            original_insert(connection, record)
            self.source.write_text("LIMIT = 99\n", encoding="utf-8")

        with patch.object(Register, "_insert_record", staticmethod(source_changes_after_insert)):
            self.update({"record_surface": {"current_state": "上限3回。"}},
                        refresh_evidence=True, expected_source_hashes={"規則.py": observed},
                        error="source_changed")
        self.assertEqual(Register(self.store).get(RID), self.before)
        self.assertEqual(Register(self.store).history(RID), [self.before])
        self.assertEqual(self.source.read_text(encoding="utf-8"), "LIMIT = 99\n")

    def test_refresh_rechecks_project_root_binding_at_commit(self):
        relocated = self.base / "relocated"
        relocated.mkdir()
        (relocated / "規則.py").write_text("LIMIT = 99\n", encoding="utf-8")
        observed = self.before["evidence"][0]["sha256"]
        original_put = Register.put

        def root_changes_before_write(register, *args, **kwargs):
            register.relocate_project("case", relocated, expected_root=str(self.root.resolve()))
            return original_put(register, *args, **kwargs)

        with patch.object(Register, "put", root_changes_before_write):
            self.update({"body": "This correction observed the previous project root."},
                        refresh_evidence=True, expected_source_hashes={"規則.py": observed},
                        error="source_changed")
        self.assertEqual(Register(self.store).get(RID), self.before)
        self.assertEqual(Register(self.store).history(RID), [self.before])
        self.assertEqual(Register(self.store).project("case")["root"], str(relocated.resolve()))

    def test_noop_refresh_rechecks_missing_source_before_commit(self):
        observed = self.before["evidence"][0]["sha256"]
        original_check = Register._check_source_locators

        def source_disappears_before_commit(records):
            original_check(records)
            self.source.unlink()

        with patch.object(Register, "_check_source_locators", staticmethod(source_disappears_before_commit)):
            result = self.update(refresh_evidence=True,
                                 expected_source_hashes={"規則.py": observed}, error="source_changed")
        self.assertEqual(result["error"]["detail"]["cause"], "source_missing")
        self.assertEqual(Register(self.store).get(RID), self.before)
        self.assertEqual(Register(self.store).history(RID), [self.before])

    def test_refresh_checks_new_evidence_against_frozen_expectations(self):
        extra = self.root / "extra.py"
        extra.write_text("VALUE = 1\n", encoding="utf-8")
        extra_observed = hashlib.sha256(extra.read_bytes()).hexdigest()
        expectations = {"規則.py": self.before["evidence"][0]["sha256"], "extra.py": extra_observed}
        original_insert = Register._insert_record

        def new_evidence_changes_after_insert(connection, record):
            original_insert(connection, record)
            extra.write_text("VALUE = 2\n", encoding="utf-8")
            expectations["extra.py"] = hashlib.sha256(extra.read_bytes()).hexdigest()

        with patch.object(Register, "_insert_record", staticmethod(new_evidence_changes_after_insert)):
            result = self.update({"evidence": [{"path": "規則.py"}, {"path": "extra.py"}]},
                                 refresh_evidence=True, expected_source_hashes=expectations,
                                 error="source_changed")
        self.assertEqual(result["error"]["detail"]["path"], "extra.py")
        self.assertEqual(result["error"]["detail"]["expected_sha256"], extra_observed)
        self.assertEqual(Register(self.store).get(RID), self.before)
        self.assertEqual(Register(self.store).history(RID), [self.before])

    def test_diff_filter_budget_and_missing_source(self):
        filtered = self.call("source_changes", project_id="case", refs=[RID], paths=["missing.py"])
        self.assertEqual(filtered["sources"], [])
        self.assertEqual(filtered["missing_paths"], ["missing.py"])
        self.assertEqual(filtered["records"][0]["unobserved_evidence_count"], 1)
        self.call("source_changes", project_id="case", refs=[RID], max_bytes=512, error="budget_too_small")
        self.source.unlink()
        missing = self.call("source_changes", project_id="case", refs=[RID])
        self.assertEqual(missing["sources"][0]["status"], "missing")
        self.assertIsNone(missing["sources"][0]["diff"])
        self.call("source_changes", project_id="case", refs=[], error="invalid_argument")

    def test_display_reference_wins_over_another_records_handle_only_on_reads(self):
        self.call("capture", project_id="case", record={
            "entity_id": OTHER, "kind": "note", "label": "凡例",
            "record_surface": self.before["record_surface"]})
        register = Register(self.store)
        handle = register.handle(OTHER)
        self.update({"label": handle})
        change = self.call("source_changes", project_id="case", refs=[RID])
        ref = change["records"][0]["ref"]
        self.assertEqual(ref, handle + "・" + RID)
        self.assertEqual(self.call("read", project_id="case", ref=handle)["record"]["entity_id"], OTHER)
        self.assertEqual(self.call("read", project_id="case", ref=ref, revision=1)["record"], self.before)
        for full in (ref, "@地図・凡例・" + RID):
            with self.subTest(full=full):
                self.assertEqual(self.call("read", project_id="case", ref=full)["record"]["entity_id"], RID)
                history = self.call("history", project_id="case", ref=full)["revisions"]
                self.assertEqual([item["revision"] for item in history], [1, 2])
                resolved = self.call("resolve", project_id="case", refs=[full, handle], fields=["entity_id"])
                self.assertEqual(resolved["results"], [{"entity_id": RID}, {"entity_id": OTHER}])
                bundle = self.call("bundle", project_id="case", refs=[full], task="凡例を選ぶ")
                self.assertEqual(bundle["manifest"]["missing"], [])
                self.assertEqual(self.call("source_changes", project_id="case", refs=[full])["missing"], [])
        self.call("update", project_id="case", ref=ref, expected_revision=2,
                  patch={"label": "別名"}, error="reference_invalid")
        self.assertEqual(register.get(RID)["label"], handle)
        self.assertEqual(register.get(OTHER)["revision"], 1)

    def test_display_reference_retains_project_boundary_and_does_not_fall_back_to_handle(self):
        self.call("project_add", project_id="atlas", root=str(self.root))
        handle = Register(self.store).handle(RID)
        for op in ("read", "history"):
            with self.subTest(op=op):
                self.call(op, project_id="case", ref=handle + "・" + MISSING, error="record_not_found")
                self.call(op, project_id="atlas", ref=handle + "・" + RID, error="record_project_conflict")
                self.call(op, project_id="case", ref=handle + "・" + RID + "・x", error="reference_invalid")
        refs = [handle + "・", handle + "・" + MISSING]
        self.assertEqual(self.call("resolve", project_id="case", refs=refs)["missing"], refs)

    def test_real_cli_index_diff_and_update(self):
        def cli(*args):
            proc = subprocess.run([sys.executable, "-m", "continuity_concentrator.cli", *args,
                "--store", str(self.store), "--project", "case"], cwd=self.base,
                capture_output=True, env=dict(os.environ))
            value = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, value)
            return value["data"]
        self.assertEqual(cli("search", "--view", "index")["results"][0]["entity_id"], RID)
        self.source.write_text("LIMIT = 4\n", encoding="utf-8")
        source = cli("source-changes", RID, "--path", "規則.py")["sources"][0]
        patch_file = self.base / "patch.json"
        patch_file.write_text(json.dumps({"record_surface": {"current_state": "上限4回。"}}))
        hash_file = self.base / "hashes.json"
        hash_file.write_text(json.dumps({"規則.py": source["current_sha256"]}))
        self.assertEqual(cli("update", RID, "--expect", "1", "--file", str(patch_file),
            "--refresh-evidence", "--expected-sources", str(hash_file))["record"]["revision"], 2)
        self.assertEqual(Register(self.store).get(RID)["body"], "KEEP_BODY")

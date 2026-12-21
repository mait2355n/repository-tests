from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from continuity_concentrator.service import invoke


SPEC = "10000000-0000-4000-8000-000000000001"
DECISION = "10000000-0000-4000-8000-000000000002"
DEBT = "10000000-0000-4000-8000-000000000003"
OTHER = "10000000-0000-4000-8000-000000000004"
UNKNOWN = "10000000-0000-4000-8000-000000000005"


def wire_size(value):
    # Public contract's independent byte oracle; deliberately not json_bytes.
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8"))


def authored(rid, kind, state, *, status="confirmed", required=False, evidence="設計.md", **kw):
    return {"entity_id": rid, "label": "認証" if kind != "debt" else "認証の残件", "kind": kind,
            "status": status, "required": required, "scope": "auth",
            "record_surface": {"context": "認証機構の継続", "current_state": state,
                               "action": "認証期限の境界試験を追加する", "detail_refs": [evidence]},
            "author": "test-author", "evidence": [{"path": evidence}], **kw}


class ContinuityServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.project = self.base / "project"
        self.project.mkdir()
        self.source = self.project / "設計.md"
        self.source.write_text("仕様: 認証期限は30分。\n判断: 再認証で延長。\n残件: 境界試験。\n", encoding="utf-8")
        (self.project / "stable.md").write_text("The adapter depends on the policy.\n", encoding="utf-8")
        self.store = self.base / "store"
        self.call("init")
        self.call("project_add", project_id="demo", root=str(self.project))

    def call(self, operation, **args):
        result = invoke(self.store, operation, args)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def capture(self, record, **extra):
        return self.call("capture", project_id="demo", record=record, **extra)["records"][0]

    def seed(self):
        self.capture(authored(SPEC, "specification", "認証期限は30分。", required=True, contracts=["期限を超えた認証を受け付けない。"]))
        self.capture(authored(DECISION, "decision", "再認証で延長する。黙った延長案は棄却。", relations=[{"type": "depends_on", "ref": SPEC}]))
        self.capture(authored(DEBT, "debt", "期限ちょうどの挙動は未確認。", status="open"))

    def bundle(self, **extra):
        return self.call("bundle", project_id="demo", task="認証境界の実装を再開", **extra)

    def assert_recovery_facts(self, data):
        records = {r["entity_id"]: r for r in data["records"]}
        self.assertEqual(records[SPEC]["record_surface"]["current_state"], "認証期限は30分。")
        self.assertIn("期限を超えた認証を受け付けない。", records[SPEC]["contracts"])
        self.assertIn("黙った延長案は棄却", records[DECISION]["record_surface"]["current_state"])
        self.assertEqual(data["manifest"]["debt"][0]["ref"], DEBT)
        self.assertIn("未確認", data["manifest"]["debt"][0]["current_state"])

    def test_authored_facts_and_debt_survive_recovery(self):
        self.seed()
        data = self.bundle(query="認証", required_kinds=["specification", "decision", "debt"])
        self.assert_recovery_facts(data)
        self.assertNotIn("text", data["records"][0]["evidence"][0])
        self.assertEqual(data["records"][0]["author"], "test-author")
        # Detection challenge: the independent oracle must reject a polished
        # bundle with its constraint or unresolved item removed.
        bad = copy.deepcopy(data)
        next(r for r in bad["records"] if r["entity_id"] == SPEC)["contracts"] = []
        with self.assertRaises(AssertionError):
            self.assert_recovery_facts(bad)
        bad = copy.deepcopy(data)
        bad["manifest"]["debt"][0]["current_state"] = "確認済み"
        with self.assertRaises(AssertionError):
            self.assert_recovery_facts(bad)

    def test_lifecycle_corrects_debt_without_erasing_history(self):
        self.seed()
        original = self.call("read", project_id="demo", ref=DEBT)["record"]
        updated = copy.deepcopy(original)
        updated["status"] = "resolved"
        updated["record_surface"]["current_state"] = "境界試験を追加し、期限ちょうどを拒否する。"
        self.capture(updated, expected_revision=1)
        data = self.bundle(query="認証")
        self.assertEqual(data["manifest"]["debt"], [])
        self.assertEqual(self.call("read", project_id="demo", ref=DEBT, revision=1)["record"], original)
        self.assertEqual([r["revision"] for r in self.call("history", project_id="demo", ref=DEBT)["revisions"]], [1, 2])

    def test_hash_change_with_preserved_mtime_propagates_and_read_refuses(self):
        self.capture(authored(SPEC, "specification", "認証期限は30分。"))
        self.capture(authored(DECISION, "decision", "認証設計に依存。", evidence="stable.md", relations=[{"type": "depends_on", "ref": SPEC}]))
        before = self.source.stat()
        self.source.write_text(self.source.read_text().replace("30", "60"), encoding="utf-8")
        os.utime(self.source, ns=(before.st_atime_ns, before.st_mtime_ns))
        data = self.bundle(refs=[DECISION])
        stale = {r["ref"]: r for r in data["manifest"]["stale_candidates"]}
        self.assertIn(SPEC, stale)
        self.assertIn(DECISION, stale)
        self.assertIn(SPEC, stale[DECISION]["dependency_stale"])
        result = invoke(self.store, "read", {"project_id": "demo", "ref": SPEC, "evidence_index": 0})
        self.assertFalse(result["ok"])
        current = self.call("read", project_id="demo", ref=SPEC, evidence_index=0, allow_changed=True)
        self.assertIn("60分", current["source"]["text"])
        stored = self.call("read", project_id="demo", ref=SPEC)["record"]
        self.assertIn("30分", stored["evidence"][0]["text"])

    def test_mtime_only_does_not_mark_content_stale(self):
        self.capture(authored(SPEC, "specification", "認証期限は30分。"))
        s = self.source.stat()
        os.utime(self.source, ns=(s.st_atime_ns, s.st_mtime_ns + 2_000_000_000))
        self.assertEqual(self.bundle(refs=[SPEC])["manifest"]["stale_candidates"], [])

    def test_missing_source_is_not_a_current_fact(self):
        self.capture(authored(SPEC, "specification", "認証期限は30分。"))
        self.source.unlink()
        data = self.bundle(refs=[SPEC])
        self.assertEqual(data["manifest"]["stale_candidates"][0]["evidence"][0]["status"], "missing")
        self.assertIn("stale_candidates", data["read_elision"]["active_reasons"])

    def test_restore_without_original_root_keeps_recovery_surface(self):
        self.seed()
        saved = self.call("export")
        moved = self.base / "unbound-project"
        self.project.rename(moved)
        restored = self.base / "restored-store"
        self.assertTrue(invoke(restored, "init")["ok"])
        self.assertTrue(invoke(restored, "restore", {"backup": saved})["ok"])
        response = invoke(restored, "bundle", {"project_id": "demo", "task": "resume", "scope": "auth"})
        self.assertTrue(response["ok"], response)
        self.assert_recovery_facts(response["data"])
        self.assertEqual(response["data"]["read_elision"]["status"], "partial")
        for item in response["data"]["manifest"]["stale_candidates"]:
            self.assertEqual(item["evidence"][0]["reason"], "source_root_invalid")
        self.assertTrue(invoke(restored, "check", {"project_id": "demo"})["ok"])
        self.assertTrue(invoke(restored, "read", {"project_id": "demo", "ref": SPEC, "evidence_index": 0, "stored_source": True})["ok"])
        # A replacement symlink must not silently rebind the restored project.
        self.project.symlink_to(moved, target_is_directory=True)
        live = invoke(restored, "read", {"project_id": "demo", "ref": SPEC, "evidence_index": 0})
        self.assertEqual(live["error"]["code"], "source_root_invalid")

    def test_long_source_locator_is_preserved_with_bounded_display_label(self):
        rel = "/".join(["a" * 180, "b" * 180, "c" * 150 + ".md"])
        path = self.project / rel
        path.parent.mkdir(parents=True)
        path.write_text("Required long-path source\n")
        imported = self.call("ingest", project_id="demo", patterns=[rel])["records"][0]
        self.assertLessEqual(len(imported["label"]), 500)
        saved = self.call("read", project_id="demo", ref=imported["entity_id"])["record"]
        self.assertEqual(saved["origin"]["path"], rel)
        self.assertEqual(saved["evidence"][0]["path"], rel)

    def test_missing_ids_kinds_and_unknown_queries_are_visible(self):
        self.capture(authored(SPEC, "specification", "認証期限は30分。"))
        data = self.bundle(query="nonexistent-quantum", refs=[UNKNOWN], required_kinds=["decision"])
        self.assertEqual(data["records"], [])
        self.assertEqual(data["read_elision"]["status"], "not_supported")
        self.assertEqual({m["reason"] for m in data["manifest"]["missing"]}, {"explicit_reference_not_found", "no_matching_records", "required_kind_missing"})

    def test_duplicate_labels_resolve_by_uuid_not_label(self):
        self.capture(authored(SPEC, "specification", "認証期限は30分。"))
        self.capture(authored(OTHER, "specification", "別サービスは認証期限15分。"))
        result = self.call("resolve", project_id="demo", refs=["違う表示名・" + SPEC, OTHER], fields=["entity_id", "record_surface"])
        self.assertEqual([r["entity_id"] for r in result["results"]], [SPEC, OTHER])
        self.assertFalse(invoke(self.store, "resolve", {"project_id": "demo", "refs": ["認証"]})["ok"])

    def test_scope_required_contracts_cannot_be_dropped(self):
        self.seed()
        data = self.bundle(query="totally-unrelated", scope="auth/session")
        self.assertEqual([r["entity_id"] for r in data["records"]], [SPEC])
        error = invoke(self.store, "bundle", {"project_id": "demo", "task": "再開", "scope": "auth", "max_bytes": 512})
        self.assertFalse(error["ok"])
        self.assertEqual(error["error"]["code"], "budget_too_small")

    def test_full_wire_budget_and_omitted_context(self):
        self.seed()
        self.capture(authored(OTHER, "note", "認証の背景" + "長い背景。" * 900, status="draft"))
        result = invoke(self.store, "bundle", {"project_id": "demo", "task": "認証再開", "max_bytes": 13000})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["budget"]["used_bytes"], wire_size(result))
        self.assertLessEqual(wire_size(result), 13000)
        self.assertTrue(result["data"]["manifest"]["omitted"])
        self.assertIn("omitted_context", result["data"]["read_elision"]["active_reasons"])
        self.assertIn(SPEC, {r["entity_id"] for r in result["data"]["records"]})
        self.assertEqual(result["data"]["manifest"]["debt"][0]["ref"], DEBT)

    def test_capture_batch_failure_is_all_or_nothing(self):
        result = invoke(self.store, "capture", {"project_id": "demo", "record": [
            authored(SPEC, "specification", "認証期限30分"),
            authored(DECISION, "decision", "次", evidence="missing.md")]})
        self.assertFalse(result["ok"])
        self.assertEqual(self.call("search", project_id="demo")["matched"], 0)

    def test_ingest_is_idempotent_and_preserves_old_source(self):
        first = self.call("ingest", project_id="demo", patterns=["*.md"])
        imported = next(r for r in first["records"] if r["label"] == "設計.md")
        before = self.source.read_bytes()
        second = self.call("ingest", project_id="demo", patterns=["*.md"])
        self.assertEqual(second["records"], [])
        self.assertEqual(len(second["unchanged"]), 2)
        self.source.write_bytes(before + "追記\n".encode())
        third = self.call("ingest", project_id="demo", patterns=["設計.md"])
        self.assertEqual(third["records"][0]["entity_id"], imported["entity_id"])
        self.assertEqual(third["records"][0]["revision"], 2)
        old = self.call("read", project_id="demo", ref=imported["entity_id"], revision=1)["record"]
        self.assertEqual(old["body"].encode(), before)
        self.assertEqual(third["records"][0]["status"], "draft")

    def test_source_relocation_is_explicit_and_keeps_identity(self):
        record = self.call("ingest", project_id="demo", patterns=["設計.md"])["records"][0]
        self.source.rename(self.project / "移動.md")
        self.capture(authored(OTHER, "note", "A note may share the source locator", evidence="移動.md",
                              origin={"kind": "file", "path": "移動.md"}))
        data = self.call("relocate", project_id="demo", ref=record["entity_id"], new_path="移動.md", expected_revision=1)
        self.assertEqual(data["record"]["entity_id"], record["entity_id"])
        self.assertEqual(data["record"]["revision"], 2)
        self.assertEqual(data["record"]["record_surface"]["context"], "Literal source snapshot: 移動.md")
        self.assertEqual(self.call("ingest", project_id="demo", patterns=["移動.md"])["records"], [])

    def test_source_origin_comparison_ignores_unrelated_first_evidence(self):
        record = self.call("ingest", project_id="demo", patterns=["設計.md"])["records"][0]
        saved = self.call("read", project_id="demo", ref=record["entity_id"])["record"]
        saved["evidence"].insert(0, {"path": "stable.md"})
        self.capture(saved, expected_revision=1)
        (self.project / "wrong.md").write_bytes((self.project / "stable.md").read_bytes())
        result = invoke(self.store, "relocate", {"project_id": "demo", "ref": record["entity_id"], "new_path": "wrong.md", "expected_revision": 2})
        self.assertEqual(result["error"]["code"], "source_content_changed")
        self.source.write_bytes((self.project / "stable.md").read_bytes())
        refreshed = self.call("ingest", project_id="demo", patterns=["設計.md"])
        self.assertEqual(refreshed["unchanged"], [])
        current = self.call("read", project_id="demo", ref=record["entity_id"])["record"]
        self.assertEqual(current["revision"], 3)
        self.assertEqual(current["body"], (self.project / "stable.md").read_text())

    def test_ingest_preserves_attached_contracts_scope_and_uncertainty(self):
        record = self.call("ingest", project_id="demo", patterns=["設計.md"])["records"][0]
        saved = self.call("read", project_id="demo", ref=record["entity_id"])["record"]
        saved.update({"scope": "api/private", "contracts": ["Never expose private fields"],
                      "uncertainty": [{"kind": "missing", "claim": "Review incomplete"}], "required": True})
        self.capture(saved, expected_revision=1)
        self.source.write_text("New source bytes\n")
        self.call("ingest", project_id="demo", patterns=["設計.md"])
        current = self.call("read", project_id="demo", ref=record["entity_id"])["record"]
        self.assertEqual(current["scope"], "api/private")
        self.assertEqual(current["contracts"], ["Never expose private fields"])
        self.assertIn({"kind": "missing", "claim": "Review incomplete"}, current["uncertainty"])
        self.assertTrue(current["required"])
        self.assertEqual(current["status"], "draft")

    def test_ingest_refuses_to_replace_authored_source_surface(self):
        record = self.call("ingest", project_id="demo", patterns=["設計.md"])["records"][0]
        saved = self.call("read", project_id="demo", ref=record["entity_id"])["record"]
        saved["record_surface"]["current_state"] = "Caller-authored constraint must not vanish"
        self.capture(saved, expected_revision=1)
        self.source.write_text("Changed source\n")
        result = invoke(self.store, "ingest", {"project_id": "demo", "patterns": ["設計.md"]})
        self.assertEqual(result["error"]["code"], "source_customized")
        current = self.call("read", project_id="demo", ref=record["entity_id"])["record"]
        self.assertEqual(current["revision"], 2)
        self.assertEqual(current["record_surface"]["current_state"], "Caller-authored constraint must not vanish")

    def test_declared_conflicts_and_candidate_identity_are_distinct(self):
        self.capture(authored(SPEC, "specification", "認証期限30分", relations=[{"type": "conflicts_with", "ref": OTHER}, {"type": "candidate_ref", "ref": UNKNOWN}]))
        self.capture(authored(OTHER, "specification", "認証期限15分"))
        data = self.bundle(refs=[SPEC])
        self.assertEqual({r["entity_id"] for r in data["records"]}, {SPEC, OTHER})
        self.assertEqual(data["manifest"]["conflicts"][0]["target"], OTHER)
        self.assertEqual(data["manifest"]["missing"], [])
        self.assertIn("conflicts", data["read_elision"]["active_reasons"])

    def test_explicit_supersession_prefers_replacement_and_keeps_history(self):
        self.capture(authored(SPEC, "specification", "認証期限30分"))
        self.capture(authored(OTHER, "specification", "認証期限15分", relations=[{"type": "supersedes", "ref": SPEC}]))
        data = self.bundle(refs=[SPEC])
        self.assertEqual([r["entity_id"] for r in data["records"]], [OTHER])
        self.assertEqual(data["manifest"]["substitutions"][0]["from"], SPEC)
        self.assertEqual(len(self.call("history", project_id="demo", ref=SPEC)["revisions"]), 1)

    def test_wrong_primitives_and_unknown_arguments_have_envelopes(self):
        for operation, args in [
            ("bundle", {"project_id": "demo", "task": "resume", "refs": False}),
            ("search", {"project_id": "demo", "limit": True}),
            ("capture", {"project_id": "demo", "record": {"label": "x"}}),
            ("read", {"project_id": "demo", "ref": SPEC, "arbitrary_path": "/etc/passwd"}),
        ]:
            result = invoke(self.store, operation, args)
            self.assertFalse(result["ok"], result)
            self.assertEqual(result["schema_version"], "continuity-result/v1")

    def test_refreshed_dependency_revision_does_not_refresh_old_claim(self):
        self.capture(authored(SPEC, "specification", "認証期限は30分。"))
        self.capture(authored(DECISION, "decision", "30分を前提に実装。", evidence="stable.md", relations=[{"type": "depends_on", "ref": SPEC}]))
        self.source.write_text("認証期限は60分。\n", encoding="utf-8")
        updated = authored(SPEC, "specification", "認証期限は60分。")
        self.capture(updated, expected_revision=1)
        data = self.bundle(refs=[DECISION])
        stale = {r["ref"]: r for r in data["manifest"]["stale_candidates"]}
        self.assertNotIn(SPEC, stale)
        self.assertIn(DECISION, stale)
        self.assertEqual(stale[DECISION]["dependency_changes"][0]["expected_revision"], 1)
        self.assertEqual(stale[DECISION]["dependency_changes"][0]["current_revision"], 2)
        old = self.call("read", project_id="demo", ref=DECISION)["record"]
        old["record_surface"]["current_state"] = "60分を前提に再確認。"
        self.capture(old, expected_revision=1, refresh_relations=True)
        self.assertEqual(self.bundle(refs=[DECISION])["manifest"]["stale_candidates"], [])

    def test_open_decision_is_not_read_elision_supported(self):
        self.capture(authored(DECISION, "decision", "期限延長は未決定。", status="open"))
        data = self.bundle(refs=[DECISION])
        self.assertEqual(data["read_elision"]["status"], "partial")
        self.assertIn("unresolved", data["read_elision"]["active_reasons"])

    def test_inbound_conflict_keeps_both_alternatives(self):
        self.capture(authored(SPEC, "specification", "30分。"))
        self.capture(authored(OTHER, "specification", "15分。", relations=[{"type": "conflicts_with", "ref": SPEC}]))
        data = self.bundle(refs=[SPEC])
        self.assertEqual({r["entity_id"] for r in data["records"]}, {SPEC, OTHER})
        self.assertTrue(data["manifest"]["conflicts"])

    def test_newly_discovered_debt_makes_its_dependencies_mandatory(self):
        self.capture(authored(SPEC, "specification", "極めて長い必要仕様。" * 700))
        self.capture(authored(DEBT, "debt", "仕様を検証する。", status="open", relations=[{"type": "depends_on", "ref": SPEC}]))
        self.capture(authored(DECISION, "decision", "独特な検索語xyzzy。", relations=[{"type": "depends_on", "ref": DEBT}]))
        result = invoke(self.store, "bundle", {"project_id": "demo", "task": "再開", "query": "xyzzy", "max_bytes": 10000})
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], "budget_too_small")
        self.assertIn(SPEC, result["error"]["detail"]["mandatory_refs"])

    def test_a_reopened_revision_is_not_silently_closed_by_an_older_replacement(self):
        self.capture(authored(SPEC, "decision", "橋を使う。"))
        self.capture(authored(OTHER, "decision", "水車へ変更。", relations=[
            {"type": "supersedes", "ref": SPEC, "revision": 1}]))
        before = self.bundle(refs=[SPEC])
        self.assertEqual([r["entity_id"] for r in before["records"]], [OTHER])
        self.assertEqual(before["manifest"]["conflicts"], [])
        self.call("update", project_id="demo", ref=SPEC, expected_revision=1,
                  patch={"status": "open", "record_surface": {"current_state": "橋を再検討中。"}})
        after = self.bundle(refs=[SPEC])
        self.assertEqual({r["entity_id"] for r in after["records"]}, {SPEC, OTHER})
        self.assertEqual(after["manifest"]["conflicts"], [{
            "type": "supersession_revision_changed", "source": OTHER,
            "target": SPEC, "expected_revision": 1, "current_revision": 2,
        }])
        self.assertIn({"ref": SPEC, "status": "open"}, after["manifest"]["unresolved"])
        self.assertEqual(after["read_elision"]["status"], "partial")
        self.call("update", project_id="demo", ref=OTHER, expected_revision=1,
                  patch={"relations":[{"type":"supersedes", "ref":SPEC, "revision":2}]})
        reviewed = self.bundle(refs=[SPEC])
        self.assertEqual([r["entity_id"] for r in reviewed["records"]], [OTHER])
        self.assertEqual(reviewed["manifest"]["conflicts"], [])

    def test_exact_live_read_budget_accounts_for_utf8_escapes_and_continuation(self):
        first = '改行前の"引用"と反斜線\\、𠮷田。' * 7 + '\r\n'
        self.source.write_bytes((first + "続きも原文のまま。").encode())
        self.capture(authored(SPEC,"specification","記録"))
        arguments = {"ref":SPEC, "project_id":"demo", "evidence_index":0}
        full = invoke(self.store, "read", {**arguments, "line_count":1})
        self.assertTrue(full["ok"])
        n = wire_size(full)
        self.assertGreater(n,512)
        limited = invoke(self.store,"read",{**arguments,"max_bytes":n})
        self.assertEqual(limited, full)
        self.assertEqual(limited["data"]["source"]["text"],first)
        self.assertEqual(limited["data"]["source"]["next_line"],2)
        short = invoke(self.store,"read",{**arguments,"max_bytes":n-1})
        self.assertEqual(short["error"]["code"],"budget_insufficient")
        self.assertEqual(short["error"]["detail"]["required_bytes"],n)
        self.assertEqual(short["error"]["detail"]["max_bytes"],n-1)
        self.assertIsNone(short["data"])



    def test_supersession_also_applies_to_discovered_dependency(self):
        self.capture(authored(SPEC, "specification", "30分。"))
        self.capture(authored(DECISION, "decision", "方針に従う。", relations=[{"type": "depends_on", "ref": SPEC}]))
        self.capture(authored(OTHER, "specification", "15分。", relations=[{"type": "supersedes", "ref": SPEC}]))
        data = self.bundle(refs=[DECISION])
        self.assertEqual({r["entity_id"] for r in data["records"]}, {DECISION, OTHER})
        change = next(r for r in data["manifest"]["stale_candidates"] if r["ref"] == DECISION)["dependency_changes"][0]
        self.assertEqual(change["reason"], "dependency_replaced")

    def test_supersession_cycle_is_real_not_root_visit_order(self):
        self.capture(authored(SPEC, "specification", "30分。"))
        self.capture(authored(OTHER, "specification", "15分。", relations=[{"type": "supersedes", "ref": SPEC}]))
        data = self.bundle(refs=[OTHER, SPEC])
        self.assertEqual(data["manifest"]["conflicts"], [])
        previous = self.call("read", project_id="demo", ref=SPEC)["record"]
        previous["relations"] = [{"type": "supersedes", "ref": OTHER}]
        self.capture(previous, expected_revision=1)
        cyclic = self.bundle(refs=[SPEC])
        self.assertIn("supersession_cycle", {c["type"] for c in cyclic["manifest"]["conflicts"]})

    def test_supersession_chain_survives_retired_intermediate_records(self):
        self.capture(authored(SPEC, "specification", "期限は30分。"))
        self.capture(authored(OTHER, "specification", "期限は20分。", relations=[{"type": "supersedes", "ref": SPEC}]))
        self.capture(authored(UNKNOWN, "specification", "期限は15分。", relations=[{"type": "supersedes", "ref": OTHER}]))
        for hop_count, current in ((2, UNKNOWN), (3, DEBT)):
            if hop_count == 3:
                self.capture(authored(DEBT, "specification", "期限は10分。", relations=[{"type": "supersedes", "ref": UNKNOWN}]))
            with self.subTest(hops=hop_count, state="before_retirement"):
                self.assertEqual([r["entity_id"] for r in self.bundle(refs=[SPEC])["records"]], [current])
            retired = OTHER if hop_count == 2 else UNKNOWN
            self.call("update", project_id="demo", ref=retired, expected_revision=1, patch={"status": "superseded"})
            with self.subTest(hops=hop_count, state="after_retirement"):
                data = self.bundle(refs=[SPEC])
                self.assertEqual([r["entity_id"] for r in data["records"]], [current])
                self.assertEqual(len(data["manifest"]["substitutions"]), hop_count)
                self.assertEqual(data["read_elision"]["status"], "supported")
                self.assertEqual(self.call("read", project_id="demo", ref=retired, revision=1)["record"]["status"], "confirmed")

    def test_dependency_replacement_survives_retired_intermediate(self):
        self.capture(authored(SPEC, "specification", "期限は30分。"))
        self.capture(authored(DECISION, "decision", "30分の方針に依存。", relations=[{"type": "depends_on", "ref": SPEC}]))
        self.capture(authored(OTHER, "specification", "期限は20分。", status="superseded", relations=[{"type": "supersedes", "ref": SPEC}]))
        self.capture(authored(UNKNOWN, "specification", "期限は15分。", relations=[{"type": "supersedes", "ref": OTHER}]))
        data = self.bundle(refs=[DECISION])
        self.assertEqual({r["entity_id"] for r in data["records"]}, {DECISION, UNKNOWN})
        change = next(r for r in data["manifest"]["stale_candidates"] if r["ref"] == DECISION)["dependency_changes"][0]
        self.assertEqual(change["reason"], "dependency_replaced")
        self.assertEqual(change["effective_ref"], UNKNOWN)

    def test_superseded_terminal_replacement_does_not_restore_old_policy(self):
        self.capture(authored(SPEC, "specification", "期限は30分。"))
        self.capture(authored(OTHER, "specification", "この後継方針も廃止済み。", status="superseded", relations=[{"type": "supersedes", "ref": SPEC}]))
        data = self.bundle(refs=[SPEC])
        self.assertEqual([r["entity_id"] for r in data["records"]], [OTHER])
        self.assertEqual(data["records"][0]["status"], "superseded")
        self.assertEqual(data["manifest"]["unresolved"], [{"ref": OTHER, "status": "superseded"}])
        self.assertEqual(data["read_elision"]["status"], "partial")

    def test_supersession_cycle_and_branch_through_retired_records_stay_visible(self):
        self.capture(authored(SPEC, "specification", "期限は30分。"))
        self.capture(authored(OTHER, "specification", "期限は20分。", status="superseded", relations=[{"type": "supersedes", "ref": SPEC}]))
        self.capture(authored(UNKNOWN, "specification", "期限は15分。", relations=[{"type": "supersedes", "ref": OTHER}]))
        self.capture(authored(DEBT, "specification", "別の後継は期限10分。", relations=[{"type": "supersedes", "ref": SPEC}]))
        branched = self.bundle(refs=[SPEC])
        self.assertEqual({r["entity_id"] for r in branched["records"]}, {SPEC, UNKNOWN, DEBT})
        self.assertIn("ambiguous_replacement", {c["type"] for c in branched["manifest"]["conflicts"]})
        self.assertEqual(branched["read_elision"]["status"], "partial")
        self.call("update", project_id="demo", ref=SPEC, expected_revision=1,
                  patch={"relations": [{"type": "supersedes", "ref": UNKNOWN, "revision": 1}]})
        cyclic = self.bundle(refs=[SPEC])
        self.assertIn("supersession_cycle", {c["type"] for c in cyclic["manifest"]["conflicts"]})
        self.assertEqual(cyclic["read_elision"]["status"], "partial")

    def test_converging_supersession_graph_does_not_repeat_shared_subgraphs(self):
        records, previous = [], []
        for layer in range(13):
            current = [1] if layer == 0 else [2 * layer, 2 * layer + 1]
            for number in current:
                rid = f"20000000-0000-4000-8000-{number:012x}"
                records.append(authored(rid, "specification", f"方針{number}。", relations=[
                    {"type": "supersedes", "ref": f"20000000-0000-4000-8000-{old:012x}", "revision": 1}
                    for old in previous]))
            previous = current
        self.call("capture", project_id="demo", record=records)
        visits = 0

        def profile(frame, event, argument):
            nonlocal visits
            if event == "call" and frame.f_code.co_name == "replacement_targets":
                visits += 1

        previous_profile = sys.getprofile()
        sys.setprofile(profile)
        try:
            data = self.bundle(refs=[records[0]["entity_id"]], max_bytes=1048576)
        finally:
            sys.setprofile(previous_profile)
        self.assertEqual({r["entity_id"] for r in data["records"]}, {r["entity_id"] for r in records})
        self.assertEqual(len(data["manifest"]["substitutions"]), 46)
        self.assertEqual(len(data["manifest"]["conflicts"]), 23)
        self.assertLessEqual(visits, 4 * len(records), f"Repeated shared-subgraph evaluation: {visits}")

    def test_cached_supersession_subgraph_preserves_depth_boundary(self):
        def rid(number):
            return f"30000000-0000-4000-8000-{number:012x}"

        records = []
        for number in list(range(75)) + list(range(100, 125)):
            predecessor = 124 if number == 0 else (None if number == 100 else number - 1)
            relations = [] if predecessor is None else [{"type": "supersedes", "ref": rid(predecessor), "revision": 1}]
            records.append(authored(rid(number), "specification", f"方針{number}。", relations=relations))
        self.call("capture", project_id="demo", record=records)
        # The first explicit root warms a 75-record suffix. The second reaches
        # exactly the allowed 100-record path through the same suffix.
        allowed = self.bundle(refs=[rid(0), rid(100)], max_bytes=1048576)
        self.assertEqual([r["entity_id"] for r in allowed["records"]], [rid(74)])
        self.assertEqual(len(allowed["manifest"]["substitutions"]), 99)
        self.capture(authored(rid(999), "specification", "さらに古い入口。"))
        self.call("update", project_id="demo", ref=rid(100), expected_revision=1,
                  patch={"relations": [{"type": "supersedes", "ref": rid(999), "revision": 1}]})
        rejected = invoke(self.store, "bundle", {"project_id": "demo", "task": "再開",
                          "refs": [rid(0), rid(999)], "max_bytes": 1048576})
        self.assertEqual(rejected["error"]["code"], "selection_limit_exceeded")

    def test_path_dependent_supersession_cycles_have_bounded_work(self):
        def rid(number):
            return f"40000000-0000-4000-8000-{number:012x}"

        records, previous = [], []
        for layer in range(15):
            current = [1] if layer == 0 else [2 * layer, 2 * layer + 1]
            for number in current:
                records.append(authored(rid(number), "specification", f"方針{number}。", relations=[
                    {"type": "supersedes", "ref": rid(old), "revision": 1} for old in previous]))
            previous = current
        records[0]["relations"] = [{"type": "supersedes", "ref": rid(old), "revision": 1} for old in previous]
        self.call("capture", project_id="demo", record=records)
        rejected = invoke(self.store, "bundle", {"project_id": "demo", "task": "再開",
                          "refs": [rid(1)], "max_bytes": 4194304})
        self.assertEqual(rejected["error"]["code"], "selection_limit_exceeded")
        self.assertIn("10000 uncached expansions", rejected["error"]["message"])

    def test_partial_stored_body_and_evidence_survive_source_deletion(self):
        imported = self.call("ingest", project_id="demo", patterns=["設計.md"])["records"][0]
        self.source.unlink()
        data = self.call("read", project_id="demo", ref=imported["entity_id"], body_only=True, start_line=2, line_count=1)
        self.assertEqual(data["text"], "判断: 再認証で延長。\n")
        self.assertEqual(data["next_line"], 3)
        old = self.call("read", project_id="demo", ref=imported["entity_id"], evidence_index=0, stored_source=True, line_count=1)
        self.assertIn("30分", old["text"])
        self.assertTrue(old["not_live_source"])

    def test_check_rejects_corrupted_old_snapshot(self):
        import sqlite3
        from contextlib import closing
        self.capture(authored(SPEC, "specification", "30分。"))
        self.capture(authored(SPEC, "specification", "30分を確認。"), expected_revision=1)
        with closing(sqlite3.connect(self.store / "register.sqlite3")) as connection:
            connection.execute("DROP TRIGGER records_immutable_update")
            raw = connection.execute("SELECT payload FROM records WHERE entity_id=? AND revision=1", (SPEC,)).fetchone()[0]
            payload = json.loads(raw)
            payload["evidence"][0]["text"] = "corrupt historical snapshot"
            connection.execute("UPDATE records SET payload=? WHERE entity_id=? AND revision=1", (json.dumps(payload), SPEC))
            connection.commit()
        result = invoke(self.store, "check", {"project_id": "demo"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "store_corrupt")


class PublicCliLifecycleTests(unittest.TestCase):
    def test_export_larger_than_authored_input_limit_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            for number in range(10):
                (project / f"source-{number}.txt").write_text("preserve this source line\n" * 36000, encoding="utf-8")
            store = root / "store"
            for op, arguments in [("init", {}), ("project_add", {"project_id": "large", "root": str(project)}),
                                  ("ingest", {"project_id": "large", "patterns": ["*.txt"]})]:
                result = invoke(store, op, arguments)
                self.assertTrue(result["ok"], result)
            backup = root / "backup.json"
            proc = subprocess.run([sys.executable, "-m", "continuity_concentrator.cli", "export", "--store", str(store), "--output", str(backup)], text=True, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertGreater(backup.stat().st_size, 16 * 1024 * 1024)
            restored = root / "restored"
            self.assertTrue(invoke(restored, "init")["ok"])
            proc = subprocess.run([sys.executable, "-m", "continuity_concentrator.cli", "import", "--store", str(restored), "--file", str(backup)], text=True, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(invoke(restored, "check", {"project_id": "large"})["data"]["record_count"], 10)

    def test_malformed_import_envelope_returns_json_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run([sys.executable, "-m", "continuity_concentrator.cli", "import", "--store", tmp, "--file", "-"],
                                  input=json.dumps({"schema_version": "continuity-result/v1", "ok": True}), text=True, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 1)
            self.assertFalse(json.loads(proc.stdout)["ok"])
            self.assertEqual(proc.stderr, "")

    def test_distinct_processes_capture_resume_correct_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            (source / "policy.txt").write_text("Rule: retry at most twice.\nDecision: preserve the original error.\n", encoding="utf-8")
            store = root / "state"

            def cli(command, *arguments, payload=None, selected_store=store):
                proc = subprocess.run([sys.executable, "-m", "continuity_concentrator.cli", command, "--store", str(selected_store), *arguments],
                                      input=None if payload is None else json.dumps(payload), text=True, capture_output=True, cwd=root, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(proc.stderr, "")
                result = json.loads(proc.stdout)
                self.assertTrue(result["ok"], result)
                return result["data"]

            cli("init")
            cli("project-add", "--project", "external", "--root", str(source))
            cli("ingest", "--project", "external", "--include", "policy.txt")
            item = authored(SPEC, "decision", "Retry twice and preserve the original error.", evidence="policy.txt", required=True)
            cli("capture", "--project", "external", "--file", "-", payload=item)
            bundle = cli("bundle", "--project", "external", "--task", "resume retries", "--ref", SPEC)
            self.assertEqual(bundle["records"][0]["record_surface"]["current_state"], "Retry twice and preserve the original error.")
            item["record_surface"]["action"] = "Implement boundary regression next."
            cli("capture", "--project", "external", "--file", "-", "--expect", "1", payload=item)
            current = cli("resolve", "--project", "external", SPEC)
            self.assertEqual(current["results"][0]["revision"], 2)
            self.assertEqual(current["results"][0]["record_surface"]["action"], "Implement boundary regression next.")
            backup = root / "backup.json"
            cli("export", "--output", str(backup))
            restored = root / "restored"
            cli("init", selected_store=restored)
            cli("import", "--file", str(backup), selected_store=restored)
            old = cli("read", "--project", "external", SPEC, "--revision", "1", selected_store=restored)
            self.assertEqual(old["record"]["record_surface"]["current_state"], "Retry twice and preserve the original error.")
            self.assertEqual(old["record"]["evidence"][0]["text"], (source / "policy.txt").read_text())


if __name__ == "__main__":
    unittest.main()

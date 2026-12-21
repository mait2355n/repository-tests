"""Reason about the uses explicitly recorded by a map editor, without inventing more."""

import json
from pathlib import Path
import tempfile
import unittest
import uuid

from continuity_concentrator.service import invoke


class RegisteredDependents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = self.root / "store"
        self.assertTrue(invoke(self.store, "init")["ok"])
        self.call("project_add", root=str(self.root))
        self.bridge = self.save("橋を使える")
        self.map = self.save("目印", "derived_from", self.bridge)
        self.printing = self.save("印刷", "depends_on", self.map)
        self.color = self.save("色校正")
        self.call("update", ref=self.bridge, expected_revision=1,
                  patch={"record_surface": {"current_state": "橋は通行止め"}})

    def call(self, operation="dependents", **args):
        result = invoke(self.store, operation, {"project_id": "map", **args})
        self.assertTrue(result["ok"], result)
        return result["data"]

    def save(self, name, relation=None, ref=None, **meta):
        item = {"label": name, "kind": "note", "body": "unrequested private text",
                "record_surface": {"context": "散歩道", "current_state": name,
                                   "action": "未定", "detail_refs": []}}
        if relation:
            item["relations"] = [{"type": relation, "ref": ref, **meta}]
        return self.call("capture", record=item)["records"][0]["entity_id"]

    def test_revised_basis_finds_printing_but_does_not_expand_normal_bundle(self):
        before = invoke(self.store, "export")
        self.assertTrue(before["ok"])
        data = self.call(ref=self.bridge)
        self.assertEqual((data["root"]["ref"], data["root"]["revision"]), (self.bridge, 2))
        self.assertEqual([(r["ref"], r["depth"]) for r in data["dependents"]],
                         [(self.map, 1), (self.printing, 2)])
        self.assertCountEqual([(e["source"], e["target"], e["type"], e["expected_revision"],
                                e["current_revision"], e["revision_state"]) for e in data["links"]],
                              [(self.map, self.bridge, "derived_from", 1, 2, "changed"),
                               (self.printing, self.map, "depends_on", 1, 1, "matched")])
        self.assertFalse(data["frontier"])
        self.assertNotIn("unrequested private text", str(data))
        self.assertNotIn(self.color, str(data))
        bundle = self.call("bundle", task="原資料を確認する", refs=[self.bridge])
        self.assertEqual([r["entity_id"] for r in bundle["records"]], [self.bridge])
        self.assertEqual(invoke(self.store, "export"), before)

    def test_other_links_do_not_promote_a_guess_or_choose_a_successor(self):
        refs = [self.save(kind, kind, self.bridge) for kind in
                ("candidate_ref", "supersedes", "conflicts_with")]
        hidden = self.save("その候補による試作", "depends_on", refs[0])
        loose = self.save("未確認", "depends_on", self.bridge, revision=None)
        data = self.call(ref=self.bridge)
        self.assertCountEqual([r["ref"] for r in data["dependents"]], [self.map, self.printing, loose])
        self.assertCountEqual([r["source"] for r in data["other_links"]], refs)
        self.assertNotIn(hidden, str(data))
        self.assertEqual([e["revision_state"] for e in data["links"] if e["source"] == loose], ["unpinned"])
        self.assertEqual(self.call(ref=refs[1])["other_links"][0]["target"], self.bridge)

    def test_diamond_and_cycle_retain_edges_and_visit_each_record_once(self):
        sign = self.save("標識", "depends_on", self.bridge)
        self.call("update", ref=self.printing, expected_revision=1, patch={"relations": [
            {"type": "depends_on", "ref": self.map, "revision": 1},
            {"type": "depends_on", "ref": sign, "revision": 1}]})
        self.call("update", ref=self.bridge, expected_revision=2, patch={
            "relations": [{"type": "depends_on", "ref": self.printing, "revision": 2}]})
        data = self.call(ref=self.bridge)
        self.assertCountEqual([(r["ref"], r["depth"]) for r in data["dependents"]],
                              [(self.map, 1), (self.printing, 2), (sign, 1)])
        self.assertCountEqual([(e["source"], e["target"]) for e in data["links"]],
                              [(self.map, self.bridge), (sign, self.bridge),
                               (self.printing, self.map), (self.printing, sign), (self.bridge, self.printing)])
        self.assertEqual(data, self.call(ref=self.bridge))

    def test_depth_discloses_omitted_hops_and_budget_is_exact(self):
        partial = self.call(ref=self.bridge, depth=1)
        self.assertEqual([r["ref"] for r in partial["dependents"]], [self.map])
        self.assertEqual(partial["frontier"], [self.map])
        self.assertNotIn(self.printing, str(partial))
        self.assertEqual(self.call(ref=self.map, depth=1)["frontier"], [])
        args = {"project_id": "map", "ref": self.bridge}
        result = invoke(self.store, "dependents", args)
        size = len(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
        self.assertGreater(size, 512)
        self.assertEqual(invoke(self.store, "dependents", {**args, "max_bytes": size}), result)
        short = invoke(self.store, "dependents", {**args, "max_bytes": size - 1})
        self.assertEqual(short["error"]["code"], "budget_too_small")
        self.assertEqual(short["error"]["detail"]["required_bytes"], size)
        self.assertIsNone(short["data"])

    def test_handles_labels_project_and_unknown_references(self):
        row = self.call("search", query="通行止め")["results"][0]
        full = self.call(ref=self.bridge)
        self.assertEqual(full, self.call(ref=row["handle"]))
        self.assertEqual(full, self.call(ref="@display・" + self.bridge))
        self.assertEqual(self.call(ref=self.color)["dependents"], [])
        self.assertTrue(invoke(self.store, "project_add", {"project_id": "other", "root": str(self.root)})["ok"])
        for extra in ({"ref": "橋"}, {"project_id": "other"}, {"ref": str(uuid.uuid4())},
                      {"depth": True}, {"depth": 0}, {"depth": -1}):
            result = invoke(self.store, "dependents", {"project_id": "map", "ref": self.bridge, **extra})
            self.assertFalse(result["ok"], extra)
            self.assertIsNone(result["data"])

    def test_latest_links_replace_old_use_without_erasing_history(self):
        self.call("update", ref=self.map, expected_revision=1, patch={"relations": []})
        self.assertEqual(self.call(ref=self.bridge)["dependents"], [])
        prior = self.call("read", ref=self.map, revision=1)["record"]
        self.assertEqual(prior["relations"][0]["ref"], self.bridge)

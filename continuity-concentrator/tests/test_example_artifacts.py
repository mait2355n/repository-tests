from __future__ import annotations

import json
import unittest
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
SCHEMAS = ROOT / "docs" / "schemas"

SCHEMA_BY_VERSION = {
    "continuity-fragment/v0": "continuity-fragment-v0.schema.json",
    "continuity-node/v0": "continuity-node-v0.schema.json",
    "continuity-relation/v0": "continuity-relation-v0.schema.json",
    "continuity-view/v0": "continuity-view-v0.schema.json",
    "continuity-bundle/v0": "continuity-bundle-v0.schema.json",
    "continuity-bundle-request/v0": "continuity-bundle-request-v0.schema.json",
    "continuity-bundle-response/v0": "continuity-bundle-response-v0.schema.json",
    "continuity-reference-resolution-request/v0": "continuity-reference-resolution-request-v0.schema.json",
    "continuity-reference-resolution-response/v0": "continuity-reference-resolution-response-v0.schema.json",
    "continuity-manifest/v0": "continuity-manifest-v0.schema.json",
    "continuity-debt/v0": "continuity-debt-v0.schema.json",
    "activation-decision-record/v0": "activation-decision-record-v0.schema.json",
    "continuity-atlas/v0": "continuity-atlas-v0.schema.json",
    "continuity-folio/v0": "continuity-folio-v0.schema.json",
    "continuity-folio-batch/v0": "continuity-folio-batch-v0.schema.json",
}

def example_paths() -> list[Path]:
    return sorted(path for path in EXAMPLES.rglob("*.yaml") if path.is_file())


def load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AssertionError(f"{path} did not load as a mapping")
    return data


class ExampleArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schemas = {
            version: json.loads((SCHEMAS / filename).read_text(encoding="utf-8"))
            for version, filename in SCHEMA_BY_VERSION.items()
        }
        cls.examples = {path: load_yaml(path) for path in example_paths()}
        cls.id_index: dict[str, Path] = {}
        cls.node_ids: set[str] = set()
        cls.relation_ids: set[str] = set()
        cls.view_ids: set[str] = set()
        cls.debt_ids: set[str] = set()
        cls.declared_external_ids: set[str] = set()

        for path, data in cls.examples.items():
            artifact_id = data.get("id")
            if isinstance(artifact_id, str):
                cls._add_id(artifact_id, path)
                if data.get("schema_version") == "continuity-node/v0":
                    cls.node_ids.add(artifact_id)
                elif data.get("schema_version") == "continuity-relation/v0":
                    cls.relation_ids.add(artifact_id)
                elif data.get("schema_version") == "continuity-view/v0":
                    cls.view_ids.add(artifact_id)

            if data.get("schema_version") == "continuity-debt/v0":
                for item in data.get("items", []):
                    debt_id = item.get("id")
                    if isinstance(debt_id, str):
                        cls._add_id(debt_id, path)
                        cls.debt_ids.add(debt_id)
            if data.get("schema_version") == "continuity-relation/v0":
                for endpoint in (data.get("source"), data.get("target")):
                    if isinstance(endpoint, str):
                        cls.declared_external_ids.add(endpoint)
            if data.get("schema_version") == "continuity-bundle/v0":
                for item in data.get("sources", {}).get("consulted", []):
                    source_id = item.get("id")
                    if isinstance(source_id, str):
                        cls.declared_external_ids.add(source_id)

    @classmethod
    def _add_id(cls, artifact_id: str, path: Path) -> None:
        if artifact_id in cls.id_index:
            raise AssertionError(f"Duplicate example id {artifact_id!r}: {cls.id_index[artifact_id]} and {path}")
        cls.id_index[artifact_id] = path

    def assert_known_or_declared_external(self, artifact_id: str) -> None:
        if artifact_id in self.id_index:
            return
        if artifact_id in self.declared_external_ids:
            return
        self.fail(f"Unknown artifact id {artifact_id!r}")

    def assert_path_ref_exists(self, ref: str) -> None:
        self.assertTrue(
            ref == "README.md" or ref.startswith(("docs/", "examples/")),
            f"Path ref {ref!r} is outside the documented repo-local path families",
        )
        candidate = Path(ref)
        self.assertFalse(candidate.is_absolute(), f"Path ref {ref!r} is absolute")
        self.assertNotIn("..", candidate.parts, f"Path ref {ref!r} contains traversal")
        self.assertEqual(candidate.as_posix(), ref, f"Path ref {ref!r} is not normalized")
        resolved = (ROOT / candidate).resolve(strict=True)
        try:
            resolved.relative_to(ROOT.resolve())
        except ValueError:
            self.fail(f"Path ref {ref!r} resolves outside the repository: {resolved}")
        self.assertTrue(resolved.is_file(), f"Path ref {ref!r} is not a regular file")

    def test_all_examples_have_supported_schema_version(self) -> None:
        self.assertGreater(len(self.examples), 0)
        for path, data in self.examples.items():
            version = data.get("schema_version")
            self.assertIn(version, SCHEMA_BY_VERSION, f"{path} has unsupported schema_version {version!r}")

    def test_examples_validate_against_json_schema(self) -> None:
        for path, data in self.examples.items():
            version = data["schema_version"]
            validator = Draft202012Validator(self.schemas[version])
            errors = sorted(validator.iter_errors(data), key=lambda error: list(error.path))
            messages = [f"{path}: {'/'.join(map(str, error.path))}: {error.message}" for error in errors]
            self.assertEqual([], messages)

    def test_node_parent_children_and_refs_exist(self) -> None:
        for path, data in self.examples.items():
            if data.get("schema_version") != "continuity-node/v0":
                continue
            parent = data.get("parent")
            if parent is not None:
                self.assertIn(parent, self.node_ids, f"{path}: parent {parent!r} is not a node")
            for child in data.get("children", []):
                self.assertIn(child, self.node_ids, f"{path}: child {child!r} is not a node")
            for relation_ref in data.get("relation_refs", []):
                self.assertIn(relation_ref, self.relation_ids, f"{path}: relation_ref {relation_ref!r} is unknown")
            for debt_ref in data.get("debt_refs", []):
                self.assertIn(debt_ref, self.debt_ids, f"{path}: debt_ref {debt_ref!r} is unknown")

    def test_node_parent_graph_is_acyclic(self) -> None:
        nodes = {
            data["id"]: data
            for data in self.examples.values()
            if data.get("schema_version") == "continuity-node/v0"
        }
        for node_id in nodes:
            chain: list[str] = []
            positions: dict[str, int] = {}
            cursor: str | None = node_id
            while cursor is not None:
                if cursor in positions:
                    cycle = chain[positions[cursor] :] + [cursor]
                    self.fail(f"Node parent cycle detected: {cycle}")
                positions[cursor] = len(chain)
                chain.append(cursor)
                parent = nodes[cursor].get("parent")
                cursor = parent if isinstance(parent, str) else None

    def test_relations_have_known_or_external_endpoints(self) -> None:
        for path, data in self.examples.items():
            if data.get("schema_version") != "continuity-relation/v0":
                continue
            self.assert_known_or_declared_external(data["source"])
            self.assert_known_or_declared_external(data["target"])

    def test_views_reference_known_nodes_relations_and_debts(self) -> None:
        for path, data in self.examples.items():
            if data.get("schema_version") != "continuity-view/v0":
                continue
            self.assertIn(data["entry_node"], self.node_ids, f"{path}: entry_node is not a node")
            for node_ref in data.get("node_refs", []):
                self.assertIn(node_ref, self.node_ids, f"{path}: node_ref {node_ref!r} is unknown")
            for relation_ref in data.get("relation_refs", []):
                self.assertIn(relation_ref, self.relation_ids, f"{path}: relation_ref {relation_ref!r} is unknown")
            for debt_ref in data.get("debt_refs", []):
                self.assertIn(debt_ref, self.debt_ids, f"{path}: debt_ref {debt_ref!r} is unknown")

    def test_bundles_and_manifests_reference_known_graph_items(self) -> None:
        for path, data in self.examples.items():
            version = data.get("schema_version")
            if version not in {"continuity-bundle/v0", "continuity-manifest/v0"}:
                continue
            for node_ref in data.get("node_refs", data.get("nodes", [])):
                self.assertIn(node_ref, self.node_ids, f"{path}: node ref {node_ref!r} is unknown")
            for relation_ref in data.get("relation_refs", data.get("relations", [])):
                self.assertIn(relation_ref, self.relation_ids, f"{path}: relation ref {relation_ref!r} is unknown")
            for view_ref in data.get("view_refs", data.get("views", [])):
                self.assertIn(view_ref, self.view_ids, f"{path}: view ref {view_ref!r} is unknown")

    def test_mcp_requests_reference_known_or_external_targets(self) -> None:
        for path, data in self.examples.items():
            if data.get("schema_version") != "continuity-bundle-request/v0":
                continue
            for target_ref in data.get("target_refs", []):
                self.assert_known_or_declared_external(target_ref)

    def test_mcp_responses_reference_existing_artifacts(self) -> None:
        for path, data in self.examples.items():
            if data.get("schema_version") != "continuity-bundle-response/v0":
                continue
            response_data = data["data"]
            self.assert_path_ref_exists(response_data["bundle_ref"])
            self.assert_path_ref_exists(response_data["manifest_ref"])
            for detail_ref in response_data.get("detail_refs", []):
                self.assert_path_ref_exists(detail_ref)
            for basis_ref in response_data.get("read_elision", {}).get("basis_refs", []):
                self.assert_path_ref_exists(basis_ref)
            for escalation_ref in response_data.get("read_elision", {}).get("active_escalation_refs", []):
                self.assert_known_or_existing_ref(escalation_ref["ref"])
            for node_ref in response_data.get("node_refs", []):
                self.assertIn(node_ref, self.node_ids, f"{path}: node ref {node_ref!r} is unknown")
            for relation_ref in response_data.get("relation_refs", []):
                self.assertIn(relation_ref, self.relation_ids, f"{path}: relation ref {relation_ref!r} is unknown")
            for view_ref in response_data.get("view_refs", []):
                self.assertIn(view_ref, self.view_ids, f"{path}: view ref {view_ref!r} is unknown")
            for debt_ref in response_data.get("debt_refs", []):
                self.assertIn(debt_ref, self.debt_ids, f"{path}: debt ref {debt_ref!r} is unknown")

    def test_consulted_items_do_not_include_missing_items(self) -> None:
        for path, data in self.examples.items():
            version = data.get("schema_version")
            if version == "continuity-bundle/v0":
                consulted = {item["id"] for item in data["sources"]["consulted"]}
                for basis_ref in data["read_elision"]["basis_refs"]:
                    self.assert_path_ref_exists(basis_ref)
                for escalation_ref in data["read_elision"]["active_escalation_refs"]:
                    self.assert_known_or_existing_ref(escalation_ref["ref"])
            elif version == "continuity-manifest/v0":
                consulted = set(data["consulted"])
            else:
                continue
            missing = {item["id"] for item in data.get("missing", [])}
            overlap = consulted & missing
            self.assertFalse(overlap, f"{path}: consulted missing items as if available: {sorted(overlap)}")

    def test_inferred_arrays_do_not_promote_or_relabel_claim_status(self) -> None:
        for path, data in self.examples.items():
            if data.get("schema_version") not in {"continuity-bundle/v0", "continuity-manifest/v0"}:
                continue
            for item in data.get("inferred", []):
                self.assertEqual(
                    item.get("status"),
                    "inferred",
                    f"{path}: inferred claim must retain inferred status",
                )

    def assert_known_or_existing_ref(self, ref: str) -> None:
        if ref == "README.md" or ref.startswith(("docs/", "examples/")):
            self.assert_path_ref_exists(ref)
            return
        self.assert_known_or_declared_external(ref)


if __name__ == "__main__":
    unittest.main()

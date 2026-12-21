from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import yaml
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

import continuity_concentrator.bundle as bundle_module
from continuity_concentrator.bundle import build_continuity_bundle_response
from continuity_concentrator.mcp_server import continuity_bundle


ROOT = Path(__file__).resolve().parents[1]
REQUEST_FIXTURE = ROOT / "examples" / "mcp" / "continuity_bundle.request.yaml"
RESPONSE_FIXTURE = ROOT / "examples" / "mcp" / "continuity_bundle.response.yaml"
RESPONSE_SCHEMA = ROOT / "docs" / "schemas" / "continuity-bundle-response-v0.schema.json"
BUNDLE_SCHEMA = ROOT / "docs" / "schemas" / "continuity-bundle-v0.schema.json"
MANIFEST_SCHEMA = ROOT / "docs" / "schemas" / "continuity-manifest-v0.schema.json"
SYNTHETIC_SOURCE_TIME_NS = int(datetime(2000, 1, 1, tzinfo=timezone.utc).timestamp()) * 1_000_000_000


def load_request_fixture() -> dict:
    data = yaml.safe_load(REQUEST_FIXTURE.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AssertionError("request fixture did not load as a mapping")
    return data


def load_response_fixture() -> dict:
    data = yaml.safe_load(RESPONSE_FIXTURE.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AssertionError("response fixture did not load as a mapping")
    return data


def assert_response_matches_schema(test_case: unittest.TestCase, response: dict) -> None:
    assert_mapping_matches_schema(test_case, response, RESPONSE_SCHEMA)


def assert_mapping_matches_schema(test_case: unittest.TestCase, payload: dict, schema_path: Path) -> None:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda error: list(error.path))
    messages = [f"{'/'.join(map(str, error.path)) or '<root>'}: {error.message}" for error in errors]
    test_case.assertEqual([], messages)


def bundle_fixture_paths(root: Path) -> dict:
    schemas = root / "docs" / "schemas"
    return {
        "PROJECT_ROOT": root,
        "EXAMPLES_DIR": root / "examples",
        "SCHEMAS_DIR": schemas,
        "GENERATED_DIR": root / "var" / "generated" / "continuity",
        "REQUEST_SCHEMA": schemas / "continuity-bundle-request-v0.schema.json",
        "RESPONSE_SCHEMA": schemas / "continuity-bundle-response-v0.schema.json",
        "BUNDLE_SCHEMA": schemas / "continuity-bundle-v0.schema.json",
        "MANIFEST_SCHEMA": schemas / "continuity-manifest-v0.schema.json",
        "EXAMPLE_DIR_BY_FAMILY": {
            family: root / "examples" / family for family in bundle_module.EXAMPLE_DIR_BY_FAMILY
        },
    }


class ControlledBundleFixture:
    """Exercise v0 selection independently of the live checkout's freshness."""

    def setUp(self) -> None:
        super().setUp()
        temporary = tempfile.TemporaryDirectory(prefix="continuity-v0-fixture-")
        self.addCleanup(temporary.cleanup)
        self.fixture_root = Path(temporary.name).resolve()
        for name in ("docs", "examples"):
            shutil.copytree(ROOT / name, self.fixture_root / name)
        shutil.copy2(ROOT / "README.md", self.fixture_root / "README.md")
        (self.fixture_root / "var").mkdir()

        # Only these disposable copies receive a synthetic pre-marker mtime.
        # Their text and generated_at marker are unchanged. This controls the
        # test fixture; it is neither re-certification nor human acceptance of
        # current repository material. Production freshness checks stay active.
        for path in self.fixture_root.rglob("*"):
            if path.is_file():
                os.utime(path, ns=(SYNTHETIC_SOURCE_TIME_NS, SYNTHETIC_SOURCE_TIME_NS))
        marker_path = self.fixture_root / "examples/bundles/add-continuity-bundle-tool.bundle.yaml"
        marker = datetime.fromisoformat(yaml.safe_load(marker_path.read_text(encoding="utf-8"))["generated_at"])
        self.assertLess(SYNTHETIC_SOURCE_TIME_NS, int(marker.timestamp()) * 1_000_000_000)
        self.assertEqual(marker_path.read_bytes(), (ROOT / marker_path.relative_to(self.fixture_root)).read_bytes())
        self.fixture_paths = bundle_fixture_paths(self.fixture_root)
        self.generated_root = self.fixture_paths["GENERATED_DIR"]
        paths_patch = patch.multiple(bundle_module, **self.fixture_paths)
        paths_patch.start()
        self.addCleanup(paths_patch.stop)

    def remove_generated_task_files(self, task_id: str) -> None:
        for suffix in (".bundle.yaml", ".manifest.yaml"):
            (self.generated_root / f"{task_id}{suffix}").unlink(missing_ok=True)

    def fixture_server(self, *, cwd: Path | None = None) -> StdioServerParameters:
        def path_literal(value: Path | dict) -> str:
            if isinstance(value, dict):
                return "{" + ", ".join(f"{name!r}: {path_literal(path)}" for name, path in value.items()) + "}"
            return f"Path({str(value)!r})"

        # Bind the same path constants in a separate process, then run the real
        # MCP server and transport. Use this suite's interpreter; uv run here
        # could replace the shared .venv during parallel Python-version suites.
        bootstrap = "from pathlib import Path\nimport continuity_concentrator.bundle as bundle\n"
        bootstrap += "\n".join(
            f"bundle.{name} = {path_literal(value)}" for name, value in self.fixture_paths.items()
        )
        bootstrap += "\nfrom continuity_concentrator.mcp_server import main\nmain()\n"
        return StdioServerParameters(command=sys.executable, args=["-c", bootstrap], cwd=cwd or self.fixture_root)


class ContinuityBundleToolTests(ControlledBundleFixture, unittest.TestCase):
    def test_build_continuity_bundle_response_returns_deterministic_repo_local_selection(self) -> None:
        response = build_continuity_bundle_response(load_request_fixture())

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        self.assertEqual(response["schema_version"], "continuity-bundle-response/v0")
        self.assertEqual(response["tool"], "continuity_bundle")
        self.assertTrue(response["meta"]["generated"])
        self.assertEqual(response, load_response_fixture())
        self.assertEqual(response["data"]["bundle_ref"], "examples/bundles/add-continuity-bundle-tool.bundle.yaml")
        self.assertIn("unit.continuity-bundle-tool", response["data"]["node_refs"])
        self.assertIn("rel.bundle-tool-depends-on-bundle-schema", response["data"]["relation_refs"])
        read_elision = response["data"]["read_elision"]
        self.assertEqual(read_elision["status"], "partial")
        self.assertIn("docs/coherence-policy.md", read_elision["basis_refs"])
        self.assertIn("docs/read-elision.md", read_elision["basis_refs"])
        self.assertTrue(read_elision["safe_without_detail_read"])
        self.assertTrue(read_elision["must_read_detail_when"])
        active_refs = {item["ref"] for item in read_elision["active_escalation_refs"]}
        self.assertIn("rel.bundle-tool-stale-propagates-to-manifest", active_refs)
        self.assertIn("debt.registration-and-skill-deployment", active_refs)
        self.assertIn("examples/decisions/activation-path.pending.record.yaml", active_refs)

    def test_invalid_current_authority_marker_returns_structured_stop(self) -> None:
        request = load_request_fixture()
        include = set(request["source_scope"]["include"])
        index = copy.deepcopy(bundle_module._load_example_index(include))
        bundle_ref = "examples/bundles/add-continuity-bundle-tool.bundle.yaml"
        index["data_by_path_ref"][bundle_ref]["generated_at"] = "not-an-iso-timestamp"

        with patch.object(bundle_module, "_load_example_index", return_value=index):
            response = continuity_bundle(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        violation = response["error"]["detail"]["violations"][0]
        self.assertEqual(violation["constraint"], "freshness_current_state")
        self.assertEqual(violation["field"], "generated_at")

    def test_unrelated_document_target_has_no_activation_escalation(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["docs/boundary.md"]

        response = continuity_bundle(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        read_elision = response["data"]["read_elision"]
        self.assertEqual(read_elision["status"], "supported")
        self.assertEqual(read_elision["active_escalation_refs"], [])

    def test_activation_target_has_pending_decision_escalation(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["examples/fragments/decision.activation-path-pending-v0.yaml"]

        response = continuity_bundle(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        active_refs = {item["ref"] for item in response["data"]["read_elision"]["active_escalation_refs"]}
        self.assertEqual(active_refs, {"examples/decisions/activation-path.pending.record.yaml"})

    def test_generate_missing_has_lifecycle_escalation_without_unrelated_activation(self) -> None:
        task_id = "task.generated-unrelated"
        self.remove_generated_task_files(task_id)
        self.addCleanup(self.remove_generated_task_files, task_id)
        request = load_request_fixture()
        request["task"] = {"id": task_id, "summary": "Generate a boundary documentation recovery surface."}
        request["target_refs"] = ["docs/boundary.md"]
        request["output"] = dict(request["output"], artifact_mode="generate_missing")

        response = continuity_bundle(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        active_refs = {item["ref"] for item in response["data"]["read_elision"]["active_escalation_refs"]}
        self.assertEqual(active_refs, {"docs/generated-artifact-lifecycle.md"})

    def test_missing_required_escalation_mutation_is_rejected(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["examples/fragments/decision.activation-path-pending-v0.yaml"]

        with patch.object(bundle_module, "_active_escalation_refs", return_value=[]):
            response = continuity_bundle(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        self.assertEqual(
            response["error"]["detail"]["violations"][0]["required_ref"],
            "examples/decisions/activation-path.pending.record.yaml",
        )

    def test_unrelated_activation_escalation_mutation_is_rejected(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["docs/boundary.md"]
        original_active_escalation_refs = bundle_module._active_escalation_refs

        def inject_activation_escalation(**kwargs: object) -> list[dict[str, str]]:
            refs = original_active_escalation_refs(**kwargs)
            refs.append(
                {
                    "ref": "examples/decisions/activation-path.pending.record.yaml",
                    "reason": "Injected unrelated activation escalation.",
                }
            )
            return refs

        with patch.object(bundle_module, "_active_escalation_refs", side_effect=inject_activation_escalation):
            response = continuity_bundle(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        self.assertEqual(
            response["error"]["detail"]["violations"][0]["unrelated_ref"],
            "examples/decisions/activation-path.pending.record.yaml",
        )

    def test_mcp_tool_wrapper_uses_same_response_logic(self) -> None:
        response = continuity_bundle(load_request_fixture())

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["manifest_ref"], "examples/manifests/add-continuity-bundle-tool.manifest.yaml")

    def test_invalid_request_returns_structured_error(self) -> None:
        response = build_continuity_bundle_response({})

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "input_schema_invalid")
        self.assertIn("schema_version", " ".join(response["error"]["detail"]["errors"]))

    def test_unknown_target_ref_returns_structured_error(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["unit.does-not-exist"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "unknown_target_ref")
        self.assertEqual(response["error"]["detail"]["unknown_target_refs"], ["unit.does-not-exist"])

    def test_unknown_task_returns_structured_error_instead_of_reusing_unrelated_bundle(self) -> None:
        request = load_request_fixture()
        request["task"] = {
            "id": "task.unrecorded",
            "summary": "Task without a matching repo-local bundle artifact.",
        }

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "task_artifact_not_found")
        self.assertEqual(response["error"]["detail"]["task_id"], "task.unrecorded")

    def test_generate_missing_writes_task_artifacts_without_mutating_examples(self) -> None:
        task_id = "task.generated-demo"
        self.remove_generated_task_files(task_id)
        self.addCleanup(self.remove_generated_task_files, task_id)
        request = load_request_fixture()
        request["task"] = {
            "id": task_id,
            "summary": "Generated demo task for continuity bundle prototype.",
        }
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        request["output"] = dict(request["output"], artifact_mode="generate_missing")
        example_bundle = self.fixture_root / "examples" / "bundles" / "add-continuity-bundle-tool.bundle.yaml"
        example_before = example_bundle.read_text(encoding="utf-8")

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        bundle_ref = response["data"]["bundle_ref"]
        manifest_ref = response["data"]["manifest_ref"]
        self.assertEqual(bundle_ref, "var/generated/continuity/task.generated-demo.bundle.yaml")
        self.assertEqual(manifest_ref, "var/generated/continuity/task.generated-demo.manifest.yaml")
        bundle = yaml.safe_load((self.fixture_root / bundle_ref).read_text(encoding="utf-8"))
        manifest = yaml.safe_load((self.fixture_root / manifest_ref).read_text(encoding="utf-8"))
        assert_mapping_matches_schema(self, bundle, BUNDLE_SCHEMA)
        assert_mapping_matches_schema(self, manifest, MANIFEST_SCHEMA)
        self.assertEqual(bundle["task"], request["task"])
        self.assertIn("docs/coherence-policy.md", bundle["read_elision"]["basis_refs"])
        self.assertIn("docs/read-elision.md", bundle["read_elision"]["basis_refs"])
        self.assertTrue(bundle["read_elision"]["active_escalation_refs"])
        self.assertEqual(manifest["task"], request["task"]["summary"])
        self.assertIn("task-specific-evidence.task.generated-demo", {item["id"] for item in bundle["missing"]})
        self.assertEqual(example_before, example_bundle.read_text(encoding="utf-8"))

    def test_target_ref_controls_selected_graph_surface(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["project.continuity-concentrator"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["node_refs"], ["project.continuity-concentrator", "area.model-foundation"])
        self.assertEqual(response["data"]["relation_refs"], ["rel.project-contains-area-model-foundation"])
        self.assertEqual(response["data"]["view_refs"], [])
        active_refs = [item["ref"] for item in response["data"]["read_elision"]["active_escalation_refs"]]
        self.assertEqual(
            active_refs,
            ["debt.registration-and-skill-deployment", "examples/decisions/activation-path.pending.record.yaml"],
        )

    def test_existing_artifact_constraint_mismatch_returns_structured_error(self) -> None:
        request = load_request_fixture()
        request["constraints"] = dict(request["constraints"], include_debt=False)

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        self.assertIn("include_debt", {item["constraint"] for item in response["error"]["detail"]["violations"]})

    def test_existing_artifact_consulted_status_obeys_uncertainty_constraints(self) -> None:
        request = load_request_fixture()
        request["constraints"] = dict(request["constraints"], include_inferred=False)
        include = set(request["source_scope"]["include"])
        index = copy.deepcopy(bundle_module._load_example_index(include))
        bundle_ref = "examples/bundles/add-continuity-bundle-tool.bundle.yaml"
        bundle = index["data_by_path_ref"][bundle_ref]
        bundle["inferred"] = []
        index["data_by_path_ref"]["examples/manifests/add-continuity-bundle-tool.manifest.yaml"]["inferred"] = []
        bundle["sources"]["consulted"][0]["status"] = "inferred"

        with patch.object(bundle_module, "_load_example_index", return_value=index):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        self.assertIn(
            "sources.consulted.status",
            {item["field"] for item in response["error"]["detail"]["violations"]},
        )

    def test_existing_artifact_referenced_entity_status_obeys_uncertainty_constraints(self) -> None:
        request = load_request_fixture()
        request["constraints"] = dict(request["constraints"], include_inferred=False)
        include = set(request["source_scope"]["include"])
        index = copy.deepcopy(bundle_module._load_example_index(include))
        bundle_ref = "examples/bundles/add-continuity-bundle-tool.bundle.yaml"
        manifest_ref = "examples/manifests/add-continuity-bundle-tool.manifest.yaml"
        index["data_by_path_ref"][bundle_ref]["inferred"] = []
        index["data_by_path_ref"][manifest_ref]["inferred"] = []
        index["data_by_id"]["rel.bundle-tool-produces-bundle"]["status"] = "inferred"

        with patch.object(bundle_module, "_load_example_index", return_value=index):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        matching_violations = [
            item
            for item in response["error"]["detail"]["violations"]
            if item.get("entity_ref") == "rel.bundle-tool-produces-bundle"
        ]
        self.assertTrue(matching_violations)
        self.assertEqual({item["constraint"] for item in matching_violations}, {"include_inferred"})
        self.assertIn("relation_refs.entity_status", {item["field"] for item in matching_violations})

    def test_generate_missing_honors_false_uncertainty_constraints(self) -> None:
        task_id = "task.generated-filtered"
        self.remove_generated_task_files(task_id)
        self.addCleanup(self.remove_generated_task_files, task_id)
        request = load_request_fixture()
        request["task"] = {"id": task_id, "summary": "Generate a constraint-filtered recovery surface."}
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        request["constraints"] = dict(
            request["constraints"],
            include_inferred=False,
            include_stale_candidates=False,
            include_debt=False,
        )
        request["output"] = dict(request["output"], artifact_mode="generate_missing")

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        bundle = yaml.safe_load((self.fixture_root / response["data"]["bundle_ref"]).read_text(encoding="utf-8"))
        manifest = yaml.safe_load((self.fixture_root / response["data"]["manifest_ref"]).read_text(encoding="utf-8"))
        self.assertEqual(bundle["inferred"], [])
        self.assertEqual(bundle["stale_candidates"], [])
        self.assertEqual(manifest["inferred"], [])
        self.assertEqual(manifest["stale_candidates"], [])
        self.assertEqual(manifest["debt"], [])
        self.assertEqual(response["data"]["debt_refs"], [])

    def test_generate_missing_refuses_slug_collision_without_overwrite(self) -> None:
        slug = "task-a"
        self.remove_generated_task_files(slug)
        self.addCleanup(self.remove_generated_task_files, slug)
        first_request = load_request_fixture()
        first_request["task"] = {"id": "task/a", "summary": "First colliding generated task."}
        first_request["target_refs"] = ["unit.continuity-bundle-tool"]
        first_request["output"] = dict(first_request["output"], artifact_mode="generate_missing")

        first_response = build_continuity_bundle_response(first_request)
        first_bundle = yaml.safe_load((self.generated_root / f"{slug}.bundle.yaml").read_text(encoding="utf-8"))
        second_request = copy.deepcopy(first_request)
        second_request["task"] = {"id": "task-a", "summary": "Second colliding generated task."}
        second_response = build_continuity_bundle_response(second_request)
        preserved_bundle = yaml.safe_load((self.generated_root / f"{slug}.bundle.yaml").read_text(encoding="utf-8"))

        self.assertTrue(first_response["ok"])
        assert_response_matches_schema(self, second_response)
        self.assertFalse(second_response["ok"])
        self.assertEqual(second_response["error"]["code"], "generated_artifact_exists")
        self.assertEqual(first_bundle["task"]["id"], "task/a")
        self.assertEqual(preserved_bundle["task"]["id"], "task/a")

    def test_generate_missing_rejects_generated_directory_symlink(self) -> None:
        request = load_request_fixture()
        request["task"] = {"id": "task.generated-symlink", "summary": "Reject generated path escape."}
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        request["output"] = dict(request["output"], artifact_mode="generate_missing")
        with tempfile.TemporaryDirectory(dir=self.fixture_root / "var") as inside_parent, tempfile.TemporaryDirectory() as outside_dir:
            generated_link = Path(inside_parent) / "continuity"
            generated_link.symlink_to(outside_dir, target_is_directory=True)
            with patch.object(bundle_module, "GENERATED_DIR", generated_link):
                response = build_continuity_bundle_response(request)
            outside_files = list(Path(outside_dir).iterdir())

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "generated_path_invalid")
        self.assertEqual(outside_files, [])

    def test_generate_missing_rolls_back_bundle_when_manifest_commit_fails(self) -> None:
        task_id = "task.generated-rollback"
        self.remove_generated_task_files(task_id)
        self.addCleanup(self.remove_generated_task_files, task_id)
        request = load_request_fixture()
        request["task"] = {"id": task_id, "summary": "Roll back a failed generated pair commit."}
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        request["output"] = dict(request["output"], artifact_mode="generate_missing")
        original_link = bundle_module.os.link
        call_count = 0

        def fail_second_link(source: Path, destination: Path) -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise OSError("injected manifest link failure")
            original_link(source, destination)

        with patch.object(bundle_module.os, "link", side_effect=fail_second_link):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_write_failed")
        self.assertFalse((self.generated_root / f"{task_id}.bundle.yaml").exists())
        self.assertFalse((self.generated_root / f"{task_id}.manifest.yaml").exists())

    def test_response_validation_failure_happens_before_generated_pair_commit(self) -> None:
        task_id = "task.invalid-response"
        self.remove_generated_task_files(task_id)
        self.addCleanup(self.remove_generated_task_files, task_id)
        request = load_request_fixture()
        request["task"] = {"id": task_id, "summary": "Do not commit before response validation."}
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        request["output"] = dict(request["output"], artifact_mode="generate_missing")
        original_validate = bundle_module._validate_mapping

        def fail_success_response(payload: dict, schema_path: Path) -> list[str]:
            errors = original_validate(payload, schema_path)
            if schema_path == self.fixture_paths["RESPONSE_SCHEMA"] and payload.get("ok") is True:
                return errors + ["injected response validation failure"]
            return errors

        with patch.object(bundle_module, "_validate_mapping", side_effect=fail_success_response):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "response_generation_invalid")
        self.assertFalse((self.generated_root / f"{task_id}.bundle.yaml").exists())
        self.assertFalse((self.generated_root / f"{task_id}.manifest.yaml").exists())

    def test_fragment_target_resolves_to_detail_ref(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["design.continuity-boundary"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        self.assertIn("examples/fragments/design.boundary.yaml", response["data"]["detail_refs"])

    def test_document_target_resolves_to_detail_ref(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["docs/boundary.md"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        self.assertIn("docs/boundary.md", response["data"]["detail_refs"])

    def test_declared_external_endpoint_selects_incident_relation(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["schema.continuity-bundle-v0"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        self.assertIn("rel.bundle-tool-depends-on-bundle-schema", response["data"]["relation_refs"])

    def test_undeclared_external_prefix_is_unknown(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["artifact.unrelated-project"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "unknown_target_ref")

    def test_target_excluded_by_source_scope_fails(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["docs/boundary.md"]
        request["source_scope"]["include"].remove("docs")

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "target_ref_excluded_by_source_scope")
        self.assertEqual(response["error"]["detail"]["required_family"], "docs")

    def test_internal_relation_endpoint_cannot_bypass_excluded_node_scope(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        request["source_scope"]["include"] = ["relations", "bundles", "manifests"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "target_ref_excluded_by_source_scope")
        self.assertEqual(response["error"]["detail"]["required_family"], "nodes")

    def test_partial_target_resolution_fails_whole_request(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = [
            "unit.continuity-bundle-tool",
            "examples/folios/continuity-concentrator-prototype.folio.yaml",
        ]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "unsupported_target_kind")

    def test_path_traversal_is_rejected(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["docs/../../.zshrc"]

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "invalid_target_ref")

    def test_symlink_escape_is_rejected(self) -> None:
        request = load_request_fixture()
        with tempfile.TemporaryDirectory(dir=self.fixture_root / "docs") as inside_dir, tempfile.TemporaryDirectory() as outside_dir:
            outside_file = Path(outside_dir) / "outside.md"
            outside_file.write_text("outside", encoding="utf-8")
            link = Path(inside_dir) / "escape.md"
            link.symlink_to(outside_file)
            request["target_refs"] = [link.relative_to(self.fixture_root).as_posix()]

            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "invalid_target_ref")

    def test_path_symlink_cannot_cross_source_family(self) -> None:
        request = load_request_fixture()
        with tempfile.TemporaryDirectory(dir=self.fixture_root / "docs") as inside_dir:
            link = Path(inside_dir) / "node-link.yaml"
            link.symlink_to(self.fixture_root / "examples" / "nodes" / "unit.continuity-bundle-tool.yaml")
            request["target_refs"] = [link.relative_to(self.fixture_root).as_posix()]

            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "invalid_target_ref")
        self.assertEqual(response["error"]["detail"]["expected_family"], "docs")
        self.assertEqual(response["error"]["detail"]["canonical_family"], "nodes")

    def test_scope_limits_yaml_reads_and_output_refs(self) -> None:
        request = load_request_fixture()
        request.pop("target_refs")
        request["source_scope"]["include"] = ["bundles", "manifests"]
        loaded_refs: list[str] = []
        original_load_yaml = bundle_module._load_yaml

        def tracked_load_yaml(path: Path) -> dict:
            loaded_refs.append(path.relative_to(self.fixture_root).as_posix())
            return original_load_yaml(path)

        with patch.object(bundle_module, "_load_yaml", side_effect=tracked_load_yaml):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        self.assertTrue(loaded_refs)
        self.assertTrue(
            all(ref.startswith(("examples/bundles/", "examples/manifests/")) for ref in loaded_refs),
            loaded_refs,
        )
        self.assertEqual(
            response["data"]["detail_refs"],
            [
                "examples/bundles/add-continuity-bundle-tool.bundle.yaml",
                "examples/manifests/add-continuity-bundle-tool.manifest.yaml",
            ],
        )
        self.assertEqual(response["data"]["read_elision"]["status"], "not_supported")
        self.assertFalse(
            any(ref.startswith("docs/") or ref == "README.md" for ref in response["data"]["detail_refs"])
        )

    def test_explicit_inferred_target_disallowed_by_constraint(self) -> None:
        task_id = "task.inferred-target"
        self.remove_generated_task_files(task_id)
        self.addCleanup(self.remove_generated_task_files, task_id)
        request = load_request_fixture()
        request["task"] = {"id": task_id, "summary": "Reject an inferred explicit relation target."}
        request["target_refs"] = ["rel.bundle-tool-depends-on-bundle-schema"]
        request["constraints"] = dict(request["constraints"], include_inferred=False)
        request["output"] = dict(request["output"], artifact_mode="generate_missing")
        include = set(request["source_scope"]["include"])
        index = bundle_module._load_example_index(include)
        index = copy.deepcopy(index)
        index["data_by_id"]["rel.bundle-tool-depends-on-bundle-schema"]["status"] = "inferred"

        with patch.object(bundle_module, "_load_example_index", return_value=index):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "target_ref_excluded_by_constraints")
        self.assertFalse((self.generated_root / f"{task_id}.bundle.yaml").exists())

    def test_status_constraints_apply_to_ancestor_and_relation_expansion(self) -> None:
        task_id = "task.filtered-expansion"
        self.remove_generated_task_files(task_id)
        self.addCleanup(self.remove_generated_task_files, task_id)
        request = load_request_fixture()
        request["task"] = {"id": task_id, "summary": "Filter inferred and stale graph expansion."}
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        request["constraints"] = dict(
            request["constraints"], include_inferred=False, include_stale_candidates=False
        )
        request["output"] = dict(request["output"], artifact_mode="generate_missing")
        include = set(request["source_scope"]["include"])
        index = copy.deepcopy(bundle_module._load_example_index(include))
        index["data_by_id"]["area.model-foundation"]["status"] = "inferred"
        index["data_by_id"]["rel.bundle-tool-depends-on-bundle-schema"]["status"] = "stale"

        with patch.object(bundle_module, "_load_example_index", return_value=index):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertTrue(response["ok"])
        self.assertNotIn("area.model-foundation", response["data"]["node_refs"])
        self.assertNotIn("rel.area-contains-unit-bundle-tool", response["data"]["relation_refs"])
        self.assertNotIn("rel.bundle-tool-depends-on-bundle-schema", response["data"]["relation_refs"])

    def test_external_endpoint_status_constraint_returns_target_error(self) -> None:
        for status, constraint_name in (
            ("inferred", "include_inferred"),
            ("stale", "include_stale_candidates"),
        ):
            with self.subTest(status=status):
                request = load_request_fixture()
                request["target_refs"] = ["schema.continuity-bundle-v0"]
                request["constraints"] = dict(request["constraints"], **{constraint_name: False})
                include = set(request["source_scope"]["include"])
                index = copy.deepcopy(bundle_module._load_example_index(include))
                index["data_by_id"]["rel.bundle-tool-depends-on-bundle-schema"]["status"] = status

                with patch.object(bundle_module, "_load_example_index", return_value=index):
                    response = build_continuity_bundle_response(request)

                assert_response_matches_schema(self, response)
                self.assertFalse(response["ok"])
                self.assertEqual(response["error"]["code"], "target_ref_excluded_by_constraints")
                self.assertEqual(response["error"]["detail"]["constraint"], constraint_name)

    def test_parent_cycle_returns_finite_structured_error(self) -> None:
        request = load_request_fixture()
        request["target_refs"] = ["unit.continuity-bundle-tool"]
        include = set(request["source_scope"]["include"])
        index = copy.deepcopy(bundle_module._load_example_index(include))
        index["data_by_id"]["project.continuity-concentrator"]["parent"] = "unit.continuity-bundle-tool"

        with patch.object(bundle_module, "_load_example_index", return_value=index):
            response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "graph_cycle_detected")
        self.assertEqual(
            response["error"]["detail"]["cycle_refs"],
            [
                "unit.continuity-bundle-tool",
                "area.model-foundation",
                "project.continuity-concentrator",
                "unit.continuity-bundle-tool",
            ],
        )

    def test_malformed_included_yaml_returns_source_load_failed(self) -> None:
        malformed_path = self.fixture_root / "examples" / "nodes" / "zz-phase-a1-malformed.yaml"
        malformed_path.write_text("id: [", encoding="utf-8")
        self.addCleanup(malformed_path.unlink, missing_ok=True)

        response = build_continuity_bundle_response(load_request_fixture())

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_load_failed")
        self.assertEqual(response["error"]["detail"]["source_ref"], "examples/nodes/zz-phase-a1-malformed.yaml")

    def test_invalid_utf8_included_yaml_returns_source_load_failed(self) -> None:
        invalid_path = self.fixture_root / "examples" / "nodes" / "zz-phase-a1-invalid-utf8.yaml"
        invalid_path.write_bytes(b"\xff\xfe")
        self.addCleanup(invalid_path.unlink, missing_ok=True)

        response = build_continuity_bundle_response(load_request_fixture())

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_load_failed")
        self.assertEqual(response["error"]["detail"]["source_ref"], "examples/nodes/zz-phase-a1-invalid-utf8.yaml")

    def test_included_family_symlink_escape_is_rejected_before_read(self) -> None:
        link = self.fixture_root / "examples" / "nodes" / "zz-phase-a1-source-escape.yaml"
        with tempfile.TemporaryDirectory() as outside_dir:
            outside = Path(outside_dir) / "outside.yaml"
            outside.write_text("schema_version: continuity-node/v0\nid: outside\n", encoding="utf-8")
            link.symlink_to(outside)
            self.addCleanup(link.unlink, missing_ok=True)

            response = build_continuity_bundle_response(load_request_fixture())

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_scope_violation")
        self.assertEqual(response["error"]["detail"]["source_ref"], "examples/nodes/zz-phase-a1-source-escape.yaml")

    def test_family_directory_symlink_cannot_read_an_excluded_family(self) -> None:
        family = self.fixture_root / "examples/fragments"
        redirected = self.fixture_root / "docs/redirected-fragments"
        family.rename(redirected)
        family.symlink_to(redirected, target_is_directory=True)
        request = load_request_fixture()
        request["source_scope"]["include"].remove("docs")
        request["target_refs"] = ["design.continuity-boundary"]
        loaded_paths = []
        original_load = bundle_module._load_yaml

        def track_load(path):
            loaded_paths.append(path.resolve())
            return original_load(path)

        with patch.object(bundle_module, "_load_yaml", side_effect=track_load):
            response = build_continuity_bundle_response(request)
        self.assertFalse(response["ok"], response)
        self.assertEqual("source_scope_violation", response["error"]["code"])
        self.assertFalse(any(path.is_relative_to(redirected) for path in loaded_paths))
        assert_response_matches_schema(self, response)

    def test_examples_directory_symlink_cannot_redefine_allowed_source_root(self) -> None:
        examples = self.fixture_root / "examples"
        redirected = self.fixture_root / "docs/redirected-examples"
        examples.rename(redirected)
        examples.symlink_to(redirected, target_is_directory=True)
        with patch.object(bundle_module, "_load_yaml") as loader:
            response = build_continuity_bundle_response(load_request_fixture())
        self.assertFalse(response["ok"], response)
        self.assertEqual("source_scope_violation", response["error"]["code"])
        loader.assert_not_called()
        assert_response_matches_schema(self, response)

    def test_unselected_family_symlink_does_not_change_permitted_selection(self) -> None:
        request = load_request_fixture()
        request["source_scope"]["include"].remove("fragments")
        request["target_refs"] = ["docs/boundary.md"]
        expected = build_continuity_bundle_response(request)
        self.assertTrue(expected["ok"], expected)
        family = self.fixture_root / "examples/fragments"
        redirected = self.fixture_root / "docs/redirected-fragments"
        family.rename(redirected)
        family.symlink_to(redirected, target_is_directory=True)
        self.assertEqual(expected, build_continuity_bundle_response(request))

    def test_missing_family_keeps_existing_empty_index_behavior(self) -> None:
        family = self.fixture_root / "examples/fragments"
        family.rename(self.fixture_root / "docs/relocated-fragments")
        index = bundle_module._load_example_index({"fragments"})
        self.assertEqual([], index["paths_by_family"]["fragments"])

    def test_duplicate_bundle_source_identity_returns_structured_error(self) -> None:
        original_load_yaml = bundle_module._load_yaml

        def duplicate_source_load(path: Path) -> dict:
            data = original_load_yaml(path)
            if path.name == "add-continuity-bundle-tool.bundle.yaml":
                data = copy.deepcopy(data)
                data["sources"]["consulted"].append(copy.deepcopy(data["sources"]["consulted"][0]))
            return data

        with patch.object(bundle_module, "_load_yaml", side_effect=duplicate_source_load):
            response = build_continuity_bundle_response(load_request_fixture())

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_identity_conflict")

    def test_max_items_returns_structured_error_instead_of_truncating(self) -> None:
        request = load_request_fixture()
        request["constraints"] = dict(request["constraints"], max_items=2)

        response = build_continuity_bundle_response(request)

        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "selection_exceeds_max_items")
        self.assertEqual(response["error"]["detail"]["max_items"], 2)
        self.assertEqual(response["error"]["detail"]["selected_count"], 9)


class ContinuityBundleMcpSmokeTests(ControlledBundleFixture, unittest.IsolatedAsyncioTestCase):
    async def test_stdio_server_rejects_redirected_source_family(self) -> None:
        family = self.fixture_root / "examples/fragments"
        redirected = self.fixture_root / "docs/redirected-fragments"
        family.rename(redirected)
        family.symlink_to(redirected, target_is_directory=True)
        request = load_request_fixture()
        request["source_scope"]["include"].remove("docs")
        request["target_refs"] = ["design.continuity-boundary"]
        with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
            async with stdio_client(self.fixture_server(), errlog=errlog) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool("continuity_bundle", {"request": request})
        self.assertFalse(result.isError)
        self.assertFalse(result.structuredContent["ok"], result.structuredContent)
        self.assertEqual("source_scope_violation", result.structuredContent["error"]["code"])

    async def test_stdio_server_lists_and_calls_continuity_bundle(self) -> None:
        request = load_request_fixture()
        expected_response = load_response_fixture()
        server = self.fixture_server()
        asyncio_logger = logging.getLogger("asyncio")
        previous_level = asyncio_logger.level

        try:
            asyncio_logger.setLevel(logging.WARNING)
            with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
                async with stdio_client(server, errlog=errlog) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        result = await session.call_tool("continuity_bundle", {"request": request})
        finally:
            asyncio_logger.setLevel(previous_level)

        self.assertIn("continuity_bundle", [tool.name for tool in tools.tools])
        self.assertFalse(result.isError)
        self.assertEqual(result.structuredContent, expected_response)

    async def test_stdio_server_rejects_source_mtime_after_current_marker(self) -> None:
        request = load_request_fixture()
        source_path = self.fixture_root / "docs" / "mcp-continuity-bundle-contract.md"
        source_stat = source_path.stat()
        bundle = yaml.safe_load(
            (self.fixture_root / "examples" / "bundles" / "add-continuity-bundle-tool.bundle.yaml").read_text(
                encoding="utf-8"
            )
        )
        marker = datetime.fromisoformat(bundle["generated_at"])
        injected_mtime_ns = int((marker.timestamp() + 60) * 1_000_000_000)
        server = self.fixture_server()

        try:
            os.utime(source_path, ns=(source_stat.st_atime_ns, injected_mtime_ns))
            with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
                async with stdio_client(server, errlog=errlog) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        result = await session.call_tool("continuity_bundle", {"request": request})
        finally:
            os.utime(source_path, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))

        self.assertFalse(result.isError)
        response = result.structuredContent
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        stale_refs = {
            item.get("source_ref")
            for item in response["error"]["detail"]["violations"]
            if item.get("constraint") == "freshness_current_state"
        }
        self.assertIn("docs/mcp-continuity-bundle-contract.md", stale_refs)

    async def test_stdio_server_enforces_task_local_escalation_cases(self) -> None:
        unrelated_request = load_request_fixture()
        unrelated_request["target_refs"] = ["docs/boundary.md"]
        activation_request = load_request_fixture()
        activation_request["target_refs"] = ["examples/fragments/decision.activation-path-pending-v0.yaml"]
        missing_required_request = load_request_fixture()
        missing_required_request["target_refs"] = ["project.continuity-concentrator"]
        missing_required_request["source_scope"]["include"].remove("docs")
        generated_task_id = "task.mcp-generated-unrelated"
        self.remove_generated_task_files(generated_task_id)
        self.addCleanup(self.remove_generated_task_files, generated_task_id)
        generation_request = load_request_fixture()
        generation_request["task"] = {
            "id": generated_task_id,
            "summary": "Generate an unrelated boundary documentation recovery surface through MCP.",
        }
        generation_request["target_refs"] = ["docs/boundary.md"]
        generation_request["output"] = dict(generation_request["output"], artifact_mode="generate_missing")
        server = self.fixture_server()

        with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
            async with stdio_client(server, errlog=errlog) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    unrelated = await session.call_tool("continuity_bundle", {"request": unrelated_request})
                    activation = await session.call_tool("continuity_bundle", {"request": activation_request})
                    missing_required = await session.call_tool(
                        "continuity_bundle", {"request": missing_required_request}
                    )
                    generation = await session.call_tool("continuity_bundle", {"request": generation_request})

        self.assertEqual(unrelated.structuredContent["data"]["read_elision"]["active_escalation_refs"], [])
        activation_refs = {
            item["ref"]
            for item in activation.structuredContent["data"]["read_elision"]["active_escalation_refs"]
        }
        self.assertEqual(activation_refs, {"examples/decisions/activation-path.pending.record.yaml"})
        self.assertFalse(missing_required.structuredContent["ok"])
        self.assertEqual(
            missing_required.structuredContent["error"]["detail"]["violations"][0]["required_ref"],
            "examples/decisions/activation-path.pending.record.yaml",
        )
        generation_refs = {
            item["ref"]
            for item in generation.structuredContent["data"]["read_elision"]["active_escalation_refs"]
        }
        self.assertEqual(generation_refs, {"docs/generated-artifact-lifecycle.md"})

    async def test_stdio_server_runs_from_fixture_root_without_repo_cwd(self) -> None:
        request = load_request_fixture()
        expected_response = load_response_fixture()
        server = self.fixture_server(cwd=Path(tempfile.gettempdir()))
        asyncio_logger = logging.getLogger("asyncio")
        previous_level = asyncio_logger.level

        try:
            asyncio_logger.setLevel(logging.WARNING)
            with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
                async with stdio_client(server, errlog=errlog) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        result = await session.call_tool("continuity_bundle", {"request": request})
        finally:
            asyncio_logger.setLevel(previous_level)

        self.assertIn("continuity_bundle", [tool.name for tool in tools.tools])
        self.assertFalse(result.isError)
        self.assertEqual(result.structuredContent, expected_response)


class ContinuityBundleLiveCheckoutFreshnessTests(unittest.TestCase):
    def test_live_checkout_changes_are_rejected_without_refreshing_legacy_marker(self) -> None:
        # This class deliberately uses the unmodified live checkout paths. The
        # fixture success cases above do not establish current v0 authority.
        self.assertEqual(bundle_module.PROJECT_ROOT, ROOT)
        marker_path = ROOT / "examples/bundles/add-continuity-bundle-tool.bundle.yaml"
        marker = datetime.fromisoformat(yaml.safe_load(marker_path.read_text(encoding="utf-8"))["generated_at"])
        source = ROOT / "docs/plugin-package.md"
        self.assertGreater(source.stat().st_mtime, marker.timestamp())
        response = continuity_bundle(load_request_fixture())
        assert_response_matches_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "artifact_constraints_unsatisfied")
        stale_refs = {
            item.get("source_ref")
            for item in response["error"]["detail"]["violations"]
            if item.get("constraint") == "freshness_current_state"
        }
        self.assertIn("docs/plugin-package.md", stale_refs)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
USAGE_DOC = ROOT / "docs" / "repo-local-usage.md"
README = ROOT / "README.md"
EXAMPLE_DOC = ROOT / "docs" / "example-artifacts.md"
PROTOTYPE_BRIEF = ROOT / "docs" / "prototype-brief-2026-06-25.md"
PROTOTYPE_ACCEPTANCE = ROOT / "docs" / "prototype-acceptance.md"
COHERENCE_DOC = ROOT / "docs" / "coherence-policy.md"
READ_ELISION_DOC = ROOT / "docs" / "read-elision.md"
MCP_RESPONSE = ROOT / "examples" / "mcp" / "continuity_bundle.response.yaml"
PROJECT_NODE = ROOT / "examples" / "nodes" / "project.continuity-concentrator.yaml"
TOOL_NODE = ROOT / "examples" / "nodes" / "unit.continuity-bundle-tool.yaml"
TASK_MANIFEST = ROOT / "examples" / "manifests" / "add-continuity-bundle-tool.manifest.yaml"
ACTIVE_VIEW = ROOT / "examples" / "views" / "schema-plus-inspection.yaml"


class RepoLocalUsageTests(unittest.TestCase):
    def test_usage_doc_matches_project_entrypoint_and_fixtures(self) -> None:
        doc = USAGE_DOC.read_text(encoding="utf-8")
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

        self.assertEqual(
            pyproject["project"]["scripts"]["continuity-concentrator-mcp"],
            "continuity_concentrator.mcp_server:main",
        )
        self.assertIn("continuity-concentrator-mcp", doc)
        self.assertIn("continuity_concentrator.mcp_server:main", doc)
        self.assertIn("examples/mcp/continuity_bundle.request.yaml", doc)
        self.assertIn("examples/mcp/continuity_bundle.response.yaml", doc)
        self.assertIn("continuity_bundle", doc)
        self.assertIn("has_usage_doc", doc)
        self.assertIn("has_coherence_doc", doc)
        self.assertIn("has_read_elision", doc)
        self.assertIn("active_escalation_count", doc)

    def test_usage_doc_keeps_runtime_activation_boundary(self) -> None:
        doc = USAGE_DOC.read_text(encoding="utf-8")

        self.assertIn("It does not install a plugin.", doc)
        self.assertIn("It does not register global MCP.", doc)
        self.assertIn("docs/activation-decision.md", doc)
        self.assertIn("codex plugin list", doc)
        self.assertIn("codex mcp list --json", doc)
        self.assertIn("Stop Conditions", doc)

    def test_recovery_surfaces_reference_usage_doc(self) -> None:
        for path in (README, EXAMPLE_DOC, PROTOTYPE_BRIEF, PROTOTYPE_ACCEPTANCE):
            self.assertIn("docs/repo-local-usage.md", path.read_text(encoding="utf-8"), f"{path} omits usage doc")

        response = yaml.safe_load(MCP_RESPONSE.read_text(encoding="utf-8"))

        self.assertIn("docs/repo-local-usage.md", response["data"]["detail_refs"])

    def test_read_elision_surface_is_discoverable(self) -> None:
        self.assertTrue(COHERENCE_DOC.is_file())
        self.assertTrue(READ_ELISION_DOC.is_file())
        for path in (README, EXAMPLE_DOC, PROTOTYPE_BRIEF, PROTOTYPE_ACCEPTANCE):
            self.assertIn("docs/coherence-policy.md", path.read_text(encoding="utf-8"), f"{path} omits coherence doc")
            self.assertIn("docs/read-elision.md", path.read_text(encoding="utf-8"), f"{path} omits read-elision doc")

        response = yaml.safe_load(MCP_RESPONSE.read_text(encoding="utf-8"))

        self.assertIn("read_elision", response["data"])
        self.assertIn("docs/coherence-policy.md", response["data"]["detail_refs"])
        self.assertIn("docs/read-elision.md", response["data"]["detail_refs"])
        self.assertIn("docs/coherence-policy.md", response["data"]["read_elision"]["basis_refs"])
        self.assertIn("docs/read-elision.md", response["data"]["read_elision"]["basis_refs"])
        self.assertTrue(response["data"]["read_elision"]["active_escalation_refs"])

    def test_current_recovery_surfaces_match_repo_local_cli_and_write_modes(self) -> None:
        current_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (README, PROJECT_NODE, TOOL_NODE, TASK_MANIFEST, ACTIVE_VIEW)
        )

        self.assertNotIn("No user-facing CLI", current_text)
        self.assertNotIn("read-only deterministic MCP", current_text)
        self.assertIn("repo-local CLI", current_text)
        self.assertIn("existing_only", current_text)
        self.assertIn("generate_missing", current_text)

    def test_dated_prototype_brief_is_marked_historical(self) -> None:
        brief = PROTOTYPE_BRIEF.read_text(encoding="utf-8")

        self.assertIn("historical snapshot", brief)
        self.assertIn("not current-state authority", brief)


if __name__ == "__main__":
    unittest.main()

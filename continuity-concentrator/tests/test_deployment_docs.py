from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
DEPLOYMENT_DOC = ROOT / "docs" / "mcp-deployment.md"
PLUGIN_DOC = ROOT / "docs" / "plugin-package.md"
ACTIVATION_DOC = ROOT / "docs" / "activation-decision.md"
README = ROOT / "README.md"
PROTOTYPE_BRIEF = ROOT / "docs" / "prototype-brief-2026-06-25.md"
DEBT_RECORD = ROOT / "examples" / "debts" / "add-continuity-bundle-tool.debt.yaml"


class DeploymentDocsTests(unittest.TestCase):
    def test_deployment_doc_matches_pyproject_entrypoint(self) -> None:
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        scripts = pyproject["project"]["scripts"]
        script_name = "continuity-concentrator-mcp"
        entrypoint = "continuity_concentrator.mcp_server:main"
        doc = DEPLOYMENT_DOC.read_text(encoding="utf-8")

        self.assertEqual(scripts[script_name], entrypoint)
        self.assertIn(script_name, doc)
        self.assertIn(entrypoint, doc)
        self.assertIn('uv run --python 3.13 --project "$REPO" continuity-concentrator-mcp', doc)
        self.assertIn(
            'codex mcp add continuity-concentrator -- uv run --python 3.13 --project "$REPO" continuity-concentrator-mcp',
            doc,
        )

    def test_recovery_surfaces_reference_deployment_doc(self) -> None:
        for path in (README, PROTOTYPE_BRIEF):
            self.assertIn("docs/mcp-deployment.md", path.read_text(encoding="utf-8"), f"{path} omits deployment doc")
        self.assertIn("docs/plugin-package.md", README.read_text(encoding="utf-8"))
        self.assertTrue(PLUGIN_DOC.is_file())
        self.assertIn("docs/activation-decision.md", README.read_text(encoding="utf-8"))
        self.assertTrue(ACTIVATION_DOC.is_file())

        debt = yaml.safe_load(DEBT_RECORD.read_text(encoding="utf-8"))
        registration_debt = next(
            item for item in debt["items"] if item["id"] == "debt.registration-and-skill-deployment"
        )

        self.assertEqual(registration_debt["status"], "open")
        self.assertIn("Project-local MCP deployment", registration_debt["summary"])
        self.assertIn("repo-local plugin package draft", registration_debt["summary"])
        self.assertIn("docs/activation-decision.md", registration_debt["next_action"])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = ROOT / "plugins" / "continuity-concentrator"
PLUGIN_MANIFEST = PLUGIN_ROOT / ".codex-plugin" / "plugin.json"
PLUGIN_MCP = PLUGIN_ROOT / ".mcp.json"
PROJECT_SKILL = ROOT / "skills" / "continuity-concentrator" / "SKILL.md"
PLUGIN_SKILL = PLUGIN_ROOT / "skills" / "continuity-concentrator" / "SKILL.md"
PLUGIN_DOC = ROOT / "docs" / "plugin-package.md"
DEBT_RECORD = ROOT / "examples" / "debts" / "add-continuity-bundle-tool.debt.yaml"


class PluginPackageTests(unittest.TestCase):
    def test_plugin_manifest_points_to_skill_and_mcp_config(self) -> None:
        manifest = json.loads(PLUGIN_MANIFEST.read_text(encoding="utf-8"))

        self.assertEqual(manifest["name"], "continuity-concentrator")
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertEqual(manifest["mcpServers"], "./.mcp.json")
        self.assertEqual(manifest["interface"]["displayName"], "Continuity Concentrator")
        self.assertIn("Read", manifest["interface"]["capabilities"])

    def test_plugin_mcp_config_matches_project_entrypoint(self) -> None:
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(
            pyproject["project"]["scripts"]["continuity-concentrator-mcp"],
            "continuity_concentrator.mcp_server:main",
        )

        mcp = json.loads(PLUGIN_MCP.read_text(encoding="utf-8"))
        server = mcp["mcpServers"]["continuity-concentrator"]

        self.assertEqual(server["command"], "continuity-concentrator-mcp")
        self.assertEqual(server["args"], ["--user-store"])
        self.assertNotIn("cwd", server)
        self.assertNotIn(str(ROOT), PLUGIN_MCP.read_text(encoding="utf-8"))

    def test_plugin_skill_copy_stays_in_sync_with_project_skill(self) -> None:
        self.assertEqual(
            PROJECT_SKILL.read_text(encoding="utf-8"),
            PLUGIN_SKILL.read_text(encoding="utf-8"),
        )

    def test_plugin_package_doc_records_install_boundary(self) -> None:
        doc = PLUGIN_DOC.read_text(encoding="utf-8")
        debt = DEBT_RECORD.read_text(encoding="utf-8")

        self.assertIn("--user-store", doc)
        self.assertIn("continuity-concentrator-mcp", doc)
        self.assertIn("CONTINUITY_STORE", doc)
        self.assertIn("repo-local plugin package draft exist", debt)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
ACTIVATION_DOC = ROOT / "docs" / "activation-decision.md"
ACTIVATION_RECORD = ROOT / "examples" / "decisions" / "activation-path.pending.record.yaml"
DEBT_RECORD = ROOT / "examples" / "debts" / "add-continuity-bundle-tool.debt.yaml"
MCP_RESPONSE = ROOT / "examples" / "mcp" / "continuity_bundle.response.yaml"


class ActivationDecisionTests(unittest.TestCase):
    def test_activation_doc_records_pending_human_decision(self) -> None:
        doc = ACTIVATION_DOC.read_text(encoding="utf-8")

        self.assertIn("Status: pending human decision.", doc)
        self.assertIn("It does not perform activation.", doc)
        self.assertIn("selected_path", doc)
        self.assertIn("repo_local_only", doc)
        self.assertIn("install_plugin", doc)
        self.assertIn("global_mcp_only", doc)
        self.assertIn("defer", doc)
        self.assertIn("Do not activate silently.", doc)

    def test_activation_doc_has_stop_conditions_and_command_shapes(self) -> None:
        doc = ACTIVATION_DOC.read_text(encoding="utf-8")

        self.assertIn("codex plugin add continuity-concentrator@<marketplace-name>", doc)
        self.assertIn("codex mcp add continuity-concentrator", doc)
        self.assertIn("codex mcp remove continuity-concentrator", doc)
        self.assertIn("Stop before activation", doc)
        self.assertIn("the user has not explicitly selected an activation path", doc)
        self.assertIn("examples/decisions/activation-path.pending.record.yaml", doc)

    def test_pending_activation_record_does_not_select_or_execute_path(self) -> None:
        record = yaml.safe_load(ACTIVATION_RECORD.read_text(encoding="utf-8"))

        self.assertEqual(record["schema_version"], "activation-decision-record/v0")
        self.assertIsNone(record["selected_path"])
        self.assertEqual(record["decision_status"], "pending")
        self.assertFalse(record["commands_executed"])
        self.assertTrue(record["pending_decision"])
        self.assertEqual(record["commands_to_run"], [])
        self.assertIn("docs/activation-decision.md", record["basis"])
        self.assertIn("examples/acceptance/prototype.acceptance-review-bundle.json", record["basis"])

    def test_debt_and_response_reference_activation_decision(self) -> None:
        debt = yaml.safe_load(DEBT_RECORD.read_text(encoding="utf-8"))
        registration_debt = next(
            item for item in debt["items"] if item["id"] == "debt.registration-and-skill-deployment"
        )
        response = yaml.safe_load(MCP_RESPONSE.read_text(encoding="utf-8"))

        self.assertEqual(registration_debt["status"], "open")
        self.assertIn("docs/activation-decision.md", registration_debt["next_action"])
        self.assertIn("docs/activation-decision.md", response["data"]["detail_refs"])
        self.assertIn("examples/decisions/activation-path.pending.record.yaml", response["data"]["detail_refs"])


if __name__ == "__main__":
    unittest.main()

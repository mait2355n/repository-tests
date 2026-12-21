from __future__ import annotations

import json
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE_DOC = ROOT / "docs" / "prototype-acceptance.md"
README = ROOT / "README.md"
PROTOTYPE_BRIEF = ROOT / "docs" / "prototype-brief-2026-06-25.md"
EXAMPLE_DOC = ROOT / "docs" / "example-artifacts.md"
MCP_RESPONSE = ROOT / "examples" / "mcp" / "continuity_bundle.response.yaml"
ACCEPTANCE_BUNDLE = ROOT / "examples" / "acceptance" / "prototype.acceptance-review-bundle.json"


class PrototypeAcceptanceTests(unittest.TestCase):
    def test_acceptance_doc_preserves_human_decision_boundary(self) -> None:
        doc = ACCEPTANCE_DOC.read_text(encoding="utf-8")

        self.assertIn("Status: human acceptance pending.", doc)
        self.assertIn("It does not accept the prototype on behalf of the user.", doc)
        self.assertIn("It does not run activation commands.", doc)
        self.assertIn("final human acceptance", doc)
        self.assertIn("docs/activation-decision.md", doc)
        self.assertIn("decision.activation-path-pending-v0", doc)

    def test_acceptance_doc_maps_criteria_to_evidence_and_risk(self) -> None:
        doc = ACCEPTANCE_DOC.read_text(encoding="utf-8")

        for heading in (
            "## Shallow Recovery Surface",
            "## Acceptance Criteria",
            "## Evidence Map",
            "## Latest Observed Verification",
            "## Unresolved Decisions",
            "## Residual Risk",
            "## Stop Conditions",
            "## Next Action",
        ):
            self.assertIn(heading, doc)
        self.assertIn("src/continuity_concentrator/bundle.py", doc)
        self.assertIn("tests/test_continuity_bundle_tool.py", doc)
        self.assertIn("docs/read-elision.md", doc)
        self.assertIn("read_elision", doc)
        self.assertIn("plugins/continuity-concentrator/.mcp.json", doc)

    def test_recovery_surfaces_reference_acceptance_doc(self) -> None:
        for path in (README, PROTOTYPE_BRIEF, EXAMPLE_DOC):
            self.assertIn("docs/prototype-acceptance.md", path.read_text(encoding="utf-8"), f"{path} omits acceptance doc")

        response = yaml.safe_load(MCP_RESPONSE.read_text(encoding="utf-8"))

        self.assertIn("docs/prototype-acceptance.md", response["data"]["detail_refs"])

    def test_acceptance_review_bundle_keeps_human_decision_pending(self) -> None:
        bundle = json.loads(ACCEPTANCE_BUNDLE.read_text(encoding="utf-8"))

        self.assertEqual(bundle["schema_version"], "acceptance-review-bundle/v1")
        self.assertEqual(bundle["final_human_decision"]["status"], "pending")
        self.assertEqual(bundle["final_human_decision"]["decided_by"], "")
        self.assertGreaterEqual(len(bundle["execution_evidence"]), 3)
        self.assertGreaterEqual(len(bundle["residual_risks"]), 3)
        residual_risks = {item["risk"] for item in bundle["residual_risks"]}
        self.assertIn("Runtime activation path remains pending human decision.", residual_risks)
        self.assertIn("Read-elision wording can be over-trusted as permission to skip evidence for risky edits.", residual_risks)
        self.assertIn("active_escalation_refs are rule-derived and response-local, not a full graph consistency solver.", residual_risks)

    def test_legacy_acceptance_preserves_dated_observation(self) -> None:
        # A historical test receipt must not be rewritten merely because v1
        # adds tests. Inventory size is not execution or acceptance evidence.
        doc = ACCEPTANCE_DOC.read_text(encoding="utf-8")
        bundle = json.loads(ACCEPTANCE_BUNDLE.read_text(encoding="utf-8"))
        execution_results = "\n".join(item["result"] for item in bundle["execution_evidence"])

        self.assertIn("Observed 2026-09-01", doc)
        self.assertIn("Observed 2026-09-01", execution_results)
        self.assertIn("Ran 114 tests", doc)
        self.assertIn("Ran 114 tests", execution_results)

    def test_recovery_surfaces_reference_acceptance_review_bundle(self) -> None:
        bundle_ref = "examples/acceptance/prototype.acceptance-review-bundle.json"

        self.assertTrue(ACCEPTANCE_BUNDLE.is_file())
        for path in (PROTOTYPE_BRIEF, EXAMPLE_DOC, ACCEPTANCE_DOC):
            self.assertIn(bundle_ref, path.read_text(encoding="utf-8"), f"{path} omits acceptance bundle")

        response = yaml.safe_load(MCP_RESPONSE.read_text(encoding="utf-8"))

        self.assertIn(bundle_ref, response["data"]["detail_refs"])


if __name__ == "__main__":
    unittest.main()

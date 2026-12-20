from __future__ import annotations

import asyncio
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from unittest import mock

from mcp.server.fastmcp.exceptions import ToolError
from semantic_guard.audit import (
    audit_claim_scope_v2,
    audit_invalidation_v2,
    audit_production_v2,
)
from semantic_guard.core import validate_audit_envelope
from semantic_guard.formal import (
    KernelExecutionError,
    KernelResult,
    KernelUnavailableError,
    kernel_root,
)
from semantic_guard.interfaces.cli_v2 import main
from semantic_guard.interfaces.mcp_v2 import mcp

RECORDED_AT = "2026-12-20T00:00:00Z"
FP = "a" * 64
RUN_KERNEL = "semantic_guard.audit.formal_claims.run_kernel"


def production_example(name):
    path = kernel_root().parent / "skills" / "semantic-implementation" / "examples" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def shared_origin_output():
    """Response from Lean 4.36.0 for the shared-origin example."""
    return {
        "chain": None,
        "changed_axes": [],
        "origins": [
            {"id": key, "nodes": nodes, "roots": ["ticket"], "unknown": [], "cycles": [], "complete": True}
            for key, nodes in (
                ("ticket", ["ticket"]),
                ("sheet", ["sheet", "ticket"]),
                ("proof", ["proof", "ticket"]),
            )
        ],
        "claims": [{
            "id": "capacity",
            "source": "sheet",
            "checks": [
                {"id": "proof", "relation": "shared", "roots": ["ticket"], "shared_nodes": ["ticket"]}
            ],
        }],
        "usage": {
            "declared": ["web"], "observed_reach": ["web", "sign"], "review": ["web", "sign"],
            "missing": [["web", "sign"]], "probe_only": [], "new": ["sign"], "outside": ["map"],
            "routes": [
                {"from": "capacity", "to": ["web", "sign"]},
                {"from": "web", "to": ["web", "sign"]},
                {"from": "sign", "to": ["sign"]},
                {"from": "map", "to": ["map"]},
            ],
        },
    }


class TestAuditFormalClaimsV2(unittest.TestCase):
    def test_claim_scope_clean_broken_held_and_unavailable(self) -> None:
        clean = KernelResult(
            operation="claim_scope",
            output={"consistent": True, "broken_links": [], "held": []},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=clean):
            env = audit_claim_scope_v2({"text": "提案pを採る。"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(env["evidence"][0]["tier"], "formal_lean")

        broken = KernelResult(
            operation="claim_scope",
            output={"consistent": False, "broken_links": [1], "held": []},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=broken):
            env_broken = audit_claim_scope_v2({"text": "broken"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env_broken)
        self.assertEqual(env_broken["disposition"], "block")
        self.assertEqual(env_broken["obligations"][0]["state"], "refuted")

        held = KernelResult(
            operation="claim_scope",
            output={"consistent": True, "broken_links": [], "held": ["s1"]},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=held):
            env_held = audit_claim_scope_v2({"text": "ambiguous"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env_held)
        self.assertEqual(env_held["disposition"], "warn")
        self.assertEqual(env_held["obligations"][0]["state"], "unproved")

        with mock.patch(
            "semantic_guard.audit.formal_claims.run_kernel",
            side_effect=KernelUnavailableError("unavailable"),
        ):
            env_unavail = audit_claim_scope_v2({"text": "x"}, recorded_at=RECORDED_AT)
        validate_audit_envelope(env_unavail)
        self.assertEqual(env_unavail["disposition"], "warn")
        self.assertEqual(env_unavail["obligations"][0]["state"], "unproved")

    def test_legacy_claim_scope_distinguishes_failed_execution_from_missing_lean(self):
        for error, reason in (
            (KernelExecutionError(), "kernel_execution_failed"),
            (KernelUnavailableError(), "formal_kernel_unavailable"),
        ):
            with mock.patch(RUN_KERNEL, side_effect=error):
                env = audit_claim_scope_v2({"events": [], "through_end": True})
            validate_audit_envelope(env)
            self.assertEqual((env["disposition"], env["evidence"]), ("warn", []))
            self.assertEqual(env["obligations"][0]["reason"], reason)
            self.assertEqual(env["unknowns"][0]["reason"], reason)
            self.assertNotIn("production", env["unknowns"][0]["question"])

    def test_production_shared_and_missing_and_unavailable(self) -> None:
        flagged = KernelResult("production", shared_origin_output(), "native", FP)
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=flagged):
            env = audit_production_v2(production_example("shared-origin"), recorded_at=RECORDED_AT)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(env["obligations"][0]["state"], "refuted")
        self.assertEqual(env["governance"]["invalidated_targets"], ["web", "sign"])
        self.assertEqual(len(env["findings"]), 2)

        with mock.patch(
            "semantic_guard.audit.formal_claims.run_kernel",
            side_effect=KernelUnavailableError("unavailable"),
        ):
            env_unavail = audit_production_v2(production_example("survey"), recorded_at=RECORDED_AT)
        validate_audit_envelope(env_unavail)
        self.assertEqual(env_unavail["disposition"], "warn")
        self.assertEqual(env_unavail["obligations"][0]["state"], "unproved")

    def test_invalidation_lean_and_python_mirror(self) -> None:
        edges = [("req.1", "plan.1"), ("plan.1", "diff.1"), ("diff.1", "done.1")]
        lean_res = KernelResult(
            operation="epistemic_invalidation",
            output={"changed": ["req.1"], "invalidated": ["diff.1", "done.1", "plan.1", "req.1"]},
            mode="native",
            fingerprint=FP,
        )
        with mock.patch("semantic_guard.audit.formal_claims.run_kernel", return_value=lean_res):
            env_lean = audit_invalidation_v2(edges, ["req.1"], recorded_at=RECORDED_AT)
        validate_audit_envelope(env_lean)
        self.assertEqual(env_lean["disposition"], "pass")
        self.assertEqual(env_lean["evidence"][0]["tier"], "formal_lean")
        self.assertEqual(
            env_lean["governance"]["invalidated_targets"],
            ["diff.1", "done.1", "plan.1", "req.1"],
        )

        # Fallback to honest Python BFS mirror when Lean is unavailable
        with mock.patch(
            "semantic_guard.audit.formal_claims.run_kernel",
            side_effect=KernelUnavailableError("unavailable"),
        ):
            env_py = audit_invalidation_v2(edges, ["req.1"], recorded_at=RECORDED_AT)
        validate_audit_envelope(env_py)
        self.assertEqual(env_py["disposition"], "warn")
        self.assertEqual(env_py["obligations"][0]["state"], "unproved")
        self.assertEqual(env_py["evidence"][0]["tier"], "structured_doc")
        self.assertEqual(
            env_py["governance"]["invalidated_targets"],
            ["diff.1", "done.1", "plan.1", "req.1"],
        )


class TestProductionInput(unittest.TestCase):
    def assert_rejected(self, payload, path):
        with mock.patch(RUN_KERNEL) as execute:
            with self.assertRaises(ValueError) as ctx:
                audit_production_v2(payload)
            execute.assert_not_called()
        self.assertIn(f"production.{path}", str(ctx.exception))
        self.assertNotIn("private-content", str(ctx.exception))

    def test_all_twelve_fields_are_required_even_when_lean_is_absent(self):
        self.assert_rejected({}, "ids")
        example = production_example("survey")
        for key in example:
            with self.subTest(key=key):
                self.assert_rejected({k: v for k, v in example.items() if k != key}, key)
                self.assert_rejected({**example, key: "private-content"}, key)

    def test_production_rows_and_edges_report_indices(self):
        example = production_example("shared-origin")
        for key in ("ids", "roots", "unknown", "changed", "outputs"):
            self.assert_rejected({**example, key: ["a", 1]}, f"{key}[1]")
        for key in ("parents", "declared", "observed", "probes"):
            for bad in (["a"], ["a", "b", "c"], "ab", {"private-content": "b"}):
                self.assert_rejected({**example, key: [bad]}, f"{key}[0]")
            self.assert_rejected({**example, key: [["a", None]]}, f"{key}[0][1]")
        claim = example["claims"][0]
        axis = production_example("survey")["reading"][0]
        for key, row, path in (
            ("claims", None, "claims[0]"),
            ("claims", {"id": "private-content", "checks": []}, "claims[0].source"),
            ("claims", {**claim, "id": 4}, "claims[0].id"),
            ("claims", {**claim, "source": []}, "claims[0].source"),
            ("claims", {**claim, "checks": [False]}, "claims[0].checks[0]"),
            ("reading", {**axis, "axis": []}, "reading[0].axis"),
            ("reading", {**axis, "before": None}, "reading[0].before"),
            ("reading", {**axis, "after": [False]}, "reading[0].after[0]"),
        ):
            self.assert_rejected({**example, key: [row]}, path)

    def test_draft_rules_enforce_kernel_bounds_and_nullability(self):
        body = production_example("notice")
        chain = body["chain"]
        rule = chain["rules"][0]
        for changes, path in (
            ({"schema": "private-content"}, "chain.schema"),
            ({"rules": [], "flow": []}, "chain"),
            ({"rules": [rule] * 256}, "chain"),
            ({"rules": [{k: v for k, v in rule.items() if k != "seen"}]}, "chain.rules[0].seen"),
        ):
            self.assert_rejected({**body, "chain": {**chain, **changes}}, path)
        for changes, path in (
            ({"fields": []}, "fields"),
            ({"fields": [str(i) for i in range(11)]}, "fields"),
            ({"fields": ["a", "a"]}, "fields[1]"),
            ({"fields": ["a", " \t"]}, "fields[1]"),
            ({"request": None, "spec": None}, "request"),
            ({"request": [[]] * 129}, "request"),
            ({"request": [[1] * 41]}, "request[0]"),
            ({"seen": []}, "seen"),
            ({"seen": [True, 1]}, "seen[1]"),
            *(({"request": [[x]]}, "request[0][0]") for x in (True, 1.0, 0, -3, "private-content")),
        ):
            payload = {**body, "chain": {**chain, "rules": [{**rule, **changes}]}}
            self.assert_rejected(payload, f"chain.rules[0].{path}")

    def test_draft_flow_checks_labels_types_and_optional_expected(self):
        body = production_example("notice")
        chain = body["chain"]
        flow = chain["flow"][0]
        job = flow["jobs"][0]
        for changes, path in (
            ({"jobs": []}, "jobs"),
            ({"facts": flow["facts"] * 171}, "facts"),
            ({"facts": [{"name": "a", "value": "private-content"}]}, "facts[0].value"),
            ({"jobs": [{**job, "name": flow["facts"][0]["name"]}]}, "jobs[0].name"),
            ({"jobs": [{**job, "op": "private-content"}]}, "jobs[0].op"),
            ({"jobs": [{**job, "left": None}]}, "jobs[0].left"),
            ({"jobs": [{**job, "expected": None}]}, "jobs[0].expected"),
            ({"jobs": [{**job, "expected": [4]}]}, "jobs[0].expected[0]"),
        ):
            data = {**body, "chain": {**chain, "flow": [{**flow, **changes}]}}
            self.assert_rejected(data, f"chain.flow[0].{path}")

    def inputs_example(self):
        body = production_example("notice")
        chain = body["chain"]
        chain["schema"] = "production-chain/inputs-v1"
        chain["rules"][0].update(design=[[]], seen=[True, False])
        chain["flow"] = [{"name": "row", "facts": ["met"], "jobs": [["and", 0, 999]]}]
        return body

    def test_inputs_v1_requires_complete_rules_and_natural_references(self):
        for name, bad, path in (
            ("design", None, "design"),
            ("seen", [True, None], "seen[1]"),
            ("seen", None, "seen"),
        ):
            payload = self.inputs_example()
            payload["chain"]["rules"][0][name] = bad
            self.assert_rejected(payload, f"chain.rules[0].{path}")
        for job in ([], ["or", 1], ["or", 0, -1], ["and", False, 1], ["and", 1.0, 0], ["xor", 0, 1]):
            payload = self.inputs_example()
            payload["chain"]["flow"][0]["jobs"] = [job]
            self.assert_rejected(payload, "chain.flow[0].jobs[0]")

    def test_examples_partial_observations_and_unresolved_links_reach_lean_unchanged(self):
        draft = production_example("notice")
        draft["chain"]["rules"][0].update(request=[[-1]], spec=[], design=[[]], seen=[True, None])
        job = draft["chain"]["flow"][0]["jobs"][0]
        del job["expected"]
        job["left"] = "undeclared"
        draft["extra"] = "additional metadata"
        draft["parents"] = [("unregistered", "source")]
        examples = [production_example(name) for name in ("notice", "survey", "shared-origin")]
        for data in (draft, self.inputs_example(), *examples):
            original = deepcopy(data)
            with mock.patch(RUN_KERNEL, side_effect=KernelUnavailableError()) as execute:
                env = audit_production_v2(data)
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args, ("production", original))
            self.assertEqual(data, original)
            self.assertEqual(env["evidence"], [])
            self.assertEqual(env["obligations"][0]["reason"], "formal_kernel_unavailable")
            validate_audit_envelope(env)

    def test_cli_and_mcp_reject_bad_input_without_disclosing_text_or_starting_lean(self):
        data = production_example("survey")
        data["reading"][0]["after"] = "private-content"
        for payload, path in (({}, "production.ids"), (data, "production.reading[0].after")):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch(RUN_KERNEL) as execute:
                with redirect_stdout(out), redirect_stderr(err):
                    code = main(["claims", "--kind", "production", "--text", json.dumps(payload)])
                self.assertEqual((code, out.getvalue()), (2, ""))
                with self.assertRaises(ToolError) as ctx:
                    asyncio.run(mcp.call_tool("audit_claims", {"kind": "production", "payload": payload}))
                execute.assert_not_called()
            for message in (err.getvalue(), str(ctx.exception)):
                self.assertIn(path, message)
                self.assertNotIn("private-content", message)

    def test_cli_and_mcp_execution_failure_is_not_an_installation_error(self):
        data = production_example("notice")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch(RUN_KERNEL, side_effect=KernelExecutionError("private-content")):
            with redirect_stdout(out), redirect_stderr(err):
                code = main(
                    ["claims", "--kind", "production", "--text", json.dumps(data), "--fail-on", "warn"]
                )
            self.assertEqual((code, err.getvalue()), (3, ""))
            _, reply = asyncio.run(mcp.call_tool("audit_claims", {"kind": "production", "payload": data}))
        for env in (json.loads(out.getvalue()), reply):
            validate_audit_envelope(env)
            self.assertEqual((env["disposition"], env["evidence"]), ("warn", []))
            self.assertEqual(env["obligations"][0]["state"], "unproved")
            self.assertEqual(env["obligations"][0]["reason"], "kernel_execution_failed")
            self.assertEqual(env["unknowns"][0]["reason"], "kernel_execution_failed")
            self.assertIn("execution", env["unknowns"][0]["question"])
            self.assertNotIn("unavailable", json.dumps(env))
            self.assertNotIn("private-content", json.dumps(env))

    def test_valid_input_without_a_toolchain_stays_unproved(self):
        with mock.patch("semantic_guard.formal.runner.find_lean_toolchain", return_value=None):
            env = audit_production_v2(production_example("notice"), force_source=True)
        validate_audit_envelope(env)
        self.assertEqual((env["disposition"], env["evidence"]), ("warn", []))
        self.assertEqual(env["obligations"][0]["state"], "unproved")
        self.assertEqual(env["obligations"][0]["reason"], "formal_kernel_unavailable")
        self.assertEqual(env["unknowns"][0]["reason"], "formal_kernel_unavailable")
        self.assertIn("unavailable", env["limitations"][0])


class TestProductionOutput(unittest.TestCase):
    def replay(self, data, output):
        with mock.patch(RUN_KERNEL, return_value=KernelResult("production", output, "native", FP)):
            env = audit_production_v2(data)
        validate_audit_envelope(env)
        return env

    def assert_unproved(self, data, output):
        env = self.replay(data, output)
        self.assertEqual((env["disposition"], env["evidence"]), ("warn", []))
        self.assertEqual(env["obligations"][0]["state"], "unproved")
        self.assertEqual(env["obligations"][0]["reason"], "kernel_execution_failed")
        self.assertEqual(env["unknowns"][0]["reason"], "kernel_execution_failed")
        self.assertEqual(env["governance"]["invalidated_targets"], [])
        self.assertNotIn("private-content", json.dumps(env))

    def test_no_success_from_missing_or_incomplete_output(self):
        data = production_example("shared-origin")
        for broken in ({}, {"claims": [], "usage": {}}, None, []):
            self.assert_unproved(data, broken)
        original = shared_origin_output()
        for section in (None, "usage"):
            for key in (original if section is None else original[section]):
                with self.subTest(section=section, key=key):
                    output = deepcopy(original)
                    del (output if section is None else output[section])[key]
                    self.assert_unproved(data, output)

    def test_origins_claims_and_comparisons_must_correspond_to_input(self):
        data = production_example("shared-origin")
        for path, bad in (
            (("origins",), []),
            (("origins", 0, "id"), "private-content"),
            (("origins", 1, "complete"), 1),
            (("claims",), []),
            (("claims", 0), []),
            (("claims", 0, "id"), "other"),
            (("claims", 0, "source"), "other"),
            (("claims", 0, "checks"), []),
            (("claims", 0, "checks", 0), "private-content"),
            (("claims", 0, "checks", 0, "id"), "other"),
            (("claims", 0, "checks", 0, "relation"), "private-content"),
            (("claims", 0, "checks", 0, "roots"), "ticket"),
        ):
            with self.subTest(path=path):
                output = shared_origin_output()
                item = output
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = bad
                self.assert_unproved(data, output)

    def test_usage_needs_typed_arrays_and_corresponding_edges_and_outputs(self):
        data = production_example("shared-origin")
        for key, bad in (
            ("missing", None),
            ("missing", [["web"]]),
            ("missing", [["web", 1]]),
            ("missing", [["web", "private-content"]]),
            ("probe_only", [["web", []]]),
            ("probe_only", [["web", "sign"]]),
            ("review", "web"),
            ("review", [["web"]]),
            ("review", ["web", "private-content"]),
            ("outside", []),
            ("routes", [{"from": "web", "to": "web"}]),
        ):
            with self.subTest(key=key, bad=bad):
                output = shared_origin_output()
                output["usage"][key] = bad
                self.assert_unproved(data, output)

    def test_complete_chain_and_correspondence_of_draft_jobs(self):
        body = production_example("notice")
        body["chain"]["rules"] = []
        flow = body["chain"]["flow"][0]
        flow["jobs"] = flow["jobs"][:1]
        flow["facts"] = flow["facts"][:2]
        job = {
            "name": "案内本文", "value": "conflict", "computed": "conflict", "comparison": "matched",
            "expected": ["時刻", "名称"], "reads": ["時刻", "名称"], "reasons": ["時刻"],
            "computed-reasons": ["時刻"], "extra": [], "invalid": [], "missing": [], "review": [],
        }
        chain = {
            "schema": "production-chain/draft-results-v1",
            "rules": [],
            "flow": [{"name": "案内", "unused": [], "wellFormed": True, "jobs": [job]}],
        }
        output = {
            "origins": [], "changed_axes": [], "claims": [], "chain": chain,
            "usage": {
                "declared": [], "observed_reach": [], "review": [], "new": [], "outside": [],
                "missing": [], "probe_only": [], "routes": [],
            },
        }
        env = self.replay(body, output)
        self.assertEqual(env["disposition"], "pass")
        self.assertEqual(env["evidence"][0]["metadata"]["kernel_output"], output)
        for broken in (None, {}, {**chain, "schema": "production-chain/results-v1"}, {**chain, "flow": []}):
            self.assert_unproved(body, {**output, "chain": broken})
        for jobs in ([], [{**job, "name": "private-content"}], [job, job]):
            broken = deepcopy(output)
            broken["chain"]["flow"][0]["jobs"] = jobs
            self.assert_unproved(body, broken)


if __name__ == "__main__":
    unittest.main()

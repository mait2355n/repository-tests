"""Import and behavior contracts for the two public entry points.

Run this file with an isolated interpreter to exercise a built wheel too.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
import unittest
from pathlib import Path

import semantic_guard

NAMESPACES = ("semantic_guard", "semantic_guard_workflow")

# Keep the baseline explicit. A missing name in all three modules must fail.
EXPORTS = {
    "decision_frame_scales": (
        "NUMERIC_PROJECTION_SPECS",
        "SCALE_SPECS",
        "DirectionalScaleSpec",
        "NumericProjectionSpec",
        "OrderAxisSpec",
        "ScaleSpec",
        "all_comparison_terms",
        "all_measure_terms",
        "axis_for_measure",
        "match_directional_axis",
        "match_scale",
        "normalize_unit",
        "numeric_projection_for_scale",
        "numeric_unit_pattern",
        "scale_by_id",
    ),
    "direction_binding_core": ("DirectionBindingResolution", "resolve_direction_binding"),
    "direction_spaces": (
        "DIRECTION_SPACE_SPECS",
        "DirectionOptionSpec",
        "DirectionSpaceSpec",
        "direction_axis_ids",
        "direction_option_ids",
    ),
    "request_decision_frame": (
        "DECISION_FRAME_SCHEMA_VERSION",
        "PRECONDITION_ORDER_DIRECTION_RULE_ID",
        "PRECONDITION_OUTCOME_RULE_ID",
        "audit_precondition_sufficiency",
    ),
    "request_direction_binding": (
        "DIRECTION_BINDING_SCHEMA_VERSION",
        "audit_direction_binding_sufficiency",
        "direction_binding_contract_violations",
    ),
    "strict_schema": (
        "StrictDraft202012Validator",
        "matches_pattern",
        "strict_format_checker",
        "strict_pattern_text",
    ),
}


class SharedImplementationTests(unittest.TestCase):
    def test_both_import_paths_use_the_same_objects(self) -> None:
        for module, names in EXPORTS.items():
            with self.subTest(module=module):
                left, right = (importlib.import_module(f"{ns}.{module}") for ns in NAMESPACES)
                shared = importlib.import_module(f"_semantic_guard_shared.{module}")
                for entry in (left, right, shared):
                    self.assertEqual(tuple(entry.__all__), names)
                    for name in names:
                        self.assertIs(getattr(entry, name), getattr(shared, name), name)
                self.assertIsNot(left.__all__, right.__all__)
                self.assertIsNot(left.__all__, shared.__all__)
                self.assertIsNot(right.__all__, shared.__all__)

    def test_each_path_loads_without_the_other_public_namespaces(self) -> None:
        # Test fresh interpreters. Earlier imports can hide cycles in a single process.
        program = """
import importlib, sys
root, package, *modules = sys.argv[1:]
sys.path.insert(0, root)
for public in ("semantic_guard", "semantic_guard_workflow"):
    if public != package:
        sys.modules[public] = None
for name in modules:
    entry = importlib.import_module(package + "." + name)
    for exported in entry.__all__:
        getattr(entry, exported)
"""
        root = Path(semantic_guard.__file__).resolve().parents[1]
        for package in (*NAMESPACES, "_semantic_guard_shared"):
            with self.subTest(package=package):
                result = subprocess.run(
                    [sys.executable, "-I", "-c", program, str(root), package, *EXPORTS],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_named_type_aliases_stay_available_without_widening_wildcard_imports(self) -> None:
        from _semantic_guard_shared import decision_frame_scales as shared

        for namespace in NAMESPACES:
            entry = importlib.import_module(f"{namespace}.decision_frame_scales")
            for name in ("WitnessPolicy", "NumericOrder", "ScalePole"):
                self.assertNotIn(name, entry.__all__)
                self.assertIs(getattr(entry, name), getattr(shared, name))

    def test_results_survive_cross_namespace_calls(self) -> None:
        from semantic_guard.decision_frame_scales import scale_by_id
        from semantic_guard.direction_binding_core import DirectionBindingResolution
        from semantic_guard_workflow.decision_frame_scales import match_scale
        from semantic_guard_workflow.direction_binding_core import (
            resolve_direction_binding,
        )

        scale, pole = match_scale("体重", "重い")
        self.assertIsNotNone(scale)
        self.assertEqual(scale.scale_id, "body_mass")
        self.assertIs(scale, scale_by_id("body_mass"))
        self.assertEqual(pole, "high")
        self.assertEqual(
            resolve_direction_binding([{"value": "left"}]), DirectionBindingResolution("bound", "left")
        )
        self.assertEqual(
            resolve_direction_binding([{"value": "left"}, {"value": "right"}]).status, "conflict"
        )

    def test_strict_validation_stays_local_to_the_shared_validator(self) -> None:
        from jsonschema import Draft202012Validator, validators

        schema = {"$schema": Draft202012Validator.META_SCHEMA["$id"], "pattern": "^abc$"}
        for namespace in NAMESPACES:
            entry = importlib.import_module(f"{namespace}.strict_schema")
            validator = entry.StrictDraft202012Validator({}).evolve(schema=schema)
            self.assertTrue(validator.is_valid("abc"))
            self.assertFalse(validator.is_valid("abc\n"))
            self.assertTrue(entry.matches_pattern("^abc$", "abc"))
            self.assertFalse(entry.matches_pattern("^abc$", "abc\n"))
        self.assertIs(validators.validator_for(schema), Draft202012Validator)
        self.assertTrue(Draft202012Validator(schema).is_valid("abc\n"))


if __name__ == "__main__":
    unittest.main()

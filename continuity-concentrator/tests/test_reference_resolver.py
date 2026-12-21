from __future__ import annotations

import io
import json
import logging
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

import yaml
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

import continuity_concentrator.reference_resolver as resolver_module
from continuity_concentrator.cli import main
from continuity_concentrator.mcp_server import resolve_references
from continuity_concentrator.reference_resolver import build_reference_resolution_response


ROOT = Path(__file__).resolve().parents[1]
REQUEST_FIXTURE = ROOT / "examples" / "mcp" / "resolve_references.request.yaml"
RESPONSE_FIXTURE = ROOT / "examples" / "mcp" / "resolve_references.response.yaml"
RESPONSE_SCHEMA = ROOT / "docs" / "schemas" / "continuity-reference-resolution-response-v0.schema.json"
UUID = "018f0d1a-7c1a-4b62-b7d3-1f61b90db5e2"
LABEL = "参照解決器の例示実体"
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"


def load_yaml_mapping(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AssertionError(f"{path} did not load as a mapping")
    return data


def load_request() -> dict:
    return load_yaml_mapping(REQUEST_FIXTURE)


def assert_response_schema(test_case: unittest.TestCase, response: dict) -> None:
    schema = json.loads(RESPONSE_SCHEMA.read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(response), key=lambda item: list(item.path))
    messages = [f"{'/'.join(map(str, error.path)) or '<root>'}: {error.message}" for error in errors]
    test_case.assertEqual([], messages)


def minimal_fragment(entity_id: str, *, label: str) -> dict:
    return {
        "schema_version": "continuity-fragment/v0",
        "id": entity_id,
        "kind": "design",
        "status": "confirmed",
        "subject": {"name": label, "scope": "test"},
    }


class ReferenceResolverTests(unittest.TestCase):
    def test_default_uuid_compact_ref_response_is_fixture_and_omits_uuid(self) -> None:
        response = build_reference_resolution_response(load_request())

        assert_response_schema(self, response)
        self.assertEqual(response, load_yaml_mapping(RESPONSE_FIXTURE))
        result = response["data"]["results"][0]
        self.assertEqual(result["data"]["label"], LABEL)
        self.assertNotIn("entity_id", result["data"])
        self.assertNotIn(UUID, json.dumps(response, ensure_ascii=False))

    def test_explicit_identity_projection_and_returned_handle_round_trip(self) -> None:
        request = load_request()
        request["projection"]["fields"] = ["handle", "entity_id", "source_ref"]
        first = build_reference_resolution_response(request)
        handle = first["data"]["results"][0]["data"]["handle"]

        second_request = load_request()
        second_request["refs"] = [handle]
        second_request["projection"]["fields"] = ["handle", "entity_id", "source_ref"]
        second = build_reference_resolution_response(second_request)

        assert_response_schema(self, first)
        assert_response_schema(self, second)
        self.assertEqual(first["data"]["results"][0]["data"]["entity_id"], UUID)
        self.assertEqual(second["data"]["results"][0]["data"], first["data"]["results"][0]["data"])

    def test_label_hint_mismatch_warns_but_identity_still_resolves(self) -> None:
        request = load_request()
        request["refs"] = [f"違う表示名・{UUID}"]

        response = build_reference_resolution_response(request)

        result = response["data"]["results"][0]
        self.assertEqual(result["resolution_status"], "resolved")
        self.assertEqual([warning["code"] for warning in result["warnings"]], ["label_hint_mismatch"])
        self.assertEqual(result["data"]["label"], LABEL)

    def test_label_only_is_not_an_identity_lookup(self) -> None:
        request = load_request()
        request["refs"] = [LABEL]

        response = build_reference_resolution_response(request)

        self.assertEqual(response["data"]["resolution_status"], "unresolved")
        self.assertEqual(response["data"]["results"][0]["resolution_status"], "not_found")

    def test_mixed_batch_keeps_caller_order_and_uses_per_item_status(self) -> None:
        request = load_request()
        request["refs"] = [UUID, "missing.identity", "@aaaaaaaa"]

        response = build_reference_resolution_response(request)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["resolution_status"], "partial")
        self.assertEqual(
            [item["resolution_status"] for item in response["data"]["results"]],
            ["resolved", "not_found", "stale_handle"],
        )
        self.assertEqual(
            [item["input_index"] for item in response["data"]["results"]],
            [0, 1, 2],
        )

    def test_malformed_handle_is_invalid_not_stale(self) -> None:
        request = load_request()
        request["refs"] = ["@short"]

        response = build_reference_resolution_response(request)

        self.assertEqual(response["data"]["results"][0]["resolution_status"], "invalid_ref")

    def test_at_prefixed_raw_identity_resolves_when_it_is_not_a_handle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            entity_id = "@source-owned-id"
            (fragment_dir / "record.yaml").write_text(
                yaml.safe_dump(minimal_fragment(entity_id, label="At-prefixed entity"), sort_keys=False),
                encoding="utf-8",
            )
            request = load_request()
            request["refs"] = [entity_id]
            response = build_reference_resolution_response(
                request,
                source_dirs={"fragments": fragment_dir},
            )

        result = response["data"]["results"][0]
        self.assertEqual(result["resolution_status"], "resolved")
        self.assertEqual(result["data"]["label"], "At-prefixed entity")

    def test_handle_shaped_identity_collision_is_explicit_not_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            raw_handle_identity = "@aaaaaaaa"
            for entity_id, label in ((raw_handle_identity, "Raw identity"), (UUID, LABEL)):
                filename = "raw.yaml" if entity_id == raw_handle_identity else "uuid.yaml"
                (fragment_dir / filename).write_text(
                    yaml.safe_dump(minimal_fragment(entity_id, label=label), sort_keys=False),
                    encoding="utf-8",
                )

            def handle_for(identity: str, _source_ref: str) -> str:
                return "@bbbbbbbb" if identity == raw_handle_identity else "@aaaaaaaa"

            request = load_request()
            request["refs"] = [raw_handle_identity]
            response = build_reference_resolution_response(
                request,
                source_dirs={"fragments": fragment_dir},
                handle_builder=handle_for,
            )

        result = response["data"]["results"][0]
        self.assertEqual(result["resolution_status"], "invalid_ref")
        self.assertEqual(result["detail"]["reason"], "ambiguous_reference_syntax")
        self.assertEqual(result["detail"]["handle_match_count"], 1)
        self.assertEqual(result["detail"]["identity_match_count"], 1)

    def test_result_limit_rejects_before_indexing_instead_of_truncating(self) -> None:
        request = load_request()
        request["refs"] = [UUID, "design.continuity-boundary"]
        request["constraints"]["result_limit"] = 1

        with patch.object(resolver_module, "build_reference_index") as build_index:
            response = build_reference_resolution_response(request)

        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "result_limit_exceeded")
        build_index.assert_not_called()

    def test_projection_depth_and_item_limit_expose_truncation(self) -> None:
        request = load_request()
        request["projection"] = {"fields": ["rationale"], "depth": 1, "item_limit": 1}

        response = build_reference_resolution_response(request)

        projected = response["data"]["results"][0]["data"]["rationale"]
        self.assertEqual(projected["$type"], "array")
        self.assertEqual(projected["$item_count"], 2)
        self.assertTrue(projected["$truncated"])
        self.assertEqual(len(projected["$value"]), 1)

        request["projection"]["depth"] = 0
        response = build_reference_resolution_response(request)
        projected = response["data"]["results"][0]["data"]["rationale"]
        self.assertNotIn("$value", projected)

    def test_empty_containers_are_not_reported_as_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            payload = minimal_fragment(UUID, label=LABEL)
            payload["empty_list"] = []
            payload["empty_mapping"] = {}
            (fragment_dir / "record.yaml").write_text(
                yaml.safe_dump(payload, sort_keys=False),
                encoding="utf-8",
            )
            request = load_request()
            request["projection"] = {
                "fields": ["empty_list", "empty_mapping"],
                "depth": 0,
                "item_limit": 1,
            }
            response = build_reference_resolution_response(
                request,
                source_dirs={"fragments": fragment_dir},
            )

        data = response["data"]["results"][0]["data"]
        self.assertFalse(data["empty_list"]["$truncated"])
        self.assertFalse(data["empty_mapping"]["$truncated"])

    def test_missing_projected_field_is_explicit(self) -> None:
        request = load_request()
        request["projection"]["fields"] = ["handle", "field_that_does_not_exist"]

        response = build_reference_resolution_response(request)

        result = response["data"]["results"][0]
        self.assertEqual(result["missing_fields"], ["field_that_does_not_exist"])
        self.assertNotIn("field_that_does_not_exist", result["data"])

    def test_duplicate_identity_is_ambiguous_and_exposes_source_record_handles(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            for suffix, label in (("a", "Alpha"), ("b", "Beta")):
                (fragment_dir / f"{suffix}.yaml").write_text(
                    yaml.safe_dump(minimal_fragment(UUID, label=label), sort_keys=False),
                    encoding="utf-8",
                )
            response = build_reference_resolution_response(
                load_request(),
                source_dirs={"fragments": fragment_dir},
            )

        result = response["data"]["results"][0]
        self.assertEqual(result["resolution_status"], "ambiguous_identity")
        self.assertEqual(result["detail"]["candidate_count"], 2)
        self.assertEqual(len(set(result["detail"]["candidate_handles"])), 2)

    def test_forced_handle_collision_is_ambiguous(self) -> None:
        second_uuid = "2bbf7e63-1498-4c97-a746-528e8ff0451e"
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            for index, entity_id in enumerate((UUID, second_uuid)):
                (fragment_dir / f"{index}.yaml").write_text(
                    yaml.safe_dump(minimal_fragment(entity_id, label=f"Entity {index}"), sort_keys=False),
                    encoding="utf-8",
                )
            request = load_request()
            request["refs"] = ["@aaaaaaaa"]
            response = build_reference_resolution_response(
                request,
                source_dirs={"fragments": fragment_dir},
                handle_builder=lambda _identity, _source: "@aaaaaaaa",
            )

        result = response["data"]["results"][0]
        self.assertEqual(result["resolution_status"], "ambiguous_handle")
        self.assertEqual(result["detail"]["candidate_count"], 2)

    def test_arbitrary_nested_id_is_not_promoted_to_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            payload = minimal_fragment(UUID, label=LABEL)
            payload["task"] = {"id": "nested.not-canonical"}
            (fragment_dir / "record.yaml").write_text(
                yaml.safe_dump(payload, sort_keys=False),
                encoding="utf-8",
            )
            request = load_request()
            request["refs"] = ["nested.not-canonical"]
            response = build_reference_resolution_response(
                request,
                source_dirs={"fragments": fragment_dir},
            )

        self.assertEqual(response["data"]["results"][0]["resolution_status"], "not_found")

    def test_declared_debt_item_extractor_keeps_item_locator_and_fields(self) -> None:
        request = load_request()
        request["refs"] = ["debt.bundle-schema", "debt.tool-input-contract"]
        request["source_scope"]["include"] = ["debts"]
        request["projection"] = {
            "fields": ["handle", "label_source", "summary", "status", "source_ref"],
            "depth": 0,
            "item_limit": 10,
        }

        response = build_reference_resolution_response(request)

        self.assertEqual(response["data"]["resolution_status"], "complete")
        first, second = response["data"]["results"]
        self.assertEqual(first["data"]["label_source"], "missing")
        self.assertEqual(first["data"]["summary"], "Normative Continuity Bundle schema now exists.")
        self.assertEqual(first["data"]["status"], "closed")
        self.assertEqual(
            first["data"]["source_ref"],
            "examples/debts/add-continuity-bundle-tool.debt.yaml#items/0",
        )
        self.assertEqual(
            second["data"]["source_ref"],
            "examples/debts/add-continuity-bundle-tool.debt.yaml#items/1",
        )
        self.assertNotEqual(first["data"]["handle"], second["data"]["handle"])

    def test_unlabeled_uuid_never_falls_back_into_default_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            payload = {
                "schema_version": "continuity-fragment/v0",
                "id": UUID,
                "kind": "design",
                "status": "confirmed",
            }
            (fragment_dir / "unlabeled.yaml").write_text(
                yaml.safe_dump(payload, sort_keys=False),
                encoding="utf-8",
            )
            request = load_request()
            request["refs"] = [f"Caller label・{UUID}"]
            response = build_reference_resolution_response(
                request,
                source_dirs={"fragments": fragment_dir},
            )

        result = response["data"]["results"][0]
        self.assertNotIn(UUID, json.dumps(response, ensure_ascii=False))
        self.assertNotIn("label", result["data"])
        self.assertEqual(result["missing_fields"], ["label"])
        self.assertEqual([item["code"] for item in result["warnings"]], ["label_hint_unverified"])

    def test_all_declared_corpus_families_resolve_with_expected_kind(self) -> None:
        cases = {
            "fragments": ("decision.activation-path-pending-v0", "decision"),
            "nodes": ("area.model-foundation", "area"),
            "relations": ("rel.area-contains-unit-bundle-tool", "relation"),
            "views": ("view.schema-plus-inspection", "view"),
            "debts": ("debt.bundle-schema", "missing_contract"),
            "atlases": ("atlas.continuity-concentrator.prototype", "atlas"),
            "folios": ("folio.continuity-concentrator.prototype", "folio"),
            "folio_batches": ("folio-batch.continuity-concentrator.prototype", "folio_batch"),
            "decisions": ("activation-decision.runtime-path.pending-v0", "decision"),
        }

        for family, (entity_id, expected_kind) in cases.items():
            with self.subTest(family=family):
                request = load_request()
                request["refs"] = [entity_id]
                request["source_scope"]["include"] = [family]
                request["projection"]["fields"] = ["kind"]

                response = build_reference_resolution_response(request)

                self.assertTrue(response["ok"], response["error"])
                result = response["data"]["results"][0]
                self.assertEqual(result["resolution_status"], "resolved")
                self.assertEqual(result["data"]["kind"], expected_kind)

    def test_source_symlink_escape_fails_the_whole_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fragment_dir = root / "fragments"
            fragment_dir.mkdir()
            outside = root / "outside.yaml"
            outside.write_text(
                yaml.safe_dump(minimal_fragment(UUID, label=LABEL), sort_keys=False),
                encoding="utf-8",
            )
            (fragment_dir / "escaped.yaml").symlink_to(outside)

            response = build_reference_resolution_response(
                load_request(),
                source_dirs={"fragments": fragment_dir},
            )

        assert_response_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_scope_violation")

    def test_source_family_directory_symlink_is_not_a_canonical_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            outside_dir = root / "outside-fragments"
            outside_dir.mkdir()
            (outside_dir / "record.yaml").write_text(
                yaml.safe_dump(minimal_fragment(UUID, label=LABEL), sort_keys=False),
                encoding="utf-8",
            )
            family_link = root / "fragments"
            family_link.symlink_to(outside_dir, target_is_directory=True)

            response = build_reference_resolution_response(
                load_request(),
                source_dirs={"fragments": family_link},
            )

        assert_response_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_scope_violation")

    def test_default_examples_root_symlink_cannot_redefine_repo_local_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            outside_examples = root / "outside-examples"
            fragment_dir = outside_examples / "fragments"
            fragment_dir.mkdir(parents=True)
            (fragment_dir / "record.yaml").write_text(
                yaml.safe_dump(minimal_fragment(UUID, label=LABEL), sort_keys=False),
                encoding="utf-8",
            )
            examples_link = root / "examples"
            examples_link.symlink_to(outside_examples, target_is_directory=True)

            with (
                patch.object(resolver_module, "EXAMPLES_DIR", examples_link),
                patch.dict(
                    resolver_module.SOURCE_DIR_BY_FAMILY,
                    {"fragments": examples_link / "fragments"},
                ),
            ):
                response = build_reference_resolution_response(load_request())

        assert_response_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_scope_violation")

    def test_source_family_schema_mismatch_fails_the_whole_request(self) -> None:
        for actual_version, expected_detail in (
            (date(2026, 1, 1), "2026-01-01"),
            (float("nan"), "nan"),
        ):
            with (
                self.subTest(actual_version=expected_detail),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fragment_dir = Path(tmpdir) / "fragments"
                fragment_dir.mkdir()
                payload = minimal_fragment(UUID, label=LABEL)
                payload["schema_version"] = actual_version
                (fragment_dir / "wrong-family.yaml").write_text(
                    yaml.safe_dump(payload, sort_keys=False),
                    encoding="utf-8",
                )

                response = build_reference_resolution_response(
                    load_request(),
                    source_dirs={"fragments": fragment_dir},
                )

            assert_response_schema(self, response)
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"]["code"], "source_family_mismatch")
            self.assertEqual(
                response["error"]["detail"]["actual_schema_version"],
                expected_detail,
            )
            json.dumps(response, ensure_ascii=False, allow_nan=False)

    def test_malformed_source_fails_the_whole_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fragment_dir = Path(tmpdir) / "fragments"
            fragment_dir.mkdir()
            (fragment_dir / "malformed.yaml").write_text(": [\n", encoding="utf-8")

            response = build_reference_resolution_response(
                load_request(),
                source_dirs={"fragments": fragment_dir},
            )

        assert_response_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_load_failed")

    def test_mcp_wrapper_uses_same_core(self) -> None:
        self.assertEqual(resolve_references(load_request()), build_reference_resolution_response(load_request()))

    def test_cli_main_outputs_complete_response_and_partial_exit_code(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = main(["resolve-refs", f"{LABEL}・{UUID}", "--include", "fragments"])
        self.assertEqual(exit_code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), load_yaml_mapping(RESPONSE_FIXTURE))

        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = main(["resolve-refs", "missing.identity", "--include", "fragments"])
        self.assertEqual(exit_code, 3)
        self.assertEqual(json.loads(stdout.getvalue())["data"]["resolution_status"], "unresolved")

    def test_cli_main_writes_request_failure_to_stderr(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()

        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = main(
                ["resolve-refs", UUID, "--include", "fragments", "--limit", "0"]
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(stdout.getvalue(), "")
        response = json.loads(stderr.getvalue())
        assert_response_schema(self, response)
        self.assertEqual(response["error"]["code"], "input_schema_invalid")

    def test_cli_console_script_source_checkout_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            completed = subprocess.run(
                [
                    "uv",
                    "run",
                    "--locked",
                    "--offline",
                    "--python",
                    PYTHON_VERSION,
                    "--project",
                    str(ROOT),
                    "continuity-concentrator",
                    "resolve-refs",
                    f"{LABEL}・{UUID}",
                    "--include",
                    "fragments",
                ],
                cwd=tmpdir,
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        response = json.loads(completed.stdout)
        self.assertEqual(response, load_yaml_mapping(RESPONSE_FIXTURE))

    def test_nonfinite_scalar_and_nested_values_use_json_safe_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            family = Path(tmpdir) / "fragments"
            family.mkdir()
            payload = minimal_fragment(UUID, label=LABEL)
            payload["score"] = float("nan")
            payload["values"] = [float("nan"), float("inf"), float("-inf"), 1.25, True]
            (family / "record.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
            request = load_request()
            request["projection"] = {"fields": ["score", "values"], "depth": 1, "item_limit": 5}
            response = build_reference_resolution_response(request, source_dirs={"fragments": family})
        self.assertTrue(response["ok"], response)
        json.dumps(response, ensure_ascii=False, allow_nan=False)
        projected = response["data"]["results"][0]["data"]
        self.assertEqual("nan", projected["score"])
        self.assertEqual(["nan", "inf", "-inf", 1.25, True], projected["values"]["$value"])
        self.assertFalse(projected["values"]["$truncated"])
        assert_response_schema(self, response)

    def test_cyclic_family_symlink_returns_structured_scope_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            family = Path(tmpdir) / "fragments"
            family.symlink_to("fragments", target_is_directory=True)
            response = build_reference_resolution_response(
                load_request(), source_dirs={"fragments": family})
        assert_response_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_scope_violation")
        self.assertTrue(response["error"]["detail"]["source_ref"].endswith("/fragments"))

    def test_cyclic_source_symlink_returns_structured_scope_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            family = Path(tmpdir) / "fragments"
            family.mkdir()
            (family / "record.yaml").symlink_to("record.yaml")
            response = build_reference_resolution_response(
                load_request(), source_dirs={"fragments": family})
        assert_response_schema(self, response)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "source_scope_violation")
        self.assertTrue(response["error"]["detail"]["source_ref"].endswith("/record.yaml"))

    def test_cli_nonfinite_projection_is_strict_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            examples = Path(tmpdir) / "examples"
            family = examples / "fragments"
            family.mkdir(parents=True)
            payload = minimal_fragment(UUID, label=LABEL)
            payload["values"] = [float("nan"), float("inf"), float("-inf"), 1.25]
            (family / "record.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with (patch.object(resolver_module, "EXAMPLES_DIR", examples),
                  patch.dict(resolver_module.SOURCE_DIR_BY_FAMILY, {"fragments": family}, clear=True),
                  redirect_stdout(stdout), redirect_stderr(stderr)):
                exit_code = main(["resolve-refs", UUID, "--include", "fragments", "--field", "values", "--depth", "1"])
        self.assertEqual(0, exit_code, stderr.getvalue())
        response = json.loads(stdout.getvalue())
        json.dumps(response, ensure_ascii=False, allow_nan=False)
        self.assertEqual(["nan", "inf", "-inf", 1.25], response["data"]["results"][0]["data"]["values"]["$value"])

    def test_cli_module_source_checkout_path(self) -> None:
        # Use this suite's environment. Nested uv run would rewrite the shared
        # checkout .venv when Python versions run concurrently. Installed console
        # script wiring is exercised by verify_distribution.py.
        with tempfile.TemporaryDirectory() as tmpdir:
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "continuity_concentrator.cli",
                    "resolve-refs",
                    f"{LABEL}・{UUID}",
                    "--include",
                    "fragments",
                ],
                cwd=tmpdir,
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        response = json.loads(completed.stdout)
        self.assertEqual(response, load_yaml_mapping(RESPONSE_FIXTURE))


class ReferenceResolverMcpSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_server_lists_and_calls_resolve_references(self) -> None:
        request = load_request()
        expected = load_yaml_mapping(RESPONSE_FIXTURE)
        server = StdioServerParameters(
            command="uv",
            args=[
                "run",
                "--locked",
                "--offline",
                "--python",
                PYTHON_VERSION,
                "continuity-concentrator-mcp",
            ],
            cwd=ROOT,
        )
        asyncio_logger = logging.getLogger("asyncio")
        previous_level = asyncio_logger.level
        try:
            asyncio_logger.setLevel(logging.WARNING)
            with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
                async with stdio_client(server, errlog=errlog) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        result = await session.call_tool("resolve_references", {"request": request})
        finally:
            asyncio_logger.setLevel(previous_level)

        self.assertIn("resolve_references", [tool.name for tool in tools.tools])
        self.assertFalse(result.isError)
        self.assertEqual(result.structuredContent, expected)

    async def test_stdio_server_serializes_partial_and_error_responses(self) -> None:
        partial_request = load_request()
        partial_request["refs"] = [UUID, "missing.identity"]
        invalid_request: dict[str, object] = {}
        server = StdioServerParameters(
            command="uv",
            args=[
                "run",
                "--locked",
                "--offline",
                "--python",
                PYTHON_VERSION,
                "continuity-concentrator-mcp",
            ],
            cwd=ROOT,
        )

        asyncio_logger = logging.getLogger("asyncio")
        previous_level = asyncio_logger.level
        try:
            asyncio_logger.setLevel(logging.WARNING)
            with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
                async with stdio_client(server, errlog=errlog) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        partial = await session.call_tool(
                            "resolve_references",
                            {"request": partial_request},
                        )
                        invalid = await session.call_tool(
                            "resolve_references",
                            {"request": invalid_request},
                        )
        finally:
            asyncio_logger.setLevel(previous_level)

        self.assertFalse(partial.isError)
        self.assertEqual(
            partial.structuredContent["data"]["resolution_status"],
            "partial",
        )
        self.assertEqual(
            [item["resolution_status"] for item in partial.structuredContent["data"]["results"]],
            ["resolved", "not_found"],
        )
        self.assertFalse(invalid.isError)
        self.assertFalse(invalid.structuredContent["ok"])
        self.assertEqual(invalid.structuredContent["error"]["code"], "input_schema_invalid")

    async def test_stdio_server_serializes_nonfinite_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            examples = Path(tmpdir) / "examples"
            family = examples / "fragments"
            family.mkdir(parents=True)
            payload = minimal_fragment(UUID, label=LABEL)
            payload["values"] = [float("nan"), float("inf"), float("-inf"), 1.25]
            (family / "record.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
            bootstrap = ("from pathlib import Path\nimport continuity_concentrator.reference_resolver as resolver\n"
                         f"resolver.EXAMPLES_DIR = Path({str(examples)!r})\n"
                         f"resolver.SOURCE_DIR_BY_FAMILY = {{'fragments': Path({str(family)!r})}}\n"
                         "from continuity_concentrator.mcp_server import main\nmain()\n")
            request = load_request()
            request["projection"] = {"fields": ["values"], "depth": 1, "item_limit": 4}
            server = StdioServerParameters(command=sys.executable, args=["-c", bootstrap], cwd=ROOT)
            with tempfile.TemporaryFile("w+", encoding="utf-8") as errlog:
                async with stdio_client(server, errlog=errlog) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        result = await session.call_tool("resolve_references", {"request": request})
        self.assertFalse(result.isError)
        json.dumps(result.structuredContent, ensure_ascii=False, allow_nan=False)
        self.assertEqual(["nan", "inf", "-inf", 1.25],
                         result.structuredContent["data"]["results"][0]["data"]["values"]["$value"])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import importlib.util
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from jsonschema import Draft202012Validator

from continuity_concentrator import paths


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("verify_distribution", ROOT / "scripts" / "verify_distribution.py")
assert SPEC is not None and SPEC.loader is not None
verification = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verification)


class DistributionPathTests(unittest.TestCase):
    def test_checkout_keeps_legacy_resources(self) -> None:
        self.assertEqual(paths.resource_root(), ROOT)
        self.assertEqual(paths.schema_path("continuity-naming-v0.schema.json"), ROOT / "docs/schemas/continuity-naming-v0.schema.json")

    def test_installed_package_ignores_adjacent_project_and_working_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "docs/schemas").mkdir(parents=True)
            (root / "pyproject.toml").touch()
            package_dir = root / "site-packages/continuity_concentrator"
            package_dir.mkdir(parents=True)
            with patch.object(paths, "__file__", str(package_dir / "paths.py")):
                self.assertEqual(paths.resource_root(), package_dir / "_assets")

    def test_src_named_parent_without_checkout_metadata_uses_assets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package_dir = Path(temporary).resolve() / "src/continuity_concentrator"
            package_dir.mkdir(parents=True)
            with patch.object(paths, "__file__", str(package_dir / "paths.py")):
                self.assertEqual(paths.resource_root(), package_dir / "_assets")

    def test_schema_lookup_does_not_allow_paths(self) -> None:
        for name in ("", "../x.schema.json", "/tmp/x.schema.json", "x/y.schema.json", "x\\y.schema.json", "x.json"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                paths.schema_path(name)


class DistributionInspectionTests(unittest.TestCase):
    def write_wheel(self, path: Path, names: set[str]) -> None:
        with zipfile.ZipFile(path, "w") as archive:
            for name in names:
                archive.writestr(name, "{}")

    def test_required_asset_control_rejects_missing_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            wheel = root / "good.whl"
            self.write_wheel(wheel, verification.REQUIRED_MEMBERS)
            self.assertEqual(len(verification.inspect_wheel(wheel)), len(verification.REQUIRED_MEMBERS))
            failure = verification.missing_schema_control(wheel, root / "broken.whl")
            self.assertIn("continuity-bundle-request-v0.schema.json", failure)

    def test_runtime_data_and_cache_are_rejected(self) -> None:
        for member in ("continuity_concentrator/_assets/var/private.txt", "continuity_concentrator/store/register.sqlite3", "continuity_concentrator/__pycache__/paths.pyc"):
            with self.subTest(member=member), tempfile.TemporaryDirectory() as temporary:
                wheel = Path(temporary) / "bad.whl"
                self.write_wheel(wheel, verification.REQUIRED_MEMBERS | {member})
                with self.assertRaisesRegex(ValueError, "Runtime data or cache"):
                    verification.inspect_wheel(wheel)

    def test_suite_leaks_are_rejected_in_both_archive_layouts(self):
        for name in ("tests/test_service.py", "scripts/verify_distribution.py",
                     "fixtures/cases.json", ".github/workflows/ci.yml", "test_probe.py"):
            for prefix in ("continuity_concentrator/_assets/", "continuity_concentrator-0.2.0/"):
                with self.subTest(name=name, prefix=prefix):
                    with self.assertRaisesRegex(ValueError, "Runtime data or cache"):
                        verification.check_member_names({prefix + name})

    def test_companion_omission_or_stale_contents_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "src/continuity_concentrator"
            package.mkdir(parents=True)
            companion = package / "service.py.cc.md"
            companion.write_text("この説明も配布する。", encoding="utf-8")
            member = "continuity_concentrator/service.py.cc.md"
            for extra in (set(), {member}):
                wheel = root / "bad-note.whl"
                self.write_wheel(wheel, verification.REQUIRED_MEMBERS | extra)
                with self.assertRaisesRegex(ValueError, "service.py.cc.md"):
                    verification.inspect_wheel(wheel, root)

    def test_v1_schema_and_source_parity_are_checked_against_actual_build_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            schemas = root / "docs/schemas"
            schemas.mkdir(parents=True)
            schema = schemas / "continuity-record-v1.schema.json"
            schema.write_text('{"title":"independent v1 fixture"}', encoding="utf-8")
            wheel = root / "missing-v1.whl"
            self.write_wheel(wheel, verification.REQUIRED_MEMBERS)
            with self.assertRaisesRegex(ValueError, "continuity-record-v1.schema.json"):
                verification.inspect_wheel(wheel, root)


class DistributionBoundaryTests(unittest.TestCase):
    def test_checkout_guard_rejects_a_real_read_and_allows_external_reads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            checkout = base / "checkout"
            checkout.mkdir()
            internal = checkout / "private.txt"
            internal.write_text("must not read", encoding="utf-8")
            external = base / "independent.txt"
            external.write_text("permitted fixture", encoding="utf-8")
            allowed = verification.isolated_code(f"print(open({str(external)!r}).read())", checkout)
            result = subprocess.run([sys.executable, "-I", "-c", allowed], cwd=base, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "permitted fixture")
            denied = verification.isolated_code(f"print(open({str(internal)!r}).read())", checkout)
            result = subprocess.run([sys.executable, "-I", "-c", denied], cwd=base, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Original checkout access forbidden", result.stderr)
            self.assertNotIn("must not read", result.stdout)

    def test_application_oracle_rejects_wrong_operation_and_error_kind(self) -> None:
        success = {"schema_version": "continuity-result/v1", "ok": True,
                   "operation": "check", "data": {}, "error": None}
        verification.assert_application_result(success, "check")
        with self.assertRaises(AssertionError):
            verification.assert_application_result(success, "export")
        failure = {"schema_version": "continuity-result/v1", "ok": False,
                   "operation": "capture", "data": None,
                   "error": {"code": "revision_conflict", "message": "Conflict", "detail": {}, "hint": "Read current revision"}}
        verification.assert_application_result(failure, "capture", "revision_conflict")
        with self.assertRaises(AssertionError):
            verification.assert_application_result(failure, "capture", "invalid_argument")

    def test_recovery_oracle_rejects_metadata_without_the_required_content(self) -> None:
        response = {"schema_version": "continuity-result/v1", "ok": True,
                    "operation": "bundle", "error": None,
                    "data": {"schema_version": "continuity-bundle/v1", "records": [],
                             "manifest": {}, "read_elision": {"status": "supported"}}}
        with self.assertRaises(AssertionError):
            verification.assert_recovery_facts(response)


class DistributionMigrationOracleTests(unittest.TestCase):
    def test_handwritten_legacy_fragment_satisfies_the_packaged_schema(self) -> None:
        schema = json.loads(paths.schema_path("continuity-fragment-v0.schema.json").read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema)
        for legacy_id in (verification.LEGACY_ID, verification.MCP_LEGACY_ID):
            with self.subTest(legacy_id=legacy_id):
                self.assertEqual(list(validator.iter_errors(verification.legacy_fragment(legacy_id))), [])

    def test_migration_oracle_rejects_lost_identity_false_resolution_and_changed_source(self) -> None:
        legacy = verification.legacy_fragment()
        raw = json.dumps(legacy, ensure_ascii=False, indent=2) + "\n"
        record = {
            "entity_id": "43000000-0000-5000-8000-000000000001", "kind": "debt", "status": "open", "revision": 1,
            "scope": "legacy/route-clearance", "record_surface": {"current_state": "旧搬送路の安全距離は未確認。"},
            "uncertainty": [{"kind": "unverified", "claim": "移行で実測は行わない。"},
                            {"kind": "inferred", "claim": "旧記録: 雨天条件は未確認。"}],
            "tags": ["legacy-id:legacy.debt.route-clearance"], "origin": {"kind": "file", "path": "fragment.json"},
            "body": json.dumps({"legacy": legacy, "migration": {
                "schema_version": "continuity-v0-migration/v1", "legacy_schema": "continuity-fragment/v0",
                "legacy_id": "legacy.debt.route-clearance", "source": "fragment.json", "source_pointer": ""}}, ensure_ascii=False),
            "evidence": [{"path": "fragment.json", "text": raw, "size_bytes": len(raw.encode("utf-8")),
                          "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()},
                         {"path": "proof.txt", "text": "旧記録の根拠: 雨天の実測はまだ済んでいない。\n"}],
        }
        arguments = {"legacy_id": verification.LEGACY_ID, "source": "fragment.json", "raw": raw}
        verification.assert_migrated_record(record, **arguments)
        for defect in ("wrong_old_id", "false_resolution", "changed_snapshot", "discarded_uncertainty"):
            with self.subTest(defect=defect):
                bad = copy.deepcopy(record)
                if defect == "wrong_old_id":
                    body = json.loads(bad["body"])
                    body["migration"]["legacy_id"] = "different.old.id"
                    bad["body"] = json.dumps(body)
                elif defect == "false_resolution":
                    bad["status"] = "resolved"
                elif defect == "changed_snapshot":
                    bad["evidence"][0]["text"] = "原文を失った。"
                else:
                    bad["uncertainty"] = []
                with self.assertRaises(AssertionError):
                    verification.assert_migrated_record(bad, **arguments)


if __name__ == "__main__":
    unittest.main()

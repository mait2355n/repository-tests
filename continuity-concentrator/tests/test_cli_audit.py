"""Public CLI regressions found by the September 2026 whole-system audit."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tracemalloc
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
BATCH = ROOT / "examples/folio-batches/continuity-concentrator.batch.yaml"


class CliAuditTests(unittest.TestCase):
    def run_cli(self, *args, stdin=None):
        return subprocess.run([sys.executable, "-m", "continuity_concentrator.cli", *args],
                              input=stdin, text=True, capture_output=True, timeout=20)

    def test_yaml_values_outside_json_domain_return_error_without_writing(self):
        # YAML can construct values that the published JSON protocol cannot
        # represent. Exercise the actual subprocess, including serialization.
        values = ["2026-09-08", ".nan", ".inf", "!!binary YQ==", "&loop [*loop]", '"\\uD800"']
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            for value in values:
                for mode in ("stdin", "file"):
                    with self.subTest(value=value, mode=mode):
                        payload = f"project_id: {value}\nroot: {base}\n"
                        path = base / "input.yaml"
                        path.write_text(payload, encoding="utf-8")
                        result = self.run_cli("request", "--store", str(base / "store"),
                                              "--operation", "project-add", "--file",
                                              "-" if mode == "stdin" else str(path),
                                              stdin=payload if mode == "stdin" else None)
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(result.stderr, "")
                        response = json.loads(result.stdout)
                        self.assertFalse(response["ok"])
                        self.assertEqual(response["error"]["code"], "input_or_output_error")
                        self.assertFalse((base / "store").exists())

    def test_valid_yaml_request_still_round_trips(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = str(Path(temporary) / "store")
            result = self.run_cli("request", "--store", store, "--operation", "init",
                                  "--file", "-", stdin="{}\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["ok"])

    def test_shared_yaml_aliases_do_not_expand_during_input_validation(self):
        from continuity_concentrator.v1_cli import _input
        # Only 21 distinct lists, despite more than a million paths to leaves.
        payload = "n0: &n0 [leaf]\n" + "".join(
            f"n{i}: &n{i} [*n{i-1}, *n{i-1}]\n" for i in range(1, 21))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "shared.yaml"
            path.write_text(payload, encoding="utf-8")
            tracemalloc.start()
            try:
                value = _input(str(path))
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            self.assertIs(value["n20"][0], value["n19"])
            self.assertLess(peak, 2 * 1024 * 1024, f"Tiny input expanded to {peak} bytes while validating")

    def test_chunked_file_input_retains_content_and_rejects_oversize(self):
        from continuity_concentrator.v1_cli import _input
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "input.json"
            text = "説明" * 40000
            path.write_text(json.dumps({"text": text}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(_input(str(path)), {"text": text})
            with path.open("wb") as stream:
                stream.truncate(16 * 1024 * 1024 + 1)
            with self.assertRaisesRegex(ValueError, "Input exceeds 16 MiB"):
                _input(str(path))

    def test_invalid_backup_values_cannot_break_the_json_error(self):
        from continuity_concentrator.service import invoke
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source, destination = base / "source", base / "destination"
            self.assertTrue(invoke(source, "init")["ok"])
            self.assertTrue(invoke(source, "project_add", {"project_id": "demo", "root": str(base)})["ok"])
            backup = invoke(source, "export")["data"]
            self.assertTrue(invoke(destination, "init")["ok"])
            for value in (float("nan"), "\ud800"):
                with self.subTest(value=repr(value)):
                    bad = copy.deepcopy(backup)
                    bad["projects"][0]["project_id"] = value
                    result = self.run_cli("import", "--store", str(destination), "--file", "-",
                                          stdin=json.dumps(bad))
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stderr, "")
                    self.assertFalse(json.loads(result.stdout)["ok"])
                    self.assertEqual(invoke(destination, "projects")["data"]["projects"], [])

    def test_duplicate_folio_names_are_rejected_before_any_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            batch = yaml.safe_load(BATCH.read_text(encoding="utf-8"))
            second = copy.deepcopy(batch["targets"][0])
            second.update(id="folio.independent-second", title="Independent second target")
            batch["targets"].append(second)
            path = base / "input.yaml"
            path.write_text(yaml.safe_dump(batch), encoding="utf-8")
            for force in (False, True):
                with self.subTest(force=force):
                    output = base / str(force)
                    result = self.run_cli("create-folios", "--batch", str(path),
                                          "--output-dir", str(output), *(["--force"] if force else []))
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("duplicate", json.loads(result.stderr)["error"]["message"].lower())
                    self.assertFalse(output.exists())
            second["slug"] = "independent-second"
            path.write_text(yaml.safe_dump(batch), encoding="utf-8")
            output = base / "valid"
            result = self.run_cli("create-folios", "--batch", str(path), "--output-dir", str(output))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["target_count"], 2)
            self.assertEqual(len(list((output / "folios").glob("*.yaml"))), 2)

    def test_malformed_legacy_yaml_uses_the_versioned_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "invalid.yaml"
            source.write_text("targets: [unterminated\n", encoding="utf-8")
            result = self.run_cli("create-folios", "--batch", str(source), "--output-dir", str(base / "out"))
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertEqual(json.loads(result.stderr)["schema_version"], "continuity-cli-error/v0")
            self.assertFalse((base / "out").exists())


if __name__ == "__main__":
    unittest.main()

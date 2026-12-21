from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml

from continuity_concentrator.cli import (
    ATLAS_SCHEMA,
    BATCH_SCHEMA,
    CLI_ERROR_SCHEMA,
    FOLIO_SCHEMA,
    GENERATION_RESULT_SCHEMA,
    NAMING_CONTRACT,
    NAMING_SCHEMA,
    create_folios_from_batch,
    main,
    validate_mapping,
)


ROOT = Path(__file__).resolve().parents[1]
BATCH = ROOT / "examples" / "folio-batches" / "continuity-concentrator.batch.yaml"
EXAMPLE_BUNDLE = ROOT / "examples" / "bundles" / "add-continuity-bundle-tool.bundle.yaml"


def load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AssertionError(f"{path} did not load as a mapping")
    return data


class FolioBatchCliTests(unittest.TestCase):
    def test_naming_contract_defines_atlas_folio_and_batch(self) -> None:
        self.assertEqual(NAMING_CONTRACT["collection"]["term"], "Continuity Atlas")
        self.assertEqual(NAMING_CONTRACT["item"]["term"], "Continuity Folio")
        self.assertEqual(NAMING_CONTRACT["batch"]["term"], "Folio Batch")
        self.assertEqual(NAMING_CONTRACT["collection"]["schema_version"], "continuity-atlas/v0")
        self.assertEqual(NAMING_CONTRACT["item"]["schema_version"], "continuity-folio/v0")
        self.assertEqual(NAMING_CONTRACT["batch"]["schema_version"], "continuity-folio-batch/v0")

    def test_names_command_outputs_json_contract(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main(["names"]), 0)
        payload = json.loads(stdout.getvalue())
        validate_mapping(payload, NAMING_SCHEMA)
        self.assertEqual(payload["collection"]["term"], "Continuity Atlas")

    def test_batch_example_validates(self) -> None:
        validate_mapping(load_yaml(BATCH), BATCH_SCHEMA)

    def test_create_folios_writes_atlas_and_folios_without_mutating_examples(self) -> None:
        example_before = EXAMPLE_BUNDLE.read_text(encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir) / "atlas-output"
            summary = create_folios_from_batch(BATCH, output_dir)

            self.assertTrue(summary["ok"])
            validate_mapping(summary, GENERATION_RESULT_SCHEMA)
            self.assertEqual(summary["target_count"], 1)
            atlas_path = output_dir / "atlas.yaml"
            folio_path = output_dir / "folios" / "continuity-concentrator-prototype.folio.yaml"
            self.assertEqual(summary["atlas_ref"], str(atlas_path))
            self.assertEqual(summary["folio_refs"], [str(folio_path)])
            self.assertTrue(atlas_path.exists())
            self.assertTrue(folio_path.exists())

            atlas = load_yaml(atlas_path)
            folio = load_yaml(folio_path)
            validate_mapping(atlas, ATLAS_SCHEMA)
            validate_mapping(folio, FOLIO_SCHEMA)
            self.assertEqual(atlas["folio_refs"], ["folios/continuity-concentrator-prototype.folio.yaml"])
            self.assertEqual(folio["atlas_ref"], atlas["id"])
            self.assertEqual(folio["generation"]["source_batch_ref"], "examples/folio-batches/continuity-concentrator.batch.yaml")
            self.assertIn("record_surface", folio)
            self.assertIn("detail_refs", folio["record_surface"])

        self.assertEqual(example_before, EXAMPLE_BUNDLE.read_text(encoding="utf-8"))

    def test_create_folios_refuses_overwrite_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir) / "atlas-output"
            create_folios_from_batch(BATCH, output_dir)

            with self.assertRaises(ValueError):
                create_folios_from_batch(BATCH, output_dir)

            summary = create_folios_from_batch(BATCH, output_dir, force=True)
            self.assertTrue(summary["ok"])

    def test_create_folios_command_outputs_generation_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir) / "atlas-output"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                status = main(["create-folios", "--batch", str(BATCH), "--output-dir", str(output_dir)])

            self.assertEqual(status, 0)
            payload = json.loads(stdout.getvalue())
            validate_mapping(payload, GENERATION_RESULT_SCHEMA)
            self.assertTrue((output_dir / "atlas.yaml").exists())

    def test_create_folios_command_outputs_versioned_error_on_existing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir) / "atlas-output"
            create_folios_from_batch(BATCH, output_dir)
            stderr = io.StringIO()

            with redirect_stderr(stderr):
                status = main(["create-folios", "--batch", str(BATCH), "--output-dir", str(output_dir)])

            self.assertEqual(status, 1)
            payload = json.loads(stderr.getvalue())
            validate_mapping(payload, CLI_ERROR_SCHEMA)
            self.assertEqual(payload["error"]["code"], "continuity_cli_error")


if __name__ == "__main__":
    unittest.main()

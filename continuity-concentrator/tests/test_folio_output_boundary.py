"""Output containment and exclusive publication through the folio CLI."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from continuity_concentrator import cli


BATCH = Path(__file__).resolve().parents[1] / "examples/folio-batches/continuity-concentrator.batch.yaml"
FOLIO_NAME = "continuity-concentrator-prototype.folio.yaml"


class FolioOutputBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def command(self, output, *, force=False):
        arguments = ["create-folios", "--batch", str(BATCH), "--output-dir", str(output)]
        return arguments + (["--force"] if force else [])

    def run_cli(self, output, *, force=False):
        proc = subprocess.run([sys.executable, "-m", "continuity_concentrator.cli",
                               *self.command(output, force=force)],
                              cwd=self.base, env=dict(os.environ), capture_output=True, text=True)
        if proc.returncode:
            self.assertEqual(json.loads(proc.stderr)["schema_version"], "continuity-cli-error/v0")
            self.assertEqual(proc.stdout, "")
        return proc

    def test_folios_directory_symlink_never_writes_outside(self):
        for force in (False, True):
            with self.subTest(force=force):
                output = self.base / f"output-{force}"
                outside = self.base / f"outside-{force}"
                output.mkdir()
                outside.mkdir()
                (outside / "keep.txt").write_text("KEEP", encoding="utf-8")
                (output / "folios").symlink_to(outside, target_is_directory=True)
                proc = self.run_cli(output, force=force)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(sorted(p.name for p in outside.iterdir()), ["keep.txt"])
                self.assertFalse((output / "atlas.yaml").exists())

    def test_output_file_symlinks_and_broken_links_are_refused_even_with_force(self):
        for name in ("atlas.yaml", f"folios/{FOLIO_NAME}"):
            for broken in (False, True):
                for force in (False, True):
                    with self.subTest(name=name, broken=broken, force=force):
                        case = self.base / f"case-{len(list(self.base.iterdir()))}"
                        output = case / "output"
                        (output / "folios").mkdir(parents=True)
                        outside = case / "external.yaml"
                        if not broken:
                            outside.write_text("KEEP", encoding="utf-8")
                        (output / name).symlink_to(outside)
                        proc = self.run_cli(output, force=force)
                        self.assertEqual(proc.returncode, 1)
                        self.assertTrue((output / name).is_symlink())
                        if broken:
                            self.assertFalse(outside.exists())
                        else:
                            self.assertEqual(outside.read_text(encoding="utf-8"), "KEEP")

    def test_no_force_refuses_file_created_after_preflight(self):
        output = self.base / "output"
        original_write = cli.write_yaml

        def concurrent_creation(path, *args, **kwargs):
            path.write_text("OTHER WRITER", encoding="utf-8")
            return original_write(path, *args, **kwargs)

        stderr, stdout = io.StringIO(), io.StringIO()
        with patch.object(cli, "write_yaml", concurrent_creation), redirect_stderr(stderr), redirect_stdout(stdout):
            status = cli.main(self.command(output))
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(stderr.getvalue())["schema_version"], "continuity-cli-error/v0")
        self.assertEqual((output / "atlas.yaml").read_text(encoding="utf-8"), "OTHER WRITER")

    def test_force_refuses_symlink_created_after_preflight(self):
        output = self.base / "output"
        outside = self.base / "external.yaml"
        outside.write_text("KEEP", encoding="utf-8")
        original_write = cli.write_yaml

        def concurrent_link(path, *args, **kwargs):
            path.symlink_to(outside)
            return original_write(path, *args, **kwargs)

        stderr, stdout = io.StringIO(), io.StringIO()
        with patch.object(cli, "write_yaml", concurrent_link), redirect_stderr(stderr), redirect_stdout(stdout):
            status = cli.main(self.command(output, force=True))
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(stderr.getvalue())["schema_version"], "continuity-cli-error/v0")
        self.assertEqual(outside.read_text(encoding="utf-8"), "KEEP")

    def test_explicit_output_root_symlink_selects_its_resolved_directory(self):
        real_output = self.base / "selected"
        real_output.mkdir()
        output = self.base / "output-link"
        output.symlink_to(real_output, target_is_directory=True)
        proc = self.run_cli(output)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((real_output / "atlas.yaml").is_file())
        self.assertTrue((real_output / "folios" / FOLIO_NAME).is_file())

    def test_force_refuses_hardlinked_output_without_changing_external_bytes(self):
        for name in ("atlas.yaml", f"folios/{FOLIO_NAME}"):
            with self.subTest(name=name):
                case = self.base / f"case-{len(list(self.base.iterdir()))}"
                output = case / "output"
                (output / "folios").mkdir(parents=True)
                outside = case / "external.yaml"
                outside.write_text("KEEP", encoding="utf-8")
                os.link(outside, output / name)
                proc = self.run_cli(output, force=True)
                self.assertEqual(outside.read_text(encoding="utf-8"), "KEEP")
                self.assertEqual(proc.returncode, 1)
                self.assertEqual((output / name).read_text(encoding="utf-8"), "KEEP")

    def test_force_still_overwrites_single_link_regular_files(self):
        output = self.base / "output"
        (output / "folios").mkdir(parents=True)
        (output / "atlas.yaml").write_text("STALE ATLAS", encoding="utf-8")
        (output / "folios" / FOLIO_NAME).write_text("STALE FOLIO", encoding="utf-8")
        proc = self.run_cli(output, force=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("schema_version: continuity-atlas/v0", (output / "atlas.yaml").read_text(encoding="utf-8"))
        self.assertIn("schema_version: continuity-folio/v0", (output / "folios" / FOLIO_NAME).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

"""The user-facing command verifies the installation without loading the test suite."""

import hashlib
import io
import json
import shutil
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from semantic_guard.cli import main
from semantic_guard.formal import kernel_root
from semantic_guard.quality import run_quality_checks

GUIDE = "https://github.com/mait2355n/repository-tests/tree/main/criterion-loom"


class InstallationTests(unittest.TestCase):
    def call(self, *args):
        with redirect_stdout(io.StringIO()) as output:
            code = main(["verify", *args])
        return code, json.loads(output.getvalue())

    def test_installation_check_has_no_suite_dependency(self):
        code, report = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(set(report), {"schemas", "kernel", "ok"})
        self.assertTrue(report["ok"])
        self.assertTrue(report["schemas"]["ok"])
        self.assertTrue(report["kernel"]["ok"])
        vocabulary = report["kernel"]["work_vocabulary"]
        self.assertTrue(vocabulary["ok"])
        self.assertEqual(vocabulary["module_count"], 8)
        self.assertEqual(vocabulary["errors"], [])

    def copy_kernel(self):
        source = kernel_root()
        temp = Path(self.enterContext(TemporaryDirectory()))
        root = shutil.copytree(
            source, temp / "kernel", ignore=shutil.ignore_patterns(".lake")
        )
        lock = temp / "work-vocabulary.lock.json"
        shutil.copyfile(source.parent / lock.name, lock)
        self.enterContext(
            patch("semantic_guard.quality.verify.kernel_root", return_value=root)
        )
        return root / "WorkVocabulary", lock

    def assert_invalid_vocabulary(self, reason):
        code, report = self.call()
        self.assertEqual(code, 1)
        self.assertEqual(set(report), {"schemas", "kernel", "ok"})
        self.assertTrue(report["schemas"]["ok"])
        self.assertFalse(report["ok"])
        self.assertFalse(report["kernel"]["ok"])
        vocabulary = report["kernel"]["work_vocabulary"]
        self.assertFalse(vocabulary["ok"])
        self.assertIn(reason, " ".join(vocabulary["errors"]))
        self.assertIn(reason, " ".join(report["kernel"]["errors"]))
        return vocabulary

    def test_vocabulary_checks_bytes_against_the_bundled_lock(self):
        library, lock = self.copy_kernel()
        module = library / "Core.lean"
        module.write_bytes(module.read_bytes() + b"\n-- no change to theorem count\n")
        result = self.assert_invalid_vocabulary("Core.lean")
        self.assertEqual(result["module_count"], 7)
        # A coherent new pin passes. This check cannot authenticate the source.
        data = json.loads(lock.read_bytes())
        data.update(commit="a" * 40, version="next")
        data["sha256"][module.name] = hashlib.sha256(module.read_bytes()).hexdigest()
        lock.write_text(json.dumps(data), encoding="utf-8")
        code, report = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(report["kernel"]["work_vocabulary"]["module_count"], 8)

    def test_vocabulary_requires_exact_module_set(self):
        library, lock = self.copy_kernel()
        extra = library / "Extra.lean"
        extra.write_bytes(b"")
        self.assert_invalid_vocabulary("Extra.lean")
        extra.unlink()
        nested = library / "Nested" / "Core.lean"
        nested.parent.mkdir()
        nested.write_bytes((library / nested.name).read_bytes())
        self.assert_invalid_vocabulary("Nested/Core.lean")
        nested.unlink()
        module = library / "Claims.lean"
        module.unlink()
        self.assert_invalid_vocabulary("Claims.lean")
        # Even eight files matching eight digests must be the required modules.
        extra.write_bytes(b"")
        data = json.loads(lock.read_bytes())
        del data["sha256"][module.name]
        data["sha256"][extra.name] = hashlib.sha256(b"").hexdigest()
        lock.write_text(json.dumps(data), encoding="utf-8")
        self.assert_invalid_vocabulary("sha256")

    def test_vocabulary_rejects_missing_malformed_and_duplicate_locks(self):
        _, lock = self.copy_kernel()
        original = json.dumps(json.loads(lock.read_bytes()))
        lock.unlink()
        self.assert_invalid_vocabulary(lock.name)
        for bad in (
            "{",
            "null",
            '{"version":"shadow",' + original[1:],
            original.replace('"Core.lean":', '"Core.lean":"shadow","Core.lean":'),
        ):
            with self.subTest(bad=bad[:40]):
                lock.write_text(bad, encoding="utf-8")
                self.assert_invalid_vocabulary(lock.name)

    def test_vocabulary_validates_lock_fields_and_toolchain(self):
        _, lock = self.copy_kernel()
        data = json.loads(lock.read_bytes())
        for name, value in (
            ("commit", "bad"),
            ("version", " "),
            ("repository", "other"),
            ("lean_toolchain", "other"),
            ("extra", True),
            ("sha256", []),
            ("sha256", {**data["sha256"], "Core.lean": "0" * 64}),
        ):
            with self.subTest(field=name):
                lock.write_text(json.dumps({**data, name: value}), encoding="utf-8")
                self.assert_invalid_vocabulary(lock.name)

    def test_current_check_still_detects_an_invalid_installation(self):
        with patch(
            "semantic_guard.quality.verify.verify_v2_schemas",
            return_value={"ok": False},
        ):
            code, report = self.call()
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])

    def test_old_flags_fail_explicitly_and_link_to_the_suite(self):
        for argv in (
            ["--fixtures"],
            ["--metamorphic"],
            ["--fixtures", "--metamorphic"],
        ):
            with self.subTest(argv=argv):
                code, report = self.call(*argv)
                self.assertEqual(code, 2)
                self.assertFalse(report["ok"])
                self.assertEqual(report["code"], "regression_suite_moved")
                self.assertEqual(report["guide"], GUIDE)
                self.assertNotIn("fixtures", report)
                self.assertNotIn("metamorphic", report)

    def test_python_call_does_not_turn_a_skipped_suite_into_success(self):
        for name in ("include_fixtures", "include_metamorphic"):
            with self.subTest(name=name):
                report = run_quality_checks(**{name: True})
                self.assertFalse(report["ok"])
                self.assertEqual(report["guide"], GUIDE)

    def test_help_only_offers_supported_installation_checks(self):
        with redirect_stdout(io.StringIO()) as output:
            code = main(["verify", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("schemas", output.getvalue())
        self.assertNotIn("--fixtures", output.getvalue())
        self.assertNotIn("--metamorphic", output.getvalue())


if __name__ == "__main__":
    unittest.main()

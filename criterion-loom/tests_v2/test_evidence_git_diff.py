from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from semantic_guard.core import EvidenceTier
from semantic_guard.evidence import (
    check_scope_compliance,
    collect_git_diff,
    parse_unified_diff,
)

SAMPLE_DIFF = """\
diff --git a/src/app.py b/src/app.py
index 1111111..2222222 100644
--- a/src/app.py
+++ b/src/app.py
@@ -1,2 +1,3 @@
 def add(a, b):
+    # validated
     return a + b
diff --git a/tests/test_removed.py b/tests/test_removed.py
deleted file mode 100644
index 3333333..0000000
--- a/tests/test_removed.py
+++ /dev/null
@@ -1,2 +0,0 @@
-def test_old():
-    assert True
diff --git a/tests/test_app.py b/tests/test_app.py
index 4444444..5555555 100644
--- a/tests/test_app.py
+++ b/tests/test_app.py
@@ -1,4 +1,3 @@
+@unittest.skip("temp")
 def test_add():
-    assert add(1, 2) == 3
-def test_sub():
-    assert add(2, -1) == 1
+    pass
diff --git a/old_name.py b/new_name.py
similarity index 90%
rename from old_name.py
rename to new_name.py
--- a/old_name.py
+++ b/new_name.py
@@ -1 +1 @@
-x = 1
+x = 2
"""


class TestGitDiffEvidence(unittest.TestCase):
    def test_parse_unified_diff_and_detect_test_weakening(self) -> None:
        parsed = parse_unified_diff(SAMPLE_DIFF)
        self.assertEqual(len(parsed.files), 4)
        self.assertEqual(parsed.deleted_paths, ("tests/test_removed.py",))

        renamed = [f for f in parsed.files if f.status == "renamed"][0]
        self.assertEqual(renamed.old_path, "old_name.py")
        self.assertEqual(renamed.path, "new_name.py")

        signal_kinds = {(sig.kind, sig.path) for sig in parsed.test_weakening_signals}
        self.assertIn(("test_file_deleted", "tests/test_removed.py"), signal_kinds)
        self.assertIn(("test_cases_removed", "tests/test_app.py"), signal_kinds)
        self.assertIn(("test_skip_added", "tests/test_app.py"), signal_kinds)
        self.assertIn(("assertions_removed", "tests/test_app.py"), signal_kinds)

    def test_scope_compliance_check(self) -> None:
        parsed = parse_unified_diff(SAMPLE_DIFF)
        report = check_scope_compliance(parsed, ["src/", "tests/test_app.py", "docs/"])
        self.assertFalse(report.compliant)
        self.assertEqual(report.in_scope_files, ("src/app.py", "tests/test_app.py"))
        self.assertEqual(
            report.out_of_scope_files,
            ("tests/test_removed.py", "new_name.py"),
        )
        self.assertEqual(report.untouched_declared_patterns, ("docs/",))

    def test_collect_git_diff_in_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            target = repo / "module.py"
            target.write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "module.py"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "initial"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            target.write_text("value = 2\n", encoding="utf-8")

            parsed, evidence = collect_git_diff(repo)
            self.assertEqual(parsed.changed_paths, ("module.py",))
            self.assertEqual(evidence.tier, EvidenceTier.OBSERVED_GIT)
            self.assertEqual(evidence.digest.value, parsed.raw_sha256)
            self.assertIsNotNone(evidence.metadata["git_head_sha"])
            self.assertEqual(len(evidence.metadata["git_head_sha"]), 40)


if __name__ == "__main__":
    unittest.main()

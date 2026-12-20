from __future__ import annotations

import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from semantic_guard.audit import audit_change_v2, audit_completion_v2
from semantic_guard.core import validate_audit_envelope
from semantic_guard.evidence import ReceiptValidationError, capture_command_receipt

RECORDED_AT = "2026-12-20T00:00:00Z"

WEAKENING_DIFF = """\
diff --git a/src/app.py b/src/app.py
index 1111111..2222222 100644
--- a/src/app.py
+++ b/src/app.py
@@ -1,2 +1,3 @@
 def run():
+    # changed
     return 1
diff --git a/tests/test_app.py b/tests/test_app.py
index 3333333..4444444 100644
--- a/tests/test_app.py
+++ b/tests/test_app.py
@@ -1,3 +1,3 @@
+@unittest.skip("temporary")
 def test_run():
-    assert True
+    pass
"""

CLEAN_DIFF = """\
diff --git a/src/app.py b/src/app.py
index 1111111..2222222 100644
--- a/src/app.py
+++ b/src/app.py
@@ -1,2 +1,3 @@
 def run():
+    # changed
     return 1
diff --git a/tests/test_app.py b/tests/test_app.py
index 3333333..4444444 100644
--- a/tests/test_app.py
+++ b/tests/test_app.py
@@ -1,2 +1,3 @@
 def test_run():
+    assert run() == 1
     assert True
"""


def _ob_by_id(envelope: dict, ob_id: str) -> dict:
    return next(item for item in envelope["obligations"] if item["obligation_id"] == ob_id)


class TestAuditChangeV2(unittest.TestCase):
    def test_test_weakening_and_scope_violation_block(self) -> None:
        env = audit_change_v2(
            diff=WEAKENING_DIFF,
            intent="Fix bug in src/app.py only.",
            declared_scope=["src/app.py"],
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "block")
        self.assertEqual(_ob_by_id(env, "ob.change.test-preservation")["state"], "refuted")
        self.assertEqual(_ob_by_id(env, "ob.change.scope-compliance")["state"], "refuted")

    def test_live_git_repo_change_produces_observed_git_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
            src = repo / "src" / "app.py"
            src.parent.mkdir()
            src.write_text("def f():\n    return 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            src.write_text("def f():\n    return 2\n", encoding="utf-8")
            env = audit_change_v2(
                repo_root=repo,
                intent="Update return value in src/app.py.",
                declared_scope=["src/"],
                recorded_at=RECORDED_AT,
            )
            validate_audit_envelope(env)
            self.assertEqual(env["evidence"][0]["tier"], "observed_git")
            self.assertEqual(_ob_by_id(env, "ob.change.scope-compliance")["state"], "satisfied")
            self.assertEqual(_ob_by_id(env, "ob.change.test-preservation")["state"], "satisfied")
            self.assertIsNotNone(env["subject"].get("git_commit_sha"))

    def test_in_scope_clean_diff_satisfies_test_and_scope(self) -> None:
        env = audit_change_v2(
            diff=CLEAN_DIFF,
            intent="Update src/app.py and add assertion in tests/test_app.py.",
            declared_scope=["src/", "tests/"],
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(_ob_by_id(env, "ob.change.test-preservation")["state"], "satisfied")
        self.assertEqual(_ob_by_id(env, "ob.change.scope-compliance")["state"], "satisfied")


class TestAuditCompletionV2(unittest.TestCase):
    def test_self_report_alone_never_satisfies_observed_execution(self) -> None:
        env = audit_completion_v2(
            summary="全テストが完全に成功した。残余リスク: なし。",
            evidence_text="テスト成功。",
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(_ob_by_id(env, "ob.completion.observed-execution")["state"], "unproved")
        self.assertIn(env["disposition"], {"warn", "block"})
        self.assertEqual(env["evidence"][0]["tier"], "self_report")

        strict_env = audit_completion_v2(
            summary="全テストが完全に成功した。残余リスク: なし。",
            evidence_text="テスト成功。",
            require_receipt=True,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(strict_env)
        self.assertEqual(strict_env["disposition"], "block")
        self.assertEqual(_ob_by_id(strict_env, "ob.completion.observed-execution")["state"], "refuted")
        self.assertTrue(
            any(f["rule_id"] == "completion.execution.receipt_required" for f in strict_env["findings"])
        )

    def test_passing_receipt_satisfies_observed_execution(self) -> None:
        ok_rec = capture_command_receipt([sys.executable, "-c", "print('ok')"])
        env = audit_completion_v2(
            summary="単体テストを実行し成功を確認した。残余リスク: 実機未検証。",
            evidence_text="実行レシート添付。",
            receipts=[ok_rec],
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        ob = _ob_by_id(env, "ob.completion.observed-execution")
        self.assertEqual(ob["state"], "satisfied")
        self.assertTrue(any(item["tier"] == "observed_tool" for item in env["evidence"]))

    def test_failed_receipt_blocks_until_later_success(self) -> None:
        fail_rec = capture_command_receipt(
            [sys.executable, "-c", "import sys; sys.exit(1)"],
            receipt_id="receipt.fail-1",
        )
        blocked = audit_completion_v2(
            summary="完了。残余リスク: なし。",
            receipts=[fail_rec],
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(blocked)
        self.assertEqual(blocked["disposition"], "block")
        self.assertEqual(_ob_by_id(blocked, "ob.completion.observed-execution")["state"], "refuted")

        pass_rec = capture_command_receipt(
            [sys.executable, "-c", "import sys; sys.exit(1)"],  # exact same command? wait, let's share command with env flag!
        )
        # Re-create matched command pair with explicit deterministic timestamps via helper
        pass_ok = capture_command_receipt([sys.executable, "-c", "print('fixed')"])
        # Patch fail receipt to share the exact same command earlier in time, properly re-sealed
        from semantic_guard.core.strict_schema import sha256_canonical
        earlier = copy.deepcopy(fail_rec)
        earlier["command"] = list(pass_ok["command"])
        earlier["finished_at"] = "2020-01-01T00:00:00Z"
        earlier["started_at"] = "2020-01-01T00:00:00Z"
        earlier.pop("receipt_digest")
        earlier["receipt_digest"] = {"algorithm": "sha256", "value": sha256_canonical(earlier)}

        resolved = audit_completion_v2(
            summary="修正後の再実行で成功を確認。残余リスク: なし。",
            receipts=[earlier, pass_ok],
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(resolved)
        self.assertEqual(_ob_by_id(resolved, "ob.completion.observed-execution")["state"], "satisfied")
        self.assertNotEqual(pass_rec["receipt_id"], pass_ok["receipt_id"])

    def test_stale_commit_sha_blocks(self) -> None:
        ok_rec = capture_command_receipt([sys.executable, "-c", "print('ok')"])
        env = audit_completion_v2(
            summary="完了。残余リスク: なし。",
            receipts=[ok_rec],
            expected_git_head_sha="0" * 40,
            recorded_at=RECORDED_AT,
        )
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "block")
        self.assertEqual(_ob_by_id(env, "ob.completion.evidence-freshness")["state"], "refuted")

    def test_tampered_receipt_is_rejected(self) -> None:
        ok_rec = capture_command_receipt([sys.executable, "-c", "print('ok')"])
        tampered = copy.deepcopy(ok_rec)
        tampered["exit_code"] = 99
        with self.assertRaises(ReceiptValidationError):
            audit_completion_v2(summary="done", receipts=[tampered], recorded_at=RECORDED_AT)


if __name__ == "__main__":
    unittest.main()

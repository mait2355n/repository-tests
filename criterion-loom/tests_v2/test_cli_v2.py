from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from semantic_guard.core import validate_audit_envelope
from semantic_guard.interfaces.cli_v2 import (
    EXIT_DISPOSITION_FAIL,
    EXIT_OK,
    EXIT_USAGE_ERROR,
    main as cli_main,
)


def _run_cli(args: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli_main(args)
    return code, out.getvalue(), err.getvalue()


class TestUnifiedCliV2(unittest.TestCase):
    def test_schema_subcommand(self) -> None:
        for name in ("audit-envelope", "execution-receipt", "acceptance-packet"):
            code, out, err = _run_cli(["schema", name])
            self.assertEqual(code, EXIT_OK, err)
            data = json.loads(out)
            self.assertIn("$schema", data)

    def test_exec_and_completion_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec_path = Path(tmp) / "receipt.json"
            code, out, err = _run_cli(
                ["exec", "--out", str(rec_path), "--", sys.executable, "-c", "print('cli-ok')"]
            )
            self.assertEqual(code, EXIT_OK, err)
            self.assertTrue(rec_path.is_file())
            rec = json.loads(out)
            self.assertEqual(rec["exit_code"], 0)

            code2, out2, err2 = _run_cli(
                [
                    "completion",
                    "--text",
                    "実行証跡を確認した。残余リスク: なし。",
                    "--receipt",
                    str(rec_path),
                    "--recorded-at",
                    "2026-12-20T00:00:00Z",
                ]
            )
            self.assertEqual(code2, EXIT_OK, err2)
            env = json.loads(out2)
            validate_audit_envelope(env)
            ob = next(item for item in env["obligations"] if item["obligation_id"] == "ob.completion.observed-execution")
            self.assertEqual(ob["state"], "satisfied")

    def test_spec_fail_on_warn_returns_exit_3(self) -> None:
        code, out, err = _run_cli(
            [
                "spec",
                "--mode",
                "direction_binding",
                "--text",
                "横一列で、Aの次の項目はどれですか？",
                "--fail-on",
                "warn",
            ]
        )
        self.assertEqual(code, EXIT_DISPOSITION_FAIL, err)
        env = json.loads(out)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "warn")
        self.assertEqual(env["human_decisions_required"], [])
        self.assertEqual(
            [e["span"] for e in env["evidence"] if "span" in e],
            [{"start": 0, "end": 18, "excerpt": "横一列で、Aの次の項目はどれですか？"}],
        )

    def test_change_scope_violation_fail_on_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            diff_file = Path(tmp) / "change.diff"
            diff_file.write_text(
                "diff --git a/other/x.py b/other/x.py\n"
                "--- a/other/x.py\n"
                "+++ b/other/x.py\n"
                "@@ -1 +1 @@\n"
                "-a = 1\n"
                "+a = 2\n",
                encoding="utf-8",
            )
            code, out, err = _run_cli(
                [
                    "change",
                    "--diff-file",
                    str(diff_file),
                    "--scope",
                    "src/",
                    "--intent",
                    "src/ only",
                    "--fail-on",
                    "block",
                ]
            )
            self.assertEqual(code, EXIT_DISPOSITION_FAIL, err)
            env = json.loads(out)
            validate_audit_envelope(env)
            self.assertEqual(env["disposition"], "block")

    def test_repair_claims_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, env_text, _ = _run_cli(
                ["spec", "--mode", "direction_binding", "--text", "横一列で、Aの次の項目はどれですか？"]
            )
            env_path = Path(tmp) / "env.json"
            env_path.write_text(env_text, encoding="utf-8")
            code, out, err = _run_cli(
                ["repair", "--before", str(env_path), "--after", str(env_path)]
            )
            self.assertEqual(code, EXIT_OK, err)
            validate_audit_envelope(json.loads(out))

        code_c, out_c, err_c = _run_cli(
            [
                "claims",
                "--kind",
                "invalidation",
                "--no-lean",
                "--text",
                json.dumps({"edges": [["a", "b"]], "changed": ["a"]}),
            ]
        )
        self.assertEqual(code_c, EXIT_OK, err_c)
        self.assertEqual(json.loads(out_c)["governance"]["invalidated_targets"], ["a", "b"])

        code_v, out_v, err_v = _run_cli(["verify"])
        self.assertEqual(code_v, EXIT_OK, err_v)
        self.assertTrue(json.loads(out_v)["ok"])

    def test_invalid_json_returns_usage_error_without_traceback(self) -> None:
        code, _, err = _run_cli(["claims", "--kind", "invalidation", "--text", "{not-json"])
        self.assertEqual(code, EXIT_USAGE_ERROR)
        self.assertNotIn("Traceback", err)

    def test_completion_require_receipt_blocks_without_receipt(self) -> None:
        code, out, err = _run_cli(
            [
                "completion",
                "--text",
                "全テスト成功。残余リスク: なし。",
                "--require-receipt",
                "--fail-on",
                "block",
            ]
        )
        self.assertEqual(code, EXIT_DISPOSITION_FAIL, err)
        env = json.loads(out)
        validate_audit_envelope(env)
        self.assertEqual(env["disposition"], "block")

    def test_cli_import_does_not_load_mcp(self) -> None:
        import subprocess

        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, semantic_guard.cli; assert 'mcp' not in sys.modules; print('LAZY_OK')",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("LAZY_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()

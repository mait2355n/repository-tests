from __future__ import annotations

import copy
import hashlib
import os
import sys
import unittest

from semantic_guard.core import (
    ContentDigest,
    EvidenceTier,
    Finality,
    ObligationState,
    ObligationVerdict,
    SubjectRef,
    build_audit_envelope,
)
from semantic_guard.evidence import (
    ReceiptValidationError,
    capture_command_receipt,
    receipt_to_evidence_item,
    verify_execution_receipt,
)


class TestExecutionReceipt(unittest.TestCase):
    def test_capture_success_receipt_and_use_in_envelope(self) -> None:
        env = dict(os.environ)
        env["SECRET_TEST_TOKEN"] = "super-secret-value-12345"
        receipt = capture_command_receipt(
            [sys.executable, "-c", "print('hello-v2')"],
            env=env,
        )
        self.assertEqual(receipt["exit_code"], 0)
        self.assertFalse(receipt["timed_out"])
        self.assertIn("hello-v2", receipt["stdout_excerpt"])
        self.assertFalse(receipt["stdout_truncated"])
        self.assertNotIn("super-secret-value-12345", str(receipt["environment"]))
        self.assertEqual(
            set(receipt["environment"].keys()),
            {"os_name", "platform", "machine", "python_version"},
        )

        ev = receipt_to_evidence_item(receipt)
        self.assertEqual(ev.tier, EvidenceTier.OBSERVED_TOOL)
        ob = ObligationVerdict(
            obligation_id="ob.cmd",
            description="Command exited cleanly",
            state=ObligationState.SATISFIED,
            finality=Finality.TERMINAL,
            required_min_tier=EvidenceTier.OBSERVED_TOOL,
            blocking=True,
            supporting_evidence_ids=(ev.evidence_id,),
        )
        envelope = build_audit_envelope(
            audit_kind="completion-check",
            subject=SubjectRef(
                subject_id="cmd.check",
                subject_kind="execution",
                digest=ContentDigest(value=receipt["receipt_digest"]["value"]),
            ),
            evidence=(ev,),
            obligations=(ob,),
        )
        self.assertEqual(envelope["disposition"], "pass")

    def test_capture_nonzero_exit(self) -> None:
        receipt = capture_command_receipt(
            [sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(7)"]
        )
        self.assertEqual(receipt["exit_code"], 7)
        self.assertFalse(receipt["timed_out"])
        self.assertIn("boom", receipt["stderr_excerpt"])

    def test_capture_timeout(self) -> None:
        receipt = capture_command_receipt(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            timeout_seconds=0.4,
        )
        self.assertTrue(receipt["timed_out"])
        self.assertIsNone(receipt["exit_code"])

    def test_capture_truncation_keeps_full_sha256(self) -> None:
        receipt = capture_command_receipt(
            [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'a' * 2048)"],
            max_capture_bytes=256,
            excerpt_chars=64,
        )
        self.assertTrue(receipt["stdout_truncated"])
        self.assertEqual(receipt["stdout_bytes"], 2048)
        self.assertEqual(len(receipt["stdout_excerpt"]), 64)
        self.assertEqual(receipt["stdout_sha256"], hashlib.sha256(b"a" * 2048).hexdigest())

    def test_tampered_receipt_rejected(self) -> None:
        receipt = capture_command_receipt([sys.executable, "-c", "print('ok')"])
        tampered_exit = copy.deepcopy(receipt)
        tampered_exit["exit_code"] = 1
        with self.assertRaises(ReceiptValidationError):
            verify_execution_receipt(tampered_exit)

        tampered_out = copy.deepcopy(receipt)
        tampered_out["stdout_excerpt"] = "fake"
        with self.assertRaises(ReceiptValidationError):
            receipt_to_evidence_item(tampered_out)


if __name__ == "__main__":
    unittest.main()

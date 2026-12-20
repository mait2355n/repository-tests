"""Exercise the optional Lean paths against an installed wheel and an empty local cache.

Run with the wheel's virtual-environment Python and Lean 4.36.0 already available in
ELAN_HOME (default ~/.elan). No toolchain installation or user cache writes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SUITES = ("test_claim_scope", "test_discourse", "test_production")


def check_installation() -> None:
    import semantic_guard_workflow as workflow

    if not Path(workflow.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("run against an installed wheel, not a source checkout")


def verify() -> None:
    check_installation()
    home = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan")).resolve()
    with tempfile.TemporaryDirectory(prefix="workflow-lean-") as tmp:
        env = dict(os.environ, HOME=tmp, ELAN_HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONPATH", None)

        def launch(*args: str, payload: dict | None = None) -> dict:
            process = subprocess.run(
                [sys.executable, "-B", "-m", *args],
                cwd=tmp,
                env=env,
                input=None if payload is None else json.dumps(payload).encode(),
                stdout=subprocess.PIPE,
                check=True,
                timeout=360,
            )
            result = json.loads(process.stdout)
            if result.get("status") != "ok":
                raise RuntimeError(f"unexpected status for {args[0]}")
            return result

        event = {
            "schema_version": "production-check/v1",
            "context": "production",
            "phase": "reuse",
            "artifact": "visitor-guide",
            "revision": "r2",
            "sources": [
                {"id": "sheet", "parents": []},
                {"id": "copy", "parents": ["sheet"]},
            ],
            "claims": [{"id": "count", "source": "sheet", "checks": ["copy"]}],
            "dependencies": {
                "changed": ["count"],
                "outputs": ["web", "poster"],
                "uses": [["count", "web"]],
                "observed": [["web", "poster"]],
                "complete": True,
            },
        }
        command = ("semantic_guard_workflow.cli", "audit-production")
        cold = launch(*command, payload=event)
        if cold["engine"] != "source" or [f["code"] for f in cold["findings"]] != ["common_origin", "missing_use"]:
            raise RuntimeError("source route did not detect both the common origin and missing consumer")
        for name in ("claim_scope", "production"):
            launch(f"semantic_guard_workflow.{name}.build")
        native = launch(*command, payload=event)
        if native != dict(cold, engine="native"):
            raise RuntimeError("native and source results differ")
        subprocess.run([sys.executable, "-B", __file__, "--suites"], cwd=tmp, env=env, check=True, timeout=420)


def suites() -> None:
    # Add only the test root, after verifying that the imported package came from the wheel.
    check_installation()
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.loadTestsFromNames(["workflow_tests." + s for s in SUITES])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.skipped or not result.testsRun:
        raise SystemExit("the installed Lean suites must execute without skips")


if __name__ == "__main__":
    if sys.argv[1:] == ["--suites"]:
        suites()
    elif len(sys.argv) == 1:
        verify()
    else:
        raise SystemExit("usage: python scripts/verify_lean_workflows.py")

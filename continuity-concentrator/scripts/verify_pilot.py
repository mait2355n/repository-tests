#!/usr/bin/env python3
"""Capture a frozen, independently authored case through the public CLI.

This records mechanical behavior and application bytes, not semantic adequacy.
An independent source-derived oracle must evaluate the delivered bundle separately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--records", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--max-bytes", type=int, default=32768)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    store = output / "store"
    root = args.root.resolve()
    raw = args.records.read_bytes()
    records = json.loads(raw)
    paths = sorted({e["path"] for r in records for e in r.get("evidence", [])})
    sources = [{"path": p, "bytes": (root / p).stat().st_size,
                "sha256": hashlib.sha256((root / p).read_bytes()).hexdigest()} for p in paths]
    calls = []

    def call(name, operation, arguments, expected=True):
        request = output / f"{name}.request.json"
        request.write_text(canonical(arguments) + "\n", encoding="utf-8")
        cmd = [sys.executable, "-m", "continuity_concentrator.cli", "request",
               "--store", str(store), "--operation", operation, "--file", str(request)]
        result = subprocess.run(cmd, cwd=output, capture_output=True, timeout=60)
        (output / f"{name}.json").write_bytes(result.stdout)
        data = json.loads(result.stdout)
        assert data["ok"] is expected, data
        assert result.returncode == (0 if expected else 1), result.stderr
        assert not result.stderr, result.stderr
        calls.append({"name": name, "operation": operation, "ok": data["ok"],
                      "application_bytes": len(canonical(data).encode("utf-8")),
                      "stdout_bytes": len(result.stdout)})
        return data

    call("01-init", "init", {})
    call("02-project", "project_add", {"project_id": args.project, "root": str(root)})
    call("03-capture", "capture", {"project_id": args.project, "record": records})
    refs = [r["entity_id"] for r in records]
    bundle_args = {"project_id": args.project, "scope": args.scope, "task": args.task,
                   "refs": refs, "max_bytes": args.max_bytes}
    bundle = call("04-bundle", "bundle", bundle_args)
    assert len(bundle["data"]["records"]) == len(records)
    assert bundle["data"]["budget"]["used_bytes"] == calls[-1]["application_bytes"]
    assert not bundle["data"]["manifest"]["omitted"]
    assert not bundle["data"]["manifest"]["stale_candidates"]
    small = call("05-budget-refusal", "bundle", {**bundle_args, "max_bytes": 512}, False)
    assert small["error"]["code"] == "budget_too_small"
    call("06-check", "check", {"project_id": args.project})
    assert all(hashlib.sha256((root / s["path"]).read_bytes()).hexdigest() == s["sha256"] for s in sources)
    report = {"schema_version": "continuity-pilot-receipt/v1", "case_id": args.project,
              "candidate_sha256": hashlib.sha256(raw).hexdigest(), "sources": sources,
              "source_bytes": sum(s["bytes"] for s in sources), "calls": calls,
              "recovery_deliveries": ["04-bundle.json"], "additional_read_bytes": 0,
              "semantic_evaluation": "pending_independent_oracle",
              "measurement_boundary": "Canonical application-envelope UTF-8 bytes. Construction reads, filesystem hashing, transport framing and model tokens are separate; no token or total I/O saving claim."}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(canonical({"output": str(output), "source_bytes": report["source_bytes"],
                     "bundle_bytes": calls[3]["application_bytes"], "candidate_sha256": report["candidate_sha256"]}))


if __name__ == "__main__":
    main()

"""Verify the interpreter and the two checkouts used by a Criterion Loom job."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

WORKFLOW = "mait2355n/repository-tests/.github/workflows/criterion-loom.yml"


def check_versions(python: str, actual: tuple[int, int], uv: str, output: str):
    if f"{actual[0]}.{actual[1]}" != python:
        raise ValueError(f"Expected Python {python}, got {actual}")
    if output.split()[:2] != ["uv", uv]:
        raise ValueError(f"Expected uv {uv}, got {output!r}")


def check_revisions(caller: str, suite: str, product: str, requested: str):
    if product != requested or not re.fullmatch(r"[0-9a-f]{40}", requested):
        raise ValueError("Product checkout differs from the triggering commit")
    if not re.fullmatch(r"[0-9a-f]{40}", suite):
        raise ValueError("Expected a full test commit")
    # The product names both the workflow revision and its test data revision.
    # Match entire lines so a branch, prefix or suffixed SHA cannot pass.
    uses = re.findall(r"^\s*uses:\s*(\S+)\s*$", caller, re.MULTILINE)
    refs = re.findall(r'^\s*suite_ref:\s*"([0-9a-f]{40})"\s*$', caller, re.MULTILINE)
    if uses != [WORKFLOW + "@" + suite] or refs != [suite]:
        raise ValueError("Product workflow and test checkout must use the same commit")


def head(path: Path) -> str:
    return subprocess.check_output(
        ["git", "-C", str(path), "rev-parse", "HEAD"], text=True
    ).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python")
    args = parser.parse_args()
    product = Path("product")
    suites = Path(__file__).resolve().parents[1]
    uv = subprocess.check_output(["uv", "--version"], text=True).strip()
    check_versions(args.python, sys.version_info[:2], os.environ["UV_VERSION"], uv)
    revision, suite = head(product), head(suites)
    caller = (product / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    check_revisions(caller, suite, revision, os.environ["GITHUB_SHA"])
    print(f"Python {sys.version.split()[0]}, {uv}, product {revision}, suite {suite}")


if __name__ == "__main__":
    main()

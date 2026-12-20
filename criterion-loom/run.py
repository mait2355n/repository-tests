"""Run committed Criterion Loom tests against an isolated export of the product."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SUITES = ("tests", "tests_v2", "workflow_tests")
TEST_ROOTS = (*SUITES, "fixtures")
SOURCE_PATHS = (
    "src",
    "kernel",
    "schemas",
    "skills",
    "docs",
    "pyproject.toml",
    "uv.lock",
)


def git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args])


def resolve(repo: Path, rev: str) -> str:
    return (
        git(repo, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}")
        .decode()
        .strip()
    )


def objects(repo: Path, revision: str, paths: tuple[str, ...]) -> dict[str, str]:
    entries = git(repo, "ls-tree", "-z", revision, "--", *paths).decode().split("\0")
    return {line.split("\t")[1]: line.split()[2] for line in entries if line}


def is_test_path(path: str) -> bool:
    parts = Path(path).parts
    return (
        path.startswith((".github/workflows/", "validation/"))
        or bool(set(parts) & {*TEST_ROOTS, "test", "testdata", "__tests__"})
        or parts[-1].startswith("test_")
        or parts[-1].endswith(("_test.py", "_test.go", ".test.ts", ".spec.ts"))
    )


def check_range(repo: Path, base: str, head: str) -> None:
    """Check every outgoing commit. A later deletion must not hide an earlier addition."""
    start = resolve(repo, base)
    subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", start, head], check=True
    )
    commits = (
        git(repo, "rev-list", "--reverse", start + ".." + head).decode().splitlines()
    )
    conflicts = []
    for commit in commits:
        paths = (
            git(
                repo,
                "diff-tree",
                "--root",
                "-m",
                "-r",
                "--no-renames",
                "--no-commit-id",
                "--name-only",
                "-z",
                commit,
            )
            .decode()
            .split("\0")
        )
        conflicts.extend(
            (commit[:12], path) for path in paths if path and is_test_path(path)
        )
    if conflicts:
        for commit, path in conflicts:
            print(f"{commit}  {path}", file=sys.stderr)
        raise SystemExit(f"Found {len(conflicts)} changes in test or workflow paths.")
    print(
        f"Checked {len(commits)} product commits since {start[:12]}. No test paths changed."
    )


def export(
    repo: Path, revision: str, paths: tuple[str, ...], destination: Path
) -> None:
    """Only committed, ordinary source files are copied. No worktree or index is modified."""
    with tempfile.TemporaryFile() as output:
        subprocess.run(
            ["git", "-C", str(repo), "archive", "--format=tar", revision, "--", *paths],
            check=True,
            stdout=output,
        )
        output.seek(0)
        with tarfile.open(fileobj=output) as archive:
            for member in archive:
                if not (member.isfile() or member.isdir()):
                    raise SystemExit(f"Unexpected archive member {member.name!r}")
                archive.extract(member, path=destination, filter="data")


def run_tests(src: Path, manifest: dict, offline: bool) -> None:
    env = dict(os.environ)
    for name in ("UV_PROJECT_ENVIRONMENT", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(name, None)
    env["PYTHONNOUSERSITE"] = "1"
    sync = [
        "uv",
        "sync",
        "--locked",
        "--python",
        "3.13",
        "--extra",
        "nlp-ja",
        "--extra",
        "nlp-ja-dependency",
    ]
    if offline:
        sync.append("--offline")
    subprocess.run(sync, cwd=src, env=env, check=True)
    bindir = src / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    python = bindir / ("python.exe" if os.name == "nt" else "python")
    for suite in SUITES:
        args = [str(python), "-m", "unittest", "discover", "-s", suite]
        if suite == "workflow_tests":
            args.extend(["-t", "."])
        result = subprocess.run(
            args,
            cwd=src,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        print(suite, result.stdout, flush=True)
        result.check_returncode()
        match = re.search(r"^Ran (\d+) tests? in ", result.stdout, re.MULTILINE)
        if (
            not match
            or int(match[1]) != manifest["suite_counts"][suite]
            or not result.stdout.rstrip().endswith("OK")
        ):
            raise SystemExit(f"{suite}: unexpected count or skipped tests")
    cli = bindir / ("semantic-guard.exe" if os.name == "nt" else "semantic-guard")
    output = subprocess.check_output(
        [str(cli), "verify", "--fixtures", "--metamorphic"], cwd=src, env=env
    )
    report = json.loads(output)
    checked = report["metamorphic"]["invariance"]
    fixtures = report["fixtures"]
    if (
        not report["ok"]
        or fixtures["passed"] != fixtures["total"]
        or fixtures["total"] != manifest["fixture_count"]
        or checked["stable"] != checked["checked"]
        or checked["checked"] != manifest["invariance_count"]
    ):
        raise SystemExit("Unexpected fixture or invariance results")
    print(f"Fixtures: {fixtures['passed']}. Stable rewrites: {checked['stable']}.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product", type=Path, help="Criterion Loom checkout")
    parser.add_argument("--ref", default="HEAD", help="Committed product revision")
    parser.add_argument("--offline", action="store_true", help="Use the local uv cache")
    parser.add_argument(
        "--check-since",
        metavar="BASE",
        help="Check all product commits after BASE for tests",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Check the commit range without running tests",
    )
    args = parser.parse_args()
    if args.check_only and not args.check_since:
        parser.error("--check-only requires --check-since")
    product = args.product.resolve()
    rev = resolve(product, args.ref)
    if args.check_since:
        check_range(product, args.check_since, rev)
    if args.check_only:
        return
    test_commit = resolve(ROOT, "HEAD")
    test_tree = test_commit + ":" + HERE.name
    manifest = json.loads(git(ROOT, "show", test_tree + "/suite.json"))
    if objects(ROOT, test_tree, TEST_ROOTS) != manifest["test_trees"]:
        raise SystemExit("Test/data trees differ from suite.json")
    if objects(product, rev, SOURCE_PATHS) != manifest["source_objects"]:
        raise SystemExit(
            "Product source differs from the recorded suite. Choose the matching --ref."
        )
    print(f"Source {rev}\nTests  {test_commit}", flush=True)
    with tempfile.TemporaryDirectory(prefix="criterion-loom-suite-") as folder:
        dest = Path(folder)
        export(
            product, rev, (*SOURCE_PATHS, "README.md", "README.ja.md", "LICENSE"), dest
        )
        export(ROOT, test_tree, TEST_ROOTS, dest)
        run_tests(dest, manifest, args.offline)


if __name__ == "__main__":
    main()

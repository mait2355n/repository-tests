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
TEST_ROOTS = (
    *SUITES,
    "fixtures",
    "calibration.py",
    "check_distribution.py",
    "check_ci.py",
)
SOURCE_PATHS = (
    "src",
    "kernel",
    "schemas",
    "skills",
    "docs",
    "pyproject.toml",
    "uv.lock",
    "scripts/distribution_binding.py",
    "scripts/work_vocabulary.py",
    "work-vocabulary.lock.json",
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


def check_layout(repo: Path, rev: str) -> None:
    paths = git(repo, "ls-tree", "-r", "--name-only", "-z", rev).decode().split("\0")
    blocked = [
        p
        for p in paths
        if p
        and p != ".github/workflows/ci.yml"
        and (
            is_test_path(p)
            or p.endswith(".expected.json")
            or p
            in {
                "src/semantic_guard_workflow/evaluation.py",
                "src/semantic_guard_workflow/metamorphic.py",
                "scripts/verify_packaged_contracts.py",
                "scripts/verify_lean_workflows.py",
            }
        )
    ]
    if blocked:
        raise SystemExit(f"Unexpected test paths in product: {blocked}")


def run_tests(src: Path, manifest: dict, offline: bool, contracts: str | None) -> None:
    env = dict(os.environ)
    for name in ("UV_PROJECT_ENVIRONMENT", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(name, None)
    env["PYTHONNOUSERSITE"] = "1"
    sync = [
        "uv",
        "sync",
        "--locked",
        "--python",
        contracts or "3.13",
    ]
    if not contracts:
        sync.extend(["--extra", "nlp-ja", "--extra", "nlp-ja-dependency"])
    if offline:
        sync.append("--offline")
    subprocess.run(sync, cwd=src, env=env, check=True)
    bindir = src / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    python = bindir / ("python.exe" if os.name == "nt" else "python")
    subprocess.run(
        [str(python), "-m", "compileall", "-q", "src", *SUITES],
        cwd=src,
        env=env,
        check=True,
    )
    for suite in SUITES[:2] if contracts else SUITES:
        args = [str(python), "-m", "unittest", "discover", "-s", suite]
        if suite == "workflow_tests":
            args.extend(["-t", "."])
        if contracts:
            args.append("-v")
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
        expected = manifest["suite_counts"][suite]
        if (
            match
            and int(match[1]) == expected
            and result.stdout.rstrip().endswith("OK")
        ):
            continue
        # Interpreter-only jobs can lack Lean. Only the explicitly identified
        # native class may be absent, and the full job accepts no skips.
        if (
            contracts
            and suite == "tests_v2"
            and match
            and int(match[1]) == expected - manifest["native_decision_count"]
            and result.stdout.rstrip().endswith("OK (skipped=1)")
            and "setUpClass (test_decision_source.NativeDecisionChecks)"
            in result.stdout
            and "Native decision replay requires Lean 4.36.0" in result.stdout
        ):
            continue
        raise SystemExit(f"{suite}: unexpected count or skipped tests")
    cli = bindir / ("semantic-guard.exe" if os.name == "nt" else "semantic-guard")
    installation = json.loads(
        subprocess.check_output([str(cli), "verify"], cwd=src, env=env)
    )
    if not installation["ok"]:
        raise SystemExit("Invalid installation")
    if contracts:
        return
    calibration = subprocess.run(
        [str(python), "-I", "calibration.py"],
        cwd=src,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if calibration.returncode:
        print(calibration.stderr, file=sys.stderr)
        print(calibration.stdout, file=sys.stderr)
        calibration.check_returncode()
    report = json.loads(calibration.stdout)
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
    parser.add_argument(
        "--contracts",
        choices=["3.11", "3.12", "3.13"],
        help="Only run interpreter compatibility checks. Full mode requires Lean.",
    )
    parser.add_argument(
        "--candidate",
        action="store_true",
        help="Exercise a new source revision, without certifying a recorded pairing",
    )
    args = parser.parse_args()
    if args.check_only and not args.check_since:
        parser.error("--check-only requires --check-since")
    product = args.product.resolve()
    rev = resolve(product, args.ref)
    if args.check_since:
        check_range(product, args.check_since, rev)
    check_layout(product, rev)
    if args.check_only:
        return
    test_commit = resolve(ROOT, "HEAD")
    test_tree = test_commit + ":" + HERE.name
    manifest = json.loads(git(ROOT, "show", test_tree + "/suite.json"))
    if objects(ROOT, test_tree, TEST_ROOTS) != manifest["test_trees"]:
        raise SystemExit("Test/data trees differ from suite.json")
    if objects(product, rev, SOURCE_PATHS) != manifest["source_objects"]:
        if not args.candidate:
            raise SystemExit(
                "Product source differs from suite.json. Choose the matching --ref or explicitly use --candidate."
            )
        print("Testing a candidate outside the recorded source pairing.", flush=True)
    print(f"Source {rev}\nTests  {test_commit}", flush=True)
    with tempfile.TemporaryDirectory(prefix="criterion-loom-suite-") as folder:
        dest = Path(folder)
        export(
            product, rev, (*SOURCE_PATHS, "README.md", "README.ja.md", "LICENSE"), dest
        )
        export(ROOT, test_tree, (*TEST_ROOTS, "suite.json"), dest)
        run_tests(dest, manifest, args.offline, args.contracts)


if __name__ == "__main__":
    main()

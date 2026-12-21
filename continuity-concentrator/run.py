"""Exercise a committed Continuity Concentrator revision in a disposable checkout."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
SUITES = HERE.parent
NAME = "continuity-concentrator"
WORKFLOW = f".github/workflows/{NAME}.yml"
CALLER = ".github/workflows/ci.yml"


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def revision(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")


def check_pair(product: Path, source: str, suite: str, candidate: bool) -> str:
    caller = git(product, "show", f"{source}:{CALLER}")
    refs = re.findall(r"(?m)^ *uses: mait2355n/repository-tests/\.github/workflows/"
                      r"continuity-concentrator\.yml@([0-9a-f]{40}) *$", caller)
    selected = re.findall(r'(?m)^ *suite_ref: "([0-9a-f]{40})" *$', caller)
    if len(refs) != 1 or selected != refs:
        raise SystemExit("The workflow and suite must refer to the same full commit.")
    pin = refs[0]
    if candidate:
        print("Testing a candidate suite. The product pin is not being certified.")
    else:
        # Unrelated changes to other projects in repository-tests are harmless.
        for name in (NAME, WORKFLOW):
            if git(SUITES, "rev-parse", f"{pin}:{name}") != git(SUITES, "rev-parse", f"{suite}:{name}"):
                raise SystemExit(f"Use repository-tests at {pin} or select --candidate explicitly.")
    return pin


def export(repo: Path, ref: str, dest: Path, *paths: str, strip: int = 0) -> None:
    # Export the selected commits, never local SQLite files or ignored build output.
    with tempfile.TemporaryFile() as output:
        subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", ref, "--", *paths],
                       stdout=output, check=True)
        output.seek(0)
        with tarfile.open(fileobj=output) as archive:
            for entry in archive:
                if entry.isdir():
                    continue
                parts = Path(entry.name).parts[strip:]
                if not parts or not entry.isfile() or Path(entry.name).is_absolute() or ".." in parts:
                    raise SystemExit(f"Unexpected entry in source archive: {entry.name}")
                key = Path(*parts)
                if not strip and (parts[0] in {"tests", "scripts", "fixtures", "var"} or
                                  key.name.startswith("test_") or key.suffix in {".db", ".sqlite", ".sqlite3", ".pyc"} or
                                  (parts[0] == ".github" and key.as_posix() != CALLER)):
                    raise SystemExit(f"Unexpected test or runtime file in product: {key}")
                target = dest / key
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(entry) as inp, target.open("xb") as out:
                    shutil.copyfileobj(inp, out)
                target.chmod(entry.mode & 0o777)


def verify_tests(python: Path, root: Path, env: dict[str, str], count: int) -> None:
    command = [str(python), "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
    result = subprocess.run(command, cwd=root, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, encoding="utf-8")
    found = re.findall(r"^Ran (\d+) tests? in ", result.stdout, re.MULTILINE)
    if result.returncode or found != [str(count)] or not result.stdout.rstrip().endswith("\nOK"):
        print(result.stdout, file=sys.stderr)
        raise SystemExit(f"Expected exactly {count} passing tests without skips.")
    print(f"Ran {count} tests without skips.", flush=True)


def save_dist(output: Path, report: dict, ids: dict) -> None:
    # Only the two public archives and their provenance leave the temporary directory.
    files = {}
    for name, item in report["artifacts"].items():
        if Path(name).name != name or not name.endswith((".whl", ".tar.gz")):
            raise SystemExit("Invalid distribution filename.")
        blob = Path(item["path"]).read_bytes()
        if hashlib.sha256(blob).hexdigest() != item["sha256"]:
            raise SystemExit("Distribution changed after verification.")
        files[name] = blob
    if len(files) != 2 or not all(any(n.endswith(s) for n in files) for s in (".whl",".tar.gz")):
        raise SystemExit("Expected a wheel and a source archive.")
    output.mkdir(parents=True, exist_ok=False)
    for name, blob in files.items():
        (output / name).write_bytes(blob)
    info = {**ids, "sha256": {n: hashlib.sha256(b).hexdigest() for n,b in files.items()}}
    raw = (json.dumps(info, sort_keys=True, indent=2) + "\n").encode()
    (output / "manifest.json").write_bytes(raw)
    print("Distribution manifest SHA-256", hashlib.sha256(raw).hexdigest(), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product", type=Path, help="Git checkout of Continuity Concentrator")
    parser.add_argument("--ref", default="HEAD", help="Product commit or branch to test")
    parser.add_argument("--python", default="3.13", help="Python minor version for uv")
    parser.add_argument("--offline", action="store_true", help="Use locally cached packages")
    parser.add_argument("--candidate", action="store_true", help="Try a different committed suite")
    parser.add_argument("--distribution", action="store_true", help="Build and verify the wheel and sdist")
    parser.add_argument("--save-dist", type=Path, help="Keep the verified pair in a new directory")
    args = parser.parse_args()
    if args.save_dist and (args.candidate or args.save_dist.exists()):
        parser.error("--save-dist requires a new directory and a pinned suite")
    if not re.fullmatch(r"3\.[0-9]+", args.python):
        parser.error("Pass a Python minor version, for example 3.13")
    product = args.product.resolve(strict=True)
    source = revision(product, args.ref)
    suite = revision(SUITES, "HEAD")
    if git(SUITES, "status", "--porcelain", "--", NAME, WORKFLOW):
        raise SystemExit("Commit the suite and reusable workflow before running this check.")
    if (SUITES / NAME / "run.py").read_bytes() != subprocess.check_output(
            ["git", "-C", str(SUITES), "show", f"{suite}:{NAME}/run.py"]):
        raise SystemExit("Runner does not match the selected test commit.")
    pin = check_pair(product, source, suite, args.candidate)
    metadata = json.loads(git(SUITES, "show", f"{suite}:{NAME}/suite.json"))
    count = metadata["tests"]
    print("Product", source, "suite", suite, "pin", pin, flush=True)
    env = {k:v for k,v in os.environ.items() if k not in {
        "CONTINUITY_STORE", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "UV_PROJECT",
        "UV_PROJECT_ENVIRONMENT", "PYTHONOPTIMIZE",
    }}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    if args.offline:
        env["UV_OFFLINE"] = "1"
    with tempfile.TemporaryDirectory(prefix="continuity-suite-") as directory:
        root = Path(directory).resolve() / "product"
        export(product, source, root)
        if tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["name"] != NAME:
            raise SystemExit("Unexpected product.")
        subprocess.run(["uv","sync","--locked","--python",args.python], cwd=root, env=env, check=True)
        python = root / ".venv/bin/python"
        actual = subprocess.check_output([str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                                         cwd=root,env=env,text=True).strip()
        if actual != args.python:
            raise SystemExit("Unexpected Python version")
        with tempfile.TemporaryDirectory(dir=directory) as scripts:
            export(SUITES, suite, Path(scripts), NAME + "/scripts", strip=1)
            check = Path(scripts) / "scripts/verify_publication.py"
            report = json.loads(subprocess.check_output(
                [str(python), "-IB", str(check), "--root", str(root)], cwd=root, env=env, text=True))
            if not report["ok"]:
                raise SystemExit(report["errors"])
            print("Source files", report["file_count"], "companions", report["companion_count"],
                  "links", report["local_links_checked"], flush=True)
        export(SUITES, suite, root, NAME + "/scripts", NAME + "/tests", strip=1)
        verify_tests(python, root, env, count)
        if args.distribution or args.save_dist:
            command = [str(python), "-IB", "scripts/verify_distribution.py", "--python", args.python]
            if args.offline:
                command.append("--offline")
            run = subprocess.run(command, cwd=root, env=env, text=True, stdout=subprocess.PIPE)
            if run.returncode:
                raise SystemExit(run.stdout or "Distribution verification failed.")
            result = json.loads(run.stdout)
            verified = json.loads(Path(result["report"]).read_bytes())
            if not (result["ok"] and verified["ok"] and verified["sdist_rebuild"]["package_bytes_equal"]):
                raise SystemExit("Missing distribution evidence.")
            print("Verified installed CLI, MCP and wheel rebuilt from sdist.", flush=True)
            if args.save_dist:
                save_dist(args.save_dist, verified, dict(product=source, tree=git(product,"rev-parse",source+"^{tree}"),
                          suite=suite, pin=pin, python=actual, tests=count))


if __name__ == "__main__":
    main()

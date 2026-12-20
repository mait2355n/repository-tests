"""Run Work Vocabulary in a temporary checkout with the separately stored tests."""

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()


def export(repo, rev, out, *paths):
    with tempfile.TemporaryFile() as archive:
        subprocess.run(
            ["git", "-C", str(repo), "archive", "--format=tar", rev, "--", *paths],
            check=True,
            stdout=archive,
        )
        archive.seek(0)
        with tarfile.open(fileobj=archive) as source:
            for entry in source:
                if not (entry.isdir() or entry.isfile()):
                    raise SystemExit(f"Unexpected archive entry: {entry.name}")
                if entry.isfile() and (out / entry.name).exists():
                    raise SystemExit(f"Refusing to overwrite {entry.name}")
                source.extract(entry, out, filter="data")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local work-vocabulary clone")
    parser.add_argument(
        "--ref", help="Require this revision to match the recorded source"
    )
    parser.add_argument(
        "--index", action="store_true", help="Also run offline Chrome and Node checks"
    )
    args = parser.parse_args()
    suite_rev = git(REPO, "rev-parse", "HEAD")
    project = f"{suite_rev}:{HERE.name}"
    meta = json.loads(git(REPO, "show", project + "/suite.json"))
    ref = args.ref or meta["source_revision"]
    commit = git(
        args.source, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"
    )
    if commit != meta["source_revision"]:
        raise SystemExit("Source revision differs from suite.json")
    if git(REPO, "rev-parse", project + "/suite") != meta["suite_tree"]:
        raise SystemExit("Test suite differs from suite.json")
    print(f"Source {commit}\nTests  {suite_rev}", flush=True)
    with tempfile.TemporaryDirectory(prefix="work-vocabulary-") as tmp:
        out = Path(tmp)
        export(args.source, commit, out)
        export(REPO, project + "/suite", out)
        lake = out / "lakefile.toml"
        text = lake.read_text(encoding="utf-8")
        if text.count("defaultTargets = [") != 1:
            raise SystemExit("Unexpected Lake configuration")
        text = text.replace("defaultTargets = [", 'defaultTargets = ["Tests", ')
        lake.write_text(text + '\n[[lean_lib]]\nname = "Tests"\n', encoding="utf-8")
        commands = ["verify.py", "tools/faults.py"]
        if args.index:
            commands.append("tools/index/verify.py")
        for script in commands:
            subprocess.run([sys.executable, "-B", script], cwd=out, check=True)


if __name__ == "__main__":
    main()

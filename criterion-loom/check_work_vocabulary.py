"""Exercise the pin, explicit update and rollback using two disposable local clones."""

import argparse
import hashlib
import json
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path


def require(ok, why):
    if not ok:
        raise ValueError(why)


def git(repo, *args):
    return (
        subprocess.check_output(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Local test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "commit.gpgSign=false",
                "-c",
                "core.autocrlf=false",
                *args,
            ]
        )
        .decode()
        .strip()
    )


def clone(repo, ref, destination):
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
    destination.mkdir()
    git(destination, "init", "--quiet")
    # CI also checks detached pull-request merge commits without a local branch.
    git(destination, "fetch", "--quiet", "--no-tags", str(repo.resolve()), commit)
    git(destination, "checkout", "--quiet", "--detach", commit)
    return commit


def save(repo, label):
    git(repo, "add", "--update")
    git(repo, "commit", "--quiet", "-m", label)
    return git(repo, "rev-parse", "HEAD")


def check_pair(product, source):
    lock = json.loads((product / "work-vocabulary.lock.json").read_bytes())
    lib = product / "kernel/WorkVocabulary"
    names = {p.name for p in lib.glob("*.lean")}
    require(len(names) == 8 and set(lock["sha256"]) == names, "wrong subset")
    for name in names:
        canonical = (source / "WorkVocabulary" / name).read_bytes()
        require(canonical == (lib / name).read_bytes(), name)
        require(hashlib.sha256(canonical).hexdigest() == lock["sha256"][name], name)
    require(lock["commit"] == git(source, "rev-parse", "HEAD"), "wrong revision")


def exercise(product, source, initial):
    script = product / "scripts/work_vocabulary.py"
    require(
        script.is_file(), "This Criterion Loom revision lacks the vocabulary importer"
    )
    origin = ("--source", str(source))
    update = ("update", *origin, "--ref")
    lock = product / "work-vocabulary.lock.json"

    def cli(*args, error=None):
        p = subprocess.run(
            [sys.executable, "-B", str(script), *args],
            cwd=product,
            text=True,
            capture_output=True,
            check=False,
        )
        if error is None:
            require(p.returncode == 0, p.stderr)
        else:
            require(p.returncode != 0 and error in p.stderr, (args, p.stderr))

    def unchanged():
        require(not git(product, "status", "--porcelain"), "unexpected product changes")

    cli("check")
    cli("check", *origin)
    check_pair(product, source)
    cli(*update, initial)
    unchanged()

    # Even an edit unrelated to the verdict must be visible and must survive a rejected update.
    local = product / "kernel/WorkVocabulary/Claims.lean"
    old = local.read_bytes()
    edited = old + b"\n-- local edit\n"
    local.write_bytes(edited)
    cli("check", error="Claims.lean")
    cli(*update, initial, error="Claims.lean")
    require(local.read_bytes() == edited, "overwrote an unsaved edit")
    local.write_bytes(old)
    unchanged()

    # HEAD may advance without silently changing the pinned input.
    target = source / "WorkVocabulary/Core.lean"
    target.write_bytes(target.read_bytes() + b"\n-- next source edition\n")
    cli(*update, "HEAD")
    unchanged()
    next_rev = save(source, "next edition")
    cli("check", *origin)
    unchanged()

    # Fail on the last write, after an actual source replacement.
    env = runpy.run_path(str(script))
    real_replace = env["replace"]
    called = []

    def interrupt(path, data):
        called.append(path.name)
        if path == lock:
            raise OSError("simulated lock write failure")
        real_replace(path, data)

    env["update"].__globals__["replace"] = interrupt
    try:
        env["update"](source, next_rev)
    except OSError as exc:
        require("simulated" in str(exc), str(exc))
    else:
        raise ValueError("expected lock failure")
    require(called == ["Core.lean", lock.name, "Core.lean"], called)
    unchanged()

    cli(*update, next_rev)
    check_pair(product, source)
    cli("check", *origin)
    save(product, "adopt selected edition")
    cli(*update, initial)
    git(source, "checkout", "--quiet", "--detach", initial)
    check_pair(product, source)
    save(product, "return to previous edition")
    require(
        git(product, "rev-parse", "HEAD^{tree}")
        == git(product, "rev-parse", "HEAD~2^{tree}"),
        "rollback did not restore the product tree",
    )
    unchanged()

    bad = source / "WorkVocabulary/Use.lean"
    bad.write_bytes(b"import WorkVocabulary.Quantities\n" + bad.read_bytes())
    cli(*update, save(source, "outside subset"), error="outside the bundled subset")
    unchanged()
    bad.unlink()
    cli(*update, save(source, "missing module"), error="WorkVocabulary/Use.lean")
    unchanged()
    (source / "lean-toolchain").write_text("incompatible\n", encoding="utf-8")
    cli(*update, save(source, "different toolchain"), error="toolchains differ")
    unchanged()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product", type=Path)
    parser.add_argument("vocabulary", type=Path)
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        product = Path(tmp).resolve() / "product"
        source = Path(tmp).resolve() / "source"
        rev = clone(args.product, args.ref, product)
        lock = product / "work-vocabulary.lock.json"
        if not lock.is_file():
            raise SystemExit("This Criterion Loom revision has no work-vocabulary.lock.json")
        original = json.loads(lock.read_bytes())["commit"]
        clone(args.vocabulary, original, source)
        exercise(product, source, original)
        print(f"Product {rev}\nVocabulary {original}")
        print(
            "8 modules matched. Advanced source, local edits, failed writes, explicit updates, rollback, missing imports and incompatible inputs checked."
        )


if __name__ == "__main__":
    main()

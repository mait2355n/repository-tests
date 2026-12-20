"""Build or verify a pair of archives and exercise the wheel outside the checkout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
UNSHIPPED = {
    "tests",
    "tests_v2",
    "workflow_tests",
    "fixtures",
    "validation",
    ".lake",
    "__pycache__",
}
REMOVED = {
    "semantic_guard_workflow/evaluation.py",
    "semantic_guard_workflow/metamorphic.py",
}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def inspect(files: dict[str, bytes], lock: bytes, kind: str) -> None:
    for name in files:
        path = PurePosixPath(name)
        if (
            set(path.parts) & UNSHIPPED
            or name in REMOVED
            or name.startswith("scripts/")
            or path.name.startswith("test_")
            or path.name.endswith((".expected.json", "_test.py"))
        ):
            raise ValueError(f"Unexpected development file in {kind}: {name}")
    prefix = "semantic_guard/" if kind == "wheel" else ""
    require(
        files[prefix + "work-vocabulary.lock.json"] == lock,
        "Unexpected vocabulary lock",
    )
    expected = json.loads(lock)["sha256"]
    modules = {
        PurePosixPath(name).name: hashlib.sha256(blob).hexdigest()
        for name, blob in files.items()
        if name.startswith(prefix + "kernel/WorkVocabulary/") and name.endswith(".lean")
    }
    require(
        len(modules) == 8 and modules == expected, "Vocabulary differs from the lock"
    )
    print(
        f"{kind}: {len(files)} files, 8 pinned modules and no test payload", flush=True
    )


def archives(dist: Path, lock: bytes) -> Path:
    (wheel,) = dist.glob("*.whl")
    (source,) = dist.glob("*.tar.gz")
    with zipfile.ZipFile(wheel) as package:
        inspect({n: package.read(n) for n in package.namelist()}, lock, "wheel")
    with tarfile.open(source) as package:
        files = {}
        for m in package:
            if m.isdir():
                continue
            require(m.isfile(), f"Unexpected member: {m.name}")
            path = m.name.split("/", 1)[1].removeprefix("src/")
            files[path] = package.extractfile(m).read()
        inspect(files, lock, "sdist")
    return wheel


def binding(product, dist, commit, mode, env):
    """Use the product's verifier, including its clean Git checkout checks."""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(product / "scripts/distribution_binding.py"),
            mode,
            "--project-root",
            str(product),
            "--dist-dir",
            str(dist),
            "--expected-commit",
            commit,
        ],
        env=env,
        check=False,
        stdout=subprocess.PIPE,
    )
    report = json.loads(result.stdout)
    require(result.returncode == 0 and report["status"] == "pass", report["errors"])
    return report["subject"]["manifest_sha256"]


def prepare_archives(args, product, work, env):
    if args.from_dist is not None:
        # Never rebuild or generate a new manifest on the receiving machine.
        # The installer runs from a different directory. Preserve the last
        # component for the verifier's symlink check.
        dist = args.from_dist.absolute()
        digest = binding(product, dist, args.expected_commit, "check", env)
        require(digest == args.manifest_sha256, "Manifest differs from the build job")
    else:
        dist = work / "dist"
        subprocess.run(
            ["uv", "build", "--out-dir", str(dist)], cwd=product, env=env, check=True
        )
        if args.save_dist is None:
            return dist
        # uv writes this marker into the fresh output directory. No other extras
        # may travel with the wheel, source distribution and two binding files.
        marker = dist / ".gitignore"
        if marker.exists():
            require(
                not marker.is_symlink() and marker.read_bytes() == b"*",
                "Unexpected uv marker",
            )
            marker.unlink()
        digest = binding(product, dist, args.expected_commit, "create", env)
    print(f"Distribution {args.expected_commit} manifest SHA-256 {digest}", flush=True)
    return dist


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product", type=Path)
    parser.add_argument("--offline", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--save-dist", type=Path, help="Save the checked build to a new directory"
    )
    mode.add_argument(
        "--from-dist", type=Path, help="Check a transferred build without rebuilding"
    )
    parser.add_argument("--expected-commit", help="Full Git SHA from the build request")
    parser.add_argument(
        "--manifest-sha256", help="Digest received separately from the archives"
    )
    args = parser.parse_args()
    transfer = args.save_dist is not None or args.from_dist is not None
    if transfer != bool(args.expected_commit):
        parser.error("Use --expected-commit with --save-dist or --from-dist")
    if (args.from_dist is not None) != bool(args.manifest_sha256):
        parser.error("Use --manifest-sha256 with --from-dist")
    if args.save_dist is not None and args.save_dist.exists():
        parser.error("--save-dist requires a new directory")
    product = args.product.resolve()
    version = tomllib.loads((product / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    lock = (product / "work-vocabulary.lock.json").read_bytes()
    env = dict(os.environ)
    for name in (
        "VIRTUAL_ENV",
        "PYTHONPATH",
        "PYTHONHOME",
        "UV_PROJECT_ENVIRONMENT",
        "PYTHONOPTIMIZE",
    ):
        env.pop(name, None)
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1")
    if args.offline:
        env["UV_OFFLINE"] = "1"
    with tempfile.TemporaryDirectory(prefix="criterion-install-") as tmp:
        work = Path(tmp).resolve()
        dist = prepare_archives(args, product, work, env)
        wheel = archives(dist, lock)
        venv = work / "install"
        subprocess.run(
            ["uv", "venv", "--python", sys.executable, str(venv)],
            cwd=work,
            env=env,
            check=True,
        )
        bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        python = str(bin_dir / ("python" + suffix))
        cli = str(bin_dir / ("semantic-guard" + suffix))
        subprocess.run(
            ["uv", "pip", "install", "--python", python, str(wheel)],
            cwd=work,
            env=env,
            check=True,
        )

        def call(argv, expected=0):
            p = subprocess.run(
                argv,
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            require(
                p.returncode == expected,
                f"{argv!r} exited {p.returncode}\n{p.stderr[-2000:]}\n{p.stdout[-1000:]}",
            )
            return p.stdout

        require(
            call([cli, "--version"]).strip() == f"semantic-guard {version}",
            "version mismatch",
        )
        info = json.loads(call([cli, "verify"]))
        require(
            info["ok"] and info["schemas"]["ok"] and info["kernel"]["ok"],
            "installation check failed",
        )
        vocabulary = info["kernel"]["work_vocabulary"]
        require(
            vocabulary["ok"] and vocabulary["module_count"] == 8 and not vocabulary["errors"],
            "installed vocabulary verification failed",
        )
        for legacy_flags in (
            ["--fixtures"],
            ["--metamorphic"],
            ["--fixtures", "--metamorphic"],
        ):
            result = json.loads(call([cli, "verify", *legacy_flags], expected=2))
            require(
                result["ok"] is False
                and result["code"] == "regression_suite_moved"
                and result["guide"]
                == "https://github.com/mait2355n/repository-tests/tree/main/criterion-loom",
                "missing migration guidance",
            )
        for text in ("The task is complete.", "作業は完了した。"):
            report = json.loads(
                call([cli, "completion", "--text", text, "--require-receipt"])
            )
            require(
                report["disposition"] == "block"
                and report["acceptance"]["status"] == "pending",
                "unexpected first-run example",
            )
        call(
            [
                python,
                "-I",
                "-c",
                """
from pathlib import Path
import asyncio, sys
from semantic_guard.mcp_server import EXPECTED_TOOL_NAMES, mcp
import semantic_guard, semantic_guard_workflow, _semantic_guard_shared
for package in (semantic_guard, semantic_guard_workflow, _semantic_guard_shared):
    assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
tools={t.name for t in asyncio.run(mcp.list_tools())}
assert tools == EXPECTED_TOOL_NAMES and len(tools) == 8, tools
""",
            ]
        )
        for name in (
            "tests/test_shared_implementation.py",
            "tests_v2/test_audit_direction.py",
            "tests_v2/test_installation.py",
        ):
            call([python, "-I", str(HERE / name)])
        report = json.loads(call([python, "-I", str(HERE / "calibration.py")]))
        require(report["ok"], "calibration failed")
        print(
            "Installed CLI, migration, imports, shared implementations, direction checks and 8 MCP tools passed."
        )
        print(
            "External calibration:",
            report["fixtures"]["passed"],
            report["metamorphic"]["invariance"]["stable"],
        )
        if args.save_dist is not None:
            shutil.copytree(dist, args.save_dist)


if __name__ == "__main__":
    main()

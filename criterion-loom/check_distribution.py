"""Build both archives, install the wheel outside the checkout, and run external checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product", type=Path)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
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
        dist = work / "dist"
        subprocess.run(
            ["uv", "build", "--out-dir", str(dist)], cwd=product, env=env, check=True
        )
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
        for args in (
            ["--fixtures"],
            ["--metamorphic"],
            ["--fixtures", "--metamorphic"],
        ):
            result = json.loads(call([cli, "verify", *args], expected=2))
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


if __name__ == "__main__":
    main()

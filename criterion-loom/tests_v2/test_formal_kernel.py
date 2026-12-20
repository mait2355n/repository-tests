from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from semantic_guard.formal import (
    EXECUTABLE_BASENAME,
    KERNEL_LIBRARIES,
    KernelExecutionError,
    KernelUnavailableError,
    cache_destination,
    default_cache_root,
    find_lean_toolchain,
    kernel_fingerprint,
    kernel_root,
    kernel_sources,
    run_kernel,
)

_THEOREM_PAT = re.compile(r"^\s*(?:private\s+)?(?:theorem|lemma)\s+", re.M)


class TestFormalKernelLayout(unittest.TestCase):
    def test_all_272_existing_theorems_preserved_plus_epistemic(self) -> None:
        """Count declarations per library. Compilation and replay are separate checks."""
        root = kernel_root()
        lakefile = (root / "lakefile.toml").read_text(encoding="utf-8")
        for lib in KERNEL_LIBRARIES:
            self.assertIn(f'name = "{lib}"', lakefile)

        counts: dict[str, int] = {}
        for lean_file in sorted(root.rglob("*.lean")):
            lib = lean_file.relative_to(root).parts[0]
            text = lean_file.read_text(encoding="utf-8")
            counts[lib] = counts.get(lib, 0) + len(_THEOREM_PAT.findall(text))

        self.assertEqual(counts.get("ClaimScope"), 94)
        self.assertEqual(counts.get("WorkVocabulary"), 87)
        self.assertEqual(counts.get("Chain"), 74)
        self.assertEqual(counts.get("Production"), 17)
        self.assertGreaterEqual(counts.get("Epistemic", 0), 15)

    def test_fingerprint_is_deterministic_and_excludes_lake_dir(self) -> None:
        sources = kernel_sources()
        self.assertIn("Main.lean", sources)
        self.assertIn("ClaimScope/Discourse.lean", sources)
        self.assertTrue(all(not key.startswith(".lake/") for key in sources))
        fp1 = kernel_fingerprint(sources)
        fp2 = kernel_fingerprint(sources)
        self.assertEqual(fp1, fp2)
        self.assertEqual(len(fp1), 64)
        modified = {**sources, "Main.lean": sources["Main.lean"] + b"\n-- changed\n"}
        self.assertNotEqual(fp1, kernel_fingerprint(modified))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, body in sources.items():
                source = root / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(body)
            (root / ".lake").mkdir()
            (root / ".lake" / "Main.lean").write_bytes(b"-- generated")
            self.assertEqual(kernel_sources(root), sources)


class TestFormalKernelRunner(unittest.TestCase):
    def test_platform_cache_root_resolution(self) -> None:
        win = default_cache_root(os_name="nt", env={"LOCALAPPDATA": r"C:\Users\u\AppData\Local"})
        self.assertEqual(win, Path(r"C:\Users\u\AppData\Local") / "semantic-guard" / "kernel-v2")
        posix = default_cache_root(os_name="posix", env={})
        self.assertEqual(posix, Path.home() / ".local" / "share" / "semantic-guard" / "kernel-v2")

    def test_explicit_environment_does_not_inherit_the_process_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            empty_elan = root / "no-elan"
            host = root / "host-bin"
            selected = root / "selected-bin"
            suffix = ".exe" if os.name == "nt" else ""
            for folder in (host, selected):
                folder.mkdir()
                for name in ("lean", "lake"):
                    exe = folder / (name + suffix)
                    exe.write_bytes(b"stub")
                    exe.chmod(0o755)

            with mock.patch.dict(os.environ, {"PATH": str(host)}), mock.patch(
                "semantic_guard.formal.runner._probe_lean_version",
                return_value="Lean (version 4.36.0, test)",
            ) as probe:
                self.assertIsNone(find_lean_toolchain(empty_elan, env={}))
                self.assertIsNone(find_lean_toolchain(empty_elan, env={"PATH": ""}))
                probe.assert_not_called()
                chosen = find_lean_toolchain(empty_elan, env={"PATH": str(selected)})
                self.assertIsNotNone(chosen)
                self.assertEqual(chosen.bin_dir, selected)
                default = find_lean_toolchain(empty_elan)
                self.assertIsNotNone(default)
                self.assertEqual(default.bin_dir, host)

    def test_find_lean_toolchain_windows_and_posix_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            elan = Path(tmp) / "elan"
            bin_dir = elan / "toolchains" / "leanprover--lean4---v4.36.0" / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "lean.exe").write_bytes(b"fake")
            (bin_dir / "lake.exe").write_bytes(b"fake")

            with mock.patch(
                "semantic_guard.formal.runner._probe_lean_version",
                return_value="Lean (version 4.36.0, x86_64-w64-windows-gnu)",
            ):
                tc = find_lean_toolchain(elan, os_name="nt", env={})
                self.assertIsNotNone(tc)
                assert tc is not None
                self.assertEqual(tc.lean.name, "lean.exe")
                self.assertEqual(tc.lake.name, "lake.exe")
                self.assertEqual(tc.version, "4.36.0")

            # POSIX expects no .exe suffix
            self.assertIsNone(find_lean_toolchain(elan, os_name="posix", env={}))
            for filename in ("lean", "lake"):
                (bin_dir / filename).write_bytes(b"fake")
            with mock.patch(
                "semantic_guard.formal.runner._probe_lean_version",
                return_value="Lean (version 4.36.0, aarch64-apple-darwin)",
            ):
                tc = find_lean_toolchain(elan, os_name="posix", env={})
                self.assertIsNotNone(tc)
                self.assertEqual((tc.lean.name, tc.lake.name), ("lean", "lake"))

    def test_cached_binary_digest_mismatch_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root = Path(tmp)
            fp = kernel_fingerprint()
            site = cache_destination(fp, cache_root=cache_root)
            site.mkdir(parents=True)
            suffix = ".exe" if os.name == "nt" else ""
            exe = site / f"{EXECUTABLE_BASENAME}{suffix}"
            exe.write_bytes(b"not-matching")
            (site / "sha256").write_text("0" * 64 + "\n", encoding="ascii")

            with self.assertRaises(KernelUnavailableError):
                run_kernel("epistemic_evidence", {"required_min_tier": "observed_tool", "evidence_tiers": []}, cache_root=cache_root)

    def test_cached_symlink_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root = Path(tmp)
            fp = kernel_fingerprint()
            site = cache_destination(fp, cache_root=cache_root)
            site.mkdir(parents=True)
            real = Path(tmp) / "real_bin"
            real.write_bytes(b"bin")
            suffix = ".exe" if os.name == "nt" else ""
            exe = site / f"{EXECUTABLE_BASENAME}{suffix}"
            try:
                exe.symlink_to(real)
            except OSError:
                self.skipTest("Symlink creation requires elevated privileges on this Windows host")
            (site / "sha256").write_text(hashlib.sha256(b"bin").hexdigest() + "\n", encoding="ascii")

            with self.assertRaises(KernelUnavailableError):
                run_kernel("epistemic_evidence", {}, cache_root=cache_root)

    def test_run_kernel_mock_success_and_no_secret_leak_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root = Path(tmp)
            fp = kernel_fingerprint()
            site = cache_destination(fp, cache_root=cache_root)
            site.mkdir(parents=True)
            suffix = ".exe" if os.name == "nt" else ""
            exe = site / f"{EXECUTABLE_BASENAME}{suffix}"
            exe.write_bytes(b"fake-exe")
            (site / "sha256").write_text(hashlib.sha256(b"fake-exe").hexdigest() + "\n", encoding="ascii")

            expected = {"required_min_tier": "observed_tool", "evidence_tiers": ["self_report"], "satisfied": False}
            fake_proc = mock.Mock(returncode=0, stdout=json.dumps(expected).encode("utf-8"), stderr=b"")
            with mock.patch("semantic_guard.formal.runner.subprocess.run", return_value=fake_proc):
                res = run_kernel(
                    "epistemic_evidence",
                    {"required_min_tier": "observed_tool", "evidence_tiers": ["self_report"]},
                    cache_root=cache_root,
                )
            self.assertEqual(res.mode, "native")
            self.assertEqual(res.output, expected)

            secret_doc = "CONFIDENTIAL_DOC_BODY_9999"
            fail_proc = mock.Mock(returncode=2, stdout=b"", stderr=secret_doc.encode("utf-8"))
            with mock.patch("semantic_guard.formal.runner.subprocess.run", return_value=fail_proc):
                with self.assertRaises(KernelExecutionError) as ctx:
                    run_kernel("claim_scope", {"text": secret_doc}, cache_root=cache_root)
            self.assertNotIn(secret_doc, str(ctx.exception))

    def test_unavailable_when_no_toolchain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("semantic_guard.formal.runner.find_lean_toolchain", return_value=None):
                with self.assertRaises(KernelUnavailableError):
                    run_kernel(
                        "claim_scope",
                        {"text": "sample"},
                        force_source=True,
                        cache_root=Path(tmp),
                    )


if __name__ == "__main__":
    unittest.main()

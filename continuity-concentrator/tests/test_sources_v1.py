"""Source acceptance cases: independent byte/line expectations and seeded faults.

All data and mutations remain in TemporaryDirectory; no project fixtures change.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import continuity_concentrator.sources as sources
from continuity_concentrator.records import ContinuityError
from continuity_concentrator.sources import check_evidence, discover_sources, read_excerpt, snapshot_source


def measured_bytes(value: dict) -> int:
    # The oracle deliberately does not call records.canonical_json/json_bytes.
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8"))


def expected_excerpt(path: str, text: str, digest: str, *, start: int, end: int,
                     total: int, freshness: str = "current", current: str | None = None) -> dict:
    result = {"path": path, "start_line": start, "end_line": end, "total_lines": total,
              "text": text, "truncated": end < total, "next_line": end + 1 if end < total else None,
              "expected_sha256": digest, "current_sha256": current or digest,
              "freshness": freshness, "bytes": 0}
    while result["bytes"] != measured_bytes(result):
        result["bytes"] = measured_bytes(result)
    return result


class SourceAdapterV1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write(self, path: str, value: str | bytes) -> Path:
        destination = self.root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(value.encode("utf-8") if isinstance(value, str) else value)
        return destination

    def assert_error(self, code: str, function, *args, **kwargs) -> ContinuityError:
        with self.assertRaises(ContinuityError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_snapshot_preserves_exact_text_hash_and_original_file(self) -> None:
        original = "\ufeff仕様\r\n判断: AではなくB\n根拠\r次行動".encode("utf-8")
        path = self.write("日本語 資料/判断[旧].md", original)
        before = path.stat()
        snapshot = snapshot_source(self.root, "./日本語 資料/判断[旧].md")
        self.assertEqual(snapshot["path"], "日本語 資料/判断[旧].md")
        self.assertEqual(snapshot["text"].encode("utf-8"), original)
        self.assertEqual(snapshot["sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(snapshot["size_bytes"], len(original))
        self.assertRegex(snapshot["observed_at"], r"[+]00:00$")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)

    def test_empty_source_has_known_hash_and_valid_empty_excerpt(self) -> None:
        self.write("empty.txt", b"")
        snapshot = snapshot_source(self.root, "empty.txt")
        self.assertEqual(snapshot["sha256"], "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        result = read_excerpt(self.root, snapshot)
        self.assertEqual(result, expected_excerpt("empty.txt", "", snapshot["sha256"], start=1, end=0, total=0))
        self.assert_error("source_range_invalid", read_excerpt, self.root, snapshot, start_line=2)

    def test_mtime_preserved_content_change_is_changed_and_snapshot_immutable(self) -> None:
        path = self.write("state.md", "採用A\n")
        snapshot = snapshot_source(self.root, "state.md")
        original_snapshot = copy.deepcopy(snapshot)
        before = path.stat()
        path.write_bytes("採用B\n".encode("utf-8"))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        result = check_evidence(self.root, [snapshot])[0]
        self.assertEqual(result["status"], "changed")
        self.assertEqual(result["current_sha256"], hashlib.sha256("採用B\n".encode("utf-8")).hexdigest())
        self.assertEqual(result["expected_sha256"], original_snapshot["sha256"])
        self.assertEqual(snapshot, original_snapshot)

    def test_mtime_change_alone_does_not_stale_content(self) -> None:
        path = self.write("state.md", " unchanged \n")
        snapshot = snapshot_source(self.root, "state.md")
        before = path.stat()
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 20_000_000_000))
        result = check_evidence(self.root, [snapshot])[0]
        self.assertEqual(result["status"], "current")
        self.assertEqual(result["reason"], "content_hash_matches")

    def test_deleted_or_explicitly_moved_path_does_not_erase_saved_text(self) -> None:
        path = self.write("old.md", "理由は残す\n")
        snapshot = snapshot_source(self.root, "old.md")
        path.rename(self.root / "new.md")
        result = check_evidence(self.root, [snapshot])[0]
        self.assertEqual(result["status"], "missing")
        self.assertIsNone(result["current_sha256"])
        self.assertEqual(snapshot["text"], "理由は残す\n")
        moved = snapshot_source(self.root, "new.md")
        self.assertEqual(moved["sha256"], snapshot["sha256"])
        self.assertNotEqual(moved["path"], snapshot["path"])
        self.assert_error("source_missing", read_excerpt, self.root, snapshot)

    def test_empty_evidence_never_becomes_a_current_claim(self) -> None:
        self.assertEqual(check_evidence(self.root, []), [])

    def test_snapshot_rejects_absolute_and_parent_paths(self) -> None:
        self.write("source.txt", "text")
        for path in (str(self.root / "source.txt"), "../source.txt", "part/../source.txt", "", ".", "x\x00y", "bad\ud800"):
            with self.subTest(path=path):
                self.assert_error("invalid_source_path", snapshot_source, self.root, path)

    def test_snapshot_rejects_directories_and_fifo_without_blocking(self) -> None:
        (self.root / "folder").mkdir()
        self.assert_error("source_not_file", snapshot_source, self.root, "folder")
        os.mkfifo(self.root / "fifo")
        self.assert_error("source_not_file", snapshot_source, self.root, "fifo")

    def test_leaf_and_ancestor_symlinks_are_rejected_even_inside_root(self) -> None:
        self.write("real/source.md", "read me")
        (self.root / "leaf.md").symlink_to(self.root / "real/source.md")
        (self.root / "linked").symlink_to(self.root / "real", target_is_directory=True)
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / "external.md"
            external.write_text("outside", encoding="utf-8")
            (self.root / "outside.md").symlink_to(external)
            for path in ("leaf.md", "linked/source.md", "outside.md"):
                with self.subTest(path=path):
                    self.assert_error("source_symlink", snapshot_source, self.root, path)

    def test_invalid_utf8_and_nul_binary_are_not_text_snapshots(self) -> None:
        for path, content, code in (("bad.txt", b"\xff", "source_invalid_utf8"),
                                    ("binary.txt", b"A\x00B", "source_binary")):
            self.write(path, content)
            self.assert_error(code, snapshot_source, self.root, path)

    def test_oversized_source_is_rejected_before_content_read(self) -> None:
        self.write("large.txt", b"x" * (sources.MAX_SOURCE_BYTES + 1))
        with patch.object(sources.os, "read") as reader:
            self.assert_error("source_too_large", snapshot_source, self.root, "large.txt")
        reader.assert_not_called()

    def test_source_that_grows_cannot_make_reader_unbounded(self) -> None:
        self.write("growth.txt", "a")
        sizes = []
        def infinite_growth(_descriptor: int, size: int) -> bytes:
            sizes.append(size)
            return b"x" * size
        with patch.object(sources.os, "read", side_effect=infinite_growth):
            self.assert_error("source_too_large", snapshot_source, self.root, "growth.txt", max_bytes=64)
        self.assertEqual(sum(sizes), 65)

    def test_source_byte_limit_boundary_is_inclusive(self) -> None:
        self.write("boundary.txt", "猫a")
        self.assertEqual(snapshot_source(self.root, "boundary.txt", max_bytes=4)["size_bytes"], 4)
        self.assert_error("source_too_large", snapshot_source, self.root, "boundary.txt", max_bytes=3)
        for value in (False, 0, -1, sources.MAX_SOURCE_BYTES + 1):
            self.assert_error("invalid_request", snapshot_source, self.root, "boundary.txt", max_bytes=value)

    def _race_oracle(self, *, replacement: bool = False) -> None:
        path = self.write("race.txt", "old\n")
        original_read = sources.os.read
        fired = False
        def mutate_after_read(descriptor: int, size: int) -> bytes:
            nonlocal fired
            data = original_read(descriptor, size)
            if data and not fired:
                fired = True
                if replacement:
                    replacement_path = self.write("replacement.txt", "new\n")
                    replacement_path.replace(path)
                else:
                    before = path.stat()
                    path.write_bytes(b"new\n")
                    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            return data
        with patch.object(sources.os, "read", side_effect=mutate_after_read):
            self.assert_error("source_unstable", snapshot_source, self.root, "race.txt")

    def test_mid_read_in_place_change_and_path_replacement_are_unstable(self) -> None:
        self._race_oracle()
        self._race_oracle(replacement=True)

    def test_race_oracle_detects_removing_stat_identity_checks(self) -> None:
        self._race_oracle()
        with patch.object(sources, "_signature", return_value=()):
            with self.assertRaises(AssertionError):
                self._race_oracle()

    def test_changed_to_oversized_or_invalid_utf8_is_unreadable(self) -> None:
        path = self.write("evidence.txt", "old")
        snapshot = snapshot_source(self.root, "evidence.txt")
        for content, reason in ((b"x" * (sources.MAX_SOURCE_BYTES + 1), "source_too_large"),
                                (b"\xff", "source_invalid_utf8")):
            path.write_bytes(content)
            result = check_evidence(self.root, [snapshot])[0]
            self.assertEqual(result["status"], "unreadable")
            self.assertEqual(result["reason"], reason)

    def test_freshness_oracle_detects_digest_comparison_fault(self) -> None:
        path = self.write("state.md", "before\n")
        snapshot = snapshot_source(self.root, "state.md")
        path.write_bytes(b"after!\n")
        self.assertEqual(check_evidence(self.root, [snapshot])[0]["status"], "changed")
        class WrongHash:
            def hexdigest(self):
                return snapshot["sha256"]
        with patch.object(sources.hashlib, "sha256", return_value=WrongHash()):
            with self.assertRaises(AssertionError):
                self.assertEqual(check_evidence(self.root, [snapshot])[0]["status"], "changed")

    def test_excerpt_matches_independent_lines_and_json_byte_count(self) -> None:
        self.write("lines.txt", "猫\r\nsecond\n終")
        snapshot = snapshot_source(self.root, "lines.txt")
        expected = expected_excerpt("lines.txt", "猫\r\nsecond\n", snapshot["sha256"], start=1, end=2, total=3)
        self.assertEqual(read_excerpt(self.root, snapshot, line_count=2), expected)
        result = read_excerpt(self.root, snapshot, start_line=3)
        self.assertEqual(result, expected_excerpt("lines.txt", "終", snapshot["sha256"], start=3, end=3, total=3))

    def test_excerpt_exact_budget_and_one_byte_short_keep_whole_lines(self) -> None:
        self.write("lines.txt", "first\n猫" * 20 + "\nthird\n")
        snapshot = snapshot_source(self.root, "lines.txt")
        lines = snapshot["text"].splitlines(keepends=True)
        expected = expected_excerpt("lines.txt", "".join(lines[:2]), snapshot["sha256"], start=1, end=2, total=len(lines))
        self.assertEqual(read_excerpt(self.root, snapshot, line_count=2, max_bytes=expected["bytes"]), expected)
        smaller = read_excerpt(self.root, snapshot, line_count=2, max_bytes=expected["bytes"] - 1)
        first = expected_excerpt("lines.txt", lines[0], snapshot["sha256"], start=1, end=1, total=len(lines))
        self.assertEqual(smaller, first)
        self.assert_error("budget_insufficient", read_excerpt, self.root, snapshot, max_bytes=first["bytes"] - 1)

    def test_excerpt_pagination_never_skips_or_reencodes_line_remainder(self) -> None:
        original = "一行\r\n二行\n三行\r四行"
        self.write("lines.txt", original)
        snapshot = snapshot_source(self.root, "lines.txt")
        text, next_line = "", 1
        while next_line is not None:
            result = read_excerpt(self.root, snapshot, start_line=next_line, line_count=1)
            self.assertEqual(result["bytes"], measured_bytes(result))
            text += result["text"]
            next_line = result["next_line"]
        self.assertEqual(text, original)

    def test_giant_single_line_returns_no_partial_text_then_all_with_sufficient_budget(self) -> None:
        original = "猫" * 6000
        self.write("long.txt", original)
        snapshot = snapshot_source(self.root, "long.txt")
        error = self.assert_error("budget_insufficient", read_excerpt, self.root, snapshot)
        result = read_excerpt(self.root, snapshot, max_bytes=error.detail["required_bytes"])
        self.assertEqual(result["text"], original)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["bytes"], measured_bytes(result))

    def test_excerpt_stale_requires_explicit_allow_changed_and_preserves_both_hashes(self) -> None:
        path = self.write("state.txt", "old\n")
        snapshot = snapshot_source(self.root, "state.txt")
        path.write_bytes(b"new\n")
        self.assert_error("source_changed", read_excerpt, self.root, snapshot)
        result = read_excerpt(self.root, snapshot, allow_changed=True)
        self.assertEqual(result["freshness"], "changed")
        self.assertEqual(result["text"], "new\n")
        self.assertEqual(result["expected_sha256"], snapshot["sha256"])
        self.assertEqual(result["current_sha256"], hashlib.sha256(b"new\n").hexdigest())

    def test_excerpt_range_and_primitive_validation(self) -> None:
        self.write("one.txt", "line\n")
        snapshot = snapshot_source(self.root, "one.txt")
        self.assert_error("source_range_invalid", read_excerpt, self.root, snapshot, start_line=2)
        for kwargs in ({"start_line": 0}, {"start_line": True}, {"line_count": 501},
                       {"max_bytes": False}, {"max_bytes": 0}, {"allow_changed": 1}):
            self.assert_error("invalid_request", read_excerpt, self.root, snapshot, **kwargs)

    def test_budget_oracle_detects_undercounting_metadata(self) -> None:
        self.write("one.txt", "猫\n")
        snapshot = snapshot_source(self.root, "one.txt")
        result = read_excerpt(self.root, snapshot)
        self.assertEqual(result["bytes"], measured_bytes(result))
        with patch.object(sources, "json_bytes", return_value=1):
            bad = read_excerpt(self.root, snapshot, max_bytes=2)
            with self.assertRaises(AssertionError):
                self.assertEqual(bad["bytes"], measured_bytes(bad))
            self.assertGreater(measured_bytes(bad), 2)

    def test_discovery_is_explicit_sorted_deduplicated_and_reports_exclusions(self) -> None:
        for path in ("docs/z.md", "docs/a.md", "docs/sub/b.md", "docs/sub/omit.txt",
                     "docs/.private/hidden.md", "docs/node_modules/pkg.md", "src/main.py"):
            self.write(path, path)
        result = discover_sources(self.root, ["docs/**/*.md", "docs/a.md"])
        self.assertEqual(result["paths"], ["docs/a.md", "docs/sub/b.md", "docs/z.md"])
        self.assertEqual(result["excluded"], [
            {"path": "docs/.private", "reason": "hidden_path"},
            {"path": "docs/node_modules", "reason": "dependency_build_or_cache_directory"},
        ])
        self.assertNotIn("src/main.py", result["paths"])

    def test_discovery_explicit_exclusions_and_excluded_only_result(self) -> None:
        self.write("docs/a.md", "a")
        self.write("docs/b.md", "b")
        result = discover_sources(self.root, ["docs/*.md"], exclude=["docs/b.md"])
        self.assertEqual(result, {"paths": ["docs/a.md"], "excluded": [
            {"path": "docs/b.md", "reason": "explicit_exclusion"}]})
        result = discover_sources(self.root, ["docs/a.md"], exclude=["docs/a.md"])
        self.assertEqual(result["paths"], [])
        self.assertEqual(result["excluded"][0]["reason"], "explicit_exclusion")

    def test_discovery_no_match_directory_nonfile_and_file_limit(self) -> None:
        self.write("docs/a.md", "a")
        self.write("docs/b.md", "b")
        self.assert_error("source_pattern_no_match", discover_sources, self.root, ["missing/*.md"])
        self.assert_error("source_not_file", discover_sources, self.root, ["docs"])
        self.assert_error("source_file_limit", discover_sources, self.root, ["docs/*.md"], max_files=1)
        os.mkfifo(self.root / "pipe")
        result = discover_sources(self.root, ["*"])
        self.assertIn({"path": "pipe", "reason": "not_file"}, result["excluded"])
        self.assertIn({"path": "docs", "reason": "not_file"}, result["excluded"])

    def test_discovery_exclusion_star_does_not_cross_a_directory_separator(self) -> None:
        self.write("docs/a.md", "a")
        self.write("docs/nested/b.md", "b")
        result = discover_sources(self.root, ["docs/**/*.md"], exclude=["docs/*.md"])
        self.assertEqual(result["paths"], ["docs/nested/b.md"])
        self.assertEqual(result["excluded"], [{"path": "docs/a.md", "reason": "explicit_exclusion"}])

    def test_discovery_refuses_symlinks_and_invalid_patterns(self) -> None:
        with tempfile.TemporaryDirectory() as outside:
            self.write("safe.md", "safe")
            (self.root / "external").symlink_to(outside, target_is_directory=True)
            self.assert_error("source_symlink", discover_sources, self.root, ["external/*.md"])
            self.assert_error("source_symlink", discover_sources, self.root, ["**/*.md"])
        for patterns in ([], "*.md", ["../*.md"], [str(self.root / "*.md")]):
            code = "invalid_request" if not isinstance(patterns, list) or not patterns else "invalid_source_path"
            self.assert_error(code, discover_sources, self.root, patterns)
        self.assert_error("invalid_source_path", discover_sources, self.root, ["**/" * 257 + "*.md"])


if __name__ == "__main__":
    unittest.main()

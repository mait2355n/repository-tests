"""Saved-to-current comparisons over temporary files and independent expectations."""

from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from continuity_concentrator import source_changes, sources
from continuity_concentrator.records import ContinuityError, normalize_record
from continuity_concentrator.source_changes import compare_sources


OBSERVED_AT = "2026-09-07T00:00:00+00:00"


def saved(path: str, text: str) -> dict:
    raw = text.encode("utf-8")
    return {"path": path, "text": text, "sha256": hashlib.sha256(raw).hexdigest(),
            "size_bytes": len(raw), "observed_at": OBSERVED_AT}


def record(number: int, evidence: list[dict], *, label: str = "理解") -> dict:
    result = normalize_record({
        "entity_id": str(uuid.UUID(int=number)), "label": label, "kind": "note",
        "record_surface": {"context": "目的", "current_state": "記録済み",
                           "action": "根拠との差分を読む", "detail_refs": []},
        "evidence": evidence,
    }, "comparison")
    return dict(result, revision=number)


def ref(item: dict) -> str:
    return item["label"] + "・" + item["entity_id"]


class SourceChangesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write(self, path: str, content: str | bytes) -> Path:
        destination = self.root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return destination

    def assert_error(self, code: str, function, *args, **kwargs) -> ContinuityError:
        with self.assertRaises(ContinuityError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_shared_evidence_has_one_source_and_all_owner_indexes(self) -> None:
        self.write("code.py", "return 1\n")
        first = record(1, [saved("code.py", "return 1\n")] * 2, label="理解・戻り値")
        second = record(2, [saved("code.py", "return 1\n")], label="別の理解")
        records = [first, second]
        before = copy.deepcopy(records)
        with patch.object(sources, "snapshot_source", wraps=sources.snapshot_source) as reader:
            result = compare_sources(self.root, records)
        reader.assert_called_once_with(self.root.resolve(), "code.py")
        self.assertEqual(records, before)
        self.assertEqual(result["missing_paths"], [])
        self.assertEqual(len(result["sources"]), 1)
        source = result["sources"][0]
        self.assertEqual(source["source_id"], "e1")
        self.assertEqual(source["owners"], sorted([
            {"ref": ref(first), "evidence_index": 0},
            {"ref": ref(first), "evidence_index": 1},
            {"ref": ref(second), "evidence_index": 0},
        ], key=lambda owner: (owner["ref"], owner["evidence_index"])))
        self.assertEqual(source["status"], "current")
        self.assertEqual(source["reason"], "content_hash_matches")
        self.assertEqual(source["expected_sha256"], hashlib.sha256(b"return 1\n").hexdigest())
        self.assertEqual(source["current_sha256"], source["expected_sha256"])
        self.assertIsNone(source["diff"])
        self.assertTrue(source["checked_at"])
        self.assertEqual(result["records"], [
            {"ref": ref(item), "revision": item["revision"], "label": item["label"],
             "source_ids": ["e1"], "unobserved_evidence_count": 0} for item in records
        ])

    def test_saved_versions_and_equal_content_at_distinct_paths_stay_separate(self) -> None:
        self.write("a.py", "now\n")
        self.write("z.py", "old\n")
        first = record(1, [saved("z.py", "old\n"), saved("a.py", "old\n")])
        second = record(2, [saved("a.py", "now\n")])
        with patch.object(sources, "snapshot_source", wraps=sources.snapshot_source) as reader:
            result = compare_sources(self.root, [second, first])
        self.assertEqual([call.args[1] for call in reader.call_args_list], ["a.py", "z.py"])
        expected_keys = sorted([
            ("a.py", hashlib.sha256(b"old\n").hexdigest()),
            ("a.py", hashlib.sha256(b"now\n").hexdigest()),
            ("z.py", hashlib.sha256(b"old\n").hexdigest()),
        ])
        self.assertEqual([(item["path"], item["expected_sha256"]) for item in result["sources"]], expected_keys)
        self.assertEqual([item["source_id"] for item in result["sources"]], ["e1", "e2", "e3"])
        observations = {item["checked_at"] for item in result["sources"] if item["path"] == "a.py"}
        self.assertEqual(len(observations), 1)
        states = {(item["path"], item["expected_sha256"]): item["status"] for item in result["sources"]}
        self.assertEqual(states[("a.py", saved("a.py", "old\n")["sha256"])], "changed")
        self.assertEqual(states[("a.py", saved("a.py", "now\n")["sha256"])], "current")
        self.assertEqual(states[("z.py", saved("z.py", "old\n")["sha256"])], "current")
        again = compare_sources(self.root, [first, second])
        for source, repeated in zip(result["sources"], again["sources"]):
            self.assertEqual({k: v for k, v in source.items() if k != "checked_at"},
                             {k: v for k, v in repeated.items() if k != "checked_at"})

    def test_comment_and_behavior_changes_are_both_bytes_changed_with_complete_diff(self) -> None:
        baseline = "# old comment\ndef value():\n    return 1\n"
        variants = ["# clearer comment\ndef value():\n    return 1\n",
                    "# old comment\ndef value():\n    return 2\n"]
        for current in variants:
            with self.subTest(current=current):
                path = self.write("code.py", current)
                before = path.stat()
                item = compare_sources(self.root, [record(1, [saved("code.py", baseline)])])["sources"][0]
                self.assertEqual(item["status"], "changed")
                self.assertEqual(item["reason"], "content_hash_differs")
                self.assertEqual(item["current_sha256"], hashlib.sha256(current.encode()).hexdigest())
                self.assertEqual(item["diff"]["format"], "unified")
                self.assertIn("--- saved/code.py\n+++ current/code.py\n@@ -1,3 +1,3 @@\n", item["diff"]["text"])
                removed = "-# old comment\n" if current == variants[0] else "-    return 1\n"
                added = "+# clearer comment\n" if current == variants[0] else "+    return 2\n"
                self.assertIn(removed, item["diff"]["text"])
                self.assertIn(added, item["diff"]["text"])
                self.assertEqual(path.read_bytes(), current.encode())
                self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)

    def test_paths_filter_does_not_read_unregistered_files_and_counts_omissions(self) -> None:
        for path in ("a.py", "b.py", "unregistered.py"):
            self.write(path, "value\n")
        item = record(1, [saved("a.py", "value\n"), saved("b.py", "value\n"), saved("b.py", "value\n")])
        with patch.object(sources, "snapshot_source", wraps=sources.snapshot_source) as reader:
            result = compare_sources(self.root, [item], paths=["./a.py", "a.py", "unregistered.py", "absent.py"])
        self.assertEqual([call.args[1] for call in reader.call_args_list], ["a.py"])
        self.assertEqual(result["missing_paths"], ["absent.py", "unregistered.py"])
        self.assertEqual(result["records"][0]["unobserved_evidence_count"], 2)
        self.assertEqual(result["records"][0]["source_ids"], ["e1"])
        with patch.object(sources, "snapshot_source") as reader:
            none = compare_sources(self.root, [item], paths=[])
        reader.assert_not_called()
        self.assertEqual(none["sources"], [])
        self.assertEqual(none["records"][0]["source_ids"], [])
        self.assertEqual(none["records"][0]["unobserved_evidence_count"], 3)
        self.assertEqual(compare_sources(self.root, [], paths=["a.py"]),
                         {"records": [], "sources": [], "missing_paths": ["a.py"]})
        self.assertEqual(compare_sources(self.root, [record(1, [])])["records"][0]["unobserved_evidence_count"], 0)

    def test_deleted_nontext_oversized_and_symlink_sources_do_not_hide_other_observations(self) -> None:
        self.write("good.py", "same\n")
        self.write("changed.py", "new\n")
        self.write("deleted.py", "same\n").unlink()
        self.write("invalid.py", b"\xff")
        self.write("binary.py", b"a\x00b")
        self.write("huge.py", b"x" * (sources.MAX_SOURCE_BYTES + 1))
        (self.root / "directory.py").mkdir()
        (self.root / "link.py").symlink_to(self.root / "good.py")
        (self.root / "linked").symlink_to(self.root, target_is_directory=True)
        reasons = {"deleted.py": "source_missing", "invalid.py": "source_invalid_utf8",
                   "binary.py": "source_binary", "huge.py": "source_too_large",
                   "directory.py": "source_not_file", "link.py": "source_symlink",
                   "linked/good.py": "source_symlink"}
        evidence = [saved(path, "same\n") for path in [*reasons, "good.py", "changed.py"]]
        result = compare_sources(self.root, [record(1, evidence)])
        by_path = {item["path"]: item for item in result["sources"]}
        for path, reason in reasons.items():
            with self.subTest(path=path):
                self.assertEqual(by_path[path]["reason"], reason)
                self.assertEqual(by_path[path]["status"], "missing" if path == "deleted.py" else "unreadable")
                self.assertIsNone(by_path[path]["current_sha256"])
                self.assertIsNone(by_path[path]["diff"])
        self.assertEqual(by_path["good.py"]["status"], "current")
        self.assertEqual(by_path["changed.py"]["status"], "changed")

    def test_source_race_remains_unreadable_and_other_path_is_observed(self) -> None:
        racing = self.write("a.py", "old\n")
        self.write("z.py", "same\n")
        original_read = sources.os.read
        changed = False

        def mutate_once(descriptor: int, count: int) -> bytes:
            nonlocal changed
            content = original_read(descriptor, count)
            if content and not changed:
                changed = True
                racing.write_bytes(b"new\n")
            return content

        with patch.object(sources.os, "read", side_effect=mutate_once):
            result = compare_sources(self.root, [record(1, [saved("a.py", "old\n"), saved("z.py", "same\n")])])
        self.assertEqual([item["status"] for item in result["sources"]], ["unreadable", "current"])
        self.assertEqual(result["sources"][0]["reason"], "source_unstable")

    def _newline_oracle(self, before: str, after: str, expected_hunk: str) -> None:
        self.write("line.txt", after)
        source = compare_sources(self.root, [record(1, [saved("line.txt", before)])])["sources"][0]
        self.assertEqual(source["status"], "changed")
        self.assertEqual(source["diff"]["text"], "--- saved/line.txt\n+++ current/line.txt\n" + expected_hunk)

    def test_empty_crlf_cr_and_unterminated_line_differences_are_not_lost(self) -> None:
        no_newline = "\\ No newline at end of file\n"
        cases = [
            ("", "\n", "@@ -0,0 +1 @@\n+\n"),
            ("\n", "", "@@ -1 +0,0 @@\n-\n"),
            ("line", "line\n", "@@ -1 +1 @@\n-line\n" + no_newline + "+line\n"),
            ("line\n", "line", "@@ -1 +1 @@\n-line\n+line\n" + no_newline),
            ("line\r\n", "line\n", "@@ -1 +1 @@\n-line\r\n+line\n"),
            ("a\rb", "a\rc", "@@ -1 +1 @@\n-a\rb\n" + no_newline + "+a\rc\n" + no_newline),
            ("", "end", "@@ -0,0 +1 @@\n+end\n" + no_newline),
        ]
        for before, after, expected in cases:
            with self.subTest(before=before, after=after):
                self._newline_oracle(before, after, expected)
        self.write("line.txt", "")
        unchanged = compare_sources(self.root, [record(1, [saved("line.txt", "")])])["sources"][0]
        self.assertEqual(unchanged["status"], "current")
        self.assertIsNone(unchanged["diff"])

    def test_newline_oracle_rejects_line_ending_normalization_fault(self) -> None:
        expected = "@@ -1 +1 @@\n-line\n\\ No newline at end of file\n+line\n"
        self._newline_oracle("line", "line\n", expected)
        with patch.object(source_changes, "_lf_lines", side_effect=lambda text: text.splitlines()):
            with self.assertRaises(AssertionError):
                self._newline_oracle("line", "line\n", expected)

    def test_context_zero_and_ten_preserve_separate_complete_changes(self) -> None:
        before = "".join(f"line {index}\n" for index in range(30))
        after = before.replace("line 2\n", "changed 2\n").replace("line 27\n", "changed 27\n")
        self.write("long.txt", after)
        item = record(1, [saved("long.txt", before)])
        short = compare_sources(self.root, [item], context_lines=0)["sources"][0]["diff"]["text"]
        self.assertEqual(short, "--- saved/long.txt\n+++ current/long.txt\n"
                         "@@ -3 +3 @@\n-line 2\n+changed 2\n"
                         "@@ -28 +28 @@\n-line 27\n+changed 27\n")
        broad = compare_sources(self.root, [item], context_lines=10)["sources"][0]["diff"]["text"]
        for line in (" line 0\n", "+changed 2\n", "+changed 27\n", " line 29\n"):
            self.assertIn(line, broad)

    def test_two_hundred_distinct_sources_allowed_and_more_rejected_before_any_read(self) -> None:
        evidence = []
        for index in range(201):
            path = f"{index:03d}.txt"
            self.write(path, "same\n")
            evidence.append(saved(path, "same\n"))
        records = [record(1, evidence[:100]), record(2, evidence[100:200]), record(3, evidence[200:])]
        with patch.object(sources, "snapshot_source") as reader:
            error = self.assert_error("source_comparison_limit", compare_sources, self.root, records)
        reader.assert_not_called()
        self.assertEqual(error.detail["max_sources"], 200)
        result = compare_sources(self.root, records[:2])
        self.assertEqual(len(result["sources"]), 200)
        self.assertEqual(result["sources"][-1]["source_id"], "e200")
        restricted = compare_sources(self.root, records, paths=["200.txt"])
        self.assertEqual(len(restricted["sources"]), 1)

    def test_bad_context_paths_root_and_records_are_structured_errors(self) -> None:
        for context in (True, False, -1, 11, 1.5, "3", None):
            with self.subTest(context=context):
                self.assert_error("invalid_request", compare_sources, self.root, [], context_lines=context)
        for paths in ("file.py", {"file.py"}, 1, False):
            self.assert_error("invalid_request", compare_sources, self.root, [], paths=paths)
        for path in ("../file.py", "/tmp/file.py", "file\\name", "", "a\x00b", 1, None, "\ud800"):
            self.assert_error("invalid_source_path", compare_sources, self.root, [], paths=[path])
        self.assert_error("invalid_request", compare_sources, self.root, None)
        self.assert_error("source_root_invalid", compare_sources, self.root / "absent", [])

    def test_corrupt_saved_bytes_hash_size_or_text_are_rejected_before_observation(self) -> None:
        self.write("file.py", "valid\n")
        original = record(1, [saved("file.py", "valid\n")])
        corruptions = [("text", "wrong\n"), ("sha256", "0" * 64), ("size_bytes", 0), ("text", "\ud800")]
        for field, value in corruptions:
            with self.subTest(field=field, value=value):
                corrupted = copy.deepcopy(original)
                corrupted["evidence"][0][field] = value
                with patch.object(sources, "snapshot_source") as reader:
                    self.assert_error("record_invalid", compare_sources, self.root, [corrupted])
                    self.assert_error("record_invalid", compare_sources, self.root, [corrupted], paths=[])
                reader.assert_not_called()


if __name__ == "__main__":
    unittest.main()

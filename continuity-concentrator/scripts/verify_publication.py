"""Check source publication contents; never scan a user's continuity store.

This is a bounded path/token-pattern and local Markdown-link check, not a
general secret detector or semantic correctness certification. It expects the
source tree, not the wheel's relocated _assets layout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

import yaml

DIRECTORIES = ("src", "tests", "tools", "docs", "examples", "scripts", "skills", "plugins", ".github")
TOP_FILES = ("README.md", "CONTRIBUTING.md", "pyproject.toml", "uv.lock", ".gitignore")
SECTIONS = {"役割", "構成", "入出力", "守る条件", "依存・関連", "変更時の確認", "未確認"}
PATTERNS = {
    "personal_absolute_path": re.compile(r"/(?:Users|home)/[^/\s\"']+/"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})\b"),
}


def check(root: Path) -> dict:
    root = root.resolve()
    candidates = [root / name for name in TOP_FILES]
    for name in DIRECTORIES:
        candidates.extend(path for path in (root / name).rglob("*")
                          if (path.is_file() or path.is_symlink()) and "__pycache__" not in path.parts)
    errors, files, links, ids = [], {}, 0, set()
    for path in sorted(set(candidates)):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            errors.append({"path": relative, "code": "symlink"})
            continue
        if not path.is_file():
            errors.append({"path": relative, "code": "required_file_missing"})
            continue
        if path.suffix in {".pyc", ".sqlite", ".sqlite3", ".db"} or path.name.startswith(".env"):
            errors.append({"path": relative, "code": "runtime_or_secret_file"})
            continue
        raw = path.read_bytes()
        files[relative] = hashlib.sha256(raw).hexdigest()
        try:
            text = raw.decode("utf-8")
        except UnicodeError:
            errors.append({"path": relative, "code": "unexpected_non_utf8"})
            continue
        for code, pattern in PATTERNS.items():
            if pattern.search(text):
                errors.append({"path": relative, "code": code})
        if path.suffix != ".md":
            continue
        # Inline Markdown links in these documents use ordinary paths; code
        # fences may contain examples and are not treated as navigation links.
        prose = re.sub(r"(?ms)^```.*?^```[^\n]*$", "", text)
        for target in re.findall(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", prose):
            target = target.strip().strip("<>")
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            destination = (path.parent / unquote(parsed.path)).resolve()
            links += 1
            if not destination.is_relative_to(root) or not destination.exists():
                errors.append({"path": relative, "code": "broken_local_link", "target": target})
        if not path.name.endswith(".py.cc.md"):
            continue
        try:
            metadata = yaml.safe_load(text.split("---", 2)[1])
            source = path.with_name(path.name[:-6])
            if metadata["source"] != source.name or metadata["source_sha256"] != hashlib.sha256(source.read_bytes()).hexdigest():
                errors.append({"path": relative, "code": "companion_source_changed"})
            if metadata["entity_id"] in ids:
                errors.append({"path": relative, "code": "duplicate_companion_identity"})
            ids.add(metadata["entity_id"])
            if not SECTIONS.issubset(set(re.findall(r"^## (.+)$", text, re.MULTILINE))):
                errors.append({"path": relative, "code": "companion_sections_missing"})
        except (KeyError, IndexError, TypeError, ValueError, OSError, yaml.YAMLError):
            errors.append({"path": relative, "code": "invalid_companion"})
    modules = list((root / "src/continuity_concentrator").glob("*.py"))
    for module in modules:
        if not module.with_name(module.name + ".cc.md").is_file():
            errors.append({"path": module.relative_to(root).as_posix(), "code": "companion_missing"})
    return {"ok": not errors, "file_count": len(files), "companion_count": len(ids),
            "local_links_checked": links, "errors": errors, "files": files}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    result = check(args.root)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

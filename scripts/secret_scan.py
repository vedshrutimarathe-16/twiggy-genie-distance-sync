"""Lightweight secret-pattern scanner for workspace hygiene before pushing."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".venv", ".git", "data", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
SKIP_FILES = {"secret_scan.py"}

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenRouter key", re.compile(r"sk-or-v1-[A-Za-z0-9_-]{16,}")),
    ("OpenAI-style key", re.compile(r"sk-[A-Za-z0-9]{24,}")),
    ("GitHub classic PAT", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    ("GitHub fine-grained PAT", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Private Key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)


def main() -> int:
    hits: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES or path.name == ".env":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for label, pat in PATTERNS:
            if pat.search(text):
                hits.append(f"{label} found in {path.relative_to(ROOT)}")

    if hits:
        print("SECRET SCAN FAILED:")
        for h in hits:
            print(f"  - {h}")
        return 1
    print("Secret scan clean: 0 matches.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

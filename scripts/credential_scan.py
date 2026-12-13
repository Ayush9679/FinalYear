"""Scan source and documentation for common credential formats without printing matches."""

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "data",
}
SKIP_NAMES = {".env", ".env.local", ".env.production"}
PATTERNS = {
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "generic_secret_assignment": re.compile(
        r"(?i)\b(?:api[_-]?key|secret|password|token)\s*[:=]\s*['\"][A-Za-z0-9_./+=-]{24,}['\"]"
    ),
}


def main() -> int:
    hits: list[tuple[str, str]] = []
    for directory, subdirs, filenames in os.walk(ROOT):
        subdirs[:] = [
            name for name in subdirs if name not in SKIP_DIRS and not name.startswith(".env.")
        ]
        for filename in filenames:
            path = Path(directory) / filename
            if path.name in SKIP_NAMES or path.suffix.lower() not in {
                ".py",
                ".md",
                ".yml",
                ".yaml",
                ".txt",
                ".toml",
                ".ini",
                ".json",
            }:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for name, pattern in PATTERNS.items():
                if pattern.search(content):
                    hits.append((path.relative_to(ROOT).as_posix(), name))
    if hits:
        for filename, kind in sorted(set(hits)):
            print(f"potential_{kind}: {filename}")
        return 1
    print("No common credential patterns found in scanned source/docs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

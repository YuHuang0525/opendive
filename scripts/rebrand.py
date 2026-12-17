#!/usr/bin/env python3
"""Give this fork its own name and its own places on the Mac.

Sayfall is a fork of Freefall. What people see, and everything two installed apps
would otherwise share (app ID, settings, Keychain entries, ports), says Sayfall.
Code names stay Freefall's (the `freefall` package and command, FreefallCore,
FREEFALL_* variables), so its fixes still merge.

Safe to run again: a second run changes nothing. To take in Freefall's changes:

    git fetch upstream
    git switch -c upstream-renamed upstream/main
    git show main-sayfall:scripts/rebrand.py | python3 -
    git commit -am "Freefall, renamed"
    git switch main-sayfall && git merge upstream-renamed
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

SUFFIXES = {".swift", ".py", ".sh", ".plist", ".entitlements", ".md", ".toml", ".yml", ".json", ".example", ""}
# The license and the credit keep the original name; fixtures are recorded data;
# the README is this fork's own.
SKIP = ("LICENSE", "README.md", "tests/fixtures/", "benchmarks/", "scripts/rebrand.py", "scripts/ci/requirements")
RULES = [
    (r"(?<![A-Za-z_])Freefall(?![A-Za-z_])(?! contributors)", "Sayfall"),
    (r"ai\.freefall\.app(?![-\w])", "app.sayfall.mac"),
    (r"ai\.freefall\b", "app.sayfall"),
    (r"(?<=[/\"'(])\.freefall\b", ".sayfall"),
    (r"\.config/freefall\b", ".config/sayfall"),
    (r'("\.config" / )"freefall"', r'\1"sayfall"'),
    (r"\bfreefall-signing\b", "sayfall-signing"),
    # Freefall's ports, so both brains can run.
    (r"\b8765\b", "8785"),
    (r"\b8766\b", "8786"),
]
# One lock for both apps on purpose: two agents must never use the mouse at once.
SHARED_LOCK = re.compile(r"acting\.lock|lock_path|FILE_NAME")
RENAMES = {
    "app/Resources/Freefall-Info.plist": "app/Resources/Sayfall-Info.plist",
    "app/Resources/Freefall.entitlements": "app/Resources/Sayfall.entitlements",
}


def rebrand(text: str) -> str:
    out = []
    for line in text.splitlines(keepends=True):
        for pattern, new in RULES:
            if ".freefall" in pattern.replace("\\", "") and SHARED_LOCK.search(line):
                continue
            line = re.sub(pattern, new, line)
        out.append(line)
    return "".join(out)


def main() -> None:
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    for old, new in RENAMES.items():
        if (root / old).exists():
            subprocess.run(["git", "-C", str(root), "mv", old, new], check=True)
    listed = ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    changed = 0
    for name in subprocess.check_output(listed, text=True).split("\0"):
        path = root / name
        if not name or name.startswith(SKIP) or path.suffix not in SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        new = rebrand(text)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed += 1
    print(f"{changed} file(s) renamed")


if __name__ == "__main__":
    main()

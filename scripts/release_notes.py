"""Write GitHub Release notes from the changelog in a release commit message.

Usage: release_notes.py OUTPUT [REVISION]
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

_HEADING = re.compile(r"(Added|Changed|Deprecated|Removed|Fixed|Security):")


def build_release_notes(message: str) -> str:
    """Return Markdown for the changelog sections, or '' when there are none."""
    sections: list[tuple[str, list[str]]] = []
    for line in message.splitlines():
        heading = _HEADING.fullmatch(line.strip())
        if heading:
            sections.append((heading.group(1), []))
        elif not sections:
            continue
        elif line.startswith("- "):
            sections[-1][1].append(line.rstrip())
        elif line.startswith("  ") and line.strip() and sections[-1][1]:
            # Releases render single newlines as breaks, so join wrapped lines.
            sections[-1][1][-1] += f" {line.strip()}"
    return "\n\n".join(
        f"### {title}\n\n" + "\n".join(items) for title, items in sections if items
    )


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2):
        print(__doc__, file=sys.stderr)
        return 2
    revision = argv[1] if len(argv) == 2 else "HEAD"
    # ^{commit} resolves an annotated tag to the commit it points to.
    message = subprocess.run(
        ["git", "log", "-1", "--format=%B", f"{revision}^{{commit}}"],
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout
    notes = build_release_notes(message)
    if not notes:
        print(f"No changelog found in the commit message of {revision}.")
    Path(argv[0]).write_text(f"{notes}\n" if notes else "", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

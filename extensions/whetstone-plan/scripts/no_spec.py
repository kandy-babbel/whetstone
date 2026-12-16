#!/usr/bin/env python3
"""The no-spec spec.md: what the no-spec pick leaves in its spec folder, so that a later scope of the issue
sees it was judged.

It says no spec is needed and carries the question the pick rests on and the reason, as the premise report records
them. This module is the one writer of it. It tells it apart from a spec by its first line after any leading front
matter block, which a person or another tool may have added.

Usage: no_spec.py write <spec folder> <premise report>. Writes the folder's spec.md and nothing else. It replaces only
a spec.md that holds the lines this module writes and no others: the person may have written one, or added to a no-spec
one, while the run waited for their pick. At any other it exits 1 and leaves it. A reason they reworded in its place
gives way to the new pick's. Exits 2 when it could not write.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import premise_report  # noqa: E402

TITLE = "# No spec needed"
FOUND = "The premise found that this issue needs no spec."


def text(report: str) -> str:
    """The no-spec spec.md of the premise report `report`."""
    return (f"{TITLE}\n\n{FOUND}\n\n"
            f"{premise_report.RESTS_ON}: {premise_report.rested_on(report)}\n"
            f"{premise_report.REASON}: {premise_report.reason(report)}\n")


def is_no_spec(spec: str) -> bool:
    """Whether `spec`, a spec.md, is a no-spec spec.md."""
    lines = spec.splitlines()
    # A front matter block opens on the first line and closes at the next `---` line.
    if lines[:1] == ["---"] and "---" in lines[1:]:
        lines = lines[lines.index("---", 1) + 1:]
    return lines[:1] == [TITLE]


def _as_written(spec: str) -> bool:
    """Whether `spec` is a no-spec spec.md with no line but those `text` writes."""
    questions = "|".join(map(re.escape, premise_report.QUESTIONS))
    return re.fullmatch(rf"{re.escape(TITLE)}\n\n{re.escape(FOUND)}\n\n{premise_report.RESTS_ON}: (?:{questions})\n"
                        rf"{premise_report.REASON}: [^\n]*\n", spec) is not None


def in_the_way(target: Path) -> str | None:
    """Why `target`, the folder's spec.md, is not written over, or None: nothing is there, or only what this module
    wrote."""
    move = "move it out of the folder, and this step writes the no-spec one"
    if target.is_symlink() or (target.exists() and not target.is_file()):
        return f"`{target}` is not a regular file, so it is not written. Next step: {move}."
    if not target.exists():
        return None
    first = ""
    try:
        spec = target.read_text(encoding="utf-8")
        if _as_written(spec):
            return None
        if is_no_spec(spec):
            first = f"take the no-spec text out, from `{TITLE}` to the `{premise_report.REASON}:` line, "
    except UnicodeDecodeError:
        first = "save it as UTF-8, "
    except PermissionError:
        first = "make it readable, "
    return (f"`{target}` holds more than this step writes, or something else, so it is kept as it is. Next step: to go "
            f"on from it as the spec, {first}leave this run and rescope the folder; or {move}.")


def write(folder: Path, spec: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "spec.md").write_text(spec)


def main() -> None:
    if len(sys.argv) != 4 or sys.argv[1] != "write":
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    folder = Path(sys.argv[2])
    try:
        spec = text(Path(sys.argv[3]).read_text())
    except (OSError, ValueError) as exc:
        print(f"The no-spec spec.md could not be read from the premise report: {type(exc).__name__}: {exc}\nNext "
              f"step: run `premise_report.py check <premise report> '{premise_report.NO_SPEC}'` and do as it says.",
              file=sys.stderr)
        sys.exit(2)
    try:
        kept = in_the_way(folder / "spec.md")
        if kept:
            print(kept, file=sys.stderr)
            sys.exit(1)
        write(folder, spec)
    except OSError as exc:
        print(f"The no-spec spec.md could not be written to {exc.filename or folder}: {type(exc).__name__}: "
              f"{exc.strerror or exc}\nNext step: make that path writable or clear what is in its way.",
              file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Find the critique report this run wrote.

    critique_report.py mark <design folder> <baseline>   # before the critique step: record the reports already on disk
    critique_report.py find <design folder> <baseline>   # after it: print {"path": ...} for the one report that is new

A re-scoped feature's design folder keeps earlier runs' reports, and report names are not guaranteed to sort by
run, so the newest name is not evidence of this run's report. The baseline is a file in the run's own
folder under `.specify/workflows/runs/`: anywhere else under `.specify/` it would be a stray file that
stops the next Whetstone review, where the review is installed too.

Prints one problem, naming its next step, and exits 1 when there is one; exits 2 when it cannot run.
"""
import fnmatch
import json
import os
import sys
from pathlib import Path

USAGE = "Usage: critique_report.py mark|find <design folder> <baseline>"


def _reports(feature):
    """The critiques folder and the reports in it. A folder that cannot be listed raises, rather than reading as
    holding none."""
    folder = feature / "critiques"
    if not folder.is_dir():
        return folder, set()
    with os.scandir(folder) as entries:
        return folder, {str(folder / e.name) for e in entries if fnmatch.fnmatchcase(e.name, "critique-*.md")}


def mark(feature, baseline):
    _, existing = _reports(feature)
    baseline.write_text(json.dumps(sorted(existing)))


def find(feature, baseline):
    if not baseline.is_file():
        sys.exit(f"no {baseline}: the mark step did not run before critique. Next step: rescope the feature, "
                 "which marks the reports and runs critique again.")
    folder, now = _reports(feature)
    before = json.loads(baseline.read_text())
    if not isinstance(before, list):
        raise ValueError(f"{baseline} holds no JSON list")
    new = sorted(now - set(before))
    if not new:
        sys.exit(f"critique wrote no report under {folder}. Next step: rescope the feature, which runs critique "
                 "again.")
    if len(new) > 1:
        sys.exit(f"critique wrote {len(new)} reports under {folder}: {', '.join(new)}. Next step: keep the one "
                 "this run's critique wrote, move the others out of the folder, then resume the run.")
    print(json.dumps({"path": new[0]}))


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in ("mark", "find"):
        print(f"{USAGE}. Next step: run it as the whetstone-plan workflow does.", file=sys.stderr)
        sys.exit(2)
    try:
        {"mark": mark, "find": find}[sys.argv[1]](Path(sys.argv[2]), Path(sys.argv[3]))
    except (OSError, ValueError) as exc:
        print(f"The critique report step could not run: {type(exc).__name__}: {exc}. Next step: fix what it names, "
              "then resume the run.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

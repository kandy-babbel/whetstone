#!/usr/bin/env python3
"""Checks that a design folder's research.md carries a labelled root cause section.

The trace of a defect is the planner's analysis, so it belongs to the design tier: research.md, not the intent's
spec.md. The section opens with an observed line that says something, or with the one sentence that says the issue
reports no defect. Their words are premise_report.py's. Given a premise report that says the issue reports wrong
behaviour, that sentence is refused. Whether the trace is right is not graded: that is for the person, who reads the
design, and for review.

Usage: rootcause.py check <design folder> [<premise report>]. Prints one problem per line and exits 1 when there are
any, 2 when the check cannot run. A Design mode run has no premise report and names none.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import premise_report  # noqa: E402

HEADING, OBSERVED, NOT_A_DEFECT, HYPOTHESIS = premise_report.ROOT_CAUSE


def problems(research: str, report: str | None) -> list[str]:
    defect = report is not None and premise_report.reports_wrong_behaviour(report)
    try:
        under = premise_report.section(research, HEADING)
    except premise_report.Repeated as exc:
        return [str(exc)]
    if under is None:
        return [f"it has no `{HEADING}` section. Next step: open research.md with it, as the plan template's "
                "research.md format gives it."]
    opening = next((line.strip() for line in under if line.strip()), "")
    if opening == NOT_A_DEFECT:
        if defect:
            return [f"`{HEADING}` says `{NOT_A_DEFECT}` and the premise report says "
                    f"`{premise_report.WRONG}: {premise_report.YES}`. "
                    f"Next step: trace the behaviour to its cause and open the section with `{OBSERVED}`."]
        return []
    if not (opening.startswith(OBSERVED) and premise_report.filled(opening[len(OBSERVED):].strip())):
        return [f"`{HEADING}` does not open with an `{OBSERVED}` line that says something. Next step: open it with "
                f"`{OBSERVED}` and what was seen, or with `{HYPOTHESIS}`; for an issue that reports no defect, with "
                f"`{NOT_A_DEFECT}`."]
    return []


def main() -> None:
    try:
        if len(sys.argv) not in (3, 4) or sys.argv[1] != "check":
            raise ValueError(__doc__)
        research = Path(sys.argv[2]) / "research.md"
        found = problems(research.read_text(), Path(sys.argv[3]).read_text() if len(sys.argv) == 4 else None)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"The root cause check could not run: {type(exc).__name__}: {exc}. Next step: fix what it names, then "
              "run it again.", file=sys.stderr)
        sys.exit(2)
    for problem in found:
        print(f"{research}: {problem}", file=sys.stderr)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()

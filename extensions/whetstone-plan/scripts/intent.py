#!/usr/bin/env python3
"""The intent tier during an Intent mode run: what Whetstone's own steps write, and the checks after each step the
person edits it in.

    intent.py where                               JSON the agents' prompts read: where the code and the ADRs are
    intent.py idea <intent folder> <inputs.json>  write idea.md, the issue's text, when the folder has none
    intent.py form <intent folder>                spec.md has the intent template's sections, and every scenario
                                                  and criterion its own id
    intent.py check <intent folder>               as form, and no open clarification marker remains
    intent.py draft <file>                        keep the specify agent's draft, given in $ANSWER, in <file>
    intent.py adrs <intent folder> <file>         keep the ADR check's answer, given in $ANSWER, in <file>

Run from the project root. The intent folder is `specs/intent/<feature>`. Every agent may read the intent tier and
none may write it, so the agents answer on standard output, and `draft` and `adrs` keep what they answer in the run's
own folder for the gate that shows it. `$TRUNCATED` is `true` when Spec Kit cut the answer at its capture limit.
An answer that is empty, cut, or not in the form asked is kept all the same, opening with what is wrong with it: a
resume does not ask the agent again, and the person reads it at the gate and decides.

Every problem is one line naming its next step. Exits 1 when there are any, 2 when the step cannot run.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import no_spec  # noqa: E402
import plan_config  # noqa: E402

MOUNT = Path("repo")
SPEC, IDEA = "spec.md", "idea.md"
# The intent template's sections, and the id each list item there carries.
SCENARIOS, CRITERIA, NON_GOALS = "## Acceptance scenarios", "## Success criteria", "## Non-goals"
SECTIONS = (SCENARIOS, CRITERIA, NON_GOALS)
KINDS = {SCENARIOS: "AS", CRITERIA: "SC"}
TEMPLATE = ".specify/scripts/bash/resolve-template.sh intent-spec-template"
# What the template asks to be replaced; a line still holding one was never written.
PLACEHOLDERS = ("[initial state]", "[action]", "[observable outcome]", "[Measurable outcome", "[What is out of scope",
                "[FEATURE NAME]", "[###-feature-name]", "[ISSUE]", "[DATE]")
MARKER, OPEN_MARKERS = "NEEDS CLARIFICATION", "Open clarification markers remain"
NONE_MISSING = "No decision lacks an ADR."
_ITEM = re.compile(r"- \*\*(?P<id>[A-Z]{2}-[0-9]{3})\*\*: \S")
_ID = re.compile(r"\b(?:AS|SC)-[0-9]{3}\b")


class Stop(Exception):
    """Lines to print, each naming its next step, and the exit status: 1 a problem found, 2 it cannot run."""

    def __init__(self, code: int, *lines: str):
        super().__init__("\n".join(lines))
        self.code, self.lines = code, lines


def _uncommented(text: str) -> list[str]:
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL).splitlines()


def _sections(lines: list[str]) -> dict[str, list[list[str]]]:
    """The lines under each `## ` heading, one list per time the heading is there."""
    found: dict[str, list[list[str]]] = {}
    into: list[str] = []
    for line in lines:
        if line.startswith("## "):
            into = []
            found.setdefault(line.strip(), []).append(into)
        elif line.startswith("# "):
            into = []
        else:
            into.append(line)
    return found


def ids(spec: str) -> list[str]:
    """Every scenario and criterion id the spec gives, in order."""
    return [m["id"] for line in _uncommented(spec) for m in [_ITEM.match(line)] if m]


def form_problems(spec: str, where: str) -> list[str]:
    """What keeps `spec` from being an intent spec.md as the template gives it; `where` names the file."""
    if no_spec.is_no_spec(spec):
        return [f"`{where}` says no spec is needed. Next step: write the intent over it, from the draft, on the intent "
                f"template (`{TEMPLATE}`)."]
    lines = _uncommented(spec)
    sections = _sections(lines)
    found = []
    for heading in SECTIONS:
        count = len(sections.get(heading, []))
        if count != 1:
            found.append(f"`{where}` has {'no' if not count else count} `{heading}` section"
                         f"{'s' if count > 1 else ''}. Next step: keep one, as the intent template gives it "
                         f"(`{TEMPLATE}`).")
    if found:
        return found
    seen: dict[str, int] = {}
    for heading, kind in KINDS.items():
        # Top-level items only: a scenario may carry nested lines of its own.
        items = [line.rstrip() for line in sections[heading][0] if line.startswith("- ")]
        if not items:
            found.append(f"`{where}` lists nothing under `{heading}`. Next step: write each as `- **{kind}-<nnn>**: "
                         f"<text>`, numbered from {kind}-001.")
        for item in items:
            match = _ITEM.match(item)
            if match is None or not match["id"].startswith(f"{kind}-"):
                found.append(f"`{where}` has `{item[:60]}` under `{heading}`, which does not open with its own "
                             f"`**{kind}-<nnn>**` id. Next step: give it the next free {kind} id; never renumber one "
                             "that is signed.")
            else:
                seen[match["id"]] = seen.get(match["id"], 0) + 1
    found += [f"`{where}` gives the id {i} {n} times. Next step: give each item its own id; never renumber one that "
              "is signed." for i, n in seen.items() if n > 1]
    if not any(line.strip() for line in sections[NON_GOALS][0]):
        found.append(f"`{where}` says nothing under `{NON_GOALS}`. Next step: name what the change will not do, or "
                     "write `None.`")
    for number, line in enumerate(spec.splitlines(), 1):
        left = [p for p in PLACEHOLDERS if p in line]
        if left:
            found.append(f"`{where}` line {number} still holds the template's `{left[0]}`. Next step: write what it "
                         "stands for.")
    return found


def marker_problems(spec: str, where: str) -> list[str]:
    lines = [n for n, line in enumerate(spec.splitlines(), 1) if MARKER in line]
    if not lines:
        return []
    return [f"{OPEN_MARKERS} in `{where}`, line {', '.join(map(str, lines))}. Next step: settle each in grill, with "
            "the person, who edits the spec."]


def _spec(folder: str) -> tuple[str, str]:
    path = Path(folder, SPEC)
    if path.is_symlink() or not path.is_file():
        raise Stop(1, f"there is no `{path}`, so there is no intent. Next step: the person writes it.")
    return path.read_text(encoding="utf-8"), path.as_posix()


def form(folder: str) -> list[str]:
    return form_problems(*_spec(folder))


def check(folder: str) -> list[str]:
    spec, where = _spec(folder)
    return marker_problems(spec, where) + form_problems(spec, where)


def where() -> dict[str, str]:
    """Where the agents find the code and the ADRs, as their prompts say it."""
    try:
        folders = plan_config.read_adr_folders()
    except (OSError, ValueError) as exc:
        raise Stop(2, f"the planner config could not be read: {exc}. Next step: fix `adr_folders` in "
                      f"`{plan_config.CONFIG}`, then run this again.") from None
    harness = MOUNT.exists() or MOUNT.is_symlink()
    code = f"`{MOUNT}/`, the clone of the repository the work is on" if harness else "this repository"
    prefix = f"{MOUNT}/" if harness else ""
    return {"code": code, "adrs": ", ".join(f"`{prefix}{folder}/`" for folder in folders),
            "adr_check": "run" if folders else "skip"}


def issue_text(inputs: str) -> str:
    """idea.md's text: the `spec` input in the run's inputs.json, the issue as the skill read it."""
    try:
        text = json.loads(Path(inputs).read_text(encoding="utf-8"))["inputs"]["spec"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Stop(2, f"the run's issue text could not be read from `{inputs}`: {type(exc).__name__}: {exc}. Next "
                      "step: start the scope again.") from None
    if not isinstance(text, str) or not text.strip():
        raise Stop(2, f"`{inputs}` holds no issue text. Next step: start the scope again.")
    return text.rstrip("\n") + "\n"


def idea(folder: str, inputs: str) -> None:
    """idea.md, from the run's `spec` input, the issue as the skill read it. An idea.md already there is kept."""
    target = Path(folder, IDEA)
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise Stop(1, f"`{target}` is not a regular file, and the intent tier holds only those. Next step: the person "
                      "removes it.")
    if target.exists():
        return
    text = issue_text(inputs)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _answer() -> tuple[str, list[str]]:
    """The agent's answer from the environment, and what is wrong with it as a whole."""
    answer = os.environ.get("ANSWER", "").strip()
    notes = []
    if os.environ.get("TRUNCATED", "false") != "false":
        notes.append("The answer was cut at Spec Kit's capture limit: what follows is its start, and the rest is "
                     "missing.")
    if not answer:
        notes.append("The agent answered with nothing.")
    return answer, notes


def _keep(target: str, title: str, notes: list[str], answer: str) -> None:
    said = "".join(f"> Whetstone: {note}\n" for note in notes)
    Path(target).write_text(f"{title}{said}{chr(10) if said else ''}{answer}\n", encoding="utf-8")


def draft(target: str) -> None:
    """The draft, as the agent gave it: the person writes spec.md from it, on the intent template."""
    answer, notes = _answer()
    if notes:
        notes.append(f"Write spec.md on the intent template (`{TEMPLATE}`) yourself.")
    _keep(target, "", notes, answer)


def adr_notes(answer: str, given: list[str]) -> list[str]:
    """What keeps `answer` from being the ADR check's answer as asked: the none line alone, or one `- ` line per
    decision, citing only ids spec.md gives (`given`)."""
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    if not lines or lines == [NONE_MISSING]:
        return []
    found = []
    stray = [line for line in lines if not (line.startswith("- ") and line[2:].strip())]
    if stray:
        found.append(f"The answer is not in the form asked: `{stray[0][:60]}` is neither a `- <decision>` line nor "
                     f"`{NONE_MISSING}`. Read it as the agent gave it.")
    cited = sorted({i for line in lines for i in _ID.findall(line)} - set(given))
    if cited:
        found.append(f"It cites {', '.join(cited)}, which spec.md does not give.")
    return found


def adrs(folder: str, target: str) -> None:
    """The ADR check's answer, opening with what is wrong with it. With no answer, nothing here says whether an ADR
    is missing, and the file says so."""
    answer, notes = _answer()
    spec, _ = _spec(folder)
    notes += adr_notes(answer, ids(spec))
    if not answer or os.environ.get("TRUNCATED", "false") != "false":
        notes.append("So this run does not say which decisions lack an ADR: read the ADRs against the intent yourself "
                     "before you sign.")
    _keep(target, "# Decisions the intent needs that no ADR makes\n\n", notes, answer)


def main() -> None:
    args = sys.argv[1:]
    found: list[str] = []
    try:
        if args == ["where"]:
            print(json.dumps(where()))
        elif len(args) == 3 and args[0] == "idea":
            idea(args[1], args[2])
        elif len(args) == 2 and args[0] == "form":
            found = form(args[1])
        elif len(args) == 2 and args[0] == "check":
            found = check(args[1])
        elif len(args) == 2 and args[0] == "draft":
            draft(args[1])
        elif len(args) == 3 and args[0] == "adrs":
            adrs(args[1], args[2])
        else:
            raise Stop(2, "Usage: intent.py where | idea <folder> <inputs.json> | form <folder> | check <folder> | "
                          "draft <file> | adrs <folder> <file>, run from the project root. Next step: run it as the "
                          "whetstone-plan workflow does.")
    except Stop as stop:
        for line in stop.lines:
            print(line, file=sys.stderr)
        sys.exit(stop.code)
    except (OSError, UnicodeError) as exc:
        print(f"The intent step could not run: {type(exc).__name__}: {exc}. Next step: fix what it names, then resume "
              "the run.", file=sys.stderr)
        sys.exit(2)
    for problem in found:
        print(problem, file=sys.stderr)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""The design tier during a Design mode run: whether a feature can be designed, and the checks after each step that
writes its design.

    design.py ready <feature>             the feature has an intent to design from, and nothing in the way
    design.py written <feature> <stage>   the design files are in their form and trace to the intent
    design.py check <feature> <stage>     as written, and no open clarification marker remains in them

Run from the project root. `<feature>` is `<issue>-<short-name>`: its intent is `specs/intent/<feature>/`, which a
person signed with FREEZE, and its design `specs/design/<feature>/`. A stage checks its own files and those of the
stages before it:

- requirements: requirements.md lists each functional requirement under `## Functional requirements` as
  `- **FR-<nnn>**: <text>. Serves: <cites>`, and each cite is an acceptance scenario or success criterion spec.md
  gives (`AS-001`, `SC-001`), or an ADR the FREEZE pins, by its path in the repository the work is on
  (`ADR docs/adr/0007-store.md`). Every acceptance scenario is served by a requirement.
- plan: plan.md lists the user stories under `## User stories`, each a `### US<n>: <title>` heading over one
  `- **Requirements**: FR-<nnn>, ...` line citing requirements requirements.md gives, and every requirement is built
  by a story. Each mechanism plan.md lists cites a complete research.md decision (settled_design.py), and research.md
  carries its root cause (rootcause.py).
- tasks: every task in tasks.md carries the label of the one story it belongs to (`[US1]`), a story plan.md gives,
  and every story has a task. So every acceptance scenario is covered by a task: one of a story that builds a
  requirement serving it.

In a harness, no file in the design folder outside `critiques/` holds a path starting with `repo/`: every path is
relative to the repository the work is on, as a review and a builder read it. These checks prove that the design
traces to the intent, not that it is right: the person reads it at each gate.

Every problem is one line naming its next step. Exits 1 when there are any, 2 when the check cannot run.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import intent  # noqa: E402
import no_spec  # noqa: E402
import rootcause  # noqa: E402
import settled_design  # noqa: E402
import spec_folder  # noqa: E402

MOUNT = "repo"
STAGES = ("requirements", "plan", "tasks")
REQUIREMENTS, PLAN, RESEARCH, TASKS = "requirements.md", "plan.md", "research.md", "tasks.md"
# The files each stage writes; a stage is checked with those of the stages before it.
WRITES = {"requirements": (REQUIREMENTS,), "plan": (PLAN, RESEARCH), "tasks": (TASKS,)}
FUNCTIONAL, STORIES = "## Functional requirements", "## User stories"
CRITIQUES = "critiques"
FREEZE_CHECK = "python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py check"
SCOPE = "/speckit-whetstone-plan-scope"
TEMPLATE = {REQUIREMENTS: ".specify/scripts/bash/resolve-template.sh requirements-template",
            PLAN: ".specify/scripts/bash/resolve-template.sh plan-template"}
# What Whetstone's templates ask to be replaced; a line still holding one was never written.
PLACEHOLDERS = {REQUIREMENTS: ("[FEATURE NAME]", "[###-feature-name]", "[specific capability]", "[NNNN-short-title]"),
                PLAN: ("[Title]", "[What the pull request delivers", "[Mechanism]")}
_FR = re.compile(r"- \*\*(?P<id>FR-[0-9]{3})\*\*: (?P<text>.*)")
_FR_ID = re.compile(r"FR-[0-9]{3}")
_INTENT_ID = re.compile(r"(?:AS|SC)-[0-9]{3}")
_STORY = re.compile(r"### (?P<id>US[1-9][0-9]*): \S.*")
_STORY_REQUIREMENTS = re.compile(r"- \*\*Requirements\*\*:(?P<ids>.*)")
_TASK = re.compile(r"- \[[ xX]\] (?P<id>T[0-9]{3,})\b(?P<rest>.*)")
_CHECKBOX = ("- [ ]", "- [x]", "- [X]")
_LABEL = re.compile(r"\[(US[1-9][0-9]*)\]")
# A fenced block shows examples; a checkbox in one is no task.
_FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.MULTILINE | re.DOTALL)
# A path written from the harness, `repo/` or `./repo/`, and not the end of another path or word.
_MOUNT_PATH = re.compile(r"(?<![\w./-])(?:\./)?repo/")


class Stop(Exception):
    """Lines to print, each naming its next step, and the exit status: 1 a problem found, 2 it cannot run."""

    def __init__(self, code: int, *lines: str):
        super().__init__("\n".join(lines))
        self.code, self.lines = code, lines


def folders(feature: str) -> tuple[Path, Path]:
    """The feature's intent and design folders; refuses a name that is no feature."""
    if not spec_folder.FEATURE.fullmatch(feature):
        raise Stop(2, f"`{feature}` is not a feature, `<issue>-<short-name>`, the name of its folders under "
                      f"`{spec_folder.INTENT}/` and `{spec_folder.DESIGN}/`. Next step: name it so.")
    return Path(spec_folder.intent_folder(feature)), Path(spec_folder.design_folder(feature))


def _items(lines: list[str]) -> list[str]:
    """Each top-level `- ` item among `lines`, with the indented lines that continue it joined on."""
    items, going = [], False
    for line in lines:
        if line.startswith("- "):
            items.append(line.rstrip())
            going = True
        elif going and line[:1] in (" ", "\t") and line.strip():
            items[-1] = f"{items[-1]} {line.strip()}"
        else:
            going = False
    return items


def _ids(text: str) -> list[str]:
    """A comma-separated list, as a cite or a story's requirements line gives it."""
    return [part.strip() for part in text.strip().rstrip(".").split(",") if part.strip()]


def _read(path: Path) -> str | None:
    """The text of a design file; None when there is none. The design tier holds files of its own, never a link."""
    if path.is_symlink():
        raise Stop(1, f"`{path}` is a link, and the design tier holds files of its own. Next step: replace it with "
                      "the file it stands for.")
    if not path.exists():
        return None
    if not path.is_file():
        raise Stop(1, f"`{path}` is not a file. Next step: remove what is there.")
    return path.read_text(encoding="utf-8")


def _placeholders(text: str, where: Path, name: str) -> list[str]:
    return [f"`{where}` still holds the template's `{left[0]}`, in `{line.strip()[:60]}`. Next step: write what it "
            "stands for." for line in intent._uncommented(text)
            for left in [[p for p in PLACEHOLDERS[name] if p in line]] if left]


def _section(text: str, heading: str, where: Path, name: str) -> tuple[list[str] | None, list[str]]:
    """The lines under the one `heading` of a file's text, or a problem naming the template that gives it."""
    under = intent._sections(intent._uncommented(text)).get(heading, [])
    if len(under) != 1:
        return None, [f"`{where}` has {'no' if not under else len(under)} `{heading}` section"
                      f"{'s' if len(under) > 1 else ''}. Next step: keep one, as the template gives it "
                      f"(`{TEMPLATE[name]}`)."]
    return under[0], []


def pinned_adrs(folder: Path) -> set[str]:
    """The ADRs the intent's FREEZE pins, by their paths in the code repository. The run checked FREEZE before any
    design step, so one that cannot be read now stops the check."""
    path = folder / "FREEZE"
    try:
        files = json.loads(path.read_text(encoding="utf-8"))["adr"]["files"]
        if not isinstance(files, dict):
            raise TypeError("`adr.files` is not a map")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Stop(2, f"`{path}` could not be read for the ADRs it pins: {type(exc).__name__}: {exc}. Next step: run "
                      f"`{FREEZE_CHECK} {folder.name}` and do as it says.") from None
    return set(files)


def requirements(design: Path, given: list[str], adrs: set[str]) -> tuple[dict[str, set[str]], list[str]]:
    """What each requirement cites, by its id, and what is wrong with requirements.md. `given` are the ids spec.md
    gives, `adrs` the paths of the ADRs FREEZE pins."""
    where = design / REQUIREMENTS
    text = _read(where)
    if text is None:
        return {}, [f"there is no `{where}`. Next step: write it on the requirements template "
                    f"(`{TEMPLATE[REQUIREMENTS]}`)."]
    under, found = _section(text, FUNCTIONAL, where, REQUIREMENTS)
    if under is None:
        return {}, found
    cites: dict[str, set[str]] = {}
    for item in _items(under):
        match = _FR.fullmatch(item)
        if match is None:
            found.append(f"`{where}` has `{item[:60]}` under `{FUNCTIONAL}`, which does not open with its own "
                         "`**FR-<nnn>**` id. Next step: give it the next free FR id; never renumber one.")
            continue
        fr, (_, said, serves) = match["id"], match["text"].rpartition("Serves:")
        if fr in cites:
            found.append(f"`{where}` gives the id {fr} more than once. Next step: give each requirement its own id.")
            continue
        cites[fr] = set(_ids(serves)) if said else set()
        if not cites[fr]:
            found.append(f"`{where}`: {fr} cites nothing it serves. Next step: end it with `Serves:` and the "
                         "scenarios, criteria or ADRs it serves; one that serves nothing in the intent is the "
                         "person's to keep or drop.")
        for cite in sorted(cites[fr]):
            if _INTENT_ID.fullmatch(cite):
                if cite not in given:
                    found.append(f"`{where}`: {fr} cites {cite}, which the intent's spec.md does not give. Next step: "
                                 "cite an id it gives, or raise with the person that the intent changes.")
            elif cite.startswith("ADR "):
                if cite[4:].strip() not in adrs:
                    found.append(f"`{where}`: {fr} cites `{cite}`, which is not an ADR the intent's FREEZE pins. Next "
                                 "step: cite a pinned ADR by its path in the repository the work is on, without "
                                 f"`{MOUNT}/`, or raise with the person that the intent needs a new ADR.")
            else:
                found.append(f"`{where}`: {fr} cites `{cite}`, which is neither a scenario or criterion id "
                             "(`AS-001`, `SC-001`) nor an ADR (`ADR <path>`). Next step: cite it in one of those "
                             "forms.")
    if not cites and not found:
        found.append(f"`{where}` lists no requirement under `{FUNCTIONAL}`. Next step: write each as "
                     "`- **FR-<nnn>**: <text>. Serves: <cites>`, numbered from 001.")
    return cites, found + _placeholders(text, where, REQUIREMENTS)


def served(cites: dict[str, set[str]], scenarios: list[str], where: Path) -> list[str]:
    """Every acceptance scenario is served by a requirement."""
    return [f"{scenario} is served by no requirement in `{where}`, so no task can cover it. Next step: write the "
            "requirement it needs, citing it, or raise with the person that the intent changes."
            for scenario in scenarios if not any(scenario in cited for cited in cites.values())]


def stories(design: Path, cites: dict[str, set[str]]) -> tuple[dict[str, set[str]], list[str]]:
    """The requirements each user story builds, by its id, and what is wrong with plan.md's stories."""
    where = design / PLAN
    text = _read(where)
    if text is None:
        return {}, [f"there is no `{where}`. Next step: write it on the plan template (`{TEMPLATE[PLAN]}`)."]
    under, found = _section(text, STORIES, where, PLAN)
    if under is None:
        return {}, found
    # Each story's heading line, its id or None when the heading is not a story's, and the lines under it.
    told: list[tuple[str, str | None, list[str]]] = []
    for line in under:
        if line.startswith("### "):
            match = _STORY.fullmatch(line.rstrip())
            told.append((line.strip(), match["id"] if match else None, []))
        elif told:
            told[-1][2].append(line)
    built: dict[str, set[str]] = {}
    for heading, story, lines in told:
        if story is None:
            found.append(f"`{where}` has `{heading[:60]}` under `{STORIES}`, which is not a `### US<n>: <title>` "
                         "heading. Next step: head each story so.")
            continue
        if story in built:
            found.append(f"`{where}` gives the story {story} more than once. Next step: give each story its own id; "
                         "never renumber one.")
            continue
        said = [m["ids"] for m in map(_STORY_REQUIREMENTS.fullmatch, (line.rstrip() for line in lines)) if m]
        ids = _ids(said[0]) if len(said) == 1 else []
        built[story] = {i for i in ids if i in cites}
        if len(said) != 1 or not ids:
            found.append(f"`{where}`: {story} has {len(said) if len(said) > 1 else 'no'} `- **Requirements**:` "
                         f"line{'s' if len(said) > 1 else ''} citing what it builds. Next step: give it one, listing "
                         "every requirement its pull request builds.")
        wrong = [i for i in ids if i not in cites]
        if wrong:
            found.append(f"`{where}`: {story} cites {', '.join(f'`{i}`' for i in wrong)}, which requirements.md does "
                         "not give. Next step: cite requirements by the ids requirements.md gives.")
    if not told:
        found.append(f"`{where}` lists no story under `{STORIES}`. Next step: write each as a `### US<n>: <title>` "
                     "heading over a `- **Requirements**:` line, numbered from US1.")
    elif built:
        found += [f"`{design / REQUIREMENTS}`: {fr} is built by no story in `{where}`. Next step: cite it in the "
                  "story whose pull request builds it, or raise with the person whether the intent needs it."
                  for fr in cites if not any(fr in frs for frs in built.values())]
    return built, found + _placeholders(text, where, PLAN)


def research(design: Path) -> list[str]:
    """research.md carries its root cause; settled_design.py grades its decisions."""
    where = design / RESEARCH
    text = _read(where)
    if text is None:
        return [f"there is no `{where}`. Next step: write it as the plan template's research.md format gives it: "
                "the root cause, then the decisions plan.md's mechanisms cite."]
    return [f"`{where}`: {problem}" for problem in rootcause.problems(text, None)]


def tasks(design: Path, built: dict[str, set[str]]) -> tuple[dict[str, list[str]], list[str]]:
    """The tasks of each story, by its id, and what is wrong with tasks.md."""
    where = design / TASKS
    text = _read(where) or ""
    owned: dict[str, list[str]] = {story: [] for story in built}
    found, seen = [], set()
    for line in intent._uncommented(_FENCE.sub("", text)):
        if not line.startswith(_CHECKBOX):
            continue
        match = _TASK.fullmatch(line.rstrip())
        if match is None:
            found.append(f"`{where}` has `{line.strip()[:60]}`, which is not a task as Spec Kit writes one, "
                         "`- [ ] T<nnn> [US<n>] <what>`. Next step: write it so.")
            continue
        task, labels = match["id"], sorted(set(_LABEL.findall(match["rest"])))
        if task in seen:
            found.append(f"`{where}` gives the task {task} more than once. Next step: give each task its own id.")
        seen.add(task)
        if len(labels) != 1:
            found.append(f"`{where}`: {task} carries {', '.join(labels) if labels else 'no story label'}, and every "
                         "task belongs to one story, the pull request that does it. Next step: label it with that "
                         "story, `[US<n>]`; setup and polish go in the first story that needs them.")
        elif labels[0] not in built:
            found.append(f"`{where}`: {task} is labelled {labels[0]}, a story plan.md does not give. Next step: label "
                         "it with a story of plan.md.")
        else:
            owned[labels[0]].append(task)
    if not seen:
        return owned, found or [f"there is no task in `{where}`. Next step: write its tasks there, grouped by story."]
    found += [f"`{design / PLAN}`: {story} has no task in `{where}`. Next step: write the tasks its pull request "
              "does, or take the story out of plan.md." for story, done in owned.items() if not done]
    return owned, found


def covered(scenarios: list[str], cites: dict[str, set[str]], built: dict[str, set[str]],
            owned: dict[str, list[str]], where: Path) -> list[str]:
    """Every acceptance scenario is covered by a task: one of a story that builds a requirement serving it."""
    if not any(owned.values()):
        return []
    found = []
    for scenario in scenarios:
        serving = {fr for fr, cited in cites.items() if scenario in cited}
        if not any(owned.get(story) for story, frs in built.items() if frs & serving):
            found.append(f"{scenario} is covered by no task in `{where}`: no task belongs to a story that builds a "
                         "requirement serving it. Next step: add the task to the story that builds it.")
    return found


def mount_paths(design: Path, root: Path = Path()) -> list[str]:
    """Each line of a design file, critiques aside, that writes a path from the harness, `repo/...`. A file is named
    from `root`, the project or a copy of it."""
    found = []
    for path in sorted(design.rglob("*")) if design.is_dir() else []:
        if path.is_symlink() or not path.is_file() or path.relative_to(design).parts[0] == CRITIQUES:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if _MOUNT_PATH.search(line):
                found.append(f"`{path.relative_to(root)}` line {number} writes a path from the harness: "
                             f"`{line.strip()[:60]}`. Next step: write it relative to the repository the work is on, "
                             f"without `{MOUNT}/`.")
    return found


def markers(design: Path, names) -> list[str]:
    found = []
    for name in names:
        lines = [n for n, line in enumerate((_read(design / name) or "").splitlines(), 1) if intent.MARKER in line]
        if lines:
            found.append(f"{intent.OPEN_MARKERS} in `{design / name}`, line {', '.join(map(str, lines))}. Next step: "
                         "settle each with the person; what only the intent can settle, the person settles there and "
                         "signs again.")
    return found


def problems(feature: str, stage: str, settled: bool) -> list[str]:
    """What keeps the design of `feature` from passing `stage`; with `settled`, an open clarification marker too."""
    folder, design = folders(feature)
    spec = folder / intent.SPEC
    if spec.is_symlink() or not spec.is_file():
        raise Stop(2, f"there is no `{spec}`, so there is no intent to trace the design to. Next step: run "
                      f"`{FREEZE_CHECK} {feature}` and do as it says.")
    given = intent.ids(spec.read_text(encoding="utf-8"))
    scenarios = [i for i in given if i.startswith("AS-")]
    cites, found = requirements(design, given, pinned_adrs(folder))
    found += served(cites, scenarios, design / REQUIREMENTS) if cites else []
    names = list(WRITES["requirements"])
    if stage in ("plan", "tasks"):
        built, more = stories(design, cites)
        found += more + settled_design.problems(design) + research(design)
        names += WRITES["plan"]
    if stage == "tasks":
        owned, more = tasks(design, built)
        found += more + covered(scenarios, cites, built, owned, design / TASKS)
        names += WRITES["tasks"]
    if Path(MOUNT).exists() or Path(MOUNT).is_symlink():
        found += mount_paths(design)
    return (markers(design, names) if settled else []) + found


def ready(feature: str) -> list[str]:
    """What keeps `feature` from being designed: it needs an intent of its own with a spec.md that is not a no-spec
    one, folders that are not links, and no other folder of its issue. Whether FREEZE checks is freeze.py's."""
    folder, design = folders(feature)
    for path in (Path(spec_folder.SPECS), Path(spec_folder.INTENT), Path(spec_folder.DESIGN), folder, design):
        if path.is_symlink():
            return [f"`{path}` is a link, and the spec tiers are folders of their own. Next step: replace it with the "
                    "folder it points to, then start the design again."]
    if design.exists() and not design.is_dir():
        return [f"`{design}` is not a folder. Next step: remove what is there, then start the design again."]
    spec = folder / intent.SPEC
    issue = spec_folder.issue_of(feature)
    shown = spec_folder.shown(issue)
    if not spec.is_file():
        return [f"there is no `{spec}`, so there is no intent to design from. Next step: scope the issue with the "
                f"person first (`{SCOPE} {shown}`)."]
    if no_spec.is_no_spec(spec.read_text(encoding="utf-8")):
        return [f"`{spec}` says no spec is needed, so there is nothing to design. Next step: if the issue needs a "
                f"design after all, rescope it with the person (`{SCOPE} rescope {folder.as_posix()} {shown}`)."]
    others = sorted(path for path in spec_folder._existing() if path.rsplit("/", 1)[-1].startswith(f"{issue}-")
                    and path not in (folder.as_posix(), design.as_posix()))
    if others:
        return [f"issue {shown} has other spec folders besides `{folder.as_posix()}`: "
                f"{', '.join(f'`{p}`' for p in others)}. Next step: keep one feature for the issue (a 0.9.0 folder, "
                "`specs/<feature>`, moves as the whetstone-plan README says), then start the design again."]
    return []


def main() -> None:
    args = sys.argv[1:]
    try:
        if len(args) == 2 and args[0] == "ready":
            found = ready(args[1])
        elif len(args) == 3 and args[0] in ("written", "check") and args[2] in STAGES:
            found = problems(args[1], args[2], args[0] == "check")
        else:
            raise Stop(2, "Usage: design.py ready <feature> | written <feature> <stage> | check <feature> <stage>, "
                          f"<stage> being {', '.join(STAGES)}, run from the project root. Next step: run it as the "
                          "whetstone-design workflow does.")
    except Stop as stop:
        for line in stop.lines:
            print(line, file=sys.stderr)
        sys.exit(stop.code)
    except (OSError, UnicodeError) as exc:
        print(f"The design check could not run: {type(exc).__name__}: {exc}. Next step: fix what it names, then "
              "resume the run.", file=sys.stderr)
        sys.exit(2)
    for problem in found:
        print(problem, file=sys.stderr)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()

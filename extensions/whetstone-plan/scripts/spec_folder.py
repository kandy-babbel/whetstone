#!/usr/bin/env python3
"""The run's spec folders. A feature is `<issue>-<short-name>`, one per issue, with two tiers under `specs/` at the
project root (the repository's, or the harness's). `<issue>` is a GitHub issue's number (`123`) or a Linear issue's
identifier in lower case (`abc-123`):

- the intent tier, `specs/intent/<feature>/`, which a person writes and signs off with FREEZE;
- the design tier, `specs/design/<feature>/`, which the planner writes.

`check` grades the intent folder a run is given before anything is written. A new scope needs an issue with no spec.md
yet: no folder in either tier, or the one a run that stopped before the person wrote spec.md left, where it goes on.
That folder holds idea.md alone, the issue as it still reads; anything else in the issue's folders is the person's to
move away first, or the new intent would take it for its own. A rescope needs the issue's one intent folder, holding a
spec.md. A folder of the issue in 0.9.0's layout, `specs/<feature>`, stops both until it is moved, and so does a
spec.md in the design tier of an issue with none in the intent tier.

`recorded` grades the folder `specify` named in `.specify/feature.json` against the one the run gave it: Spec Kit
names a folder itself when it does not take the one it is given. A leading `./`, or the project root's absolute path,
is not a difference: Spec Kit writes either. `release` removes `.specify/feature.json` at the end of a run when it
names the run's folder: left behind, it is a file under `.specify/` that HEAD does not hold, and a Whetstone review
refuses to start beside one. A pointer to another folder is not the run's, and is left as it is. `shown` prints the
issue as its tracker writes it.

Usage: spec_folder.py check <folder> <issue> new|rescope <inputs.json> | recorded <folder> | release <folder> | shown
<issue>. <inputs.json> is the run's, which holds the issue's text. Run in the project, in a git checkout. Prints one
problem per line and exits 1 when there are any, 2 when the check cannot run. A folder that passes `check` prints
`{"starts_at": "premise" | "grill"}`, where the run starts, for the workflow's steps to branch on.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import intent  # noqa: E402
import isolated_git  # noqa: E402
import no_spec  # noqa: E402

SPECS = "specs"
INTENT = f"{SPECS}/intent"
DESIGN = f"{SPECS}/design"
FORM = f"{INTENT}/<issue>-<short-name>"
# A GitHub number as GitHub writes it, so `079-` never stands for #79, or a Linear identifier in lower case. A number
# starts with a digit and a Linear key with a letter, so a feature's name gives its issue in one way only.
LINEAR = re.compile(r"[a-z][a-z0-9]*-[1-9][0-9]*")
ISSUE = re.compile(r"(?:[a-z][a-z0-9]*-)?[1-9][0-9]*")
FEATURE = re.compile(rf"{ISSUE.pattern}(?:-[a-z0-9]+)+")
_FOLDER = re.compile(rf"{INTENT}/(?P<name>{FEATURE.pattern})")
FEATURE_JSON = Path(".specify/feature.json")


def issue_of(feature: str) -> str:
    """The issue a feature's name starts with; `feature` matches FEATURE."""
    return ISSUE.match(feature)[0]


def shown(issue: str) -> str:
    """An issue as its tracker writes it: `#123` on GitHub, `ABC-123` in Linear."""
    return issue.upper() if LINEAR.fullmatch(issue) else f"#{issue}"


def intent_folder(feature: str) -> str:
    return f"{INTENT}/{feature}"


def design_folder(feature: str) -> str:
    return f"{DESIGN}/{feature}"


def not_an_issue(issue: str) -> str:
    return (f"the issue is `{issue}`, neither a GitHub issue's number (`123`) nor a Linear issue's identifier in lower "
            "case (`abc-123`). Next step: start the run with one of them.")


def problems(folder: str, issue: str, kind: str, existing: dict[str, bool], project: str,
             left: list[str]) -> list[str]:
    """`existing` maps each feature folder under the project's `specs/` (`specs/intent/<feature>`,
    `specs/design/<feature>`, or 0.9.0's `specs/<feature>`) to whether it holds a spec.md. `project` is the project's
    folder in the checkout, empty or ending in `/`: a rescope's folder is read from the checkout, so a refusal names
    folders from there. `left` is what `_left` finds in the issue's folders, for a new scope."""
    if kind not in ("new", "rescope"):
        raise ValueError(f"the kind of run is new or rescope, got {kind!r}")
    if not ISSUE.fullmatch(issue):
        return [not_an_issue(issue)]

    def in_checkout(path):
        return f"{project}{path}"

    given = in_checkout(folder)
    found = _FOLDER.fullmatch(folder)
    if not found:
        return [f"`{given}` is not of the form `{FORM}`, a short name being lowercase words of `[a-z0-9]` "
                "joined by single hyphens. Next step: start the run with a folder of that form."]
    prefix = f"{issue}-"
    if not found["name"].startswith(prefix):
        return [f"`{given}` is not issue {shown(issue)}'s: its name does not start with `{prefix}`. Next step: "
                f"start the run with a folder named `{prefix}<short-name>`."]
    # The issue's folders in either tier or in 0.9.0's `specs/`, each as (parent, feature).
    mine = {path: tuple(path.rsplit("/", 1)) for path in existing if path.rsplit("/", 1)[-1].startswith(prefix)}
    old = sorted(in_checkout(path) for path, (parent, _) in mine.items() if parent == SPECS)
    if old:
        return [f"issue {shown(issue)} has a spec folder in 0.9.0's layout: {', '.join(f'`{p}`' for p in old)}. Next "
                f"step: move it into `{in_checkout(INTENT)}/` and `{in_checkout(DESIGN)}/` as the whetstone-plan "
                "README says, then start the run again."]

    def rescope(name):
        return f"`rescope {in_checkout(intent_folder(name))} {shown(issue)}`"

    names = sorted({name for _, name in mine.values()})
    specs = sorted(name for path, (parent, name) in mine.items() if parent == INTENT and existing[path])
    if not specs and len(names) == 1 and existing.get(design_folder(names[0])):
        return [f"issue {shown(issue)}'s spec.md is in the design tier, where no run reads it. Next step: create "
                f"`{in_checkout(intent_folder(names[0]))}/` if it is not there, move "
                f"`{in_checkout(design_folder(names[0]))}/spec.md` into it, then {rescope(names[0])}."]
    if kind == "new":
        if specs:
            return [f"issue {shown(issue)} already has a spec.md, so it is not scoped again. Next step: "
                    f"{', '.join(map(rescope, specs))}."]
        again = f"scope the issue with `{shown(issue)}`"
        if len(names) > 1:
            each = ", ".join(f"`{in_checkout(path)}`{' (holds a spec.md)' if existing[path] else ''}"
                             for path in sorted(mine))
            return [f"issue {shown(issue)} has folders of {len(names)} features, with no spec.md in "
                    f"`{in_checkout(INTENT)}/`: {each}. Next step: keep one feature for the issue, move the folders of "
                    f"the others away, then {again}."]
        if left:
            return [f"issue {shown(issue)} has no spec, and its folders hold what a scope of the issue as it reads now "
                    f"would not have left: {', '.join(f'`{in_checkout(path)}`' for path in left)}. Next step: move "
                    f"each away, keeping what you need of it, then {again}."]
        if names and names != [found["name"]]:
            return [f"issue {shown(issue)} already has a folder, with no spec.md yet, and keeps one feature. Next step: "
                    f"{again}, on `{in_checkout(intent_folder(names[0]))}`."]
        return []
    if not existing.get(folder):
        return [f"`{given}` holds no spec.md, so there is no spec to rescope. Next step: rescope the folder "
                f"that holds issue {shown(issue)}'s spec, or scope the issue with `{shown(issue)}`."]
    others = sorted(f"`{in_checkout(path)}`" for path, (_, name) in mine.items() if name != found["name"])
    if others:
        return [f"issue {shown(issue)} has another spec folder besides `{given}`: {', '.join(others)}. Next step: "
                "keep one feature for the issue, then rescope it."]
    return []


def starts_at(kind: str, spec: str | None) -> str:
    """Where a run whose folder passed the check starts; `spec` is the folder's spec.md on a rescope. A no-spec
    spec.md has nothing to grill, so its rescope is scoped from the premise, as a new scope is."""
    return "grill" if kind == "rescope" and not no_spec.is_no_spec(spec) else "premise"


def _relative(path: str, roots: tuple[str, ...]) -> str:
    """`path` as relative to the project root: the root's absolute path, given as any of `roots`, and any leading
    `./` dropped."""
    for root in roots:
        prefix = root.rstrip("/") + "/"
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    while path.startswith("./"):
        path = path[2:]
    return path


def recorded_problems(folder: str, recorded: str | None, roots: tuple[str, ...] = ()) -> list[str]:
    """`recorded` is the folder `.specify/feature.json` names, None when it names none. `roots` are the absolute paths
    the project root goes by."""
    if recorded is not None and _relative(recorded, roots) == folder:
        return []
    named = f"`{recorded}`" if recorded is not None else "no folder"
    return [f"`specify` recorded {named} in {FEATURE_JSON}, not the run's folder `{folder}`. Next step: discard "
            f"everything `specify` wrote, `{folder}` included (`git status` shows it), then start the scope again."]


def release(folder: str, recorded: str | None, roots: tuple[str, ...] = ()) -> bool:
    """Whether `.specify/feature.json`, naming `recorded`, is the run's pointer to `folder`, and so is removed."""
    return recorded is not None and _relative(recorded, roots) == folder


def _existing() -> dict[str, bool]:
    found = {}
    for parent in (INTENT, DESIGN, SPECS):
        if Path(parent).is_dir():
            found.update({f"{parent}/{p.name}": (p / "spec.md").is_file() for p in Path(parent).iterdir()
                          if p.is_dir() and FEATURE.fullmatch(p.name)})
    return found


def _left(issue: str, text: str) -> list[str]:
    """What the issue's folders hold that a scope stopped before its spec was written would not have left: all but
    idea.md, when it is `text`, the issue as this run read it. A folder that is a link is named itself."""
    found = []
    for path in sorted(_existing()):
        parent, name = path.rsplit("/", 1)
        if not name.startswith(f"{issue}-") or parent == SPECS:
            continue
        if Path(path).is_symlink():
            found.append(path)
            continue
        for entry in sorted(Path(path).iterdir()):
            idea = parent == INTENT and entry.name == intent.IDEA and entry.is_file() and not entry.is_symlink()
            if not (idea and _lines(entry.read_bytes()) == _lines(text.encode())):
                found.append(entry.as_posix())
    return found


def _lines(text: bytes) -> bytes:
    """`text` with one form of line end, so that how git checked a file out is no change of the issue."""
    return text.replace(b"\r\n", b"\n").rstrip(b"\n")


def _project() -> str:
    found = isolated_git.run("rev-parse", "--show-prefix")
    if found.returncode:
        raise subprocess.CalledProcessError(found.returncode, found.args, found.stdout, found.stderr)
    return found.stdout.strip()


def _roots() -> tuple[str, ...]:
    """The absolute paths of the project root: as the system resolves it, and as the shell named it."""
    here = os.getcwd()
    named = os.environ.get("PWD", "")
    if named and named != here and os.path.isdir(named) and os.path.samefile(named, here):
        return here, named
    return (here,)


def _recorded() -> str | None:
    if not FEATURE_JSON.is_file():
        return None
    feature = json.loads(FEATURE_JSON.read_text())
    if not isinstance(feature, dict):
        raise ValueError(f"{FEATURE_JSON} holds no JSON object")
    return feature.get("feature_directory")


def main() -> None:
    args = sys.argv[1:]
    try:
        if len(args) == 5 and args[0] == "check":
            left = _left(args[2], intent.issue_text(args[4])) if args[3] == "new" else []
            found = problems(args[1], args[2], args[3], _existing(), _project(), left)
            if not found:
                spec = Path(args[1], "spec.md").read_text() if args[3] == "rescope" else None
                print(json.dumps({"starts_at": starts_at(args[3], spec)}))
        elif len(args) == 2 and args[0] == "recorded":
            found = recorded_problems(args[1], _recorded(), _roots())
        elif len(args) == 2 and args[0] == "shown":
            found = [] if ISSUE.fullmatch(args[1]) else [not_an_issue(args[1])]
            if not found:
                print(shown(args[1]))
        elif len(args) == 2 and args[0] == "release":
            found = []
            if release(args[1], _recorded(), _roots()):
                FEATURE_JSON.unlink()
        else:
            raise ValueError(__doc__)
    except intent.Stop as stop:
        print(stop, file=sys.stderr)
        sys.exit(stop.code)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        reason = (exc.stderr or "").strip() if isinstance(exc, subprocess.CalledProcessError) else ""
        print(f"The spec folder check could not run: {type(exc).__name__}: {exc} {reason}".rstrip(), file=sys.stderr)
        sys.exit(2)
    for problem in found:
        print(problem, file=sys.stderr)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()

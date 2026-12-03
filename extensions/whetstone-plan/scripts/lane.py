#!/usr/bin/env python3
"""The lane: what a planning step may change in the project, checked after the step.

    lane.py mark <baseline>                 before a step: record the project's state in <baseline>
    lane.py check <baseline> [<path>...]    after it: refuse every change outside the paths given

Run from the project root, the top level of a git checkout. `mark` records HEAD, the branch, and every path
`git status` lists, untracked files one by one, with the sha256 of each that is a file; in a harness, the same for
`repo/`. It refuses to overwrite a baseline, so a step that is run again cannot reset its own.

`check` compares the state now with the baseline and prints one line per problem, each naming its next step:
- a path that was added, changed or removed and is neither one of the paths given nor under one, nor under Spec
  Kit's run state (`.specify/workflows/runs/`, which the engine writes on every step);
- HEAD or the branch moved;
- in a harness, anything in `repo/` changed: its HEAD, its branch, or a path its `git status` lists. No path under
  `repo/` may be given.

Paths are relative to the project root; a path given allows itself and everything under it. Files git ignores are
not compared. Exits 1 when there is a problem, 2 when it cannot run.
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import sys
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolated_git  # noqa: E402
import preflight  # noqa: E402

SCHEMA = "whetstone.lane/1"
MOUNT = "repo"
RUNS = ".specify/workflows/runs"
UNDO = "Next step: show the person; resume only once they have undone it."


class Stop(Exception):
    """Lines to print, each naming its next step, and the exit status: 1 a problem found, 2 it cannot run."""

    def __init__(self, code: int, *lines: str):
        super().__init__("\n".join(lines))
        self.code, self.lines = code, lines


def _content(path: Path) -> str:
    """What is at `path` now: a file's sha256, a link's target, or what else it is."""
    if path.is_symlink():
        return f"link:{os.readlink(path)}"
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    if path.is_dir():
        return "folder"  # a repository nested in the checkout, which git lists but does not enter
    return "absent" if not path.exists() else "other"


def state(where: str, skip=()) -> dict:
    """HEAD, the branch, and each path `git status` lists in the checkout at `where`, with its status and content;
    paths in `skip`, or under one, are left out."""
    status = isolated_git.raw("-C", where, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                              "--no-renames", "--ignore-submodules=none")
    if status.returncode:
        raise Stop(2, f"git could not read the status of `{where}`: "
                      f"{status.stderr.decode('utf-8', 'replace').strip()}. Next step: fix what it names, then run "
                      "this again.")
    head = isolated_git.run("-C", where, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    branch = isolated_git.run("-C", where, "symbolic-ref", "--quiet", "HEAD")
    paths = {}
    for item in filter(None, status.stdout.split(b"\0")):
        path = os.fsdecode(item[3:]).rstrip("/")
        if not _under(path, skip):
            paths[path] = [item[:2].decode("ascii"), _content(Path(where, path))]
    return {"head": head.stdout.strip() or None, "branch": branch.stdout.strip() or None, "status": paths}


def _under(path: str, paths) -> bool:
    return any(path == p or path.startswith(f"{p}/") for p in paths)


def _harness() -> bool:
    """Whether the project is a harness. Raises Stop when it is not a checkout's top level, or its `repo/` is not a
    clone of its own."""
    stops = preflight.layout_stops()
    if stops:
        raise Stop(2, *stops)
    return Path(MOUNT).exists() or Path(MOUNT).is_symlink()


def _skipped(baseline: str, harness: bool) -> list[str]:
    """What the project's comparison leaves out: the baseline itself when it sits in the project, and `repo/`, which
    is compared on its own."""
    path, root = Path(os.path.abspath(baseline)), Path.cwd()
    return [*([path.relative_to(root).as_posix()] if path.is_relative_to(root) else []), *([MOUNT] if harness else [])]


def _states(record) -> bool:
    """Whether `record` has the shape of a baseline `mark` writes."""
    def one(value):
        return (isinstance(value, dict) and set(value) == {"head", "branch", "status"}
                and isinstance(value["status"], dict))
    return (isinstance(record, dict) and record.get("schema") == SCHEMA and one(record.get("project"))
            and (record.get("repo") is None or one(record["repo"])))


def mark(baseline: str) -> None:
    harness = _harness()
    target = Path(baseline)
    if target.exists() or target.is_symlink():
        raise Stop(2, f"the lane baseline `{baseline}` exists, and a step's baseline is marked once, so that running "
                      "the step again cannot reset it. Next step: start the run again.")
    record = {"schema": SCHEMA, "project": state(".", _skipped(baseline, harness)),
              "repo": state(MOUNT) if harness else None}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _lane(paths: list[str], harness: bool) -> list[str]:
    """The paths given, normalised; refuses one that leaves the project, is the project itself, or is in `repo/`."""
    lane = []
    for given in paths:
        path = posixpath.normpath(given) if given else ""
        if not path or path == "." or posixpath.isabs(path) or path == ".." or path.startswith("../"):
            raise Stop(2, f"`{given}` is not a path inside the project. Next step: give each path the step may "
                          "change relative to the project root.")
        if harness and _under(path, [MOUNT]):
            raise Stop(2, f"`{given}` is under `{MOUNT}/`, which no planning step may change. Next step: give only "
                          "paths outside it.")
        lane.append(path)
    return lane


def _how(before, after, exists: bool) -> str:
    """added, changed or removed: `before` and `after` are a path's [status, content], None when git listed none;
    `exists` is whether it is there now."""
    # Unlisted at the mark means as HEAD has it: there, unless git now lists the path as new.
    new = after is not None and (after[0] == "??" or after[0][0] == "A")
    existed = (before[1] != "absent") if before is not None else not new
    return "changed" if existed == exists else "added" if exists else "removed"


def _differences(where: str, before: dict, after: dict, allowed: list[str]) -> list[tuple[str, str]]:
    """(path, how) for each path in the checkout at `where` whose status or content differs and that is not under an
    allowed path."""
    paths = sorted(before["status"].keys() | after["status"].keys())
    return [(p, _how(before["status"].get(p), after["status"].get(p), os.path.lexists(Path(where, p))))
            for p in paths if before["status"].get(p) != after["status"].get(p) and not _under(p, allowed)]


def _moves(before: dict, after: dict, whose: str) -> list[str]:
    """HEAD or the branch moving; `whose` names the checkout, empty for the project."""
    found = []
    if before["head"] != after["head"]:
        found.append(f"{whose}HEAD moved from `{before['head']}` to `{after['head']}` during the step, and a planning "
                     f"step commits nothing and switches nothing. Next step: show the person; resume only once HEAD "
                     f"is back at `{before['head']}`.")
    if before["branch"] != after["branch"]:
        found.append(f"{whose or 'the '}branch changed from `{before['branch']}` to `{after['branch']}` during the "
                     f"step. Next step: show the person; resume only once `{before['branch']}` is checked out again.")
    return found


def check(baseline: str, paths: list[str]) -> list[str]:
    harness = _harness()
    lane = _lane(paths, harness)
    try:
        record = json.loads(Path(baseline).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Stop(2, f"the lane baseline `{baseline}` could not be read: {type(exc).__name__}: {exc}. Next step: "
                      "start the run again.") from None
    if not _states(record):
        raise Stop(2, f"`{baseline}` is not a {SCHEMA} baseline. Next step: start the run again.")
    before, after = record["project"], state(".", _skipped(baseline, harness))
    shown = ", ".join(f"`{p}`" for p in lane) or "nothing"
    found = [f"`{path}` was {how} during the step, outside what it may change ({shown}). {UNDO}"
             for path, how in _differences(".", before, after, [*lane, RUNS])]
    found += _moves(before, after, "")
    if (record["repo"] is not None) != harness:
        found.append(f"`{MOUNT}/` {'appeared' if harness else 'went away'} during the step. {UNDO}")
    elif harness:
        then, now = record["repo"], state(MOUNT)
        found += [f"`{MOUNT}/{path}` was {how} during the step, and a planning run never changes the code under "
                  f"`{MOUNT}/`. {UNDO}" for path, how in _differences(MOUNT, then, now, [])]
        found += _moves(then, now, f"`{MOUNT}/`'s ")
    return found


def main() -> None:
    args = sys.argv[1:]
    try:
        if len(args) == 2 and args[0] == "mark":
            mark(args[1])
            found = []
        elif len(args) >= 2 and args[0] == "check":
            found = check(args[1], args[2:])
        else:
            raise Stop(2, "Usage: lane.py mark <baseline> | check <baseline> [<path>...], run from the project root. "
                          "Next step: run it so.")
    except Stop as stop:
        for line in stop.lines:
            print(line, file=sys.stderr)
        sys.exit(stop.code)
    except OSError as exc:
        print(f"The lane check could not run: {type(exc).__name__}: {exc}. Next step: fix what it names, then run "
              "this again.", file=sys.stderr)
        sys.exit(2)
    for problem in found:
        print(problem, file=sys.stderr)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()

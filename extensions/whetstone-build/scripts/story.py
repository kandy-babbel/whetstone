"""The story a build builds: its spec as committed, checked and copied out, and what plan.md and tasks.md say of it.
Imported by build.py, which puts the planner's scripts on the path.

`export` copies both tiers of a feature from a commit of the project's own repository, never from its working tree.
`check` proves that commit can be built from: FREEZE checks there, and the design copied out passes every check the
planner's last design step makes. `read` finds the story in the copy and names its branch. The planner's own
parsers read every file, so a design that passed planning reads the same here.

Every stop is a `Stop`: lines that each name their next step, and the exit status.
"""
from __future__ import annotations

import contextlib
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import design
import freeze
import intent
import spec_folder

DESIGN_CHECK = Path(design.__file__).resolve()
_ID = re.compile(r"US[1-9][0-9]*")
_WORD = re.compile(r"[a-z0-9]+")
SLUG_WORDS, SLUG_LENGTH = 5, 40
# The step that writes each tier.
TIERS = ((spec_folder.intent_folder, "scope the issue with the person (`/speckit-whetstone-plan-scope`)"),
         (spec_folder.design_folder, "design it (`/speckit-whetstone-plan-design`)"))


class Stop(Exception):
    """Lines to print, each naming its next step, and the exit status: 1 a problem found, 2 it cannot run."""

    def __init__(self, code: int, *lines: str):
        super().__init__("\n".join(lines))
        self.code, self.lines = code, lines


@dataclass(frozen=True)
class Story:
    feature: str
    issue: str
    story: str  # `US1`
    title: str
    branch: str
    tasks: tuple[str, ...]  # the story's task lines, as tasks.md gives them


@contextlib.contextmanager
def _planner():
    """A stop of the planner's own scripts, as a Stop of this one."""
    try:
        yield
    except (freeze.Stop, design.Stop) as stop:
        raise Stop(stop.code, *stop.lines) from None


def _commit(at: str) -> str:
    commit = freeze._commit(".", at)
    if commit is None:
        raise Stop(2, f"`{at}` is no commit of this project's repository. Next step: name one it has.")
    return commit


def _blobs(commit: str, folder: str, at: str) -> dict[str, str]:
    """The object id of every file under `folder` at `commit`, by its path there."""
    found, refused = {}, []
    for item in freeze._listed(".", "ls-tree", "-r", "-z", "--full-tree", f"{commit}:{folder}"):
        meta, _, name = item.partition(b"\t")
        mode, _, oid = meta.decode("ascii").split(" ")
        path = freeze._text(name, f"`{folder}` at `{at}`")
        if mode in freeze._BLOB and not {"", ".", ".."} & set(path.split("/")):
            found[path] = oid
        else:
            refused.append(path)
    if refused:
        raise Stop(1, f"`{folder}` at `{at}` holds links or submodules: {freeze._shown(refused)}. A link can point "
                      "outside the spec. Next step: replace each with the file it stands for, commit it, then start "
                      "the build again.")
    return found


def export(at: str, feature: str, dest: Path) -> None:
    """Write both tiers of `feature`, as commit `at` holds them, to `dest/specs/...`."""
    with _planner():
        design.folders(feature)  # refuses a name that is no feature
        commit = _commit(at)
        tiers = []
        for folder_of, written_by in TIERS:
            folder = folder_of(feature)
            if not freeze._is_tree(".", f"{commit}:{folder}"):
                raise Stop(1, f"there is no folder `{folder}` at `{at}`, and a build reads the spec as committed. Next "
                              f"step: {written_by} if it is not written yet, commit it, then start the build again.")
            tiers.append((folder, _blobs(commit, folder, at)))
        for folder, blobs in tiers:
            for path, oid in blobs.items():
                done = freeze._git(".", "cat-file", "blob", oid)
                if done.returncode:
                    raise Stop(2, f"git could not read `{folder}/{path}` at `{at}`: {freeze._why(done)}. Next step: "
                                  "repair the repository, then start the build again.")
                target = dest / folder / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(done.stdout)


def check(at: str, feature: str, dest: Path) -> None:
    """FREEZE checks at commit `at` of the project, and the design copied to `dest` passes the design check."""
    with _planner():
        freeze.check(feature, at)
        harness = freeze.code_repository() == freeze.MOUNT
    done = subprocess.run([sys.executable, "-I", "-B", str(DESIGN_CHECK), "check", feature, "tasks"], cwd=dest,
                          capture_output=True, text=True)
    lines = done.stderr.splitlines()
    if harness and done.returncode in (0, 1):
        # design.py looks for paths written from the harness only beside a `repo/`, and the copy has none.
        written = design.mount_paths(dest / spec_folder.design_folder(feature))
        lines += [line.replace(f"{dest}/", "") for line in written]
    if done.returncode or lines:
        raise Stop(done.returncode if done.returncode == 2 else 1,
                   *(lines or [f"the design check ended with {done.returncode} and said nothing. Next step: run "
                               f"`design.py check {feature} tasks` in the project."]))


def _titles(plan: Path) -> dict[str, str]:
    """Each story's title in plan.md, by its id."""
    under, found = design._section(design._read(plan) or "", design.STORIES, plan, design.PLAN)
    if under is None:
        raise Stop(1, *found)
    return {m["id"]: line.split(":", 1)[1].strip()
            for line in under for m in [design._STORY.fullmatch(line.rstrip())] if m}


def _task_lines(folder: Path, stories, story: str) -> tuple[str, ...]:
    owned, _ = design.tasks(folder, {each: set() for each in stories})
    text = design._read(folder / design.TASKS) or ""
    return tuple(line.rstrip() for line in intent._uncommented(design._FENCE.sub("", text))
                 for m in [design._TASK.fullmatch(line.rstrip())] if m and m["id"] in owned[story])


def branch(feature: str, story: str, title: str) -> str:
    """`<issue>-us<n>-<slug>`: the review reads the issue back from it."""
    words = _WORD.findall(title.lower())[:SLUG_WORDS]
    if not words:
        raise Stop(1, f"{story}'s title, `{title}`, has no word of `[a-z0-9]` to name its branch by. Next step: give "
                      "it one in plan.md, commit it, then start the build again.")
    while len(words) > 1 and len("-".join(words)) > SLUG_LENGTH:
        words.pop()
    return f"{spec_folder.issue_of(feature)}-{story.lower()}-{'-'.join(words)[:SLUG_LENGTH]}"


def read(dest: Path, feature: str, story: str) -> Story:
    """The story `story`, `US<n>` in any case, from the copy of the spec at `dest`, which passed `check`."""
    with _planner():
        design.folders(feature)
        folder = dest / spec_folder.design_folder(feature)
        titles, name = _titles(folder / design.PLAN), story.upper()
        if name not in titles:
            what = "there is no such story" if _ID.fullmatch(name) else "a story is named `US<n>`"
            raise Stop(1 if _ID.fullmatch(name) else 2,
                       f"`{story}`: {what}; plan.md of `{feature}` has {', '.join(titles) or 'none'}. Next step: name "
                       "one of those.")
        return Story(feature, spec_folder.issue_of(feature), name, titles[name], branch(feature, name, titles[name]),
                     _task_lines(folder, titles, name))

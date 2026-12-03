#!/usr/bin/env python3
"""The planning run's first step: whether this project can scope an issue, or design one, checked before any step
writes.

Usage: preflight.py <issue> [intent|design]. `intent`, the default, is the whetstone-plan workflow, the planner's
Intent mode; `design` is the whetstone-design workflow, its Design mode. Run in the project, the directory that holds
`.specify/`. Prints one stop per line, each naming its next step, and exits 1 when there are any; exits 2 when the
check cannot run.

It reaches no network and reads nothing outside the project but what git says about it. It stops the run when:
- the issue is not a number as GitHub writes it;
- the project is not the top level of a git checkout: `specs/` sits at the project root, and Whetstone reads a
  repository from its root;
- the project is a harness (a `repo` entry at its root, directory or link) whose `repo/` is not a local clone of its
  own: a directory, not a link, holding a `.git` directory, not a link, that git sees as its own top level with its
  own git directory (the rules whetstone-core's repo.py applies);
- in Intent mode, a Spec Kit extension the workflow runs is not installed and enabled: grill (`speckit.grill.me`,
  run in the session) and critique (`speckit.critique.run`, a step of the workflow). Neither is part of Spec Kit or
  of Whetstone, so each is vetted and installed by the person (the whetstone-plan README says how). Design mode runs
  Spec Kit's own plan and tasks commands, and needs neither;
- Spec Kit's `git` extension is enabled, or `.specify/extensions.yml` registers a hook, not marked `enabled: false`,
  that Spec Kit's specify, plan or tasks command runs before or after itself. The git extension's hooks create or
  switch a branch and can commit; a planning run runs its own steps, and switches and commits nothing;
- the tool gate could not run: `TYPESAFE_API_KEY` is not set, or its stop limits in the planner config are not whole
  numbers of 1 or more. The gate asks the Decision API before every tool call a planning agent makes, and denies every
  call it cannot ask about.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate  # noqa: E402
import isolated_git  # noqa: E402

REGISTRY = Path(".specify/extensions/.registry")
HOOKS = Path(".specify/extensions.yml")
MOUNT = Path("repo")
# The extension that provides it, and the command the run needs from it, for each mode.
NEEDED = {"grill": "speckit.grill.me", "critique": "speckit.critique.run"}
MODES = {"intent": NEEDED, "design": {}}
# The hook events Spec Kit's specify, plan and tasks commands run.
LIFECYCLE = tuple(f"{when}_{command}" for command in ("specify", "plan", "tasks") for when in ("before", "after"))
_ISSUE = re.compile(r"[1-9][0-9]*")
_KEY = re.compile(r"""(?P<q>['"]?)(?P<key>[\w.-]+)(?P=q):(?:\s+(?P<value>.*))?""")


def _commands(registry: dict) -> set[str]:
    """Every command an enabled extension registered, for any integration."""
    found = set()
    for entry in (registry.get("extensions") or {}).values():
        if not isinstance(entry, dict) or entry.get("enabled") is False:
            continue
        for names in (entry.get("registered_commands") or {}).values():
            found.update(n for n in names if isinstance(n, str))
    return found


def _enabled(registry: dict, extension: str) -> bool:
    entry = (registry.get("extensions") or {}).get(extension)
    return isinstance(entry, dict) and entry.get("enabled") is not False


def _lines(text: str):
    """(indent, text) of each line that holds more than a comment."""
    for raw in text.splitlines():
        body = raw.strip()
        if body and not body.startswith("#"):
            yield len(raw) - len(raw.lstrip(" ")), body


def _key(body: str):
    """(key, value) of a `key: value` line, the value without a trailing comment; None for any other line."""
    found = _KEY.fullmatch(body)
    return (found["key"], (found["value"] or "").split(" #", 1)[0].strip()) if found else None


def live_hooks(text: str) -> list[str]:
    """`<event> (<extension>)` for each hook in extensions.yml at one of LIFECYCLE and not marked `enabled: false`.

    Read line by line, in the block style Spec Kit writes the file in, without PyYAML. A lifecycle event written
    another way counts as live, and only a bare `false` disables a hook: `'false'` is a string, which Spec Kit runs."""
    lines = list(_lines(text))
    start = next((i for i, (indent, body) in enumerate(lines)
                  if indent == 0 and (_key(body) or ("",))[0] == "hooks"), None)
    if start is None:
        return [f"{e} (unread)" for e in LIFECYCLE if e in text]
    inline = _key(lines[start][1])[1]
    if inline:
        return [] if inline == "{}" else [f"{e} (unread)" for e in LIFECYCLE if e in inline]
    found = []
    entries = []  # [event, extension, enabled] for each hook of a lifecycle event
    event = events_at = dash = fields = None
    for indent, body in lines[start + 1:]:
        if indent == 0:
            break
        events_at = indent if events_at is None else events_at
        if indent == events_at and not body.startswith("-"):
            pair = _key(body)
            event, dash, fields = (pair[0] if pair else None), None, None
            if event in LIFECYCLE and pair[1] not in ("", "[]"):
                found.append(f"{event} (unread)")
            continue
        if event not in LIFECYCLE:
            continue
        # A dash at the first dash's indent starts the event's next hook; its first field may share the line.
        if (body == "-" or body.startswith("- ")) and indent == (indent if dash is None else dash):
            dash = indent
            rest = body[1:].lstrip()
            entries.append([event, None, None])
            fields = indent + len(body) - len(rest) if rest else None
            if not rest:
                continue
            indent, body = fields, rest
        if not entries or entries[-1][0] != event:
            continue
        fields = indent if fields is None else fields
        pair = _key(body) if indent == fields else None
        if pair and pair[0] == "extension":
            entries[-1][1] = pair[1].strip("'\"")
        elif pair and pair[0] == "enabled":
            entries[-1][2] = pair[1]
    found += [f"{e} ({extension or 'no extension named'})" for e, extension, enabled in entries
              if enabled not in ("false", "False", "FALSE")]
    return found


def _first_line(text: str) -> str:
    return (text.strip().splitlines() or [""])[0][:200]


def harness_stops() -> list[str]:
    """Why `repo/` is not a local clone of its own; empty when it is."""
    fix = ("Next step: make `repo/` a local clone of the repository you plan for (`install.sh --plan --harness "
           "<repository>` sets one up), or, if this project is that repository, rename `repo/`.")
    if MOUNT.is_symlink():
        return [f"`repo` is a symbolic link, and a harness holds a local clone there. {fix}"]
    if not MOUNT.is_dir():
        return [f"`repo` is not a directory, and a harness holds a local clone there. {fix}"]
    dot_git = MOUNT / ".git"
    if dot_git.is_symlink() or not dot_git.is_dir():
        return [f"`repo/.git` is not a directory, so `repo/` is no local clone (a worktree, a submodule or a link is "
                f"not one). {fix}"]
    top = isolated_git.run("-C", str(MOUNT), "rev-parse", "--show-toplevel")
    common = isolated_git.run("-C", str(MOUNT), "rev-parse", "--git-common-dir")
    if top.returncode or common.returncode:
        return [f"`repo/` is not a usable git repository: {_first_line(top.stderr or common.stderr)}. {fix}"]
    if Path(top.stdout.strip()).resolve() != MOUNT.resolve():
        return [f"git sees `{top.stdout.strip()}` as the repository under `repo/`, not `repo/` itself. {fix}"]
    if (MOUNT / common.stdout.strip()).resolve() != dot_git.resolve():
        return [f"`repo/` shares its git directory with `{(MOUNT / common.stdout.strip()).resolve()}`. {fix}"]
    return []


def layout_stops() -> list[str]:
    """Why the project is not a checkout's top level, or is a harness whose `repo/` is not a clone of its own."""
    top = isolated_git.run("rev-parse", "--show-toplevel")
    if top.returncode:
        return [f"the project is not in a git checkout: {_first_line(top.stderr)}. Next step: plan at the top "
                "level of the repository's checkout, or of a harness."]
    if Path(top.stdout.strip()).resolve() != Path.cwd().resolve():
        return [f"the project `{Path.cwd()}` is below the top level of its git checkout, `{top.stdout.strip()}`. "
                "Next step: install planning at that top level, and plan there."]
    return harness_stops() if MOUNT.exists() or MOUNT.is_symlink() else []


def stops(issue: str, layout: list[str], registry: dict, hooks: str, needed: dict = NEEDED) -> list[str]:
    found = []
    if not _ISSUE.fullmatch(issue):
        found.append(f"the issue is `{issue}`, not an issue number as GitHub writes it. Next step: start the run "
                     "with the issue's number.")
    found += layout
    commands = _commands(registry)
    for extension, command in needed.items():
        if command not in commands:
            found.append(f"the `{extension}` extension is not installed and enabled here; the run needs its "
                         f"`{command}` command. Next step: vet it and install it as the whetstone-plan README says.")
    if _enabled(registry, "git"):
        found.append("Spec Kit's `git` extension is enabled here: its `before_specify` hook creates or switches a "
                     "branch, and its after-hooks can commit, but a planning run switches and commits nothing. Next "
                     "step: disable it while planning (`specify extension disable git`), and enable it afterwards.")
    live = live_hooks(hooks)
    if live:
        found.append(f"`{HOOKS}` registers hooks that Spec Kit's specify, plan or tasks command runs: "
                     f"{', '.join(live)}; a planning run runs its own steps and nothing else. Next step: disable "
                     f"each extension named while planning (`specify extension disable <id>`), or remove its hooks "
                     f"from `{HOOKS}`.")
    return found


def gate_stops() -> list[str]:
    """Why the tool gate could not judge the planning agents' calls; empty when it can."""
    found = []
    if not os.environ.get(gate.KEY_ENV):
        found.append(f"`{gate.KEY_ENV}` is not set: the tool gate asks the Decision API before every tool call a "
                     "planning agent makes, and without it denies them all. Next step: set it in the shell Claude "
                     "Code runs in, then start the run again.")
    try:
        gate.limits()
    except ValueError as exc:
        found.append(f"the tool gate's stop limits: {exc}. Next step: fix it, then resume the run.")
    return found


def main() -> None:
    mode = sys.argv[2] if len(sys.argv) == 3 else "intent"
    if len(sys.argv) not in (2, 3) or mode not in MODES:
        print("Usage: preflight.py <issue> [intent|design], run in the project as the planning workflows' first "
              "step. Next step: start the run with drive.py.", file=sys.stderr)
        sys.exit(2)
    try:
        registry = json.loads(REGISTRY.read_text()) if REGISTRY.is_file() else {}
        if not isinstance(registry, dict):
            raise ValueError(f"{REGISTRY} holds no JSON object")
        hooks = HOOKS.read_text(encoding="utf-8") if HOOKS.is_file() else ""
        found = stops(sys.argv[1], layout_stops(), registry, hooks, MODES[mode]) + gate_stops()
    except (OSError, ValueError) as exc:
        print(f"The planning preflight could not run: {type(exc).__name__}: {exc}. Next step: fix what it names, "
              "then resume the run.", file=sys.stderr)
        sys.exit(2)
    for stop in found:
        print(stop, file=sys.stderr)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()

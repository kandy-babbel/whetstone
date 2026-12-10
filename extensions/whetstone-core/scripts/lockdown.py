"""Whetstone's lockdown: the rules that keep agents away from everything the checker trusts.

Whetstone only reads a repository. Its agents run in Claude Code's default permission mode with no allow rule of
Whetstone's and deny rules on the whole working directory and your home directory (the flags in
SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS, checked by `agent_flag_errors`, which accepts no flag and no settings key but the
ones Whetstone sets); they answer on standard output, which Spec Kit stores in the run state. Before every tool call,
the tool gate (gate.py, a hook in the flags) denies a file-tool write outside the agent's folder, asks the Decision API
whether the permission of an agent it knows allows any other call, and grants or denies it. Of the settings files
`--setting-sources` picks from, Claude Code reads only the project's .claude/settings.json, whose hooks run beside the
gate (managed settings, which your organization may set, load too, unchecked); `settings_source_errors` refuses the keys
in it that would widen what agents reach. The deterministic steps execute nothing from the repository: they run with
Python isolated (`python3 -I`, `uv run --isolated --no-config --no-project`), call git apart from your environment
(`git_cmd`, `git_env`: see GIT_ENV), and show agent text to people only through `clean_text`. Standard library only, so
the claim check can import it under plain python3.
"""
from __future__ import annotations

import json, os, re, shlex, subprocess, sys, unicodedata
from pathlib import Path

ENV = "SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS"
EXECUTABLE_ENV = "SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE"
PROTECTED = (".claude", ".specify")  # what agents are launched from; must equal HEAD when a run starts
# Deny rules win over the gate's allow and over any allow rule a merged settings file adds. `Edit(./**)`: the whole
# working directory. `Edit(~/**)`: your home directory. `WebFetch` and `WebSearch`: the web.
REQUIRED_DENY = ("Edit(./**)", "Edit(~/**)", "WebFetch", "WebSearch")
# The run's TMPDIR, the one place the agents' permission lets them write: readers and judges draft their answers there
# for the self-check. The gate grants those writes; no allow rule does.
TMPDIR_PATTERN = re.compile(r"/tmp/whet\.[^/]+/?")  # mktemp -d /tmp/whet.XXXXXX
REQUIRED_CLAUDE_MD_EXCLUDES = ("**/CLAUDE.md", "**/CLAUDE.local.md")
# The only flags the agents may get, and whether each takes a value. Any other flag is refused: --add-dir,
# --allowedTools, --mcp-config, --plugin-dir and --permission-prompt-tool would each widen what an agent may do.
FLAGS = {"--permission-mode": True, "--no-session-persistence": False, "--strict-mcp-config": False,
         "--output-format": True, "--settings": True, "--setting-sources": True}
# Of the sources this picks from, Claude Code reads the project's settings file only: Whetstone's agents are the
# project's skills, which it loads only with that source. Your own settings file and the project's local one are not
# read; managed settings load too, unchecked.
SETTING_SOURCES = "project"
REQUIRED_FLAGS = ("--no-session-persistence", "--strict-mcp-config")
FORBIDDEN_FLAGS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions")
# The only permission mode: in it, Claude Code denies an agent's call that nothing allows, a read in the project aside,
# so the gate's `allow` is what lets a call run.
# disableAutoMode and disableBypassPermissionsMode make Claude Code itself refuse both other modes, whatever a settings
# file sets as the default mode.
MODE = "default"
DISABLE = "disable"
PYC_ENV = "PYTHONPYCACHEPREFIX"  # where Python keeps compiled files: never inside the tree it imports from
# The tool gate, as hooks. disableAllHooks false in the flags wins over the project file's value, so that file cannot
# turn the gate off; a failure or a hang of gate.py blocks the call. A mode that skips hooks (bare, safe) leaves an
# agent without the gate: runstate takes no answer from an agent the gate did not record (one that has Bash without
# hooks could fake that record). The project file's own hooks
# run beside it; a deny from any hook wins over the gate's allow.
GATE = 'python3 -I -B "$CLAUDE_PROJECT_DIR"/.specify/extensions/whetstone-core/scripts/gate.py agent'
HOOKS = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": f"{GATE} UserPromptSubmit", "timeout": 30}]}],
         "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": f"{GATE} PreToolUse", "timeout": 60,
                                                    "onFailure": "block"}]}]}
# pr-review-toolkit, which the reviewer runs, is enabled here, since your own settings, where you enabled it, are not
# read. Its id names the marketplace you installed it from.
PLUGIN = re.compile(r"pr-review-toolkit@[A-Za-z0-9._-]+")
DEFAULT_PLUGIN = "pr-review-toolkit@claude-plugins-official"


def review_plugin() -> str:
    """pr-review-toolkit's id as your own settings enable it; the official marketplace's when they do not."""
    path = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
    try:
        enabled = json.loads(path.read_text()).get("enabledPlugins")
    except (OSError, ValueError, AttributeError):
        enabled = None
    found = [k for k, v in enabled.items() if PLUGIN.fullmatch(k) and v is True] if isinstance(enabled, dict) else []
    return found[0] if len(found) == 1 else DEFAULT_PLUGIN


SETTINGS = {"disableAllHooks": False, "hooks": HOOKS, "enabledPlugins": {review_plugin(): True},
            "disableAutoMode": DISABLE, "claudeMdExcludes": list(REQUIRED_CLAUDE_MD_EXCLUDES),
            "permissions": {"deny": list(REQUIRED_DENY), "disableBypassPermissionsMode": DISABLE}}
SETTINGS_JSON = json.dumps(SETTINGS, separators=(",", ":"))
EXTRA_ARGS = (f"--setting-sources {SETTING_SOURCES} --permission-mode {MODE} --no-session-persistence "
              f"--strict-mcp-config --output-format json --settings '{SETTINGS_JSON}'")
REEXPORT = f'export {ENV}="$(python3 -I -B .specify/extensions/whetstone-core/scripts/lockdown.py flags)"'

# Keys in the project's settings that would widen what agents reach. They merge with the flags (or, for a key the
# flags do not set, apply as they are), so the flags cannot take them back.
WIDENING = (("permissions.additionalDirectories", "gives the agents directories outside the working directory"),)

# git, as the trusted steps call it: no user or system configuration or attributes, no hooks, no file system monitor,
# and none of the caller's GIT_* variables, which can point git at another repository or add configuration. Your own
# ignore rules stay: `core.excludesFile` as your config sets it, or else git's default per-user ignore file, so a file
# your git ignores is ignored here too. Replace refs and grafts are ignored: anyone who can write the reviewed clone's
# .git/refs or .git/info could otherwise substitute the blobs in the diff the agents review, or move the merge-base.
# With GIT_GRAFT_FILE set, git prints a deprecation hint on every command that reads a commit; it is turned off, so an
# error built from git's first line shows the error. The repository's own .git/config still applies.
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_GRAFT_FILE": "/dev/null"}
GIT_OPTS = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.attributesFile=/dev/null",
            "-c", "advice.addEmbeddedRepo=false", "-c", "advice.graftFileDeprecated=false")


def _caller_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def person_excludes() -> tuple[str, ...]:
    """`-c core.excludesFile=<yours>` when your git config sets one; with none set, git's default per-user ignore file
    applies anyway. It is read from your config, GIT_CONFIG_GLOBAL included; `git config` reads configuration and runs
    nothing. Exits when git cannot read it: without your ignore rules, files you ignore would count as changes."""
    done = subprocess.run(["git", "config", "--path", "--get", "core.excludesFile"], capture_output=True, text=True,
                          env={**_caller_env(), **{k: v for k, v in os.environ.items() if k == "GIT_CONFIG_GLOBAL"}})
    if done.returncode not in (0, 1):  # 1: not set
        sys.exit(f"git could not read your core.excludesFile: {done.stderr.strip()[:300]}. Next step: fix your git "
                 "config, then run this again.")
    path = done.stdout.strip() if done.returncode == 0 else ""
    return ("-c", f"core.excludesFile={path}") if path else ()


def git_cmd(*args: str) -> list[str]:
    return ["git", *GIT_OPTS, *person_excludes(), *args]


def git_env(extra: dict | None = None) -> dict:
    return {**_caller_env(), **GIT_ENV, **(extra or {})}


def git(*args: str, env: dict | None = None) -> str:
    return subprocess.run(git_cmd(*args), check=True, capture_output=True, text=True, env=git_env(env)).stdout.strip()


def _parse_flags(tokens: list[str]) -> tuple[dict[str, list], list[str]]:
    """The values each flag Whetstone sets was given, read as Claude Code's parser reads them (`--flag value` or
    `--flag=value`), and an error for every other token."""
    values, errors, i = {f: [] for f in FLAGS}, [], 0
    while i < len(tokens):
        t = tokens[i]
        name, eq, inline = t.partition("=") if t.startswith("--") else (t, "", "")
        if name in FLAGS:
            if not FLAGS[name]:
                values[name].append(None)
                if eq:
                    errors.append(f"{ENV}: {name} takes no value")
            elif eq:
                values[name].append(inline)
            elif i + 1 < len(tokens):
                i += 1
                values[name].append(tokens[i])
            else:
                errors.append(f"{ENV}: {name} has no value")
        elif name in FORBIDDEN_FLAGS:
            errors.append(f"{ENV} contains {name}")
        elif t.startswith("-"):
            errors.append(f"{ENV} contains {name}, which is not a flag Whetstone sets")
        else:
            errors.append(f"{ENV} contains {t[:80]!r}, which is not the value of a flag Whetstone sets")
        i += 1
    return values, errors


def settings_errors(s) -> list[str]:
    """Why an inline --settings value is not the one Whetstone sets: a key it does not set, or a required value
    missing. Extra deny rules are accepted; every other key is refused."""
    if not isinstance(s, dict):
        return ["--settings must be a JSON object"]
    errors = [f"--settings {k} is not a key Whetstone sets" for k in s if k not in SETTINGS]
    if isinstance(s.get("permissions"), dict):
        errors += [f"--settings permissions.{k} is not a key Whetstone sets" for k in s["permissions"]
                   if k not in SETTINGS["permissions"]]
    if s.get("disableAllHooks") is not False:
        errors.append("--settings must set disableAllHooks to false: the tool gate runs as a hook")
    if s.get("hooks") != HOOKS:
        errors.append("--settings hooks must be exactly the tool gate's, as `lockdown.py flags` prints them")
    plugins = s.get("enabledPlugins")
    if not (isinstance(plugins, dict) and len(plugins) == 1
            and all(PLUGIN.fullmatch(k) and v is True for k, v in plugins.items())):
        errors.append("--settings enabledPlugins must enable pr-review-toolkit and nothing else")
    if s.get("disableAutoMode") != DISABLE:
        errors.append(f'--settings must set disableAutoMode to "{DISABLE}"')
    excludes = s.get("claudeMdExcludes") or []
    if not isinstance(excludes, list) or any(e not in excludes for e in REQUIRED_CLAUDE_MD_EXCLUDES):
        errors.append(f"--settings claudeMdExcludes must include {list(REQUIRED_CLAUDE_MD_EXCLUDES)}")
    perms = s.get("permissions") if isinstance(s.get("permissions"), dict) else {}
    if perms.get("disableBypassPermissionsMode") != DISABLE:
        errors.append(f'--settings must set permissions.disableBypassPermissionsMode to "{DISABLE}"')
    deny = perms.get("deny") if isinstance(perms.get("deny"), list) else []
    missing = [d for d in REQUIRED_DENY if d not in deny]
    if missing:
        errors.append(f"--settings permissions.deny must include {missing}")
    return errors


def agent_flag_errors(value: str | None = None, executable: str | None = None) -> list[str]:
    """Why the flags Spec Kit passes to every agent do not lock it down; empty when they do. Only the flags and the
    settings keys Whetstone sets are accepted, each with the value it sets (deny rules may be added)."""
    raw = os.environ.get(ENV, "") if value is None else value
    exe = os.environ.get(EXECUTABLE_ENV) if executable is None else executable
    errors = []
    if exe:
        errors.append(f"{EXECUTABLE_ENV} is set; it would replace the claude program the agents run as; unset it")
    try:
        tokens = shlex.split(raw)  # as Spec Kit splits them
    except ValueError as e:
        return errors + [f"{ENV} is not parseable: {e}; {REEXPORT}"]
    values, found = _parse_flags(tokens)
    if values["--setting-sources"] != [SETTING_SOURCES]:
        found.append(f"{ENV} must contain --setting-sources {SETTING_SOURCES} exactly once, so Claude Code reads none "
                     "of your own settings files")
    modes = values["--permission-mode"]
    if modes != [MODE]:
        found.append(f"{ENV} must contain --permission-mode {MODE} exactly once; found {modes or 'none'}")
    found += [f"{ENV} must contain {flag}" for flag in REQUIRED_FLAGS if not values[flag]]
    if values["--output-format"] != ["json"]:
        found.append(f"{ENV} must contain --output-format json, once")
    settings = values["--settings"]
    if len(settings) != 1:
        found.append(f"{ENV} must contain exactly one --settings with inline JSON; found {len(settings)}")
    else:
        try:
            found += settings_errors(json.loads(settings[0]))
        except ValueError:
            found.append("--settings must be inline JSON (a settings file in the repository could be edited)")
    return errors + (found + [f"export the flags Whetstone sets: {REEXPORT}"] if found else [])


def _setting(doc, dotted: str):
    for key in dotted.split("."):
        doc = doc.get(key) if isinstance(doc, dict) else None
    return doc


def settings_files() -> list[Path]:
    """The project's settings file, the one settings file of those --setting-sources picks that Claude Code merges with
    the flags' inline settings. Managed settings load too; they are not checked here."""
    return [Path(".claude/settings.json")]


def settings_source_errors() -> list[str]:
    """Why the project's settings file would widen what the agents reach; empty when it would not. List settings
    merge, so the flags cannot take these back: a deny rule outranks an allow rule, but not a directory added to the
    working directories."""
    errors = []
    for path in settings_files():
        try:
            doc = json.loads(path.read_text())
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:
            errors.append(f"{path} cannot be read as JSON ({str(e)[:120]}), so Whetstone cannot tell what it allows; "
                          "fix or remove it")
            continue
        for key, why in WIDENING:
            if _setting(doc, key) not in (None, False, [], {}, 0, ""):
                errors.append(f"{path} sets {key}, which {why}; remove it from that file")
    return errors


def pyc_errors() -> list[str]:
    """Python must keep compiled files away from the tree: a planted .pyc next to a script would run in its place."""
    raw = os.environ.get(PYC_ENV)
    if not raw:
        return [f"{PYC_ENV} is not set; export {PYC_ENV}=$HOME/.cache/whetstone-pyc"]
    p = Path(raw)
    if not p.is_absolute():
        return [f"{PYC_ENV} must be an absolute path"]
    inside = [str(Path(d).resolve()) for d in (".", os.environ.get("TMPDIR", "")) if d]
    if any(str(p.resolve()) == d or str(p.resolve()).startswith(d + os.sep) for d in inside):
        return [f"{PYC_ENV} ({raw}) must lie outside the working directory and TMPDIR"]
    return []


def tmpdir_errors(*, fresh: bool = False) -> list[str]:
    """TMPDIR must be a private directory: agents can write it, so it is one per run, and nothing is read back from
    it."""
    raw = os.environ.get("TMPDIR")
    if not raw:
        return ["TMPDIR is not set; run Whetstone with a fresh one: TMPDIR=$(mktemp -d /tmp/whet.XXXXXX)"]
    p = Path(raw)
    if not p.is_absolute() or not p.is_dir():
        return [f"TMPDIR {raw} is not an absolute path to a directory"]
    if not TMPDIR_PATTERN.fullmatch(raw) or p.is_symlink():
        return [f"TMPDIR {raw} must be a directory /tmp/whet.XXXXXX, the only place the agents may write their drafts; "
                "run Whetstone with TMPDIR=$(mktemp -d /tmp/whet.XXXXXX)"]
    if fresh and any(p.iterdir()):
        return [f"TMPDIR {raw} is not empty; give each run a fresh one: TMPDIR=$(mktemp -d /tmp/whet.XXXXXX)"]
    return []


_IGNORED_OK = (".specify/workflows/runs/", "/.cache/", ".specify/.")


def _compiled(path: str) -> bool:
    return path.endswith(".pyc") or "/__pycache__/" in path or path.endswith("/__pycache__")


def integrity_errors() -> list[str]:
    """Why .claude/ and .specify/ (the skills, workflows and scripts agents and steps run from) are not exactly what
    HEAD records: a modified, untracked or ignored file there, except Spec Kit's own run state and caches. Compiled
    Python is refused even when tracked: Python would run it in place of the script next to it."""
    r = subprocess.run(git_cmd("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching",
                               "--", *PROTECTED), capture_output=True, env=git_env())
    if r.returncode != 0:
        return [f"git status failed: {r.stderr.decode(errors='replace').strip()[:200]}"]
    tracked = subprocess.run(git_cmd("ls-files", "-z", "--", *PROTECTED), capture_output=True, env=git_env())
    compiled = [p for p in tracked.stdout.decode("utf-8", "surrogateescape").split("\0") if p and _compiled(p)]
    if compiled:
        return [f"compiled Python is committed under {' and '.join(PROTECTED)}; remove it: {compiled[:8]}"]
    bad = []
    for entry in r.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code == "!!" and not _compiled(path) and (path.startswith(_IGNORED_OK[0])
                                                    or any(m in path for m in _IGNORED_OK[1:])):
            continue
        # Your own sessions' settings, where the planner puts their tool gate: the agents' --setting-sources leaves
        # them unread.
        if path == ".claude/settings.local.json":
            continue
        # Claude Code itself creates this folder, empty, in every project it runs in; anything inside it counts.
        if path == ".claude/.cc-writes/" and Path(path).is_dir() and not any(Path(path).iterdir()):
            continue
        bad.append(f"{code.strip() or 'M'} {path}")
    if bad:
        hint = (" (compiled Python under these directories is never allowed: export "
                f"{PYC_ENV} as the README says, then delete it)" if any(_compiled(b) for b in bad) else "")
        return [f"{' and '.join(PROTECTED)} differ from HEAD; commit or remove these first: {bad[:8]}{hint}"]
    return []


def clean_text(text, cap: int = 240) -> str:
    """Agent text made safe to show a person: control, format and separator characters out, one line, capped."""
    kept = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn") else ch
                   for ch in str(text))
    kept = " ".join(kept.split())
    return kept if len(kept) <= cap else kept[:cap - 1] + "…"


if __name__ == "__main__":
    # `python3 -I -B lockdown.py flags` prints the value of SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS, for a shell or an
    # agent that cannot paste the README's line (an agent's shell refuses JSON in a heredoc). `check` runs the checks
    # of `setup` that do not depend on the run's own exports: .claude/ and .specify/ equal to HEAD, and no project
    # settings file that widens what agents may do. It prints one line per problem and exits 1 when it finds any.
    import sys
    if sys.argv[1:] == ["flags"]:
        print(EXTRA_ARGS)
    elif sys.argv[1:] == ["check"]:
        problems = integrity_errors() + settings_source_errors()
        for p in problems:
            print(clean_text(p, 600))
        sys.exit(1 if problems else 0)
    else:
        print("usage: python3 -I -B lockdown.py flags | check", file=sys.stderr)
        sys.exit(2)

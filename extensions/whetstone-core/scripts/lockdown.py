"""Whetstone's lockdown: the rules that keep agents away from everything the checker trusts.

Whetstone only reads a repository. Its agents run in Claude Code's sandbox with the whole working directory
read-only (the flags in SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS, checked by `agent_flag_errors`, which accepts no flag
and no settings key but the ones Whetstone sets); they answer on standard output, which Spec Kit stores in the run
state. Before every tool call, the tool gate (gate.py, a hook in the flags) asks the Decision API whether the agent's
permission allows it. Of the settings files `--setting-sources` picks from, Claude Code reads only the project's
.claude/settings.json, whose hooks run beside the gate (managed settings, which your organization may set, load too,
unchecked); list settings merge across it and the flags, so
`settings_source_errors` refuses the keys in it that would let agents write more. The deterministic steps execute
nothing from the repository: they run with Python isolated (`python3 -I`, `uv run --isolated --no-config
--no-project`), call git apart from your environment (`git_cmd`, `git_env`: see GIT_ENV), and show agent text to
people only through `clean_text`. Standard library only, so the claim check can import it under plain python3.
"""
from __future__ import annotations

import json, os, re, shlex, shutil, subprocess, sys, unicodedata
from pathlib import Path

ENV = "SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS"
EXECUTABLE_ENV = "SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE"
TMPDIR_MAX = 60  # bytes; the sandbox puts a unix socket under TMPDIR, and a socket path is limited to 108 bytes
PROTECTED = (".claude", ".specify")  # what agents are launched from; must equal HEAD when a run starts
# Deny rules hold whatever a merged settings file allows. `Edit(./**)`: the whole working directory (`Edit(**)` does
# not make the sandbox mount it read-only). `Edit(~/**)`: your home directory, against a write rule or path the
# project's settings file adds. `WebFetch(domain:*)` puts every host on the sandbox's denied list too, which no allowed domain lifts;
# `WebSearch` is Claude Code's own search.
REQUIRED_DENY = ("Edit(./**)", "Edit(~/**)", "WebFetch(domain:*)", "WebSearch")
# The one place the agents' file tools may write: the run's TMPDIR, where readers and judges draft their answers for
# the self-check. The shell refuses JSON in a heredoc (a brace next to a quote), so the Write tool is the only way to
# make a draft. Claude Code checks the rule at a path's real location, so a link planted there cannot lead elsewhere.
REQUIRED_ALLOW = "Edit(//tmp/whet.*/**)"
TMPDIR_PATTERN = re.compile(r"/tmp/whet\.[^/]+/?")  # what REQUIRED_ALLOW covers: mktemp -d /tmp/whet.XXXXXX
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
FORBIDDEN_FLAGS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "--dangerously-disable-sandbox")
# The only permission mode. Auto mode is refused: with writes and the network closed nothing is left for its
# classifier to judge, and it would open hosts per command. disableAutoMode and disableBypassPermissionsMode make
# Claude Code itself refuse both, whatever a settings file sets as the default mode.
MODE = "acceptEdits"
DISABLE = "disable"
PYC_ENV = "PYTHONPYCACHEPREFIX"  # where Python keeps compiled files: never inside the tree it imports from
# The tool gate, as hooks. disableAllHooks false in the flags wins over the project file's value, so the gate always
# runs; a failure or a hang of gate.py blocks the call. The project file's own hooks run beside it.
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


# autoAllowBashIfSandboxed: a command runs without a permission prompt because the sandbox confines it. Without it
# (Claude Code 2.1.329 and later) every command of a `claude -p` agent is refused for want of a prompt.
SETTINGS = {"sandbox": {"enabled": True, "allowUnsandboxedCommands": False, "failIfUnavailable": True,
                        "autoAllowBashIfSandboxed": True},
            "disableAllHooks": False, "hooks": HOOKS, "enabledPlugins": {review_plugin(): True},
            "disableAutoMode": DISABLE, "claudeMdExcludes": list(REQUIRED_CLAUDE_MD_EXCLUDES),
            "permissions": {"allow": [REQUIRED_ALLOW], "deny": list(REQUIRED_DENY),
                            "disableBypassPermissionsMode": DISABLE}}
SETTINGS_JSON = json.dumps(SETTINGS, separators=(",", ":"))
EXTRA_ARGS = (f"--setting-sources {SETTING_SOURCES} --permission-mode {MODE} --no-session-persistence "
              f"--strict-mcp-config --output-format json --settings '{SETTINGS_JSON}'")
REEXPORT = f'export {ENV}="$(python3 -I -B .specify/extensions/whetstone-core/scripts/lockdown.py flags)"'

# Keys in the project's settings that would let agents write, or reach, more than the flags allow. They merge with
# the flags (or, for a key the flags do not set, apply as they are), so the flags cannot take them back.
WIDENING = (("permissions.additionalDirectories", "gives the agents directories outside the working directory"),)
# The sandbox's settings a settings file may set: the four the flags set, whose values win over a file's, and those
# that can only narrow the sandbox. allowedDomains opens no host: WebFetch(domain:*) puts every host on the denied
# list, which no allowed domain lifts. Every other sandbox setting is refused, so a setting Claude Code adds later is
# refused until it is known not to widen what a sandboxed command reaches.
SANDBOX_ALLOWED = frozenset({
    "sandbox.enabled", "sandbox.failIfUnavailable", "sandbox.allowUnsandboxedCommands",
    "sandbox.autoAllowBashIfSandboxed", "sandbox.filesystem.denyRead", "sandbox.filesystem.denyWrite",
    "sandbox.filesystem.allowManagedReadPathsOnly", "sandbox.network.deniedDomains", "sandbox.network.strictAllowlist",
    "sandbox.network.allowManagedDomainsOnly", "sandbox.network.allowedDomains"})
_WRITE_RULE = re.compile(r"\s*(Edit|Write|NotebookEdit)\s*(\(.*)?", re.S)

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
    for section in ("sandbox", "permissions"):
        if isinstance(s.get(section), dict):
            errors += [f"--settings {section}.{k} is not a key Whetstone sets" for k in s[section]
                       if k not in SETTINGS[section]]
    sandbox = s.get("sandbox")
    if not isinstance(sandbox, dict) or sandbox.get("enabled") is not True:
        errors.append("--settings must set sandbox.enabled to true")
    else:
        if sandbox.get("allowUnsandboxedCommands") is not False:
            errors.append("--settings must set sandbox.allowUnsandboxedCommands to false")
        if sandbox.get("failIfUnavailable") is not True:
            errors.append("--settings must set sandbox.failIfUnavailable to true (without it, an agent whose sandbox "
                          "cannot start runs with no sandbox at all)")
        if sandbox.get("autoAllowBashIfSandboxed") is not True:
            errors.append("--settings must set sandbox.autoAllowBashIfSandboxed to true (without it, no command an "
                          "agent runs is allowed)")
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
    if perms.get("allow") != [REQUIRED_ALLOW]:
        errors.append(f"--settings permissions.allow must be exactly [\"{REQUIRED_ALLOW}\"] (the agents' drafts go "
                      f"there); found {perms.get('allow')}")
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


def _leaves(doc: dict, prefix: str):
    """Each setting under `prefix`, as its dotted key and value; an object is walked into."""
    for key, value in doc.items():
        if isinstance(value, dict) and value:
            yield from _leaves(value, f"{prefix}.{key}")
        else:
            yield f"{prefix}.{key}", value


def settings_files() -> list[Path]:
    """The project's settings file, the one settings file of those --setting-sources picks that Claude Code merges with
    the flags' inline settings. Managed settings load too; they are not checked here."""
    return [Path(".claude/settings.json")]


def settings_source_errors() -> list[str]:
    """Why the project's settings file would let the agents write, or reach, more than the flags allow; empty when it
    would not. List settings merge, so the flags cannot take these back: a deny rule outranks an
    allow rule, but not a write path, an excluded command, or a directory added to the working directories."""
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
        sandbox = _setting(doc, "sandbox")
        for key, value in _leaves(sandbox, "sandbox") if isinstance(sandbox, dict) else ():
            # Any value, false included: a setting not on the list may widen the sandbox when it is false.
            if key not in SANDBOX_ALLOWED and value not in (None, [], {}):
                errors.append(f"{path} sets {key}, a sandbox setting a review allows only when it narrows the sandbox; "
                              "remove it from that file")
        allow = _setting(doc, "permissions.allow")
        for rule in allow if isinstance(allow, list) else []:
            if isinstance(rule, str) and _WRITE_RULE.fullmatch(rule) and rule != REQUIRED_ALLOW:
                errors.append(f"{path} allows {rule}, which would let the agents write there; remove it from that file")
    return errors


def remove_leaked(paths) -> None:
    """Remove what an agent managed to create at these paths: a real directory with everything in it, anything else
    (a file, a link, a dangling link) by unlinking it. A link is never followed, so its target is left alone."""
    for p in paths:
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        elif os.path.lexists(p):
            os.unlink(p)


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
    """TMPDIR must be a short private directory: agents can write it, so it is one per run, and nothing is read back
    from it but the canary's proof that its script ran."""
    raw = os.environ.get("TMPDIR")
    if not raw:
        return ["TMPDIR is not set; run Whetstone with a fresh one: TMPDIR=$(mktemp -d /tmp/whet.XXXXXX)"]
    if len(raw.encode()) > TMPDIR_MAX:
        return [f"TMPDIR is longer than {TMPDIR_MAX} bytes ({raw}); the agents' sandbox needs a short one"]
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

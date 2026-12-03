"""git as the planner's own steps call it. Standard library only.

No user or system configuration or attributes, no hooks, no file system monitor, no replace refs or grafts, and none
of the caller's `GIT_*` variables, which can point git at another repository or add configuration. So neither a config
file nor a ref someone planted changes what git answers; the repository's own .git/config still applies. Your own
ignore rules stay: `core.excludesFile` as your config sets it, or else git's default per-user ignore file, so a file
your git ignores is ignored here too. The planner installs apart from whetstone-core, so it carries its own copy of
core's rules (lockdown.py); a test keeps the two, and install.sh's, the same.
"""
from __future__ import annotations

import os
import subprocess
import sys

ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
       "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null"}
# With GIT_GRAFT_FILE set, git prints a deprecation hint on every command that reads a commit; off, so an error message
# built from git's stderr shows the error.
OPTS = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.attributesFile=/dev/null",
        "-c", "advice.graftFileDeprecated=false")


def _caller_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def env() -> dict:
    return {**_caller_env(), **ENV}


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


def run(*args: str) -> subprocess.CompletedProcess:
    """git with the rules above, in the working directory; output as text, git's exit status left to the caller."""
    return subprocess.run(["git", *OPTS, *person_excludes(), *args], capture_output=True, text=True, env=env())


def raw(*args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """As run(), with bytes in and out: paths and file contents need not be text."""
    return subprocess.run(["git", *OPTS, *person_excludes(), *args], input=stdin, capture_output=True, env=env())

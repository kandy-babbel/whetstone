"""git as the planner's own steps call it. Standard library only.

No user or system configuration, no hooks, no file system monitor, and no replace refs or grafts, so neither a config
file nor a ref someone planted changes what git answers. The caller's `GIT_*` variables are dropped too: they can point
git at another repository or add configuration. The planner installs apart from whetstone-core, so it carries its own
copy of core's rules.
"""
from __future__ import annotations

import os
import subprocess

ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
       "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null"}
# With GIT_GRAFT_FILE set, git prints a deprecation hint on every command that reads a commit; off, so an error message
# built from git's stderr shows the error.
OPTS = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "advice.graftFileDeprecated=false")


def env() -> dict:
    return {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **ENV}


def run(*args: str) -> subprocess.CompletedProcess:
    """git with the rules above, in the working directory; output as text, git's exit status left to the caller."""
    return subprocess.run(["git", *OPTS, *args], capture_output=True, text=True, env=env())


def raw(*args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """As run(), with bytes in and out: paths and file contents need not be text."""
    return subprocess.run(["git", *OPTS, *args], input=stdin, capture_output=True, env=env())

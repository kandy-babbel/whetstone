"""Throwaway git repositories and Whetstone projects for the core tests. git here ignores the user's and the
system's configuration, as Whetstone's own git does."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from paths import EXTENSION, REPO

GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
             "GIT_NO_REPLACE_OBJECTS", "GIT_GRAFT_FILE"):
    GIT_ENV.pop(name, None)
IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false")


def git(cwd, *args) -> str:
    return subprocess.run(["git", *IDENTITY, *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def write(root, files: dict) -> None:
    for name, text in files.items():
        p = Path(root) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def commit(cwd, message: str, files: dict | None = None) -> str:
    write(cwd, files or {})
    git(cwd, "add", "-A")
    git(cwd, "commit", "-q", "--allow-empty", "-m", message)
    return git(cwd, "rev-parse", "HEAD")


def init(path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    return path


def install(project, *extensions: str) -> None:
    """Copy whetstone-core (and the other extensions named) into project/.specify/extensions/, as Spec Kit would."""
    for ext in ("whetstone-core", *extensions):
        src = EXTENSION if ext == "whetstone-core" else REPO / "extensions" / ext
        shutil.copytree(src, Path(project) / ".specify" / "extensions" / ext,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def tmpdir(test) -> Path:
    """A fresh run TMPDIR, /tmp/whet.XXXXXXXX as the lockdown requires, removed after the test."""
    d = Path(tempfile.mkdtemp(prefix="whet.", dir="/tmp"))
    test.addCleanup(shutil.rmtree, d, True)
    return d


def tempdir(test) -> Path:
    d = Path(tempfile.mkdtemp(prefix="whetstone-test."))
    test.addCleanup(shutil.rmtree, d, True)
    return d.resolve()

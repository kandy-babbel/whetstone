"""The clone a builder agent works in: where it lives, how it is made, what the agent changed in it, and the commit of
that. Imported by build.py, which puts the planner's scripts on the path.

The agent can write anything in the clone, its `.git/` included, so nothing it left there is trusted:
- `create` keeps a copy of the git directory as it was made, `trusted.git`, beside the clone and not in it. What the
  agent changed, the diff of it and the commit are read from and made in that copy: an object, a commit-graph, a pack
  or a config planted in the clone's own `.git/` changes none of them.
- Nothing is written into the clone's own `.git/` either, where a link or a hard link the agent left would carry the
  write elsewhere: `settle` takes it away and puts a copy of the trusted one in its place.
- `snapshot` and `moved` read the clone's own git state as files and run no git.
- What changed is read through an index made new from HEAD each time, never the clone's own: a file marked
  `skip-worktree` or `assume-unchanged` there is seen all the same.
- git is told where its git directory is, so it never looks for one in a folder above.
A file git ignores is no part of the change and is not committed, and `ignored` names it; in a folder the builder may
never change, it is a problem all the same. One set of rules says what git ignores, for the builder's git and for the
checks: the repository's .gitignore files, and the person's own rules as they were when the clone was made.

Every stop is a `Stop`: lines that each name their next step, and the exit status.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import isolated_git
import lane

# What the builder may never change, besides the ADR folders, from the clone's top level.
PROTECTED = ("specs", ".specify", ".claude", ".review", ".whetstone", ".gitmodules")
RESUME = "Next step: resume, which puts it back."
HOW = {"A": "added", "D": "removed"}
LINK, SUBMODULE = "120000", "160000"
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# The files of a git directory that change what git reads or runs, besides everything in the folders.
_STATE_FILES = ("config", "config.worktree", "commondir", "shallow")
_STATE_FOLDERS = ("info", "hooks", "objects/info")
# Of the variables git counts as one repository's, those that hold configuration, which is the person's.
_CONFIGURATION = {"GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"}
# What a stop says to do once its cause is gone. Inside a run of a story, `build.py` sets it to the resume command.
AGAIN = contextvars.ContextVar("again", default="run this again")


class Stop(Exception):
    """Lines to print, each naming its next step, and the exit status: 1 a problem found, 2 it cannot run. `why` is
    what went wrong alone, for a caller that has another next step."""

    def __init__(self, code: int, *lines: str, why: str | None = None):
        super().__init__("\n".join(lines))
        self.code, self.lines, self.why = code, lines, why or " ".join(lines)


def _shown(path: str) -> str:
    """A path on one line, whatever its name holds."""
    return path if path.isprintable() else ascii(path)


# Where it lives

def home(env) -> Path:
    """The folder of every build's state. As the XDG specification says, a relative XDG_STATE_HOME does not count."""
    state = env.get("XDG_STATE_HOME") or ""
    base = Path(state) if os.path.isabs(state) else Path(env.get("HOME") or Path.home()) / ".local" / "state"
    return base / "whetstone" / "build"


def project_folder(env) -> Path:
    """The folder of this project's builds, outside the project, so that no tool of the repository finds it."""
    project = Path.cwd().resolve()
    folder = home(env) / f"{project.name}-{hashlib.sha256(os.fsencode(project)).hexdigest()[:12]}"
    if folder.resolve().is_relative_to(project):
        raise Stop(2, f"`{folder}`, where builds are kept, is inside this project. Next step: set XDG_STATE_HOME to "
                      "a folder outside it.")
    return folder


# How it is made

# The two ways git is run here. Each stops when git exits with a status that is not `ok`, saying `what` it could not do:
# that git could not read something is never taken for an answer about what is there.

def _run(*args: str, what: str, ok=(0,), code: int = 2, stdin: bytes | None = None,
         index: Path | None = None) -> subprocess.CompletedProcess:
    """git with isolated_git's rules, and an index of its own when one is given."""
    # A partial clone's missing objects are `complete`'s to fetch, with the person's git: none of these calls may.
    env = isolated_git.env() | {"GIT_NO_LAZY_FETCH": "1"} | ({"GIT_INDEX_FILE": str(index)} if index else {})
    return _checked(subprocess.run(["git", *isolated_git.OPTS, *args], input=stdin, capture_output=True, env=env),
                    what, ok, code)


@functools.cache
def _of_one_repository() -> frozenset[str]:
    """The variables that say which repository git works in, as git itself lists them."""
    listed = _run("rev-parse", "--local-env-vars", what="list its variables").stdout.decode("ascii").split()
    return frozenset(listed) - _CONFIGURATION


def _persons_git(source: Path, *args: str, what: str, ok=(0,),
                 stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """git in `source` as the person runs it, with their config and environment and not isolated_git's: only the
    variables that say which repository it works in are left out."""
    env = {k: v for k, v in os.environ.items() if k not in _of_one_repository()}
    return _checked(subprocess.run(["git", "-C", str(source), *args], input=stdin, capture_output=True,
                                   env={**env, "GIT_TERMINAL_PROMPT": "0"}), what, ok, 2)


def _checked(done: subprocess.CompletedProcess, what: str, ok, code: int) -> subprocess.CompletedProcess:
    if done.returncode not in ok:
        said = " ".join(done.stderr.decode("utf-8", "replace").split())[:300] or f"git exited with {done.returncode}"
        why = f"git could not {what}: {said}."
        then = (f"if the disk is full, free some, then {AGAIN.get()}; else resume, and the builder puts it right"
                if code == 1 else f"fix what it names, then {AGAIN.get()}")
        raise Stop(code, f"{why} Next step: {then}.", why=why)
    return done


def trusted(clone: Path) -> Path:
    """The git directory every check and the commit use: as `create` made it, and no agent is given it."""
    return clone.with_name("trusted.git")


def _git(clone: Path, *args: str, what: str, own: bool = False, **how) -> bytes:
    """git on the clone's files and nowhere else, with the trusted git directory, or the clone's `own`."""
    root = Path(os.path.abspath(clone))
    return _run("-C", str(root), f"--git-dir={root / '.git' if own else trusted(root)}", f"--work-tree={root}", *args,
                what=what, **how).stdout


def _fetch(clone: Path, source: Path, commit: str) -> None:
    """Copies `commit`, with no history before it, into the new clone's git directory."""
    # From a path, fetch copies the objects; only `git clone` links them. The source may be shallow itself.
    _git(clone, "fetch", "-q", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance",
         "--no-recurse-submodules", "--update-shallow", "--depth=1", str(source), commit, own=True,
         what=f"copy `{commit}` from `{source}`")


def has(source: Path, commit: str) -> bool:
    """Whether `source` holds the commit already."""
    said = _run("-C", str(source), "cat-file", "--batch-check", what=f"look for `{commit}`",
                stdin=f"{commit}^{{commit}}\n".encode("ascii")).stdout
    return not said.endswith(b" missing\n")


def _promisors(source: Path) -> list[str]:
    """The remotes a partial clone left objects at, as git knows them: by the key of each, or by the older one."""
    def config(*args):
        return _run("-C", str(source), "config", *args, what=f"read the settings of `{source}`", ok=(0, 1)).stdout
    each = config("--get-regexp", r"^remote\..*\.promisor$", "^true$")
    found = [os.fsdecode(line.split()[0])[len("remote."):-len(".promisor")] for line in each.splitlines()]
    older = os.fsdecode(config("--get", "extensions.partialClone")).strip()
    return list(dict.fromkeys([*found, *([older] if older else [])]))


def _missing(source: Path, commit: str, *folders: str) -> list[bytes]:
    """The ids of `commit`'s files and folders that `source` lacks; with `folders`, of those in them or on the way."""
    of = ["--no-walk", commit]
    if folders:
        # By its top folder: of a commit, git lists nothing when its parent has the same in `folders`.
        said = _run("-C", str(source), "cat-file", "commit", commit, what=f"read `{commit}`").stdout
        of = [said.split(b"\n", 1)[0].removeprefix(b"tree ").decode("ascii"), "--", *folders]
    listed = _run("-C", str(source), "--literal-pathspecs", "rev-list", "--objects", "--missing=print", *of,
                  what=f"list the files of `{commit}`").stdout
    return [line[1:] for line in listed.splitlines() if line.startswith(b"?")]


def complete(source: Path, commit: str, *folders: str) -> None:
    """Fetches what a partial clone (`git clone --filter`) still lacks of `commit`'s files, or of those in `folders`
    alone, from the remotes it left them at, as a checkout of them there would. It adds objects to `source`, and changes
    no ref, file or setting."""
    remotes = _promisors(source)
    missing = _missing(source, commit, *folders) if remotes else []
    while missing:  # once for a clone without its files; one without its folders shows a level at a time
        before, said = missing, []
        for remote in remotes:  # each in turn, as git does: one may not have what another left out
            # With the filter given as a setting too, git does not write it to the person's config.
            done = _persons_git(source, "-c", "fetch.negotiationAlgorithm=noop", "-c",
                                f"remote.{remote}.partialclonefilter=blob:none", "fetch", "-q", "--no-tags",
                                "--no-write-fetch-head", "--no-auto-maintenance", "--no-recurse-submodules",
                                "--filter=blob:none", "--stdin", remote, stdin=b"\n".join(missing) + b"\n",
                                what="fetch", ok=range(-64, 256))  # what is missing after it tells
            why = " ".join(done.stderr.decode("utf-8", "replace").split())[:300] or "it gave none of them"
            said.append(f"`{remote}`: {why}")
            missing = _missing(source, commit, *folders)
            if missing != before:
                break
        else:
            raise Stop(2, f"`{source}` is a partial clone, and {len(missing)} files of `{commit}` could not be fetched "
                          f"into it ({'; '.join(said)}). Next step: see that `git -C {source} fetch <remote>` works in "
                          f"this shell for the remote that has this commit, then {AGAIN.get()}.")


def _ignore_rules(source: Path) -> bytes:
    """What the person's git ignores in `source` besides its .gitignore files: their `core.excludesFile`, or git's
    default one, then the repository's `info/exclude`, whose rules come after it there too."""
    named = _persons_git(source, "config", "--path", "--get", "core.excludesFile", what="read your core.excludesFile",
                         ok=(0, 1))  # 1: not set, which is not the same as set to nothing
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.environ.get("HOME") or Path.home(), ".config")
    own = _persons_git(source, "rev-parse", "--git-path", "info/exclude", what=f"find the git directory of `{source}`")
    persons = (os.path.join(config, "git", "ignore") if named.returncode else
               os.fsdecode(named.stdout.removesuffix(b"\n")))
    found = []
    for path in filter(None, (persons, os.fsdecode(own.stdout.removesuffix(b"\n")))):
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):  # as git takes one that is not there
            try:
                found.append((source / path).read_bytes().removeprefix(b"\xef\xbb\xbf"))
            except (PermissionError, IsADirectoryError) as exc:
                raise Stop(2, f"`{path}`, which says what your git ignores, cannot be read: {exc.strerror}. Next step: "
                              f"make it readable, then {AGAIN.get()}.") from None
    return b"\n".join(found)


def create(source: Path, base: str, branch: str, clone: Path) -> None:
    """A repository of its own at `clone`, with `branch` checked out at the commit `base` of `source`: that commit and
    nothing else, no history before it, no remote, no other ref, no hook, and no object shared with `source`. It ignores
    what the person's git ignores in `source`. A copy of its git directory, sharing nothing either, is kept as
    `trusted(clone)`. Leaves nothing behind when it stops."""
    source = Path(source).resolve()
    if not _COMMIT.fullmatch(base) or not has(source, base):
        raise Stop(2, f"`{base}` is no commit id that `{source}` has. Next step: name the base by `--base`, "
                      "fetching it first if need be.")
    rules = _ignore_rules(source)
    try:
        clone.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        raise Stop(1, f"`{clone}` is already there. Next step: resume that build, or delete its folder and start "
                      "again.") from None
    try:
        # With no template, no hook and no ignore file comes with it.
        _run("init", "-q", "--template=", f"--object-format={'sha1' if len(base) == 40 else 'sha256'}",
             f"--initial-branch={branch}", str(clone), what=f"make a repository at `{clone}`")
        # In the git directory, so that the builder's git and the checks' read the same; `moved` tells a change of it.
        (clone / ".git" / "info").mkdir()
        (clone / ".git" / "info" / "exclude").write_bytes(rules)
        for key, value in (("core.excludesFile", "/dev/null"), ("uploadpack.allowAnySHA1InWant", "true")):
            _git(clone, "config", key, value, own=True, what=f"set `{key}`")
        _fetch(clone, source, base)
        _git(clone, "update-ref", "HEAD", base, own=True, what=f"make the branch `{branch}`")
        _git(clone, "read-tree", "--reset", "-u", "HEAD", own=True, what=f"check out `{base}`")
        shutil.copytree(clone / ".git", trusted(clone))
        trusted(clone).chmod(0o700)
    except BaseException:
        for made in (clone, trusted(clone)):
            shutil.rmtree(made, ignore_errors=True)
        raise


def person(source: Path) -> tuple[str, str]:
    """The name and email the person's own git commits with in `source`."""
    found = []
    for key in ("user.name", "user.email"):
        done = _persons_git(source, "config", "--get", key, what=f"read your `{key}`", ok=(0, 1))
        value = done.stdout.decode("utf-8", "replace").strip()
        if not value:
            raise Stop(2, f"your git has no `{key}`, and the build's commit is yours. Next step: `git config --global "
                          f"{key} <yours>`, then {AGAIN.get()}.")
        found.append(value)
    # Asked now and not at the commit: git takes no name that is all punctuation.
    _run("-c", f"user.name={found[0]}", "-c", f"user.email={found[1]}", "var", "GIT_COMMITTER_IDENT",
         what=f"commit as `{found[0]} <{found[1]}>`, your `user.name` and `user.email`")
    return found[0], found[1]


# Its git state

def _own(clone: Path) -> bool:
    """Whether the clone and its git directory are folders of their own, not links or a worktree's pointer file."""
    return all(p.is_dir() and not p.is_symlink()
               for p in (clone, clone / ".git", clone / ".git" / "objects", clone / ".git" / "refs"))


def _unread(error: OSError) -> None:
    if not isinstance(error, FileNotFoundError):
        raise error


def _below(folder: Path):
    """Everything under `folder` that is not a folder itself, links included and not followed; nothing when there is no
    such folder. One that cannot be listed raises: what it holds would be missed."""
    if folder.is_symlink():
        yield folder
    for where, folders, files in os.walk(folder, onerror=_unread):
        yield from (Path(where, name) for name in files)
        yield from (p for p in (Path(where, name) for name in folders) if p.is_symlink())


def _refs(git_dir: Path) -> dict[str, str]:
    """Every ref and what it holds; a loose one counts before a packed one, as git reads them."""
    found = {}
    packed = git_dir / "packed-refs"
    if packed.is_file():
        for line in packed.read_text(encoding="utf-8", errors="backslashreplace").splitlines():
            oid, _, name = line.partition(" ")
            if name and not line.startswith(("#", "^")):
                found[name] = oid
    for path in _below(git_dir / "refs"):
        plain = path.is_file() and not path.is_symlink()
        found[_shown(path.relative_to(git_dir).as_posix())] = (
            path.read_text(encoding="utf-8", errors="backslashreplace").strip() if plain else lane._content(path))
    return found


def snapshot(clone: Path) -> dict:
    """The clone's git state, as JSON can hold it, read as files: no git runs. `own` is whether `.git` is a directory of
    its own; without one there is nothing else to read. `files` is the sha256 of each file that changes what git
    reads or runs: those of _STATE_FILES, and of _STATE_FOLDERS (hooks, alternates, commit-graphs and the like)."""
    git_dir = clone / ".git"
    if not _own(clone):
        return {"own": False, "head": None, "branch": None, "refs": {}, "files": {}}
    head = git_dir / "HEAD"
    plain = head.is_file() and not head.is_symlink()
    said = head.read_text(encoding="utf-8", errors="backslashreplace").strip() if plain else lane._content(head)
    refs = _refs(git_dir)
    branch = said.removeprefix("ref:").strip() if said.startswith("ref:") else None
    files = [p for p in map(git_dir.joinpath, _STATE_FILES) if os.path.lexists(p)]
    files += [p for folder in _STATE_FOLDERS for p in _below(git_dir / folder)]
    return {"own": True, "head": refs.get(branch) if branch else said,
            "branch": branch.removeprefix("refs/heads/") if branch else None, "refs": refs,
            "files": {_shown(p.relative_to(git_dir).as_posix()): lane._content(p) for p in files}}


def moved(clone: Path, before: dict) -> list[str]:
    """A problem per difference between the clone's git state now and `before`, a snapshot."""
    again = f"Next step: delete `{clone.parent}` and start the story again."
    then = f"The builder changes no git state, and this clone's cannot be trusted again. {again}"
    if not _folder(trusted(clone)):
        return [f"`{trusted(clone)}`, which the checks and the commit need, is gone. {again}"]
    try:
        now = snapshot(clone)
    except OSError as exc:
        return [f"the clone's git state cannot be read: {type(exc).__name__}: {exc}. {then}"]
    if now["own"] != before["own"]:
        return [f"`{clone / '.git'}` is no longer a directory of its own. {then}"]
    found = [f"the clone's {name} was `{before[key]}` and is `{_shown(str(now[key]))}`. {then}"
             for key, name in (("branch", "branch"), ("head", "HEAD")) if before[key] != now[key]]
    for key, shown in (("refs", "ref `{}`"), ("files", "`.git/{}`")):
        old, new = before[key], now[key]
        found += [f"the clone's {shown.format(name)} was "
                  f"{'added' if name not in old else 'removed' if name not in new else 'changed'}. {then}"
                  for name in sorted(old.keys() | new.keys()) if old.get(name) != new.get(name)]
    return found


# What the agent changed

@dataclass
class _Work:
    """The working tree as a commit would hold it."""
    tree: str = ""
    changes: dict[str, str] = field(default_factory=dict)  # path -> added, removed or changed, against HEAD
    nested: list[str] = field(default_factory=list)        # repositories of their own in it, which no commit can hold
    submodules: list[str] = field(default_factory=list)    # HEAD's, whose folder is gone or not empty; as HEAD has them
    paths: set[str] = field(default_factory=set)           # every file in the tree


@contextlib.contextmanager
def _index(clone: Path, at: str):
    """A new index holding `at`, apart from the clone's own."""
    with tempfile.TemporaryDirectory(prefix="whetstone-", dir=trusted(clone)) as folder:
        index = Path(folder, "index")
        _git(clone, "read-tree", at, what=f"read `{at}`", index=index)
        yield index


def _items(out: bytes) -> list[str]:
    return [os.fsdecode(item) for item in out.split(b"\0")[:-1]]  # each item ends in a NUL; one may be empty


def _untouched(folder: Path) -> bool:
    """A submodule's folder as the clone was made: there, and empty."""
    return _folder(folder) and not any(folder.iterdir())


def _through_link(clone: Path, path: str) -> bool:
    """Whether `path` is a link, or is reached through one: what is there is not in the clone, whatever HEAD had."""
    return any((clone / each).is_symlink() for each in (path, *Path(path).parents))


def _repositories(clone: Path, paths, changed) -> set[str]:
    """Folders holding one of `paths` that are a repository: one with a `.git`, which git itself passes over when HEAD
    has files in the folder; or, holding one of `changed`, a bare one, whose config git obeys in it."""
    def above(files):
        folders = {parent.as_posix() for path in files for parent in Path(path).parents} - {"."}
        # A removed file's folder may be a link by now.
        return {folder for folder in folders if not _through_link(clone, folder)}
    bare = {f for f in above(changed) if all(os.path.lexists(clone / f / p) for p in ("HEAD", "objects", "refs"))}
    return bare | {f for f in above(paths) if os.path.lexists(clone / f / ".git")}


def _as_checked_out(clone: Path, index: Path, rows: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Those of `rows`, HEAD's (mode, id, path) of changed files, whose file is byte for byte what git writes for
    HEAD's blob. git calls such a file changed when its blob was stored against its .gitattributes (CRLF line ends under
    `text`), and the builder did not touch it."""
    same = []
    for mode, oid, path in rows:
        file = clone / path
        if mode in (LINK, SUBMODULE) or file.is_symlink() or not file.is_file():
            continue
        if file.read_bytes() == _git(clone, "cat-file", "--filters", f"--path={path}", oid, what=f"read `{oid}`",
                                     index=index):
            same.append((mode, oid, path))
    return same


def _differences(clone: Path, index: Path) -> list[tuple[str, str, str, str, str]]:
    """(HEAD's mode, the index's, HEAD's id, status, path) for each path that differs."""
    out = _items(_git(clone, "diff-index", "--cached", "--raw", "--no-renames", "--no-abbrev", "-z", "HEAD",
                      what="compare the clone with HEAD", index=index))
    found = []
    for meta, path in zip(out[::2], out[1::2]):
        old, new, oid, _, status = meta.lstrip(":").split(" ")
        found.append((old, new, oid, status[0], path))
    return found


def _readable(clone: Path, tracked: list[str], index: Path) -> None:
    """Stops when something that may be part of the change cannot be reached: git passes over it, says so and ends
    well. That is a file of HEAD's in a folder that cannot be entered, or any folder that cannot be listed, unless git
    ignores it. A file that cannot be read itself stops git."""
    closed = {}
    for path in tracked:
        try:
            (clone / path).lstat()
        except OSError as error:
            # Behind a link, it is gone from the clone whatever the link leads to; else the folder it is in is named.
            if isinstance(error, PermissionError) and not _through_link(clone, Path(path).parent.as_posix()):
                above = [parent.as_posix() for parent in reversed(Path(path).parents)]
                closed[next((each for each in above if not os.access(clone / each, os.X_OK)), path)] = error.strerror

    def shut(error: OSError) -> None:
        if not isinstance(error, (FileNotFoundError, NotADirectoryError)):  # those are gone, or another thing by now
            closed[Path(error.filename).relative_to(clone).as_posix()] = error.strerror
    for where, folders, _ in os.walk(clone, onerror=shut):
        if Path(where) == clone:
            folders[:] = [name for name in folders if name != ".git"]
    if closed:
        hidden = set(_ignored(clone, index))
        found = [f"`{_shown(path)}`, which may be part of the change, cannot be read: {why}. Next step: make it "
                 f"readable or remove it, then {AGAIN.get()}." for path, why in sorted(closed.items())
                 if not any(f"{each.as_posix()}/" in hidden for each in (Path(path), *Path(path).parents))]
        if found:
            raise Stop(1, *found)


def _ignored(clone: Path, index: Path | None = None) -> list[str]:
    """What git ignores in the clone, as git lists it: a folder with nothing in it that is not ignored as one path, with
    a `/` at its end. Git is never asked about a path: it refuses those in a submodule or behind a link."""
    listed = _items(_git(clone, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z", index=index,
                         what="list what git ignores"))
    folders = {path for path in listed if path.endswith("/")}
    return [path for path in listed  # git may list such a folder's files as well
            if not any(f"{parent.as_posix()}/" in folders for parent in Path(path).parents)]


def _work(clone: Path) -> _Work:
    work = _Work()
    with _index(clone, "HEAD") as index:
        listed = _items(_git(clone, "ls-files", "-s", "-z", what="list HEAD's files", index=index))
        _readable(clone, [item.split("\t", 1)[1] for item in listed], index)
        submodules = [item.split("\t", 1)[1] for item in listed if item.startswith(SUBMODULE)]
        # git lists a repository nested in the checkout as a folder, and does not enter it.
        others = _items(_git(clone, "ls-files", "-o", "-z", "--exclude-standard", what="list the new files",
                             index=index, code=1))
        nested = [path.rstrip("/") for path in others if path.endswith("/")]
        # Left out of the add: git would start itself in a submodule's folder, with the config found there.
        specs = [".", *(f":(exclude,literal){path}" for path in (*submodules, *nested))]
        _git(clone, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", index=index,
             stdin=b"".join(os.fsencode(spec) + b"\0" for spec in specs), what="read the work in the clone", code=1)
        rows = _differences(clone, index)
        same = _as_checked_out(clone, index, [(old, oid, path) for old, new, oid, status, path in rows
                                              if status == "M" and old == new])
        if same:
            _git(clone, "update-index", "-z", "--index-info", index=index, what="keep what the builder left alone",
                 stdin=b"".join(os.fsencode(f"{mode} {oid}\t{path}") + b"\0" for mode, oid, path in same))
        kept = {path for _, _, path in same}
        work.changes = {path: HOW.get(status, "changed") for *_, status, path in rows if path not in kept}
        work.paths = set(_items(_git(clone, "ls-files", "-z", what="list the files", index=index)))
        work.nested = sorted({*nested, *_repositories(clone, work.paths - set(submodules), work.changes)})
        work.submodules = [path for path in submodules if not _untouched(clone / path)]
        work.tree = _git(clone, "write-tree", what="write the work as a tree", index=index).decode("ascii").strip()
    return work


def changed(clone: Path) -> list[str]:
    """The paths that differ from HEAD, new files included and ignored ones left out; a nested repository or a
    submodule's folder as one path."""
    work = _work(clone)
    return sorted({*work.changes, *work.nested, *work.submodules})


def ignored(clone: Path) -> list[str]:
    """What is in the clone and no part of the change, since git ignores it: files, then folders, each the topmost that
    holds nothing else. The clone was made without any, so all of it was made in it."""
    return sorted(_ignored(clone), key=lambda path: (path.endswith("/"), path))


def _guard(path: str, guarded) -> str | None:
    """The one of `guarded` that `path` is, is in, or stands in the way of (`docs` as a link, for `docs/adr`). Compared
    without case: on a file system that ignores it, `Specs/` is `specs/`."""
    given = path.casefold()
    for each in guarded:
        own = each.casefold()
        if given == own or given.startswith(f"{own}/") or own.startswith(f"{given}/"):
            return each
    return None


def _folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _tops(clone: Path, guarded: str, opened: bool = False) -> list[Path]:
    """What is on disk at a guarded path, in any case, and what stands there in place of a folder above it. No link is
    followed. With `opened`, each folder on the way is first made one that can be read."""
    def entries(folder: Path) -> list[Path]:
        if opened:
            _open(folder)
        return list(folder.iterdir())
    folders, found = [clone], []
    *above, last = guarded.casefold().split("/")
    for part in above:
        named = [entry for folder in folders for entry in entries(folder) if entry.name.casefold() == part]
        folders = [entry for entry in named if _folder(entry)]
        found += [entry for entry in named if not _folder(entry)]
    return found + [entry for folder in folders for entry in entries(folder) if entry.name.casefold() == last]


def _there(clone: Path, guarded: str) -> list[str]:
    """Every file on disk at or under a guarded path, in any case, ignored ones included; no link is followed."""
    return [p.relative_to(clone).as_posix() for top in _tops(clone, guarded)
            for p in (_below(top) if _folder(top) else [top])]


def outside(clone: Path, adr_folders) -> list[str]:
    """A problem per path that is not the builder's to change: those in PROTECTED and the ADR folders, whether git
    ignores them or not, every nested repository, and every submodule whose folder is gone or no longer empty."""
    never = (*PROTECTED, *adr_folders)
    try:
        work = _work(clone)
    except Stop as stop:
        if stop.code == 1:  # the work cannot be committed as the builder left it
            return list(stop.lines)
        raise
    found = []
    for path, how in sorted(work.changes.items()):
        guard = _guard(path, never)
        if guard:
            found.append(f"`{_shown(path)}` was {how}, and the builder may never change `{guard}`. {RESUME}")
    # The rest is in the tree, and compared above.
    hidden = {path: guard for guard in never for path in _there(clone, guard)
              if path not in work.paths and not any(path.startswith(f"{each}/") for each in work.nested)}
    found += [f"`{_shown(path)}` was added where git ignores it, and the builder may never change `{guard}`. {RESUME}"
              for path, guard in sorted(hidden.items())]
    found += [f"`{_shown(path)}` is a git repository of its own, and a nested repository is never part of the change. "
              f"{RESUME}" for path in work.nested]
    found += [f"`{_shown(path)}` is a submodule, and its folder is not there and empty, as the clone was made. {RESUME}"
              for path in work.submodules]
    return found


# What is put back

def _open(folder: Path) -> None:
    """Makes a folder one that can be read and written again, as a package manager's cache is not. Git keeps no such
    thing of a folder, so this changes no work."""
    if _folder(folder):
        with contextlib.suppress(PermissionError):  # another user's: what is done in it next says so
            folder.chmod(folder.stat().st_mode | 0o700)


def _open_all(path: Path) -> None:
    _open(path)
    for where, folders, _ in os.walk(path) if _folder(path) else ():
        for name in folders:
            _open(Path(where, name))  # before os.walk enters it


def _remove(path: Path) -> None:
    """Takes away what is at `path`, a link itself and not what it points to."""
    if _folder(path):
        _open_all(path)
        shutil.rmtree(path)
    elif os.path.lexists(path):
        path.unlink()


def _put_back(clone: Path, paths) -> None:
    """Makes each of `paths`, and everything under it, what HEAD has there, or nothing. A link in place of a folder
    above one comes before it: nothing is ever removed through a link, since that is not in the clone."""
    for path in paths:
        if _through_link(clone, Path(path).parent.as_posix()):
            raise Stop(2, f"`{_shown(path)}` is behind a link in `{clone}`, so it is not put back. Next step: remove "
                          "the link above it there, then resume.")
        _remove(clone / path)
    with _index(clone, "HEAD") as index:
        files = _items(_git(clone, "ls-files", "-z", what="list HEAD's files", index=index))
        given = set(paths)
        back = [file for file in files if given & {file, *(parent.as_posix() for parent in Path(file).parents)}]
        _git(clone, "checkout-index", "-f", "-z", "--stdin", index=index, what="put back what HEAD has",
             stdin=b"".join(os.fsencode(file) + b"\0" for file in back))


def _held_now(clone: Path, guarded: str) -> dict[str, tuple[str, bool]]:
    """Each file at or under a guarded path: what it holds, and whether it can be run."""
    def holds(file: Path) -> str:
        try:
            return lane._content(file)
        except PermissionError:
            return "what cannot be read"
    return {path: (holds(clone / path), bool((clone / path).lstat().st_mode & 0o100))
            for path in _there(clone, guarded)}


def restore(clone: Path, adr_folders) -> list[str]:
    """Undoes what `outside` refuses, which the builder may not do itself, and returns the paths put back. A guarded
    path is again what HEAD has; a nested repository's `.git` goes and its files stay; a bare one, and a submodule's
    folder, are again what HEAD has."""
    never = (*PROTECTED, *adr_folders)
    for guard in never:
        for top in _tops(clone, guard, opened=True):
            _open_all(top)

    def held() -> dict:
        return {path: what for guard in never for path, what in _held_now(clone, guard).items()}
    before = held()
    ways = {parent.as_posix().casefold() for guard in never for parent in Path(guard).parents}
    above = [path for path in _items(_git(clone, "ls-tree", "-r", "-z", "--name-only", "HEAD",
                                          what="list HEAD's files")) if path.casefold() in ways]
    tops = [top.relative_to(clone).as_posix() for guard in never for top in _tops(clone, guard)]
    _put_back(clone, [*above, *tops, *never])
    after = held()
    back = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    while True:  # a repository may hold another, seen only once the outer one is none
        try:
            work = _work(clone)
        except Stop as stop:
            if stop.code == 1:  # work git cannot read is the builder's own to put right
                return back
            raise
        found = [path for path in (*work.nested, *work.submodules) if path not in back]
        if not found:
            return back
        for path in found:
            git_dir = clone / path / ".git"
            if path in work.nested and os.path.lexists(git_dir):
                _remove(git_dir)
            else:
                _put_back(clone, [path])
        back += found


# The commit

def _changes(clone: Path, tree: str, *how: str) -> list[str]:
    """The paths in which `tree`, the one to commit, differs from HEAD. Not read from the clone: what is written there
    since is not in the commit."""
    return sorted(_items(_git(clone, "diff-tree", "-r", "-z", "--name-only", "--no-renames", *how, "HEAD", tree,
                              what="list what the commit changes")))


def unfiltered(clone: Path, tree: str) -> list[str]:
    """A line per file new or changed in `tree` that its .gitattributes gives a filter, as Git LFS does: the clone has
    none of the person's filters, so its content is committed as it is."""
    paths = _changes(clone, tree, "--diff-filter=d")
    with _index(clone, tree) as index:
        said = _items(_git(clone, "check-attr", "--cached", "-z", "--stdin", "filter", index=index,
                           what="read the files' attributes",
                           stdin=b"".join(os.fsencode(path) + b"\0" for path in paths)))
    return [f"`{_shown(path)}` has the filter `{_shown(name)}` in .gitattributes, and is committed without it: the "
            "clone has no filter of yours. Next step: once the branch is checked out in your repository, run `git add "
            "--renormalize` on it and commit that, before you push."
            for path, name in zip(said[::3], said[2::3]) if name not in ("", "unspecified", "unset", "set")]


def _led_through(path: str, target_of) -> set[str]:
    """The paths of the clone that opening `path` depends on: each link on the way, and where it ends."""
    found, here, ahead, followed = set(), [], path.split("/"), 0
    while ahead:
        part, *ahead = ahead
        if part == "..":
            if not here:
                return found  # outside the clone
            here.pop()
        elif part not in ("", "."):
            here.append(part)
            at = "/".join(here)
            target = target_of(at)
            if target is not None:
                followed += 1
                if target.startswith("/") or followed > 40:  # as many as Linux follows: the rest are circles
                    return found
                found.add(at)
                here.pop()
                ahead = [*target.split("/"), *ahead]
    return {*found, "/".join(here)} - {""}


def led_to(clone: Path, tree: str, adr_folders) -> dict[str, str]:
    """The files changed in `tree` that a link of the base's, in a folder the builder may not change or in place of one,
    leads to, each with that link. They are the builder's to change, as code a skill is made of is; and they change what
    is read in that folder, so the person is told."""
    links = {path: meta.split()[2] for meta, _, path in (item.partition("\t") for item in _items(
        _git(clone, "ls-tree", "-r", "-z", "HEAD", what="list HEAD's files"))) if meta.startswith(LINK)}
    targets = dict(zip(links, _blobs(clone, links.values())))
    never = (*PROTECTED, *adr_folders)
    found, ahead = {}, [(folder, None) for folder in never]
    while ahead:
        each, through = ahead.pop()
        within = f"{each.casefold()}/"
        for one in (each, *(link for link in targets if link.casefold().startswith(within))):
            for path in _led_through(one, targets.get):
                if path not in (each, *found) and not path.casefold().startswith(within):
                    found[path] = through or one
                    if path not in targets:  # what is beside the way, where a link on it leads, is not led to
                        ahead.append((path, found[path]))
    ends = {path: _guard(path, found) for path in _changes(clone, tree)}
    return {path: found[end] for path, end in ends.items() if end and not _guard(path, never)}


def _blobs(clone: Path, ids) -> list[str]:
    """What each of these blobs of HEAD's holds, as a path."""
    out = _git(clone, "cat-file", "--batch", what="read the links of HEAD",
               stdin="".join(f"{each}\n" for each in ids).encode("ascii"))
    found = []
    while out:
        head, _, rest = out.partition(b"\n")
        if head.endswith(b" missing"):
            raise Stop(2, f"`{trusted(clone)}` has lost `{head.decode('ascii')[:-8]}`. Next step: delete "
                          f"`{clone.parent}` and start the story again.")
        size = int(head.split()[2])
        found.append(os.fsdecode(rest[:size]))
        out = rest[size + 1:]
    return found


def tree(clone: Path) -> str:
    """The id of the working tree as a commit would hold it. Its objects are in the trusted git directory; the clone's
    own is left as it is."""
    work = _work(clone)
    if work.nested or work.submodules:
        raise Stop(1, *(f"`{_shown(path)}` holds a git repository of its own, or is a submodule that changed, and "
                        f"neither can be committed. {RESUME}" for path in (*work.nested, *work.submodules)))
    return work.tree


def commit(clone: Path, tree: str, message: str, who: tuple[str, str]) -> str:
    """Commits exactly `tree` on top of HEAD as `who`, (name, email), in the trusted git directory, where it can be
    fetched by its id. No hook runs and nothing is signed. Moves no branch, so the checks still compare with the base:
    `settle` does. Returns the commit's id."""
    name, email = who
    head = _git(clone, "rev-parse", "--verify", "HEAD^{commit}", what="read HEAD").decode("ascii").strip()
    made = _git(clone, "-c", f"user.name={name}", "-c", f"user.email={email}", "commit-tree", "--no-gpg-sign",
                "-p", head, "-F", "-", tree, stdin=message.encode("utf-8"), what="commit the work")
    return made.decode("ascii").strip()


def settle(clone: Path, made: str) -> None:
    """Moves the branch to the commit `made`, with an index made anew, so that the clone reads as the work built: in the
    trusted git directory, whose copy then takes the place of the clone's own."""
    kept = trusted(clone)
    _git(clone, "update-ref", "HEAD", made, what="move the branch to the commit")
    with _index(clone, made) as index:
        _git(clone, "update-index", "-q", "--refresh", what="read the clone's files", index=index)
        os.replace(index, kept / "index")
    _remove(clone / ".git")
    shutil.copytree(kept, clone / ".git")

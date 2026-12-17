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
A file git ignores is no part of the change and is not committed; in a folder the builder may never change, it is a
problem all the same.

Every stop is a `Stop`: lines that each name their next step, and the exit status.
"""
from __future__ import annotations

import contextlib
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
# The GIT_* variables of the person's that say how their git reaches a remote, not which repository it works in.
PERSONS = frozenset({"GIT_CONFIG_GLOBAL", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS"})


class Stop(Exception):
    """Lines to print, each naming its next step, and the exit status: 1 a problem found, 2 it cannot run."""

    def __init__(self, code: int, *lines: str):
        super().__init__("\n".join(lines))
        self.code, self.lines = code, lines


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
    """isolated_git.raw, with an index of its own when one is given. Its messages are git's own English: `_git` reads
    one."""
    # A partial clone's missing objects are `complete`'s to fetch, with the person's git: none of these calls may.
    env = isolated_git.env() | {"GIT_NO_LAZY_FETCH": "1", "LC_ALL": "C"} | (
        {"GIT_INDEX_FILE": str(index)} if index else {})
    return _checked(subprocess.run(["git", *isolated_git.OPTS, *isolated_git.person_excludes(), *args], input=stdin,
                                   capture_output=True, env=env), what, ok, code)


def _persons_git(source: Path, *args: str, what: str, ok=(0,),
                 stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """git in `source` as the person runs it, with their config and not isolated_git's: only the variables that could
    point it elsewhere are left out."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in PERSONS}
    return _checked(subprocess.run(["git", "-C", str(source), *args], input=stdin, capture_output=True,
                                   env={**env, "GIT_TERMINAL_PROMPT": "0"}), what, ok, 2)


def _checked(done: subprocess.CompletedProcess, what: str, ok, code: int) -> subprocess.CompletedProcess:
    if done.returncode not in ok:
        why = " ".join(done.stderr.decode("utf-8", "replace").split())[:300] or f"git exited with {done.returncode}"
        then = ("if the disk is full, free some and run this again; else resume, and the builder puts it right"
                if code == 1 else "fix what it names, then run this again")
        raise Stop(code, f"git could not {what}: {why}. Next step: {then}.")
    return done


def trusted(clone: Path) -> Path:
    """The git directory every check and the commit use: as `create` made it, and no agent is given it."""
    return clone.with_name("trusted.git")


def _git(clone: Path, *args: str, what: str, own: bool = False, **how) -> bytes:
    """git on the clone's files and nowhere else, with the trusted git directory, or the clone's `own`. A folder that
    git only warns it cannot open stops too: what it holds would be left out, though git may ignore all of that."""
    root = Path(os.path.abspath(clone))
    done = _run("-C", str(root), f"--git-dir={root / '.git' if own else trusted(root)}", f"--work-tree={root}", *args,
                what=what, **how)
    closed = [line for line in done.stderr.splitlines() if line.startswith(b"warning: could not open directory")]
    if closed:
        said = b"; ".join(closed)[:300].decode("utf-8", "replace")
        raise Stop(1, f"git could not {what}: {said}. Next step: make that folder readable or remove it, then go on "
                      "with the build.")
    return done.stdout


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
                          "this shell for the remote that has this commit, then run this again.")


def create(source: Path, base: str, branch: str, clone: Path) -> None:
    """A repository of its own at `clone`, with `branch` checked out at the commit `base` of `source`: that commit and
    nothing else, no history before it, no remote, no other ref, no hook, and no object shared with `source`. A copy of
    its git directory, sharing nothing either, is kept as `trusted(clone)`. Leaves nothing behind when it stops."""
    source = Path(source).resolve()
    if not _COMMIT.fullmatch(base) or not has(source, base):
        raise Stop(2, f"`{base}` is no commit id that `{source}` has. Next step: name the base by `--base`, "
                      "fetching it first if need be.")
    try:
        clone.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        raise Stop(1, f"`{clone}` is already there. Next step: resume that build, or delete its folder and start "
                      "again.") from None
    try:
        # With no template, no hook and no ignore file comes with it.
        _run("init", "-q", "--template=", f"--initial-branch={branch}", str(clone),
             what=f"make a repository at `{clone}`")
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
                          f"{key} <yours>`, then run this again.")
        found.append(value)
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
    then = (f"The builder changes no git state, and this clone's cannot be trusted again. Next step: delete "
            f"`{clone.parent}` and start the story again.")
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
    nested: list[str] = field(default_factory=list)        # repositories of their own in it; not in the tree
    submodules: list[str] = field(default_factory=list)    # HEAD's, with something in their folder; as HEAD has them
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


def _work(clone: Path) -> _Work:
    work = _Work()
    with _index(clone, "HEAD") as index:
        listed = _items(_git(clone, "ls-files", "-s", "-z", what="list HEAD's files", index=index))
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


def _tops(clone: Path, guarded: str) -> list[Path]:
    """What is on disk at a guarded path, in any case, and what stands there in place of a folder above it."""
    folders, found = [clone], []
    *above, last = guarded.casefold().split("/")
    for part in above:
        named = [entry for folder in folders for entry in folder.iterdir() if entry.name.casefold() == part]
        folders = [entry for entry in named if _folder(entry)]
        found += [entry for entry in named if not _folder(entry)]
    return found + [entry for folder in folders for entry in folder.iterdir() if entry.name.casefold() == last]


def _there(clone: Path, guarded: str) -> list[str]:
    """Every file on disk at or under a guarded path, in any case, ignored ones included; no link is followed."""
    return [p.relative_to(clone).as_posix() for top in _tops(clone, guarded)
            for p in (_below(top) if _folder(top) else [top])]


def outside(clone: Path, adr_folders) -> list[str]:
    """A problem per path that is not the builder's to change: those in PROTECTED and the ADR folders, whether git
    ignores them or not, every nested repository, and every submodule whose folder is no longer empty."""
    guarded = (*PROTECTED, *adr_folders)
    try:
        work = _work(clone)
    except Stop as stop:
        if stop.code == 1:  # the work cannot be committed as the builder left it
            return list(stop.lines)
        raise
    found = []
    for path, how in sorted(work.changes.items()):
        guard = _guard(path, guarded)
        if guard:
            found.append(f"`{_shown(path)}` was {how}, and the builder may never change `{guard}`. {RESUME}")
    for guard in guarded:
        # The rest is in the tree, and compared above.
        found += [f"`{_shown(path)}` was added where git ignores it, and the builder may never change `{guard}`. "
                  f"{RESUME}"
                  for path in sorted(_there(clone, guard))
                  if path not in work.paths and not any(path.startswith(f"{each}/") for each in work.nested)]
    found += [f"`{_shown(path)}` is a git repository of its own, and a nested repository is never part of the change. "
              f"{RESUME}" for path in work.nested]
    found += [f"`{_shown(path)}` is a submodule, and its folder is no longer empty as the clone was made. {RESUME}"
              for path in work.submodules]
    return found


# What is put back

def _remove(path: Path) -> None:
    """Takes away what is at `path`, a link itself and not what it points to."""
    if _folder(path):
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
        back = [file for file in files if any(file == path or file.startswith(f"{path}/") for path in paths)]
        _git(clone, "checkout-index", "-f", "-z", "--stdin", index=index, what="put back what HEAD has",
             stdin=b"".join(os.fsencode(file) + b"\0" for file in back))


def _held_now(clone: Path, guarded: str) -> dict[str, tuple[str, bool]]:
    """Each file at or under a guarded path: what it holds, and whether it can be run."""
    return {path: (lane._content(clone / path), bool((clone / path).lstat().st_mode & 0o100))
            for path in _there(clone, guarded)}


def restore(clone: Path, adr_folders) -> list[str]:
    """Undoes what `outside` refuses, which the builder may not do itself, and returns the paths put back. A guarded
    path is again what HEAD has; a nested repository's `.git` goes and its files stay; a bare one, and a submodule's
    folder, are again what HEAD has."""
    back = []
    for guard in (*PROTECTED, *adr_folders):
        before = _held_now(clone, guard)
        _put_back(clone, [*(top.relative_to(clone).as_posix() for top in _tops(clone, guard)), guard])
        after = _held_now(clone, guard)
        back += sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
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

def unfiltered(clone: Path) -> list[str]:
    """A line per new or changed file that .gitattributes gives a filter, as Git LFS does: the clone has none of the
    person's filters, so its content is committed as it is."""
    paths = [path for path, how in sorted(_work(clone).changes.items()) if how != HOW["D"]]
    said = _items(_git(clone, "check-attr", "-z", "--stdin", "filter", what="read the files' attributes",
                       stdin=b"".join(os.fsencode(path) + b"\0" for path in paths)))
    return [f"`{_shown(path)}` has the filter `{_shown(name)}` in .gitattributes, and is committed without it: the "
            "clone has no filter of yours. Next step: once the branch is checked out in your repository, run `git add "
            "--renormalize` on it and commit that, before you push."
            for path, name in zip(said[::3], said[2::3]) if name not in ("", "unspecified", "unset", "set")]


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

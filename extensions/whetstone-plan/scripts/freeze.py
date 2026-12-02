#!/usr/bin/env python3
"""FREEZE: a person's sign-off on a feature's intent tier and the ADRs it rests on.

    freeze.py sign <feature>                    write specs/intent/<feature>/FREEZE
    freeze.py check <feature> [--at <commit>]   recompute it, naming every difference

Run from the project root: a repository (Mode 2), or a harness, whose code repository is its clone at `repo/`
(Mode 1). `<feature>` is `<issue>-<short-name>`.

A FREEZE (`whetstone.freeze/1`) records:
- `intent`: the sha256 of every file under `specs/intent/<feature>/`, FREEZE aside, as git stores it (its blob's
  bytes), by its path there;
- `adr`: where the code repository is (`.` or `repo`), the commit its ADRs were read at, the ADR folders the planner
  config lists, and the sha256 of every file in them at that commit, by its path in the repository;
- `hash`: `sha256:` and the sha256 of the schema, the feature, `intent` and `adr`, as canonical JSON;
- `signed_by` (`$USER`) and `signed_at` (UTC), which the hash does not cover.
The hash is no signature: anyone who can write the file can compute it. A FREEZE is as trustworthy as the commit
that lands it, which in a repository is the spec's reviewed pull request.

Every side hashes the intent as git stores it, never as a working tree holds it: `sign` the blobs staged in the
project's index, which the person's own git wrote, with its line-end and filter settings; `check` and the review the
blobs of a commit. So no conversion can make them differ. `sign` and `check` without `--at` refuse an intent folder
whose working tree holds changes not staged: the person stages the intent (`git add`) before signing. `sign` reads the
ADRs at the code repository's HEAD. It refuses a link or a submodule in the intent folder; an intent with no spec.md;
an ADR folder HEAD lacks or holds a link in; and changes to an ADR folder that HEAD does not hold. It replaces an
earlier FREEZE: signing again is how a changed intent is approved.

`check` reads the intent from the index or, with `--at`, from that commit of the project's own repository (the
harness's, in a harness), and the ADRs from the folders FREEZE lists, at the commit it pins, never from the config. So an ADR merged later does not break a sign-off; it joins the intent at the feature's next sign-off.

Every problem is one line naming its next step. Exits 1 when there are any, and 2 when it cannot run, a code
repository that lacks the pinned commit included.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolated_git  # noqa: E402
import plan_config  # noqa: E402
import preflight  # noqa: E402
import spec_folder  # noqa: E402

SCHEMA = "whetstone.freeze/1"
NAME = "FREEZE"
MOUNT = "repo"
# As the person runs it; a deny rule keeps every planning agent from running it.
SIGN = "python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign"
CORE = ("schema", "feature", "intent", "adr")
KEYS = {*CORE, "hash", "signed_by", "signed_at"}
ADR_KEYS = {"root", "commit", "folders", "files"}
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_WHEN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
# git's modes for a file; a link (120000) or a submodule (160000) is refused.
_BLOB = ("100644", "100755")
WHERE = {".": "a repository", MOUNT: "a harness"}


class Stop(Exception):
    """Lines to print, each naming its next step, and the exit status: 1 a problem found, 2 it cannot run."""

    def __init__(self, code: int, *lines: str):
        super().__init__("\n".join(lines))
        self.code, self.lines = code, lines


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def seal(record: dict) -> str:
    """The hash of a record's core: its schema, feature, intent and ADRs."""
    return "sha256:" + hashlib.sha256(canonical({k: record[k] for k in CORE})).hexdigest()


def render(record: dict) -> str:
    return json.dumps(record, indent=2, sort_keys=True) + "\n"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _text(path: bytes | str, where: str) -> str:
    """A path as JSON holds it, in UTF-8; a refusal naming it otherwise."""
    try:
        if isinstance(path, bytes):
            return path.decode("utf-8")
        path.encode("utf-8")
        return path
    except UnicodeError:
        raise Stop(1, f"{where} holds a path that is not UTF-8: {path!r}. Next step: rename it, then run this "
                      "again.") from None


def _shown(paths) -> str:
    return ", ".join(f"`{p}`" for p in sorted(paths))


def _git(root: str, *args: str, stdin: bytes | None = None):
    return isolated_git.raw("--literal-pathspecs", "-C", root, *args, stdin=stdin)


def _why(done) -> str:
    return (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["git failed"])[0]


def _named(root: str) -> str:
    return "this repository" if root == "." else f"`{root}/`"


def _in(root: str, path: str) -> str:
    """`path` of the code repository, as seen from the project root."""
    return path if root == "." else f"{root}/{path}"


def code_repository() -> str:
    """adr.root: `.` in a repository, `repo` in a harness. The project must be a checkout's top level, and a
    harness's `repo/` a clone of its own."""
    stops = preflight.layout_stops()
    if stops:
        raise Stop(2, *stops)
    return MOUNT if Path(MOUNT).exists() or Path(MOUNT).is_symlink() else "."


def _feature(feature: str) -> Path:
    if not spec_folder.FEATURE.fullmatch(feature):
        raise Stop(2, f"`{feature}` is not a feature, `<issue>-<short-name>`, the name of its folder under "
                      f"`{spec_folder.INTENT}/`. Next step: name it so.")
    return Path(spec_folder.intent_folder(feature))


def intent_staged(folder: Path) -> dict[str, str]:
    """The sha256 of every file under `folder` in the project's index, FREEZE aside, as git stores it, by its path
    there. Refuses a link, a submodule, an unmerged file, and a folder whose working tree holds changes not staged."""
    for path in (*reversed(folder.parents[:-1]), folder):
        if path.is_symlink():
            raise Stop(1, f"`{path}` is a link; the intent tier is read only from folders of its own. Next step: "
                          "replace the link with the folder it points to, then run this again.")
    if not folder.is_dir():
        raise Stop(1, f"there is no `{folder}`, so there is no intent. Next step: name a feature that has one.")
    label = f"`{folder}`"
    unstaged = [_text(p, label) for p in _listed(".", "diff", "--name-only", "-z", "--", folder.as_posix())]
    unstaged += [_text(p, label) for p in _listed(".", "ls-files", "--others", "--exclude-standard", "-z", "--",
                                                   folder.as_posix())]
    unstaged = sorted(p for p in set(unstaged) if p != (folder / NAME).as_posix())
    if unstaged:
        raise Stop(1, f"{label} has changes not staged: {_shown(unstaged)}. FREEZE signs the intent as git stores it, "
                      f"so it is read from what is staged. Next step: stage the intent (`git add {folder}`), then run "
                      "this again.")
    entries, refused = {}, []
    for item in _listed(".", "ls-files", "-s", "-z", "--", folder.as_posix()):
        meta, _, path = item.partition(b"\t")
        mode, oid, stage = meta.decode("ascii").split(" ")
        relative = _text(path, label)[len(folder.as_posix()) + 1:]
        if mode not in _BLOB or stage != "0":
            refused.append(relative)
        elif relative != NAME:
            entries[relative] = oid
    if refused:
        raise Stop(1, f"{label} holds links, submodules or unmerged files: {_shown(refused)}. A link is refused "
                      "because it can point outside the intent. Next step: replace each with the file it stands for, "
                      "or resolve it, and stage the folder, then run this again.")
    hashes = _blob_hashes(".", entries.values())
    return {path: hashes[oid] for path, oid in entries.items()}


def _listed(root: str, *args: str) -> list[bytes]:
    """The NUL-separated items a git command lists."""
    done = _git(root, *args)
    if done.returncode:
        raise Stop(2, f"git could not run `git {args[0]}` in {_named(root)}: {_why(done)}. Next step: fix what it "
                      "names, then run this again.")
    return list(filter(None, done.stdout.split(b"\0")))


def _is_tree(root: str, tree: str) -> bool:
    done = _git(root, "cat-file", "-t", tree)
    return done.returncode == 0 and done.stdout.strip() == b"tree"


def _blob_hashes(root: str, oids) -> dict[str, str]:
    """The sha256 of each blob's bytes, by its object id."""
    oids = list(dict.fromkeys(oids))
    if not oids:
        return {}
    done = _git(root, "cat-file", "--batch", stdin="".join(f"{oid}\n" for oid in oids).encode("ascii"))
    found, at, out = {}, 0, done.stdout
    for oid in oids:
        end = out.find(b"\n", at)
        header = out[at:end].split(b" ") if end >= 0 else []
        if done.returncode or len(header) != 3 or header[1] != b"blob":
            raise Stop(2, f"git could not read object `{oid}` in {_named(root)}. Next step: repair the repository, "
                          "then run this again.")
        size = int(header[2])
        found[oid] = _sha256(out[end + 1:end + 1 + size])
        at = end + 2 + size
    return found


def _files(root: str, commit: str, folder: str, label: str) -> dict[str, str]:
    """The sha256 of every file under `folder` at `commit`, by its path there. Refuses a link or a submodule."""
    done = _git(root, "ls-tree", "-r", "-z", "--full-tree", f"{commit}:{folder}")
    if done.returncode:
        raise Stop(2, f"git could not list {label}: {_why(done)}. Next step: fix what it names, then run this again.")
    entries, refused = {}, []
    for item in filter(None, done.stdout.split(b"\0")):
        meta, _, path = item.partition(b"\t")
        mode, _, oid = meta.decode("ascii").split(" ")
        path = _text(path, label)
        if mode in _BLOB:
            entries[path] = oid
        else:
            refused.append(path)
    if refused:
        raise Stop(1, f"{label} holds links or submodules: {_shown(refused)}. A link is refused because it can point "
                      "outside the folder. Next step: replace each with the file it stands for, through the "
                      "repository's own process, then run this again.")
    hashes = _blob_hashes(root, entries.values())
    return {path: hashes[oid] for path, oid in entries.items()}


def adr_files(root: str, commit: str, folders: list[str]) -> tuple[dict[str, str], list[str]]:
    """The sha256 of every file in each ADR folder at `commit` of the code repository at `root`, by its path in that
    repository, and the folders the commit lacks."""
    found, missing = {}, []
    for folder in folders:
        if not _is_tree(root, f"{commit}:{folder}"):
            missing.append(folder)
            continue
        label = f"`{_in(root, folder)}` at `{commit}`"
        found.update({f"{folder}/{path}": digest for path, digest in _files(root, commit, folder, label).items()})
    return found, missing


def _commit(root: str, ref: str) -> str | None:
    """The commit `ref` names in the repository at `root`, None when it names none there."""
    if ref.startswith("-"):
        return None
    done = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return done.stdout.decode("ascii").strip() if done.returncode == 0 else None


def _folders() -> list[str]:
    try:
        return plan_config.read_adr_folders()
    except (OSError, ValueError) as exc:
        raise Stop(2, f"the planner config could not be read: {exc}. Next step: fix `adr_folders` in "
                      f"`{plan_config.CONFIG}`, then run this again.") from None


def _changes(signed: dict[str, str], now: dict[str, str]) -> str:
    """Every path added, changed or removed from `signed` to `now`, maps of path to sha256."""
    parts = (("added", now.keys() - signed.keys()),
             ("changed", {p for p in now.keys() & signed.keys() if now[p] != signed[p]}),
             ("removed", signed.keys() - now.keys()))
    return "; ".join(f"{word} {_shown(paths)}" for word, paths in parts if paths)


def _uncommitted(root: str, folders: list[str]) -> list[str]:
    """Every path in the ADR folders whose working tree or index differs from HEAD, untracked files included."""
    done = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--", *folders)
    if done.returncode:
        raise Stop(2, f"git could not read the ADR folders' status: {_why(done)}. Next step: fix what it names, then "
                      "sign again.")
    return [_in(root, _text(item[3:], "an ADR folder")) for item in filter(None, done.stdout.split(b"\0"))]


def sign(feature: str) -> str:
    folder = _feature(feature)
    root = code_repository()
    folders = _folders()
    freeze = folder / NAME
    if freeze.is_symlink() or (freeze.exists() and not freeze.is_file()):
        raise Stop(1, f"`{freeze}` is not a regular file. Next step: remove it, then sign again.")
    intent = intent_staged(folder)
    if "spec.md" not in intent:
        raise Stop(1, f"`{folder}` holds no spec.md staged, so there is no intent to sign. Next step: write spec.md "
                      f"and stage it (`git add {folder}`), then sign again.")
    head = _commit(root, "HEAD")
    if head is None:
        raise Stop(2, f"the code repository, {_named(root)}, has no commit at HEAD to read the ADRs at. Next step: "
                      "check out the branch the work starts from, then sign again.")
    changed = _uncommitted(root, folders) if folders else []
    if changed:
        raise Stop(1, f"the ADR folders have changes HEAD does not hold: {_shown(changed)}. FREEZE pins the ADRs at "
                      f"HEAD, `{head}`. Next step: land them through the repository's pull-request process, or undo "
                      "them, then sign again.")
    files, missing = adr_files(root, head, folders)
    if missing:
        raise Stop(1, f"the code repository, {_named(root)}, has no ADR folder {_shown(missing)} at HEAD, `{head}`. "
                      f"Next step: list the repository's ADR folders under `adr_folders:` in `{plan_config.CONFIG}` "
                      "(`adr_folders: []` for none), then sign again.")
    record = {"schema": SCHEMA, "feature": feature, "intent": intent,
              "adr": {"root": root, "commit": head, "folders": folders, "files": files}}
    record.update(hash=seal(record), signed_by=os.environ.get("USER") or "unknown",
                  signed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    temporary = folder / f".{NAME}.{os.getpid()}.tmp"
    try:
        temporary.write_bytes(render(record).encode("utf-8"))
        os.replace(temporary, freeze)
    finally:
        temporary.unlink(missing_ok=True)
    return (f"Signed `{freeze}`: {len(intent)} intent files, and {len(files)} ADRs in "
            f"{_shown(_in(root, f) for f in folders) or 'no folder'} at `{head}`; {record['hash']}. Next step: commit "
            f"`{folder}`, FREEZE included.")


def _hashes(value) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) and _SHA256.fullmatch(v)
                                           for k, v in value.items())


def _folder(text) -> bool:
    try:
        return isinstance(text, str) and plan_config._folder(text, "") == text
    except ValueError:
        return False


def _wrong(record) -> str | None:
    """What makes `record` no FREEZE record, None when nothing does. Each test runs only once the ones before pass."""
    adr = record.get("adr") if isinstance(record, dict) else None
    tests = (
        (lambda: isinstance(record, dict) and set(record) == KEYS, f"its keys are not {', '.join(sorted(KEYS))}"),
        (lambda: record["schema"] == SCHEMA, f"`schema` is not `{SCHEMA}`"),
        (lambda: _hashes(record["intent"]), "`intent` is not a map of paths to sha256 digests"),
        (lambda: isinstance(adr, dict) and set(adr) == ADR_KEYS, f"`adr`'s keys are not {', '.join(sorted(ADR_KEYS))}"),
        (lambda: adr["root"] in WHERE, "`adr.root` is neither `.` nor `repo`"),
        (lambda: isinstance(adr["commit"], str) and _COMMIT.fullmatch(adr["commit"]), "`adr.commit` is no commit id"),
        (lambda: isinstance(adr["folders"], list) and all(map(_folder, adr["folders"]))
         and adr["folders"] == sorted(set(adr["folders"])), "`adr.folders` is not a sorted list of folders"),
        (lambda: _hashes(adr["files"]) and all(any(p.startswith(f"{f}/") for f in adr["folders"])
                                               for p in adr["files"]),
         "`adr.files` is not a map of paths in the ADR folders to sha256 digests"),
        (lambda: all(isinstance(record[k], str) for k in ("hash", "signed_by", "signed_at"))
         and _WHEN.fullmatch(record["signed_at"]), "`hash`, `signed_by` or `signed_at` is not as `sign` writes it"),
    )
    return next((why for ok, why in tests if not ok()), None)


def _record(data: bytes, feature: str, root: str, label: str) -> dict:
    """The FREEZE record in `data`, or a refusal naming what is wrong with it."""
    try:
        record = json.loads(data.decode("utf-8"))
        why = _wrong(record) or (None if record["feature"] == feature else f"`feature` is not `{feature}`")
    except ValueError as exc:
        why = f"{type(exc).__name__}: {exc}"
    if why:
        raise Stop(1, f"{label} is not a {SCHEMA} record of `{feature}`: {why}. Next step: the person signs again "
                      f"(`{SIGN} {feature}`).")
    if record["adr"]["root"] != root:
        raise Stop(1, f"{label} was signed in {WHERE[record['adr']['root']]}, and this project is {WHERE[root]}. Next "
                      f"step: the person signs again here (`{SIGN} {feature}`).")
    return record


def _intent_at(commit: str, folder: Path, source: str) -> tuple[dict[str, str], bytes | None]:
    """The intent at `commit` of the project's own repository, and its FREEZE's bytes, None when it has none.
    `source` names the commit as the person gave it."""
    tree = folder.as_posix()
    if not _is_tree(".", f"{commit}:{tree}"):
        raise Stop(1, f"{source} has no `{tree}`, so there is no intent there. Next step: name a commit that holds "
                      "the signed intent.")
    found = _files(".", commit, tree, f"`{tree}` at {source}")
    if found.pop(NAME, None) is None:
        return found, None
    done = _git(".", "cat-file", "blob", f"{commit}:{tree}/{NAME}")
    if done.returncode:
        raise Stop(2, f"git could not read `{tree}/{NAME}` at {source}: {_why(done)}. Next step: repair the "
                      "repository, then check again.")
    return found, done.stdout


def check(feature: str, at: str | None = None) -> str:
    folder = _feature(feature)
    root = code_repository()
    freeze = folder / NAME
    if at is None:
        source = "the index"
        intent = intent_staged(folder)
        if freeze.is_symlink() or not freeze.is_file():
            raise Stop(1, f"there is no FREEZE in `{folder}`: the intent is not signed. Next step: the person reads "
                          f"it and signs it (`{SIGN} {feature}`).")
        data = freeze.read_bytes()
    else:
        commit = _commit(".", at)
        if commit is None:
            raise Stop(2, f"`{at}` is no commit of this project's repository. Next step: name one it has, fetching "
                          "it first if need be.")
        source = f"`{at}`"
        intent, data = _intent_at(commit, folder, source)
        if data is None:
            raise Stop(1, f"`{folder}` at {source} has no FREEZE: the intent is not signed there. Next step: the "
                          f"person signs it (`{SIGN} {feature}`) and commits it.")
    record = _record(data, feature, root, f"`{freeze}` in {source}")
    problems = []
    if record["hash"] != seal(record):
        problems.append(f"`{freeze}` in {source} does not match its own hash, so it was edited after it was signed. "
                        f"Next step: the person signs again (`{SIGN} {feature}`).")
    changes = _changes(record["intent"], intent)
    if changes:
        problems.append(f"the intent in {source} differs from what FREEZE signed: {changes}. Next step: the person "
                        f"reads the change and signs again (`{SIGN} {feature}`), or restores the signed files.")
    adr = record["adr"]
    if _commit(root, adr["commit"]) != adr["commit"]:
        fetch = f"git -C {MOUNT} fetch origin" if root == MOUNT else "git fetch origin"
        raise Stop(2, f"the code repository, {_named(root)}, lacks `{adr['commit']}`, the commit FREEZE pins the ADRs "
                      f"at. Next step: fetch it (`{fetch}`), then check again.")
    files, missing = adr_files(root, adr["commit"], adr["folders"])
    if missing:
        problems.append(f"`{adr['commit']}` has no ADR folder {_shown(missing)}, which FREEZE lists. Next step: the "
                        f"person signs again (`{SIGN} {feature}`).")
    changes = _changes(adr["files"], files)
    if changes:
        problems.append(f"the ADRs at `{adr['commit']}` differ from those FREEZE records: {changes}. Next step: the "
                        f"person signs again (`{SIGN} {feature}`).")
    if problems:
        raise Stop(1, *problems)
    return (f"FREEZE checks: `{folder}` in {source}, {len(intent)} intent files, signed by {record['signed_by']} at "
            f"{record['signed_at']}; {len(files)} ADRs in {_shown(_in(root, f) for f in adr['folders']) or 'no folder'}"
            f" at `{adr['commit']}`.")


def main() -> None:
    args = sys.argv[1:]
    try:
        if len(args) == 2 and args[0] == "sign":
            print(sign(args[1]))
        elif len(args) == 2 and args[0] == "check":
            print(check(args[1]))
        elif len(args) == 4 and args[0] == "check" and args[2] == "--at":
            print(check(args[1], args[3]))
        else:
            raise Stop(2, "Usage: freeze.py sign <feature> | check <feature> [--at <commit>], run from the project "
                          "root. Next step: run it so.")
    except Stop as stop:
        for line in stop.lines:
            print(line, file=sys.stderr)
        sys.exit(stop.code)
    except OSError as exc:
        print(f"FREEZE could not be read or written: {type(exc).__name__}: {exc}. Next step: fix what it names, then "
              "run this again.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

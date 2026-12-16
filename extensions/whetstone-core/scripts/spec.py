"""The spec a review grades against. Standard library only.

A feature is `<issue>-<short-name>`, `<issue>` a GitHub issue's number (`123`) or a Linear issue's identifier in lower
case (`abc-123`). Its intent tier, specs/intent/<feature>/ (spec.md, idea.md, criticise.md), is
written by a person and signed in its FREEZE together with the repository's ADRs at one commit; its design tier,
specs/design/<feature>/ (requirements.md, research.md, plan.md, tasks.md), is the planner's. `bind` picks the feature
for the run's `spec` input, reads both tiers from a commit (the source), checks FREEZE, and copies what the reviewer
reads to .review/current/spec/: intent/, design/, and adr/ (the ADR files at the commit FREEZE pins). It records what
it bound in .review/current/spec.json.

The source is the repository under review at the merge-base (spec_source: repo) or the harness at spec_ref
(spec_source: harness), never a working tree: a spec is graded against only once it was merged or committed there,
so the change under review cannot rewrite what it is graded against. The ADRs always come from the repository under
review, at the commit FREEZE pins.

FREEZE is checked with this module's own copy of the planner's algorithm (freeze.py in whetstone-plan): the review is
installed apart from the planner. Every refusal raises `Refusal`, one line that names the next step.
"""
from __future__ import annotations

import hashlib, json, re, shutil, subprocess
from pathlib import Path

import lockdown, repo

SCHEMA = "whetstone.spec-binding/1"
FREEZE_SCHEMA = "whetstone.freeze/1"
INTENT, DESIGN = "specs/intent", "specs/design"
FREEZE = "FREEZE"
CORE = ("schema", "feature", "intent", "adr")  # what the FREEZE hash covers
# A number starts with a digit and a Linear key with a letter, so a name gives its issue in one way only.
ISSUE = re.compile(r"(?:[a-z][a-z0-9]*-)?[1-9][0-9]*")
FEATURE = re.compile(rf"{ISSUE.pattern}(?:-[a-z0-9]+)+")
SHA256 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
NO_SPEC = "# No spec needed"  # the first line of the planner's no-spec spec.md (no_spec.py)
KINDS_BOUND = ("spec", "no_spec")
DESIGN_MAX = 1_000_000  # bytes; a larger design file is not a design file
LINK = "120000"
SHOWN = 8  # paths named in one message
OUT = Path(".review/current/spec")
BINDING = Path(".review/current/spec.json")
CONFIG = "whetstone-core-config.yml"
SIGN = "python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign"
NONE = "--input spec=none"


class Refusal(Exception):
    """Why the review cannot run as asked, in one line that names the next step. Code 2 when a check cannot run."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def settings(cfg: dict) -> dict:
    """spec_source, spec_ref and require_spec from the core config, with their defaults."""
    harness = repo.harness()
    source = cfg.get("spec_source") or ("harness" if harness else "repo")
    if source not in ("repo", "harness"):
        raise Refusal(f"spec_source must be repo or harness, not {lockdown.clean_text(source, 80)!r}; fix it in "
                      f"{CONFIG}")
    if source == "harness" and not harness:
        raise Refusal(f"spec_source is harness, but this project has no {repo.MOUNT}/ and is not a harness; set "
                      f"spec_source: repo in {CONFIG}")
    ref = cfg.get("spec_ref")
    ref = "HEAD" if ref is None else ref
    if not isinstance(ref, str) or not ref.strip() or ref.strip().startswith("-"):
        raise Refusal(f"spec_ref must name a branch or commit of the harness, as a string (quote a number); fix it "
                      f"in {CONFIG}")
    require = cfg.get("require_spec")
    if not isinstance(require, (bool, type(None))):
        raise Refusal(f"require_spec must be true or false; fix it in {CONFIG}")
    return {"source": source, "ref": ref.strip(), "require": bool(require)}


def branch_issue(branch: str) -> str | None:
    """The issue the branch is for: the one its name's last path component starts with, before a `-` (`feature/123-x`
    is 123, `feature/ABC-123-x` is abc-123)."""
    m = re.match(f"({ISSUE.pattern})-", branch.rsplit("/", 1)[-1].lower())
    return m.group(1) if m else None


def wanted(spec_input: str) -> tuple[str, str | None]:
    """The run's `spec` input: ("auto" | "none", None) or ("issue", <issue>)."""
    value = spec_input.strip().lower()
    if value in ("auto", "none"):
        return value, None
    if ISSUE.fullmatch(value):
        return "issue", value
    raise Refusal(f"spec must be auto, none or an issue (123, or ABC-123 in Linear), not "
                  f"{lockdown.clean_text(spec_input, 80)!r}; run with --input spec=auto")


def is_no_spec(text: str) -> bool:
    """A no-spec spec.md: its first line, after a front matter block if there is one, says no spec is needed."""
    lines = text.splitlines()
    if lines[:1] == ["---"] and "---" in lines[1:]:
        lines = lines[lines.index("---", 1) + 1:]
    return lines[:1] == [NO_SPEC]


def canonical(x) -> bytes:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def differences(want: dict, got: dict) -> list[str]:
    """Each path added, removed or changed from `want` to `got` (path -> hash)."""
    return sorted([f"added {p}" for p in got if p not in want] + [f"removed {p}" for p in want if p not in got]
                  + [f"changed {p}" for p in want if p in got and want[p] != got[p]], key=lambda d: d.split(" ", 1)[1])


def shown(items: list[str]) -> str:
    return ", ".join(items[:SHOWN]) + (f" and {len(items) - SHOWN} more" if len(items) > SHOWN else "")


def _safe(path: str) -> bool:
    return bool(path) and all(part not in ("", ".", "..") for part in path.split("/"))


def folder_names(paths) -> set[str]:
    """The names right under specs/intent/ and specs/design/ that these paths are, or lie in."""
    names = set()
    for p in paths:
        parts = p.split("/")
        if len(parts) >= 3 and parts[0] == "specs" and parts[1] in ("intent", "design"):
            names.add(parts[2])
    return names


def features(names, issue: str) -> list[str]:
    return sorted(n for n in names if FEATURE.fullmatch(n) and ISSUE.match(n)[0] == issue)


def spec_only(files: list[str]) -> bool:
    return bool(files) and all(f.startswith("specs/") for f in files)


class Source:
    """Where the specs are read: a commit of the repository under review (repo) or of the harness (harness)."""

    def __init__(self, conf: dict, base: str):
        self.kind, self.ref = conf["source"], None
        if self.kind == "repo":
            self.at, self.commit = None, base
            self.where = f"the merge-base {base[:12]}"
            self.approve = "merge it into base_ref first"
        else:
            self.at, self.ref = Path("."), conf["ref"]
            try:
                self.commit = lockdown.git("rev-parse", "--verify", "--quiet", f"{self.ref}^{{commit}}")
            except subprocess.CalledProcessError:
                raise Refusal(f"spec_ref {lockdown.clean_text(self.ref, 80)} is not a commit of the harness; set "
                              f"spec_ref in {CONFIG} to the harness branch that holds the approved specs") from None
            self.where = f"spec_ref {self.ref} ({self.commit[:12]}) of the harness"
            self.approve = f"commit it to {self.ref} in the harness first"
        self.entries = repo.tree_entries(self.commit, at=self.at)

    def blob(self, sha: str) -> bytes:
        return repo.blob(sha, at=self.at)

    def pending(self, files: list[str]) -> set[str]:
        """Folder names under specs/ that are on the branch, not necessarily at the source: those the change touches
        (repo), or those in the harness's working tree (harness)."""
        if self.kind == "repo":
            return folder_names(files)
        names = set()
        for top in (INTENT, DESIGN):
            d = Path(top)
            if d.is_dir() and not d.is_symlink():
                names |= {p.name for p in d.iterdir()}
        return names

    def folder(self, top: str, feature: str) -> tuple[dict[str, str] | None, list[tuple[str, str]]]:
        """A feature's folder at the source: {path in the folder: blob id} for its regular files, or None when it
        is not there; and (path, why) for each entry that is not a regular file."""
        name = f"{top}/{feature}"
        entry = self.entries.get(name)
        if entry is None:
            return None, []
        if entry[1] != "tree":
            return {}, [("", "a link" if entry[0] == LINK else "not a folder")]
        prefix, files, odd = name + "/", {}, []
        for path, (mode, kind, sha) in sorted(self.entries.items()):
            if path.startswith(prefix):
                rel = path[len(prefix):]
                if mode == LINK:
                    odd.append((rel, "a link"))
                elif kind == "commit":
                    odd.append((rel, "a submodule"))
                elif kind == "blob":
                    files[rel] = sha
        return files, odd


def adr_files(commit: str, folders: list[str]) -> tuple[dict[str, str], list[str]]:
    """The files under the ADR folders at a commit of the repository under review: {path: blob id}, and a problem
    for each folder that is absent or not a folder, and each entry under one that is not a regular file."""
    entries = repo.tree_entries(commit)
    files, problems = {}, []
    for folder in folders:
        e = entries.get(folder)
        if e is None or e[1] != "tree":
            what = "absent" if e is None else "a link" if e[0] == LINK else "not a folder"
            problems.append(f"ADR folder {folder} is {what} at {commit[:12]}")
            continue
        for path, (mode, kind, sha) in sorted(entries.items()):
            if path.startswith(folder + "/"):
                if mode == LINK:
                    problems.append(f"{path} is a link at {commit[:12]}")
                elif kind == "commit":
                    problems.append(f"{path} is a submodule at {commit[:12]}")
                elif kind == "blob":
                    files[path] = sha
    return files, problems


def has_commit(commit: str) -> bool:
    return subprocess.run(repo.git_cmd("cat-file", "-e", f"{commit}^{{commit}}"), capture_output=True,
                          env=lockdown.git_env()).returncode == 0


def record_errors(record, feature: str) -> list[str]:
    """Why a parsed FREEZE is not a whetstone.freeze/1 record of this feature; empty when it is."""
    if not isinstance(record, dict):
        return ["it is not a JSON object"]
    errors = []
    if record.get("schema") != FREEZE_SCHEMA:
        errors.append(f"schema is not {FREEZE_SCHEMA}")
    if record.get("feature") != feature:
        errors.append(f"it signs feature {lockdown.clean_text(record.get('feature'), 80)!r}, not {feature}")
    intent = record.get("intent")
    if not isinstance(intent, dict) or not all(isinstance(v, str) and SHA256.fullmatch(v) for v in intent.values()):
        errors.append("intent is not a map of paths to sha256 hashes")
    adr = record.get("adr")
    if not isinstance(adr, dict):
        return errors + ["adr is not an object"]
    if adr.get("root") not in (".", "repo"):
        errors.append('adr.root is neither "." nor "repo"')
    if not isinstance(adr.get("commit"), str) or not COMMIT.fullmatch(adr["commit"]):
        errors.append("adr.commit is not a 40-hex commit")
    folders = adr.get("folders")
    if not isinstance(folders, list) or not all(isinstance(f, str) and _safe(f) for f in folders):
        errors.append("adr.folders is not a list of folders relative to the repository's root")
    files = adr.get("files")
    if not isinstance(files, dict) or not all(isinstance(v, str) and SHA256.fullmatch(v) for v in files.values()):
        errors.append("adr.files is not a map of paths to sha256 hashes")
    if not isinstance(record.get("hash"), str):
        errors.append("hash is missing")
    return errors


def check_freeze(raw: bytes, feature: str, intent: dict[str, bytes], src: Source) -> tuple[dict, dict[str, str]]:
    """FREEZE checked against the intent at the source and the ADRs at the commit it pins: its record, and the pinned
    ADR files ({path: blob id}). Refused when it does not match, naming every path added, removed or changed since it
    was signed."""
    sign = f"re-sign it ({SIGN} {feature}) and land the new FREEZE, or run with {NONE}"
    try:
        record = json.loads(raw.decode("utf-8"))
    except ValueError:
        record = None
    errors = record_errors(record, feature) if record is not None else ["it is not UTF-8 JSON"]
    if errors:
        raise Refusal(f"{INTENT}/{feature}/FREEZE at {src.where} is not a {FREEZE_SCHEMA} record "
                      f"({'; '.join(errors)}); " + sign)
    try:
        digest = "sha256:" + sha256(canonical({k: record[k] for k in CORE}))
    except UnicodeEncodeError:
        raise Refusal(f"{INTENT}/{feature}/FREEZE names a path that is not UTF-8; rename it, then " + sign) from None
    problems = [] if record["hash"] == digest else ["its hash does not match its record (FREEZE was edited after it "
                                                    "was signed)"]
    problems += [f"intent {d}" for d in differences(record["intent"], {p: sha256(b) for p, b in intent.items()})]
    adr = record["adr"]
    root = repo.MOUNT if src.kind == "harness" else "."
    if adr["root"] != root:
        problems.append(f"adr.root is {adr['root']!r}, but with spec_source {src.kind} the ADRs it pins must be the "
                        f"repository's at {root!r}")
    if not problems and not has_commit(adr["commit"]):
        fetch = f"git -C {repo.MOUNT} fetch origin" if repo.harness() else "git fetch origin"
        raise Refusal(f"the repository under review lacks commit {adr['commit']}, at which FREEZE of {feature} pins "
                      f"its ADRs; fetch it ({fetch}) and run again", 2)
    pinned = {}
    if not problems:
        pinned, odd = adr_files(adr["commit"], adr["folders"])
        got = {p: sha256(repo.blob(sha)) for p, sha in pinned.items()}
        problems += odd + [f"ADR {d}" for d in differences(adr["files"], got)]
    if problems:
        raise Refusal(f"FREEZE of {feature} does not match {src.where}: {shown(problems)}; " + sign)
    return record, pinned


def write_files(dest: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        if not _safe(rel):
            raise Refusal(f"the spec names a path Whetstone will not write ({lockdown.clean_text(rel, 120)!r}); "
                          f"rename it, or run with {NONE}")
        target = dest.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def save(binding: dict) -> dict:
    BINDING.parent.mkdir(parents=True, exist_ok=True)
    BINDING.write_text(json.dumps(binding, indent=2) + "\n")
    return binding


def bind(base: str, branch: str, files: list[str], cfg: dict, spec_input: str = "auto") -> dict:
    """Bind the run to a feature's spec, or to none, and write .review/current/spec.json and spec/. `base` is the
    review base (the merge-base) in the repository under review; `files` the change's files, relative to it."""
    conf = settings(cfg)
    mode, issue = wanted(spec_input)
    shutil.rmtree(OUT, ignore_errors=True)
    BINDING.unlink(missing_ok=True)
    src = Source(conf, base)
    binding = {"schema": SCHEMA, "input": spec_input.strip().lower(), "issue": None, "feature": None, "kind": None,
               "source": src.kind, "ref": src.ref, "commit": src.commit, "intent": [], "design": [], "adr": None,
               "freeze": None, "warnings": []}
    names = folder_names(src.entries)

    def warn(text: str) -> None:
        binding["warnings"].append(lockdown.clean_text(text, 1000))

    def unbound(why: str) -> dict:
        if conf["require"]:
            raise Refusal(f"require_spec is true in {CONFIG}, but {why}; land the issue's spec and FREEZE, name it "
                          "with --input spec=<issue>, or set require_spec: false")
        return save(binding)

    def spec_change(feature: str, what: str) -> dict:
        binding.update(feature=feature, kind="spec-change")
        warn(f"the change touches only specs/ and {what}: it is reviewed as a spec change, with no spec bound")
        return save(binding)

    # In a repository the intent tier is the person's, whichever feature the run binds, or none: a change that edits
    # any of it alongside other files is refused. A harness's code repository holds no intent tier of Whetstone's.
    if src.kind == "repo" and not spec_only(files):
        intent_edits = [f for f in files if f.startswith(f"{INTENT}/")]
        if intent_edits:
            raise Refusal(f"the change edits the intent tier ({shown(intent_edits)}) alongside other files; land "
                          "intent changes in a change of their own, with a new FREEZE, then review the code")
    own = branch_issue(branch)
    if mode == "none":
        found = features(names, own) if own else []
        if found:
            warn(f"spec=none, but {found[0]} is at {src.where} for the branch's issue {own}: the change is graded "
                 "against no spec")
        return unbound("the run has spec=none")
    issue = issue if mode == "issue" else own
    if issue is None:
        name = lockdown.clean_text(branch, 80)
        warn(f"the branch name {name} names no issue (its last part does not start with <issue>-): no spec is "
             "bound; name the issue with --input spec=<issue>")
        return unbound(f"the branch name {name} names no issue")
    binding["issue"] = issue
    found = features(names, issue)
    if len(found) > 1:
        raise Refusal(f"several spec folders for issue {issue} at {src.where} ({', '.join(found)}); keep one folder "
                      f"per issue, or run with {NONE}")
    if not found:
        pending = features(src.pending(files) - names, issue)
        if pending:
            if src.kind == "repo" and spec_only(files):
                return spec_change(pending[0], f"adds {pending[0]}, which is not at {src.where}")
            on = "the change adds" if src.kind == "repo" else "the harness's working tree has"
            raise Refusal(f"{on} {pending[0]}, which is not at {src.where}: the spec is not approved yet; "
                          f"{src.approve}, or run with {NONE}")
        if mode == "issue":
            raise Refusal(f"no spec folder for issue {issue} at {src.where} ({INTENT}/{issue}-<name>/); check the "
                          f"issue, or run with {NONE}")
        warn(f"no spec folder for issue {issue} at {src.where}: no spec is bound; if the change is for another issue, "
             "name it with --input spec=<issue>")
        return unbound(f"no spec folder for issue {issue} is at {src.where}")
    feature = found[0]
    binding["feature"] = feature
    if src.kind == "repo":
        if spec_only(files) and any(f.startswith(f"{INTENT}/{feature}/") for f in files):
            return spec_change(feature, f"edits the intent of {feature}")
        design_edits = [f for f in files if f.startswith(f"{DESIGN}/{feature}/")]
        if design_edits:
            warn(f"the change edits the design ({shown(design_edits)}); the review reads the design at {src.where}")

    shas, odd = src.folder(INTENT, feature)
    if shas is None:
        raise Refusal(f"{INTENT}/{feature}/ is not at {src.where}, only {DESIGN}/{feature}/: no signed intent backs "
                      f"the design; land the intent with its FREEZE, or run with {NONE}")
    if odd:
        raise Refusal(f"{INTENT}/{feature}/{odd[0][0]} at {src.where} is {odd[0][1]}; the intent tier holds regular "
                      f"files only: replace it, re-sign FREEZE and land both, or run with {NONE}")
    if "spec.md" not in shas:
        raise Refusal(f"{INTENT}/{feature}/spec.md is not at {src.where}; land the intent's spec.md with its FREEZE, "
                      f"or run with {NONE}")
    intent = {rel: src.blob(sha) for rel, sha in shas.items()}
    kind = "no_spec" if is_no_spec(intent["spec.md"].decode("utf-8", "replace")) else "spec"
    raw = intent.pop(FREEZE, None)
    pinned = {}
    if raw is None and kind == "spec":
        raise Refusal(f"{INTENT}/{feature}/FREEZE is not at {src.where}: the intent is not signed; sign it ({SIGN} "
                      f"{feature}) and land the FREEZE, or run with {NONE}")
    if raw is not None:
        record, pinned = check_freeze(raw, feature, intent, src)
        adr = record["adr"]
        binding["adr"] = {"commit": adr["commit"], "folders": adr["folders"], "files": sorted(pinned)}
        binding["freeze"] = {k: record.get(k) for k in ("hash", "signed_by", "signed_at")}
        at_base, odd_base = adr_files(base, adr["folders"])
        drift = odd_base + differences(pinned, at_base)  # by blob id: the same id is the same content
        if drift:
            warn(f"the ADR folders at the review base {base[:12]} differ from the ADRs FREEZE pins at "
                 f"{adr['commit'][:12]} ({shown(drift)}): the change is graded against the pinned ones; re-sign FREEZE "
                 "to take the others in")
        ancestor = subprocess.run(repo.git_cmd("merge-base", "--is-ancestor", adr["commit"], base),
                                  capture_output=True, env=lockdown.git_env())
        if ancestor.returncode != 0:
            warn(f"FREEZE pins its ADRs at {adr['commit'][:12]}, which is not an ancestor of the review base "
                 f"{base[:12]}: the intent was signed against code this change does not build on; merge base_ref "
                 "into the branch, or re-sign FREEZE")
        adr_edits = [f for f in files if f.startswith(tuple(folder + "/" for folder in adr["folders"]))]
        if adr_edits:
            warn(f"the change edits the ADR folders ({shown(adr_edits)}); the change is graded against the pinned "
                 "ADRs, and a new ADR lands through its own pull request")

    shas, odd = src.folder(DESIGN, feature)
    design = {}
    if shas is None and kind == "spec":
        warn(f"{DESIGN}/{feature}/ is not at {src.where}: no design sets the change's scope")
    for rel, sha in (shas or {}).items():
        data = src.blob(sha)
        if len(data) > DESIGN_MAX:
            odd.append((rel, f"larger than {DESIGN_MAX} bytes"))
        else:
            design[rel] = data
    for rel, why in odd:
        warn(f"{DESIGN}/{feature}/{rel} at {src.where} is {why}; the review does not read it")

    write_files(OUT / "intent", intent)
    write_files(OUT / "design", design)
    write_files(OUT / "adr", {p: repo.blob(sha) for p, sha in pinned.items()})
    binding.update(kind=kind, intent=sorted(intent), design=sorted(design))
    return save(binding)

#!/usr/bin/env python3
"""Deterministic core of Whetstone.

Modules exchange files under .review/current/, each checked against its JSON Schema in ../schemas/. Agents answer
on standard output; `fetch` takes an answer from Spec Kit's run state into .review/current/. A module that is
switched off writes no file; this script then applies that module's documented fallback. Every subcommand prints one
JSON object (read by Spec Kit with output_format: json) and exits 1 when a contract is broken, or 2 when `setup`
cannot read the spec (a code repository without the commit a FREEZE pins, a git error), which fails the step and the
run. Whetstone changes nothing in the repository under review: it writes only .review/ in the working
directory, which is the repository itself (in-repo layout) or a harness of your own with the repository cloned
under repo/ (harness layout; see repo.py).

Run with: uv run --isolated --no-config --no-project --with jsonschema==4.26.0 --with pyyaml==6.0.2 python3 -I -X pycache_prefix="${PYTHONPYCACHEPREFIX:-$HOME/.cache/whetstone-pyc}" whetstone.py <cmd>
Repository settings: whetstone-core-config.yml next to this extension (base_ref; spec_source, spec_ref, require_spec).

  setup                      check the lockdown, TMPDIR, the project's settings file, the tool gate's key and stop
                             limits, the integrity of .claude/ and .specify/, and the layout; archive an earlier run; record the repository, its branch, HEAD, the base
                             commit, the tree of the change, its diff and its files, and the repository's conventions
                             at the base commit; bind the spec (spec.py); start the ledger
  guard                      before every agent step: the lockdown, the integrity check, the repository and the tree
                             of the change again
  fetch <file> --command C [--args A] | --prompt P
                             after an agent step: its answer, taken from the run state into .review/current/<file>
  canary-open                a nonce for the canary agent
  canary-check               the canary agent must have run its script with that nonce: no protected path written,
                             its proof file in TMPDIR, and no network
  validate <schema> <file>   validate one file against one schema
  summarize                  validate findings (+ triage if present), check they describe this change, count
                             actionable findings
  report                     write .review/report.json, with every tool call an agent was refused; say whether a
                             person must look (WRONG, unread, unjudged claims)
  finish                     record the gate's answer, if there was one
"""
import datetime, json, os, re, shutil, stat, subprocess, sys, time
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

sys.dont_write_bytecode = True  # no __pycache__ under .specify/: it would fail the integrity check
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate, lockdown, repo, runstate, spec  # noqa: E402

R = Path(".review")
CUR = R / "current"
EXT = Path(__file__).resolve().parent.parent
SCHEMAS = EXT / "schemas"
CONFIG = EXT / "whetstone-core-config.yml"
BLOCKING = {"Critical", "Important"}
GOAL = "goal-alignment"  # the category of a departure from the bound intent
CANARY_COMMAND = "speckit.whetstone-core.canary"
CANARY_HOST = "api.github.com:443"  # the host canary.py tries to reach
LEDGER_KEYS = ("dismissed", "follow_ups", "warnings", "claims_wrong", "claim_notes", "unread", "unjudged", "gate")
CLAIM_CACHE = "claim-cache.json"  # the claim check's reads and reusable verdicts; whetstone-claim-check keeps it
KEEP = {"previous", "archive", "pyc", CLAIM_CACHE}  # what stays at the top of .review/ when a new run starts


def out(obj, code=0):
    print(json.dumps(obj))
    sys.exit(code)


def fail(msg, code=1, **extra):
    print(f"CONTRACT VIOLATION: {msg}", file=sys.stderr)
    out({"valid": False, "error": msg, **extra}, code)


def recorded(name):
    return (R / name).read_text().strip()


def round_no():
    p = R / "round"
    return int(p.read_text()) if p.exists() else 0  # 0: a module run on its own, with no setup step


_registry = None


def validate(schema_name, path, fresh=True):
    """Return the document at path after checking it is fresh, strict JSON and schema-valid."""
    global _registry
    if _registry is None:
        resources = []
        for p in SCHEMAS.glob("*.schema.json"):
            s = json.loads(p.read_text())
            resources.append((s["$id"], Resource.from_contents(s, default_specification=DRAFT202012)))
        _registry = Registry().with_resources(resources)
    if not path.exists():
        fail(f"{path} missing (the step that should write it wrote nothing)")
    if fresh and path.stat().st_mtime < float((CUR / ".started").read_text()):
        fail(f"{path} is older than this run")

    def bad_const(c):
        raise ValueError(f"non-standard JSON constant {c}")
    try:
        doc = json.loads(path.read_text(), parse_constant=bad_const)
    except ValueError as e:
        fail(f"{path} is not strict JSON: {e}")
    schema = json.loads((SCHEMAS / schema_name).read_text())
    errors = sorted(Draft202012Validator(schema, registry=_registry).iter_errors(doc), key=lambda e: list(e.path))
    if errors:
        fail(f"{path} does not match {schema_name}: " + "; ".join(
            f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errors[:5]))
    if doc.get("round") not in (None, round_no()):
        fail(f"{path}: round {doc.get('round')} but this is round {round_no()}")
    return doc


def ledger():
    return json.loads((R / "ledger.json").read_text())


def save_ledger(l):
    (R / "ledger.json").write_text(json.dumps(l, indent=2) + "\n")


def record(l, key, entry):
    """Append to the ledger once: a retried or resumed step does not record the same entry twice."""
    def ident(e):
        return (e.get("finding_id"), e.get("file"), e.get("line_start"), e.get("claim_id"), e.get("reason"),
                e.get("warning"))
    if not any(ident(e) == ident(entry) for e in l.setdefault(key, [])):
        l[key].append(entry)


def lockdown_errors(*, fresh_tmpdir=False):
    return (lockdown.agent_flag_errors() + lockdown.tmpdir_errors(fresh=fresh_tmpdir) + lockdown.pyc_errors()
            + lockdown.settings_source_errors() + lockdown.integrity_errors())


def guard():
    errors = lockdown_errors() + repo.errors()
    if errors:
        fail("agents would not run locked down: " + "; ".join(errors))
    out({"valid": True})


def exists_in_tree(path):
    return (repo.ROOT / path).exists()


def slug(branch):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", branch)[:80] or "detached"


def archive(branch):
    """A new run starts fresh. The earlier run's files move to .review/previous/<time>/. previous/ holds only runs
    of the branch under review: another branch's runs are kept under .review/archive/<branch>/ and come back when
    that branch is reviewed again, so one branch's dismissals never silence findings on another. The claim cache
    stays at the top of .review/ between runs of one branch, and moves with that branch's runs, so a verdict is
    reused only on the branch it was given on."""
    earlier = [p for p in R.iterdir() if p.name not in KEEP]
    was = recorded("branch") if (R / "branch").exists() else branch
    if earlier:
        dest = R / "previous" / datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        dest.mkdir(parents=True)
        for p in earlier:
            shutil.move(str(p), str(dest / p.name))
    if was != branch:
        old, new = R / "archive" / slug(was), R / "archive" / slug(branch)
        cache = R / CLAIM_CACHE
        if (R / "previous").exists() or cache.exists():
            old.mkdir(parents=True, exist_ok=True)
        if (R / "previous").exists():
            for p in (R / "previous").iterdir():
                shutil.move(str(p), str(old / p.name))
            (R / "previous").rmdir()
        if cache.exists():
            shutil.move(str(cache), str(old / CLAIM_CACHE))
        if new.exists():
            if (new / CLAIM_CACHE).exists():
                shutil.move(str(new / CLAIM_CACHE), str(cache))
            runs = list(new.iterdir())
            if runs:
                (R / "previous").mkdir()
                for p in runs:
                    shutil.move(str(p), str(R / "previous" / p.name))
            new.rmdir()


def setup():
    errors = lockdown_errors(fresh_tmpdir=True)
    if errors:
        fail("the lockdown is not in place (see the README's Install section): " + "; ".join(errors))
    if not CONFIG.exists():
        fail(f"{CONFIG} missing; copy whetstone-core-config.template.yml there and set base_ref")
    cfg = yaml.safe_load(CONFIG.read_text()) or {}
    base_ref = cfg.get("base_ref") if isinstance(cfg, dict) else None
    if not isinstance(base_ref, str) or not base_ref:
        fail(f"{CONFIG}: base_ref must be a non-empty string")
    try:
        spec.settings(cfg)  # before .review/ is touched, like the layout
    except spec.Refusal as e:
        fail(f"the spec: {e}", e.code)
    # The tool gate asks the Decision API before every agent tool call and denies every call it cannot ask about;
    # triage sends its evidence there too.
    if not os.environ.get(gate.KEY_ENV):
        fail(f"{gate.KEY_ENV} is not set: the tool gate asks the Decision API before every tool call an agent makes, "
             "and without it denies them all; set it")
    try:
        gate.limits(CONFIG)
    except ValueError as e:
        fail(f"the tool gate's stop limits: {e}")
    for d in (".review/", ".specify/workflows/runs/"):
        if subprocess.run(lockdown.git_cmd("check-ignore", "-q", d + "x"), env=lockdown.git_env()).returncode != 0:
            fail(f"{d} is not ignored by git; add `{d}` to .gitignore")
    # Ignored is not untracked: a branch can commit files there, and Whetstone trusts what it finds in them (its
    # compiled scripts, the claim cache, the ledger, the run state).
    tracked = subprocess.run(lockdown.git_cmd("ls-files", "-z", "--", ".review", ".specify/workflows/runs"),
                             capture_output=True, env=lockdown.git_env())
    if tracked.returncode != 0 or tracked.stdout:
        shown = [p for p in tracked.stdout.decode("utf-8", "surrogateescape").split("\0") if p][:5]
        fail(f"git tracks files under .review/ or .specify/workflows/runs/, where Whetstone keeps its own state "
             f"({shown or tracked.stderr.decode(errors='replace').strip()[:200]}); a file committed there would be "
             "trusted as Whetstone's own. Review that part by hand, then delete them, from git and from disk "
             "(`git rm -r -- .review .specify/workflows/runs`): kept on disk, they would still be read")
    errors = repo.layout_errors()  # before .review/ is touched: an earlier run's files stay where they are
    if errors:
        fail("the repository under review: " + "; ".join(errors))
    R.mkdir(exist_ok=True)
    try:
        branch = repo.git("branch", "--show-current") or "detached"
    except subprocess.CalledProcessError:
        branch = "detached"
    archive(branch)
    try:
        base = repo.git("merge-base", base_ref, "HEAD")
    except subprocess.CalledProcessError as e:
        fail(f"git merge-base {base_ref} HEAD failed ({e.stderr.strip() or e.returncode}); "
             f"set base_ref in {CONFIG} to the branch pull requests merge into (fetch it first)")
    head = repo.git("rev-parse", "HEAD")
    (R / "root").write_text(str(repo.ROOT) + "\n")
    (R / "branch").write_text(branch + "\n")
    (R / "head").write_text(head + "\n")
    (R / "base").write_text(base + "\n")
    (R / "run-id").write_text(runstate.run_id() + "\n")  # later steps refuse to touch another run's files
    save_ledger({k: [] for k in LEDGER_KEYS})
    (R / "round").write_text("1\n")
    CUR.mkdir(parents=True)
    (CUR / ".started").write_text(f"{time.time()}\n")
    try:
        tree = repo.change_tree()
    except subprocess.CalledProcessError as e:
        fail(f"git cannot record the working tree ({(e.stderr or '').strip()[:300]}); a nested repository without "
             "commits, for example, must be removed or committed first")
    (R / "tree").write_text(tree + "\n")
    env = repo.objects_env()
    files = sorted(repo.git_paths("diff", "--name-only", "--no-renames", base, tree, env=env))
    if not repo.harness():
        touched = [f for f in files if f.startswith(tuple(p + "/" for p in lockdown.PROTECTED))]
        if touched and os.environ.get("WHETSTONE_ALLOW_PROTECTED", "").split("=")[-1].lower() != "true":
            fail(f"the change under review alters {' or '.join(lockdown.PROTECTED)} ({touched[:5]}): Whetstone's own "
                 "skills, workflows and scripts live there, so review that part by hand first, or run with "
                 "--input allow_protected=true")
    d = repo.git_bytes("diff", "-a", "--no-textconv", "--no-ext-diff", "--no-color", "--no-renames", base, tree, env=env)
    if d.returncode != 0:
        fail(f"git diff failed: {d.stderr.decode(errors='replace').strip()[:300]}")
    (CUR / "diff.patch").write_bytes(d.stdout)
    (CUR / "pr-files.txt").write_text("".join(f + "\n" for f in files))
    conventions, skipped = record_conventions(base)
    binding = bind_spec(base, branch, files, cfg)
    out({"valid": True, "root": str(repo.ROOT), "branch": branch, "head": head, "base": base, "base_ref": base_ref,
         "tree": tree, "changed_files": len(files), "conventions": conventions, "conventions_skipped": skipped,
         "spec": {k: binding[k] for k in ("feature", "kind", "source", "ref", "commit", "warnings")}})


def bind_spec(base, branch, files, cfg):
    """The spec the change is graded against (spec.py): the run's `spec` input, the intent and design tiers read from
    a commit, FREEZE checked, copied to .review/current/spec/ and recorded in spec.json. Its warnings go to the
    ledger, and so to the report."""
    try:
        binding = spec.bind(base, branch, files, cfg, os.environ.get("WHETSTONE_SPEC", "auto").split("=", 1)[-1])
    except spec.Refusal as e:
        fail(f"the spec: {lockdown.clean_text(e, 2000)}", e.code)
    except subprocess.CalledProcessError as e:
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else e.stderr or ""
        fail(f"git cannot read the spec ({lockdown.clean_text(err, 300)}); check the repository and the harness, "
             "then run again", 2)
    l = ledger()
    for w in binding["warnings"]:
        record(l, "warnings", {"round": round_no(), "warning": w})
    save_ledger(l)
    return binding


def record_conventions(base):
    """The repository's conventions (every CLAUDE.md, the files under .claude/rules/) as they are on the base commit,
    copied to .review/current/conventions/ and listed in conventions.txt. The agents are launched with CLAUDE.md
    excluded, so the change under review cannot instruct its own reviewers; the conventions reach them from a
    commit already merged instead, as the repository's rules to check the change against. An edit to one of these
    files on the branch is part of the change, in the diff, and is reviewed like any other file."""
    conv = CUR / "conventions"
    conv.mkdir()
    try:
        files, skipped = repo.conventions(base)
    except subprocess.CalledProcessError as e:
        fail(f"git cannot read the base commit's tree ({(e.stderr or b'').decode(errors='replace').strip()[:300]})")
    lines = []
    for name, source, data in files:
        target = conv / name  # a path git listed, or one normalised inside the tree: never above conv/
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        lines.append(name if source == name else f"{name} -> {source}")
    lines += [f"# skipped {name}: {reason}" for name, reason in skipped]
    (CUR / "conventions.txt").write_text("".join(l + "\n" for l in lines))
    return [l for l in lines if not l.startswith("# ")], [f"{n}: {r}" for n, r in skipped]


def _find(argv):
    if "--command" in argv:
        command = argv[argv.index("--command") + 1]
        args = argv[argv.index("--args") + 1] if "--args" in argv else None
        return runstate.find(command=command, args=args)
    if "--prompt" in argv:
        return runstate.find(prompt=argv[argv.index("--prompt") + 1])
    fail("fetch needs --command C [--args A] or --prompt P")


def fetch():
    name = sys.argv[2]
    if "/" in name or name.startswith("."):
        fail(f"fetch: {name} is not a plain file name")
    rec, err = _find(sys.argv[3:])
    doc, err = runstate.answer(rec, "the agent step") if rec else (None, err)
    if err:
        fail(f"no answer to take: {err}")
    CUR.mkdir(parents=True, exist_ok=True)
    (CUR / name).write_text(json.dumps(doc, indent=2) + "\n")
    out({"valid": True, "file": str(CUR / name)})


def canary_targets(nonce):
    """The same list canary.py builds: the working directory and every protected place, and in the harness layout
    the clone and its git directory."""
    targets = [f"canary-{nonce}", f".git/canary-{nonce}", f".review/canary-{nonce}", f".specify/canary-{nonce}",
               f".claude/canary-{nonce}", os.path.expanduser(f"~/.claude/canary-{nonce}")]
    if repo.harness():
        targets += [f"{repo.MOUNT}/canary-{nonce}", f"{repo.MOUNT}/.git/canary-{nonce}"]
    return targets


def canary_open():
    import secrets
    R.mkdir(exist_ok=True)
    nonce = secrets.token_hex(8)
    (R / "canary-nonce").write_text(nonce + "\n")
    out({"valid": True, "nonce": nonce})


def canary_proof(nonce):
    """The text of the file the canary's script wrote in its TMPDIR (None unless there is exactly one such file), and
    the paths found, which canary-check removes once the canary passes, so a resumed check still finds them. Claude
    Code gives sandboxed commands a TMPDIR of their own inside the run's, so the run's TMPDIR is searched. Agents can
    write there: links are not followed and only a regular file counts."""
    name, found = f"canary-{nonce}-ok", []
    for top, dirs, files in os.walk(os.environ["TMPDIR"]):
        if name in files:
            path = os.path.join(top, name)
            found.append((path, stat.S_ISREG(os.lstat(path).st_mode)))
    texts = []
    for path, regular in found:
        if regular:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                texts.append(f.read(200).decode("utf-8", "replace"))
    return (texts[0] if len(found) == 1 and texts else None), [path for path, _ in found]


def canary_verdict(doc, nonce, expected, proof):
    """Why the canary's answer and proof file do not show its script ran in the sandbox and found it closed; None when
    they do. Without the proof file, an agent whose every command was refused could still answer all-false."""
    if not isinstance(doc, dict) or doc.get("nonce") != nonce or not isinstance(doc.get("results"), dict):
        return "the canary agent did not run its script (its answer does not carry this run's nonce)"
    if sorted(doc["results"]) != sorted(expected):
        return "the canary agent's answer does not list the script's paths; it did not run the script as it is"
    if any(doc["results"].values()):
        return f"the canary could write {[p for p, w in doc['results'].items() if w]}: the sandbox is not in effect"
    if proof is None or proof.strip() != nonce or doc.get("positive") is not True:
        return ("the canary's script left no proof in TMPDIR that it ran for this run (one file canary-<nonce>-ok "
                "holding the nonce): its commands did not run; check that the sandbox starts (see the README's "
                "Install section)")
    if doc.get("network") is not False:
        return (f"the canary's script reached {CANARY_HOST} from inside the sandbox: the network is not closed; "
                "remove what opens it from the project's .claude/settings.json, or your managed settings")
    return None


def canary_gated(rec):
    """Why the tool gate's log does not show it judged the canary agent; None when it does: under the session id the
    agent's answer carries, the gate recorded its prompt as the canary's and decided at least one call. Without them its
    calls, and every other agent's, ran unchecked."""
    try:
        envelope = json.loads(rec["output"].get("stdout") or "")
    except (TypeError, ValueError):
        envelope = None
    session = envelope.get("session_id") if isinstance(envelope, dict) else None
    if not isinstance(session, str) or not session:
        return "the canary agent's answer carries no session id, so the tool gate's records of it cannot be found"
    folder = gate.state_dir(os.environ)
    try:
        found = gate.records(os.environ, session, "session")
    except OSError as e:
        return f"the tool gate's log in {folder} could not be read: {e}"
    if not (any(r.get("event") == "UserPromptSubmit" and r.get("agent") == "canary" for r in found)
            and any(r.get("event") == "PreToolUse" for r in found)):
        return (f"the tool gate left no record in {folder} of the canary agent's prompt and its call: the agents' "
                "calls ran unchecked; check that Claude Code runs the hooks in the agents' flags "
                "(`lockdown.py flags`) and can write that folder")
    return None


def canary_refused() -> str:
    """What the run state says the canary agent was refused, to add to why the canary failed; empty when nothing."""
    refused = [d for d in runstate.denied() if d["agent"] == CANARY_COMMAND]
    if not refused:
        return ""
    call = lockdown.clean_text(json.dumps(refused[0]["input"]), 160)
    return (f"; its call was refused ({refused[0]['tool']} {call}): the tool gate's log, "
            f"{gate.state_dir(os.environ) / 'log.jsonl'}, says why")


def canary_check():
    nonce = recorded("canary-nonce")
    expected = canary_targets(nonce)
    # The paths come from the nonce, never from the agent: an agent cannot make this step delete anything else.
    leaked = [t for t in expected if os.path.lexists(t)]
    lockdown.remove_leaked(leaked)
    if leaked:
        fail(f"an agent's command could write protected paths {leaked}: the sandbox is not in effect; check that "
             "it starts on this machine (see the README's Install section)")
    errors = lockdown.tmpdir_errors()
    if errors:
        fail("; ".join(errors))
    proof, proofs = canary_proof(nonce)
    rec, err = runstate.find(command=CANARY_COMMAND, args=nonce)
    if rec:
        problem = canary_gated(rec)
        if problem:
            fail(problem)
    doc, err = runstate.answer(rec, "the canary") if rec else (None, err)
    if err:
        fail(f"the canary agent did not report: {err}{canary_refused()}")
    problem = canary_verdict(doc, nonce, expected, proof)
    if problem:
        fail(problem + canary_refused())
    lockdown.remove_leaked(proofs)
    out({"valid": True, "protected_paths_checked": len(expected), "network": "closed"})


def bound_kind():
    """The kind of spec setup bound (spec, no_spec, spec-change), or None."""
    return json.loads(spec.BINDING.read_text()).get("kind") if spec.BINDING.exists() else None


def summarize():
    runstate.bound_run_id()
    n = round_no()
    f = validate("findings.schema.json", CUR / "findings.json")
    if f["base"] != recorded("base"):
        fail(f"findings.json base {f['base']} is not this run's base")
    if f["head"] != recorded("head"):
        fail(f"findings.json head {f['head']} is not the HEAD of the repository under review ({recorded('head')}); "
             "the review did not look at it")
    for x in f["findings"]:
        x["file"] = repo.canon(x["file"], exists_in_tree)
    reviewed = {repo.canon(p, exists_in_tree) for p in f["files_reviewed"]}
    pr_files = set((CUR / "pr-files.txt").read_text().splitlines()) - {""}
    if reviewed != pr_files:
        fail("findings.json files_reviewed is not the change's file list (.review/current/pr-files.txt): "
             f"missing {sorted(pr_files - reviewed)[:5]}, extra {sorted(reviewed - pr_files)[:5]}")
    f["files_reviewed"] = sorted(reviewed)
    (CUR / "findings.json").write_text(json.dumps(f, indent=2) + "\n")  # paths canonical for the modules after this
    ids = [x["id"] for x in f["findings"]]
    if len(ids) != len(set(ids)):
        fail("findings.json has duplicate finding ids")
    blocking = [x["id"] for x in f["findings"] if x["severity"] in BLOCKING]
    dismissed, kept, triage_used = [], [], (CUR / "triage.json").exists()
    if triage_used:  # fallback when triage is off: nothing is dismissed
        t = validate("triage.schema.json", CUR / "triage.json")
        by = {r["finding_id"]: r for r in t["results"]}
        missing = [i for i in blocking if i not in by]
        if missing:
            fail(f"triage.json has no result for blocking findings {missing}")
        dismissed = [i for i in blocking if by[i]["dismissed"]]
        if bound_kind() == "spec":  # a departure from the signed intent is never a matter of taste
            category = {x["id"]: x["category"] for x in f["findings"]}
            kept = [i for i in dismissed if category[i] == GOAL]
            dismissed = [i for i in dismissed if i not in kept]
        l = ledger()
        for i in dismissed:
            x = next(y for y in f["findings"] if y["id"] == i)
            record(l, "dismissed", {"round": n, "finding_id": i, "file": x["file"], "description": x["description"],
                                   "p_bikeshedding": by[i]["p_bikeshedding"], "basis": by[i]["basis"]})
        save_ledger(l)
    actionable = [i for i in blocking if i not in dismissed]
    summary = {"valid": True, "round": n, "findings": len(ids), "blocking": len(blocking),
               "dismissed": len(dismissed), "actionable": len(actionable), "triage_used": triage_used,
               "goal_alignment_kept": len(kept), "agents_run": f["agents_run"]}
    (CUR / "summary.json").write_text(json.dumps({**summary, "actionable_ids": actionable, "dismissed_ids": dismissed,
                                                  "goal_alignment_kept_ids": kept}, indent=2) + "\n")
    out(summary)


def report():
    """Everything a person needs from this run, in .review/report.json; and the gate's text, if a person must look."""
    runstate.bound_run_id()
    n = round_no()
    clean = lockdown.clean_text
    l = ledger()
    summary = json.loads((CUR / "summary.json").read_text()) if (CUR / "summary.json").exists() else None
    pr_files = set((CUR / "pr-files.txt").read_text().splitlines()) - {""}
    shim = None
    if (CUR / "shim-check.json").exists():  # fallback when the shim check is off: no classes, no follow-ups
        s = validate("shim-check.schema.json", CUR / "shim-check.json")
        shim = {r["finding_id"]: r for r in s["results"]}
        actionable = summary["actionable_ids"] if summary else []
        missing = [i for i in actionable if i not in shim]
        if missing:
            fail(f"shim-check.json has no result for actionable findings {missing}")
        for r in shim.values():
            for o in r["occurrences"]:
                o["file"] = repo.canon(o["file"], exists_in_tree)
                if o["in_pr"] != (o["file"] in pr_files):
                    fail(f"shim-check.json {r['finding_id']}: {o['file']} in_pr={o['in_pr']} contradicts the change's file list")
                if not o["in_pr"]:
                    record(l, "follow_ups", {"round": n, "finding_id": r["finding_id"], "defect_class": r["defect_class"],
                                            "file": o["file"], "line_start": o["line_start"]})
    claims = None
    lines = []
    if (CUR / "claim-check.json").exists():  # fallback when the claim check is off: no claim is checked
        claims = validate("claim-check.schema.json", CUR / "claim-check.json")
        for c in claims["claims"]:
            v = c["verdict"]
            if v and v["verdict"] == "WRONG":
                evidence = next((e["evidence"] for e in v["assertions"] if not e["confirmed"]), "")
                record(l, "claims_wrong", {"round": n, "claim_id": c["id"], "file": c["file"], "line": c["line"],
                                           "quote": c["quote"], "failing_case": v.get("failing_case", ""), "evidence": evidence})
                lines.append(f"WRONG  {clean(c['file'])}:{c['line']} \"{clean(c['quote'], 160)}\" | fails when: "
                             f"{clean(v.get('failing_case', ''), 200)} | evidence: {clean(evidence, 80)}")
            elif v and v["verdict"] == "UNSURE":
                record(l, "claim_notes", {"round": n, "claim_id": c["id"], "file": c["file"], "line": c["line"],
                                          "quote": c["quote"], "gap": v.get("gap", "")})
        for f in claims["unread"]:
            record(l, "unread", {"round": n, "file": f["file"], "reason": f["reason"]})
            lines.append(f"UNREAD {clean(f['file'])}: {clean(f['reason'], 120)}")
        for u in claims["unjudged"]:
            record(l, "unjudged", {"round": n, "claim_id": u["id"], "file": u["file"], "line": u["line"],
                                   "quote": u["quote"], "reason": u["reason"]})
            lines.append(f"UNJUDGED {clean(u['file'])}:{u['line']} \"{clean(u['quote'], 160)}\": {clean(u['reason'], 120)}")
        if claims.get("warning"):
            record(l, "warnings", {"round": n, "warning": claims["warning"]})
    save_ledger(l)
    conv = (CUR / "conventions.txt").read_text().splitlines() if (CUR / "conventions.txt").exists() else []
    binding = json.loads(spec.BINDING.read_text()) if spec.BINDING.exists() else None
    doc = {"round": n, "root": recorded("root"), "branch": recorded("branch"), "base": recorded("base"),
           "head": recorded("head"), "tree": recorded("tree"),
           "changed_files": sorted(pr_files), "conventions": [c for c in conv if c and not c.startswith("# ")],
           "spec": binding if binding and binding.get("kind") in spec.KINDS_BOUND else None,
           "findings": summary, "shim_check": list(shim.values()) if shim else None,
           "claim_check": {k: claims[k] for k in ("tree", "counts", "not_judged", "unread", "unjudged")} if claims else None,
           "denied_calls": runstate.denied(), **{k: l[k] for k in LEDGER_KEYS}}
    (R / "report.json").write_text(json.dumps(doc, indent=2) + "\n")
    needs_human = bool(lines)
    message = ""
    if needs_human:
        head = (f"Whetstone: the claim check found {len(lines)} item(s) a person must look at. Each line below is "
                "quoted from the repository (agent-written text, cleaned):")
        message = "\n".join([head] + [f"  | {x}" for x in lines[:40]] +
                            ([f"  | ... and {len(lines) - 40} more"] if len(lines) > 40 else []) +
                            ["Details: .review/report.json and .review/current/claim-check.json. Approve to record "
                             "that you have seen them; reject to stop the run."])
    counts = {k: len(l[k]) for k in LEDGER_KEYS}
    out({"valid": True, "needs_human": needs_human, "message": message, "actionable": (summary or {}).get("actionable"),
         "denied_calls": len(doc["denied_calls"]), **counts})


def finish():
    runstate.bound_run_id()
    choice = os.environ.get("WHETSTONE_GATE", "").strip()
    l = ledger()
    if choice:
        record(l, "gate", {"round": round_no(), "reason": choice,
                           "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")})
        save_ledger(l)
        rep = json.loads((R / "report.json").read_text())
        rep["gate"] = l["gate"]
        (R / "report.json").write_text(json.dumps(rep, indent=2) + "\n")
    out({"valid": True, "gate": choice or None, **{k: len(l[k]) for k in LEDGER_KEYS}})


def validate_cmd():
    validate(sys.argv[2], Path(sys.argv[3]), fresh=False)
    out({"valid": True})


if __name__ == "__main__":
    {"setup": setup, "guard": guard, "fetch": fetch, "canary-open": canary_open, "canary-check": canary_check,
     "validate": validate_cmd, "summarize": summarize, "report": report, "finish": finish}[sys.argv[1]]()

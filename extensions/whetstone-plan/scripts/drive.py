#!/usr/bin/env python3
"""Start or resume one of the planner's workflows from the project, then print where the run stands as JSON:
whetstone-plan, its Intent mode, or whetstone-design, its interactive Design mode.

    drive.py start <spec file> <issue> <spec dir>      a new scope (Intent mode)
    drive.py rescope <spec file> <issue> <spec dir>    a rescope (Intent mode)
    drive.py design <feature>                          the design of a feature whose intent is signed (Design mode)
    drive.py verdict <run id> <gate> <value>           the person's verdict at the gate the run is paused at
    drive.py resume <run id> [--after-person]          run on from where the run stopped; takes no input

The workflows, their preset and this extension are installed by the whetstone-planner bundle (`install.sh --plan`) and
committed with it, so a run installs nothing.

Values reach specify as argv, never through a shell: issue and ruling text routinely carry backticks.
The report is read from the run's state.json because the specify CLI prints only a generic error for a
failed step; the step's own stderr is recorded nowhere else.

The report names the file a paused gate shows (`show`), whether a failed check found open clarification markers
(`open_markers`), the close a `not worth doing` pick leaves to the person (`close`), when a run that leaves an
intent completes, the sign-off the person runs themselves (`sign`), and when a design run completes, the design folder
the person reads and commits (`design`).

A run's inputs are fixed when it starts. After that, `verdict` passes one gate's verdict, only at the gate the run is
paused at and only as one of that gate's options, and `resume` passes nothing, so no later call retargets the run.

The planning agents' flags allow nothing on their own: the tool gate grants or denies each call, so an agent whose
hooks do not run gets only what Claude Code allows without them: reads in the project, and what the project's shared
settings or a skill it runs allow. Each call of specify tags the gate's records with a run tag of its own,
and the calls the gate denied the call's agents are listed in the report (`denied_calls`), or, when the gate's log
cannot be read, why (`gate_log`). Once specify has made a run, the report is always printed: when specify itself
failed, with its output under `specify_error`, and the call exits 1.

Every start, verdict and resume is logged to `drive.jsonl` in the run's folder. After 3 failed resumes in a row at one
step, or 20 failed resumes in the run, `resume` stops and hands the run to the person; `resume --after-person` runs
it once anyway and starts both counts again. This guards against a loop, not against tampering: the log is a plain
file in the run's folder, which your session's file tools are denied and the gate's rules forbid, but which a command
the gate lets through, or you, can still write.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate  # noqa: E402
import linear_issue  # noqa: E402
import plan_config  # noqa: E402
import no_spec  # noqa: E402
import spec_folder  # noqa: E402

RUNS = Path(".specify/workflows/runs")
WORKFLOW, DESIGN = "whetstone-plan", "whetstone-design"
# The commands as the skill spells them; an ask rule matches the verdict command.
VERDICT = "python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict"
RESUME = "python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py resume"
# Each gate a run pauses at, in either workflow: its step, the workflow input its verdict travels in, and its options.
# Every step id is its workflow's own, so a run takes only its own workflow's gates.
GATES = {
    "premise": ("premise", "premise_verdict", ("write the spec", "no spec needed", "not worth doing")),
    "spec": ("write-spec", "spec_verdict", ("approve", "reject")),
    "grill": ("grill", "grill_verdict", ("approve", "reject")),
    "critique": ("review-critique", "critique_verdict", ("approve", "reject")),
    "adrs": ("review-adrs", "adr_verdict", ("approve", "reject")),
    "requirements": ("review-requirements", "requirements_verdict", ("approve", "reject")),
    "plan": ("review-plan", "plan_verdict", ("approve", "reject")),
    "tasks": ("review-tasks", "tasks_verdict", ("approve", "reject")),
}
# The checks that run after the person edits the intent or the design and fail on an open clarification marker.
MARKER_CHECKS = ("intent-after-grill", "intent-after-critique", "intent-after-adrs", "requirements-after-review",
                 "plan-after-review", "tasks-after-review")
# As the person runs it, or their own session when the message the person typed to start the turn asks for it (the
# tool gate, then an ask rule); a deny rule keeps every planning agent from running it.
SIGN = "python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign"
MOUNT = Path("repo")

# The tool gate, as hooks: at the agent's prompt gate.py records who the agent is, and before every tool call it denies
# a file-tool write outside the agent's folder, asks the Decision API whether the permission of an agent it knows
# allows any other call, and grants or denies it. These flags replace any
# review lockdown the shell exports: planning agents may write the feature's design folder, which a Whetstone review's
# agents may never do. Both paths are absolute, so the agent's folder and PATH choose neither. disableAllHooks false
# here wins over the project file's value; the project file's own hooks run beside it.
GATE = (sys.executable, "-I", "-B", str(Path(__file__).resolve().parent / "gate.py"), "agent")
HOOKS = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": shlex.join([*GATE, "UserPromptSubmit"]),
                                          "timeout": 30}]}],
         "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": shlex.join([*GATE, "PreToolUse"]),
                                                    "timeout": 60, "onFailure": "block"}]}]}
# Spec Kit's and Whetstone's own files, which the agents run or take instructions from. `.specify/feature.json` is
# left out: `specify` records the spec folder there.
OWN_FOLDERS = (".git", ".claude", ".specify/scripts", ".specify/extensions", ".specify/workflows", ".specify/presets",
               ".specify/templates", ".specify/memory", ".specify/integrations")
OWN_FILES = (".specify/extensions.yml", ".specify/init-options.json", ".specify/integration.json",
             ".specify/.gitignore")
# The intent tier and its sign-off are the person's.
INTENT = "Edit(./specs/intent/**)"
FREEZE_SIGN = "Bash(python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign*)"
# A path with `../` leaves the folders the agents' scripts live in, so `.specify/scripts/bash/../../x` would run a file
# an agent wrote. Spec Kit's git extension switches branches and commits: preflight refuses it enabled, and its scripts
# stay shut.
SHELL_DENY = ("Bash(*../*)", "Bash(bash .specify/extensions/git/*)", "Bash(.specify/extensions/git/*)")

# Where the review is installed too, Spec Kit imports its `decision` step on every workflow run. Without a prefix,
# Python compiles it next to its source under .specify/, and the next Whetstone review there refuses to start. The
# prefix the README has the review shell export is used when the shell exports none.
PYC_ENV = "PYTHONPYCACHEPREFIX"
PYC_DEFAULT = Path.home() / ".cache" / "whetstone-pyc"
OPEN_MARKERS = "Open clarification markers remain"
NO_PERSIST = "SPECIFY_FEATURE_NO_PERSIST"
KIND = {"start": "new", "rescope": "rescope"}
# The agents' prompts fence the issue's text as data; text that would close the fence is refused.
FENCE_END = re.compile(r"</\s*issue\b", re.IGNORECASE)
LOG = "drive.jsonl"
IN_A_ROW, IN_ALL = 3, 20


def is_harness() -> bool:
    """A `repo` entry at the root makes the project a harness; preflight checks it is a clone of its own."""
    return MOUNT.exists() or MOUNT.is_symlink()


def agent_args(harness: bool, adr_folders: list[str]) -> str:
    """The planning agents' flags: default mode and no allow rule, so the tool gate grants each call, and deny rules,
    which win over the gate's allow and over any allow rule the project's settings merge in. The gate keeps their file
    tools to the feature's design folder; a run whose folder names no feature gets no permission, and its own first
    check refuses it before any agent runs."""
    code = "./repo/" if harness else "./"
    deny = [*(f"Edit(./{p}/**)" for p in OWN_FOLDERS), *(f"Edit(./{p})" for p in OWN_FILES),
            INTENT, *(f"Edit({code}{folder}/**)" for folder in adr_folders), FREEZE_SIGN, *SHELL_DENY,
            "WebFetch", "WebSearch", *(["Edit(./repo/**)"] if harness else [])]
    settings = {"disableAllHooks": False, "hooks": HOOKS, "disableAutoMode": "disable",
                "permissions": {"disableBypassPermissionsMode": "disable", "deny": deny}}
    return shlex.join(["--setting-sources", "project", "--permission-mode", "default", "--strict-mcp-config",
                       "--settings", json.dumps(settings, separators=(",", ":"))])


def gate_fields(run_tag):
    """What the report says of the tool gate: the calls it denied this call's agents (`denied_calls`: agent, tool,
    input, why), or why its log could not be read (`gate_log`). By now specify has moved the run, so the report goes
    out either way."""
    try:
        found = gate.records(os.environ, run_tag)
    except OSError as exc:
        return {"gate_log": f"the tool gate's log could not be read: {exc}"}
    refused = [{"agent": r.get("agent"), "tool": r.get("tool"), "input": r.get("input"), "why": r.get("why")}
               for r in found if r.get("event") == "PreToolUse" and r.get("allowed") is False]
    return {"denied_calls": refused} if refused else {}


def report(state, gate_found=None):
    step = state["current_step_id"]
    out = {"run_id": state["run_id"], "status": state["status"], "step": step}
    # The engine records nothing for a step that raises, and a resumed step keeps its previous
    # attempt's record until it returns, so a record counts only if it matches the run's own outcome.
    record = state["step_results"].get(step)
    if state["status"] == "failed":
        current = record is not None and record["status"] == "failed" and record["error"] == state["error"]
        out["error"] = state["error"]
        out["stderr"] = record["output"].get("stderr", "") if current else ""
        out["open_markers"] = step in MARKER_CHECKS and OPEN_MARKERS in out["stderr"]
    if state["status"] == "paused" and record is not None and record["output"].get("show_file"):
        out["show"] = record["output"]["show_file"]
    # The close and the sign-off are the person's to make (Whetstone posts and signs nothing), and the session reads
    # nothing of the run but this report, so they travel here.
    named = state["step_results"].get("name-close")
    inputs = state.get("inputs", {})
    if state["status"] == "completed" and named is not None:
        out["close"] = named["output"]["stdout"].strip()
    elif state["status"] == "completed" and state.get("workflow_id") == DESIGN and inputs.get("feature"):
        out["design"] = spec_folder.design_folder(inputs["feature"])
    elif state["status"] == "completed" and inputs.get("spec_dir"):
        out["sign"] = f"{SIGN} {Path(inputs['spec_dir']).name}"
    out.update(gate_found or {})
    return out


def _specify(args, env, run_tag):
    """specify, with the agents' flags built afresh on every call, and `run_tag` for the tool gate's records. stdin is
    closed, so a gate with no verdict pauses instead of prompting on a terminal. Spec Kit's scripts record no feature
    folder: only the run's own step points `.specify/feature.json` at the intent folder, for grill. The person's
    Linear key stays with their session: no step reads Linear, and the agents read text other people wrote."""
    try:
        extra = agent_args(is_harness(), plan_config.read_adr_folders())
    except (OSError, ValueError) as exc:
        sys.exit(f"the planner config could not be read: {exc}. Next step: fix `adr_folders` in "
                 f"{plan_config.CONFIG}, then run this again.")
    shell = {k: v for k, v in os.environ.items() if k != linear_issue.KEY_ENV}
    proc = subprocess.run(["specify", "workflow", *args, "--json"], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL,
                          env={**shell, PYC_ENV: os.environ.get(PYC_ENV) or str(PYC_DEFAULT),
                               "SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS": extra, NO_PERSIST: "1", gate.RUN_ENV: run_tag,
                               **env})
    return proc


def _state(run_id):
    return json.loads((RUNS / run_id / "state.json").read_text())


def _step_env(workflow, inputs):
    """The inputs a shell step reads from its environment. A resume re-runs the step the run stopped in, so a
    resume needs them as much as the start does. Spec Kit's scripts read the feature directory from it too: a design
    run's is the design folder."""
    if workflow == DESIGN:
        feature = inputs["feature"]
        return {"ISSUE": spec_folder.issue_of(feature), "FEATURE": feature,
                "SPECIFY_FEATURE_DIRECTORY": spec_folder.design_folder(feature)}
    return {"ISSUE": inputs["issue"], "SPECIFY_FEATURE_DIRECTORY": inputs["spec_dir"]}


def _version(path):
    """The `version` a workflow file gives under `workflow:`, at the block's own indent, or None."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    block = re.search(r"^workflow:[ \t]*\n((?:[ \t]+.*\n|[ \t]*\n)*)", text, re.MULTILINE)
    indent = re.match(r"\s*?^([ \t]+)\S", block[1], re.MULTILINE) if block else None
    found = (re.search(rf"^{indent[1]}version:[ \t]*[\"']?([^\"'\s#]+)", block[1], re.MULTILINE)
             if indent else None)
    return found[1] if found else None


def _run(run_id):
    """The run's state, workflow and inputs; exits naming the next step when there is no such run, or it is too
    old: one a resume would run on the copy of an older workflow, which Spec Kit saved when it started."""
    if not (RUNS / run_id / "state.json").is_file():
        sys.exit(f"no run {run_id} under {RUNS}. Next step: use the run_id the start printed.")
    state = _state(run_id)
    workflow = state.get("workflow_id") or WORKFLOW
    saved, installed = _version(RUNS / run_id / "workflow.yml"), _version(RUNS.parent / workflow / "workflow.yml")
    if saved is None or saved != installed:
        again = ("the design again with /speckit-whetstone-plan-design" if workflow == DESIGN else
                 "the scope again with /speckit-whetstone-plan-scope")
        sys.exit(f"run {run_id} was started with {workflow} {saved or 'of no version'}, and {installed or 'none'} is "
                 f"installed; a resume would run the old one. Next step: start {again}.")
    inputs = json.loads((RUNS / run_id / "inputs.json").read_text())["inputs"]
    if workflow == DESIGN:
        if not (isinstance(inputs.get("feature"), str) and spec_folder.FEATURE.fullmatch(inputs["feature"])):
            sys.exit(f"run {run_id} holds no feature, so no step can tell which design it is for. Next step: start "
                     "the design again with /speckit-whetstone-plan-design.")
    elif not (inputs.get("spec_dir") and inputs.get("kind")):
        sys.exit(f"run {run_id} was started before every run took its spec folder and kind, so no step can tell "
                 "which folder it is for. Next step: start the scope again with /speckit-whetstone-plan-scope.")
    return state, workflow, inputs


def _log(run_id, action, state, **extra):
    record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "action": action,
              "step": state.get("current_step_id"), "status": state.get("status"), **extra}
    with open(RUNS / run_id / LOG, "a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\n")


def _records(run_id):
    return _jsonl(RUNS / run_id / LOG)


def _jsonl(path):
    """The objects a log of one JSON object a line holds, in order; a line that is none is skipped."""
    if not path.is_file():
        return []
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            found.append(record)
    return found


def loop_stop(records):
    """Why resume hands the run to the person, or None. Counted since the last `--after-person` resume, that one
    included: 3 failed resumes in a row at one step, or 20 failed resumes in all."""
    if not records:
        return None
    since = next((records[i:] for i in range(len(records) - 1, -1, -1) if records[i].get("after_person")), records)
    failed = [r for r in since if r.get("action") == "resume" and r.get("status") == "failed"]
    if len(failed) >= IN_ALL:
        return f"{len(failed)} resumes of this run failed"
    row = 0
    for record in reversed(since):
        if not (record.get("action") == "resume" and record.get("status") == "failed"
                and record.get("step") == since[-1].get("step")):
            break
        row += 1
    return f"the last {row} resumes failed at `{since[-1].get('step')}`" if row >= IN_A_ROW else None


def _gate_at(state):
    """The gate the run is paused at, or None."""
    if state.get("status") != "paused":
        return None
    return next((gate for gate, (step, _, _) in GATES.items() if step == state.get("current_step_id")), None)


def _verdict_form(run_id, gate):
    return f"`{VERDICT} {run_id} {gate} \"<{'|'.join(GATES[gate][2])}>\"`"


def _start(workflow, inputs, action):
    before = set(RUNS.iterdir()) if RUNS.is_dir() else set()
    flags = [arg for name, value in inputs.items() for arg in ("-i", f"{name}={value}")]
    run_tag = uuid.uuid4().hex
    proc = _specify(["run", workflow, *flags], _step_env(workflow, inputs), run_tag)
    new = set(RUNS.iterdir()) - before if RUNS.is_dir() else set()
    if len(new) != 1:
        sys.exit(f"specify started no run:\n{proc.stdout}{proc.stderr}")
    run_id = new.pop().name
    state = _state(run_id)
    _log(run_id, action, state)
    return state, _found(proc, run_tag, None, state)


def _found(proc, run_tag, before, state):
    """The report's fields from this call: the gate's, and specify's own failure. specify exits non-zero when a step
    fails the run as well; it failed itself when it did so and the call left the run neither failed nor aborted, or
    did not move it at all."""
    found = gate_fields(run_tag)
    if proc.returncode != 0 and (state == before or state["status"] not in ("failed", "aborted")):
        found["specify_error"] = f"specify failed:\n{proc.stdout}{proc.stderr}"
    return found


def _waiting(spec_dir):
    """The state and inputs of the run paused at the spec gate of `spec_dir`, or None. A run of another version takes no
    verdict any more, and a folder that is no run of its own name (a copy, a damaged one) none at all: neither is
    named."""
    installed = _version(RUNS.parent / WORKFLOW / "workflow.yml")
    for run in sorted(RUNS.iterdir()) if RUNS.is_dir() else ():
        try:
            state = _state(run.name)
            inputs = json.loads((run / "inputs.json").read_text())["inputs"]
            if (state["run_id"] == run.name and state["workflow_id"] == WORKFLOW and _gate_at(state) == "spec"
                    and inputs["spec_dir"] == spec_dir and _version(run / "workflow.yml") == installed):
                return state, inputs
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def _text(path):
    """What `path` holds, or None when it is no file or cannot be read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _already_scoped(state, inputs, spec, issue):
    """What to ask the person when the run of `state` is at the spec gate of the folder a new scope is for. With any
    spec.md there, starting over is a rescope: a new scope is refused. A no-spec one is still to be written over."""
    spec_dir = inputs["spec_dir"]
    there = Path(spec_dir, "spec.md")
    # One that cannot be read is the person's: Whetstone's own can.
    written = there.is_file() and not no_spec.is_no_spec(_text(there) or "")
    waits = ("for the person's verdict on the spec.md there" if written else
             f"for the person to write spec.md, from its draft in `{report(state).get('show')}`")
    read, now = str(inputs.get("spec")).strip(), spec.strip()
    if inputs.get("kind") == "rescope":  # its input is the issue with the decision to rescope after it
        read = (read.rpartition("\nOpen decision:")[0] or read).strip()
    changed = "" if read == now else " The issue has changed since that run read it."
    idea = _text(Path(spec_dir, spec_folder.intent.IDEA))
    if there.is_file():
        over = f"`rescope {spec_dir} {spec_folder.shown(issue)}`"
    elif idea is not None and idea.strip() != now:  # which the new run would refuse
        over = f"start again, once the person has moved `{spec_dir}/idea.md`, the issue as it read before, away"
    else:
        over = "start again"
    return (f"run {state['run_id']} already scopes `{spec_dir}`, and waits {waits}.{changed} Next step: ask the person "
            f"whether to go on with that run, or to end it with `{VERDICT} {state['run_id']} spec \"reject\"` and then "
            f"{over}.")


def start(kind, spec_file, issue, spec_dir):
    spec = Path(spec_file).read_text()
    if not spec.strip():
        sys.exit(f"{spec_file} is empty")
    if not issue:
        sys.exit("the issue is empty")
    if not spec_dir:
        sys.exit("the spec folder is empty")
    if FENCE_END.search(spec):
        sys.exit(f"{spec_file} holds `</issue>`, which would close the fence that marks the issue's text as data in "
                 "the agents' prompts. Next step: show the person; only if they agree, take it out of the file and "
                 "start again.")
    waiting = _waiting(spec_dir) if kind == "new" else None
    if waiting:
        sys.exit(_already_scoped(*waiting, spec, issue.lower()))
    # A Linear identifier in lower case, as the folder's name and the checks take it.
    inputs = {"spec": spec, "issue": issue.lower(), "spec_dir": spec_dir, "kind": kind}
    return _start(WORKFLOW, inputs, "start" if kind == "new" else "rescope")


def design(feature):
    """The design run of a feature: its intent folder must hold a signed intent, which the run checks first."""
    if not spec_folder.FEATURE.fullmatch(feature):
        sys.exit(f"`{feature}` is not a feature, `<issue>-<short-name>`, the name of its folder under "
                 f"`{spec_folder.INTENT}/`. Next step: name the feature whose intent the person signed.")
    return _start(DESIGN, {"feature": feature}, "design")


def _resume(run_id, before, workflow, inputs, action, given=None, **extra):
    run_tag = uuid.uuid4().hex
    proc = _specify(["resume", run_id, *(["-i", given] if given else [])], _step_env(workflow, inputs), run_tag)
    state = _state(run_id)
    _log(run_id, action, state, **extra)
    return state, _found(proc, run_tag, before, state)


def verdict(run_id, gate, value):
    if gate not in GATES:
        sys.exit(f"`{gate}` is not a gate of the planner's runs, whose gates are {', '.join(GATES)}. Next step: "
                 "name the gate the run is paused at.")
    state, workflow, inputs = _run(run_id)
    _, key, options = GATES[gate]
    paused_at = _gate_at(state)
    if paused_at != gate:
        where = (f"paused at the {paused_at} gate. Next step: ask the person for that gate's verdict, then "
                 f"{_verdict_form(run_id, paused_at)}" if paused_at else
                 f"{state.get('status')} at `{state.get('current_step_id')}`, not paused at a gate. Next step: settle "
                 f"that step as the skill says, then `{RESUME} {run_id}`")
        sys.exit(f"run {run_id} takes no {gate} verdict now: it is {where}.")
    if value not in options:
        sys.exit(f"`{value}` is not a {gate} verdict; the {gate} gate takes {', '.join(f'`{o}`' for o in options)}. "
                 "Next step: ask the person which one they give.")
    return _resume(run_id, state, workflow, inputs, "verdict", f"{key}={value}", gate=gate, value=value)


def resume(run_id, after_person):
    state, workflow, inputs = _run(run_id)
    gate = _gate_at(state)
    if gate:
        sys.exit(f"run {run_id} is paused at the {gate} gate and waits for the person's verdict, which resume does "
                 f"not pass. Next step: ask the person, then {_verdict_form(run_id, gate)}.")
    if not after_person:
        why = loop_stop(_records(run_id))
        if why:
            sys.exit(f"stopped: {why}; hand this to the person. This guards against a loop, not against tampering. "
                     "Next step: show the person the last report; only once they say so, "
                     f"`{RESUME} {run_id} --after-person`.")
    return _resume(run_id, state, workflow, inputs, "resume", after_person=after_person)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in KIND:
        s = sub.add_parser(action)
        s.add_argument("spec_file")
        s.add_argument("issue")
        s.add_argument("spec_dir")
    d = sub.add_parser("design")
    d.add_argument("feature")
    v = sub.add_parser("verdict")
    v.add_argument("run_id")
    v.add_argument("gate")
    v.add_argument("value")
    r = sub.add_parser("resume")
    r.add_argument("run_id")
    r.add_argument("--after-person", action="store_true")
    args, extra = parser.parse_known_args()
    if extra and args.action == "resume":
        sys.exit(f"resume takes no input, and was given `{' '.join(extra)}`: a run's inputs are fixed when it starts. "
                 f"Next step: pass a gate's verdict with `{VERDICT} <run_id> <gate> \"<value>\"`.")
    if extra:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    if args.action == "resume":
        state, found = resume(args.run_id, args.after_person)
    elif args.action == "verdict":
        state, found = verdict(args.run_id, args.gate, args.value)
    elif args.action == "design":
        state, found = design(args.feature)
    else:
        state, found = start(KIND[args.action], args.spec_file, args.issue, args.spec_dir)
    out = report(state, found)
    print(json.dumps(out))
    if "specify_error" in out:
        sys.exit(1)


if __name__ == "__main__":
    main()

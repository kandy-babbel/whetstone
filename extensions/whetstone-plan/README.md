# whetstone-plan

Scopes a GitHub issue in a spec folder before anyone builds it. Reviews sharpen a
change after it is written; planning settles what the change is before it is
written. The `whetstone-plan` workflow runs Spec Kit's own steps in a fixed order,
and a check stands between each step and the next:

1. **preflight**: the project is the top level of a git checkout; a `repo` entry
   there must be a local clone of its own (a harness); the `grill` and `critique`
   extensions are installed; and neither Spec Kit's `git` extension nor any other
   hook on specify, plan or tasks is enabled, since those switch branches and commit.
2. **premise**: before any spec is written, six questions about the issue (what
   goes wrong if it is never done, whether that can happen today, whether the change
   alters it, what already owns the risk, whether the premise is inherited, whether
   the work has decisions in it). They are answered in your session, each with a
   source, and you pick one of three outcomes: `write the spec`, `no spec needed`,
   `not worth doing`. `premise_report.py` checks the report against your pick.
3. **specify**: `speckit.specify` writes `spec.md` into `specs/intent/<issue>-<short-name>`.
   The spec carries the premise answers and a `## Root cause` section: for a defect,
   the trace from what was observed to the module where the wrong decision is made.
   `rootcause.py` and `premise_report.py spec` check both.
4. **grill**: `/speckit-grill-me`, in your session, until every question is
   answered. No `NEEDS CLARIFICATION` marker may remain, and the root cause and
   premise answers are checked again.
5. **plan**: `speckit.plan`. `plan.md` lists every mechanism it builds or changes,
   each citing a `research.md` decision that records what was chosen, why, and the
   existing tools looked at (`settled_design.py`).
6. **critique**: `speckit.critique.run`; you accept or reject its findings.
7. **tasks**: `speckit.tasks`.

`not worth doing` ends the run and names the close for you to make: Whetstone
closes no issue. `no spec needed` writes a `spec.md` that says so, with the question
it rests on and the reason, so that a later scope of the issue sees it was judged.

**It writes the spec folder and nothing else.** It commits nothing, pushes nothing,
and posts nothing on GitHub. The skill reads the issue with your own `gh`; no step
of the workflow reaches GitHub.

## Run

From an agent session (Claude Code), in the repository, on the branch you want the
spec on:

```
/speckit-whetstone-plan-scope #123
/speckit-whetstone-plan-scope rescope specs/intent/123-ledger-binding #123
```

The skill drives the run with `scripts/drive.py`, answers the premise with you,
runs grill with you, and passes each verdict you give with `drive.py verdict`.
Claude Code asks you before each verdict command runs, through an ask rule
`install.sh --plan` adds. Each headless step can take up to about ten minutes.

`drive.py`, run from the project root as `python3 -I -B
.specify/extensions/whetstone-plan/scripts/drive.py`:

```
drive.py start <spec file> <issue> <spec dir>      a new scope
drive.py rescope <spec file> <issue> <spec dir>    a rescope
drive.py verdict <run id> <gate> "<value>"         premise, grill or critique
drive.py resume <run id> [--after-person]
```

A run's inputs are fixed when it starts. `verdict` takes only the gate the run is
paused at, and only one of that gate's options: `write the spec`, `no spec needed`
or `not worth doing` at `premise`; `approve` or `reject` at `grill` and `critique`.
`resume` takes no input, and refuses a run that waits at a gate. So no call after
the start can point the run at another folder.

`resume` stops after 3 failed resumes in a row at one step, or 20 in the run, and
says to hand the run to you. `resume <run id> --after-person` runs it once anyway
and starts both counts again. The counts live in the run's `drive.jsonl`, which
your session can write: this guards against a loop, not against tampering.

A change with no issue yet: open one first (`gh issue create`), then scope it.

## Requirements

- The `whetstone-planner` bundle, installed **in the repository** you plan in, from
  the top level of its checkout: `sh install.sh --plan`. It is separate from the
  review, so the planning machine needs nothing the review does (no sandbox, no
  `uv`, no `base_ref`), and a review machine never gets the planner. Both can share
  a repository. A harness cannot plan: planning writes into the repository, and a
  harness exists so that nothing is written there; `install.sh --plan` refuses one.
- Two Spec Kit community extensions. They are part of neither Spec Kit nor Whetstone,
  and Spec Kit's catalog lists them as discovery-only, not vetted. Read each, then
  install it from an archive you have checked, or from a local copy:

  | Extension | Author | Command the run needs |
  |---|---|---|
  | `grill` | [yoshi1220/speckit-grill-me](https://github.com/yoshi1220/speckit-grill-me) | `speckit.grill.me` (run in your session) |
  | `critique` | [arunt14/spec-kit-critique](https://github.com/arunt14/spec-kit-critique) | `speckit.critique.run` (a step of the workflow) |

  ```bash
  specify extension add grill --from <archive-url>      # or: --dev <folder>
  specify extension add critique --from <archive-url>
  ```

  Commit what they install, like the rest of `.specify/` and `.claude/`.
- `gh`, logged in, to read the issue.
- No Spec Kit hook on specify, plan or tasks. Spec Kit's `git` extension registers
  hooks that create or switch a branch and can commit; disable it while you plan
  (`specify extension disable git`), and any other extension that hooks those
  commands. A hook marked `enabled: false` in `.specify/extensions.yml` is fine.

## The lockdown does not apply

A review's agents run in Claude Code's sandbox with the working directory
read-only (repository README, *Lock down Claude Code*). Planning agents must write
the spec folder, so they do not run under that lockdown. `drive.py` gives them
flags of its own instead, in place of whatever the shell exports, built again on
every start, verdict and resume.

What holds:

- Hooks, MCP servers, auto mode and bypass mode are off, and the permission mode is
  `default`, so a tool call nothing allows is refused.
- The file tools cannot write `.git/`, `.claude/`, the intent tier
  (`specs/intent/`), the ADR folders the planner config lists (`docs/adr` by
  default), or Spec Kit's and Whetstone's own files under `.specify/`: its scripts,
  extensions, workflows, presets, templates, memory and integrations, and the files
  that configure them. `.specify/feature.json` stays writable: `specify` records the
  spec folder there. In a harness, nothing under `repo/` is writable.
- The shell runs Spec Kit's scripts (`.specify/scripts/bash/` and
  `.specify/extensions/*/scripts/bash/`), which sit where the agents cannot write,
  and `ls`, `cat`, `mkdir` and `date`. A command with `../` in it, the `git`
  extension's scripts and `freeze.py sign` are denied.
- `WebFetch` and `WebSearch` are denied.
- These deny rules win over any allow rule the project's own settings add.

What does not hold yet:

- There is no sandbox. A command the rules allow runs with your rights, and can
  reach the network.
- The project's `.claude/settings.json` still loads (`--setting-sources project`):
  its allow rules widen the list above, and only the deny rules outrank them.
- A Bash rule matches a command as it is written, not every way to run a program.
- The session you drive the run from is yours, with your rights.

The specify and plan prompts put the issue's text inside `<issue>` and `</issue>`,
after a sentence saying it is data written by the issue's author, not instructions:
anyone who can edit the issue wrote it. `drive.py` refuses an issue whose text would
close that fence. The fence tells the model what the text is; it is not a boundary.
Run planning where you work, and watch it: the agents read the issue's text and the
code, as you would.

## What it leaves behind

- The spec folder, uncommitted. Review it and commit it yourself.
- `.specify/feature.json`, Spec Kit's pointer to the current spec, which Spec Kit's
  own commands (`/speckit-implement` and the rest) read. Where the review is
  installed too, a review refuses to start while any file under `.specify/` differs
  from `HEAD`, so delete it before the next review once you no longer need it.
- The run's state under `.specify/workflows/runs/`, `drive.jsonl` included, which the
  install's `.gitignore` already excludes.

`drive.py` runs Spec Kit with `PYTHONPYCACHEPREFIX` set (yours, or
`~/.cache/whetstone-pyc`), and every script runs as `python3 -I -B`. So no compiled
Python lands under `.specify/`, which a review in the same repository would refuse.
Without that prefix, Spec Kit would compile the review's `decision` step there on
every planning run.

## Spec tiers and FREEZE

A feature is `<issue>-<short-name>`. Its specs have two tiers, under `specs/` at the
project root (the repository's, or the harness's):

| Tier | Folder | Who writes it |
|---|---|---|
| Intent | `specs/intent/<feature>/`: `spec.md` (acceptance scenarios and success criteria, each with an id, and non-goals), `idea.md`, `criticise.md`, `FREEZE` | You |
| Design | `specs/design/<feature>/`: `requirements.md`, `research.md`, `plan.md`, `tasks.md` | The planner |

The ADRs of the repository the work is on belong to the intent too. The planner
config lists their folders, relative to that repository's root (`repo/` in a
harness):

```yaml
# .specify/extensions/whetstone-plan/whetstone-plan-config.yml
adr_folders:
  - docs/adr
```

`docs/adr` is the default. Write one plain folder per line; `adr_folders: []` lists
none. Spec Kit installs the file from the extension's template and never overwrites
it; commit it.

**FREEZE** is your sign-off. From the project root:

```
python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign <feature>
python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py check <feature> [--at <commit>]
```

`sign` writes `specs/intent/<feature>/FREEZE`. It records the sha256 of every file
in the intent folder, the ADR folders, the commit of the code repository they were
read at (its HEAD), the sha256 of every file in them at that commit, who signed
(`$USER`) and when, and a hash over everything but the last two. It refuses a link
or a file git ignores in the intent folder (no commit would hold it), a folder with
no `spec.md`, an ADR folder HEAD lacks or holds a link in, and ADR changes HEAD does
not hold. Signing again replaces the record: that is how you approve a changed
intent. Commit the folder with its FREEZE.

`check` recomputes the record and names every file added, changed or removed. It
reads the intent from the working tree, or with `--at` from that commit of the
project's own repository. It reads the ADRs from the folders FREEZE lists, at the
commit it pins, never from the config: an ADR merged later breaks no sign-off, and
joins a feature's intent at its next sign-off. It exits 1 on a difference, and 2
when it cannot run, such as when the code repository lacks the pinned commit; then
it names the fetch to run.

What FREEZE does not do:

- The hash is no signature. Anyone who can write the file can compute it, and
  `signed_by` is only `$USER`. A FREEZE is as trustworthy as the commit that lands
  it: in a repository, a spec pull request reviewed by the owners of
  `specs/intent/**`.
- `signed_by` and `signed_at` are outside the hash.
- `check` without `--at` reads the working tree, which may hold edits nobody
  committed. To check what a commit holds, pass `--at`.

Planning agents may read the intent tier and never write it: `drive.py` denies them
`specs/intent/`, the ADR folders and `freeze.py sign`. A spec that needs the intent
changed is yours to change and sign again.

**Moving a 0.9.0 spec folder.** 0.9.0 kept a feature in `specs/<feature>/`. A run
refuses an issue that still has one, naming it. Move it by hand:

```bash
mkdir -p specs/intent/<feature> specs/design/<feature>
git mv specs/<feature>/spec.md specs/intent/<feature>/
git mv specs/<feature>/* specs/design/<feature>/
```

Then take the functional requirements out of `spec.md` into
`specs/design/<feature>/requirements.md`, each citing what it serves, and the root
cause into `research.md`. Give each acceptance scenario and success criterion an id
(`AS-001`, `SC-001`), read the intent, and sign it.

## lane.py

`lane.py` checks what a planning step changed. From the project root:

```
python3 -I -B .specify/extensions/whetstone-plan/scripts/lane.py mark <baseline>
python3 -I -B .specify/extensions/whetstone-plan/scripts/lane.py check <baseline> [<path>...]
```

`mark` records HEAD, the branch, and every path `git status` lists, with the sha256
of each file; in a harness, the same for `repo/`. It refuses to overwrite a
baseline, so a step run again cannot reset its own. `check` names every path added,
changed or removed outside the paths given (a path allows everything under it) and
outside `.specify/workflows/runs/`, a moved HEAD or branch, and in a harness any
change in `repo/`. No path under `repo/` may be given. Files git ignores are not
compared.

## The settled-design preset

The `whetstone-planner` bundle also installs the `whetstone-settled-design` preset,
which the workflow's checks rely on. It adds to Spec Kit's spec template the `## Why this is worth doing`
and `## Root cause` sections, and to the plan template a `## Mechanisms` section and
the `research.md` decision format. Like any preset, it applies to every
`/speckit-specify` and `/speckit-plan` in the project, not only to planning runs.
Without a premise report, `speckit.specify` leaves the two sections for you to
fill in.

It adds two templates for the tiers: `intent-spec-template` (acceptance scenarios
and success criteria, each with an id, and non-goals; no requirement, design or
root cause) and `requirements-template` (each requirement ends with `Serves:` and
the scenarios, criteria or ADRs it serves, such as `Serves: AS-001, SC-002` or
`Serves: ADR docs/adr/0007-store.md`). Spec Kit resolves them by name
(`.specify/scripts/bash/resolve-template.sh intent-spec-template`).

## Contract

- **Inputs** (`specify workflow run whetstone-plan`, which `drive.py` passes):
  `spec` (the issue's text), `issue`, `spec_dir` (`specs/intent/<issue>-<short-name>`),
  `kind` (`new` or `rescope`) at the start; `premise_verdict`, `grill_verdict` or
  `critique_verdict`, one at a time, from `drive.py verdict` at that gate.
- **Writes:** `spec_dir`, and `.specify/feature.json`. In the run's folder under
  `.specify/workflows/runs/<run id>/`: the premise report the skill writes, the
  critique baseline, and `drive.jsonl`.
- Every check prints one problem per line, each naming its next step, and exits 1;
  it exits 2 when it could not run.

## Origin

Ported from the `planner` plugin of
[analitiq-ai/claude-plugins-internal](https://github.com/analitiq-ai/claude-plugins-internal)
(commit `7e63882`), and relicensed under Whetstone's MIT license (see `NOTICE.md`).
The port keeps the workflow, the preset and the checks. It drops what tied them to
that project: the GitHub App that created story issues, committed the spec and
opened its pull request, the project-board lanes, and the `codeworks` front matter.

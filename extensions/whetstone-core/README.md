# whetstone-core

The deterministic part of Whetstone, and its tool gate. The other modules write files
under `.review/current/`. This extension holds each file's contract, a JSON Schema,
and `scripts/whetstone.py`, which checks the files, takes the agents' answers from the
run state, keeps the run's records and writes the report. `whetstone.py` calls no model
and changes nothing in the repository; `gate.py` asks the Decision API about each tool
call an agent makes.

## Contracts

| File | Schema | Written by |
|---|---|---|
| `findings.json` | `schemas/findings.schema.json`, each finding a cc-review Finding (`finding.schema.json`) | whetstone-review |
| `triage.json` | `schemas/triage.schema.json` | whetstone-triage |
| `shim-check.json` | `schemas/shim-check.schema.json` | whetstone-shim-check |
| `claim-check.json` | `schemas/claim-check.schema.json` | whetstone-claim-check |

A module that is switched off writes no file, and `whetstone.py` applies its
fallback:
- no `triage.json`: nothing is dismissed;
- no `shim-check.json`: no defect classes, no follow-ups;
- no `claim-check.json`: no claim is checked.

Any other module or extension can read or write these files. The contract is
the schema.

## Commands

Run as `uv run --isolated --no-config --no-project --with jsonschema==4.26.0 --with
pyyaml==6.0.2 python3 -I .specify/extensions/whetstone-core/scripts/whetstone.py
<command>`. Each command prints one JSON object. It exits 1 when a contract is
broken, or 2 when `setup` cannot read the spec, which fails the workflow step. Commands that read the run state need the
environment variable `WHETSTONE_RUN_ID` set to `{{ context.run_id }}`.

| Command | Does |
|---|---|
| `setup` | refuses a missing lockdown (the agents' flags, `TMPDIR`, `PYTHONPYCACHEPREFIX`, a project settings file that widens what agents may write or reach, `.claude/` and `.specify/` not equal to `HEAD` or holding compiled Python), an un-ignored `.review/` or `.specify/workflows/runs/`, files git tracks under either, no `TYPESAFE_API_KEY` (the tool gate needs it), stop limits in the config that are not whole numbers of 1 or more, a `repo/` that is not a plain local clone (before an earlier run's files are moved), or (in a repository) a change that touches `.claude/` or `.specify/` without `WHETSTONE_ALLOW_PROTECTED`; moves an earlier run to `.review/previous/` (another branch's runs, and its claim cache, to `.review/archive/<branch>/`); records `root`, `branch`, `head`, the base commit (`merge-base <base_ref> HEAD`), the `tree` of the change, the run id, the change's diff (`diff.patch`) and files (`pr-files.txt`), and the repository's conventions at the base commit (every `CLAUDE.md`, the Markdown files under `.claude/rules/`, links followed inside the tree) under `conventions/`, listed in `conventions.txt`; binds the spec (below) from `WHETSTONE_SPEC` (`auto`, `none` or an issue number), recording its warnings in the ledger; starts `.review/ledger.json` |
| `guard` | before every agent step: the flags, `TMPDIR`, `PYTHONPYCACHEPREFIX`, the project's settings file, the integrity check and the repository (`repo/` unchanged, `HEAD` unchanged, the working tree still giving the recorded `tree`) again |
| `fetch <file> --command C [--args A]` / `--prompt P` | after an agent step: the answer of the step that ran command `C` (with argument `A`), or whose prompt starts with `P`, taken from the run state into `.review/current/<file>` |
| `canary-open`, `canary-check` | around the canary agent (workflow `whetstone-canary`): the paths are computed from the nonce (and, with `repo/`, include the clone and its `.git`); none may exist (one that does is removed, links unfollowed), the agent's answer must be the script's output for that nonce, the script's proof file `canary-<nonce>-ok` must be in `TMPDIR` holding the nonce (it is read and deleted), and the script must have found the network closed |
| `validate <schema> <file>` | checks one file against one schema |
| `summarize` | validates findings (and triage, if present); requires the review's `head` to be the recorded one and `files_reviewed` to be the change's file list; maps `repo/`-prefixed paths back; counts Critical and Important findings not dismissed as `actionable`. With a spec bound, triage never dismisses a `goal-alignment` finding (`goal_alignment_kept`) |
| `report` | validates the shim check and the claim check (if present), records follow-ups, WRONG claims, UNSURE notes, unread files and unjudged claims in the ledger, writes `.review/report.json` (with the conventions the review was given, the bound spec under `spec`, `null` when none is bound, and under `denied_calls` every tool call an agent was refused, by the tool gate or a deny rule), and says whether a person must look (`needs_human`, with the gate's `message`) |
| `finish` | records the gate's answer (`WHETSTONE_GATE`) in the ledger and the report |

`python3 -I -B .specify/extensions/whetstone-core/scripts/lockdown.py flags` prints the
value of `SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS` the run requires, with pr-review-toolkit's
id as your own settings enable it; the README and the review skill export what it prints.
`lockdown.py check` runs the checks of `setup` that do not depend on the run's own
exports: the integrity check and the project's settings file. It prints one line per problem
and exits 1 when there is one; the review skill runs it before it starts a run.

### Agent commands

| Command | Skill | Does |
|---|---|---|
| `speckit.whetstone-core.review` | `speckit-whetstone-core-review` | for a person's coding agent: checks out the branch (in a harness), checks the install, runs `specify workflow run whetstone` locked down, and reports from `.review/report.json`; never answers the gate |
| `speckit.whetstone-core.canary` | `speckit-whetstone-core-canary` | internal: the lockdown canary's agent; not to be run directly |

Every step that touches `.review/` checks that it belongs to the run that set it
up (`.review/run-id`), so resuming an old run after a newer one cannot mix their
files.

## The lockdown rules (`scripts/lockdown.py`)

- `agent_flag_errors`: what `SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS` must contain
  (the repository README's table), and that `SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE`
  is unset. Only the flags and the inline settings keys Whetstone sets are accepted,
  each with Whetstone's value; more deny rules are the one addition allowed.
- `settings_source_errors`: the project's `.claude/settings.json`, the one settings
  file the agents read (`--setting-sources project`), may not set
  `permissions.additionalDirectories`, nor any `sandbox` setting outside
  `SANDBOX_ALLOWED` (those that cannot widen the sandbox), nor allow an `Edit`,
  `Write` or `NotebookEdit` rule other than `Edit(//tmp/whet.*/**)`. Claude Code
  merges that file with the inline settings, so the flags cannot take these back.
- `tmpdir_errors`: `TMPDIR` set, a directory `/tmp/whet.*` (what the allow rule
  `Edit(//tmp/whet.*/**)` covers), not a link, at most 60 bytes, and empty at `setup`.
- `pyc_errors`: `PYTHONPYCACHEPREFIX` set, absolute, outside the working directory
  and `TMPDIR`.
- `integrity_errors`: `git status` of `.claude/` and `.specify/` shows nothing but
  Spec Kit's run state, caches and lock files, and Claude Code's empty
  `.claude/.cc-writes/`; no compiled Python there, tracked or not.
- `git`, `git_cmd`, `git_env`: git with `GIT_CONFIG_GLOBAL=/dev/null`,
  `GIT_CONFIG_NOSYSTEM=1`, `GIT_NO_REPLACE_OBJECTS=1`, `GIT_GRAFT_FILE=/dev/null`,
  `core.hooksPath=/dev/null` and `core.fsmonitor=false`, for every git call Whetstone
  makes: replace refs and grafts in the repository are ignored.
- `remove_leaked`: removes what a leaky sandbox let the canary create, a directory
  with its contents, never a link's target.
- `clean_text`: agent text made safe to show a person.

`scripts/runstate.py` reads the agents' answers: it walks the run's `execution`
tree in `state.json`, finds a step by the command and argument, or the prompt, that
Spec Kit recorded from the workflow definition, requires exit code 0, no truncation,
and a successful `--output-format json` envelope, and parses the one JSON document
in the answer.

`scripts/repo.py` is the repository under review as the steps see it: the working
directory, or the clone under `repo/` when that directory exists (the harness
layout). It runs git there with the lockdown's environment, checks the clone
(`layout_errors`: a directory, not a link; `repo/.git` a directory of its own; git's
root) and the run (`errors`: the layout, then `HEAD` and the tree of the change as
recorded, the tree built again in a directory of its own), builds the tree of the
change in a temporary index and a throwaway object store under `.review/tmp/objects`
(`change_tree`, `objects_env`), reads one file at a commit, links followed inside
the tree (`file_at`),
reads the repository's conventions at a commit (`conventions`: every `CLAUDE.md` and
the Markdown files under `.claude/rules/`, with links followed inside the tree; a link
that leaves the tree, loops or points at an absolute path is skipped with its reason),
and maps a path an agent wrote with the `repo/` prefix back (`canon`).

## The tool gate (`scripts/gate.py`)

The two hooks in the agents' flags run `gate.py agent UserPromptSubmit` and `gate.py
agent PreToolUse`. On `UserPromptSubmit` it records which agent the session is, from
the start of the prompt Whetstone wrote; on `PreToolUse` it sends the call and that
agent's permission to the Decision API at api.typesafe.ai and denies the call unless
the answer is `allowed`, and on any error, an event it cannot read included. It never
answers `allow`. An agent denied `gate_denials_in_a_row` calls in a row or
`gate_denials_in_all` in all is stopped. Session records and the decision log, which
logs every decision and is rotated at 10 MB, are under `$XDG_STATE_HOME/whetstone/gate/`,
readable by you alone. `canary-check` passes only when the log shows the gate recorded
the canary agent and decided its call. whetstone-plan ships the same file, which also
serves your own sessions (`gate.py you PreToolUse`). The repository README's
[The tool gate](../../README.md#the-tool-gate) says what is sent.

## The spec (`scripts/spec.py`)

`setup` binds the change to the spec it is graded against, or to none:

- **The feature.** `spec=auto` (the default) takes the issue from the leading
  `<N>-` of the branch name's last part (`feature/123-x`: 123); `spec=<N>` names it;
  `spec=none` binds nothing. The feature is the one folder `<N>-<name>` under
  `specs/intent/` or `specs/design/`.
- **The source.** `spec_source: repo` reads `specs/` from the repository under review
  at the merge-base; `spec_source: harness` reads it from the harness at `spec_ref`.
  Never from a working tree. The ADRs come from the repository under review, at the
  commit `FREEZE` pins.
- **FREEZE** (`whetstone.freeze/1`, signed by the planner's `freeze.py sign`) is
  checked with this script's own copy of the algorithm: its hash, every intent file
  (links refused), and every file under each ADR folder at the pinned commit. A
  mismatch names each path added, removed or changed.
- **The copies.** The intent (without `FREEZE`), the design and the pinned ADRs go to
  `.review/current/spec/intent/`, `design/` and `adr/`; `spec.json` records the
  binding (`kind`: `spec`, `no_spec`, `spec-change`, or `null`).

It refuses, naming the next step: a `FREEZE` missing or not matching; the pinned
commit missing from the repository under review (exit 2: fetch it); several folders
for the issue; `spec=<N>` with no folder; a feature on the branch (or in the harness's
working tree) but not at the source, unless the change touches only `specs/`, which
is then reviewed unbound as a `spec-change`; in a repository, a change that edits
any intent alongside other files; `require_spec: true` with nothing bound (a `no_spec` or a
`spec-change` counts as bound); `spec_source: harness` outside a harness; a
`spec_ref` that is no commit. It warns: no issue in the branch name, or no folder for
it; `spec=none` while the issue's folder exists; the ADR folders at the review base
differ from the pinned ones; the pinned commit is not an ancestor of the review
base; the change edits the design or the ADR folders; no design folder. A `no_spec` feature (its
`spec.md` starts `# No spec needed`) is bound with nothing checked against it, and
needs no `FREEZE`.

## Configuration

`.specify/extensions/whetstone-core/whetstone-core-config.yml`, created from
`whetstone-core-config.template.yml` on install and never overwritten:

```yaml
base_ref: origin/main   # the branch pull requests merge into
spec_source: repo       # repo: the repository at the merge-base; harness: the harness at spec_ref
spec_ref: HEAD          # with spec_source: harness, the harness branch or commit specs are read at
require_spec: false     # true: refuse a change no spec is bound to
gate_denials_in_a_row: 3   # the tool gate stops an agent denied this many calls in a row
gate_denials_in_all: 20    # or this many in all
```

`spec_source` defaults to `repo` in a repository and `harness` in a harness;
`install.sh` writes the line for your layout.

## Requirements

`git`, `python3`, `uv`, and `TYPESAFE_API_KEY` for the tool gate. jsonschema and PyYAML
are fetched by `uv run`; `lockdown.py`, `runstate.py`, `repo.py`, `spec.py` and
`gate.py` use the standard library only,
so the claim check can import them under plain `python3`.

See `NOTICE.md` for the origin of `finding.schema.json`.

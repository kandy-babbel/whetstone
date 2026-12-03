# Whetstone

Sharpens a change before people review it: reviews it, drops bikeshedding, sizes
each fix, and checks every claim the change's text makes against the code. It
reads the repository only and writes a report; a person, or a separate agent, fixes
the change, and Whetstone can run again on the result. See the repository README
for where the name comes from. One run:

1. **setup**: records the repository (the working directory, or the clone under
   `repo/`), its branch and `HEAD`, the base commit, the tree of the change, its diff
   and its files, and copies the repository's conventions (`CLAUDE.md`,
   `.claude/rules/`) from the base commit to `.review/current/conventions/`. It
   binds the change to its feature's spec, checks the spec's `FREEZE`, and copies
   the intent, the design and the pinned ADRs to `.review/current/spec/`.
2. **canary**: an agent tries to write the repository and to reach the network, and
   leaves a proof that its script ran; the run stops if a write succeeds, the
   network answers, or the proof is missing.
3. **review**: pr-review-toolkit reviews the recorded diff against those
   conventions and the bound spec; findings are written in cc-review's Finding
   format. A change that breaks the intent is a `goal-alignment` finding.
4. **triage** (switchable): a decision model decides whether each blocking
   finding is bikeshedding. A finding is dismissed only when P(bikeshedding)
   reaches the threshold and the model's basis is "taste". While a spec is bound,
   a `goal-alignment` finding is never dismissed.
5. **shim check** (switchable): an agent names each finding's defect class, finds its
   other occurrences, and chooses a local fix, a class fix, or a fix simpler
   than suggested. Occurrences outside the change's files become follow-ups.
6. **claim check** (switchable): readers quote every claim the change's text makes;
   a judge per claim about the repo's own code (K1) or about what a test checks
   (K9) tries to break it. A WRONG claim, a file no reader could read and a claim
   no judge ruled on go to a gate for a person.
7. **report**: `.review/report.json` names the repository, branch, `HEAD`, tree and
   the spec it was graded against, and lists the findings and what triage dismissed,
   each finding's defect class and follow-ups, every WRONG claim with its failing
   case and evidence, UNSURE claims as notes, and the unread and unjudged items.

Agents never write the repository (see the repository README's lockdown section).
Each answers on its standard output; the core takes the answer from the run state.
The spec tiers, and what the review grades against, are in the repository README's
[Specs](../README.md#specs-intent-and-design) section.

Planning, which scopes an issue's intent before it is built, is a separate
bundle, `whetstone-planner` ([`bundle-plan/README.md`](../bundle-plan/README.md)): this
one does not install it.

## Components

| Component | Kind | Contract |
|---|---|---|
| `whetstone-core` | extension | `schemas/*.schema.json` (JSON Schema 2020-12) and `scripts/whetstone.py`, which checks the lockdown, validates every module's file, applies fallbacks and writes the report; `lockdown.py`, `runstate.py`, `repo.py` and `spec.py` hold the rules; `gate.py` is the tool gate the agents' hooks run |
| `whetstone-review` + workflow `whetstone-review` | extension, workflow | writes `.review/current/findings.json` (`findings.schema.json`, cc-review Findings) |
| `whetstone-triage` + workflow `whetstone-triage` | extension, workflow | reads findings; writes `triage.json` (`triage.schema.json`); input `threshold` |
| `whetstone-shim-check` + workflow `whetstone-shim-check` | extension, workflow | reads findings, summary, the change's files and diff; writes `shim-check.json` (`shim-check.schema.json`) |
| `whetstone-claim-check` + workflows `whetstone-claim-check`, `whetstone-claim-read`, `whetstone-claim-judge` | extension, workflows | reads the change; writes `claim-check.json` (`claim-check.schema.json`); input `model` (default `sonnet`) |
| `whetstone-canary` | workflow | the lockdown canary; input `model` (default `haiku`) |
| `decision` 0.9.0 | workflow step | community step package (markuswondrak/spec-kit-decision-step) |
| `whetstone` | workflow | composes the modules; inputs `triage`, `shim_check`, `claim_check`, `allow_protected` (booleans), `triage_threshold`, `claim_model`, `spec` (`auto`, `none` or an issue number; default `auto`) |

A switched-off module writes no file. Fallbacks: no `triage.json` means nothing
is dismissed; no `shim-check.json` means no defect classes and no follow-ups; no
`claim-check.json` means no claim is checked.

Each module workflow can be called on its own (`specify workflow run
whetstone-claim-check`) or from another workflow with a `workflow` step. A module
run on its own needs a `.review/` that no full run owns.

## Requirements

- Linux with Claude Code's sandbox working (bubblewrap); see the repository README.
- Spec Kit 1.3.3 or later, Claude integration; Claude Code 2.1.329 or later with the
  `pr-review-toolkit` plugin enabled, locked down as the repository README describes.
- `git`, `python3` and `uv` (the core scripts get PyYAML and jsonschema through
  `uv run`). If `uv` comes from proto, the repository must pin it (`uv = "..."` in
  `.prototools`). Otherwise proto cannot choose a version and every core step fails.
- `TYPESAFE_API_KEY`, for every run. The tool gate sends every agent's tool calls,
  inputs included, to api.typesafe.ai, and triage each blocking finding's evidence,
  including code excerpts and the configured rule files. Triage can be turned off
  with `--input triage=false`; the gate cannot.

## Configuration

Installing creates two files the repository owns and commits. Spec Kit never
overwrites them:

| File | Sets |
|---|---|
| `.specify/extensions/whetstone-core/whetstone-core-config.yml` | `base_ref`, the branch PRs merge into; `spec_source`, `spec_ref` and `require_spec`, where the spec is read and whether one is required |
| `.specify/extensions/whetstone-triage/whetstone-triage-config.yml` | rule files, tool configs and CI steps in the triage evidence |

`install.sh` also adds an ask rule for `specify workflow resume` to
`.claude/settings.json`; commit it with `.claude/`. The repository README's
[settings section](../README.md#what-whetstone-requires-of-your-own-settings) says
which keys in the project's settings file a run refuses. Set `gate_denials_in_a_row`
and `gate_denials_in_all` in the core config to change when the tool gate stops an
agent (3 in a row, 20 in all by default).

## Run

First lock the agents down: set `SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS` and
`PYTHONPYCACHEPREFIX` as the repository README's
[Lock down Claude Code](../README.md#lock-down-claude-code) section shows. Then
give the run a fresh temporary directory and start it, from the repository or from
the harness (the directory that holds `.specify/` and, in the harness layout, the
clone under `repo/`):

```bash
export TYPESAFE_API_KEY=...   # every run: the tool gate needs it
export TMPDIR=$(mktemp -d /tmp/whet.XXXXXX)
specify workflow run whetstone                      # everything on
specify workflow run whetstone --input shim_check=false --input triage=false --input claim_check=false
specify workflow run whetstone --input spec=none     # grade against no spec
rm -rf "$TMPDIR"
```

The run refuses to start without the flags, without `TMPDIR`, without
`TYPESAFE_API_KEY`, with a project settings file that widens what agents may write or
reach, with a
`TMPDIR` that is not empty, when `.claude/` or `.specify/` differ from `HEAD`, when
`repo/` is not a plain local clone, when the spec's `FREEZE` is missing or does not
match, when the spec is not yet approved, in a repository when the change edits
any intent alongside other files, or
(in a repository) when the change under review touches `.claude/` or `.specify/` and
`--input allow_protected=true` was not given. It starts with the lockdown canary (a
short agent run on `haiku`), which also checks that the network is closed. Nothing is
pushed, committed or changed. A run that stops at the gate continues with `specify
workflow resume <run id>` in a terminal, from the same shell: the same flags and the
same `TMPDIR`.

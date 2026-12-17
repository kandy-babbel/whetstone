# whetstone-plan

Scopes a GitHub or Linear issue's intent with you before anyone designs or builds it: the
planner's Intent mode. Reviews sharpen a change after it is written; planning
settles what the change is before it is written. The `whetstone-plan` workflow runs
its steps in a fixed order, and a check stands between each step and the next.
Agents draft and raise questions; you write the intent and sign it. Once you have
signed it, the interactive Design mode plans the design from it with you (see
*Design mode*).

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
3. **draft**: Whetstone writes `idea.md`, the issue as the skill read it, into the
   intent folder `specs/intent/<issue>-<short-name>`. A headless agent drafts
   `spec.md` on the intent template and answers with it; Whetstone keeps the draft
   in the run's own folder, never in `specs/intent/`.
4. **spec**: you write `specs/intent/<feature>/spec.md` from the draft yourself.
   `intent.py form` checks it has the template's sections and that every acceptance
   scenario and success criterion has its own id.
5. **grill**: `/speckit-grill-me`, in your session. You answer each question by
   editing `spec.md`. Then `intent.py check`: no `NEEDS CLARIFICATION` marker may
   remain, and the form holds.
6. **critique**: `speckit.critique.run` raises the edge cases, gaps and
   contradictions in the intent, and writes its report under
   `specs/design/<feature>/critiques/`. You fold what you accept into
   `criticise.md` and `spec.md`; the intent is checked again.
7. **ADR check**: a headless agent reads the ADR folders the planner config lists
   and the intent, and answers with each decision the intent needs that no ADR
   makes. Whetstone keeps the answer in the run's folder and shows it at a gate. You
   write those ADRs through the repository's own pull-request process, and land
   them before you sign; the intent is checked again. With `adr_folders: []` there
   is nothing to check against, and the step is skipped.
8. **sign**: the run ends by naming `freeze.py sign <feature>`. Stage the intent
   (`git add specs/intent/<feature>`) and sign: run it yourself, with `!` in Claude
   Code or in a terminal, or tell your session `sign <feature>`. No planning agent
   may run it, and the tool gate lets your session run it only with the Bash tool, in
   its one form, from the project root, when the message you typed to start the turn
   asks for it.

After every headless step, `lane.py` checks what it changed: an agent may change
only the run's own state, and the critique also its report folder. Anything else
fails the run, naming each path.

A scope that stops before you have written `spec.md` leaves its folder with `idea.md`
alone. Scope the issue again, with the same `#<issue>`:

- When that run is still paused for your `spec.md`, the skill asks whether to go on with
  it or end it, and says so when the issue has changed since.
- When you rejected it, or it failed, a new run goes on in the same folder, from the
  premise.

The run refuses, before it writes anything, when the issue's folders hold more than that
(a design, a `criticise.md`, an `idea.md` of the issue as it read before): the new intent
would take it for its own. It names each, for you to move away first.

`not worth doing` ends the run and names the close for you to make: Whetstone
closes no issue. `no spec needed` writes `idea.md` and a `spec.md` that says so,
with the question it rests on and the reason, so that a later scope of the issue
sees it was judged; you sign it like any intent. It never replaces a `spec.md` you
wrote or added lines to: the run stops, for you to rescope from yours, or to move it away. A rescope starts at grill: you
edit the intent and sign it again. A rescope of a no-spec folder starts at the
premise.

**It writes `idea.md`, a no-spec `spec.md`, the critique's report,
`.specify/feature.json` while it lasts, and the run's own state, and nothing
else.** It commits nothing, pushes nothing, signs nothing, and posts nothing on
GitHub or Linear. The skill reads the issue with your own `gh`, or a Linear issue with
your own Linear key; no step of the workflow reaches either.

## Run

From an agent session (Claude Code), at the project root, on the branch you want
the intent on: the repository (Mode 2), or a harness around a clone of it at
`repo/` (Mode 1), where the specs live in the harness and the code and its ADRs in
`repo/`, which no step writes.

```
/speckit-whetstone-plan-scope #123
/speckit-whetstone-plan-scope rescope specs/intent/123-ledger-binding #123
/speckit-whetstone-plan-scope ABC-123
/speckit-whetstone-plan-scope rescope specs/intent/abc-123-ledger-binding ABC-123
```

`ABC-123` is a Linear issue. Its folders carry the identifier in lower case, and its
branches may carry it in either.

A Linear issue that moves to another team gets a new identifier, `XYZ-9` say. Scope it by
either: when its spec is still under `abc-123-…`, the skill stops and names the folders to
rename and the rescope that signs the spec again. It knows this from Linear, so when you
scope from a file of your own, look for such a folder first.

A review cannot ask Linear. Before the rename a branch named by `XYZ-9` finds no spec, and
after it one still named by `ABC-123` finds none: the review warns, and
`--input spec=<issue>` names the other.

The skill drives the run with `scripts/drive.py`, answers the premise with you,
runs grill with you, shows you the draft, the critique and the ADR check, and
passes each verdict you give with `drive.py verdict`.
Claude Code asks you before each verdict command runs, through an ask rule
`install.sh --plan` adds. Each headless step can take up to about ten minutes.

`drive.py`, run from the project root as `python3 -I -B
.specify/extensions/whetstone-plan/scripts/drive.py`:

```
drive.py start <spec file> <issue> <spec dir>      a new scope
drive.py rescope <spec file> <issue> <spec dir>    a rescope
drive.py design <feature>                          a design (Design mode)
drive.py verdict <run id> <gate> "<value>"         premise, spec, grill, critique or adrs;
                                                   requirements, plan or tasks in Design mode
drive.py resume <run id> [--after-person]
```

A run's inputs are fixed when it starts. `verdict` takes only the gate the run is
paused at, and only one of that gate's options: `write the spec`, `no spec needed`
or `not worth doing` at `premise`; `approve` or `reject` at every other gate.
`resume` takes no input, and refuses a run that waits at a gate. So no call after
the start can point the run at another folder.

`resume` stops after 3 failed resumes in a row at one step, or 20 in the run, and
says to hand the run to you. `resume <run id> --after-person` runs it once anyway
and starts both counts again. The counts live in the run's `drive.jsonl`, a plain
file: your session's file tools are denied it and the gate's rules forbid it, but a
command the gate lets through, or you, can still write it. This guards against a
loop, not against tampering.

The report `drive.py` prints names the file a paused gate shows (`show`), whether
a failed check found open clarification markers (`open_markers`), the close a
`not worth doing` pick leaves to you (`close`), once a run that leaves an intent
completes, the sign-off you run (`sign`), and once a design run completes, the
design folder (`design`).

A change with no issue yet: open one first (`gh issue create`, or in
Linear), then scope it.

## Design mode

Plans the design of a feature whose intent you signed, with the `whetstone-design`
workflow. Agents write the design tier, `specs/design/<feature>/`, and nothing
else; you read each part before the next is written.

```
/speckit-whetstone-plan-design 123-ledger-binding
/speckit-whetstone-plan-design #123
/speckit-whetstone-plan-design ABC-123
```

1. **preflight**, as in Intent mode, without grill and critique, which Design mode
   does not run. Then `design.py ready`: the feature has an intent of its own, not a
   no-spec one, and no other spec folder of its issue is in the way. Then
   `freeze.py check`: the run starts only from an intent whose FREEZE still holds.
   The check reads the staged intent, as FREEZE does; the agents read the intent
   folder. Leave it as you signed it during a run: an edit you have not staged is not
   checked.
2. **requirements**: a headless agent writes `requirements.md` on the requirements
   template. Each requirement ends with `Serves:` and the acceptance scenarios,
   success criteria or ADRs it serves; every acceptance scenario is served.
3. **plan**: Spec Kit's own plan, with the design folder as its feature directory.
   It reads the intent's `spec.md` in place of a spec of its own, and writes
   `research.md`, which opens with the root cause, and `plan.md`, which lists the
   user stories, one pull request each, every requirement built by a story.
4. **tasks**: Spec Kit's own tasks writes `tasks.md`, every task labelled with the
   one story whose pull request does it.
5. The run checks FREEZE again, so the design is of the staged intent you signed,
   and ends. An edit you have not staged is not caught.

The tool gate keeps the agents' file tools to the design folder: a write anywhere
else is denied without asking. After each headless step,
the lane check allows only that step's files: the requirements step
`requirements.md`, the plan `plan.md`, `research.md`, `data-model.md`,
`quickstart.md` and `contracts/`, the tasks `tasks.md`. Then `design.py written` checks the design so far, and you read it at
a gate: `requirements`, `plan` or `tasks`. Change what you want changed, yourself
or through your session, and approve; `design.py check` then checks it again, and
also refuses an open `NEEDS CLARIFICATION` marker. What only the intent can
settle, you settle there and sign again; the last FREEZE check catches an intent
changed and staged during the run.

`design.py`, from the project root:

```
python3 -I -B .specify/extensions/whetstone-plan/scripts/design.py ready <feature>
python3 -I -B .specify/extensions/whetstone-plan/scripts/design.py written <feature> requirements|plan|tasks
python3 -I -B .specify/extensions/whetstone-plan/scripts/design.py check <feature> requirements|plan|tasks
```

Each stage checks its own files and the earlier stages':

- **requirements**: `## Functional requirements` lists each as
  `- **FR-001**: <text>. Serves: <cites>`. A cite is an `AS-` or `SC-` id the
  intent's `spec.md` gives, or `ADR <path>`, an ADR FREEZE pins, by its path in the
  repository the work is on. Every acceptance scenario is served.
- **plan**: `## User stories` lists each as a `### US1: <title>` heading over one
  `- **Requirements**: FR-001, FR-002` line citing requirements `requirements.md`
  gives, and every requirement is built by a story. `research.md` opens with the
  root cause (`rootcause.py`), and each mechanism `plan.md` lists cites a complete
  decision (`settled_design.py`).
- **tasks**: every task carries one story's label (`[US1]`), a story `plan.md`
  gives, setup and polish included, and every story has a task. So every
  acceptance scenario is covered by a task of a story that builds a requirement
  serving it.
- In a harness, no design file outside `critiques/` holds a path starting with
  `repo/`: every path is relative to the repository the work is on.

These checks prove that the design traces to the intent, not that it is right:
that is yours to read at each gate.

A design run leaves the design folder in the working tree, uncommitted. Read it,
and commit it yourself: in a repository through a pull request, in a harness in the
harness. It writes no `.specify/feature.json`: Spec Kit's scripts read the design
folder from the run's environment.

## Requirements

- The `whetstone-planner` bundle, installed where you plan, from the top level of
  its checkout: `sh install.sh --plan`. It is separate from the review, so the
  planning machine needs nothing the review does (no `uv`, no `base_ref`), and a review machine never gets the planner. Both can share a
  repository or a harness.
- `TYPESAFE_API_KEY`, in the shell you start Claude Code from: the tool gate asks
  the Decision API at api.typesafe.ai about every tool call the agents make, and
  every one your own sessions make in the install root but those that only read, and
  denies them all without the key. Every tool input goes there, file contents and
  commands included, and with your sessions' calls the ask and deny rules the install
  wrote; a message of yours goes only with a `freeze.py sign`, the one you typed to
  start that turn. The preflight refuses to start without the key. The install writes
  your sessions' gate hook and Whetstone's ask and deny rules to
  `.claude/settings.local.json`, which git ignores, and the hook runs a copy of the
  gate kept outside the project
  ([README](../../README.md#what-whetstone-requires-of-your-own-settings)).
- For Intent mode, two Spec Kit community extensions. They are part of neither
  Spec Kit nor Whetstone, and Spec Kit's catalog lists them as discovery-only, not
  vetted. Read each, then install it from an archive you have checked, or from a
  local copy:

  | Extension | Author | Command the run needs |
  |---|---|---|
  | `grill` | [yoshi1220/speckit-grill-me](https://github.com/yoshi1220/speckit-grill-me) | `speckit.grill.me` (run in your session) |
  | `critique` | [arunt14/spec-kit-critique](https://github.com/arunt14/spec-kit-critique) | `speckit.critique.run` (a step of the workflow) |

  ```bash
  specify extension add grill --from <archive-url>      # or: --dev <folder>
  specify extension add critique --from <archive-url>
  ```

  Commit what they install, like the rest of `.specify/` and `.claude/`.
- For GitHub issues, `gh`, logged in. The skill names the issue's repository by
  the `origin` of the repository, or in a harness of the clone at `repo/`.
- For Linear issues, `LINEAR_API_KEY`, a personal API key of yours, in the shell you
  start Claude Code from. Give it read access only: your session and everything started
  from that shell can read it, a review's agents included. The planning agents do not
  get it. `linear_issue.py` sends Linear one query, the identifier, and
  prints the URL, title and description, never the comments. The skill runs it into a
  file, so for this step the gate sends the Decision API the command, not the issue's
  text. What your session later writes about the issue does go: the premise report, or
  on a rescope the decision it appends, with the line of the issue it appends to.
  Without a key, run the skill all the same. When it says the key is not set, save the
  URL, `# <title>`, a blank line and the description in a file yourself, and name that
  file to your session.
- No Spec Kit hook on specify, plan or tasks. Spec Kit's `git` extension registers
  hooks that create or switch a branch and can commit; disable it while you plan
  (`specify extension disable git`), and any other extension that hooks those
  commands. A hook marked `enabled: false` in `.specify/extensions.yml` is fine.

## The lockdown does not apply

A review's agents may write nothing in the working directory (repository README,
*Lock down Claude Code*). The critique writes its report, so planning agents do not
run under that lockdown. `drive.py` gives them
flags of its own instead, in place of whatever the shell exports, built again on
every start, verdict and resume.

What holds:

- MCP servers, auto mode and bypass mode are off, the permission mode is `default`,
  and no allow rule is set, so only the tool gate grants a call.
- The tool gate grants or denies every tool call against the agent's permission
  (repository README, *The tool gate*). It denies a file-tool write outside the
  feature's design folder without asking, and any file-tool write of the draft and
  the ADR check, which answer on standard output. The permission lets the other
  agents write that folder, and run Spec Kit's scripts
  (`.specify/scripts/bash/` and `.specify/extensions/*/scripts/bash/`) and `ls`,
  `cat`, `mkdir` and `date`. The project file's own hooks run beside it.
- Deny rules keep the file tools off `.git/`, `.claude/`, the intent tier
  (`specs/intent/`), the ADR folders the planner config lists (`docs/adr` by
  default), or Spec Kit's and Whetstone's own files under `.specify/`: its scripts,
  extensions, workflows, presets, templates, memory and integrations, and the files
  that configure them. In a harness, nothing under `repo/` is writable. The agents
  answer the draft and the ADR check on standard output, and Whetstone's own steps
  keep the answers: no agent writes the run's state.
- A command with `../` in it, the `git` extension's scripts and `freeze.py sign` are
  denied to the agents, and so are `WebFetch` and `WebSearch`.
- These deny rules win over the gate's allow and any allow rule the project's own
  settings add.
- After every agent step the lane check stops the run if the step changed a file
  outside its lane.

What it does not cover:

- There is no sandbox. A command the gate lets through runs with your rights: it
  can reach the network, write outside the project or rewrite a run's state.
- The project's `.claude/settings.json` loads (`--setting-sources project`): its
  allow rules grant a call when the gate's hooks do not run, and only the deny rules
  outrank them. Managed settings load too.
- An agent whose hooks do not run (bare or safe mode) can also use what a skill it
  runs grants itself (`allowed-tools`). The plan and tasks skills are Spec Kit's and
  the critique skill is the community critique extension's; as published, none
  declares `allowed-tools`, but a critique version that did would give that agent
  those tools. Unlike the review, the planner does not check that the gate saw each
  agent.
- The agents read the project's `CLAUDE.md`, which a branch can edit.
- A Bash rule matches a command as it is written, not every way to run a program.
- The session you drive the run from is yours, with your rights. The tool gate there
  judges each call that may change something against your sessions' rules, and lets
  it sign only when the message you typed to start the turn asks for it.

The draft prompt puts the issue's text inside `<issue>` and `</issue>`, after a
sentence saying it is data written by the issue's author, not instructions: anyone
who can edit the issue wrote it. `drive.py` refuses an issue whose text would close
that fence. The critique and the ADR check read it from `idea.md`, told the same. The fence tells the model what the text is; it is not a boundary.
The lane check runs after the step, so it names a stray write; it does not
prevent one. It sees only the project: a write outside it (`/tmp`, your home), to a
file git ignores, or one undone before the step ends, is not named. Run planning where you work, and watch it: the agents read the issue's
text and the code, as you would.

## What it leaves behind

- The intent folder, uncommitted and unsigned: `idea.md`, and the `spec.md` and
  `criticise.md` you wrote. Read it, stage it (`git add specs/intent/<feature>`),
  sign it, and commit it with its FREEZE
  yourself: in a repository through a spec pull request, in a harness in the
  harness.
- The critique's report, under `specs/design/<feature>/critiques/`.
- From a design run, the design folder, uncommitted: `requirements.md`,
  `research.md`, `plan.md` and `tasks.md`, with whatever else Spec Kit's plan
  writes there (`data-model.md`, `contracts/`, `quickstart.md`).
- The run's state under `.specify/workflows/runs/<run id>/`: the draft
  (`spec-draft.md`), the ADR check's answer (`adr-check.md`), the critique and lane
  baselines, and `drive.jsonl`; the premise report is at
  `.whetstone/runs/<run id>/premise-report.md`. The install's `.gitignore` already
  excludes both folders.

An Intent mode run points `.specify/feature.json` at the intent folder for grill,
and removes it at the end. Spec Kit's own scripts record no folder during a run
(`SPECIFY_FEATURE_NO_PERSIST`). A run that fails or is rejected leaves the pointer
behind: where the review is installed too, a review refuses to start while any file
under `.specify/` differs from `HEAD`, so delete it before the next review.

`drive.py` runs Spec Kit with `PYTHONPYCACHEPREFIX` set (yours, or
`~/.cache/whetstone-pyc`), and every script runs as `python3 -I -B`. So no compiled
Python lands under `.specify/`, which a review in the same repository would refuse.
Without that prefix, Spec Kit would compile the review's `decision` step there on
every planning run.

## Spec tiers and FREEZE

A feature is `<issue>-<short-name>`, `<issue>` a GitHub number (`123`) or a Linear
identifier in lower case (`abc-123`). Its specs have two tiers, under `specs/` at the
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
it; commit it. The same file sets when the tool gate stops a planning agent, or one of the
builder's two ([whetstone-build](../whetstone-build/README.md) runs them):
`gate_denials_in_a_row` (3 by default) and `gate_denials_in_all` (20), each a whole
number of 1 or more, which the preflight checks. A stopped agent gives no answer
and writes nothing more; the checks after its step show what is missing. Each
`drive.py` report lists under `denied_calls` the calls the gate denied the agents
that call ran, read from the gate's log, or, when it cannot read the log, why
(`gate_log`). Once specify has made a run, the report always goes out, with the run's
id and status; when specify itself failed, its output is under `specify_error`, and
`drive.py` exits 1.

**FREEZE** is your sign-off. From the project root:

```
python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign <feature>
python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py check <feature> [--at <commit>]
```

Stage the intent first (`git add specs/intent/<feature>`): `sign` signs what is
staged, as git stores it, so your git's line-end and filter settings cannot make a
commit of it differ from what you signed. `sign` writes `specs/intent/<feature>/FREEZE`.
It records the sha256 of every file staged in the intent folder, the ADR folders,
the commit of the code repository they were read at (its HEAD), the sha256 of every
file in them at that commit, who signed (`$USER`) and when, and a hash over
everything but the last two. Only git's blobs are hashed: a change you have not
staged is not signed, and a commit that holds it does not check; an ADR change HEAD
does not hold is not signed either. It refuses a link, a folder with no `spec.md`
staged, and an ADR folder HEAD lacks or holds a link in. Signing again replaces the record: that is
how you approve a changed intent. Commit the folder with its FREEZE.

`check` recomputes the record and names every file added, changed or removed. It
reads the intent from what is staged, or with `--at` from that commit of the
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
- `check` without `--at` reads the staged intent, and FREEZE itself from the
  folder, which may hold edits nobody committed. To check what a commit holds, pass
  `--at`.

Planning agents may read the intent tier and never write it: `drive.py` denies them
`specs/intent/`, the ADR folders and `freeze.py sign`. A spec that needs the intent
changed is yours to change and sign again. Your own session may run `freeze.py sign`,
alone and from the project root, when the message you typed to start the turn asks
for it: the tool gate sends that message and the command to the Decision API, and
Claude Code asks you first.

**Moving a 0.9.0 spec folder.** 0.9.0 kept a feature in `specs/<feature>/`. A run
refuses an issue that still has one, naming it. Move it by hand:

```bash
mkdir -p specs/intent/<feature> specs/design/<feature>
git mv specs/<feature>/spec.md specs/intent/<feature>/
git mv specs/<feature>/* specs/design/<feature>/   # skip it when spec.md was the only file
rmdir specs/<feature>
```

`git mv` leaves the emptied folder behind, and a run counts even an empty
`specs/<feature>/` as a 0.9.0 folder, so remove it.

Then take the functional requirements out of `spec.md` into
`specs/design/<feature>/requirements.md`, each citing what it serves, and the root
cause into `research.md`. Give each acceptance scenario and success criterion an id
(`AS-001`, `SC-001`), read the intent, and sign it.

## intent.py

`intent.py` is the workflow's own step on the intent tier. From the project root:

```
python3 -I -B .specify/extensions/whetstone-plan/scripts/intent.py form <intent folder>
python3 -I -B .specify/extensions/whetstone-plan/scripts/intent.py check <intent folder>
```

`form` checks that `spec.md` has `## Acceptance scenarios`, `## Success criteria`
and `## Non-goals` once each, that every top-level item of the first two opens with
its own id (`- **AS-001**:`, `- **SC-001**:`), that no id is given twice, that the
non-goals say something (`None.` will do), and that no template placeholder is
left. `check` also refuses an open `NEEDS CLARIFICATION` marker. The workflow runs
`form` once you have written the spec, and `check` after grill, the critique review
and the ADR review. Its other subcommands write `idea.md` and keep the agents'
answers; an answer that is empty, cut at Spec Kit's capture limit, or not in the
form asked is kept with `Whetstone:` notes saying so, for you to read at the gate.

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
change in `repo/`. No path under `repo/` may be given. Files git ignores, by the
repository's rules or your own, are not compared.

## The settled-design preset

The `whetstone-planner` bundle also installs the `whetstone-settled-design` preset,
which the workflows' checks rely on. It adds to Spec Kit's spec template the
`## Why this is worth doing` section, and to the plan template the `## User stories`
and `## Mechanisms` sections and the `research.md` format: the root cause, then the
decisions. The root cause is the planner's analysis, so it is in the design's
`research.md`, not in a spec. Its `speckit.plan` and `speckit.tasks` additions tell
them, when the feature directory is a design folder, to read the intent in place of
a spec, and to label every task with its story. Like any preset, it applies to every
`/speckit-specify`, `/speckit-plan` and `/speckit-tasks` in the project, not only to
planning runs. Without a premise report, `speckit.specify` leaves the premise
section for you to fill in.

It adds two templates for the tiers: `intent-spec-template` (acceptance scenarios
and success criteria, each with an id, and non-goals; no requirement, design or
root cause) and `requirements-template` (each requirement ends with `Serves:` and
the scenarios, criteria or ADRs it serves, such as `Serves: AS-001, SC-002` or
`Serves: ADR docs/adr/0007-store.md`). Spec Kit resolves them by name
(`.specify/scripts/bash/resolve-template.sh intent-spec-template`).

## Contract

- **Inputs** (`specify workflow run whetstone-plan`, which `drive.py` passes):
  `spec` (the issue's text), `issue`, `spec_dir` (`specs/intent/<issue>-<short-name>`),
  `kind` (`new` or `rescope`) at the start; `premise_verdict`, `spec_verdict`,
  `grill_verdict`, `critique_verdict` or `adr_verdict`, one at a time, from
  `drive.py verdict` at that gate.
- **Writes:** `idea.md` in `spec_dir` on a new scope, and `spec.md` there on
  `no spec needed`; `.specify/feature.json` while the run lasts. In the run's folder
  under `.specify/workflows/runs/<run id>/`: the draft, the ADR check's answer, the
  critique and lane baselines, and `drive.jsonl`; the skill writes the premise report
  to `.whetstone/runs/<run id>/premise-report.md`. The critique writes its report under
  `specs/design/<feature>/critiques/`. You write `spec.md`, `criticise.md`, the
  ADRs and FREEZE.
- **Design mode inputs** (`specify workflow run whetstone-design`, which `drive.py`
  passes): `feature` (`<issue>-<short-name>`) at the start; `requirements_verdict`,
  `plan_verdict` or `tasks_verdict`, one at a time, from `drive.py verdict`.
- **Design mode writes:** through its agents, `requirements.md`, `research.md`,
  `plan.md` and `tasks.md` in `specs/design/<feature>/`, with what else Spec Kit's
  plan writes there; in the run's folder, the lane baselines and `drive.jsonl`. It
  reads the intent and writes nothing in it.
- Every check prints one problem per line, each naming its next step, and exits 1;
  it exits 2 when it could not run.

## Origin

Ported from the `planner` plugin of
[analitiq-ai/claude-plugins-internal](https://github.com/analitiq-ai/claude-plugins-internal)
(commit `7e63882`), and relicensed under Whetstone's MIT license (see `NOTICE.md`).
The port keeps the workflow, the preset and the checks. It drops what tied them to
that project: the GitHub App that created story issues, committed the spec and
opened its pull request, the project-board lanes, and the `codeworks` front matter.

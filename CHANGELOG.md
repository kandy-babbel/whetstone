# Changelog

## Unreleased

- **New: the builder** (#9, parts 1 and 2). `/speckit-whetstone-build-story <feature> US1` has
  one story of a signed and designed feature built by an agent. It works in a clone of its
  own, outside your project, with no remote. `build.py` checks that it changed no git state,
  spec, ADR or install file. A second, read-only agent rules whether the change acts at the
  root cause, and `build.py` commits the work in the clone. You bring the branch over, review
  it and push it: nothing is pushed or posted for you. The new `whetstone-build` extension
  is part of the `whetstone-planner` bundle
  ([its README](extensions/whetstone-build/README.md)).
  - A build ends `built`, `blocked`, `held` or `failed`. `build.py resume` runs the builder
    again in the same clone, after it has put back every path the builder may not change,
    and `build.py accept` takes work the root-cause check held.
  - The report lists what the builder wrote that git ignores, since the branch will not have it.
  - Work that changes what a link in a protected folder leads to, as `.agents/rules` by
    `.claude/rules`, is built, and the report names those files.
  - **There is no sandbox.** The builder runs the repository's tests and installs its
    dependencies with your rights, so that code can reach what you can.
  - The tool gate has a permission for each of the two agents, `builder` and `root-cause`,
    and your own session may not change a build's record or git directories.
- `install.sh --plan` adds an ask rule for every `build.py` command, and in a harness a section
  on building to `AGENTS.md`, once the builder is in the bundle it installed. Run it again
  after the upgrade.
- The tool gate ignores an `XDG_STATE_HOME` that is not an absolute path, as the XDG
  specification says. It kept its records in a folder under each working directory before.
- `freeze.py check` says that git could not read the intent's or an ADR folder, where it said
  that the commit has no such folder. When your clone lacks the commit the ADRs are pinned at,
  it gives the command that fetches that commit: a plain `git fetch` brings a shallow clone
  nothing older.
- The planner's scripts stop when a branch or tag names a commit your repository has lost,
  where they took it for one that does not exist.
- Not built yet: the hand-back check, the round verdicts, the build loop and the autonomous
  replan.

## 0.11.1

- **Fix: an issue whose spec folder holds no `spec.md` can be scoped again** (#5). Scope
  and rescope each refused it and named the other. A scope stopped before its spec was
  written is now taken up in its folder, when that holds only `idea.md` and the issue
  still reads the same. Anything else in the issue's folders, in either tier, is named
  for you to move away first.
- `/speckit-whetstone-plan-scope` on an issue with a run that still waits for your
  `spec.md` offers to go on with that run.
- A `spec.md` in `specs/design/` of an issue with none in `specs/intent/` is named, with
  where to move it. A Linear issue that moved to another team is no longer said to have
  no spec then.
- **Fix: `no spec needed` no longer overwrites a `spec.md` you wrote** or added lines to
  while the run waited at the premise (#6). The run stops and keeps it, for you to rescope from
  it, or to move it out of the folder and resume. A `spec.md` that is a link is not
  written through.

## 0.11.0

- **Linear issues, in planning and review.** An issue is a GitHub number (`123`) or a
  Linear identifier (`ABC-123`). A Linear issue's feature is `abc-123-<short-name>`, in
  lower case, under `specs/intent/` and `specs/design/`.
  - `/speckit-whetstone-plan-scope ABC-123` scopes it, and `/speckit-whetstone-plan-design
    ABC-123` designs it. The new `linear_issue.py` reads its URL, title and description
    with your own `LINEAR_API_KEY`, as `gh issue view` reads a GitHub issue.
  - A review binds the spec of the Linear issue that starts the branch name's last part,
    in either case (`feature/ABC-123-x`), and `--input spec=ABC-123` names one.
  - A Linear issue that moved to another team is recognized by its earlier identifiers.
    The skill names the spec folders to rename, so that the issue keeps one feature.
- **`issue` in `.review/current/spec.json`, and under `spec` in `.review/report.json`, is a
  string** (`"123"`, `"abc-123"`); it was a number.
- A branch whose last part starts like a Linear identifier (`release-2-notes`) is now
  read as that issue. It has no spec folder, so the review still binds no spec; the
  warning says so in place of "names no issue". It, too, now says how to name another
  issue.

## 0.10.0

Specs get two tiers and a sign-off, the planner scopes the intent with you, and the
review grades a change against that intent. The design is
[docs/design/specs-and-gating.md](docs/design/specs-and-gating.md). Every agent now
runs behind a tool gate ([docs/design/tool-gate.md](docs/design/tool-gate.md)).

- **New: the tool gate, for every agent Whetstone starts.** Before each tool call, a
  hook (`gate.py`) sends the call and the agent's written permission to the Decision
  API at api.typesafe.ai. It answers `allow` when the answer is `allowed`, and `deny`
  otherwise and on any error. Nothing else grants an agent a call while its hooks
  run: the flags set default mode and no allow rule. The gate keeps each agent's file
  tools to its own folder, its `TMPDIR` or the feature's design folder (none for the
  draft and the ADR check), and denies a write anywhere else without asking. Deny
  rules still win over the gate's `allow`. It is always on. The agent is told by the
  start of the prompt Whetstone wrote; the planner's three prompt steps now start with the line
  `Whetstone agent: <name>`. An agent denied `gate_denials_in_a_row` calls in a row (3)
  or `gate_denials_in_all` in all (20) is stopped; both are set in the workflow's
  config. The review report lists every refused call under `denied_calls`; the
  planner's step report lists those the gate denied, read from the gate's log, whose
  records carry a run tag, or why it could not read the log (`gate_log`). The gate's
  log is yours alone (0600) and is rotated at 10 MB.
- **Breaking: the review's agents run without a sandbox, and the canary is gone.**
  The gate grants every call, so the sandbox, the canary that tested it, the
  `whetstone-canary` workflow and the `speckit.whetstone-core.canary` command are
  removed, and bubblewrap is no longer required. A command the gate lets through can
  reach the network: keeping secrets off it is the job of the CI or machine that runs
  Whetstone.
- **Security: the review takes no answer from an agent the gate did not record.** In
  bare or safe mode Claude Code runs no hook, and an agent gets what Claude Code allows
  without them: reads in the project, the project's allow rules, and what a skill it
  runs grants itself (pr-review-toolkit's review skill grants Bash). An answer now
  counts only when the gate recorded the agent's session. This catches hooks left off
  by mistake; an agent that has Bash without them could write that record itself. The
  planner's agents run Spec Kit's plan and tasks skills and the community critique
  extension's; as published, none declares `allowed-tools`.
- **Breaking: every run needs `TYPESAFE_API_KEY`,** review and planning, triage on or
  off: `setup` and the planner's preflight refuse to start without it. Every agent's
  tool calls, with their inputs in full, go to api.typesafe.ai; the prompt and tool
  results never do.
- **Breaking: the agents read only the project's settings file.** The flags carry
  `--setting-sources project`, so your `~/.claude/settings.json` and the project's
  `.claude/settings.local.json` no longer reach them: a model, environment variables
  or an `apiKeyHelper` set there do not apply. The review's flags enable
  pr-review-toolkit themselves (`enabledPlugins`), by the id your own settings give it,
  so export what `lockdown.py flags` prints. The project file's own hooks now run in
  the review, beside the gate; until now the review switched every hook off.
- **With the planner, your own sessions are gated too.** `install.sh --plan` copies the
  gate out of the project, to `whetstone/gate/bin/` under `~/.local/state` or
  `$XDG_STATE_HOME`, so that a checkout or an edit in the project does not change it
  (the README lists the exceptions), and writes
  its hook to `.claude/settings.local.json`, by the full paths of `python3`, the copy
  and the project, with `disableAllHooks: false`, `plansDirectory: ".whetstone/plans"`
  and deny rules that keep the Edit and Write tools off `.specify/`'s own files,
  `.claude/`, `~/.claude/` and the gate's own folder; it adds `.whetstone/` to `.gitignore`. Run the install
  again after an upgrade. Tools that only read pass. Every other call, whichever tool
  makes it, goes to the Decision API with your sessions' rules, which name what is
  protected by what it is, not by its name, and with the ask and deny rules in that
  file: a call that gets around one, by another spelling, path, tool or script, is not
  allowed, and a verdict or sign-off is given only through the command an ask rule
  puts before you. Without those rules there, the calls are denied. `freeze.py sign` runs only with the Bash
  tool, in its one form, from the install root, when the message you typed to start
  the turn asks for it: Claude Code's transcript marks a typed message, and the gate
  sends that message and the command to the Decision API. Before, ask rules matched
  one spelling of a command: `drive.py verdict` without `-I -B` was not asked, and a
  session could edit a paused run's state and resume it. A run of Whetstone's own
  workflows, started as its skills spell it (the planner through `drive.py`, the
  review with `specify workflow run whetstone`), may start its agents; no other script
  under `.specify/extensions/` gets that. What a script, `make` or a
  workflow file does once your session runs it is not seen by the gate.
- **The premise report moves to `.whetstone/runs/<run_id>/premise-report.md`,** out of
  `.specify/`, which your session's file tools may no longer write.
- **A run is resumed only on the workflow version it started with.** Spec Kit resumes
  a run on the copy of the workflow it saved at the start; `drive.py` refuses a run
  whose copy is of another version than the one installed, and says to start again.
- **Compiled Python stays out of the working tree.** Whetstone's own steps keep it
  in `$PYTHONPYCACHEPREFIX`, or `~/.cache/whetstone-pyc` when that is not set, not in
  `.review/pyc`.
- **Security: `setup` refuses files git tracks under `.review/` or
  `.specify/workflows/runs/`.** Ignored is not untracked: a branch could commit a
  compiled script under `.review/pyc`, which ran in place of Whetstone's own, or a
  claim cache or ledger that Whetstone trusted as its own.
- **Planning agents' file tools write only their design folder:** the gate denies a
  write anywhere else, outside the project too, without asking. The lane check after
  each step still names anything else a command changed, but misses writes git
  ignores.

- **Breaking: export the review flags again.** `SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS`
  now carries `disableAutoMode` and `permissions.disableBypassPermissionsMode`, both
  `"disable"`, and three more deny rules: `Edit(~/**)`, `WebFetch` and `WebSearch`. The
  sandbox settings and the allow rule are gone. The guard requires `--permission-mode
  default` exactly once, and accepts no flag and no settings key that Whetstone does
  not set; extra deny rules are the one addition allowed. A shell that still exports the 0.9.0 value is refused at
  `setup`, and the message names the command to run: `export
  SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS="$(python3 -I -B
  .specify/extensions/whetstone-core/scripts/lockdown.py flags)"`; the README now
  shows that line in place of the value. Until now, a
  `defaultMode: "auto"` in your own settings, with no `--permission-mode` in the flags,
  started the review agents in auto mode while every check passed.
- **Breaking: the project's settings file may not widen what the review's agents
  reach.** Claude Code merges list settings across the project's `.claude/settings.json`
  and the inline `--settings`. The README said the inline settings won; that was wrong.
  `setup`, every guard step and the new `lockdown.py check` now stop when the file sets
  `permissions.additionalDirectories`. The message names the file and the key. Its
  allow rules are not refused: the gate decides every call while its hooks run.
- **Breaking: planning verdicts go through `drive.py verdict`.** `drive.py resume <run
  id>` takes no input any more. A verdict is `drive.py verdict <run id> <gate>
  "<value>"`: `premise` takes `write the spec`, `no spec needed` or `not worth doing`;
  `spec`, `grill`, `critique` and `adrs` take `approve` or `reject`. A verdict is refused
  unless the run is paused at that gate and the value is one of its options, and
  `resume` refuses a run that waits at a gate. Before, `resume` passed any
  `<input>=<value>` to Spec Kit, which kept it: `resume <run id> spec_dir=elsewhere`
  pointed every later step at a folder no check had graded. In the report `drive.py`
  prints, the file a paused gate shows is now `show` (it was `critique`), and a
  completed run that leaves an intent adds `sign`.
- **Breaking: a top-level `repo` always makes the project a harness.** A `repo` entry at
  the project root, folder or link, makes it a harness for the review, the planner and
  `install.sh` alike, and each stops, naming the fix, when `repo/` is not a local clone
  of its own. Before, `install.sh` installed the review in a repository whose `repo/`
  was not a clone, and every run there was then refused. A repository with a `repo/`
  folder of its own can use Whetstone only from a harness.
- **Breaking: specs move into two tiers.** A feature is `<issue>-<short-name>`. Its
  intent, which you write, is `specs/intent/<feature>/`: `spec.md` (acceptance
  scenarios and success criteria, each with an id, and non-goals), `idea.md`,
  `criticise.md` and `FREEZE`. Its design, which the planner writes, is
  `specs/design/<feature>/`: `requirements.md`, `research.md`, `plan.md`, `tasks.md`
  and `critiques/`. The root cause of a defect moves from `spec.md` to `research.md`:
  it is the planner's analysis, so it belongs to the design. A planning run refuses an
  issue that still has a 0.9.0 folder, `specs/<feature>/`, and a review reads only the
  new folders. Move each one, from the project root:

  ```bash
  F=<feature>
  mkdir -p specs/intent/$F specs/design/$F
  git mv specs/$F/spec.md specs/intent/$F/
  git mv specs/$F/* specs/design/$F/      # skip it when spec.md was the only file
  rmdir specs/$F
  ```

  Then move `spec.md`'s functional requirements into
  `specs/design/<feature>/requirements.md`, each ending with `Serves:` and what it
  serves, and its `## Root cause` section into `research.md`. Rewrite `spec.md`
  (unless it says `# No spec needed`) with the intent template's sections, `## Acceptance scenarios`, `## Success criteria` and
  `## Non-goals`, giving each scenario and criterion its own id (`AS-001`, `SC-001`).
  Stage it (`git add specs/intent/<feature>`), sign it with `freeze.py sign <feature>`,
  and commit the folders: once an intent is at
  the review's source, a review of a branch for that issue refuses it without a
  `FREEZE`.
- **The review grades against the intent.** `setup` binds the change to its feature's
  spec. By default the feature is the one for the issue whose number starts the branch
  name's last part (`feature/123-x`: issue 123). The new input `spec` names another
  issue (`--input spec=<issue>`) or none (`--input spec=none`). The intent and the
  design are read from a commit, never from a working tree: in a repository at the
  merge-base with `base_ref`, in a harness at `spec_ref`. `FREEZE` is checked against
  the intent and against the ADRs it pins, and the intent, the design and the ADRs at
  the pinned commit are copied to `.review/current/spec/`. `.review/report.json`
  records the binding under `spec`, `null` when none is bound.
- **The run refuses, naming the next step,** when `FREEZE` is missing or does not
  match, when the repository lacks the commit `FREEZE` pins (exit 2: fetch it), when
  there are several spec folders for the issue, when `--input spec=<issue>` finds no
  folder, when the spec is on the branch but not yet approved, and, in a repository,
  when the change edits any intent alongside other files, whichever spec is bound. A change that touches only `specs/`
  and adds or edits its feature's intent is reviewed with no spec bound, as a spec
  change. It warns when the branch name gives no issue or
  no folder, when `spec=none` is given while the issue's folder exists, when the ADR
  folders at the review base differ from the pinned ones, when the pinned commit is not
  an ancestor of the review base, and when the change edits the design or the ADR
  folders.
- **A departure from the intent is never taste.** The reviewer reports a change that
  breaks an acceptance scenario, a success criterion, a non-goal or a pinned ADR as
  `goal-alignment`, Important. While a spec is bound, triage never dismisses such a
  finding (`goal_alignment_kept` in the summary). Work that no task of the design
  covers is `scope`, Minor.
- **New config keys** in `whetstone-core-config.yml`: `spec_source` (`repo` or
  `harness`), `spec_ref` (default `HEAD`) and `require_spec` (default `false`).
  `install.sh` adds `spec_source` for your layout, and in a harness `spec_ref` at the
  harness's current branch, when they are not set.
- **Security: the triage steps run `uv` isolated.** They ran `uv run --no-project`
  without `--isolated --no-config`. In a repository, a branch's `uv.toml` or
  `[tool.uv]` could point them at another package index, for code that runs with your
  rights. They now run like every other step, and a test checks every `uv run` in the
  workflows.
- **Whetstone's git ignores replace refs and grafts.** Anyone who could write the
  reviewed clone's `.git` could substitute the blobs in the diff the agents review
  (`refs/replace`), or move the merge-base (`.git/info/grafts`). Every git call of the
  review's own steps now sets `GIT_NO_REPLACE_OBJECTS=1` and `GIT_GRAFT_FILE=/dev/null`.
  The planner's git calls and `install.sh`'s read-only ones now ignore user and system
  config, hooks, replace refs and grafts too, and the harness commit runs with hooks
  off. All three gits drop the caller's `GIT_*` variables, such as `GIT_DIR` or
  `GIT_CONFIG_PARAMETERS`, and git attributes outside the repository, and keep your own
  ignore rules. A moved `base_ref` is still not detected.
- **The working tree is frozen during a run.** Before every agent step, and before the
  report, the guard builds the tree of the change again and stops the run when it differs from the one
  `setup` recorded. Before, only `HEAD` was checked, while the agents read the files as
  they are.
- **`setup` checks `repo/` before it moves an earlier run.** A `repo/` that was not a
  plain local clone used to be refused only after the earlier run's files had moved to
  `.review/previous/`.
- **The reviewer runs no `gh` at all,** as the other agents' prompts already said. It
  now reports text in the change that addresses reviewers or AI agents as a `security`
  finding, and never follows it.
- **The review skill checks what `setup` checks.** Its precheck, `git status
  --porcelain -- .claude .specify`, missed the ignored files that stop a run. It now
  runs `lockdown.py check`: setup's own integrity check, plus the project's settings
  file.
- **Triage evidence comes from the base commit.** The rule, config and CI files in each
  evidence file were read from the branch's working tree, so a branch could rewrite the
  rules its own findings were judged by. They are now read from the base commit, as the
  conventions already were. The code around a finding is still the change, from
  tracked files only.
- **`install.sh` adds ask and deny rules to your own `.claude/settings.local.json`** at
  the install root, which it adds to `.gitignore`, so they hold in your own Claude
  Code sessions; the project's shared `.claude/settings.json` is left as it is, and a
  checkout cannot change the rules. Both installs add an ask rule for `specify workflow
  resume`. The planner's install adds ask rules for `drive.py verdict`, `freeze.py
  sign` and direct runs of `whetstone-plan` and `whetstone-design`, and deny rules for
  `specs/intent/**` and each ADR folder. It creates the file if needed, adds only what
  is missing, says what it added, and keeps everything else; a file that is not a JSON
  object stops the install before anything changes. Rules an earlier install put in
  `.claude/settings.json` are taken out of it: commit that file once.
- **Planning runs in a harness too.** `install.sh --plan --harness <repository> [dir]`
  makes or reuses a harness, and `install.sh --plan` inside a valid harness installs
  there; the planner and the review can share one. The specs live in the harness's
  `specs/`, the agents read the code and the ADRs in `repo/`, which no step writes, and
  the scope skill reads the issue from `repo/`'s `origin`. In a harness the planner adds
  a "Planning with Whetstone" section to `AGENTS.md` and makes the harness commit, of
  `.specify/`, `.claude/`, `.gitignore`, `.prototools`, `AGENTS.md` and `CLAUDE.md`
  only: a spec you have staged or are writing is left as it is. The
  review's section there now speaks of the review's other skills, so the two do not
  contradict each other.
- **FREEZE.** `freeze.py sign <feature>` records the sha256 of every file staged in the
  intent folder, as git stores it, and of every file in the ADR folders the planner config lists, read at the code
  repository's `HEAD` (`repo/` in a harness), with that commit, who signed (`$USER`)
  and when. An ADR change `HEAD` does not hold is not signed; it refuses an ADR folder
  `HEAD` lacks.
  `freeze.py check <feature> [--at <commit>]` recomputes the record and names every
  file added, changed or removed. It reads the ADRs at the pinned commit, so an ADR
  merged later breaks no sign-off. Every side hashes git's blobs, never a working tree,
  so your git's line-end and filter settings cannot make a commit differ from what you
  signed: you stage the intent before you sign it, and a change you leave unstaged is
  not signed, so a commit that holds it does not check. The hash is no signature: a `FREEZE` is as
  trustworthy as the commit that lands it. `signed_by` and `signed_at` are outside the
  hash.
- **ADR folders** are listed in `.specify/extensions/whetstone-plan/whetstone-plan-config.yml`
  (`adr_folders:`, default `docs/adr`; `[]` lists none). Spec Kit installs it from the
  extension's template; commit it. `install.sh --plan --adr-folder <path>`, repeatable,
  sets the list; an upgrade without it keeps the folders already set.
- **Planning scopes the intent, and you write it.** The `whetstone-plan` workflow is now
  the planner's Intent mode: premise, draft, spec, grill, critique, ADR check.
  Whetstone writes `idea.md` from the issue into `specs/intent/<feature>/`. An agent
  drafts `spec.md` on the intent template and answers with it, and the draft stays in
  the run's own folder. You write `spec.md` yourself. Grill's questions are answered by
  editing `spec.md`. The critique writes its report under
  `specs/design/<feature>/critiques/`, and you fold what you accept into `criticise.md`
  and `spec.md`. No agent writes the intent tier. The 0.9.0 steps that wrote the plan
  and the tasks are gone from this workflow.
- **An ADR check.** After the critique, an agent reads the ADR folders the planner
  config lists, and the intent, and names each decision the intent needs that no ADR
  makes. Whetstone shows its answer at a gate. You write those ADRs through the
  repository's own pull requests, and land them before you sign. With `adr_folders: []`
  the step is skipped.
- **The intent is checked after every edit.** `intent.py` checks `spec.md` once you
  have written it, and again after grill, the critique review and the ADR review: the
  template's three sections, that each scenario and criterion has its own id, that no id
  repeats and no placeholder is left, and, from grill on, that no `NEEDS CLARIFICATION`
  marker remains. Before, edits made at the critique review were never checked.
- **Every agent step is lane-checked.** `lane.py mark` records the project before the
  draft, the critique and the ADR check, and `lane.py check` fails the run on any change
  outside the run's state (and, for the critique, its report folder), a moved `HEAD` or
  branch, and in a harness any change in `repo/`, naming each path. Files git ignores,
  by the repository's rules or your own, are not compared, nor is a write outside the
  project.
- **The run ends with your sign-off, not its own.** A completed run's report gives
  `freeze.py sign <feature>` for you to run, once you have staged the intent, with `!`
  in Claude Code or in a terminal, or for your session to run when you tell it
  `sign <feature>`.
  `no spec needed` writes `idea.md` and a no-spec `spec.md`, which you sign the same
  way. A rescope starts at grill; you edit the intent and sign it again.
- **`.specify/feature.json` is released.** The run points it at the intent folder for
  grill, and its last step removes it. A run that fails or is rejected leaves it behind;
  where the review is installed too, delete it before the next review.
- **The settled-design preset** adds an intent `spec.md` template
  (`intent-spec-template`) and a `requirements.md` template (`requirements-template`),
  in which each requirement ends with `Serves:` and the scenarios, criteria or ADRs it
  serves.

- **The planner's interactive Design mode.** `/speckit-whetstone-plan-design
  <feature>` (or `#<issue>`) runs the new `whetstone-design` workflow on a feature whose
  intent you signed, and starts only when `freeze.py check` passes. An agent writes
  `requirements.md`; Spec Kit's plan writes `research.md` (opening with the root cause)
  and `plan.md` (user stories, one pull request each); Spec Kit's tasks writes
  `tasks.md`, every task labelled with its story. Agents write in
  `specs/design/<feature>/` and nowhere else. You read each part at a gate
  (`requirements`, `plan`, `tasks`) and pass your verdict with `drive.py verdict`.
  After each agent step a lane check allows only that step's files, and the new
  `design.py` checks the trace: every requirement cites an acceptance scenario, success
  criterion or pinned ADR that exists; every story cites requirements; every task
  carries one story's label; every acceptance scenario is covered by a task. The
  settled-design and root-cause checks run on the plan; in a harness every path in the
  design must be relative to the repository. `FREEZE` is checked again at the end. The
  run commits, pushes, signs and posts nothing.
- **The root cause moves to `research.md`.** The spec template drops `## Root cause`,
  and `rootcause.py check <design folder>` reads `research.md`. The plan template adds
  `## User stories`, and the settled-design preset adds a `speckit.tasks` section for
  design folders. `preflight.py` takes a mode: Design mode needs neither grill nor
  critique.

- **Planning agents are locked down further.** Their flags turn off MCP servers, auto
  mode and bypass mode, set the permission mode to `default` with no allow rule, and
  run the tool gate, which alone grants a call. Deny rules keep
  the file tools off `.git/`, `.claude/`, Spec Kit's and Whetstone's own files under
  `.specify/`, `specs/intent/`, the ADR folders, and `repo/` in a harness. They also
  deny `WebFetch`, `WebSearch`, `freeze.py sign`, the `git` extension's scripts and any
  command containing `../`. Before, `Bash(.specify/*)` ran any file an agent wrote under
  `.specify/`. There is no sandbox, so a command the gate lets through can reach the
  network. The project's own settings still load: their allow rules grant a call when
  the gate's hooks do not run, and their hooks run.
- **Preflight checks more.** The project must be the top level of a git checkout, and a
  harness passes only when `repo/` is a local clone of its own, by the rules the review
  uses. A run also stops at its first step while Spec Kit's `git` extension is enabled,
  or while `.specify/extensions.yml` has a hook on specify, plan or tasks that is not
  `enabled: false`: those hooks create or switch branches and can commit, and planning
  switches and commits nothing.
- **The issue is fenced as data.** The draft prompt puts the issue's text inside
  `<issue>`, after a sentence saying it is data, not instructions. `drive.py` refuses an
  issue whose text would close the fence. The fence tells the model what the text is; it
  is not a boundary.
- **A loop guard on resume.** After 3 failed resumes in a row at one step, or 20 in a
  run, `resume` stops and hands the run to you. `resume <run id> --after-person` goes
  on. This guards against a loop, not against tampering: the counts are kept in a
  plain file in the run's folder, which a command the gate lets through, or you, can
  still write.
- **Fixes.** `critique_report.py` exits 2 with a next step when it cannot run, like the
  other checks. Leftovers from the port are gone: the workflow's prompt for its `spec`
  input, a docstring citing another project's spec, and the preset's description of its
  wrap template.
- **Tests.** `tests/core/` is new: the lockdown's flags and the settings files, git's
  environment, the tree freeze, `setup`'s order, the triage evidence, the
  review's prompts and workflows, and the spec binding with its `FREEZE` checks. A
  cross-test signs an intent with the planner's real `freeze.py sign`, in a repository
  and in a harness, and binds the review to it, so the two hashers cannot drift apart.
  `tests/plan/` adds `install.sh` against a local bare repository, `freeze.py`,
  `lane.py`, `intent.py`, `design.py`, the Design-mode workflow, preflight, the
  verdicts and the loop guard. The README's
  release steps give the command for each suite.

## 0.9.0

- **Whetstone plans.** A new bundle, `whetstone-planner`, installed apart from the
  review with `sh install.sh --plan`, so planning can run on another machine than
  reviews. Its extension, workflow and preset (`whetstone-settled-design`) scope a
  GitHub issue in a spec folder before it is built: `/speckit-whetstone-plan-scope #<issue>` (or `rescope <spec folder>
  #<issue>`). The run first asks whether the issue is worth a spec at all (the
  premise: six questions, each answered with its source, and your pick of `write the
  spec`, `no spec needed` or `not worth doing`). Then it runs Spec Kit's specify,
  grill, plan, critique and tasks, and a script checks each step's output before the
  next starts: the premise answers and a traced root cause in `spec.md`, no open
  clarification markers, and every mechanism in `plan.md` citing a `research.md`
  decision that names the existing tools looked at. It writes the spec folder only:
  nothing is committed, pushed or posted, and no step reaches GitHub. It runs in a
  repository, not a harness, and outside the review lockdown. It needs the community
  `grill` and `critique` extensions, which you vet and install yourself. See
  [its README](extensions/whetstone-plan/README.md). Ported from Analitiq's
  `planner` plugin, without its GitHub App, project-board and `codeworks` parts.
- **The preset applies project-wide.** Like any Spec Kit preset,
  `whetstone-settled-design` adds its sections to every `/speckit-specify` and
  `/speckit-plan` in the project where planning is installed, not only to planning
  runs. The review bundle does not install it.
- **`install.sh --plan`** installs the `whetstone-planner` bundle in the repository it
  runs in: it needs `git`, `python3` and Spec Kit (not `uv` or the sandbox), refuses
  a harness and `--base-ref`, and registers a preset catalog, `catalog/presets.json`,
  with Spec Kit's own preset catalog back unless `--no-defaults` is given.
  `tools/build.py` builds presets and every bundle directory (`bundle/`,
  `bundle-plan/`).
- **Tests.** `tests/plan/` covers the planning checks, the skill's text and the
  workflow, end to end against the real Spec Kit CLI with a stand-in `claude`.

## 0.8.1

- **The claim check reuses its work across runs.** Its cache was meant to spare a
  later run the hunks it already read and the CORRECT verdicts whose cited files are
  unchanged. But `setup` moved the cache into `.review/previous/` with the rest of
  the earlier run, so every run since 0.4.0 started with an empty one and `reused`
  was always 0. The cache now stays at the top of `.review/` between runs of one
  branch, and moves with that branch's history to `.review/archive/<branch>/` and
  back, so a verdict is reused only on the branch it was given on. Caches already
  moved into `previous/` are not brought back.
- **`install.sh` keeps a working catalog when the new one is refused.** Replacing a
  catalog means removing the old one first (same name), so a URL Spec Kit refused
  left the install with no catalog. `--catalog` must now be an `https://` URL, checked
  before anything is touched, and when Spec Kit still refuses a catalog the one it
  replaced is put back before the script stops.

## 0.8.0

- **Agents can run a review.** A new skill, `speckit-whetstone-core-review`, tells a
  coding agent how to run Whetstone on a branch and report the result. It checks the
  branch out in the harness and the install's integrity, then exports the lockdown
  and a fresh `TMPDIR` and runs the workflow. It reports from `.review/report.json`,
  treating its text as data. It never answers the gate: when a run pauses there, it
  leaves the run id and `TMPDIR` to the person. The README's new section [Reviews
  started by an agent](README.md#reviews-started-by-an-agent) describes it.
- **`lockdown.py flags`** prints the required `SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS`.
  An agent's shell refuses the README's line, JSON in a heredoc.
- **`install.sh` points agents at the skill in a harness:** a section in the
  harness's `AGENTS.md`, and `@AGENTS.md` in its `CLAUDE.md`. A repository's own files
  are never touched.
- **The internal skills say so.** The descriptions of the canary, claim-check reader
  and judge, and shim-check skills now start "Internal step of a Whetstone run; do
  not run it directly". Spec Kit lists every extension command as a skill a person
  or an agent can run, and gives an extension no way to hide one.

## 0.7.1

- **`install.sh` upgrades.** Run again over an older Whetstone, it failed: adding a
  catalog that was already registered stopped it, and `bundle install` refuses a
  bundle that is installed. It now points each catalog it registers at `--catalog`,
  replacing one of the same name whose URL differs and leaving one that matches, and
  runs `specify bundle update` when another version is installed, failing if the
  catalog does not give the version asked for. An install that was there before
  keeps its `base_ref`; `--base-ref` still overrides it. The README says how to
  upgrade. Nothing else changed.

## 0.7.0

- **Readers and judges can write their drafts.** Each one drafts its answer in a file
  under `TMPDIR` and runs a self-check on it. Under the lockdown it had no reliable
  way to make that file: the Write tool needed a permission no one could grant, and
  the shell refuses a heredoc holding JSON (a brace next to a quote). Agents that hit
  both left their files unread or their claim unjudged. The lockdown now requires one
  allow rule, `Edit(//tmp/whet.*/**)`, and a `TMPDIR` made with `mktemp -d
  /tmp/whet.XXXXXX`; the prompts tell agents to draft with the Write tool. Claude
  Code checks the rule at a path's real location, so a link planted in `TMPDIR`
  cannot lead a write elsewhere. **Update the flags you export** from the README: a
  run refuses the old ones and says what is missing.

## 0.6.1

- **The claim check runs 16 judges and 8 readers at a time,** up from 4 each. A
  change with hundreds of claims spent most of its time waiting for a judge slot.
  The numbers are the `max_concurrency` of the claim check's two fan-outs; the
  claim-check README says where to change them and what a rate limit does to a run.

## 0.6.0

- **The repository's conventions reach the review.** The agents run with `CLAUDE.md`
  excluded, so the branch under review cannot instruct its own reviewers; until now
  that also kept the repository's rules from them. `setup` now copies every
  `CLAUDE.md` in the tree and the Markdown files under `.claude/rules/`, as they are
  on the base commit, to `.review/current/conventions/` (listed in
  `conventions.txt`, recorded in `report.json`), following links inside the tree and
  skipping a link that leaves it. The reviewer reads them as the repository's rules
  and checks the change against them; triage evidence includes them. Nothing to
  configure, in either layout. New `repo.py` functions `conventions`, `tree_entries`
  and `blob`.
- **`install.sh`.** One command installs Whetstone: `sh install.sh` in a repository,
  `sh install.sh --harness <repository>` for a harness around a clone. It registers
  the catalogs (Whetstone's and Spec Kit's own), installs the pinned bundle version,
  adds the `.gitignore` lines, deletes compiled Python under the install, pins `uv`
  in `.prototools` when it comes from proto, sets `base_ref` from `origin/HEAD`
  (`--base-ref` overrides), and in a harness makes the commit and the clone. It is
  safe to run again and commits nothing in a repository of yours. The README's
  install section is built around it; the commands it runs stay listed under "By
  hand".

## 0.5.0

- **Review from a harness.** Whetstone can run from a small repository of your own,
  with the repository under review cloned into it as `repo/`: for repositories you may
  not add files to. Nothing of Whetstone enters that repository, not even an object in
  its `.git`; its branches cannot reach Whetstone's own files. `setup` checks that
  `repo/` is a plain local clone (no link, no worktree), records its branch and `HEAD`,
  and the guard before every agent step checks both again. Agents read the clone under
  `repo/` and report paths relative to it; the core maps a `repo/`-prefixed path back.
  The canary also tries to write `repo/` and `repo/.git`. The in-repository layout is
  unchanged. New core script `repo.py`.
- **The change is recorded once.** `setup` builds the tree of the change in a
  temporary index and a throwaway object store under `.review/` (the repository's
  `.git` gains no object), and writes its diff to `.review/current/diff.patch`. The
  review agents review that diff; their answer must name the recorded `HEAD` and list
  every file of the change (`files_reviewed`, new in `findings.schema.json`), or it is
  refused. The claim check verifies the tree it builds is the one `setup` recorded.
- **Per-branch history.** `.review/previous/` holds only runs of the branch under
  review; other branches' runs wait under `.review/archive/<branch>/`. The report
  records `root`, `branch`, `head` and `tree`.
- **Compiled Python refused.** Python runs a `.pyc` in `__pycache__` in place of the
  script next to it, even under `-I`. Whetstone's own steps pass `-X pycache_prefix`,
  the lockdown requires `PYTHONPYCACHEPREFIX` (outside the working directory and
  `TMPDIR`), and the integrity check refuses compiled Python under `.claude/` and
  `.specify/`, tracked or not.
- **A change that touches `.claude/` or `.specify/` is refused** in the in-repository
  layout, unless run with `--input allow_protected=true`: those directories hold what
  Whetstone runs, and a branch could otherwise commit a replacement.
- **`sandbox.autoAllowBashIfSandboxed: true` is required.** Claude Code 2.1.329
  stopped allowing sandboxed commands by default; without the setting every command
  of a `claude -p` agent is refused, which the canary reports. `permissions.allow`
  must be empty.
- Triage's evidence gatherer reads the repository under review through pinned git.

## 0.4.0

- **Whetstone now only reads.** It no longer fixes findings, runs the repository's
  checks or commits: the `whetstone-apply` extension and workflow, `check-apply`, the
  claim check's fix step and the fix loop are gone. A run reviews the change from the
  merge-base with `base_ref` to the working tree (uncommitted changes included) and
  writes `.review/report.json` for the person, or the separate agent, who fixes it.
  Two adversarial reviews of the earlier design showed that an agent allowed to edit
  the repository could reach the files the loop trusted; a reviewer that can only read
  removes that whole class.
- New module `whetstone-claim-check` (extension; workflows `whetstone-claim-check`,
  `whetstone-claim-read`, `whetstone-claim-judge`), adapted from the reviewer plugin's
  claim check in analitiq-ai/claude-plugins-internal. Readers quote every claim the
  change's text makes (categories K1-K9); a judge per K1 claim (what the repo's own
  code does) or K9 claim (what a test checks) tries to break it, citing `path:line`
  evidence checked against the exact tree. Each reader and judge runs as its own
  workflow with `continue_on_error`: one that fails, answers badly or is cut off leaves
  its files `unread` or its claim `unjudged`, never counted as correct. Readers and
  judges run on Sonnet by default (`claim_model`). New contract `claim-check.json`
  (`claim-check.schema.json`, `whetstone.claim-check/1`).
- A gate shows every WRONG claim (with failing case and evidence), unread file and
  unjudged claim before the run ends; agent-written text is cleaned of control, format
  and separator characters and capped. The ledger records `claims_wrong`,
  `claim_notes`, `unread`, `unjudged`, `follow_ups`, `dismissed`, `warnings` and the
  gate's answer.
- Agents answer on standard output. Whetstone reads each answer from Spec Kit's run
  state (`runstate.py`), finding the step by the command or prompt Spec Kit recorded;
  `.review-inbox/` is gone.
- Lockdown (`lockdown.py`), checked by `setup` and by a guard before every agent step:
  - `SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS` must carry `--settings` with the sandbox
    on, `allowUnsandboxedCommands` off, `failIfUnavailable` on, hooks off,
    `claudeMdExcludes` for `CLAUDE.md`, and `permissions.deny` `Edit(./**)`, plus
    `--strict-mcp-config` and `--output-format json`; no skip-permissions flags,
    `bypassPermissions` or `auto`; `SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE` unset.
  - `TMPDIR` must be set, short, and empty at `setup`: one per run.
  - `.claude/` and `.specify/` must equal `HEAD`.
  - The canary tries to write the repository itself as well as `.git`, `.review`,
    `.specify`, `.claude` and `~/.claude`; the paths come from the nonce, never from
    the agent's answer.
  - Whetstone's own steps run `python3 -I` and `uv run --isolated --no-config
    --no-project`; its git calls ignore user and system configuration and run no hooks
    or file system monitor; the claim check's temporary index lives under `.review/`.
  - Every step that touches `.review/` checks it belongs to the run that set it up.
- `whetstone-apply-config.yml` and its `checks` are no longer read. `.review-inbox/`
  and `bwrap` are no longer required; `.specify/workflows/runs/` must be ignored.

## 0.3.0

- Renamed from prloop to Whetstone:
  - ids `prloop-*` become `whetstone-*`;
  - the main workflow `pr-review-loop` becomes `whetstone`;
  - schema versions `prloop.*/1` become `whetstone.*/1`;
  - `prloop.py` becomes `whetstone.py`.
- The scope module is renamed to shim check: extension and workflow
  `whetstone-shim-check`, file `shim-check.json`, schema version
  `whetstone.shim-check/1`, loop input `shim_check`.
- Repository settings move out of the extensions into files the repository owns:
  `whetstone-core-config.yml` (`base_ref`, previously fixed to `origin/main`),
  `whetstone-triage-config.yml` (previously `triage-config.yml`, now with
  `ci_run_prefixes`), and `whetstone-apply-config.yml` (previously `checks.yml`).
  Spec Kit creates them from templates on install and never overwrites them.
- MIT licensed (`LICENSE`).
- Checks are verified: after the apply agent, the `checks` step runs every configured
  command itself and fails the round if one fails.
- A run refuses to start on a dirty working tree, an un-ignored `.review/`, or triage
  without `TYPESAFE_API_KEY`. An earlier run moves to `.review/previous/`, and the base
  is recomputed every run.
- Triage reads only files tracked by git, and runs through `uv`.
- Commits run the repository's hooks (no `--no-verify`).
- Paths are read with `git -z`; ledger entries are recorded once even when a step is retried.
- The bundle declares the Claude integration and the tools it needs.
- The build adds sha256 digests and release history to the catalogs, publishes a bundle
  catalog, and puts `LICENSE` in every extension zip.
- `decisions.json` `tests` may be empty, for repositories with no checks.

## 0.2.1

- `check-apply` checks the whole working tree:
  - no existing file outside the PR may change;
  - every change must be claimed by a fix.
- A class fix that leaves an in-PR occurrence untouched is a warning, not a failure.
- Follow-ups are recorded only for findings that were fixed or deferred.

## 0.2.0

- First modular version: review, triage, scope and apply modules with JSON
  Schema contracts.

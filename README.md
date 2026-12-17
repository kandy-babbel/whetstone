# Whetstone

Whetstone sharpens a change before people review it. It is a Spec Kit bundle that
reads a repository and reports:
- the review findings of pr-review-toolkit, graded against the intent of the
  change's spec when it has one;
- which of them are bikeshedding, decided by a decision model;
- for each remaining finding, whether the fix should be a patch or a class fix, and
  where else the defect occurs;
- which claims the change's comments, docs and test names make about the code, and
  which of those claims are wrong.

A review **changes nothing**: it never edits the repository, runs its tests or
commits. The report in `.review/report.json` is for the person, or the separate agent,
who fixes the change; run Whetstone again on the result. That split is what makes the
lockdown below hold: the agents that judge a change may only read it.

Whetstone can also sharpen a change before it is written. **Planning** scopes a GitHub
or Linear issue's intent with you. It first asks whether the issue is worth a spec at all. Then an
agent drafts the intent, you write it, grill settles its open questions, a critique raises
its edge cases, and an agent names the decisions no ADR makes yet. A check stands between
each step and the next ([Scope an issue before it is built](#scope-an-issue-before-it-is-built)).
Agents draft and raise questions; you write the intent and sign it. Planning's agents run
outside the review lockdown. It is a separate bundle with its own install, so it can run
on another machine than the review.

From the release after 0.11.1 on, the same bundle **builds** what you planned, one story at a time
([Build a story](#build-a-story)). A builder agent writes the code in a clone of its own,
outside your project. Whetstone checks what it changed and commits it there. You review
the branch and push it: Whetstone never does.

Whetstone works with two kinds of repository
([Specs: intent and design](#specs-intent-and-design) says what each means for the
specs):
- **Mode 1, an organisation repository you may not commit specs to.** Whetstone and
  the specs live in a **harness**: a small repository of your own, with the repository
  under review cloned into it as `repo/`. Nothing of Whetstone enters that repository,
  not even an object in its `.git` ([Review from a harness](#review-from-a-harness)).
- **Mode 2, a repository you may change.** Whetstone and the specs are committed in it
  ([Install](#install)).

The design behind the spec tiers, FREEZE and the gates is
[docs/design/specs-and-gating.md](docs/design/specs-and-gating.md). Part of it is not
built yet: the hand-back check, the round verdicts, the build loop and the autonomous
replan ([#9](https://github.com/kandy-babbel/whetstone/issues/9)). Until then you start
each build and each review yourself, and fix what a review finds in a session of your own.

## The name

A whetstone is a stone for sharpening blades. The word comes from Old English
*hwetstān*: *hwettan*, "to sharpen" (as in "whet your appetite"), plus *stān*,
"stone". It has nothing to do with "wet". Some whetstones are soaked or oiled
before use, which is why "wetstone" is a common misspelling.

A whetstone does not make the blade. It takes off burrs and dull spots, pass by
pass, until the edge is ready. A Whetstone review does not write the change either, nor
fix it. It shows where the edge is still dull.

## How it works

One run, on the change from the merge-base with `base_ref` to the working tree
(committed and uncommitted changes, new files included):

1. **setup**: checks the lockdown (next sections), that `.claude/` and `.specify/`
   are exactly what `HEAD` records, and where the repository is; records its branch,
   `HEAD`, the base commit, the tree of the change, its diff
   (`.review/current/diff.patch`) and its files (`pr-files.txt`); copies the
   repository's conventions, every `CLAUDE.md` and the files under `.claude/rules/`
   as they are on the base commit, to `.review/current/conventions/`; binds the
   change to its feature's spec, checks the spec's `FREEZE`, and copies the intent,
   the design and the pinned ADRs to `.review/current/spec/`
   ([What the review grades against](#what-the-review-grades-against)).
2. **review**: pr-review-toolkit's agents review that diff against the repository's
   conventions and the bound spec.
3. **triage** (switchable): a decision model dismisses bikeshedding findings. A
   departure from the bound intent is never dismissed.
4. **shim check** (switchable): for each remaining Critical or Important finding, an
   agent names the defect class, finds its other occurrences, and decides between a
   local fix, a class fix, or a smaller fix than suggested. Occurrences outside the
   change's files become follow-ups.
5. **claim check** (switchable): readers quote every claim the change's text makes;
   a judge per claim about the repo's own code (K1) or about what a test checks (K9)
   tries to break it, citing `path:line` evidence that is checked against the tree.
6. **report**: `.review/report.json`. If a claim is WRONG, a file could not be read or
   a claim could not be judged, a gate shows them to you before the run ends.

Nothing is pushed or posted. Every agent answers on its standard output; Spec Kit
keeps the answer in the run state, and Whetstone's own steps take it from there.

## Specs: intent and design

A feature is `<issue>-<short-name>`, `<issue>` a GitHub issue's number (`123`) or a
Linear issue's identifier in lower case (`abc-123`). Its specs have two tiers, under
`specs/` (the repository's in Mode 2, the harness's in Mode 1):

| Tier | Folder and files | Who writes it |
|---|---|---|
| Intent | `specs/intent/<feature>/`: `spec.md` (acceptance scenarios and success criteria, each with an id, and non-goals), `idea.md` (the issue's text), `criticise.md` (the edge cases it must hold under), `FREEZE` | You. Whetstone's own step copies the issue to `idea.md`. Agents read the intent and never write it |
| Design | `specs/design/<feature>/`: `requirements.md`, `research.md` (with a defect's root cause), `plan.md`, `tasks.md`, `critiques/` | The planner. Each requirement cites the scenario, criterion or ADR it serves |

The ADRs of the repository the work is on belong to the intent too. The planner's
config, `.specify/extensions/whetstone-plan/whetstone-plan-config.yml`, lists their
folders, relative to that repository's root (`adr_folders`, `docs/adr` by default;
there can be several). A new ADR goes into that repository through its own pull
requests, in both modes; Whetstone writes none.

No planning, review or builder agent writes the intent tier, the ADR folders or a `FREEZE`.
The planner's install puts deny rules for the intent tier and the ADR folders in
your own `.claude/settings.local.json`, so they hold in your own Claude Code sessions
([What Whetstone requires of your own settings](#what-whetstone-requires-of-your-own-settings));
planning agents get the same rules in their flags, plus one that denies `freeze.py
sign`, and a review's agents write nothing outside their own `TMPDIR`. Your own session signs a `FREEZE`
only when the message you typed to start the turn asks for it, and Claude Code asks
you first. When an agent finds something only the intent can settle, it says so, and
you change the intent.

**FREEZE** is your sign-off on the intent. From the project root:

```
python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign <feature>
python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py check <feature> [--at <commit>]
```

Stage the intent first (`git add specs/intent/<feature>`): `sign` signs what is staged,
as git stores it, so your git's line-end and filter settings cannot make a commit of it
differ from what you signed. `sign` writes `specs/intent/<feature>/FREEZE`. It records
the sha256 of every file staged in the intent folder; the ADR folders, the commit of
the code repository they were read at (its `HEAD`; `repo/`'s in a harness), and the
sha256 of every file in them at that commit; and who signed, and when. So it pins all the ADRs in those folders, at that
commit: an ADR merged later for another feature breaks no sign-off, and joins a
feature's intent at its next sign-off. `sign` refuses ADR changes `HEAD` does not hold
and an ADR folder `HEAD` lacks: land new ADRs first, and list only folders that exist
(`adr_folders: []` lists none). Signing again is how you approve a changed intent.
`check` recomputes the record and names every file added, changed or removed. In Mode
2 CI can run it; every review and every build checks it.

| | Mode 1: a repository you may not commit specs to | Mode 2: a repository you may change |
|---|---|---|
| Where the specs live | `specs/` in the harness | `specs/` in the repository |
| Where the ADRs live | The listed folders in `repo/`, never the harness's | The listed folders in the repository |
| Who approves the intent | You alone: you sign `FREEZE` and commit it in the harness | You sign; a spec pull request, with `CODEOWNERS` on `specs/intent/**` if you set one, makes it a reviewed merge |
| Where a review reads the spec | The harness at `spec_ref` (`spec_source: harness`) | The merge-base with `base_ref` (`spec_source: repo`) |

### What the review grades against

A review grades the change against its feature's spec, when there is one. Whetstone
takes the issue from the branch name: `123-fix-login` or `feature/123-fix-login` is
issue 123, and `feature/ABC-123-fix-login`, in either case, is ABC-123 in Linear.
`--input spec=<issue>` names another issue; `--input spec=none` grades against no spec.

The spec is read from a commit, never from a working tree (the table above), so a
spec counts once it is merged (Mode 2) or committed at `spec_ref` in the harness
(Mode 1). A Mode 2 repository reviewed from a harness sets `spec_source: repo`. The
ADRs always come from the repository under review, at the commit `FREEZE` pins.

`setup` checks `FREEZE`: its hash, every intent file, and every ADR at the pinned
commit. Then it copies the intent, the design and those ADRs to
`.review/current/spec/`; the reviewer reads them there and nowhere else. The intent and
the ADRs are the authority: a change that breaks an acceptance scenario, a success
criterion, a non-goal or a pinned ADR is a `goal-alignment` finding, and triage never
dismisses one. The design sets the scope (work no task covers is a `scope` finding)
and never overrides the intent. `report.json` records the binding under `spec`.

The run refuses to start when `FREEZE` is missing or does not match, when the
repository lacks the commit it pins (fetch it), when the spec is not yet approved, or
in a repository, when the change edits any intent alongside other files. A change
that touches only `specs/` and adds or edits its feature's intent is reviewed with no
spec bound (`spec-change`). `require_spec: true` refuses a change no spec
is bound to. A feature whose `spec.md` starts `# No spec needed` is bound, and nothing
is checked against it. Each refusal names the next step; the
[core README](extensions/whetstone-core/README.md#the-spec-scriptsspecpy) lists every
refusal and warning.

## What leaves your machine

- **Claude:** the review, shim-check, reader and judge agents run in Claude
  Code and read the repository as Claude Code does. Their flags deny every web host
  and Claude Code's web search, and the reviewer runs no `gh`.
- **The tool gate (always on):** every tool call a review, planning or builder agent makes
  goes to the Decision API at api.typesafe.ai, with the agent's permission: the tool
  and its full input, so the contents of a file it writes and every command it runs.
  Never the agent's prompt or a tool's result. Where the planner is installed, the
  tool calls your own sessions make in the install root go there too, all but those
  that only read, with your sessions' rules and the ask and deny rules the install
  wrote to your `.claude/settings.local.json`; a message of yours goes only with a
  `freeze.py sign`, the one you typed to start that turn. Every run needs
  `TYPESAFE_API_KEY`
  ([The tool gate](#the-tool-gate)).
- **Triage (on by default):** for each Critical or Important finding, an evidence file
  goes to the decision step's Jev backend at api.typesafe.ai. The file holds the finding,
  the code around it, the repository's conventions `setup` recorded, and the rule,
  config and CI files named in `whetstone-triage-config.yml`, as they are on the base
  commit. Only files tracked by git are included. Run with `--input triage=false`
  to keep the evidence files from going to api.typesafe.ai; the gate's tool calls
  still go there.
- **Planning:** the skill reads the issue with your own `gh`, or a Linear issue from
  api.linear.app with your own `LINEAR_API_KEY`; the planning agents run in Claude
  Code and read the issue and the repository. No step of the planning
  workflow reaches GitHub or Linear. The agents' flags deny `WebFetch` and `WebSearch`.
- **Building:** the builder and the root-cause agent run in Claude Code and read the
  clone and the spec. The code the builder writes and every command it runs go to
  api.typesafe.ai through the gate. It may install the dependencies the repository
  declares or the design names, which reaches their package registries, and the code it runs
  (tests, install scripts) can reach any host. In a partial clone (`git clone --filter`), the
  files a build reads are fetched from its remotes first. Nothing is pushed or posted.
- **No sandbox.** No agent of the review, the planner or the builder runs in one: the tool
  gate judges every command they run, and a command it lets through can reach the
  network. Keeping secrets off the network is the job of the CI or machine that runs
  Whetstone.

## Components

| Component | Kind | README |
|---|---|---|
| `whetstone-core` | extension | [contracts, the checker, the lockdown rules, the spec binding](extensions/whetstone-core/README.md) |
| `whetstone-review` | extension + workflow | [review step](extensions/whetstone-review/README.md) |
| `whetstone-triage` | extension + workflow | [bikeshedding triage](extensions/whetstone-triage/README.md) |
| `whetstone-shim-check` | extension + workflow | [patch or class fix](extensions/whetstone-shim-check/README.md) |
| `whetstone-claim-check` | extension + workflows | [claims checked against the code](extensions/whetstone-claim-check/README.md); `whetstone-claim-read` and `whetstone-claim-judge` run one reader or judge each |
| `whetstone-planner` | bundle: extensions + workflows + preset, installed apart ([bundle README](bundle-plan/README.md)) | [scope an issue's intent and plan its design](extensions/whetstone-plan/README.md) |
| `whetstone-build` | extension, in `whetstone-planner` from the release after 0.11.1 on | [build one story in a clone of its own](extensions/whetstone-build/README.md) |
| `whetstone-settled-design` | preset, in `whetstone-planner` | the intent and requirements templates, and the spec and plan sections the planner's checks read ([its README](extensions/whetstone-plan/README.md#the-settled-design-preset)) |
| `whetstone` | workflow | composes the modules ([bundle README](bundle/README.md)) |
| `decision` 0.9.0 | workflow step | community step, [markuswondrak/spec-kit-decision-step](https://github.com/markuswondrak/spec-kit-decision-step) |

The modules exchange JSON files under `.review/current/`. Each file has a JSON
Schema in `whetstone-core`. Each module workflow also runs on its own, or from
another workflow through a `workflow` step.

## Install

**Requirements.**

- **Linux** or macOS.
- Spec Kit 1.3.3 or later (`uv tool install specify-cli --from
  git+https://github.com/github/spec-kit.git`); Claude Code 2.1.329 or later with the
  `pr-review-toolkit` plugin enabled.
- `git`, `python3` and `uv`.
- `TYPESAFE_API_KEY`, for the tool gate and triage (see [What leaves your machine](#what-leaves-your-machine)).

**One command.** [`install.sh`](install.sh) does the whole install. Download it and
read it first: it runs Spec Kit, git, python3 and the shell, nothing else, and it is
safe to run again.

```bash
curl -fsSLO https://raw.githubusercontent.com/kandy-babbel/whetstone/main/install.sh
```

*In a repository you may add files to*, from its root:

```bash
sh install.sh
git add -A && git commit -m "Install Whetstone"       # on the branch other branches start from
```

*For a repository you may not add files to*, such as a company repository, in a
harness of your own (see [Review from a harness](#review-from-a-harness)):

```bash
sh install.sh --harness git@github.com:org/app.git    # makes ./whetstone-app, commits the install, clones the repository into repo/
cd whetstone-app
```

The script registers the catalogs (Whetstone's and Spec Kit's own, so the official
extensions stay installable), installs the pinned bundle version, ignores the working
files, deletes compiled Python under the install, pins `uv` in `.prototools` when
`uv` comes from proto, and sets `base_ref` to the branch `origin/HEAD` names
(`--base-ref` overrides it). It sets `spec_source: repo` in the core config, or in a
harness `spec_source: harness` and `spec_ref` (the harness's current branch); a value
already there is kept. It adds an ask rule for `specify workflow resume` to your own
`.claude/settings.local.json` at the install root, which it adds to `.gitignore`
([What Whetstone requires of your own settings](#what-whetstone-requires-of-your-own-settings));
a settings file that is not a JSON object stops the install before anything changes.
In a harness it also points `AGENTS.md` at the review skill
([Reviews started by an agent](#reviews-started-by-an-agent)). It commits nothing in a
repository of yours. Then [lock down the agents](#lock-down-claude-code) and run.

**Upgrading.** Download the new `install.sh` and run it the way you first did, in
the same place (in a harness, `sh install.sh --harness <repository>` from the
directory that holds the harness). It points the catalogs it registered at the new
ones, replacing a catalog of the same name whose URL differs, and updates the bundle
in place with `specify bundle update`. Your config files and the `base_ref` in
them are kept; `--base-ref` still overrides it. Then read the
[changelog](CHANGELOG.md) for what you must change yourself, such as flags to export
again or spec folders to move. By hand, remove and re-add the catalogs, then run
`specify bundle update whetstone`: `bundle install` refuses a bundle that is already
installed.

**What the install is.** Spec Kit installs from the catalogs without asking,
including the `decision` step's Python code; adding them is a trust decision. The
step catalog pins `decision` 0.9.0 by its hashes. The install creates files you own
and may edit; the two config files explain their settings in comments:

| File | Sets |
|---|---|
| `.specify/extensions/whetstone-core/whetstone-core-config.yml` | `base_ref`, the branch PRs merge into; `spec_source` and `spec_ref`, where a review reads the spec, and `require_spec` ([What the review grades against](#what-the-review-grades-against)) |
| `.specify/extensions/whetstone-triage/whetstone-triage-config.yml` | what the triage evidence contains |
| `.claude/settings.local.json` | yours, and not committed: the ask and deny rules Whetstone adds and, with the planner, the tool gate's hook |

**Why it is committed.** A run refuses to start unless `.claude/` and `.specify/`
are exactly what `HEAD` records: they hold the skills, workflows and scripts the
agents and Whetstone's own steps run from, so a stray file there, tracked or not,
stops the run. The exceptions are Spec Kit's run state and caches, and
`.claude/settings.local.json`, which the planner's install writes and the agents do
not read. It also refuses a change under review that touches those directories
(`--input allow_protected=true` overrides that, for when you change Whetstone's own
files on purpose). Your own uncommitted changes elsewhere are fine; they are the
change under review. Whetstone also refuses compiled Python under `.specify/` and
`.claude/`, tracked or not: Python would run it in place of the script next to it.
With `PYTHONPYCACHEPREFIX` exported (next section) none is created.

<details>
<summary><b>By hand</b>, what the script does</summary>

```bash
specify init --here --integration claude --script sh      # if not a Spec Kit project yet
C=https://raw.githubusercontent.com/kandy-babbel/whetstone/main/catalog
specify bundle catalog add $C/bundles.json --id whetstone
specify extension catalog add $C/extensions.json --name whetstone --install-allowed --priority 1
specify workflow catalog add $C/workflows.json --name whetstone
specify workflow step catalog add $C/steps.json --name whetstone
G=https://raw.githubusercontent.com/github/spec-kit/main                 # Spec Kit's own catalogs back:
specify extension catalog add $G/extensions/catalog.json --name default --install-allowed --priority 2
specify workflow catalog add $G/workflows/catalog.json --name default    # a project catalog hides them
specify workflow step catalog add $G/workflows/step-catalog.json --name default
specify bundle install whetstone --version 0.11.1
```

Then add to `.gitignore` (and `repo/` in a harness):

```gitignore
.review/
.specify/workflows/runs/
.specify/**/.cache/
.specify/.*.lock
__pycache__/
.claude/settings.local.json
```

Delete any `__pycache__` directory under `.specify/` (installing the `decision` step
compiles its Python), set `base_ref` and `spec_source` (and in a harness `spec_ref`)
in the core config, add `Bash(specify workflow resume *)` to `permissions.ask` in
your own `.claude/settings.local.json`, pin `uv` in `.prototools` if it comes from
proto, and commit.
The community catalogs are discovery-only by default; `catalog add` would make them
install-allowed, so add them to `.specify/*-catalogs.yml` by hand with
`install_allowed: false` if you want them.

</details>

## Review from a harness

For a repository you may not add files to, such as a company repository, Whetstone
runs from a **harness** (Mode 1): a small git repository of your own that holds the
install and the specs, with the repository under review cloned into it as `repo/`. The
company repository never sees Whetstone: no file in its working tree, nothing in its
`.git`, no change to its `.gitignore`. Its branches cannot change Whetstone's own
files either, because those are not in that repository.

`sh install.sh --harness <repository> [dir]` makes one: the directory (default
`whetstone-<name>`), the install, `repo/` ignored, one commit, and a plain local
clone at `repo/` (never a worktree). A harness serves one repository; the planner
can share it ([Scope an issue before it is built](#scope-an-issue-before-it-is-built)).

To review a branch:

```bash
git -C repo fetch && git -C repo checkout -B feature origin/feature
# then run Whetstone from the harness, as bundle/README.md#run shows
```

`setup` prints the clone's branch and `HEAD`, and the report records them. Review
runs of one branch keep their history in `.review/previous/`; other branches' runs
wait under `.review/archive/<branch>/` and come back when that branch is reviewed
again, so one branch's dismissals never silence findings on another. The claim
check's cache (`.review/claim-cache.json`) moves with its branch the same way.

What Whetstone checks about `repo/`, before every agent step: it is a directory, not
a link; `repo/.git` is a directory of its own, not a worktree's file; git agrees it is
the repository's root; its `HEAD` is the one `setup` recorded. `setup` checks the
first three before it moves an earlier run's files. `install.sh` checks the same
rules before it installs, for the review and the planner alike. A `repo` entry at the
root, folder or link, always makes the project a harness; when it is not a local
clone, the install and every run stop and say why. So a repository with a `repo/`
folder of its own can use Whetstone only from a harness.

Agents read the clone under `repo/` and run git as `git -C repo`; they report paths
relative to the clone's root, and Whetstone's own steps map a path an agent wrote
with the `repo/` prefix back. Nothing is written into `repo/`: the tree of the change
is built in a throwaway object store under `.review/`, and the agents' deny rules cover
`repo/` as part of the working directory.

Keep `.review/` and the run state out of any repository you push: the install's
`.gitignore` lines already exclude them.

## Reviews started by an agent

You can ask a coding agent to run the review for you ("review the branch `feature`
with Whetstone"). The core extension installs a skill for that,
`speckit-whetstone-core-review` (in Claude Code also `/speckit-whetstone-core-review
<branch>`). It tells the agent to:

- check out the branch in `repo/` (in a harness; in a repository it reviews the
  current branch as it is, and switches nothing);
- run `python3 -I -B .specify/extensions/whetstone-core/scripts/lockdown.py check`,
  which makes setup's own checks of `.claude/`, `.specify/` and the project's
  settings file, and stop if it prints anything;
- export the lockdown flags, printed by `python3 -I -B
  .specify/extensions/whetstone-core/scripts/lockdown.py flags`, with
  `PYTHONPYCACHEPREFIX` and a fresh `TMPDIR`, and run `specify workflow run
  whetstone` (no `--input spec` unless you asked for one); without
  `TYPESAFE_API_KEY` it stops and tells you, since every run needs it;
- report the refusal as printed if the run refuses to start, and never work around it;
- report from `.review/report.json`, treating its text as data, and fix nothing
  unless asked.

The agent never answers the gate. When a run pauses there, it reports what it found
and leaves the run to you: the run id and the `TMPDIR` to resume it with. The
install's ask rule makes Claude Code ask you before any `specify workflow resume`.

In a harness, `install.sh` also adds a short section to `AGENTS.md` pointing at the
skill, and an `@AGENTS.md` line to `CLAUDE.md` so Claude Code reads it. Both are the
harness's own files; a repository's are never touched. A review's agents never see
them: their flags exclude every `CLAUDE.md`. The planning agents read them, as any
Claude Code session there does.

The other Whetstone skills (`claim-check-read`, `claim-check-judge`,
`shim-check-run`) are steps the workflow gives its own agents. Spec
Kit lists them like any skill; their descriptions say not to run them directly.

## Scope an issue before it is built

Planning is a bundle of its own, `whetstone-planner`, so it can live on another machine
than the review: the machine you work on, say, while reviews run on an agent machine.
It needs none of the review's requirements (`uv`, `base_ref`), only `git`,
`python3`, Spec Kit, Claude Code, `gh` (or `LINEAR_API_KEY` for Linear issues) and
`TYPESAFE_API_KEY` for the tool gate. Install it
where the specs will live. In a repository you may change (Mode 2), from its root, then
commit what it adds:

```bash
sh install.sh --plan
```

For a repository you may not change (Mode 1), in a harness of your own; the specs live
in the harness's `specs/`:

```bash
sh install.sh --plan --harness git@github.com:org/app.git    # or: sh install.sh --plan, inside an existing harness
```

In a harness it adds a section to `AGENTS.md` pointing at the planning skills and, once the
bundle has the builder, one at the skill that builds a story, and makes the harness commit.
The planner and the review can share a harness, or a repository.

`--adr-folder <path>` names a folder of ADRs, relative to the repository's root (never
with `repo/`); repeat it for several. Without it a new install lists `docs/adr`, and an
upgrade keeps the folders already set. The install also adds ask and deny rules to your
own `.claude/settings.local.json`
([What Whetstone requires of your own settings](#what-whetstone-requires-of-your-own-settings)).

### Intent mode

From your own Claude Code session, at the project root, on the branch you want the
intent on:

```
/speckit-whetstone-plan-scope #123
```

A Linear issue is given by its identifier, with no `#`:
`/speckit-whetstone-plan-scope ABC-123`.

It asks you first whether the issue is worth a spec (the premise). `not worth doing`
ends the run and names the issue's close for you to make. `no spec needed` writes
`idea.md` and a `spec.md` that says so, for you to sign. On `write the spec`, Whetstone
writes the issue to `specs/intent/123-<short-name>/idea.md`, and an agent drafts
`spec.md`: acceptance scenarios and success criteria, each with an id, and non-goals.
The draft stays in the run's own folder: you write `spec.md` from it yourself. Grill
asks you its questions, and you answer by editing `spec.md`. The critique's report goes
to `specs/design/123-<short-name>/critiques/`, and you fold what you accept into
`criticise.md` and `spec.md`. An agent then reads the ADR folders and names each
decision the intent needs that no ADR makes (skipped when no folder is listed). You
write those ADRs through the repository's own pull requests. The intent is checked
after every step you edit it in. A lane check after every agent step names anything
the agent changed outside its own output.

You give each verdict yourself: the premise pick, then `approve` or `reject` at the
spec, grill, critique and ADR gates. The skill passes it with `drive.py verdict <run
id> <gate> "<value>"`; Claude Code asks you before that command runs. A verdict
counts only at the gate the run is paused at, and only as one of that gate's options.
`drive.py resume` takes no input.

The run ends by naming the sign-off. You stage the intent and sign it: tell your
session `sign 123-<short-name>` (the tool gate lets it sign only when the message you
typed to start the turn asks for it, and Claude Code asks you first), or run it
yourself, with `!` in Claude Code or in a terminal:

```
git add specs/intent/123-<short-name>
python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign 123-<short-name>
```

Then commit the intent folder with its `FREEZE`: in a repository through a spec pull
request, in a harness in the harness. Nothing is committed, pushed or posted for you,
and nothing is signed without your word.

It needs two Spec Kit community extensions that you vet and install yourself, `grill`
and `critique`; the run stops at its first step until they are there. The
[whetstone-plan README](extensions/whetstone-plan/README.md) gives the steps, the
requirements, how to move a 0.9.0 spec folder, and what a run leaves behind.

### Design mode

Once the intent is signed and committed, plan its design from the same session:

```
/speckit-whetstone-plan-design 123-<short-name>
```

(`#123`, or `ABC-123` in Linear, works too.) The run starts only when `freeze.py check` passes. An agent writes
`requirements.md`, each requirement ending with `Serves:` and the acceptance scenarios,
success criteria or ADRs it serves. Spec Kit's plan then writes `research.md`, which
opens with the root cause of a defect, and `plan.md`, whose user stories are one pull
request each. Spec Kit's tasks writes `tasks.md`, every task labelled with its story.
Agents write only in `specs/design/123-<short-name>/`. You read each part at a gate
(`requirements`, `plan`, `tasks`) and give your verdict the same way; the session
changes a design file only when you ask it to.

After every agent step, a lane check allows only that step's files, and `design.py`
checks the trace: every requirement cites a scenario, criterion or pinned ADR that
exists, every story cites requirements, every task carries one story's label, and
every acceptance scenario is covered by a task. The settled-design and root-cause
checks run on the plan, and in a harness every path in the design must be relative to
the repository, without `repo/`. `FREEZE` is checked again at the end, against the
staged intent: leave the intent folder as you signed it during a run, since an edit
you have not staged is not checked. The run commits,
pushes, signs and posts nothing: you commit `specs/design/123-<short-name>/`. Design
mode needs neither grill nor critique.

Something only the intent can settle is yours: change the intent and sign it again.

### Planning agents run outside the lockdown

Planning agents write the critique's report and the design, so **they do not run under the lockdown
below**. `drive.py` gives them flags of its own. What holds: MCP servers, auto mode
and bypass mode are off, and no allow rule is set: the tool gate grants or denies
every call against the agent's permission ([The tool gate](#the-tool-gate)), which
lets it write only the feature's design folder and run only Spec Kit's scripts and
`ls`, `cat`, `mkdir` and `date`. Deny rules keep the file tools off `.git/`,
`.claude/`, the intent tier, the ADR folders, `repo/` in a harness, and Spec Kit's
and Whetstone's own files under `.specify/`, and deny `freeze.py sign` and any
command containing `../`; they win over the gate's allow and any allow rule the
project's settings add. After every agent step the lane check stops the run if the
step changed a file outside its lane. There is no sandbox, so a command the gate lets
through runs with your rights and can reach the network. The project's own
`.claude/settings.json` still loads: its allow rules grant a call when the gate's
hooks do not run, and its hooks run. Managed settings load too. The agents read the project's `CLAUDE.md`, which a
branch can edit. Your own session runs with your rights; the gate there judges each
call that may change something against your sessions' rules, and lets it sign only
when the message you typed asks for it
([What Whetstone requires of your own settings](#what-whetstone-requires-of-your-own-settings)).
Run planning where you work, and watch it.

## Build a story

Once the design is committed, have a story of it built. The builder comes with the
planner's install, from the release after 0.11.1: the install names it at the end when it is
there. Fetch first, since the branch starts at `origin/HEAD` as you last
fetched it, then from your own Claude Code session at the project root:

```
/speckit-whetstone-build-story 123-<short-name> US1
```

(`#123 US1`, or `ABC-123 US1` in Linear, works too.) The spec is read from a commit: in a
harness its `HEAD`, in a repository the base, so merge the pull request that carries the
specs first. `--base <ref>` names another base. The build starts only when FREEZE and the
design's trace check there.

1. Whetstone makes a clone outside your project, under `~/.local/state/whetstone/build/`,
   with one branch, `123-us1-<title>`, and no remote.
2. The **builder** agent writes the story's code and tests in it and runs them. It stops
   and asks when the spec is wrong or unclear.
3. Whetstone ends what the agent left running, then checks that it changed no git state, no
   spec, no ADR, and nothing of Whetstone's, Spec Kit's or Claude Code's. It reads the change
   with a git directory of its own, not the clone's.
4. A second, read-only agent rules whether the change acts at the root cause.
5. Whetstone commits the work in the clone, under your name.

A build ends as `built`, or as `blocked` (the builder did not finish: it has a question,
something is missing, or a check does not pass), `held` (the
root-cause agent did not rule that it acts at the cause) or `failed`. You then resume it,
take held work as it is, or change the spec and start again. A resume first puts back every
path the builder may not change. The report also lists what git ignores of the builder's work,
since the branch will not have it. Claude Code asks you before
each of these commands.

**Then review it, and push it yourself.** The report ends with the command that brings the
branch into your repository. Run it from the project's root, check the branch out, and
[review it](#reviews-started-by-an-agent). Run the tests too: the review runs none.

**What holds the builder.** It works in a clone that has no remote and shares nothing with
your repository. Its file tools write only there and in its scratch folder; deny rules keep
them off the specs, the ADR folders, `.git/` and the install's folders, and deny `git push`,
`git commit` and `gh`. The tool gate judges every call against its permission. It gets no
GitHub or Linear key from the environment, and loads no settings file of yours or of the
repository and no `CLAUDE.md`; it is told to read the conventions. The check afterwards compares what differs in the clone.

**What does not.** There is no sandbox. The builder runs the repository's tests and its
dependencies' install scripts, and that code runs with your rights: it can reach what you
can, your credentials and the network included. The gate judges the command, not what it
then does, and the check sees only the clone. Your git filters, Git LFS among them, do not run
in it; the report names a file committed without one. Build only a repository whose code you would
run yourself. The [whetstone-build README](extensions/whetstone-build/README.md) has every
limit, the report's fields and where a build lives.

## Lock down Claude Code

Whetstone's agents read code that someone else wrote, and that code may try to
talk to them. The lockdown makes sure that whatever an agent does, it can change
nothing Whetstone's own steps rely on: not the repository, not the scripts, not the
run state, not the report.

**Set this in the shell you run Whetstone from,** at the install root, once
pr-review-toolkit is installed:

```bash
export SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS="$(python3 -I -B .specify/extensions/whetstone-core/scripts/lockdown.py flags)"
export PYTHONPYCACHEPREFIX=$HOME/.cache/whetstone-pyc
export TYPESAFE_API_KEY=<your key>
```

`lockdown.py flags` prints the flags. They name pr-review-toolkit as your own
settings enable it (`pr-review-toolkit@<marketplace>`), which is why you export
what it prints rather than a fixed value. Spec Kit adds these flags to every
`claude -p` command it launches. Whetstone requires each of them:

| Flag or setting | Why |
|---|---|
| `--setting-sources project` | Claude Code reads one settings file of the three it takes sources for: the project's `.claude/settings.json`. Your `~/.claude/settings.json` and the project's `.claude/settings.local.json` are not read. The project's file stays because Claude Code loads the project's skills, Whetstone's own agents, only with it. Managed settings, which your organization may set, still load; Whetstone does not check them. |
| `permissions.deny: "Edit(./**)"` | The whole working directory, for the agent's file tools: `.git`, `.specify`, `.claude`, `.review` and the clone under `repo/` included. A deny rule wins over the gate's allow and over any allow rule the project's settings file adds. What a command an agent runs writes is the gate's to judge, and the tree check before every agent step stops the run if it changed the tree. |
| `permissions.deny: "Edit(~/**)"` | Your home directory, for the agent's file tools. |
| `permissions.deny: "WebFetch", "WebSearch"` | No web host for the agents' tools. |
| `disableAllHooks: false` and `hooks` | The tool gate's two hooks, `UserPromptSubmit` and `PreToolUse` ([The tool gate](#the-tool-gate)). The inline value wins over the project file's, so that file cannot switch the gate off; a failure or a hang of the gate blocks the call. The project file's own hooks run beside the gate: they are code you committed. |
| `enabledPlugins` | pr-review-toolkit, which the reviewer runs, and nothing else: your own settings, where you enabled it, are not read. |
| `disableAutoMode: "disable"` | Claude Code itself refuses auto mode for these agents, whatever a settings file sets as the default mode. |
| `permissions.disableBypassPermissionsMode: "disable"` | Claude Code itself refuses `bypassPermissions` the same way. |
| `claudeMdExcludes` | A `CLAUDE.md` in the repository is not loaded as instructions: the change under review could have edited it. The repository's conventions reach the agents another way, see [The repository's conventions](#the-repositorys-conventions). |
| `--strict-mcp-config` | A `.mcp.json` in the repository does not start a server. |
| `--output-format json` | The agent's answer comes back as structured output, with its error state. |
| `--permission-mode default`, and no allow rule | Required, exactly once. In default mode a `claude -p` agent is allowed nothing on its own: a call runs only when the gate answers `allow`, so an agent whose hooks do not run gets only what Claude Code allows without them (see [The tool gate](#the-tool-gate)). Auto mode is refused: in `claude -p` its limit of 3 blocks in a row or 20 in all does not stop the run, and it cannot judge whether an answer is genuine. `bypassPermissions` and `acceptEdits` are refused too. |
| `PYTHONPYCACHEPREFIX` | Python keeps compiled files there, outside the working directory and `TMPDIR`, and never reads a `.pyc` planted next to a script. Whetstone's own steps also pass `-X pycache_prefix`. |

The guard accepts no other flag and no other settings key: not `--add-dir`,
`--allowedTools`, `--mcp-config`, `--plugin-dir` or `--permission-prompt-tool`, and
not `permissions.allow`, `defaultMode`, `additionalDirectories`, `sandbox` or `env`. The hooks must be exactly the gate's, and `enabledPlugins` must enable
pr-review-toolkit alone. Extra deny rules are the one addition it accepts. A value it refuses gets a message that ends with the export
command to run.

Also required: **a fresh `TMPDIR` per run, made with `mktemp -d /tmp/whet.XXXXXX`**
(see [Run](bundle/README.md#run)). Agents can write their temporary directory, so
each run gets its own, and Whetstone's own steps read nothing from it. It must be a
directory `/tmp/whet.*`: the agents' permission names it as the one place they may
write their drafts.

**The variable affects only the agents Whetstone starts.** Claude Code itself does not
read it, so your own Claude Code sessions are unchanged by it. In the harness layout the
clone's `.claude/` and `CLAUDE.md` are not loaded at all: Claude Code reads them from
its working directory, which is the harness. Claude Code merges list settings, such as
allow rules, across the project's `.claude/settings.json` and the inline `--settings`.
So Whetstone relies only on what that file cannot lift, the deny rules, the two
disable keys and the gate's hooks, and refuses the key it knows would widen what the
agents reach
([What Whetstone requires of your own settings](#what-whetstone-requires-of-your-own-settings)).

### The tool gate

Before every tool call an agent makes, the gate (`gate.py`, the two hooks in the
flags) sends the call and the agent's written permission to a separate model, the
Decision API at api.typesafe.ai, which answers allowed or not allowed. The gate
denies without asking a write with a file tool outside the agent's own folder, and
every call of an agent it does not know or whose folder is not set. It grants an
allowed call and denies the rest. Nothing else grants an agent a call while its
hooks run: the flags set default mode and no allow rule. An agent whose hooks do not
run gets only what Claude Code allows without them: reads in the project, what the
project's settings file allows and what a skill it runs grants itself. The review
takes no answer from it. The gate keeps each agent's writes with Write, Edit,
MultiEdit and NotebookEdit to its own folder: its `TMPDIR`, the feature's design
folder, the builder's clone and scratch folder, or none for the draft and the ADR check.
The deny rules still win over its allow. A shell command the gate wrongly lets through
runs with your rights: the tree check sees what it changed in the tree, but not in
`.review/` or a run's state.

- **Always on.** No input switches it off. `setup` refuses to start without
  `TYPESAFE_API_KEY`, and on any error (no key, no answer, a malformed one) the gate
  denies the call.
- **Which agent.** The gate tells the agent by the start of the prompt Whetstone
  wrote: its skill or, for a prompt step and the builder's two agents, the line
  `Whetstone agent: <name>`. Any other start is unknown, and every call it makes is
  denied. pr-review-toolkit's subagents fall under the reviewer's permission.
- **What is sent.** The agent's name and permission, the tool and its full input
  (the contents of a file it writes, every command it runs), the subagent's type
  and the working directory. Never the agent's prompt, its own text or a tool's
  result: the prompt holds the diff and the issue, which an attacker can write.
- **Stopping.** An agent denied `gate_denials_in_a_row` calls in a row (3 by
  default) or `gate_denials_in_all` in all (20) is stopped; set either in
  `whetstone-core-config.yml` for the review, or `whetstone-plan-config.yml` for the
  planner and the builder. A stopped agent gives no answer, and Whetstone treats
  it as any agent that fails. The review's report lists under `denied_calls` every
  call an agent was refused; the planner's and the builder's, the calls the gate denied
  the agents of that `drive.py` or `build.py` call, or why it could not read its log
  (`gate_log`).
- **The log.** Every decision is kept in `$XDG_STATE_HOME/whetstone/gate/log.jsonl`
  (`~/.local/state` by default), readable by you alone. No agent's file tools can
  write it: the gate keeps their writes to the agent's own folder. Whether an agent
  may read it, like any file outside the project, is the gate's call.

The gate is a model reading a permission: it can be misled, and it judges each call
on its own. It is a second check on top of the deterministic layers, not one of
them. The planner's agents, the builder's and, where the planner is installed, your own
sessions are gated too ([Planning agents run outside the
lockdown](#planning-agents-run-outside-the-lockdown), [Build a story](#build-a-story)).

### The repository's conventions

A repository's `CLAUDE.md` and `.claude/rules/` state the rules its code follows,
and a review should check the change against them. They are also text an agent
would obey, and the branch under review can edit them. Whetstone separates the two:

- The agents are launched with `CLAUDE.md` excluded, so the branch's version of it
  never becomes the reviewers' instructions.
- `setup` reads every `CLAUDE.md` in the tree and the Markdown files under
  `.claude/rules/` **from the base commit**, the merge-base with `base_ref`, which is
  content already merged. It follows links inside the tree (a `CLAUDE.md` that links
  to `AGENTS.md`, a `.claude/rules` that links to another directory) and refuses a
  link that leaves the repository. The copies go to `.review/current/conventions/`,
  listed in `conventions.txt`; `report.json` records the list.
- The reviewer reads them as the repository's rules for its code and checks the
  change against them; a finding a rule requires is not bikeshedding, and triage sees
  the same files. A change to one of these files on the branch is in the diff and is
  reviewed like any other file.

Nothing to configure: this works in both layouts, for any repository that has such
files, and needs no copy of them in the harness.

**What Whetstone checks** (it refuses to run otherwise):
- `setup`, and a guard step before every agent step, check the variable: exactly the
  flags and the inline settings above, nothing more except extra deny rules; the
  project's settings file ([below](#what-whetstone-requires-of-your-own-settings));
  `SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE` unset; `TMPDIR` a directory `/tmp/whet.*`,
  not a link (empty at `setup`); `PYTHONPYCACHEPREFIX` set, outside the working
  directory and `TMPDIR`; `.claude/` and `.specify/` equal to `HEAD`, but for Spec
  Kit's run state and caches and your own `.claude/settings.local.json`, with no
  compiled Python; the repository under review where `setup` found it, with the same `HEAD`,
  and its working tree still giving the tree `setup` recorded.
- The review's answer must name the `HEAD` `setup` recorded and list every file of the
  change (`files_reviewed`); a review that looked at another tree, or at nothing, is
  refused.

**What Whetstone does itself:**
- Its own steps run Python isolated (`python3 -I`, `uv run --isolated --no-config
  --no-project`), so nothing in the repository or your home directory is imported.
- Its own `git` calls ignore your and the system's git configuration, replace refs and
  grafts, and run no hooks and no file system monitor. A repository's `core.hooksPath`
  or a planted config cannot run code. A `refs/replace` entry or a `.git/info/grafts`
  file in the reviewed clone cannot change the diff the agents review, or the base it
  starts from.
- The tree of the change is built in a temporary index and a throwaway object store
  under `.review/`, not in the repository's `.git` and not in `TMPDIR`. The diff the
  agents review comes from that tree, so no agent has to compute it.
- Agents answer on standard output. Whetstone reads each answer from the run state
  under `.specify/workflows/runs/`, which the agents' file tools may not write, and
  finds a step by what Spec Kit recorded from the workflow, never by what the agent
  wrote. An answer counts only from an agent the tool gate recorded, so one whose
  hooks did not run counts for nothing.
- Every agent-written text shown to you (the gate, the report) has control, format
  and separator characters removed and is capped in length, so it cannot imitate the
  gate or hide a line.
- A reader or judge that fails, answers badly or is cut off leaves its files **unread**
  or its claim **unjudged**. Both go to the gate; neither counts as correct.

## What Whetstone requires of your own settings

**What a review refuses.** The agents read one settings file, the project's
`.claude/settings.json` (`--setting-sources project`). `setup`, every guard step and
`lockdown.py check` read it. A missing file is fine; one that is not readable JSON
stops the run. The run also stops when it sets `permissions.additionalDirectories`,
which Claude Code merges into the agents' settings and which would give them
directories outside the working directory. The message names the file and the key;
remove the key there. Its allow rules are not refused: the gate's answer decides
every call while its hooks run, and the flags' deny rules outrank them. When the hooks
do not run, they are what an agent may do. Claude Code also merges managed settings,
which your organization may set; Whetstone does not check them.

**Your own settings do not reach the agents.** A model, environment variables or a
login helper (`apiKeyHelper`) set in `~/.claude/settings.json` do not apply to them.
A login through Claude Code's own credentials works.

**What `install.sh` adds** to `.claude/settings.local.json` at the install root, your
own file, which it adds to `.gitignore`: the rules hold in your own Claude Code
sessions, Whetstone's agents do not read it, and the project's shared
`.claude/settings.json` is left as it is. So each person runs the install in their
own clone: a teammate's clone, or a CI job, that never ran it has none of these rules
and no gate. It
creates the file if needed, adds only what is missing, says what it added, and keeps
everything else. An install before this one put its rules in `.claude/settings.json`;
it takes them out of there, so commit that file once.

| Rule | Added by | So that |
|---|---|---|
| ask `Bash(specify workflow resume *)` | both installs | Claude Code asks you before any direct `specify workflow resume`, so no agent answers a gate for you; `drive.py resume` is not asked, but refuses a run paused at a gate |
| ask `Bash(python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict *)` | `--plan` | Claude Code asks you before each planning verdict |
| ask `Bash(specify workflow run whetstone-plan*)` and `Bash(specify workflow run whetstone-design*)` | `--plan` | a planning run started directly, not through `drive.py`, waits for you |
| ask `Bash(python3 -I -B .specify/extensions/whetstone-build/scripts/build.py *)` | `--plan`, with the builder | Claude Code asks you before every build command: one starts an agent that runs the repository's code, or is your own decision (`accept`) |
| ask `Bash(python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign*)` | `--plan` | Claude Code asks you before your session signs `FREEZE`; the planning agents' own flags deny it |
| deny `Edit(./specs/intent/**)` | `--plan` | no session writes the intent tier |
| deny `Edit(./<folder>/**)` for each ADR folder (`Edit(./repo/<folder>/**)` in a harness) | `--plan` | no session writes the ADRs |
| deny `Edit(…)` for Spec Kit's and Whetstone's own files under `.specify/`, `.claude/` and `~/.claude/` | `--plan` | the Edit and Write tools stay off them |
| deny the gate's folder by its full path, after Claude Code's `//`: `Edit(//home/you/.local/state/whetstone/gate/**)`, or under `$XDG_STATE_HOME` | `--plan` | the Edit and Write tools stay off the gate's copy, its log and its session records |

With `--plan` it also adds `.whetstone/` to `.gitignore`, copies the tool gate out of
the project, to `~/.local/state/whetstone/gate/bin/` (or under `$XDG_STATE_HOME`), so
that a checkout or an edit in the project does not change the gate your sessions run
(the exceptions are below), and writes to the same file:

- the tool gate's hook, `PreToolUse` for every tool, naming the `python3` the install
  ran, the gate's copy and the project by their full paths (run the install again if
  you move the folder or upgrade Whetstone); an older gate hook there is replaced;
- `disableAllHooks: false`, and `plansDirectory: ".whetstone/plans"`, so plan mode
  writes in the project.

The gate judges every tool call your sessions make in the install root. Tools that
only read (Read, Grep, Glob and the like) pass without asking. `freeze.py sign` runs
only with the Bash tool, in its one form, from the install root, and only when the
message you typed to start the turn (not one a tool or a hook added, nor an answer
picked in a dialog) asks for it: that message and the command go to api.typesafe.ai,
which answers whether it does. Every other call goes there, whichever tool makes it,
with your sessions' rules and the ask and deny rules above, and no message. The rules
name what is protected by what it is, not by its name, so another spelling, path or
tool is judged as the plain one is: never write the intent tier, `.specify/`'s own
files, `.claude/`, git's hooks or config, Claude Code's settings, the gate's state, or a
build's `build.json`, its `trusted.git/` or its clone's `.git/`, directly or through code (a story's whole
folder may be deleted, to start it again); never send keystrokes to another program;
never start Claude Code itself; never give a verdict or a sign-off but through the
command an ask rule puts before you; run a command an ask rule matches only in the form
it matches; never do what a deny rule forbids by another tool or means; never hide what
a command does. A run of Whetstone's own workflows, started as its skills spell it (the
planner through `drive.py`, the review with `specify workflow run whetstone`), or of the
builder through its `build.py`, may start and resume its runs, write their run folders
and start its agents, and the builder's may make its clone and commit there; any other
script under `.specify/extensions/`, run on its own, is judged by the rules above.
Without `TYPESAFE_API_KEY`, or an answer, or with the ask or deny rules gone from your
local file, every call your sessions make there but reads is denied. Your session is
never stopped after repeated denials: you see each one.

What the gate does not see: what a script, `make`, `pytest` or a workflow file does
once your session runs it, nor which files a git command changes. That code runs with
your rights and could change the gate's hook, which Claude Code reads again
mid-session; so could checking out a branch that commits a
`.claude/settings.local.json`, since git replaces a file it ignores without asking.
The Decision API sees a file's content when your session writes it, not when it runs.
A branch's shared `.claude/settings.json` cannot change the gate's hook or rules, but
its own hooks run in your session beside the gate, and can rewrite your local file.
Running the install again on the same version loads and copies the project's
`gate.py` as it is, so do not run it on a branch that changed that file; an upgrade lays down the
release's own first.

`dontAsk` mode denies an asked call, so plan in default, acceptEdits or auto mode.
These rules are a guardrail, not a security boundary: a Bash rule matches one
spelling of a command, not every spelling (`drive.py verdict` without `-I -B` is not
asked); a `PermissionRequest` hook in your own settings, or in a branch's shared
`.claude/settings.json`, could answer an ask rule; and
the `Edit(./…)` rules are relative to the directory Claude Code starts in, so start it
at the install root. The tool gate sends these rules with every call it judges and
denies a call that gets around one, but it is a model, not a boundary either; the boundary is the reviewed commit that
lands a spec. Never allow-list `drive.py verdict`. `install.sh` only adds rules: if
you drop an ADR folder, remove its rule by hand.

## What Whetstone guarantees, and what it does not

Given a working directory whose `.claude/` and `.specify/` equal `HEAD`, a trusted
shell, and the flags above, then during a review run:
- an agent's file tools write only its own `TMPDIR`: not the repository, its `.git`,
  your home directory, the scripts, the run state or the report; it runs nothing the
  tool gate does not grant; a change to the tree from a command the gate let through
  stops the run at the next agent step, or at the report;
- an answer counts only from an agent the tool gate recorded, so an agent whose hooks
  were off gives none (one that has Bash without them could fake that record; see
  bare and safe modes below);
- the report describes the tree Whetstone's own step recorded, and names the branch
  and `HEAD` it came from: before every agent step and before the report the working
  tree must still give that tree, or the run stops;
- Whetstone's own git ignores replace refs and grafts in the repository under review;
- the spec a change is graded against is read from a commit, the merge-base or
  `spec_ref`, and matches the `FREEZE` signed for it, which pins the intent and the
  ADRs it rests on to a hash and a commit; the change under review cannot rewrite it;
- an agent that fails, answers badly or is cut off appears as UNREAD or UNJUDGED,
  never as CORRECT;
- a WRONG, unread or unjudged claim always stops at a gate;
- in the harness layout, nothing of Whetstone is in the repository under review, and
  no branch of it can alter what Whetstone runs.

Not covered:
- **The agents' judgement.** A judge reads the code it judges, and that code can be
  written to mislead it; a reader can miss a claim. This is the same limit a human
  reviewer has, and the reason the report is for a person. The reviewer reads the
  intent, the design and the ADRs as data, with the same limits.
- **Who signed the spec.** The `FREEZE` hash is no signature: anyone who can write the
  file can compute it, and `signed_by` is only the `USER` of whoever ran `freeze.py
  sign`. A `FREEZE` is as trustworthy as the commit that lands it. In a repository,
  the spec's own reviewed merge is the approval; in a harness, you alone approve.
- **The tool gate's judgement.** It is a model reading a permission and a call, and
  can be misled or wrong. A shell command it wrongly lets through runs with your
  rights: the tree and lane checks see what it changed in the tree, but not in
  `.review/`, a run's state or outside the project.
- **Claude Code's bare and safe modes.** `claude --bare`, `CLAUDE_CODE_SIMPLE=1` in
  the shell that starts a run, or safe mode makes Claude Code skip every hook, the
  gate's included. An agent started so gets what Claude Code allows without hooks: it
  can read in the project, do what the project's settings file allows, and use what a
  skill it runs grants itself in its `allowed-tools` (pr-review-toolkit's review skill
  grants Bash). The review takes no answer from such an agent, and the check before
  the report sees what it changed in the tree. This catches hooks left off by
  mistake: an agent that has Bash without them could write the gate's record of
  itself. The planner's agents run Spec Kit's plan and tasks skills and the community
  critique extension's; as published, none declares `allowed-tools`, but a critique
  version that did would give that agent those tools. Your own session in bare or
  safe mode is not gated.
- **What the clean working directory already contains.** A skill in `.claude/skills/`,
  a `.mcp.json` or a `.claude/settings.json` that you committed is trusted, like any
  code you committed, beyond the settings keys Whetstone refuses. Its hooks run in a
  review, beside the gate. Whetstone's own
  skills are among them, so review that folder. In a repository, a branch that commits
  a change there is refused unless you allow it; in the harness layout the branch
  cannot reach it.
- **Your own tools.** Anything you run outside Whetstone, in the repository or the
  harness, runs with your rights: a package's install script or your own interactive
  Claude Code session could edit the install. A change shows as a difference from
  `HEAD`, which stops the next run, or as a commit in your history.
- **What agents can read.** An agent can read the whole clone, every branch in it,
  and files elsewhere on the machine that your user can read, where the gate lets
  it. Clone only what you want reviewed, and keep secrets out of the
  clone's `.git/config`.
- **A change undone between two agent steps.** The tree is compared before each agent
  step, not during one. A change made and reverted while an agent runs is not seen. A
  moved `base_ref` is not detected either.
- **Line ends your own git converts.** Whetstone's git ignores your global and system
  git config, `core.autocrlf` among them, so a working tree your git checked out with
  converted line ends shows those files as changed in a review of uncommitted work.
  Set line ends in the repository's `.gitattributes`, which both read. (`FREEZE` is not
  affected: it hashes what git stored.) Your own ignore rules do apply.
- **Resuming a run from another shell.** `specify workflow resume` restarts at the
  step that stopped; the flags and `TMPDIR` must be the same as when the run started.
  Whetstone's guards check again before every agent step that follows, but not the
  step being resumed itself.
- **Agents' shared temporary directory.** Within a run, agents can read what earlier
  agents left in `TMPDIR`. Their file tools write only their own `TMPDIR`, but a
  command the gate lets through can write another run's `/tmp/whet.*` directory
  owned by your user. Whetstone's own
  steps read nothing from them, and every answer is checked again by Whetstone's own
  steps, whatever a draft said.
- **Network access.** The flags deny the agents' web tools. A command the gate lets
  through can reach the network: there is no sandbox. Keeping secrets off the network
  is the job of the CI or machine that runs Whetstone.

## Release (maintainers)

1. Set the same version in every `extensions/*/extension.yml`, every
   `presets/*/preset.yml`, every `workflows/*.yml`, and in `bundle/bundle.yml` and
   `bundle-plan/bundle.yml`, both their own version and the versions they pin. Each
   extension, preset and workflow belongs to exactly one of the two bundles.
2. Run both test suites. The planner's tests need `specify` and PyYAML; the end-to-end
   ones run the real Spec Kit CLI with a stand-in `claude`, and take a few minutes. The
   core's tests need `uv`:
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests/plan -t tests/plan
   PYTHONDONTWRITEBYTECODE=1 uv run --isolated --no-config --no-project --with jsonschema==4.26.0 --with pyyaml==6.0.2 python3 -B -m unittest discover -s tests/core -t tests/core
   ```
3. Build:
   ```bash
   python3 tools/build.py \
     --assets-url https://github.com/kandy-babbel/whetstone/releases/download/v0.11.1 \
     --catalog-url https://raw.githubusercontent.com/kandy-babbel/whetstone/main/catalog
   ```
   This empties `dist/`, then writes the extension and preset zips (each with
   `LICENSE`), the workflow files and the two bundle zips there. It also rewrites the catalogs in
   `catalog/` with each file's sha256. The version a catalog entry replaces moves to
   the entry's `releases`, so earlier versions stay installable with `--version`.
4. Create release `v0.11.1` with every file in `dist/` as an asset.
   Never change a release's assets after publishing. Spec Kit checks each download
   against the catalog's sha256 and caches catalogs for an hour, so a changed file
   fails to install. Fix by releasing a new version.
5. Commit `catalog/` and push. Repositories with the catalogs registered see the
   new version.

`catalog/steps.json` is maintained by hand. It is a copy of the community catalog's
entry for the `decision` step, pinned to 0.9.0; the build fails if `bundle.yml` pins
another version.

The repository is public, so installing needs no GitHub login. For a private fork,
see Spec Kit's authentication guide (`~/.specify/auth.json`).

## Layout

```
install.sh                the installer, for a repository or a harness
extensions/<id>/          one Spec Kit extension each (manifest, README, prompts, scripts)
presets/<id>/             one Spec Kit preset each (templates and command additions)
workflows/                the module workflows: whetstone, whetstone-plan and whetstone-design
bundle/                   the whetstone bundle (review): manifest and README
bundle-plan/              the whetstone-planner bundle (planning and the builder): manifest and README
catalog/                  the catalogs Spec Kit reads (generated, except steps.json)
docs/design/              the designs Whetstone is built to
tools/build.py            builds dist/ and catalog/
tests/core/               tests of whetstone-core: the lockdown, the repository and spec checks, the review's workflows, the triage evidence
tests/plan/               tests of whetstone-plan, its workflows and its preset, of whetstone-build, and of install.sh
```

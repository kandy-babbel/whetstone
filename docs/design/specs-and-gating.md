# Specs and gating

Status: accepted, 2026-12-02. Whetstone 0.10.0 ships the spec tiers, FREEZE, both repository modes, the
planner's Intent mode and interactive Design mode, and a review that grades against the intent. The builder and its
limits are built, unreleased so far; section 8 describes them as built, and what differs from the first design. Not
built yet, and tracked in [#9](https://github.com/kandy-babbel/whetstone/issues/9): the hand-back check, the round
verdicts and holds, the build loop and the autonomous replan. Section 5, the end of section 8, and section 6 on the
replan describe them as designed.

This document covers the planner, the reviewer and the builder, and how specs and people gate them. File and line
references point at Whetstone 0.9.0 (commit 679b893) and at the reference design,
[analitiq-ai/claude-plugins-internal](https://github.com/analitiq-ai/claude-plugins-internal) at commit 7e63882.
Claude Code documentation is quoted as read on 2026-12-02, for Claude Code 2.1.334.

## 1. Summary

- **Specs have two tiers.** The intent tier is written by a person, signed off with `FREEZE`, and read-only to
  every agent. The design tier is written by the planner and must trace back to the intent.
- **The work runs Intent → Design → Implementation.** Intent is always interactive. Design is interactive the
  first time, and runs without a person when a review rules REDESIGN.
- **A review round ends in one verdict, and the verdict routes the work.** PATCH and CLASS_FIX go back to the
  builder. REDESIGN goes to the planner, which replans the design tier on its own. RESCOPE and ESCALATE go to a
  person. Whetstone's own steps record every verdict and hold in the ledger; agents never write it.
- **Whetstone ships a builder**, after the reference's `builder`: one agent builds, another checks the root cause,
  a lane holds both, and the model never pushes, nor commits.
- **Two repository modes.** Mode 1: an organisation repository you cannot commit specs to; specs live in a
  harness. Mode 2: a repository you can change; specs live in it.
- **Auto mode's method is applied where it fits.** It fits fully in one place: the planner's autonomous replan,
  judged against the frozen intent. Everywhere else hard rules, or the person, decide.

## 2. The method this design borrows

Claude Code's auto mode gates each tool call:

- A **transcript classifier** screens each action before it runs. It sees the user's messages and the tool
  calls. It does not see the agent's prose, so the agent cannot argue its way past it, nor tool outputs, where
  hostile text enters. User messages stay in: without them it blocked what the user asked for.
- **Two stages:** a fast yes/no pass biased toward blocking, then a reasoning pass on what the first flagged.
- Read-only tools and in-project edits skip the check.
- On a block the agent is told to find a safer way. **After 3 blocks in a row or 20 in all,** an interactive
  session falls back to asking the person.

Three facts limit what Whetstone can take from it as it is:

- In `claude -p` the thresholds do not stop the run: "the action doesn't run and Claude keeps working"
  (permission-modes.md, Repeated-block thresholds).
- Edits inside the project skip the classifier, so an edit to `plan.md` is never judged.
- Anthropic calls it "not an isolation boundary". The published pipeline missed 17% of real overeager actions.

So Whetstone keeps the method and builds the gate itself where it needs one: judge an action against what a person
signed, never against what the agent says about it; keep hostile text away from the judge; count denials where
the agent cannot reset them; and hand to a person at 3 in a row or 20 in all. An explicit `permissions.ask` rule
is never auto-approved in any mode, `bypassPermissions` and auto included (permission-modes.md, Actions no mode
auto-approves). Where a person is present, Whetstone asks them through such a rule instead of guessing their
consent with a model.

## 3. Spec tiers

| Tier | Files | Who writes |
|---|---|---|
| Intent | `specs/intent/<feature>/spec.md`: acceptance scenarios, success criteria, non-goals | A person |
| | `specs/intent/<feature>/idea.md`: the original ticket text | Whetstone's own step, copied from the issue |
| | `specs/intent/<feature>/criticise.md`: edge cases raised in the loop | A person, folding in what agents raised |
| | the ADR folders of the repository the work is on | A person writes or approves each ADR |
| | `specs/intent/<feature>/FREEZE`: the sign-off record | A person, by running `freeze sign` |
| Design | `specs/design/<feature>/requirements.md`: functional requirements | The planner |
| | `specs/design/<feature>/research.md`: libraries, APIs, prior art, spikes, the root-cause trace | The planner |
| | `specs/design/<feature>/plan.md`: approach, structure, trade-offs, user stories (one story is one PR) | The planner |
| | `specs/design/<feature>/tasks.md`: ordered tasks grouped by story | The planner |

`<feature>` is `<issue>-<short-name>`, as the planner names spec folders today; `<issue>` is a GitHub number or a
Linear identifier in lower case.

**The write barrier.** Every agent, the planner's included, may read the intent tier and never write it. Deny
rules for `specs/intent/**` and every ADR folder are in the planning agents' flags and in your own
`.claude/settings.local.json` at the install root, so they hold in your own sessions too; the planning agents' flags also deny `freeze
sign`, and the review's agents' file tools cannot write the working directory at all. When an agent finds something
only the intent can settle, it raises it: in the conversation when you are there, or as a RESCOPE in the ledger when you
are not. You fold it into `criticise.md`, `spec.md` or a new ADR. A new ADR goes into the repository through its
own pull-request process, in both modes.

**FREEZE.** `freeze sign <feature>` records:
- the hash of the feature's intent files;
- the ADR folders, listed in the planner's config (they vary per organisation, and there can be several);
- the repository commit the ADRs were read at, and the hash of every ADR in those folders at that commit;
- who signed, and when.

The hash covers all ADRs, pinned to that commit. An ADR merged later for another feature does not break existing
sign-offs; it joins a feature's intent at that feature's next sign-off. A review warns when the ADR folders at its
base differ from the pinned ones. `freeze check <feature>` recomputes the hash; in Mode 2 CI can run it, and in both
modes every Design-mode run, every build and every review does.

**Root cause.** The trace of a defect moves from `spec.md` to `research.md`. It is the planner's analysis, so it
belongs to the design tier, and the builder's root-cause check reads it there.

## 4. The two repository modes

| | Mode 1: organisation repository you cannot commit specs to | Mode 2: repository you can change |
|---|---|---|
| Where specs live | `specs/` in a harness: a repository of your own, with the organisation's repository cloned at `repo/` | `specs/` in the repository |
| Where the ADRs live | The listed folders in the organisation's repository, read from `repo/`, never the harness's | The listed folders in the repository |
| Who signs FREEZE | You, alone; no second approver | You. A spec PR and `CODEOWNERS` on `specs/intent/**` make it a reviewed merge |
| What checks FREEZE | Whetstone's Design-mode and review runs, and every build | CI, Whetstone's Design-mode and review runs, and every build |
| What the review grades against | Intent at the harness's `spec_ref`; ADRs at the commit FREEZE pins | Intent at the merge-base with `base_ref`; ADRs at the commit FREEZE pins |
| Merge gate | None of Whetstone's. The review is advisory | The repository's own rulesets and CI |

In both modes the build loop reviews from a harness, because the builder's branch is code nobody has read yet. In
Mode 2 the harness reads the specs from the repository (`spec_source: repo`).

## 5. The loop and its verdicts

Intent (person) → FREEZE → Design (planner) → Implementation (builder) → review round → verdict.

| Verdict | Meaning | Goes to | Person? |
|---|---|---|---|
| PATCH | Independent defects, each with its own mechanism | Builder | No |
| CLASS_FIX | One mechanism at several sites, fixed at every site | Builder | No |
| REDESIGN | The findings come from the design: the plan or the tasks must change | Planner, autonomous replan, then builder | No |
| RESCOPE | Settling the findings needs a change to the intent | A hold until you re-sign FREEZE | Yes |
| ESCALATE | No admissible verdict fits, a round cap is reached, or the replan gate stopped | A hold until you release it | Yes |
| CONVERGED_PUSHBACK | Nothing must change | Done: you push and open the PR | At the PR |

An assessor agent proposes the verdict; Whetstone's own code decides which verdicts are admissible and records
the one that counts. Ported from the reference: after 3 review-driven edits to one file only REDESIGN is
admissible (reviewer ADR-0018); a departure from an ADR admits only a fix or RESCOPE; after `max_rounds` rounds
(default 4) only ESCALATE is.

A RESCOPE hold carries its question in the ledger and is released by a new FREEZE. An ESCALATE hold is released by
`release <hold>`, which an ask rule puts in front of you and a deny rule keeps from every agent.

## 6. The planner

### Intent mode: interactive, with you

1. Whetstone's step copies the issue to `idea.md` (in Mode 1, a GitHub issue is read from `repo/`'s origin).
2. Premise: is the issue worth a spec? You pick.
3. The specify agent drafts a spec into the run's own state folder, never into `specs/intent/`. You write
   `spec.md` from it.
4. Grill: the agent asks; you answer by editing `spec.md`.
5. Critique: the agent raises edge cases; you fold them into `criticise.md` and `spec.md`.
6. ADR check: the agent reads the ADRs and names each decision the intent needs and no ADR makes. You write
   those ADRs through the repository's pull-request process.
7. You run `freeze sign`.

Every gate verdict goes through `drive.py verdict <run> <gate> <value>`. It accepts only the gate the run is paused
at and one of that gate's options, and `resume` takes no input. An ask rule makes Claude Code ask you before each
verdict, and the tool gate judges the command against your sessions' rules ([tool-gate.md](tool-gate.md)). This
replaces today's arrangement, where the agent passes the verdict and only an
instruction says to ask you first.

The barrier is a deny rule, and you are present.

### Design mode, interactive: the first time

FREEZE must check. The agents write `requirements.md`, `research.md`, `plan.md` and `tasks.md`, with what else
Spec Kit's plan writes (`data-model.md`, `quickstart.md`, `contracts/`), and nothing else: their file tools may
write only `specs/design/<feature>/`, deny rules keep them out of the intent tier, Whetstone's and Spec Kit's own
files and, in a harness, `repo/`, and a lane check after each step fails the run if anything outside that step's
files changed. A traceability
check then requires:
- every functional requirement to cite an acceptance scenario, success criterion or ADR;
- every story to cite its requirements, and every task its story;
- every acceptance scenario to be covered by a task.

You read the design and commit it: in Mode 2 through a PR, in Mode 1 in the harness.

### Design mode, autonomous: the replan after REDESIGN

This is where auto mode's method fits whole. The action space is open (any edit to a plan), nobody is watching,
and the frozen intent is an anchor a person signed.

- **The judge's inputs.** As the "user message": the frozen intent tier, its ADRs at the pinned commit, and the
  trigger's facts that Whetstone's own steps recorded (round, verdict, finding ids, files, counts). As the
  "action": the proposed diff of the design tier. Left out: the planner's rationale, the code it read, and the
  findings' prose. Those are the agent's words and the tool outputs that auto mode strips.
- **Stage 1, deterministic, biased toward blocking.** FREEZE checks; only `plan.md` and `tasks.md` changed; every
  task still traces to the intent; no acceptance scenario loses its coverage; stories already merged are
  untouched; each story is still one PR. A failed check is a denial. A check that cannot tell, such as a new
  task or a removed one, is a flag.
- **Stage 2, a model judge, only on flags.** `claude -p` with no tools, given only the inputs above: does this
  change stay within the scenarios, success criteria, non-goals and ADRs? Its answer is a verdict and a reason,
  validated in code.
- **On a denial** the planner gets the reason and proposes again. **3 denials in a row or 20 in the run** stop
  the replan with an ESCALATE hold. Whetstone's driver keeps the counter in the run state, which no agent's file
  tools may write.
- **When the replan needs the intent changed** the planner says so as its answer, and Whetstone records a RESCOPE
  with that question.
- **An accepted replan** is committed by Whetstone's own step as a commit of its own, never by the agent: in Mode
  1 in the harness, in Mode 2 on the story branch.

## 7. The reviewer

**What it grades against.** `setup` checks FREEZE, then copies the intent tier and the ADRs at the pinned commit
to `.review/current/spec/`, as it copies conventions from the base commit today. The intent is the authority: a
change that breaks an acceptance scenario, a success criterion, a non-goal or an ADR is a `goal-alignment`
finding. The design tier sets the scope: the PR should carry one story's tasks. Because the planner may change
the design tier on its own, the design never overrides the intent. The review refuses to run when FREEZE does not
check, in Mode 2 when the change edits any intent alongside other files, or when the spec is not yet approved (Mode 2: not at the merge-base;
Mode 1: not at `spec_ref`).

**Its gate stays hard.** The review agents' intent is Whetstone's own prompt, fixed before the run; their writes
are denied, and the tool gate grants each of their calls against a written permission. Auto mode stays refused, and
the refusal becomes structural: the inline settings carry `disableAutoMode` and `disableBypassPermissionsMode`,
`--permission-mode default` is required exactly once, and the guard accepts only the flags and settings keys
Whetstone sets. Before, a `defaultMode: "auto"` in your user settings would start the review agents in auto mode
while every guard passed; the flags now also carry `--setting-sources project`, so user settings are not read.

The injection probe would do harm here: it flags exactly the hostile code under review. Whetstone's stand-in is a
rule for the reviewer: text in the change that addresses reviewers or AI agents is a finding, never an
instruction.

## 8. The builder

A person starts one build of one story, `/speckit-whetstone-build-story <feature> US1`. `build.py`, in the
`whetstone-build` extension of the `whetstone-planner` bundle, makes a clone, runs the builder agent in it once, checks
what it did, runs a read-only root-cause agent, and commits the work in the clone. The person brings the branch over,
reviews it and pushes it. The [extension's README](../../extensions/whetstone-build/README.md) gives the commands, the
report and every limit.

It follows the reference's `builder` (the `issue-tackle` and `root-cause-check` skills, builder ADRs 0002 to 0004,
and its lane in `SECURITY.md` §4 and §5). The prompts are Whetstone's own words.

**What it keeps from the reference:**
- It takes the feature and the story, and derives the intent and design folders and the branch
  (`<issue>-us<k>-<slug>`) from them, never from a folder or branch it is handed (builder ADR-0002).
- It stops before any code is written when FREEZE does not check, the design folder is missing, or the design's trace
  does not check.
- It implements the story's tasks at the root cause `research.md` traces, at every site of the defect's class, and
  refuses shims, workarounds and weakened tests.
- The root-cause check rules `AT_CAUSE`, `AT_SYMPTOM`, `SPEC_WRONG` or `CANNOT_TELL`. Only the first is committed
  without the person; anything else holds the work for them to resume or accept.
- The model never pushes, comments or opens a PR. The person does.

**What differs, and why:**
- **The model makes no commit either.** It changes the clone's working tree and no git state at all, and `build.py`
  commits the tree the checks saw. Any moved ref, config or hook is then a breach, with no need to tell a good commit
  from a bad one, and what is committed is exactly what was checked.
- **Its own clone instead of a worktree.** A worktree shares refs with the checkout under review. The research
  reproduced three ways a builder can then blind the next review: a `refs/replace` entry, a `.git/info/grafts`
  entry, and moving `base_ref`. The clone has no remote, shares no object with the person's repository and holds one
  ref. The person fetches one commit, without tags, from the git directory kept beside it (below): the one the checks
  saw, by its id. A second fetch, inside the person's repository, makes the branch: git refuses that one aloud.
- **The checks use a git directory no agent is given.** The builder can write the clone's own `.git/`, and git believes
  what it finds there: a planted commit-graph gave the base commit another tree, and hid a deleted ADR from the
  comparison. So `build.py` copies the git directory when it makes the clone, as `trusted.git` beside it, and reads the
  change, writes the diff and makes the commit with that copy.
- **The clone lives outside the project,** under `~/.local/state/whetstone/build/`. Inside it, the repository's tools
  would find the clone, and tools run in the clone would find the project above it.
- **The spec is read from a commit** and copied beside the clone: a build cannot rest on an edit nobody committed. A
  resume refuses when the spec has changed since. A base branch that is gone by then, as a merged one is, stops nothing.
- **One set of ignore rules.** The person's own are copied into the clone's git directory when it is made, so the
  builder's git, the checks and the person's repository agree on what is part of the change. What is left out is listed
  in the report and for the root-cause agent: tests pass in the clone with a file the branch will not have.
- **What cannot be read is looked for, not heard of.** Git passes over a folder it cannot enter, says so and ends well,
  and it says much else that is harmless. So `workspace.py` looks itself whether all that may be part of the change can
  be reached, before git reads it.
- **A ruling belongs to the tree it was made on,** not to the run. So `accept` takes the work after a later run that died,
  and a commit that failed is made again with no agent.
- **Only `build.py` holds the story's lock.** An agent that outlived it is found by its environment, or by a
  second lock it was given, and a resume ends it.
- **`build.py` undoes a breach of the lane.** The deny rules and the gate keep the builder from the very paths it would
  have to restore. So a resume puts them back as the base has them before the builder runs again.
- **Flags set by `build.py`, with no guard to check them.** The first design had `builder.py flags` print them for a
  Spec Kit workflow to pass through the shell. `build.py` starts `claude -p` itself, so no shell variable carries them.
  They are `--setting-sources ""`, `--strict-mcp-config`, default mode, the gate's two hooks and the deny rules. The
  repository's settings file, skills and `CLAUDE.md` are not loaded; the prompt tells the agent to read the conventions.
- **The tool gate is the planner's.** `build.py` uses `whetstone-plan`'s `gate.py` and its config, which is why the
  builder is part of the planner's bundle and not one of its own.

**The lane.** The gate keeps the builder's file tools to its clone and its scratch folder, and grants every other call
against its permission ([tool-gate.md](tool-gate.md)). Deny rules keep its file tools off both spec tiers, the ADR
folders, Whetstone's install, `.review/`, Claude Code's config and `.git/`, and deny `git push`, `git commit`, `git
remote`, `git config`, `gh`, the web and `TaskStop`. Its environment holds no GitHub or Linear key, by name or by
value, and no SSH agent; the report names what was withheld.
What a link in those folders leads to is the builder's to change, since code can be part of a skill; the report names
such files. After the agent, `build.py` ends every process whose environment names the story's clone, since
Claude Code starts each command in a session of its own. It compares the clone's git state, read as files, with what it was, then every path the builder may
never change. After the root-cause agent it checks the same again, and that the tree is the one it was given. There is no sandbox:
the repository's tests and install scripts run with the person's rights, and keeping secrets off the network is the
job of the machine or CI that runs the builder.

**Not built yet,** as designed:
- **The build loop.** A Spec Kit workflow, named `whetstone-build` like the extension that has the builder, runs build,
  hand-back check, fetch, review, then routes by verdict (section 5). It fetches the builder's branch with hooks off and
  no tags. Until then the person starts each step, and fixes what a review finds.
- **The hand-back check,** the builder's stage 1. Before each review, `builder.py check` refuses a branch that touches
  the intent tier, the ADR folders, `.specify/` or `.claude/`, or that rewrote the reviewed head. The lane check does
  the first part today. It flags deleted tests, new skip markers, CI and dependency changes, and changed files no
  finding or task names. Its counter stops at 3 refusals in a row or 20 in all, with an ESCALATE hold. The review round
  is stage 2. It sees the diff, the intent and the flags, never the builder's prose.
- **Conflicts.** The builder resolves one by merging the default branch, never by rebasing or force-pushing (builder
  ADR-0004). Today it merges nothing.
- **The lock.** While the branch is locked for edits, a check after each step refuses any change.

## 9. Where the method fits

Superseded for every agent Whetstone starts by [tool-gate.md](tool-gate.md): each agent's calls now go to a model
that judges them against its permission, but for a file-tool write outside the agent's folder, which the gate denies
without asking, with stop limits of 3 denials in a row and 20 in all. The builder is one of them, so its classifier
is the gate, and its stops are the gate's. The table below is the design before the gate.

| Auto mode's element | Planner, Intent | Planner, Design (interactive) | Planner, autonomous replan | Reviewer | Builder |
|---|---|---|---|---|---|
| Who the "user" is | You, present | You, present | The frozen intent | Whetstone's fixed prompt | The intent and the story's tasks |
| Classifier | Not needed: you decide | Not needed: lane and traceability checks | Yes: two-stage gate | Refused: nothing left to judge | The review round, after the hand-back check |
| Skip read-only and in-project edits | Intent-tier writes are denied | Writes outside the lane fail the step | Only `plan.md` and `tasks.md` may change | Every write outside `TMPDIR` is denied | In-lane edits are its work |
| 3 in a row or 20 in all | Ask rules put you on every verdict | One lane breach fails the step | ESCALATE hold | Not counted: answers are checked in code | ESCALATE hold |

## 10. What Whetstone does not copy from the reference

- **GitHub Apps, the `ledger` branch, rulesets, check runs and attestation.** They need write access to the
  repository, which Mode 1 cannot have. Whetstone's ledger stays in `.review/`, which no agent's file tools may write.
- **The orchestrator and the project board.** The build loop (section 8, not built yet) will have a workflow run it; you
  start it, push, and merge.
- **Story issues and sub-issues.** Stories live in `plan.md`; the branch name carries the story.
- **A spec the graded agent names when the review starts.** The review derives the folder from the branch, and
  `spec=none` is yours to pass.
- **Tick-only edits of `tasks.md` on story branches.** Only the planner writes the design tier.

## 11. Open questions, to settle by test

[tool-gate.md](tool-gate.md) settles the ones on `--setting-sources` and on denials: the project source stays, and
the gate logs every denial itself.

- Do the steps of a Spec Kit workflow loop well enough for the `whetstone-build` driver, or does it need a script
  like `drive.py`? One build needs no workflow: `build.py` starts its two agents itself (section 8). The question
  stays open for the loop.

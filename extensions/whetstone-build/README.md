# whetstone-build

Builds one story of a feature whose intent you signed and whose design you committed.
One agent, the **builder**, writes the code in a clone of its own. Whetstone's own script,
`build.py`, checks what it changed, a second agent rules whether the change acts at the
root cause, and `build.py` commits the work in that clone. You review the branch and push
it.

It does one build and stops there. It does not review its work, fix a review's findings,
merge conflicts or plan again
([what the design has beyond this](../../docs/design/specs-and-gating.md#8-the-builder)).

It comes with the `whetstone-planner` bundle (`sh install.sh --plan`), from the release
after 0.11.1 on: the install names it at the end when it is there. It runs on
`whetstone-plan`'s scripts: the checks of the spec, and the tool gate.

## Run

Sign the intent, commit the design, fetch, then from your own Claude Code session at the
project root:

```
/speckit-whetstone-build-story 123-ledger-binding US1
/speckit-whetstone-build-story #123 US1
/speckit-whetstone-build-story ABC-123 US1
```

`US1` is a story `plan.md` lists, and one story is one pull request. The skill runs
`build.py`, tells you what came of it, and resumes or accepts only when you say so. You
can also run it yourself, from the project root, as `python3 -I -B
.specify/extensions/whetstone-build/scripts/build.py`:

```
build.py start <feature> <story> [--base <ref>]
build.py resume <feature> <story>     run the builder again in the same clone, told why the last run stopped
build.py accept <feature> <story>     take work the root-cause check held: commit it as it is
build.py status <feature> <story>     the last report
```

Claude Code asks you before your session runs any of them, through an ask rule the install
adds. Here `<feature>` is the whole name, `123-ledger-binding`.

## What a build does

1. **Preflight.** The project is laid out as the planner needs it, `TYPESAFE_API_KEY` is
   set, `claude` is on your `PATH`, and your git has a name and an email it can commit with.
2. **The spec, as committed.** `build.py` copies the feature's intent and design out of a
   commit, never out of the working tree. FREEZE must check at that commit, and the design
   must pass the check the planner ends with (`design.py check <feature> tasks`).
3. **The clone.** A new repository outside your project, with one branch,
   `<issue>-us<n>-<slug of the story's title>`, at the base commit. It holds that commit
   alone, with no history before it, has no remote, shares no object with your repository,
   and holds no other ref. It ignores what your git ignores in your repository: your
   `core.excludesFile` and the repository's `.git/info/exclude`, as they are at the start,
   are copied into it. `build.py` keeps a copy of its git directory beside it,
   `trusted.git`, which no agent is given. When your repository is a partial clone
   (`git clone --filter`), the files it still lacks of the base, of the spec and of the ADRs as
   FREEZE pins them are fetched into it first, from the remotes it left them at and with your own
   git, as a checkout would.
4. **The builder** writes the story's code and tests there, and runs them. It ends with
   `Outcome: done`, every task built and its checks passing, or with `Outcome: blocked` and
   what stands in the way.
5. **The lane check,** also after a builder that failed. What the agent left running is ended
   first. The clone's git state and the copy of the spec must be as they were, and no path the
   builder may never change may differ. The change is
   read with `trusted.git`, so nothing planted in the clone's `.git/` can hide a part of it. A
   file or folder that cannot be read is a problem, where git would pass over it.
   Saying it is done with nothing changed is a failure too.
6. **The root-cause check.** `build.py` records the change as a tree and a diff. A
   read-only agent reads the diff, the intent and `research.md`, and rules `AT_CAUSE`,
   `AT_SYMPTOM`, `SPEC_WRONG` or `CANNOT_TELL`. For a change that fixes no defect, it rules
   whether each task is really built. Afterwards the lane check runs again, and the tree must
   be the same.
7. **The commit.** On `AT_CAUSE`, `build.py` commits exactly that tree on the branch, in
   `trusted.git`, under your name and email, with no hook run and no signature. The message
   is the story's title and the tasks it builds. A copy of `trusted.git` then takes the place
   of the clone's `.git/`.

| | Harness (Mode 1) | Repository (Mode 2) |
|---|---|---|
| The specs are read at | the harness's `HEAD` | the base commit |
| The code starts at | the base commit in `repo/` | the base commit |

The base is the code repository's `origin/HEAD` as you last fetched it, or what `--base`
names; a name that is both a branch and a tag is refused. Nothing warns you that it is old, so
fetch first. In a repository the specs must be
in the base: merge their pull request first, or name a base that has them.

## The report

`start`, `resume` and `accept` print one JSON report once a run has happened, whatever its
result, and exit 0. They exit 1 (a problem found) or 2 (could not run) when there was
nothing to run; each line then names its next step. `status` prints the last report again.

| Status | Means | What you can do |
|---|---|---|
| `built` | The work is committed in the clone | bring it over and review it |
| `blocked` | The builder did not finish every task: the spec is wrong or unclear, something is missing, or a check does not pass | change the spec and start again, or put right what is missing and resume |
| `held` | The root-cause check ruled something other than `AT_CAUSE`; nothing is committed | resume, accept, or change the spec and start again |
| `failed` | A step failed; `step` is `builder`, `lane`, `root-cause` or `commit` | read `stderr`, then resume or start again |
| `running` | The build is going, at `step`; when it was cut off, `stderr` says so | wait, or resume |

The other fields, each left out when there is nothing to say:

- `feature`, `story`, `branch`, `tasks`: what is built.
- `folder`, `clone`, `base`, `commit`: where it is, what it starts from, and the commit made.
- `base_ref`, `spec_ref`: the branch, tag or commit the code and the spec were read at.
- `answer`: the path of the builder's answer, as `runs/<n>/builder.md`.
- `root_cause`: the `verdict`, and `why`.
- `ignored`: what the builder left in the clone that git ignores, so that the branch will not
  have it: files first, then folders, with `__pycache__/ in 60 folders` for one name in many
  places. With more than 50, all of them are in `build.json`. An installed dependency is
  meant to be there. A source file is not: the tests passed with it, and will not without it.
- `withheld`: the names of your variables that the agents did not get, since each looks like a
  key to GitHub or Linear. A test that needs one fails for that reason.
- `stderr`: the problems found, each with its next step. A `built` story has some too:
  - a file was committed without its filter (see [the limits](#the-limits));
  - the work changes files that a link in a folder the builder may not change leads to, as a
    rule or a skill your own sessions read;
  - the spec in your checkout is not as committed, so the build did not use yours;
  - the spec changed before you accepted the work, or where it was read is gone or no longer
    holds it, so nothing tells whether it changed;
  - the clone could not be made to show the commit, which `bring` fetches all the same.
- `denied_calls`: the calls the tool gate denied the agents; `gate_log`: why its log could
  not be read.
- `bring`, once built: the command that brings the checked commit into your code repository
  and makes the branch there.

**Resume** runs the builder again in the same clone, on top of what it left there. First
`build.py` puts back the paths the builder may never change and takes away the `.git` of a
repository nested in the clone, since the builder may do neither, and tells it which. When the
work was ruled `AT_CAUSE` and only its commit failed, a resume commits it and runs no agent. It
refuses a story that is built, one whose git state moved, one a `build.py` is working on,
and one whose spec has changed since the copy was made. It looks for the spec on the branch
it was read from, the harness's or the build's base; when that branch is gone, or no longer
holds the spec, the copy stands, and the report says so.

**Accept** takes work the root-cause check has ruled on, while the clone is what the check saw:
also after a later run that failed, or was cut off, and left the work as it was.

**When `build.py` was killed,** its agent may go on without it, and without its time limit.
`status` then says that the run was cut off and which process still runs. `resume` ends that
first, as does `accept`.

**Start again** by deleting the story's `folder`. `start` refuses while one for that story
exists. Everything in it is thrown away. Never delete it while a run is going on.

## Bring it over, and review

From the project's root, run the report's `bring`. It is two `git fetch` commands: one copies the commit the checks
saw from `trusted.git`, by its id, and one makes the branch at it. It switches nothing, and
it either makes the branch or fails and changes none. When it fails, git says why:

- `non-fast-forward`: the branch is there already with other work, as from an earlier build of
  the story. Rename or delete that one.
- `checked out at`: the branch is checked out there. Switch to another one.
- `Could not read`: your repository no longer has the commit the build started from (`base`),
  or what came before it. Fetch a branch that has it.

Then run `bring` again. Once the branch is there, check it out (in a harness, in `repo/`) and
review it: `/speckit-whetstone-core-review`, with no branch named, since in a harness a named
one is looked for on `origin`. The review finds the feature's spec by the issue the branch's name
starts with. It is a separate install: when it is on another checkout, run
`bring` for that one, once it has the base, with `-C <its path>` right after `git` in both
commands (in a harness, in place of `-C repo`).

Run the tests yourself before you push: the review runs none, and what the builder says of
them is its own account. Fixing what the review finds, pushing and opening the pull request
are yours.

## Where it lives

`~/.local/state/whetstone/build/` (or under `$XDG_STATE_HOME`), outside your project so
that no tool of the repository finds it, in folders only you can read:

```
<project>-<hash>/<issue>-us<n>/
  clone/        the repository the builder works in
  trusted.git/  its git directory as it was made, for the checks and the commit
  spec/         the intent and the design it builds from
  runs/<n>/     each run's prompts and answers, its change.diff, an ignored.txt when the prompt cannot
                list all that git ignores, and an empty gh folder for each agent
  build.json    the last report and what the checks compare with
  lock          held while a run goes on
  agents.lock   held while anything an agent started and gave it to still runs
```

Nothing in it is deleted for you. Once a branch is brought over, its folder can go.

Each agent gets a scratch folder of its own, `/tmp/whet.*`, whatever your `TMPDIR` is: tools
make sockets there, whose path can have some 100 characters at most. It goes
when the agent ends, and the report says so when it cannot; one left by a killed build is like any other file in `/tmp`.

## The limits

| The builder may not | What holds it |
|---|---|
| Touch your checkout | It works in a clone that shares no object or ref with it. The gate denies a file-tool write outside the clone and its scratch folder without asking |
| Change `specs/`, the ADR folders, `.specify/`, `.claude/`, `.review/`, `.whetstone/` or `.gitmodules` | Deny rules for its file tools, the gate's permission for its commands, and the lane check, which compares every path afterwards, ignored ones in those folders included. What a link in one of them leads to elsewhere in the repository is the builder's to change, as `.agents/rules` by `.claude/rules`: the report names those files, so that you read them |
| Change git state: commit, branch, add a remote, set a hook or config | Deny rules for `.git/` and for `git commit`, `git push`, `git remote` and `git config`, the permission, and a comparison of HEAD, every ref, the config, the hooks, `.git/info/` and `.git/objects/info/` with what they were |
| Push, or comment or open a pull request | The clone has no remote; `git push` and `gh` are denied; the agents get no variable that is a key to GitHub or Linear by its name (`GITHUB_PAT`, `LINEAR_API_KEY`) or by a key in its value (one that starts `ghp_` or `lin_api_` and is as long as a key), no SSH agent, an empty `gh` configuration and none of your git configuration |
| Browse the web | `WebFetch` and `WebSearch` are denied, and no MCP server starts |
| Take the repository's settings or skills as its own | `--setting-sources ""`: no settings file of yours or of the repository is loaded, nor a `CLAUDE.md` (managed settings of your organization still are). The prompt tells it to read the conventions that cover what it touches |
| Have an answer counted with the gate off | `build.py` takes an answer only from an agent the gate recorded |

The root-cause agent has the same limits, and its file tools may write only the scratch
folder. An agent the gate denies too often is stopped (`gate_denials_in_a_row` and
`gate_denials_in_all` in `whetstone-plan-config.yml`), and the run ends as `failed`. The
builder is stopped after two hours, the root-cause agent after twenty minutes.

**What they do not stop:**

- **There is no sandbox.** The builder runs the repository's tests and build, and installs
  its dependencies. That code, an install script included, runs with your rights: it can
  read your files, your credentials among them, write outside the clone and reach the
  network. Build only a repository whose code you would run yourself.
- **The gate judges the command, not what it then does.** It is a model reading a
  permission. It sees `npm test`, not what the tests do, and it can be wrong. A deny rule
  matches one spelling of a command.
- **The lane check sees the clone, and only afterwards.** It names what differs there. A
  write elsewhere on your machine is not seen, and `trusted.git` and `build.json` are such a
  place: the gate denies the agents both, but not the code they run.
- **A process that hides is not ended.** After each agent, and before a resume, `build.py`
  ends every process whose environment names the story's clone, as each one an agent starts
  has it, or that holds `agents.lock`, which each agent is given, and fails the run when
  one cannot be ended. One that dropped both, or one that keeps replacing itself with a new
  process, goes on. On macOS one whose environment `ps` does not show is not ended either;
  while it holds `agents.lock`, the run fails. `bring` names the checked commit, so what
  such a process does to the clone later is not brought over.
- **An install that needs a GitHub token fails.** A registry token that is one, such as an
  `NPM_TOKEN` for GitHub Packages, is dropped like any other.
- **Your git filters do not run in the clone,** Git LFS among them. A file kept in LFS is its
  pointer text there, so a test that reads it can fail. A new or changed file that has a
  filter is committed as it is, and the report names it: `git add --renormalize` puts that
  right in your repository.
- **A tool that installs git hooks fails the build.** Some packages set hooks or
  `core.hooksPath` when they are installed. That is a change of git state, so the run fails
  and the story starts again. `HUSKY=0` is set for the agents, which switches Husky off, and
  the builder is told to switch others off.
- **A file git ignores is not committed.** The report lists it under `ignored`, and the
  root-cause agent is told; nothing decides for you whether the branch needs it.
- **The root-cause check is a model's judgement,** and so is the builder's word that the
  tests pass. The review and you come after it.
- **The spec, the issue and the code are text an agent reads,** and can be written to
  mislead it. The prompts say they are data, which is no boundary.

## What leaves your machine

- **Claude:** both agents run in Claude Code and read the clone and the spec.
- **api.typesafe.ai:** every tool call either agent makes, with its full input: the code
  the builder writes and every command it runs.
- **The remotes of a partial clone,** only when your project or its code repository is one:
  `start` fetches what it lacks of the base, of the spec and of the ADRs at the commit FREEZE
  pins, and `resume` what it lacks of the spec as committed now.
- **Package registries,** when the builder installs the dependencies the repository
  declares or adds one the design names, and whatever the code it runs reaches.

Nothing is pushed or posted.

## Contract

- **Needs** `whetstone-plan` beside it, at the same version, and `TYPESAFE_API_KEY`.
- **Reads** `specs/intent/<feature>/` and `specs/design/<feature>/` at a commit, the code
  repository at the base commit, and `adr_folders` and the gate's limits in
  `whetstone-plan-config.yml`.
- **Writes** the story's folder and the tool gate's records, and no file, ref or setting of
  the project or the code repository; a partial clone gets the objects it lacked. `bring` is
  yours to run.
- `story.py` reads the spec and names the branch; `workspace.py` makes the clone, checks it
  and commits. Both are imported by `build.py`.

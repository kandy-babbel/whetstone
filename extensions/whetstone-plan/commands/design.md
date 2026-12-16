---
description: "Plan the design of a feature whose intent the person signed, by running the whetstone-design workflow, the planner's interactive Design mode (requirements → plan → tasks), each step checked against the intent before the person reads it. Agents write the design folder and nothing else. Use for a feature with a signed intent (`<feature>`, or `#<issue>`, `ABC-123` in Linear, when the issue has one intent folder)."
---

# Plan a design with Whetstone

The request: $ARGUMENTS

Drive the `whetstone-design` Spec Kit workflow. The workflow owns the step order and the checks; you start it, show
the person each part of the design, make the changes the person asks for in the design folder, and pass the person's
verdicts with the verdict command. Never do a workflow step's work yourself in its place.

The intent is the person's, and signed: `specs/intent/<feature>/` and the ADR folders are read-only to every agent,
you included. You run `freeze.py sign` only when the message the person typed to start this turn asks you to sign
the feature, and only as `python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign <feature>`, alone,
from the project root: the tool gate reads that message and refuses the sign otherwise. An answer picked in a question
dialog is no such message. The design is the planner's: `specs/design/<feature>/` holds
`requirements.md`, `research.md`, `plan.md` and `tasks.md`, and what Spec Kit adds beside them. When something only
the intent can settle comes up, say so in the conversation: the person changes the intent and signs it again.

The run writes the design folder and its own state, and nothing else: it commits nothing, pushes nothing, signs
nothing, and posts nothing on GitHub or Linear.

## Stop first if

- You are one of a Whetstone run's agents: another `speckit-whetstone-*` skill gave you your task, or `$TMPDIR`
  starts with `/tmp/whet.`. Then do nothing with this skill.

## Paths

Work from the project root, the directory that holds `.specify/`, and run every command below from there. In a
repository (Mode 2) the specs and the code are both in it. In a harness (Mode 1) the root has a clone at `repo/`: the
specs live in the harness, and the code and its ADRs in `repo/`, which nothing writes. Every path in the design is
relative to the repository the work is on, without `repo/`.
`DRIVE` is `.specify/extensions/whetstone-plan/scripts/drive.py`; run it as `python3 -I -B <script> ...`.

Do not switch branches, stash or commit. If the person wants the design on a branch of its own, they switch to it
first.

## 1. Resolve the feature

`$ARGUMENTS` is one of:

- **`<feature>`**: `<issue>-<short-name>`, the name of the feature's intent folder under `specs/intent/`. `FEATURE`
  is that name.
- **`#<issue>`**: the issue's number, or with no `#` a Linear issue's identifier, `ABC-123`, whose folder's name has
  it in lower case, `abc-123-<short-name>`. `FEATURE` is the name of the one folder under `specs/intent/` whose name
  starts with `<issue>-`. When there is none, tell the person to scope the issue first, with
  `/speckit-whetstone-plan-scope` and the issue as they gave it (`#123`, or `ABC-123` with no `#`), and stop; when
  there are several, ask the person which one.

Anything else: tell the person the two forms and stop. The design folder is `specs/design/<FEATURE>`.

## 2. Run it

`DRIVE` passes the feature to `specify workflow`, and prints one JSON report: `run_id`, `status`, `step`; on a
failed step also `error`, `stderr` and `open_markers`; paused at a gate also `show`, the file the gate shows;
completed also `design`, the design folder; when the tool gate denied an agent's calls, also `denied_calls`: show them
to the person; when the gate's log could not be read, also `gate_log`, why: show it to the person; when specify itself
failed, also `specify_error`, and `DRIVE` exits non-zero. Run every `DRIVE` call, the verdict command included, in the background if your tools
allow, or with the longest timeout they allow: headless steps take up to about ten minutes each.

1. **Start.** `python3 -I -B DRIVE design <FEATURE>`. Note the `run_id`. The run checks the intent's FREEZE first,
   then an agent writes `requirements.md`. Expect `paused` at `review-requirements`.
2. **Requirements.** Read the `show` file and show the person each requirement and what it serves. Each serves
   acceptance scenarios, success criteria or ADRs of the intent; a `NEEDS CLARIFICATION` marker is a question for the
   person. Make the changes the person asks for in `requirements.md`, and nowhere else.
3. **Requirements verdict.** Only when the person approves:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> requirements "approve"`.
   Spec Kit's plan runs from the design folder. Expect `paused` at `review-plan`. If the person rejects:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> requirements "reject"`.
4. **Plan.** Read `plan.md` and `research.md` and show the person the approach, the root cause, the decisions and the
   user stories, one pull request each, with the requirements each builds. Make the changes the person asks for in
   the design folder.
5. **Plan verdict.** Only when the person approves:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> plan "approve"`.
   Spec Kit's tasks runs. Expect `paused` at `review-tasks`. If the person rejects:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> plan "reject"`.
6. **Tasks.** Read `tasks.md` and show the person each story's tasks. Make the changes the person asks for in
   `tasks.md`.
7. **Tasks verdict.** Only when the person approves:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> tasks "approve"`.
   Expect `completed`. If the person rejects:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> tasks "reject"`.
8. **Done.** When the report says `completed`, the design is in the working tree, uncommitted, and it traces to the
   signed intent as staged (an edit the person left unstaged is not checked). End with `Design folder: <design>` and tell the person to read the design and commit it
   themselves: in a repository through a pull request, in a harness in the harness.

A verdict is the person's decision. Never pass `approve` without the person saying so in this session. The verdict
command takes only the gate the run is paused at and one of that gate's options. Claude Code asks the person before
it runs: if they decline, ask them what they want. Never reword the verdict command, never run `specify workflow`
yourself, and never pass a verdict any other way: `resume` takes no input.

## Stops

`DRIVE` or the verdict command exiting non-zero, or a report other than the one the step expects: show the person
the message or the report (`stderr` included) and stop. The exceptions, each resumed with
`python3 -I -B DRIVE resume <run_id>`:
- `step: preflight`, `check-design`, `freeze-check` or `freeze-check-end`, with `stderr` lines that each name a Next
  step: show them to the person. The person takes each step, not you: signing the intent again, fetching the commit
  FREEZE pins, or restoring the intent. Resume only once they say it is done.
- `step: requirements-written`, `plan-written` or `tasks-written`, or `requirements-after-review`,
  `plan-after-review` or `tasks-after-review`, with `stderr` lines that each name a Next step: show them to the
  person, and make the fixes they agree to in the design folder; resume only once they say so. `open_markers: true`
  means a `NEEDS CLARIFICATION` marker is still open: settle each with the person first.
- `step: lane-requirements`, `lane-plan` or `lane-tasks`: an agent changed something outside what its step may
  change, each path named in `stderr`. Show the person the paths. The person decides whether to undo them; resume
  only once they say so. Advise planning in a checkout nobody edits during a run.

`DRIVE resume` exiting with `stopped:` means the run's last resumes keep failing (3 in a row at one step, or 20 in
the run). That guards against a loop, not against tampering. Show the person the message and the last report, and
stop. Only when the person says to go on: `python3 -I -B DRIVE resume <run_id> --after-person`.

A run that is rejected or fails leaves whatever its steps wrote in the working tree; `git status` shows it.

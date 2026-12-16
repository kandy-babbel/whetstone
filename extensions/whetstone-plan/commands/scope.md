---
description: "Scope or re-scope a GitHub or Linear issue's intent with the person before it is designed and built, by running the whetstone-plan workflow, the planner's Intent mode (premise → draft → spec → grill → critique → ADR check; a re-scope of a spec starts at grill). It first asks whether the issue is worth a spec at all, and ends with the person signing the intent. Use for an issue that needs scoping (`#<issue>`, or `ABC-123` in Linear) or an intent folder that needs re-scoping (`rescope <spec folder> #<issue>`, or `rescope <spec folder> ABC-123`)."
---

# Scope an issue with Whetstone

The request: $ARGUMENTS

Drive the `whetstone-plan` Spec Kit workflow. The workflow owns the step order and the checks; you pick the inputs,
run the interactive steps in this session with the person, and pass the person's verdicts with the verdict command.
Never do a workflow step's work yourself in its place.

The intent is the person's. Agents draft it and raise questions about it; the person writes `spec.md` and
`criticise.md`, writes the ADRs, and signs. You never write under `specs/intent/` or in an ADR folder: deny rules keep every agent from them, you
included. You run `freeze.py sign` only when the message the person typed to start this turn asks you to sign the
feature, and only as the report's `sign` command, alone, from the project root: the tool gate reads that message and
refuses the sign otherwise. An answer picked in a question dialog is no such message. When something only the intent
can settle comes up, say so in the conversation, and the person decides.

Whetstone writes `idea.md` (and, on `no spec needed`, `spec.md`) in the intent folder, the critique report under
the design folder, and the run's own state, and nothing else: it commits nothing, pushes nothing, signs nothing, and
posts nothing on GitHub or Linear.

## Stop first if

- You are one of a Whetstone run's agents: another `speckit-whetstone-*` skill gave you your task, or `$TMPDIR`
  starts with `/tmp/whet.`. Then do nothing with this skill.

## Paths

Work from the project root, the directory that holds `.specify/`, and run every command below from there. In a
repository (Mode 2) the specs and the code are both in it. In a harness (Mode 1) the root has a clone at `repo/`: the
specs live in the harness, and the code and its ADRs in `repo/`, which nothing writes.
`DRIVE` is `.specify/extensions/whetstone-plan/scripts/drive.py` and `PREMISE` is
`.specify/extensions/whetstone-plan/scripts/premise_report.py`; run each as `python3 -I -B <script> ...`.

Do not switch branches, stash or commit. If the person wants the spec on a branch of its own, they switch to it
first.

## 1. Resolve the entry point

`$ARGUMENTS` is one of:

- **`#<issue>`**: scope a new bug or feature. `ISSUE` is the issue number. Write the issue to `SPEC_FILE`, reading
  the repository from its origin: in a repository,
  `repo=$(git remote get-url origin) && gh issue view <ISSUE> --repo "$repo" --json url,title,body --jq '"\(.url)\n# \(.title)\n\n\(.body)"' > <SPEC_FILE>`;
  in a harness, from the clone's origin,
  `repo=$(git -C repo remote get-url origin) && gh issue view <ISSUE> --repo "$repo" --json url,title,body --jq '"\(.url)\n# \(.title)\n\n\(.body)"' > <SPEC_FILE>`.
  `FEATURE` is `<ISSUE>-<short name>`, and `SPEC_DIR` is `specs/intent/<ISSUE>-<short name>`, the feature's intent
  folder, picked once, here, and never changed for the run. `<short name>` is 1 to 4 words of the issue title,
  lowercased, each a run of `[a-z0-9]`, joined by single hyphens: the words that name the change. A title with no
  such word: stop before writing anything, and tell the person to retitle the issue. When the issue already has a
  folder of this form, `specs/intent/<ISSUE>-<short name>` or `specs/design/<ISSUE>-<short name>`, take its short name
  instead: a scope that stopped before its spec was written goes on there, and the run refuses an issue that has a
  spec.md. The feature's design folder is `specs/design/<FEATURE>`.
- **`rescope <spec folder> #<issue>`**: re-scope that intent folder in place; both are required. `ISSUE` is as
  above, and `SPEC_DIR` is the folder, `specs/intent/<feature>`. The folder may hold the wrong scope, so the issue is
  re-read as first stated: write it to `SPEC_FILE` with the same `gh issue view` command, then append, with the Edit
  tool, a blank line and `Open decision: …`, the decision to re-scope as this conversation states it. If the
  conversation states none, ask the person for it.

A Linear issue is given by its identifier, in upper or lower case and with no `#`, in either form: `ABC-123`, or
`rescope <spec folder> ABC-123`. `ISSUE` is then the identifier in lower case, `abc-123`, so on a new scope `SPEC_DIR`
is `specs/intent/abc-123-<short name>`; the rest of the form holds as written. `#ABC-123` is neither form: say that it
is given as `ABC-123`. In place of the `gh issue view` command, write the issue to `SPEC_FILE` with
`python3 -I -B .specify/extensions/whetstone-plan/scripts/linear_issue.py <ISSUE> > <SPEC_FILE>`, which reads it with the
person's own `LINEAR_API_KEY`. When it exits non-zero, show the person its message and stop. Only after an exit of 2,
and only when the person then names a file of their own that holds the issue, take that file as `SPEC_FILE`, and copy it
first when a rescope appends to it. Never write the issue's text yourself, from a Linear tool's answer or from memory:
the person signs it as the issue was stated.

Anything else, a folder whose parent is not `specs/intent` included: tell the person the two forms and stop. A
folder in 0.9.0's layout, `specs/<feature>`, is moved before it is scoped again: tell the person so, pointing to
the whetstone-plan README, and stop. A change with no issue yet: ask the person to open one first
(`gh issue create`, or in Linear), then scope it.

`SPEC_FILE` is a new file in your scratchpad or a fresh temporary directory. Issue and conversation text never go
into a command line.

## 2. Run it

`DRIVE` passes the inputs to `specify workflow`, and prints one JSON report: `run_id`, `status`, `step`; on a
failed step also `error`, `stderr` and `open_markers`; paused at a gate that shows a file also `show`, that file's
path; completed after `not worth doing` also `close`, the close to make and its reason; completed with an intent also
`sign`, the command the person signs it with; when the tool gate denied an agent's calls, also `denied_calls`: show
them to the person; when the gate's log could not be read, also `gate_log`, why: show it to the person; when specify itself
failed, also `specify_error`, and `DRIVE` exits non-zero. Run every `DRIVE` call, the verdict command included, in the
background if your tools allow, or with the longest timeout they allow: headless steps take up to about ten minutes
each.

1. **Start.** `python3 -I -B DRIVE start <SPEC_FILE> <ISSUE> <SPEC_DIR>` on a new scope,
   `python3 -I -B DRIVE rescope <SPEC_FILE> <ISSUE> <SPEC_DIR>` on a rescope. Note the `run_id`.
   Expect `paused` at `premise`; on a rescope of a spec, `paused` at `grill`, and the next step is 6; on a rescope
   of a folder whose spec.md says no spec is needed, `paused` at `premise`.
2. **Premise.** Write the output of `python3 -I -B PREMISE form` to
   `.whetstone/runs/<run_id>/premise-report.md`. Answer each of its questions in this session, from the
   issue and the code, each with its source. Ask the person only what the issue and the code cannot answer. Show
   the person the answers and your recommendation, and write it in `Recommendation:`. It is one of the three
   outcomes: `write the spec`, `no spec needed`, `not worth doing`. Ask the person to pick one of the three by
   name. Never ask for approve or reject at this step. Write the person's pick in `Pick:`, and for either of the
   two stop picks the question it rests on and the reason, as the form says.
3. **Premise verdict.**
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> premise "<pick>"`.
   After `write the spec`, the specify agent drafts the intent: expect `paused` at `write-spec`, with the draft in
   `show`. After either stop pick, expect `completed`. After `not worth doing`, the run names the close: tell the
   person to close the issue as not planned with that reason, and stop. After `no spec needed`, the workflow has
   written `SPEC_DIR` with idea.md and a spec.md that says no spec is needed: go to step 12, so that the person signs
   it and a later scope of the issue sees it was judged.
4. **Spec.** Show the person the draft; when it opens with `Whetstone:` notes, the agent's answer was empty or cut,
   and the notes say so. The person writes `SPEC_DIR/spec.md` from it themselves: in their editor,
   or by copying the draft there (`! cp <show> <SPEC_DIR>/spec.md` in Claude Code) and editing it. Open
   clarification markers may stay: grill settles them. Discuss it with them as they ask; never write the file.
5. **Spec verdict.** Only once the person says spec.md is written:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> spec "approve"`.
   Expect `paused` at `grill`. If the person wants to stop:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> spec "reject"`.
6. **Grill.** Invoke `/speckit-grill-me` in this session. On a rescope, give grill the open decision first: it is
   the first question. The person answers every question, by editing spec.md themselves. Do not answer for the
   person, and do not edit the spec.
7. **Grill verdict.** Only after grill finished:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> grill "approve"`.
   Expect `paused` at `review-critique`. If the person wants to stop:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> grill "reject"`.
8. **Critique review.** Read the report's `show` file and show the person its findings. The person folds each
   finding they accept into `criticise.md` (the edge cases the intent must hold under) and `spec.md`, themselves.
9. **Critique verdict.** Only when the person approves:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> critique "approve"`.
   Expect `paused` at `review-adrs`, or `completed` when the planner config lists no ADR folder. If the person
   rejects:
   `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> critique "reject"`.
10. **ADR review.** Read the report's `show` file and show the person each decision the intent needs that no ADR
    makes, and any `Whetstone:` note before them: it says when the answer was empty, cut or not in the form asked,
    and then the list may be incomplete. The person writes each ADR they agree is needed, through the repository's
    own pull-request process (in a harness, the repository in `repo/`), and lands it before they sign: the sign-off
    pins the ADRs at the code repository's HEAD. What changes the intent, they fold into spec.md themselves.
    Whetstone writes no ADR.
11. **ADR verdict.** Only when the person approves:
    `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> adrs "approve"`.
    Expect `completed`. If the person rejects:
    `python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict <run_id> adrs "reject"`.
12. **Done.** When the report says `completed` with `sign`, the intent is in the working tree, unsigned, and
    nothing is committed. The run has removed the `.specify/feature.json` it wrote for grill. End with
    `Intent folder: <SPEC_DIR>` and tell the person:
    - to read the intent, stage it (`git add <SPEC_DIR>`: `sign` signs what is staged), and sign it once the ADRs
      it needs have landed: the report's `sign` command, from the project root. They type `sign <FEATURE>` as their
      message and you run it, or they run it themselves, with `!` in front of it in Claude Code, or in a terminal;
    - to commit the folder with its FREEZE themselves: in a repository through a spec pull request, in a harness
      in the harness;
    - that the design is planned from the signed intent, with `/speckit-whetstone-plan-design`.

A verdict is the person's decision. Never pass `approve`, or a premise pick, without the person saying so in this
session. The verdict command takes only the gate the run is paused at and one of that gate's options. Claude Code
asks the person before it runs: if they decline, ask them what they want. Never reword the verdict command, never run
`specify workflow` yourself, and never pass a verdict any other way: `resume` takes no input.

## Stops

`DRIVE` or the verdict command exiting non-zero, or a report other than the one the step expects: show the person
the message or the report (`stderr` included) and stop. When `DRIVE start` names a run that already scopes the folder,
show the person the message and ask which they want. To go on with that run, take its run id as `<run_id>` and go to
step 4, with the draft it names as `<show>`, or to step 5 when the message says spec.md is there. To start over, pass
that run's `reject`, then start again or rescope, as the message says. The other exceptions, each resumed with
`python3 -I -B DRIVE resume <run_id>`:
- `step: preflight`, with `stderr` lines that each name a Next step: show them to the person. The person takes
  each step, not you; resume only once they say it is done.
- `step: premise-report`, with `stderr` lines that each name a Next step: complete the report as they say. An
  answer only the person has is the person's to give.
- `step: write-no-spec` or `write-idea`, with a `stderr` line that names a Next step: show the person the message.
  When it names a path to clear or make writable, the person does that, not you; resume only once they say it is
  done. When it names `premise_report.py check`, complete the report as it says. When it
  names a spec.md it kept, ask the person which they want: to go on from it, as the message says, and then leave this
  run and rescope the folder; or to move it out of the folder themselves, and then resume.
- `step: intent-written`, `intent-after-grill`, `intent-after-critique` or `intent-after-adrs`, with `stderr`
  lines that each name a Next step: show them to the person, who fixes the intent themselves; resume only once they
  say it is done. `open_markers: true` goes back to step 6 first: the person settles each marker with grill.
- `step: lane-draft`, `lane-critique` or `lane-adrs`: an agent changed something outside what its step may change,
  each path named in `stderr`. Show the person the paths. The person decides whether to undo them; resume only once
  they say so. Advise planning in a checkout nobody edits during a run.

`DRIVE resume` exiting with `stopped:` means the run's last resumes keep failing (3 in a row at one step, or 20 in
the run). That guards against a loop, not against tampering. Show the person the message and the last report, and
stop. Only when the person says to go on: `python3 -I -B DRIVE resume <run_id> --after-person`.

A run that is rejected or fails leaves whatever its steps wrote in the working tree; `git status` shows it.

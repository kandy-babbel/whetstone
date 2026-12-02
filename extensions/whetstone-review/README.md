# whetstone-review

The review step of Whetstone. Claude Code runs pr-review-toolkit's
`/pr-review-toolkit:review-pr` on the change, and `reviewer.md` tells it how to
answer: the findings as one JSON document, on its standard output. The workflow's
`fetch` step takes that answer from the run state into
`.review/current/findings.json`.

pr-review-toolkit chooses which of its agents to run from the diff. Whetstone
asks for every applicable review except code-simplifier, on the diff `setup`
recorded in `.review/current/diff.patch`, not on one the agent computes, and
against the repository's conventions `setup` copied to
`.review/current/conventions/` (its `CLAUDE.md` files and `.claude/rules/` at the
base commit; the agents run with `CLAUDE.md` excluded, so the branch's own version
is never their instructions). When `setup` bound a spec, the review also grades
the change against it: the intent and the ADRs it was signed with, and the design,
copied to `.review/current/spec/` from a commit already approved. A departure from
the intent or an ADR is a `goal-alignment` finding, Important; work no task of the
design covers is a `scope` finding, Minor. The repository is read-only for the agent.
In the harness layout it is the clone under `repo/`; the agent reports paths
relative to it.

## Contract

- **Reads:** `.review/base`, `.review/round`, `.review/current/diff.patch`,
  `pr-files.txt`, `conventions.txt` and the files under `conventions/`,
  `spec.json` and the files under `spec/`, earlier
  runs' ledgers under `.review/previous/` (runs of this branch, so it does not
  report dismissed findings again).
- **Writes:** `.review/current/findings.json`
  (`whetstone-core/schemas/findings.schema.json`). `head` must be the `HEAD`
  `setup` recorded and `files_reviewed` the change's whole file list, or the core
  refuses the review. Severity maps from the review summary: Critical Issues →
  `Critical`, Important Issues → `Important`, Suggestions → `Minor`. Only Critical
  and Important findings are acted on.

## Use on its own

```bash
specify workflow run whetstone-review
```

The workflow `whetstone-review` runs the review, takes the answer, then validates
the file with whetstone-core. It expects `.review/` set up by `whetstone.py setup`,
and the lockdown the repository README describes.

## Requirements

Claude Code with the `pr-review-toolkit` plugin enabled; whetstone-core.

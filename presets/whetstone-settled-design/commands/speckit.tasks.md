---
description: Generate an actionable, dependency-ordered tasks.md for the feature based on available design artifacts.
strategy: append
---

## A design folder

> **When FEATURE_DIR is under `specs/design/`, this section supersedes the Outline's steps 1 to 4 and the Task
> Generation Rules where they differ.**

FEATURE_DIR is then a feature's design folder, and the feature's intent is `specs/intent/<feature>/`, where
`<feature>` is FEATURE_DIR's last part. A design folder holds no spec.md:

- **Setup**: `setup-tasks.sh` stops when FEATURE_DIR has no spec.md. Run
  `.specify/scripts/bash/check-prerequisites.sh --json --template tasks-template` from the repo root instead, and
  parse FEATURE_DIR, AVAILABLE_DOCS and TEMPLATE_CONTENT, which stands for TASKS_TEMPLATE_CONTENT.
- **User stories**: take them from plan.md's `## User stories`, in their order, with the requirements each builds,
  from requirements.md. Read the intent's spec.md for its acceptance scenarios and success criteria. The intent is
  signed and read-only: write nothing under `specs/intent/`.
- **One story, one pull request**: every task carries the label of the one story whose pull request does it,
  `[US<n>]`, setup, foundational and polish tasks included. Put each such task in the first story that needs it, and
  group the phases by story.
- Write tasks.md in FEATURE_DIR, and no other file.

## A harness

When the project root has a clone at `repo/`, that clone is the codebase. Read the code there and write nothing
there. Write every path relative to that repository, without `repo/`.

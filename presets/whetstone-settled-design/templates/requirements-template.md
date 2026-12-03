# Requirements: [FEATURE NAME]

**Feature**: `[###-feature-name]` | **Intent**: `specs/intent/[###-feature-name]/spec.md`, as its FREEZE signs it

<!--
  The design tier's functional requirements, written by the planner from the frozen intent. A requirement says what
  the system must do; plan.md says how.

  Each requirement ends with `Serves:` and every item of the intent it serves, joined by `, `:
  - an acceptance scenario, by its id: `AS-001`;
  - a success criterion, by its id: `SC-001`;
  - an ADR, as `ADR ` and its path in the repository the work is on: `ADR docs/adr/0007-short-title.md`.
  A requirement that serves nothing in the intent does not belong here: raise it with the person, who decides
  whether the intent changes.

  Number the requirements from FR-001 and never renumber one: the stories in plan.md and the tasks in tasks.md
  cite them.
-->

## Functional requirements

- **FR-001**: The system MUST [specific capability]. Serves: AS-001, SC-001
- **FR-002**: The system MUST [specific capability]. Serves: AS-002
- **FR-003**: The system MUST [specific capability]. Serves: ADR docs/adr/[NNNN-short-title].md

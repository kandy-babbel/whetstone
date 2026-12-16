# Intent: [FEATURE NAME]

**Feature**: `[###-feature-name]` | **Issue**: [ISSUE] | **Created**: [DATE]

<!--
  The intent tier: what must be true once the change is done. A person writes it and signs it with FREEZE; every
  agent reads it and none may write it. It holds no functional requirements, no design and no root cause: the
  planner writes those in specs/design/<feature>/, and each traces back to an id here.

  Write the issue as its tracker does: `#123` on GitHub, `ABC-123` in Linear.

  Number each list from 001 in the order written. Once FREEZE is signed, never renumber an id or reuse one: the
  design tier cites them.
-->

## Acceptance scenarios

<!--
  ACTION REQUIRED: One scenario per behaviour the change must have, each testable on its own. Say what a user or a
  caller observes, never how the code does it.
-->

- **AS-001**: **Given** [initial state], **When** [action], **Then** [observable outcome]
- **AS-002**: **Given** [initial state], **When** [action], **Then** [observable outcome]

## Success criteria

<!--
  ACTION REQUIRED: Measurable outcomes, independent of any technology, each one checkable once the change is done.
-->

- **SC-001**: [Measurable outcome, e.g., "Every rejected payment leaves its order unpaid"]
- **SC-002**: [Measurable outcome]

## Non-goals

<!--
  ACTION REQUIRED: What this change will not do, though a reader might expect it to, and why. A design or a change
  that does any of it breaks the intent.
-->

- [What is out of scope, and why]

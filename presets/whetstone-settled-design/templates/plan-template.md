## User stories

<!--
  ACTION REQUIRED: Split the work into user stories. One story is one pull request: it is built, reviewed and merged
  on its own, and leaves the system working. Number them from US1 in the order they land, and never renumber one:
  tasks.md labels each task with its story.

  Each story is a `### US<n>: <title>` heading, then one `- **Requirements**:` line listing every requirement of
  requirements.md its pull request builds, joined by `, `, then what it delivers. Every requirement is built by a
  story.
-->

### US1: [Title]

- **Requirements**: FR-001, FR-002

[What the pull request delivers, and how it is tested on its own]

## Mechanisms

<!--
  ACTION REQUIRED: List every mechanism this plan builds or changes, one `- <mechanism>: R<n>` bullet
  each, citing the research.md decision that settled it.

  research.md opens with the root cause, then the decisions, as below. Each cited decision is a research.md section
  with the three fields filled in. Other fields, such as alternatives considered, may follow them. When no existing
  tool fits, Existing tools reads `None fit. Looked at: <where you looked>`.

  The root cause: for an issue that reports no wrong behaviour, the section is the one line
  `Not a defect report.` and nothing else. For an issue that reports wrong behaviour, read the code before writing
  anything there, then open with the `Observed:` line. It names the failing test, the log line or the reproduction
  the trace is anchored to; when nothing was seen, it reads
  `Observed: nothing; this trace is a hypothesis from reading the code.` Write that sentence as it is: a reader
  decides from this one line how far to trust the rest. Then the mechanism, and the module where the wrong decision
  is made, which is seldom where it was seen; the other callers that reach that module, each marked verified (it was
  run and seen) or predicted (it was read); what was examined and ruled out; and, as a separate list, what was not
  investigated. A branch that only looked unrelated was not ruled out.

    ## Root cause

    Observed: [the failing test, log line or reproduction this trace is anchored to]

    [The mechanism, and the module where the wrong decision is made]

    - **Other callers**: [caller] (verified | predicted)
    - **Examined and ruled out**: [what, and why it cannot produce the behaviour]
    - **Not investigated**: [what]

    ## R1: [Title]

    - **Decision**: [What was chosen]
    - **Rationale**: [Why it was chosen]
    - **Existing tools**: [The existing tools looked at, and why each fits or does not]
-->

- [Mechanism]: R1

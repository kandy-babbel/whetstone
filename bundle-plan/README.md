# Whetstone: planner (`whetstone-planner`)

Scopes a GitHub or Linear issue's intent with you before it is designed and built. It first asks
whether the issue is worth a spec at all. Then an agent drafts the intent, you write
it, grill and a critique raise questions you settle, and an agent names the decisions
no ADR makes. You sign the intent with `freeze.py sign`. Then it plans the design
with you: requirements, research and plan, and tasks, each traced to the intent. A
check stands between each step and the next. Planning commits, pushes, signs and posts
nothing.

From the release after 0.11.1 on, once you have committed the design, a builder agent builds one story of it at a time, in
a clone of its own outside the project. Whetstone checks what it changed and commits it in
that clone. You bring the branch over, review it and push it yourself.

This bundle installs apart from Whetstone's review (the `whetstone` bundle). It
installs in the repository you plan in (`sh install.sh --plan`, specs in its
`specs/`), or in a harness around a clone of a repository you may not change
(`sh install.sh --plan --harness <repository> [dir]`, specs in the harness's
`specs/`). The review may run on another machine; the two can also share a repository
or a harness.

| Component | Kind | |
|---|---|---|
| `whetstone-plan` | extension | the checks, `drive.py`, `freeze.py`, `lane.py`, `intent.py`, `design.py`, the tool gate (`gate.py`), the planner config (`adr_folders`, the gate's stop limits), and the `/speckit-whetstone-plan-scope` and `/speckit-whetstone-plan-design` skills |
| `whetstone-build` | extension, from the release after 0.11.1 on | `build.py`, which runs the builder and the root-cause agent in a story's clone and checks and commits their work, and the `/speckit-whetstone-build-story` skill; uses `whetstone-plan`'s scripts, gate and config |
| `whetstone-plan` | workflow | Intent mode: premise → draft → spec → grill → critique → ADR check |
| `whetstone-design` | workflow | Design mode, once the intent is signed: requirements → plan → tasks, each checked for its trace to the intent |
| `whetstone-settled-design` | preset | the intent and requirements templates, the spec and plan sections the checks read, and the tasks section for a design folder; applies to every `/speckit-specify`, `/speckit-plan` and `/speckit-tasks` in the project |

`install.sh --plan` also takes `--adr-folder <path>`, repeatable, for the folders
that hold the repository's ADRs (default `docs/adr`), and writes ask and deny rules
and the tool gate's hook for your own sessions to `.claude/settings.local.json`,
which git ignores; the hook runs a copy of the gate kept outside the project (the
repository README's
[settings section](../README.md#what-whetstone-requires-of-your-own-settings)).
Every run, and every session there, needs `TYPESAFE_API_KEY`: the gate asks the
Decision API at api.typesafe.ai about each tool call an agent makes, and each one
your sessions make there but those that only read. The
planner's Intent mode needs the community `grill` and `critique` extensions, which
you vet and install yourself; Design mode and the builder need neither. The builder runs
the repository's tests and installs its dependencies, with your rights and no sandbox.
Details: [`extensions/whetstone-plan/README.md`](../extensions/whetstone-plan/README.md) and
[`extensions/whetstone-build/README.md`](../extensions/whetstone-build/README.md).

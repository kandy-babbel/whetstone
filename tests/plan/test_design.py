"""design.py: whether a feature can be designed, and the checks of its design after each step that writes it: every
requirement cites the intent, every story its requirements, every task its story, and every acceptance scenario is
covered by a task.

Each case writes a throwaway project and checks it from the project root, as a workflow step does.
"""
import contextlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import PY, SCRIPTS

import design
import intent

SCRIPT = SCRIPTS / "design.py"
FEATURE = "7-demo"
INTENT = Path("specs/intent") / FEATURE
DESIGN = Path("specs/design") / FEATURE
ADR = "docs/adr/0001-store.md"
SPEC = ("# Intent: Demo\n\n"
        "## Acceptance scenarios\n\n"
        "- **AS-001**: **Given** a paid order, **When** its payment is refunded, **Then** the order reads unpaid\n"
        "- **AS-002**: **Given** a refund, **When** the service restarts, **Then** the refund is still there\n\n"
        "## Success criteria\n\n"
        "- **SC-001**: Every refunded payment leaves its order unpaid\n\n"
        "## Non-goals\n\n"
        "- Partial refunds: a later issue.\n")
# What design.py reads of a FREEZE: the ADRs it pins, by their paths in the code repository.
FREEZE = {"schema": "whetstone.freeze/1", "feature": FEATURE, "intent": {},
          "adr": {"root": ".", "commit": "0" * 40, "folders": ["docs/adr"], "files": {ADR: "0" * 64}}}
REQUIREMENTS = ("# Requirements: Demo\n\n"
                "<!-- each requirement cites what it serves -->\n\n"
                "## Functional requirements\n\n"
                "- **FR-001**: The system MUST mark a refunded order unpaid. Serves: AS-001, SC-001\n"
                "- **FR-002**: The system MUST keep each refund in the store the ADR names, across\n"
                f"  restarts. Serves: AS-002, ADR {ADR}\n")
PLAN = ("# Implementation Plan: Demo\n\n"
        "## Summary\n\nA refund flips its order.\n\n"
        "## User stories\n\n"
        "<!-- one story is one pull request -->\n\n"
        "### US1: A refund marks its order unpaid\n\n"
        "- **Requirements**: FR-001\n\n"
        "Refund a paid order and read it.\n\n"
        "### US2: Refunds survive a restart\n\n"
        "- **Requirements**: FR-002\n\n"
        "## Mechanisms\n\n"
        "- Refund hook: R1\n")
RESEARCH = ("# Research\n\n"
            "## Root cause\n\n"
            "Not a defect report.\n\n"
            "## R1: Refund hook\n\n"
            "- **Decision**: a hook on refund.\n"
            "- **Rationale**: it sees every refund.\n"
            "- **Existing tools**: None fit. Looked at: the payment library.\n")
TASKS = ("# Tasks: Demo\n\n"
         "## Phase 1: User Story 1\n\n"
         "- [ ] T001 [US1] Add the refund hook in src/refund.py\n"
         "- [x] T002 [P] [US1] Test it in tests/test_refund.py\n\n"
         "```text\n- [ ] an example, not a task\n```\n\n"
         "## Phase 2: User Story 2\n\n"
         "- [ ] T003 [US2] Keep refunds in src/store.py\n")
FILES = {"requirements.md": REQUIREMENTS, "plan.md": PLAN, "research.md": RESEARCH, "tasks.md": TASKS}


class Project(unittest.TestCase):
    """A project with a signed intent and its whole design, in a temporary folder the test runs in."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write(INTENT / "spec.md", SPEC)
        self.write(INTENT / "FREEZE", json.dumps(FREEZE))
        for name, text in FILES.items():
            self.write(DESIGN / name, text)
        here = contextlib.chdir(self.root)
        here.__enter__()
        self.addCleanup(here.__exit__, None, None, None)

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text)

    def edit(self, name, old, new):
        path = self.root / DESIGN / name
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new))

    def problems(self, stage="tasks", settled=False):
        return design.problems(FEATURE, stage, settled)

    def assert_one(self, *said, stage="tasks"):
        found = self.problems(stage)
        self.assertEqual(len(found), 1, found)
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, found[0])
        return found[0]


class Traced(Project):
    def test_a_design_that_traces_passes_every_stage_written_and_settled(self):
        for stage in design.STAGES:
            for settled in (False, True):
                with self.subTest(stage=stage, settled=settled):
                    self.assertEqual(self.problems(stage, settled), [])

    def test_each_stage_reads_only_the_files_written_by_then(self):
        (self.root / DESIGN / "tasks.md").unlink()
        self.assertEqual(self.problems("plan"), [])
        for name in ("plan.md", "research.md"):
            (self.root / DESIGN / name).unlink()
        self.assertEqual(self.problems("requirements"), [])


class Requirements(Project):
    """Every requirement cites a scenario, a criterion or a pinned ADR that exists; every scenario is served."""

    def test_no_requirements_md_names_the_template(self):
        (self.root / DESIGN / "requirements.md").unlink()
        self.assert_one("there is no", "requirements.md", "resolve-template.sh requirements-template",
                        stage="requirements")

    def test_a_requirement_that_cites_nothing_is_named(self):
        self.edit("requirements.md", ". Serves: AS-001, SC-001", ".")
        found = self.problems("requirements")
        self.assertIn("FR-001 cites nothing it serves", found[0])
        self.assertIn("AS-001 is served by no requirement", found[1])
        self.assertEqual(len(found), 2, found)

    def test_a_cite_the_intent_does_not_give_is_named(self):
        self.edit("requirements.md", "Serves: AS-001, SC-001", "Serves: AS-001, SC-009")
        self.assert_one("FR-001 cites SC-009, which the intent's spec.md does not give", stage="requirements")

    def test_an_adr_cite_must_be_one_freeze_pins_by_its_path_in_the_repository(self):
        for cite in ("ADR docs/adr/0002-cache.md", f"ADR repo/{ADR}", "ADR 0001-store.md"):
            with self.subTest(cite=cite):
                self.write(DESIGN / "requirements.md", REQUIREMENTS.replace(f"ADR {ADR}", cite))
                self.assert_one(f"cites `{cite}`, which is not an ADR the intent's FREEZE pins", "without `repo/`",
                                stage="requirements")

    def test_a_cite_in_no_form_is_named(self):
        self.edit("requirements.md", "Serves: AS-001, SC-001", "Serves: AS-001, the issue")
        self.assert_one("cites `the issue`, which is neither", stage="requirements")

    def test_an_item_without_its_id_or_an_id_given_twice_is_named(self):
        self.edit("requirements.md", "- **FR-002**:", "- FR-002:")
        self.assertIn("does not open with its own `**FR-<nnn>**` id", self.problems("requirements")[0])
        self.write(DESIGN / "requirements.md", REQUIREMENTS.replace("- **FR-002**:", "- **FR-001**:"))
        self.assertIn("gives the id FR-001 more than once", self.problems("requirements")[0])

    def test_a_scenario_no_requirement_serves_is_named(self):
        self.edit("requirements.md", "Serves: AS-002, ADR", "Serves: SC-001, ADR")
        self.assert_one("AS-002 is served by no requirement", stage="requirements")

    def test_a_missing_or_doubled_section_or_a_template_placeholder_is_named(self):
        self.edit("requirements.md", "## Functional requirements", "## Requirements")
        self.assert_one("has no `## Functional requirements` section", stage="requirements")
        self.write(DESIGN / "requirements.md", REQUIREMENTS + "\n## Functional requirements\n\n- **FR-003**: x.\n")
        self.assert_one("has 2 `## Functional requirements` sections", stage="requirements")
        self.write(DESIGN / "requirements.md", REQUIREMENTS.replace("mark a refunded order unpaid",
                                                                    "[specific capability]"))
        self.assert_one("still holds the template's `[specific capability]`", stage="requirements")

    def test_an_intent_with_no_spec_or_a_freeze_it_cannot_read_stops_the_check(self):
        (self.root / INTENT / "FREEZE").write_text("{}")
        with self.assertRaises(design.Stop) as stop:
            self.problems("requirements")
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("freeze.py check 7-demo", str(stop.exception))
        (self.root / INTENT / "spec.md").unlink()
        with self.assertRaises(design.Stop) as stop:
            self.problems("requirements")
        self.assertEqual(stop.exception.code, 2)


class Stories(Project):
    """plan.md's stories each cite the requirements they build; every requirement is built by a story."""

    def test_a_story_without_its_requirements_line_is_named(self):
        self.edit("plan.md", "- **Requirements**: FR-002\n", "")
        found = self.problems("plan")
        self.assertIn("US2 has no `- **Requirements**:` line", found[0])
        self.assertIn("FR-002 is built by no story", found[1])
        self.assertEqual(len(found), 2, found)

    def test_a_story_citing_a_requirement_requirements_md_lacks_is_named(self):
        self.edit("plan.md", "- **Requirements**: FR-002", "- **Requirements**: FR-002, FR-009")
        self.assert_one("US2 cites `FR-009`, which requirements.md does not give", stage="plan")

    def test_a_requirement_no_story_builds_is_named(self):
        self.edit("requirements.md", f"ADR {ADR}\n", f"ADR {ADR}\n- **FR-003**: The system MUST log it. "
                                                       "Serves: SC-001\n")
        self.assert_one("FR-003 is built by no story", stage="plan")

    def test_a_heading_that_is_no_story_or_a_story_given_twice_is_named(self):
        self.edit("plan.md", "### US2: Refunds survive a restart", "### Story 2: Refunds survive a restart")
        self.assertIn("which is not a `### US<n>: <title>` heading", self.problems("plan")[0])
        self.write(DESIGN / "plan.md", PLAN.replace("### US2:", "### US1:"))
        self.assertIn("gives the story US1 more than once", self.problems("plan")[0])

    def test_a_plan_without_stories_is_named(self):
        self.write(DESIGN / "plan.md", PLAN.replace("## User stories", "## Stories"))
        self.assert_one("has no `## User stories` section", "resolve-template.sh plan-template", stage="plan")

    def test_the_settled_design_and_the_root_cause_are_checked_with_the_plan(self):
        self.edit("plan.md", "- Refund hook: R1", "- Refund hook: R2")
        self.assert_one("cites R2", stage="plan")
        self.write(DESIGN / "plan.md", PLAN)
        self.edit("research.md", "## Root cause\n\nNot a defect report.\n\n", "")
        self.assert_one("research.md`: it has no `## Root cause` section", stage="plan")
        (self.root / DESIGN / "research.md").unlink()
        self.assertTrue(any("there is no `specs/design/7-demo/research.md`" in p for p in self.problems("plan")))


class Tasks(Project):
    """Every task carries one story's label, every story has a task, and every scenario is covered."""

    def test_a_task_with_no_story_label_or_two_is_named(self):
        for label, said in (("", "carries no story label"), ("[US1] [US2] ", "carries US1, US2")):
            with self.subTest(label=label):
                self.write(DESIGN / "tasks.md", TASKS.replace("T001 [US1] ", f"T001 {label}"))
                self.assert_one(f"T001 {said}", "setup and polish go in the first story that needs them")

    def test_a_task_of_a_story_plan_md_lacks_is_named(self):
        self.edit("tasks.md", "T001 [US1]", "T001 [US7]")
        self.assert_one("T001 is labelled US7, a story plan.md does not give")

    def test_a_story_without_a_task_leaves_its_scenarios_uncovered(self):
        self.edit("tasks.md", "- [ ] T003 [US2] Keep refunds in src/store.py\n", "")
        found = self.problems()
        self.assertIn("US2 has no task", found[0])
        self.assertIn("AS-002 is covered by no task", found[1])
        self.assertEqual(len(found), 2, found)

    def test_a_line_not_in_the_task_format_is_named_and_an_example_in_a_fence_is_not(self):
        self.edit("tasks.md", "- [ ] T003 [US2]", "- [ ] [US2]")
        found = self.problems()
        self.assertIn("is not a task as Spec Kit writes one", found[0])

    def test_a_task_id_given_twice_is_named(self):
        self.edit("tasks.md", "T002 [P]", "T001 [P]")
        self.assert_one("gives the task T001 more than once")

    def test_no_tasks_md_or_no_task_in_it_is_named_once(self):
        self.write(DESIGN / "tasks.md", "# Tasks\n\nNothing yet.\n")
        self.assert_one("there is no task in")
        (self.root / DESIGN / "tasks.md").unlink()
        self.assert_one("there is no task in")


class Markers(Project):
    """Open clarification markers may stay for the person at the gate; the check after it refuses them."""

    def test_written_passes_a_marker_and_check_names_it_in_the_stages_files(self):
        self.edit("plan.md", "A refund flips its order.", "[NEEDS CLARIFICATION: which store?]")
        self.assertEqual(self.problems("plan"), [])
        self.assertEqual(self.problems("requirements", settled=True), [])
        [found] = self.problems("plan", settled=True)
        self.assertIn(f"{intent.OPEN_MARKERS} in `specs/design/7-demo/plan.md`, line 5", found)
        self.assertIn("Next step:", found)


class MountPaths(Project):
    """In a harness every path in the design is relative to the repository, never written from the harness."""

    def harness(self):
        (self.root / "repo").mkdir()

    def test_in_a_harness_a_path_from_the_harness_is_named_in_any_design_file(self):
        self.harness()
        for name, line in (("tasks.md", "- [ ] T004 [US1] Edit repo/src/refund.py\n"),
                           ("research.md", "See `./repo/src/store.py`.\n"), ("quickstart.md", "cd repo/ && make\n")):
            with self.subTest(name=name):
                path = self.root / DESIGN / name
                before = path.read_text() if path.exists() else ""
                path.write_text(before + line)
                self.assert_one(f"`specs/design/7-demo/{name}` line", "without `repo/`")
                path.write_text(before)

    def test_another_path_that_ends_in_repo_and_the_critiques_pass(self):
        self.harness()
        self.edit("research.md", "Looked at: the payment library.",
                  "Looked at: https://github.test/acme/repo/issues and my-repo/x and src/repo/y.")
        self.write(DESIGN / "critiques" / "critique-1.md", "repo/src/x.py is read\n")
        self.assertEqual(self.problems(), [])

    def test_outside_a_harness_nothing_is_named(self):
        self.edit("research.md", "Looked at: the payment library.", "Looked at: repo/x.")
        self.assertEqual(self.problems(), [])


class Ready(Project):
    """A feature can be designed when it has an intent of its own, not a no-spec one, and nothing else of its issue is
    in the way."""

    def ready(self):
        return design.ready(FEATURE)

    def assert_refused(self, *said):
        found = self.ready()
        self.assertEqual(len(found), 1, found)
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, found[0])

    def test_a_feature_with_an_intent_is_ready_with_or_without_a_design_folder(self):
        self.assertEqual(self.ready(), [])
        for path in sorted((self.root / DESIGN).iterdir()):
            path.unlink()
        (self.root / DESIGN).rmdir()
        self.assertEqual(self.ready(), [])

    def test_no_intent_names_the_scope(self):
        (self.root / INTENT / "spec.md").unlink()
        self.assert_refused("no intent to design from", "/speckit-whetstone-plan-scope #7")

    def test_a_linear_feature_names_its_issue_as_linear_writes_it(self):
        found = design.ready("abc-7-demo")
        self.assertEqual(len(found), 1, found)
        self.assertIn("/speckit-whetstone-plan-scope ABC-7`", found[0])

    def test_a_linear_feature_is_ready_beside_another_issue_of_its_team_and_not_beside_a_second_of_its_own(self):
        for feature in ("abc-7-demo", "abc-8-other"):
            self.write(Path("specs/intent") / feature / "spec.md", SPEC)
        self.assertEqual(design.ready("abc-7-demo"), [])
        self.write(Path("specs/intent/abc-8-other/spec.md"), "# No spec needed\n")
        self.assertIn("rescope specs/intent/abc-8-other ABC-8`", design.ready("abc-8-other")[0])
        self.write(Path("specs/intent/abc-7-two/spec.md"), SPEC)
        [found] = design.ready("abc-7-demo")
        self.assertIn("issue ABC-7 has other spec folders", found)
        self.assertIn("`specs/intent/abc-7-two`", found)

    def test_a_no_spec_intent_names_the_rescope(self):
        self.write(INTENT / "spec.md", "# No spec needed\n\nThe premise found that this issue needs no spec.\n")
        self.assert_refused("nothing to design", "rescope specs/intent/7-demo #7")

    def test_another_folder_of_the_issue_is_named(self):
        for other in ("specs/intent/7-other", "specs/design/7-other", "specs/7-old"):
            with self.subTest(other=other):
                (self.root / other).mkdir(parents=True)
                self.assert_refused(f"`{other}`", "keep one feature for the issue")
                (self.root / other).rmdir()

    def test_a_design_folder_that_is_a_file_or_a_link_is_named(self):
        moved = self.root / "elsewhere"
        (self.root / DESIGN).rename(moved)
        (self.root / DESIGN).symlink_to(moved)
        self.assert_refused("is a link")
        (self.root / DESIGN).unlink()
        (self.root / DESIGN).write_text("x")
        self.assert_refused("is not a folder")

    def test_a_name_that_is_no_feature_cannot_be_checked(self):
        for name in ("7_demo", "specs/intent/7-demo", "07-demo"):
            with self.subTest(name=name), self.assertRaises(design.Stop) as stop:
                design.ready(name)
            self.assertEqual(stop.exception.code, 2)


class Cli(Project):
    def run_cli(self, *args):
        return subprocess.run([*PY, str(SCRIPT), *args], cwd=self.root, capture_output=True, text=True, check=False,
                              env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})

    def test_a_design_that_traces_exits_0_with_nothing_said(self):
        for args in (("ready", FEATURE), ("written", FEATURE, "tasks"), ("check", FEATURE, "tasks")):
            with self.subTest(args=args):
                done = self.run_cli(*args)
                self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_each_problem_is_one_line_naming_its_next_step_and_exits_1(self):
        self.edit("tasks.md", "T001 [US1]", "T001")
        self.edit("requirements.md", "Serves: AS-001, SC-001", "Serves: AS-001, SC-009")
        done = self.run_cli("written", FEATURE, "tasks")
        self.assertEqual(done.returncode, 1)
        lines = done.stderr.strip().splitlines()
        self.assertEqual(len(lines), 2, done.stderr)
        self.assertTrue(all("Next step:" in line for line in lines), lines)

    def test_a_check_that_cannot_run_exits_2_naming_its_next_step(self):
        (self.root / INTENT / "FREEZE").unlink()
        for args in (("written", FEATURE, "tasks"), ("written", "7_demo", "plan"), ("written", FEATURE, "build"),
                     ("ready",)):
            with self.subTest(args=args):
                done = self.run_cli(*args)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertEqual(len(done.stderr.strip().splitlines()), 1, done.stderr)
                self.assertIn("Next step:", done.stderr)


if __name__ == "__main__":
    unittest.main()

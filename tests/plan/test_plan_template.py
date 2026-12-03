"""The settled-design preset teaches the formats whetstone-plan's checks read; these pin each format to its check."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from paths import PRESET

import design
import premise_report
import rootcause
import settled_design


def setUpModule():
    """A new Claude Code Spec Kit project with the preset installed from this repository's source."""
    global PROJECT
    PROJECT = tempfile.TemporaryDirectory()
    subprocess.run(["specify", "init", "--here", "--integration", "claude", "--script", "sh", "--ignore-agent-tools",
                    "--force"], cwd=PROJECT.name, check=True, capture_output=True, text=True)
    subprocess.run(["specify", "preset", "add", "--dev", str(PRESET)], cwd=PROJECT.name, check=True,
                   capture_output=True, text=True)


def tearDownModule():
    PROJECT.cleanup()


def composed_plan() -> str:
    """plan.md as speckit.plan's setup script writes it."""
    root = Path(PROJECT.name)
    feature = root / "specs" / "7-demo"
    feature.mkdir(parents=True, exist_ok=True)
    (feature / "spec.md").write_text("# Spec\n")
    (root / ".specify" / "feature.json").write_text(json.dumps({"feature_directory": str(feature)}))
    subprocess.run(["bash", ".specify/scripts/bash/setup-plan.sh", "--json"], cwd=root, check=True,
                   capture_output=True, text=True)
    return (feature / "plan.md").read_text()


def composed(name: str) -> str:
    """A template as Spec Kit resolves it."""
    return subprocess.run(["bash", ".specify/scripts/bash/resolve-template.sh", name], cwd=PROJECT.name,
                          check=True, capture_output=True, text=True).stdout


def composed_spec_template() -> str:
    """The spec template as speckit.specify resolves it."""
    return composed("spec-template")


def headings(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("## ")]


# An intent item's id, and what a requirement's `Serves:` cites: an intent id, or an ADR by its path.
INTENT_ID = re.compile(r"^- \*\*(?P<id>(?:AS|SC)-[0-9]{3})\*\*: ", re.MULTILINE)
REQUIREMENT = re.compile(r"^- \*\*FR-[0-9]{3}\*\*: .+\. Serves: (?P<cites>.+)$")
CITE = re.compile(r"(?:AS|SC)-[0-9]{3}|ADR [^\s,]+\.md")


def installed_skill_carries(command: str) -> bool:
    addition = (PRESET / "commands" / f"{command}.md").read_text().split("---\n", 2)[2].strip()
    skill = Path(PROJECT.name) / ".claude" / "skills" / command.replace(".", "-") / "SKILL.md"
    return skill.read_text().rstrip().endswith(addition)


class SpecTemplate(unittest.TestCase):
    def test_the_composed_spec_template_ends_with_the_premise_section_and_asks_for_no_root_cause(self):
        """The root cause is the planner's analysis: it opens the design's research.md."""
        headings = [line for line in composed_spec_template().splitlines() if line.startswith("## ")]
        self.assertEqual(headings[-1], "## Why this is worth doing")
        self.assertIn("## Requirements *(mandatory)*", headings)
        self.assertNotIn(rootcause.HEADING, composed_spec_template())

    def test_the_template_asks_for_the_reports_questions_under_its_headings(self):
        asked = [line[4:] for line in composed_spec_template().splitlines() if line.startswith("### ")
                 and line[4:] in premise_report.QUESTIONS]
        self.assertEqual(asked, list(premise_report.QUESTIONS))

    def test_the_template_as_shipped_fails_the_premise_check_and_passes_it_once_filled(self):
        template = composed_spec_template()
        self.assertEqual(len(premise_report.spec_problems(template)), 2 * len(premise_report.QUESTIONS))
        filled = re.sub(r"^(Answer|Source): \[.*\]$",
                        lambda line: f"{line[1]}: {'code: scripts/gate.py' if line[1] == 'Source' else 'observed: a KeyError'}",
                        template, flags=re.MULTILINE)
        self.assertEqual(premise_report.spec_problems(filled), [])

    def test_the_installed_specify_command_says_where_the_premise_answers_come_from(self):
        self.assertTrue(installed_skill_carries("speckit.specify"), "speckit-specify lacks the settled-design preset")


class IntentSpecTemplate(unittest.TestCase):
    """The intent tier's spec.md: what must be true once the change is done, and nothing of the design."""

    def test_it_holds_acceptance_scenarios_success_criteria_and_non_goals(self):
        self.assertEqual(headings(composed("intent-spec-template")),
                         ["## Acceptance scenarios", "## Success criteria", "## Non-goals"])

    def test_every_scenario_and_criterion_has_an_id_numbered_from_001(self):
        text = composed("intent-spec-template")
        ids = INTENT_ID.findall(text)
        self.assertEqual(ids, ["AS-001", "AS-002", "SC-001", "SC-002"])
        for heading, prefix in (("## Acceptance scenarios", "AS-"), ("## Success criteria", "SC-")):
            with self.subTest(heading=heading):
                section = text.split(heading, 1)[1].split("\n## ", 1)[0]
                self.assertTrue(all(i.startswith(prefix) for i in INTENT_ID.findall(section)))

    def test_it_asks_for_no_requirement_design_or_root_cause(self):
        """Its comments say what it leaves to the design tier; outside them, nothing asks for it."""
        text = re.sub(r"<!--.*?-->", "", composed("intent-spec-template"), flags=re.DOTALL)
        self.assertNotRegex(text, r"FR-[0-9]{3}|(?i:requirement)|User Story|NEEDS CLARIFICATION")
        self.assertNotIn(rootcause.HEADING, text)
        self.assertNotIn("## Why this is worth doing", text)


class RequirementsTemplate(unittest.TestCase):
    """The design tier's requirements.md: each requirement cites what in the intent it serves."""

    def test_every_requirement_cites_scenarios_criteria_or_adrs(self):
        text = composed("requirements-template")
        self.assertEqual(headings(text), ["## Functional requirements"])
        lines = [line for line in text.split("## Functional requirements", 1)[1].splitlines() if line.startswith("- ")]
        self.assertTrue(lines)
        cited = set()
        for line in lines:
            with self.subTest(line=line):
                found = REQUIREMENT.fullmatch(line)
                self.assertIsNotNone(found)
                for cite in found["cites"].split(", "):
                    self.assertRegex(cite, f"^(?:{CITE.pattern})$")
                    cited.add(cite.split(" ")[0][:3])
        self.assertEqual(cited, {"AS-", "SC-", "ADR"})

    def test_the_ids_it_cites_are_the_ones_the_intent_template_numbers(self):
        intent = set(INTENT_ID.findall(composed("intent-spec-template")))
        cited = set(re.findall(r"(?:AS|SC)-[0-9]{3}", composed("requirements-template")))
        self.assertLessEqual(cited, intent)

    def test_the_format_it_teaches_is_the_one_its_lines_follow(self):
        """The comment spells the `Serves:` grammar a traceability check reads."""
        text = composed("requirements-template")
        for said in ("`Serves:`", "`AS-001`", "`SC-001`", "`ADR docs/adr/0007-short-title.md`"):
            self.assertIn(said, text)


def research_example(plan: str) -> str:
    """The research.md example the composed plan template gives, as research.md would hold it."""
    example = re.search(r"^( {4}## Root cause\n.*?)^-->", plan, re.MULTILINE | re.DOTALL)
    assert example is not None, "the composed plan template has no indented research.md example"
    return textwrap.dedent(example[1])


def design_env(folder: Path) -> dict:
    """What drive.py gives Spec Kit's scripts in a design run: the design folder, and no feature.json written."""
    return {**os.environ, "SPECIFY_FEATURE_DIRECTORY": str(folder), "SPECIFY_FEATURE_NO_PERSIST": "1"}


class PlanTemplate(unittest.TestCase):
    def test_it_ends_with_the_user_stories_and_the_mechanisms(self):
        self.assertEqual(headings(composed_plan())[-2:], [design.STORIES, "## Mechanisms"])

    def test_the_research_example_opens_with_the_root_cause_and_once_filled_passes_both_checks(self):
        plan = composed_plan()
        research = research_example(plan)
        self.assertEqual(headings(research)[:2], [rootcause.HEADING, "## R1: [Title]"])
        self.assertEqual(len(rootcause.problems(research, None)), 1)
        filled = re.sub(r"^Observed: \[.*\]$", "Observed: test_refund fails on main", research, flags=re.MULTILINE)
        self.assertEqual(rootcause.problems(filled, None), [])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "plan.md").write_text(plan)
            (Path(tmp) / "research.md").write_text(filled)
            self.assertEqual(settled_design.problems(Path(tmp)), [])

    def test_the_template_spells_the_root_cause_sentences_as_their_readers_read_them(self):
        """rootcause.py accepts only these spellings, so a template teaching another wording would fail every
        research.md written from it."""
        for sentence in (rootcause.NOT_A_DEFECT, rootcause.HYPOTHESIS):
            with self.subTest(sentence=sentence):
                self.assertIn(f"`{sentence}`", composed_plan())

    def test_the_user_stories_example_is_in_the_form_the_design_check_reads(self):
        """Its only problems are the placeholders the plan fills in."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "plan.md").write_text(composed_plan())
            built, found = design.stories(Path(tmp), {"FR-001": {"AS-001"}, "FR-002": {"AS-002"}})
        self.assertEqual(built, {"US1": {"FR-001", "FR-002"}})
        self.assertTrue(found)
        self.assertTrue(all("still holds the template's" in problem for problem in found), found)

    def test_the_installed_plan_command_carries_the_presets_research_format(self):
        self.assertTrue(installed_skill_carries("speckit.plan"), "speckit-plan SKILL.md lacks the settled-design preset")


class DesignFolder(unittest.TestCase):
    """Spec Kit's plan and tasks run with the design folder as the feature directory, where there is no spec.md: the
    scripts the preset's commands name run there and record no feature."""

    def setUp(self):
        self.root = Path(PROJECT.name)
        self.folder = self.root / "specs" / "design" / "8-design"
        self.folder.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root / "specs" / "design")
        feature = self.root / ".specify" / "feature.json"
        self.feature_json = feature.read_bytes() if feature.exists() else None

    def script(self, *args):
        return subprocess.run(["bash", *args], cwd=self.root, env=design_env(self.folder), capture_output=True,
                              text=True, check=False)

    def assert_no_feature_recorded(self):
        feature = self.root / ".specify" / "feature.json"
        self.assertEqual(feature.read_bytes() if feature.exists() else None, self.feature_json)

    def test_the_plan_setup_copies_the_template_into_the_design_folder(self):
        done = self.script(".specify/scripts/bash/setup-plan.sh", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(Path(json.loads(done.stdout)["FEATURE_DIR"]).resolve(), self.folder.resolve())
        self.assertIn(design.STORIES, (self.folder / "plan.md").read_text())
        self.assert_no_feature_recorded()

    def test_the_tasks_setup_the_preset_names_runs_where_spec_kits_own_stops(self):
        (self.folder / "plan.md").write_text("# Plan\n")
        own = self.script(".specify/scripts/bash/setup-tasks.sh", "--json")
        self.assertNotEqual(own.returncode, 0, "setup-tasks.sh now runs without spec.md; the preset can use it")
        done = self.script(".specify/scripts/bash/check-prerequisites.sh", "--json", "--template", "tasks-template")
        self.assertEqual(done.returncode, 0, done.stderr)
        found = json.loads(done.stdout)
        self.assertEqual(Path(found["FEATURE_DIR"]).resolve(), self.folder.resolve())
        self.assertIn("TEMPLATE_CONTENT", found)
        self.assertTrue(found["TEMPLATE_CONTENT"].strip())
        self.assertIn("check-prerequisites.sh --json --template tasks-template",
                      (PRESET / "commands" / "speckit.tasks.md").read_text())
        self.assert_no_feature_recorded()

    def test_the_installed_tasks_command_carries_the_presets_design_folder_section(self):
        self.assertTrue(installed_skill_carries("speckit.tasks"), "speckit-tasks SKILL.md lacks the settled-design preset")


if __name__ == "__main__":
    unittest.main()

"""intent.py: what Whetstone's own steps write in an Intent mode run, and the checks of the intent after each step the
person edits it in."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import PRESET, PY, SCRIPTS
from test_premise_report import report

import intent
import no_spec
from premise_report import NO_SPEC

TEMPLATE = PRESET / "templates" / "intent-spec-template.md"
FOLDER = "specs/intent/7-demo"
WHERE = f"{FOLDER}/spec.md"
INTENT = ("# Intent: Demo\n\n"
          "**Feature**: `7-demo` | **Issue**: #7 | **Created**: 2026-12-01\n\n"
          "<!-- what must be true -->\n\n"
          "## Acceptance scenarios\n\n"
          "- **AS-001**: **Given** a paid order, **When** its payment is refunded, **Then** the order reads unpaid\n"
          "  - And the refund shows on the order\n"
          "- **AS-002**: **Given** an unpaid order, **When** it is refunded, **Then** the refund is refused\n\n"
          "## Success criteria\n\n"
          "- **SC-001**: Every refunded payment leaves its order unpaid\n\n"
          "## Non-goals\n\n"
          "- Partial refunds: a later issue.\n")


def problems(spec):
    return intent.form_problems(spec, WHERE)


class Template(unittest.TestCase):
    """The checks read the format the intent template teaches."""

    def test_the_sections_are_the_templates(self):
        self.assertEqual([line for line in TEMPLATE.read_text().splitlines() if line.startswith("## ")],
                         list(intent.SECTIONS))

    def test_every_placeholder_is_one_the_template_holds_and_the_template_as_it_is_fails_on_them(self):
        text = TEMPLATE.read_text()
        for placeholder in intent.PLACEHOLDERS:
            with self.subTest(placeholder=placeholder):
                self.assertIn(placeholder, text)
        found = problems(text)
        self.assertTrue(found)
        self.assertTrue(all("still holds the template's" in p for p in found), found)

    def test_an_issue_left_as_the_templates_placeholder_is_named(self):
        self.assertEqual(problems(INTENT), [])
        [found] = problems(INTENT.replace("**Issue**: #7", "**Issue**: [ISSUE]"))
        self.assertIn("[ISSUE]", found)

    def test_the_templates_ids_are_the_ones_the_check_reads(self):
        self.assertEqual(intent.ids(TEMPLATE.read_text()), ["AS-001", "AS-002", "SC-001", "SC-002"])


class Form(unittest.TestCase):
    """form_problems(spec, where): spec.md has each section once, every scenario and criterion its own id."""

    def assert_one(self, spec, *said):
        found = problems(spec)
        self.assertEqual(len(found), 1, found)
        for phrase in (*said, WHERE, "Next step:"):
            self.assertIn(phrase, found[0])

    def test_an_intent_on_the_template_passes_nested_lines_and_comments_included(self):
        self.assertEqual(problems(INTENT), [])
        self.assertEqual(problems(INTENT.replace("- Partial refunds: a later issue.", "None.")), [])

    def test_a_section_missing_or_given_twice_is_named(self):
        self.assert_one(INTENT.replace("## Non-goals", "## Out of scope"), "has no `## Non-goals` section")
        self.assert_one(INTENT + "\n## Success criteria\n\n- **SC-009**: x\n", "has 2 `## Success criteria` sections")

    def test_a_section_inside_a_comment_does_not_count(self):
        self.assert_one(INTENT.replace("## Non-goals", "<!--\n## Non-goals\n-->"), "has no `## Non-goals` section")

    def test_an_item_without_its_own_id_is_named(self):
        for spec in (INTENT.replace("- **AS-002**", "- AS-002"), INTENT.replace("- **AS-002**", "- **SC-002**"),
                     INTENT.replace("- **AS-002**:", "- **AS-02**:"), INTENT.replace("- **AS-002**: ", "- **AS-002**:")):
            with self.subTest(spec=spec):
                self.assert_one(spec, "under `## Acceptance scenarios`", "does not open with its own `**AS-<nnn>**`")

    def test_an_id_given_twice_is_named(self):
        self.assert_one(INTENT.replace("AS-002", "AS-001"), "gives the id AS-001 2 times")

    def test_an_empty_list_or_empty_non_goals_is_named(self):
        self.assert_one(INTENT.replace("- **SC-001**: Every refunded payment leaves its order unpaid\n", ""),
                        "lists nothing under `## Success criteria`")
        self.assert_one(INTENT.replace("- Partial refunds: a later issue.\n", ""), "says nothing under `## Non-goals`")

    def test_a_placeholder_left_is_named_with_its_line(self):
        spec = INTENT.replace("its order unpaid", "its order unpaid\n- **SC-002**: [Measurable outcome]")
        self.assert_one(spec, "line 16 still holds the template's `[Measurable outcome`")

    def test_a_no_spec_spec_md_is_not_an_intent(self):
        text = no_spec.text(report(NO_SPEC, rests_on="needs-spec", reason="a typo", wrong="no"))
        self.assert_one(text, "says no spec is needed", "intent-spec-template")


class Markers(unittest.TestCase):
    def test_open_markers_are_named_by_line(self):
        spec = INTENT.replace("- Partial", "[NEEDS CLARIFICATION: which store?]\n- Partial")
        [found] = intent.marker_problems(spec, WHERE)
        self.assertTrue(found.startswith(intent.OPEN_MARKERS), found)
        self.assertIn(f"`{WHERE}`, line 19", found)
        self.assertIn("Next step:", found)
        self.assertEqual(intent.marker_problems(INTENT, WHERE), [])

    def test_ids_are_the_scenarios_and_criteria_in_order(self):
        self.assertEqual(intent.ids(INTENT), ["AS-001", "AS-002", "SC-001"])
        self.assertEqual(intent.ids("<!--\n- **AS-009**: x\n-->\n"), [])


class AdrNotes(unittest.TestCase):
    """adr_notes(answer, given): the ADR check's answer is the none line alone, or one `- ` line per decision citing
    the ids spec.md gives."""
    GIVEN = ["AS-001", "SC-001"]

    def test_the_forms_asked_pass(self):
        for answer in ("No decision lacks an ADR.", "  No decision lacks an ADR.\n",
                       "- Which store keeps the state. Needed by: AS-001, SC-001\n- Retention. Needed by: SC-001", ""):
            with self.subTest(answer=answer):
                self.assertEqual(intent.adr_notes(answer, self.GIVEN), [])

    def test_a_line_of_another_form_is_named(self):
        [note] = intent.adr_notes("Here is what I found:\n- A store. Needed by: AS-001", self.GIVEN)
        self.assertIn("`Here is what I found:`", note)
        [note] = intent.adr_notes("No decision lacks an ADR.\n- A store. Needed by: AS-001", self.GIVEN)
        self.assertIn("`No decision lacks an ADR.`", note)

    def test_an_id_spec_md_does_not_give_is_named(self):
        [note] = intent.adr_notes("- A store. Needed by: AS-001, AS-009, SC-004", self.GIVEN)
        self.assertEqual(note, "It cites AS-009, SC-004, which spec.md does not give.")


class Cli(unittest.TestCase):
    """The workflow's steps, run in a project."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / FOLDER).mkdir(parents=True)

    def run_cli(self, *args, **env):
        environ = {k: v for k, v in os.environ.items() if k not in ("ANSWER", "TRUNCATED")}
        return subprocess.run([*PY, str(SCRIPTS / "intent.py"), *args], cwd=self.root, env={**environ, **env},
                              capture_output=True, text=True, check=False)

    def spec(self, text):
        (self.root / WHERE).write_text(text)

    def assert_lines(self, done, code, *said):
        self.assertEqual(done.returncode, code, done.stderr)
        lines = done.stderr.splitlines()
        self.assertTrue(lines)
        for line in lines:
            self.assertIn("Next step:", line)
        for phrase in said:
            self.assertIn(phrase, done.stderr)

    def test_form_and_check_pass_an_intent_and_name_each_problem(self):
        self.spec(INTENT)
        for command in ("form", "check"):
            with self.subTest(command=command):
                done = self.run_cli(command, FOLDER)
                self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.spec(INTENT.replace("- Partial", "[NEEDS CLARIFICATION: x]\n- Partial").replace("**SC-001**", "SC-001"))
        self.assert_lines(self.run_cli("form", FOLDER), 1, "`**SC-<nnn>**`")
        self.assertNotIn(intent.OPEN_MARKERS, self.run_cli("form", FOLDER).stderr)
        done = self.run_cli("check", FOLDER)
        self.assert_lines(done, 1, "`**SC-<nnn>**`")
        self.assertTrue(done.stderr.startswith(intent.OPEN_MARKERS), done.stderr)

    def test_no_spec_md_or_a_link_in_its_place_is_named(self):
        done = self.run_cli("form", FOLDER)
        self.assert_lines(done, 1, f"there is no `{WHERE}`")
        (self.root / "elsewhere.md").write_text(INTENT)
        (self.root / WHERE).symlink_to(self.root / "elsewhere.md")
        self.assert_lines(self.run_cli("check", FOLDER), 1, f"there is no `{WHERE}`")

    def test_where_names_the_code_and_the_adr_folders_and_whether_to_check_them(self):
        config = self.root / ".specify" / "extensions" / "whetstone-plan" / "whetstone-plan-config.yml"
        config.parent.mkdir(parents=True)
        for harness, text, expected in (
                (False, None, {"code": "this repository", "adrs": "`docs/adr/`", "adr_check": "run"}),
                (False, "adr_folders:\n  - b/adr\n  - a/adr\n",
                 {"code": "this repository", "adrs": "`a/adr/`, `b/adr/`", "adr_check": "run"}),
                (False, "adr_folders: []\n", {"code": "this repository", "adrs": "", "adr_check": "skip"}),
                (True, None, {"code": "`repo/`, the clone of the repository the work is on",
                              "adrs": "`repo/docs/adr/`", "adr_check": "run"})):
            with self.subTest(harness=harness, text=text):
                if text is None:
                    config.unlink(missing_ok=True)
                else:
                    config.write_text(text)
                if harness:
                    (self.root / "repo").mkdir()
                done = self.run_cli("where")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout), expected)

    def test_where_cannot_run_on_a_config_it_cannot_read(self):
        config = self.root / ".specify" / "extensions" / "whetstone-plan" / "whetstone-plan-config.yml"
        config.parent.mkdir(parents=True)
        config.write_text("adr_folders: docs/adr\n")
        self.assert_lines(self.run_cli("where"), 2, "adr_folders")

    def inputs(self, spec):
        path = self.root / "inputs.json"
        path.write_text(json.dumps({"inputs": {"spec": spec, "issue": "7"}}))
        return str(path)

    def test_idea_writes_the_issue_once_and_keeps_an_idea_md_already_there(self):
        text = "https://github.test/acme/demo/issues/7\n# Demo\n\n`touch PWNED` $(touch PWNED)"
        done = self.run_cli("idea", "specs/intent/7-new", self.inputs(text))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual((self.root / "specs/intent/7-new/idea.md").read_text(), text + "\n")
        self.assertFalse((self.root / "PWNED").exists())
        done = self.run_cli("idea", "specs/intent/7-new", self.inputs("# Another\n"))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual((self.root / "specs/intent/7-new/idea.md").read_text(), text + "\n")

    def test_idea_refuses_a_link_and_cannot_run_without_the_issue(self):
        (self.root / "elsewhere.md").write_text("x\n")
        (self.root / FOLDER / "idea.md").symlink_to(self.root / "elsewhere.md")
        self.assert_lines(self.run_cli("idea", FOLDER, self.inputs("# Demo\n")), 1, "not a regular file")
        self.assertEqual((self.root / "elsewhere.md").read_text(), "x\n")
        for inputs in (self.inputs(" \n"), str(self.root / "missing.json")):
            with self.subTest(inputs=inputs):
                self.assert_lines(self.run_cli("idea", "specs/intent/7-new", inputs), 2, "start the scope again")
                self.assertFalse((self.root / "specs/intent/7-new").exists())

    def kept(self, *args, **env):
        done = self.run_cli(*args, **env)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return (self.root / args[-1]).read_text()

    def test_draft_keeps_the_answer_verbatim_and_says_when_it_is_empty_or_cut(self):
        self.assertEqual(self.kept("draft", "draft.md", ANSWER=INTENT, TRUNCATED="false"), INTENT)
        empty = self.kept("draft", "draft.md", ANSWER=" \n", TRUNCATED="false")
        self.assertEqual(empty.splitlines()[:2], ["> Whetstone: The agent answered with nothing.",
                                                   f"> Whetstone: Write spec.md on the intent template "
                                                   f"(`{intent.TEMPLATE}`) yourself."])
        cut = self.kept("draft", "draft.md", ANSWER="# Intent: De", TRUNCATED="true")
        self.assertIn("cut at Spec Kit's capture limit", cut)
        self.assertTrue(cut.endswith("\n# Intent: De\n"), cut)

    def test_adrs_keeps_the_answer_under_its_title_with_what_is_wrong_with_it(self):
        self.spec(INTENT)
        title = "# Decisions the intent needs that no ADR makes\n\n"
        answer = "- Which store keeps the state. Needed by: AS-001\n"
        self.assertEqual(self.kept("adrs", FOLDER, "adr-check.md", ANSWER=answer, TRUNCATED="false"), title + answer)
        self.assertEqual(self.kept("adrs", FOLDER, "adr-check.md", ANSWER="No decision lacks an ADR.",
                                   TRUNCATED="false"), title + "No decision lacks an ADR.\n")
        wrong = self.kept("adrs", FOLDER, "adr-check.md", ANSWER="- A store. Needed by: AS-009", TRUNCATED="false")
        self.assertIn("> Whetstone: It cites AS-009, which spec.md does not give.\n\n- A store.", wrong)
        for env in ({"ANSWER": "", "TRUNCATED": "false"}, {"ANSWER": "- A sto", "TRUNCATED": "true"}):
            with self.subTest(env=env):
                text = self.kept("adrs", FOLDER, "adr-check.md", **env)
                self.assertTrue(text.startswith(title + "> Whetstone: "), text)
                self.assertIn("read the ADRs against the intent yourself before you sign", text)

    def test_adrs_cannot_keep_an_answer_without_the_intent(self):
        self.assert_lines(self.run_cli("adrs", FOLDER, "adr-check.md", ANSWER="x"), 1, f"there is no `{WHERE}`")

    def test_any_other_call_cannot_run_and_says_how_it_is_run(self):
        for args in ((), ("form",), ("check", FOLDER, "x"), ("sign", FOLDER)):
            with self.subTest(args=args):
                self.assert_lines(self.run_cli(*args), 2, "Usage: intent.py")

    def test_a_spec_md_that_is_not_utf_8_cannot_be_checked(self):
        (self.root / WHERE).write_bytes(b"\xff\xfe## Acceptance")
        self.assert_lines(self.run_cli("check", FOLDER), 2, "UnicodeDecodeError")


if __name__ == "__main__":
    unittest.main()

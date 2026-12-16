"""What the scope skill and the whetstone-plan workflow say: the forms the skill takes, how it starts the driver,
what it ends with, and how both run commands."""
import re
import unittest
from pathlib import Path

from paths import COMMAND, REPO, WORKFLOW

import premise_report
import yaml  # Spec Kit's own dependency

SCRIPT_DIR = ".specify/extensions/whetstone-plan/scripts/"
# The verdict command as an ask rule matches it: spelled out, never through DRIVE.
VERDICT = "python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict"


def squashed(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text())


def steps(nodes):
    """Every step of the workflow, nested ones included."""
    for node in nodes:
        yield node
        for key in ("then", "else"):
            yield from steps(node.get(key) or [])


class CommandSubstitution(unittest.TestCase):
    """A `$(...)` inside another command's arguments does not stop the shell when it fails: the command runs on an
    empty value (`gh --repo ""` picks another remote's repo). A value is read on its own, as `name=$(...)`, before
    the command that uses it."""
    READ_ON_ITS_OWN = re.compile(r"^\s*\w+=\$\(")

    def test_no_command_the_skill_or_the_workflow_give_reads_a_value_inside_its_arguments(self):
        commands = [("scope.md", c) for c in re.findall(r"`([^`]+)`", COMMAND.read_text())]
        commands += [("whetstone-plan.yml", line) for line in WORKFLOW.read_text().splitlines()]
        for where, command in commands:
            if "$(" not in command:
                continue
            with self.subTest(where=where, command=command):
                self.assertTrue(self.READ_ON_ITS_OWN.match(command) and command.count("$(") == 1)


class Scripts(unittest.TestCase):
    """Every script the workflow and the skill run is the extension's, and runs isolated, writing no compiled
    Python: a Whetstone review refuses compiled Python under .specify/."""

    def test_every_python_call_of_the_workflow_runs_an_extension_script_isolated(self):
        calls = re.findall(r"python3[^\n]*", WORKFLOW.read_text())
        self.assertTrue(calls)
        for call in calls:
            with self.subTest(call=call):
                self.assertRegex(call, r"^python3 -I -B \"?" + re.escape(SCRIPT_DIR) + r"\w+\.py")
                script = re.search(re.escape(SCRIPT_DIR) + r"(\w+\.py)", call)[1]
                self.assertTrue((REPO / "extensions" / "whetstone-plan" / "scripts" / script).is_file(), script)

    def test_the_skill_runs_its_scripts_isolated_from_the_paths_it_names(self):
        text = squashed(COMMAND)
        for name, script in (("DRIVE", "drive.py"), ("PREMISE", "premise_report.py")):
            with self.subTest(name=name):
                self.assertRegex(text, rf"`{name}` is `{re.escape(SCRIPT_DIR + script)}`")
                self.assertTrue((REPO / "extensions" / "whetstone-plan" / "scripts" / script).is_file())
        self.assertIn("run each as `python3 -I -B <script> ...`", text)
        self.assertNotRegex(text, r"`python3 (DRIVE|PREMISE)")

    def test_the_premise_gate_offers_exactly_the_three_outcomes_the_report_is_checked_against(self):
        gate = next(s for s in steps(yaml.safe_load(WORKFLOW.read_text())["steps"]) if s["id"] == "premise")
        self.assertEqual(tuple(gate["options"]), premise_report.OUTCOMES)

    def test_no_step_reaches_github_or_runs_node(self):
        runs = [s["run"] for s in steps(yaml.safe_load(WORKFLOW.read_text())["steps"]) if "run" in s]
        self.assertTrue(runs)
        for run in runs:
            with self.subTest(run=run):
                self.assertNotRegex(run, r"(^|[\s;|&(])(gh|node|curl|wget)\s|git\s+(push|commit)")


class ScopeSkill(unittest.TestCase):
    """What /speckit-whetstone-plan-scope takes, how it starts the driver, and what it ends with."""
    FORMS = ("#<issue>", "rescope <spec folder> #<issue>")
    # In a repository the issue is on its own origin; in a harness, on the origin of the clone at repo/.
    ORIGINS = ('repo=$(git remote get-url origin) && gh issue view <ISSUE> --repo "$repo" ',
               'repo=$(git -C repo remote get-url origin) && gh issue view <ISSUE> --repo "$repo" ')

    def test_takes_its_two_forms_and_refuses_anything_else_naming_them(self):
        text = COMMAND.read_text()
        for form in self.FORMS:
            with self.subTest(form=form):
                self.assertIn(f"- **`{form}`**", text)
        said = [s for s in re.split(r"(?<=\.)\s+", squashed(COMMAND)) if s.startswith("Anything else")]
        self.assertTrue([s for s in said if "the two forms" in s and "stop" in s], said)

    def test_its_description_names_the_workflow(self):
        front = yaml.safe_load(COMMAND.read_text().split("---\n")[1])
        self.assertIn("whetstone-plan", front["description"])

    def test_starts_the_driver_with_the_kind_of_run_the_spec_file_the_issue_and_the_folder(self):
        """Every run takes its folder; the subcommand, not whether a folder was given, says which kind it is."""
        self.assertIn("`python3 -I -B DRIVE start <SPEC_FILE> <ISSUE> <SPEC_DIR>` on a new scope, "
                      "`python3 -I -B DRIVE rescope <SPEC_FILE> <ISSUE> <SPEC_DIR>` on a rescope.", squashed(COMMAND))

    def new_scope(self):
        found = re.search(r"^- \*\*`#<issue>.*?(?=^- \*\*|^$)", COMMAND.read_text(), re.M | re.S).group(0)
        return re.sub(r"\s+", " ", found)

    def rescope(self):
        found = re.search(r"^- \*\*`rescope .*?(?=^- \*\*|^$)", COMMAND.read_text(), re.M | re.S).group(0)
        return re.sub(r"\s+", " ", found)

    def test_a_new_scope_picks_its_folder_once_from_one_to_four_words_of_the_issue_title(self):
        new_scope = self.new_scope()
        self.assertIn("`FEATURE` is `<ISSUE>-<short name>`, and `SPEC_DIR` is `specs/intent/<ISSUE>-<short name>`, "
                      "the feature's intent folder, picked once, here", new_scope)
        self.assertIn("The feature's design folder is `specs/design/<FEATURE>`.", new_scope)
        self.assertIn("`<short name>` is 1 to 4 words of the issue title, lowercased, each a run of `[a-z0-9]`, "
                      "joined by single hyphens", new_scope)
        self.assertLess(new_scope.index("gh issue view"), new_scope.index("`<short name>` is 1 to 4 words"))

    def test_a_new_scope_takes_the_name_of_a_folder_the_issue_already_has(self):
        """The person's `#<issue>` names no folder, so only this leads to the one a stopped scope left."""
        self.assertIn("When the issue already has a folder of this form, `specs/intent/<ISSUE>-<short name>` or "
                      "`specs/design/<ISSUE>-<short name>`, take its short name instead", self.new_scope())

    def test_a_run_that_already_waits_for_the_spec_is_the_persons_to_go_on_with_or_end(self):
        stops = re.sub(r"\s+", " ", COMMAND.read_text().split("## Stops", 1)[1])
        self.assertIn("To go on with that run, take its run id as `<run_id>` and go to step 4, with the draft it names as "
                      "`<show>`, or to step 5 when the message says spec.md is there. To start over, pass that run's "
                      "`reject`, then start again or rescope, as the message says.", stops)
        for step in ("\n4. **Spec.** Show the person the draft", "\n5. **Spec verdict.**"):
            self.assertIn(step, COMMAND.read_text())

    def test_a_title_with_no_word_stops_before_anything_is_written_saying_to_retitle_the_issue(self):
        self.assertIn("A title with no such word: stop before writing anything, and tell the person to retitle the "
                      "issue.", self.new_scope())

    def test_a_rescope_takes_an_intent_folder_and_sends_a_0_9_0_folder_to_be_moved(self):
        self.assertIn("`SPEC_DIR` is the folder, `specs/intent/<feature>`.", self.rescope())
        said = [s for s in re.split(r"(?<=\.)\s+", squashed(COMMAND)) if s.startswith("A folder in 0.9.0's layout")]
        self.assertTrue([s for s in said if "`specs/<feature>`" in s and "README" in s and "stop" in s], said)

    def test_a_rescope_writes_the_issue_as_first_stated_then_the_open_decision(self):
        """The folder may hold the wrong scope: the issue is read again from GitHub, not taken from the folder."""
        rescope = self.rescope()
        self.assertIn("the issue is re-read as first stated: write it to `SPEC_FILE` with the same `gh issue view` "
                      "command, then append", rescope)
        self.assertLess(rescope.index("`gh issue view`"), rescope.index("`Open decision: …`"))

    def test_every_issue_view_names_the_repo_by_origins_url(self):
        """origin is read before gh runs: a failed read inside gh's arguments leaves `--repo ""`, and gh picks a repo
        from the other remotes."""
        calls = re.findall(r"`([^`]*gh issue view [^`]*)`", COMMAND.read_text())
        self.assertTrue(calls)
        for call in calls:
            with self.subTest(call=call):
                self.assertTrue(call.startswith(self.ORIGINS), call)
        self.assertEqual({origin for origin in self.ORIGINS for call in calls if call.startswith(origin)},
                         set(self.ORIGINS))

    def test_a_linear_issue_is_read_by_the_script_into_the_spec_file_and_never_written_by_the_session(self):
        text = squashed(COMMAND)
        self.assertIn("`ABC-123`, or `rescope <spec folder> ABC-123`", text)
        self.assertIn(f"`python3 -I -B {SCRIPT_DIR}linear_issue.py <ISSUE> > <SPEC_FILE>`", text)
        self.assertTrue((REPO / "extensions" / "whetstone-plan" / "scripts" / "linear_issue.py").is_file())
        self.assertIn("`ISSUE` is then the identifier in lower case", text)
        self.assertIn("When it exits non-zero, show the person its message and stop. Only after an exit of 2,", text)
        self.assertIn("copy it first when a rescope appends to it", text)
        self.assertIn("Never write the issue's text yourself, from a Linear tool's answer or from memory", text)

    def test_a_completed_run_ends_with_the_intent_folder_and_leaves_the_sign_off_and_commit_to_the_person(self):
        text = squashed(COMMAND)
        done = text.split("**Done.**", 1)[1].split("## Stops", 1)[0]
        self.assertIn("End with `Intent folder: <SPEC_DIR>`", done)
        self.assertIn("the report's `sign` command, from the project root. They type `sign <FEATURE>` as their message "
                      "and you run it, or they run it themselves, with `!` in front of it in Claude Code, or in a "
                      "terminal", done)
        self.assertIn("to commit the folder with its FREEZE themselves", done)
        self.assertIn("stage it (`git add <SPEC_DIR>`: `sign` signs what is staged)", done)
        self.assertIn("`/speckit-whetstone-plan-design`", done)
        self.assertIn("it commits nothing, pushes nothing, signs nothing, and posts nothing on GitHub or Linear.", text)
        self.assertNotRegex(text, r"git (commit|push)")

    def test_the_skill_writes_nothing_in_the_intent_tier_and_never_signs(self):
        text = squashed(COMMAND)
        self.assertIn("You never write under `specs/intent/` or in an ADR folder: deny rules keep every agent from them",
                      text)
        self.assertIn("You run `freeze.py sign` only when the message the person typed to start this turn asks you to sign "
                      "the feature, and only as the report's `sign` command, alone, from the project root: the tool gate "
                      "reads that message and refuses the sign otherwise.", text)
        self.assertNotIn(f"`{SCRIPT_DIR}freeze.py sign", text)

    def test_a_completed_run_has_released_what_stands_in_the_way_of_the_next_review(self):
        """The run writes .specify/feature.json for grill, and a review refuses any file under .specify/ that HEAD
        does not hold: the run's last step removes it."""
        self.assertIn("The run has removed the `.specify/feature.json` it wrote for grill.",
                      squashed(COMMAND).split("**Done.**", 1)[1])

    def test_refuses_only_a_whetstone_agent_and_plans_in_a_harness_from_its_clone(self):
        text = squashed(COMMAND)
        first = text.split("## Stop first if", 1)[1].split("## Paths", 1)[0]
        self.assertIn("`$TMPDIR` starts with `/tmp/whet.`", first)
        self.assertNotIn("repo/", first)
        self.assertIn("In a harness (Mode 1) the root has a clone at `repo/`: the specs live in the harness, and the "
                      "code and its ADRs in `repo/`, which nothing writes.", text.split("## Paths", 1)[1])

    def test_a_preflight_stop_is_the_persons_to_clear_and_resumes(self):
        stops = re.sub(r"\s+", " ", COMMAND.read_text().split("## Stops", 1)[1])
        self.assertIn("- `step: preflight`, with `stderr` lines that each name a Next step: show them to the person. "
                      "The person takes each step, not you; resume only once they say it is done.", stops)

    def test_no_spec_needed_says_the_folder_was_written_and_to_commit_it(self):
        said = [s for s in re.split(r"(?<=\.)\s+", squashed(COMMAND)) if s.startswith("After `no spec needed`")]
        self.assertTrue([s for s in said if "the workflow has written `SPEC_DIR` with idea.md and a spec.md that says "
                         "no spec is needed" in s and "go to step 12, so that the person signs it" in s], said)

    def test_a_rescope_of_a_no_spec_folder_is_expected_to_pause_at_the_premise(self):
        self.assertIn("on a rescope of a spec, `paused` at `grill`, and the next step is 6; on a rescope of a folder "
                      "whose spec.md says no spec is needed, `paused` at `premise`.", squashed(COMMAND))

    def test_names_the_premise_form_the_report_its_recommendation_and_pick_and_the_resume_in_that_order(self):
        text = squashed(COMMAND)
        order = ["PREMISE form", ".whetstone/runs/<run_id>/premise-report.md",
                 f"`{premise_report.RECOMMENDATION}:`", f"`{premise_report.PICK}:`",
                 f'`{VERDICT} <run_id> premise "<pick>"`', "/speckit-grill-me"]
        positions = [text.find(step) for step in order]
        self.assertNotIn(-1, positions, list(zip(order, positions)))
        self.assertEqual(positions, sorted(positions))
        for outcome in premise_report.OUTCOMES:
            with self.subTest(outcome=outcome):
                self.assertIn(f"`{outcome}`", text)
        self.assertIn("Never ask for approve or reject at this step.", text)
        self.assertIn("Ask the person only what the issue and the code cannot answer.", text)

    def test_a_no_spec_folder_that_cannot_be_written_is_a_stop_that_resumes(self):
        stops = re.sub(r"\s+", " ", COMMAND.read_text().split("## Stops", 1)[1])
        self.assertIn("- `step: write-no-spec` or `write-idea`, with a `stderr` line that names a Next step: show the person the "
                      "message. When it names a path to clear or make writable, the person does that, not you; resume "
                      "only once they say it is done. When it names `premise_report.py check`, complete the report as "
                      "it says. When it names a spec.md it kept, ask the person which they want: to go on from it, as "
                      "the message says, and then leave this run and rescope the folder; or to move it out of the "
                      "folder themselves, and then resume.", stops)

    def test_verdicts_are_the_persons(self):
        self.assertIn("Never pass `approve`, or a premise pick, without the person saying so in this session.",
                      squashed(COMMAND))

    def test_every_verdict_goes_through_the_verdict_command_spelled_out(self):
        """An ask rule matches the command as the skill spells it; resume passes no verdict."""
        text = squashed(COMMAND)
        for gate, value in (("premise", "<pick>"), ("spec", "approve"), ("spec", "reject"), ("grill", "approve"),
                            ("grill", "reject"), ("critique", "approve"), ("critique", "reject"), ("adrs", "approve"),
                            ("adrs", "reject")):
            with self.subTest(gate=gate, value=value):
                self.assertIn(f'`{VERDICT} <run_id> {gate} "{value}"`', text)
        self.assertEqual(len(re.findall(r"drive\.py verdict", text)), len(re.findall(re.escape(VERDICT), text)))
        self.assertNotRegex(text, r"DRIVE verdict|_verdict=")
        self.assertIn("never run `specify workflow` yourself", text)
        self.assertIn("if they decline, ask them what they want", text)

    def test_every_check_after_the_person_edits_and_every_lane_check_is_a_stop_that_resumes(self):
        stops = re.sub(r"\s+", " ", COMMAND.read_text().split("## Stops", 1)[1])
        self.assertIn("- `step: intent-written`, `intent-after-grill`, `intent-after-critique` or `intent-after-adrs`, "
                      "with `stderr` lines that each name a Next step: show them to the person, who fixes the intent "
                      "themselves; resume only once they say it is done. `open_markers: true` goes back to step 6 "
                      "first", stops)
        self.assertIn("- `step: lane-draft`, `lane-critique` or `lane-adrs`: an agent changed something outside what "
                      "its step may change", stops)

    def test_every_check_step_the_skill_names_is_the_workflows(self):
        ids = {s["id"] for s in steps(yaml.safe_load(WORKFLOW.read_text())["steps"])}
        stops = COMMAND.read_text().split("## Stops", 1)[1]
        named = set(re.findall(r"`(?:step: )?((?:intent|lane|write)-[a-z-]+)`", stops))
        self.assertTrue(named)
        self.assertEqual(named - ids, set())

    def test_resume_is_given_no_input_but_the_persons_release(self):
        resumes = re.findall(r"`python3 -I -B DRIVE resume ([^`]*)`", squashed(COMMAND))
        self.assertTrue(resumes)
        self.assertEqual(set(resumes), {"<run_id>", "<run_id> --after-person"})

    def test_a_stopped_resume_goes_to_the_person(self):
        said = squashed(COMMAND).split("## Stops", 1)[1]
        self.assertIn("guards against a loop, not against tampering", said)
        self.assertIn("Only when the person says to go on: `python3 -I -B DRIVE resume <run_id> --after-person`", said)


class Drift(unittest.TestCase):
    """What the workflow, the preset and the scripts say matches what they do."""

    def test_the_spec_input_asks_for_the_issue(self):
        spec = yaml.safe_load(WORKFLOW.read_text())["inputs"]["spec"]
        self.assertEqual(spec["prompt"], "The issue: its URL, title and body")

    def test_a_template_says_how_it_changes_spec_kits_or_that_it_adds_one(self):
        """A template Spec Kit does not ship replaces nothing, so it says it adds one."""
        spec_kits = ("spec-template", "plan-template", "tasks-template", "checklist-template", "constitution-template")
        preset = yaml.safe_load((REPO / "presets" / "whetstone-settled-design" / "preset.yml").read_text())
        for template in (t for t in preset["provides"]["templates"] if t["type"] == "template"):
            with self.subTest(name=template["name"]):
                verb = template["description"].split()[0].lower()
                if template["name"] in spec_kits:
                    self.assertEqual(verb, template["strategy"], template)
                else:
                    self.assertEqual((verb, template["strategy"]), ("add", "replace"), template)

    def test_no_script_cites_the_project_it_was_ported_from(self):
        for script in (REPO / "extensions" / "whetstone-plan" / "scripts").glob("*.py"):
            with self.subTest(script=script.name):
                self.assertNotRegex(script.read_text(), r"spec 0\d\d|FR-\d{3}")


if __name__ == "__main__":
    unittest.main()

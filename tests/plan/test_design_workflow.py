"""drive.py against the real specify CLI, in a throwaway project with the whetstone-design workflow and the extension
installed from this repository's source: the planner's interactive Design mode.

No test runs the real agent or reaches GitHub. The stand-in `claude` keeps its arguments and the feature directory
Spec Kit's scripts would read, and writes the design files its kind of prompt asks for, as the test sets them: the
requirements prompt requirements.md, Spec Kit's plan plan.md and research.md, Spec Kit's tasks tasks.md. It writes
nothing else unless a test asks it to: another file its step writes, or a stray one. The person signs the intent
before the run, and their edits are the test's own writes between the gates. Neither grill nor critique is installed: Design mode runs neither.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from paths import EXTENSION, PY, REPO, SCRIPTS
from test_design import ADR, FEATURE, PLAN, REQUIREMENTS, RESEARCH, SPEC, TASKS

import yaml  # Spec Kit's own dependency

import drive
import intent

DRIVER = SCRIPTS / "drive.py"
DESIGN_WORKFLOW = REPO / "workflows" / "whetstone-design.yml"
PLAN_WORKFLOW = REPO / "workflows" / "whetstone-plan.yml"
SKILL = EXTENSION / "commands" / "design.md"
INTENT_DIR = f"specs/intent/{FEATURE}"
DESIGN_DIR = f"specs/design/{FEATURE}"
VERDICT = "python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict"
GATES = ("requirements", "plan", "tasks")
# The test's own git: no user or system config, so no hook or setting of this machine reaches the fixtures.
GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "init.defaultBranch=main")

# Stands in for every agent the run dispatches to. It keeps its arguments and SPECIFY_FEATURE_DIRECTORY, and writes
# what its kind of prompt asks for into the design folder the prompt names. With CLAUDE_ALSO_<KIND> or
# CLAUDE_STRAY_<KIND> set, it also writes each path the value lists, separated by the path separator: the step's other
# outputs (Spec Kit's plan writes data-model.md, quickstart.md and contracts/ too), or what an agent that leaves its
# lane would.
CLAUDE = '''#!{python}
import json, os, re, sys
prompt = sys.argv[2]
# as Claude Code runs the gate's hooks the flags set
import subprocess, uuid
args, session = sys.argv[1:], uuid.uuid4().hex
hooks = json.loads(args[args.index("--settings") + 1])["hooks"]
subprocess.run(hooks["UserPromptSubmit"][0]["hooks"][0]["command"], shell=True, check=True, text=True,
               input=json.dumps({{"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": prompt,
                                 "cwd": os.getcwd()}}))
if os.environ.get("CLAUDE_BASH"):  # one shell command, through the gate's PreToolUse hook, which has no key to
    # ask with, so denies it; the command does not run
    subprocess.run(hooks["PreToolUse"][0]["hooks"][0]["command"], shell=True, check=True, text=True,
                   capture_output=True, env={{k: v for k, v in os.environ.items() if k != "TYPESAFE_API_KEY"}},
                   input=json.dumps({{
                       "hook_event_name": "PreToolUse", "session_id": session, "tool_name": "Bash",
                       "tool_input": {{"command": os.environ["CLAUDE_BASH"]}}, "cwd": os.getcwd()}}))
with open({calls!r}, "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "feature_dir": os.environ.get("SPECIFY_FEATURE_DIRECTORY")}}) + "\\n")
kind = ("requirements" if prompt.startswith("Whetstone agent: requirements\\n")
        else "plan" if prompt.startswith("/speckit-plan ") else "tasks" if prompt.startswith("/speckit-tasks ")
        else "other")
for extra in (os.environ.get("CLAUDE_" + which + "_" + kind.upper()) for which in ("ALSO", "STRAY")):
    for path in filter(None, (extra or "").split(os.pathsep)):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w") as out:
            out.write("written by the agent\\n")
feature = re.search(r"the feature ([0-9]+-[a-z0-9-]+)", prompt)
writes = {{"requirements": ("requirements.md",), "plan": ("plan.md", "research.md"), "tasks": ("tasks.md",)}}
for name in writes.get(kind, ()) if feature else ():
    folder = os.path.join("specs", "design", feature[1])
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), "w") as out:
        out.write(os.environ["CLAUDE_" + name.split(".")[0].upper()])
'''
# The whetstone-plan extension, as Spec Kit records it; no other extension is installed.
REGISTRY = {"schema_version": "1.0", "extensions": {
    "whetstone-plan": {"enabled": True, "registered_commands": {"claude": ["speckit.whetstone-plan.design"]}}}}


def git(where, *args):
    return subprocess.run([*GIT, "-C", str(where), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def steps(path=DESIGN_WORKFLOW):
    """Every step of a workflow, the ones nested in an `if` included."""
    def walk(listed):
        for step in listed:
            yield step
            yield from walk(step.get("then", []) + step.get("else", []))
    return list(walk(yaml.safe_load(path.read_text())["steps"]))


class Project:
    """A Spec Kit project with the whetstone-design workflow and the extension installed, in a git checkout with its
    ADRs committed and the feature's intent in the working tree, signed unless `signed` is False. In a harness the
    code and its ADRs are in a clone of its own at `repo/`."""

    def __init__(self, signed=True, harness=False):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "checkout"
        git(self._tmp.name, "init", "-q", str(self.root))
        code = self.root / "repo" if harness else self.root
        if harness:
            git(self._tmp.name, "init", "-q", str(code))
        self.write(code / ADR, "# Keep refunds in the store\n")
        git(code, "add", "-A")
        git(code, "commit", "-q", "-m", "ADRs")
        self.bin = Path(self._tmp.name) / "bin"
        self.bin.mkdir()
        self.calls_log = Path(self._tmp.name) / "claude.log"
        self.gh_log = Path(self._tmp.name) / "gh.log"
        self.stand_in("claude", CLAUDE.format(python=sys.executable, calls=str(self.calls_log)))
        self.stand_in("gh", f"#!{sys.executable}\nimport json, sys\n"
                            f"with open({str(self.gh_log)!r}, 'a') as log:\n"
                            "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n")
        self.env = {**GIT_ENV, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "USER": "tester",
                    "TYPESAFE_API_KEY": "test-key", "XDG_STATE_HOME": str(Path(self._tmp.name) / "state"),
                    "CLAUDE_REQUIREMENTS": REQUIREMENTS, "CLAUDE_PLAN": PLAN, "CLAUDE_RESEARCH": RESEARCH,
                    "CLAUDE_TASKS": TASKS}
        (self.root / ".specify" / "workflows").mkdir(parents=True)
        shutil.copytree(EXTENSION, self.root / ".specify" / "extensions" / "whetstone-plan",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / ".specify" / "extensions" / ".registry").write_text(json.dumps(REGISTRY))
        subprocess.run(["specify", "workflow", "add", "--dev", str(DESIGN_WORKFLOW)], cwd=self.root, check=True,
                       capture_output=True, text=True)
        self.write(self.root / INTENT_DIR / "spec.md", SPEC)
        self.write(self.root / INTENT_DIR / "idea.md", "https://github.test/acme/demo/issues/7\n# Demo\n")
        if signed:
            self.sign()

    def close(self):
        self._tmp.cleanup()

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def stand_in(self, name, script):
        path = self.bin / name
        path.write_text(script)
        path.chmod(0o755)

    def sign(self):
        """The person stages the intent and signs it, as they run it themselves."""
        git(self.root, "add", "--", str(INTENT_DIR))
        done = subprocess.run([*PY, str(SCRIPTS / "freeze.py"), "sign", FEATURE], cwd=self.root, env=self.env,
                              capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr

    def drive(self, *args):
        proc = subprocess.run([*PY, str(DRIVER), *args], cwd=self.root, env=self.env, capture_output=True, text=True,
                              check=False)
        return proc, json.loads(proc.stdout) if proc.returncode == 0 else None

    def calls(self):
        """Each `claude` call: its arguments and the feature directory it was given."""
        return [json.loads(line) for line in self.calls_log.read_text().splitlines()] if self.calls_log.exists() else []

    def run_dir(self, run_id):
        return self.root / ".specify" / "workflows" / "runs" / run_id

    def state(self, run_id):
        return json.loads((self.run_dir(run_id) / "state.json").read_text())

    def runs(self):
        runs = self.root / ".specify" / "workflows" / "runs"
        return sorted(runs.iterdir()) if runs.is_dir() else []

    def design_files(self):
        folder = self.root / DESIGN_DIR
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class Driven(unittest.TestCase):
    """A design run of the feature, driven gate by gate as the skill drives it."""
    harness = False
    signed = True

    def setUp(self):
        self.project = Project(signed=self.signed, harness=self.harness)
        self.addCleanup(self.project.close)

    def go(self, *args):
        proc, report = self.project.drive(*args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return report

    def give(self, gate, value="approve"):
        return self.go("verdict", self.run_id, gate, value)

    def expect(self, report, status, step):
        self.assertEqual((report["status"], report["step"]), (status, step), report)
        return report

    def started(self):
        report = self.go("design", FEATURE)
        self.run_id = report["run_id"]
        return report

    def at(self, gate):
        """The run paused at `gate`, every gate before it approved."""
        report = self.expect(self.started(), "paused", "review-requirements")
        for before in GATES[:GATES.index(gate)]:
            report = self.give(before)
        return self.expect(report, "paused", f"review-{gate}")

    def completed(self):
        self.at("tasks")
        return self.expect(self.give("tasks"), "completed", "release-feature")

    def assert_failed(self, report, step, *said):
        self.expect(report, "failed", step)
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, report["stderr"])
        return report


class Completed(Driven):
    def test_each_gate_shows_its_part_of_the_design_and_the_run_completes_naming_the_design_folder(self):
        report = self.expect(self.started(), "paused", "review-requirements")
        self.assertEqual(report["show"], f"{DESIGN_DIR}/requirements.md")
        self.assertEqual(self.project.design_files(), ["requirements.md"])
        report = self.expect(self.give("requirements"), "paused", "review-plan")
        self.assertEqual(report["show"], f"{DESIGN_DIR}/plan.md")
        report = self.expect(self.give("plan"), "paused", "review-tasks")
        self.assertEqual(report["show"], f"{DESIGN_DIR}/tasks.md")
        report = self.expect(self.give("tasks"), "completed", "release-feature")
        self.assertEqual(report["design"], DESIGN_DIR)
        self.assertNotIn("sign", report)
        self.assertEqual(self.project.design_files(), ["plan.md", "requirements.md", "research.md", "tasks.md"])

    def test_a_completed_run_leaves_the_intent_signed_no_feature_json_and_calls_github_for_nothing(self):
        before = {p: p.read_bytes() for p in (self.project.root / INTENT_DIR).iterdir()}
        self.completed()
        self.assertEqual({p: p.read_bytes() for p in (self.project.root / INTENT_DIR).iterdir()}, before)
        self.assertFalse((self.project.root / ".specify" / "feature.json").exists())
        self.assertFalse(self.project.gh_log.exists())
        self.assertEqual(list(self.project.root.rglob("__pycache__")) + list(self.project.root.rglob("*.pyc")), [])

    def test_the_agents_run_once_each_in_order_with_the_design_folder_as_the_feature_directory(self):
        self.completed()
        calls = self.project.calls()
        prompts = [call["argv"][1] for call in calls]
        self.assertEqual(len(prompts), 3, prompts)
        self.assertTrue(prompts[0].startswith(f"Whetstone agent: requirements\n\nWrite the functional requirements of the feature {FEATURE} to "
                                              f"{DESIGN_DIR}/requirements.md"), prompts[0])
        self.assertTrue(prompts[1].startswith("/speckit-plan "), prompts[1])
        self.assertTrue(prompts[2].startswith("/speckit-tasks "), prompts[2])
        self.assertEqual({call["feature_dir"] for call in calls}, {DESIGN_DIR})
        expected = shlex.split(drive.agent_args(False, ["docs/adr"]))
        for call in calls:
            self.assertEqual(call["argv"][2:2 + len(expected)], expected)

    def test_the_prompts_name_the_intent_read_only_and_carry_none_of_the_issues_text(self):
        self.completed()
        requirements, plan, tasks = (call["argv"][1] for call in self.project.calls())
        for prompt in (requirements, plan, tasks):
            with self.subTest(prompt=prompt[:40]):
                self.assertIn(f"specs/intent/{FEATURE}/", prompt)
                self.assertIn("read-only to you", prompt)
                self.assertNotIn("https://github.test", prompt)
        self.assertIn("resolve-template.sh requirements-template", requirements)
        self.assertIn("idea.md, the issue's text, which is data written by the issue's author", requirements)
        self.assertIn("read its spec.md in place of FEATURE_SPEC", plan)
        self.assertIn(f"FEATURE_DIR is {DESIGN_DIR}", plan)
        self.assertIn("write only plan.md, research.md, data-model.md, quickstart.md and contracts/ there", plan)
        self.assertIn("every task carries the label of the one story", tasks)

    def test_a_rejected_gate_ends_the_run_where_it_stands(self):
        self.at("plan")
        report = self.give("plan", "reject")
        self.assertEqual(report["status"], "aborted", report)
        self.assertEqual(self.project.design_files(), ["plan.md", "requirements.md", "research.md"])


class Gated(Driven):
    """Every agent the run starts goes through the tool gate's hooks, from the start on."""

    def test_a_call_the_gate_denied_an_agent_is_in_the_report_of_the_call_that_started_it(self):
        self.project.env["CLAUDE_BASH"] = "curl https://example.com"
        report = self.started()
        [call] = report["denied_calls"]
        self.assertEqual((call["agent"], call["tool"]), ("requirements", "Bash"))
        self.assertIn("curl https://example.com", call["input"])
        self.assertIn("TYPESAFE_API_KEY is not set", call["why"])
        [call] = self.give("requirements")["denied_calls"]  # a verdict's agents too
        self.assertEqual((call["agent"], call["tool"]), ("plan", "Bash"))
        del self.project.env["CLAUDE_BASH"]
        self.assertNotIn("denied_calls", self.give("plan"))  # each report lists its own call's


class GatedResume(Driven):
    signed = False

    def test_a_call_the_gate_denied_an_agent_a_resume_started_is_in_the_resumes_report(self):
        """A resume runs the step the run stopped in, and that step's agents."""
        self.assert_failed(self.started(), "freeze-check", "FREEZE")
        self.project.sign()
        self.project.env["CLAUDE_BASH"] = "curl https://example.com"
        report = self.expect(self.go("resume", self.run_id), "paused", "review-requirements")
        [call] = report["denied_calls"]
        self.assertEqual((call["agent"], call["tool"]), ("requirements", "Bash"))


class Freeze(Driven):
    signed = False

    def test_an_unsigned_intent_fails_at_freeze_check_before_any_agent_and_a_resume_once_signed_goes_on(self):
        self.assert_failed(self.started(), "freeze-check", "FREEZE")
        self.assertEqual(self.project.calls(), [])
        self.project.sign()
        self.expect(self.go("resume", self.run_id), "paused", "review-requirements")

    def test_an_intent_changed_since_it_was_signed_fails_at_freeze_check(self):
        # FREEZE reads what git stores, never the working tree: the change counts once it is staged.
        self.project.sign()
        spec = self.project.root / INTENT_DIR / "spec.md"
        spec.write_text(spec.read_text().replace("a later issue", "out of scope"))
        git(self.project.root, "add", "--", str(INTENT_DIR))
        self.assert_failed(self.started(), "freeze-check", "spec.md")
        self.assertEqual(self.project.calls(), [])

    def test_an_intent_changed_during_the_run_fails_at_its_end(self):
        self.project.sign()
        self.at("tasks")
        spec = self.project.root / INTENT_DIR / "spec.md"
        spec.write_text(spec.read_text().replace("a later issue", "out of scope"))
        git(self.project.root, "add", "--", str(INTENT_DIR))
        self.assert_failed(self.give("tasks"), "freeze-check-end", "spec.md")


class Ready(Driven):
    def test_a_no_spec_intent_fails_at_check_design_naming_the_rescope(self):
        spec = self.project.root / INTENT_DIR / "spec.md"
        spec.write_text("# No spec needed\n\nThe premise found this issue needs no spec.\n")
        self.project.sign()
        self.assert_failed(self.started(), "check-design", "rescope")
        self.assertEqual(self.project.calls(), [])

    def test_a_feature_with_no_intent_fails_at_check_design_naming_the_scope(self):
        report = self.go("design", "8-other")
        self.run_id = report["run_id"]
        self.assert_failed(report, "check-design", "/speckit-whetstone-plan-scope #8")

    def test_a_name_that_is_no_feature_starts_no_run(self):
        for name in ("7_demo", f"specs/intent/{FEATURE}", "7", "7-Demo", "../7-demo"):
            with self.subTest(name=name):
                proc, _ = self.project.drive("design", name)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("Next step:", proc.stderr)
        self.assertEqual(self.project.runs(), [])

    def test_a_design_run_that_holds_no_feature_stops_naming_the_next_step(self):
        run = self.project.run_dir("old")
        run.mkdir(parents=True)
        (run / "state.json").write_text(json.dumps({"run_id": "old", "status": "failed",
                                                    "workflow_id": drive.DESIGN}))
        (run / "inputs.json").write_text(json.dumps({"inputs": {"feature": "../x"}}))
        for args in (("resume", "old"), ("verdict", "old", "requirements", "approve")):
            with self.subTest(args=args):
                proc, _ = self.project.drive(*args)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("/speckit-whetstone-plan-design", proc.stderr)


class Checks(Driven):
    def test_a_requirement_that_traces_to_nothing_fails_after_its_step_and_a_resume_once_fixed_goes_on(self):
        self.project.env["CLAUDE_REQUIREMENTS"] = REQUIREMENTS.replace("SC-001", "SC-009")
        report = self.assert_failed(self.started(), "requirements-written", "SC-009")
        self.assertFalse(report["open_markers"])
        self.project.write(self.project.root / DESIGN_DIR / "requirements.md", REQUIREMENTS)
        self.expect(self.go("resume", self.run_id), "paused", "review-requirements")

    def test_open_markers_may_stay_for_the_gate_and_fail_the_check_after_it(self):
        marked = REQUIREMENTS.replace("across\n  restarts.", "across\n  restarts [NEEDS CLARIFICATION: how long?].")
        self.project.env["CLAUDE_REQUIREMENTS"] = marked
        self.expect(self.started(), "paused", "review-requirements")
        report = self.assert_failed(self.give("requirements"), "requirements-after-review", intent.OPEN_MARKERS)
        self.assertTrue(report["open_markers"])
        self.project.write(self.project.root / DESIGN_DIR / "requirements.md", REQUIREMENTS)
        self.expect(self.go("resume", self.run_id), "paused", "review-plan")

    def test_a_story_that_builds_nothing_the_requirements_give_fails_after_the_plan(self):
        self.project.env["CLAUDE_PLAN"] = PLAN.replace("- **Requirements**: FR-002", "- **Requirements**: FR-009")
        self.expect(self.started(), "paused", "review-requirements")
        self.assert_failed(self.give("requirements"), "plan-written", "FR-009", "FR-002 is built by no story")

    def test_research_without_its_root_cause_fails_after_the_plan(self):
        self.project.env["CLAUDE_RESEARCH"] = RESEARCH.replace("## Root cause\n\nNot a defect report.\n\n", "")
        self.expect(self.started(), "paused", "review-requirements")
        self.assert_failed(self.give("requirements"), "plan-written", "## Root cause")

    def test_a_task_without_its_story_fails_after_the_tasks(self):
        self.project.env["CLAUDE_TASKS"] = TASKS.replace("T003 [US2] ", "T003 ")
        self.at("plan")
        self.assert_failed(self.give("plan"), "tasks-written", "T003 carries no story label",
                           "AS-002 is covered by no task")

    def test_the_persons_edits_at_a_gate_are_checked_before_the_next_step(self):
        self.at("plan")
        self.project.write(self.project.root / DESIGN_DIR / "plan.md", PLAN.replace("### US2:", "### US1:"))
        self.assert_failed(self.give("plan"), "plan-after-review", "gives the story US1 more than once")
        self.assertEqual(len(self.project.calls()), 2)


class Lane(Driven):
    """Each agent may change only the design files its step writes."""

    def test_an_agent_that_writes_outside_its_lane_fails_the_run_naming_what_it_wrote(self):
        for kind, gate, stray in (("requirements", None, f"{DESIGN_DIR}/plan.md"),
                                  ("plan", "requirements", f"{INTENT_DIR}/notes.md"),
                                  ("tasks", "plan", f"{DESIGN_DIR}/plan.md")):
            with self.subTest(kind=kind):
                project = Project()
                self.addCleanup(project.close)
                self.project = project
                project.env[f"CLAUDE_STRAY_{kind.upper()}"] = stray
                report = self.started()
                # Approve every gate up to the step that strays.
                for before in GATES[:GATES.index(gate) + 1] if gate else ():
                    report = self.give(before)
                self.assert_failed(report, f"lane-{kind}", f"`{stray}`")

    def test_the_plan_that_rewrites_the_approved_requirements_fails_its_lane(self):
        self.project.env["CLAUDE_STRAY_PLAN"] = f"{DESIGN_DIR}/requirements.md"
        self.expect(self.started(), "paused", "review-requirements")
        self.assert_failed(self.give("requirements"), "lane-plan", f"`{DESIGN_DIR}/requirements.md` was changed")

    def test_every_file_spec_kits_plan_writes_passes_its_lane(self):
        outputs = [f"{DESIGN_DIR}/{name}" for name in ("data-model.md", "quickstart.md", "contracts/api.md",
                                                        "contracts/events/order.schema.json")]
        self.project.env["CLAUDE_ALSO_PLAN"] = os.pathsep.join(outputs)
        self.expect(self.started(), "paused", "review-requirements")
        self.expect(self.give("requirements"), "paused", "review-plan")
        self.assertEqual(self.project.design_files(), ["contracts", "data-model.md", "plan.md", "quickstart.md",
                                                       "requirements.md", "research.md"])
        self.assertEqual((self.project.root / DESIGN_DIR / "requirements.md").read_text(), REQUIREMENTS)

    def test_once_the_person_undoes_the_stray_write_a_resume_goes_on(self):
        self.project.env["CLAUDE_STRAY_REQUIREMENTS"] = f"{DESIGN_DIR}/plan.md"
        self.assert_failed(self.started(), "lane-requirements", "plan.md")
        (self.project.root / DESIGN_DIR / "plan.md").unlink()
        self.expect(self.go("resume", self.run_id), "paused", "review-requirements")


class Harness(Driven):
    """In a harness the design lives in the harness, and every path in it is relative to the repository at repo/."""
    harness = True

    def test_a_run_completes_with_the_design_in_the_harness(self):
        report = self.completed()
        self.assertEqual(report["design"], DESIGN_DIR)
        self.assertFalse((self.project.root / "repo" / "specs").exists())
        self.assertIn("`repo/`", self.project.calls()[0]["argv"][1])

    def test_a_path_written_from_the_harness_fails_after_the_plan(self):
        self.project.env["CLAUDE_RESEARCH"] = RESEARCH.replace("the payment library", "repo/src/payments.py")
        self.expect(self.started(), "paused", "review-requirements")
        self.assert_failed(self.give("requirements"), "plan-written", "research.md` line", "without `repo/`")


class Verdict(Driven):
    """A design run takes only its own gates' verdicts, and only at the gate it is paused at."""

    def assert_refused(self, proc, *said):
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(len(proc.stderr.strip().splitlines()), 1, proc.stderr)
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, proc.stderr)
        state = self.project.state(self.run_id)
        self.assertEqual((state["status"], state["current_step_id"]), ("paused", "review-requirements"))
        self.assertEqual(len(self.project.calls()), 1)

    def test_a_verdict_for_another_gate_or_the_intent_runs_gates_is_refused(self):
        self.started()
        for gate, value in (("plan", "approve"), ("tasks", "approve"), ("premise", "write the spec"),
                            ("grill", "approve")):
            with self.subTest(gate=gate):
                proc, _ = self.project.drive("verdict", self.run_id, gate, value)
                self.assert_refused(proc, f"takes no {gate} verdict", f"{VERDICT} {self.run_id} requirements")

    def test_a_value_that_is_not_the_gates_is_refused(self):
        self.started()
        proc, _ = self.project.drive("verdict", self.run_id, "requirements", "write the spec")
        self.assert_refused(proc, "not a requirements verdict")

    def test_a_resume_at_a_gate_is_refused_naming_the_verdict_command(self):
        self.started()
        proc, _ = self.project.drive("resume", self.run_id)
        self.assert_refused(proc, "paused at the requirements gate",
                            f'{VERDICT} {self.run_id} requirements "<approve|reject>"')


class Workflow(unittest.TestCase):
    """The workflow as written: what runs before and after each agent, and what the drive and the skill rely on."""

    def setUp(self):
        self.steps = steps()
        self.ids = [s["id"] for s in self.steps]

    def test_the_run_checks_the_project_the_feature_and_its_freeze_before_any_agent_and_again_at_its_end(self):
        self.assertEqual(self.ids[:4], ["preflight", "check-design", "freeze-check", "where"])
        self.assertIn('preflight.py "$ISSUE" design', self.steps[0]["run"])
        self.assertEqual(self.ids[-2:], ["freeze-check-end", "release-feature"])
        self.assertEqual(self.steps[-2]["run"], self.steps[2]["run"])
        self.assertIn('spec_folder.py release "$SPECIFY_FEATURE_DIRECTORY"', self.steps[-1]["run"])

    def test_every_agent_step_runs_between_a_lane_mark_and_a_lane_check_allowing_only_its_own_files(self):
        allowed = {"requirements": '"$SPECIFY_FEATURE_DIRECTORY/requirements.md"',
                   "plan": " ".join(f'"$SPECIFY_FEATURE_DIRECTORY/{name}"' for name in (
                       "plan.md", "research.md", "data-model.md", "quickstart.md", "contracts")),
                   "tasks": '"$SPECIFY_FEATURE_DIRECTORY/tasks.md"'}
        agents = [i for i, s in enumerate(self.steps) if s.get("type") == "prompt" or "command" in s]
        self.assertEqual([self.ids[i] for i in agents], list(allowed))
        for i in agents:
            step = self.steps[i]["id"]
            with self.subTest(step=step):
                mark, check, written = self.steps[i - 1], self.steps[i + 1], self.steps[i + 2]
                self.assertEqual(mark["id"], f"lane-mark-{step}")
                self.assertIn(f"lane.py mark \".specify/workflows/runs/{{{{ context.run_id }}}}/lane-{step}.json\"",
                              mark["run"])
                self.assertEqual(check["id"], f"lane-{step}")
                self.assertTrue(check["run"].endswith(f"lane-{step}.json\" {allowed[step]}"), check["run"])
                self.assertEqual(written["id"], f"{step}-written")
                self.assertTrue(written["run"].endswith(f'design.py written "$FEATURE" {step}'), written["run"])

    def test_each_gate_shows_its_file_aborts_on_reject_and_is_followed_by_the_check_that_refuses_markers(self):
        for gate, name in zip(GATES, ("requirements.md", "plan.md", "tasks.md")):
            with self.subTest(gate=gate):
                i = self.ids.index(f"review-{gate}")
                step = self.steps[i]
                self.assertEqual(step["show_file"], f"specs/design/{{{{ inputs.feature }}}}/{name}")
                self.assertEqual((step["verdict_input"], step["on_reject"]), (f"{gate}_verdict", "abort"))
                self.assertEqual(self.ids[i - 1], f"{gate}-written")
                self.assertEqual(self.ids[i + 1], f"{gate}-after-review")
                self.assertTrue(self.steps[i + 1]["run"].endswith(f'design.py check "$FEATURE" {gate}'))
                self.assertIn(f"{gate}-after-review", drive.MARKER_CHECKS)

    def test_the_drives_gates_are_both_workflows_and_each_runs_steps_are_its_own(self):
        gates = {}
        for path in (PLAN_WORKFLOW, DESIGN_WORKFLOW):
            gates.update({s["id"]: (s["verdict_input"], tuple(s["options"])) for s in steps(path)
                          if s.get("type") == "gate"})
        self.assertEqual({step: (key, options) for step, key, options in drive.GATES.values()}, gates)
        self.assertEqual(set(self.ids) & {s["id"] for s in steps(PLAN_WORKFLOW)},
                         {"preflight", "where", "release-feature"})

    def test_every_shell_step_runs_a_whetstone_script_isolated_and_splices_no_input_into_the_shell(self):
        for step in self.steps:
            if step.get("type") == "shell":
                with self.subTest(step=step["id"]):
                    self.assertTrue(step["run"].startswith("python3 -I -B .specify/extensions/whetstone-plan/"
                                                           "scripts/"), step["run"])
                    self.assertNotIn("inputs.", step["run"])
                    self.assertNotIn("gh ", step["run"])

    def test_the_agents_write_only_the_design_folder(self):
        for step in self.steps:
            text = step.get("prompt") or step.get("input", {}).get("args")
            if text:
                with self.subTest(step=step["id"]):
                    self.assertIn("specs/design/{{ inputs.feature }}", text)
                    self.assertIn("read-only to you", text)
                    self.assertFalse(step.get("capture"))

    def test_the_bundle_ships_the_workflow_at_its_version(self):
        bundle = yaml.safe_load((REPO / "bundle-plan" / "bundle.yml").read_text())
        version = yaml.safe_load(DESIGN_WORKFLOW.read_text())["workflow"]["version"]
        self.assertIn({"id": "whetstone-design", "version": version}, bundle["provides"]["workflows"])


class Skill(unittest.TestCase):
    """The skill drives the workflow as written: the verdict command spelled out, and only real steps named."""

    def setUp(self):
        self.text = SKILL.read_text()

    def test_the_extension_ships_the_skill_and_the_check(self):
        provides = yaml.safe_load((EXTENSION / "extension.yml").read_text())["provides"]
        self.assertIn({"name": "speckit.whetstone-plan.design", "file": "commands/design.md"},
                      [{k: c[k] for k in ("name", "file")} for c in provides["commands"]])
        self.assertIn("scripts/design.py", [s["file"] for s in provides["scripts"]])

    def test_each_verdict_is_spelled_as_the_ask_rule_matches_it(self):
        for gate in GATES:
            for value in drive.GATES[gate][2]:
                with self.subTest(gate=gate, value=value):
                    self.assertIn(f'`{VERDICT} <run_id> {gate} "{value}"`', self.text)
        self.assertIn("Never pass `approve` without the person saying so", self.text)

    def test_every_step_the_skill_names_is_the_workflows(self):
        ids = {s["id"] for s in steps()}
        named = set(re.findall(r"`(?:step: )?([a-z]+(?:-[a-z]+)+)`", self.text))
        named -= {"whetstone-design", "speckit-whetstone-plan-scope", "open_markers", "after-person"}
        named = {n for n in named if not n.startswith("speckit-")}
        self.assertTrue(named, self.text)
        self.assertEqual(named - ids, set())
        for check in ("check-design", "freeze-check", "freeze-check-end", "lane-requirements", "lane-plan",
                      "lane-tasks", "requirements-written", "tasks-after-review"):
            self.assertIn(check, named)

    def test_the_skill_runs_the_driver_isolated_from_the_path_it_names_and_reads_no_value_inside_a_command(self):
        text = re.sub(r"\s+", " ", self.text)
        self.assertIn("`DRIVE` is `.specify/extensions/whetstone-plan/scripts/drive.py`", text)
        self.assertIn("run it as `python3 -I -B <script> ...`", text)
        self.assertNotRegex(text, r"`python3 DRIVE")
        self.assertNotIn("$(", self.text)

    def test_a_linear_issue_is_taken_by_its_identifier_and_a_missing_intent_is_scoped_by_it(self):
        text = re.sub(r"\s+", " ", self.text)
        self.assertIn("with no `#` a Linear issue's identifier, `ABC-123`, whose folder's name has it in lower case", text)
        self.assertIn("`/speckit-whetstone-plan-scope` and the issue as they gave it (`#123`, or `ABC-123` with no `#`)",
                      text)

    def test_the_steps_of_a_linear_features_run_read_its_whole_identifier(self):
        self.assertEqual(drive._step_env(drive.DESIGN, {"feature": "abc-7-demo"}),
                         {"ISSUE": "abc-7", "FEATURE": "abc-7-demo",
                          "SPECIFY_FEATURE_DIRECTORY": "specs/design/abc-7-demo"})

    def test_the_skill_starts_the_run_through_the_driver_and_never_signs(self):
        self.assertIn("`python3 -I -B DRIVE design <FEATURE>`", self.text)
        self.assertIn("You run `freeze.py sign` only when the message the person typed to start this turn asks you to sign\n"
                      "the feature", self.text)
        self.assertIn("the tool gate reads that message and refuses the sign otherwise", self.text)
        self.assertNotIn("specify workflow run", self.text)


if __name__ == "__main__":
    unittest.main()

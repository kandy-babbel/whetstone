"""The skill that builds a story, and the extension's README, say what build.py does: every command they name is one it
takes, in the form the install's ask rule matches, and every status, step, verdict and field it reports is explained."""
import ast
import os
import re
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import yaml
from paths import BUILD_EXTENSION, BUILD_SCRIPTS, PY, REPO

import build

SCRIPT = BUILD_SCRIPTS / "build.py"
SOURCE = SCRIPT.read_text()
SKILL = BUILD_EXTENSION / "commands" / "story.md"
README = BUILD_EXTENSION / "README.md"
ACTIONS = ("start", "resume", "accept", "status")  # in the order of the parser
STATUSES = set(re.findall(r'(?:\["status"\] = |"status": |status=)"([a-z]+)"', SOURCE))
STEPS = set(re.findall(r'(?:\.at\(|"step": )"([a-z-]+)"', SOURCE))


def usage(*args) -> str:
    """What build.py's own parser says of a command; it exits 0 only for one it has."""
    done = subprocess.run([*PY, str(SCRIPT), *args, "--help"], capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(f"build.py has no {args}: {done.stderr}")
    return re.sub(r"\s+", " ", done.stdout)


class Commands(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text()
        self.named = re.findall(rf"{re.escape(build.BUILD)} ([^`\n]*)`", self.text)

    def test_the_extension_ships_the_skill(self):
        provides = yaml.safe_load((BUILD_EXTENSION / "extension.yml").read_text())["provides"]
        self.assertIn({"name": "speckit.whetstone-build.story", "file": "commands/story.md"},
                      [{k: c[k] for k in ("name", "file")} for c in provides["commands"]])

    def test_the_parser_has_every_command_the_skill_names_and_the_skill_names_each_it_has(self):
        self.assertEqual({command.split()[0] for command in self.named}, set(ACTIONS))
        self.assertIn(f"{{{','.join(ACTIONS)}}}", usage())
        for command in self.named:
            with self.subTest(command=command):
                self.assertEqual(command.split()[1:], ["<feature>", "<story>"])
                self.assertRegex(usage(command.split()[0]), r"\] feature story ")

    def test_only_start_takes_the_base_the_skill_adds(self):
        self.assertIn("add `--base <ref>` to `start`", self.text)
        self.assertEqual({action for action in ACTIONS if "--base" in usage(action)}, {"start"})

    def test_each_command_has_the_form_the_ask_rule_matches(self):
        rule = re.search(r'"Bash\((python3 [^"]*whetstone-build/scripts/build\.py) \*\)"',
                         (REPO / "install.sh").read_text())
        self.assertEqual(rule[1], build.BUILD)
        # No other spelling: every mention of the script with a command is one of those found above.
        self.assertEqual(len(re.findall(r"build\.py (?:start|resume|accept|status)\b", self.text)), len(self.named))

    def test_the_readme_lists_the_parsers_commands(self):
        listed = re.findall(r"^build\.py ([a-z]+) <feature> <story>", README.read_text(), re.M)
        self.assertEqual(tuple(listed), ACTIONS)


class Prompts(unittest.TestCase):
    """What the prompts ask for is what build.py reads: the stand-in agents of the other tests answer rightly whatever
    these say."""

    def setUp(self):
        self.builder, self.root_cause = ((BUILD_EXTENSION / "prompts" / f"{agent}.md").read_text()
                                         for agent in ("builder", "root-cause"))

    def test_the_builder_is_asked_for_an_outcome_that_counts(self):
        lines = re.findall(r"^\w+: \w+$", self.builder.split("## Your answer\n")[1], re.M)
        self.assertEqual([m and m[1] for m in map(build._OUTCOME.match, lines)], ["done", "blocked"])

    def test_the_root_cause_agent_is_asked_for_a_verdict_that_counts(self):
        answer = self.root_cause.split("## Your answer\n")[1]
        self.assertEqual(set(re.findall(r"^- `(\w+)`: ", answer, re.M)), set(build.VERDICTS))
        sample = re.search(r"^\{.*\}$", answer, re.M)[0]
        for verdict in build.VERDICTS:
            self.assertEqual(build._verdict(sample.replace("<verdict>", verdict)),
                             {"verdict": verdict, "why": "<text>"})

    def test_the_builder_is_told_every_path_it_may_not_change(self):
        told = re.search(r"leave these alone: (.*?)\.\n- ", self.builder, re.S)[1]
        self.assertEqual({path.rstrip("/") for path in re.findall(r"`([^`]+)`", told)},
                         {*build.workspace.PROTECTED, ".git"})
        self.assertIn("decision record folders", told)


    def test_what_keeps_an_agent_in_its_lane_is_said(self):
        for text, rules in ((self.builder, (
                "Change no git state", "Never make a check pass by weakening it", "Write only in this clone",
                "No push, no pull request", "Read no credentials. Start no subagent", 
                "What git ignores is not delivered", "do not look for another way to do the same thing")),
                            (self.root_cause, (
                "You change nothing", "Do not write in the clone or the spec, and do not change git state",
                "Reach no network. Start no subagent", "Be strict", "and not in the change"))):
            for rule in rules:
                with self.subTest(rule=rule):
                    self.assertIn(rule, re.sub(r"\s+", " ", text))


class OneWayToAskGit(unittest.TestCase):
    """git is run by the few functions that stop at an exit status nobody expected, and by nothing else: what could not
    be read is then never taken for what is not there."""

    def test_nothing_runs_git_past_them(self):
        found = set()
        for path in (*sorted(BUILD_SCRIPTS.glob("*.py")), Path(build.freeze.__file__)):
            for function in ast.walk(ast.parse(path.read_text())):
                if not isinstance(function, (ast.FunctionDef, ast.Module)):
                    continue
                inside = function.body if isinstance(function, ast.FunctionDef) else [
                    each for each in function.body if not isinstance(each, (ast.FunctionDef, ast.ClassDef))]
                for call in (node for each in inside for node in ast.walk(each) if isinstance(node, ast.Call)):
                    runs = ast.unparse(call.func)
                    if (runs in ("isolated_git.raw", "isolated_git.run") or runs.startswith("subprocess.")
                            and call.args and "'git'" in ast.unparse(call.args[0])):
                        found.add((path.name, function.name if isinstance(function, ast.FunctionDef) else ""))
        self.assertEqual(found, {("workspace.py", "_run"), ("workspace.py", "_persons_git"), ("freeze.py", "_git")})

    def test_every_other_status_a_call_takes_for_an_answer_is_one_of_these(self):
        """A status added here is a failure read as an answer, unless git says just that by it."""
        found = []
        for path in (*sorted(BUILD_SCRIPTS.glob("*.py")), Path(build.freeze.__file__)):
            for call in (node for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Call)):
                said = {word.arg: ast.unparse(word.value) for word in call.keywords}
                if said.get("ok", "ok") != "ok":
                    found.append((path.name, said["ok"]))
        self.assertEqual(sorted(found), [
            ("build.py", "(0, 128)"),       # rev-parse: the ref names nothing, which `_commit` asks after
            *[("freeze.py", "(0, 1)")] * 2,     # rev-parse: the ref names nothing, or nothing that is a commit
            *[("workspace.py", "(0, 1)")] * 3,  # config: not set
            ("workspace.py", "range(-64, 256)")])  # a fetch, after which what is still missing is asked

    def test_each_of_them_stops_at_a_status_that_is_not_expected(self):
        with tempfile.TemporaryDirectory() as none, unittest.mock.patch.dict(
                os.environ, {"LC_ALL": "C", "GIT_CEILING_DIRECTORIES": str(Path(none).resolve().parent)}):
            for ask in (lambda **how: build.workspace._run("-C", none, "rev-parse", "HEAD", what="x", **how),
                        lambda **how: build.workspace._persons_git(Path(none), "rev-parse", "HEAD", what="x", **how),
                        lambda **how: build.freeze._git(none, "rev-parse", "HEAD", what="x", **how)):
                with self.assertRaises((build.Stop, build.freeze.Stop)) as stopped:
                    ask()
                self.assertIn("git could not x: fatal: not a git repository", stopped.exception.lines[0])
                self.assertEqual(ask(ok=(0, 128)).returncode, 128)


class Reports(unittest.TestCase):
    def setUp(self):
        self.skill, self.readme = SKILL.read_text(), README.read_text()

    def test_the_statuses_and_steps_read_from_the_source_are_those_of_its_docstring(self):
        """Else a status spelled another way in build.py would go unseen here."""
        self.assertEqual(STATUSES, set(re.findall(r"^- ([a-z]+): ", build.__doc__, re.M)))
        named = re.search(r"at `step` \(([^)]*)\)", build.__doc__)[1]
        self.assertEqual(STEPS, set(re.split(r", | or ", named)))

    def test_every_status_is_explained_and_no_other(self):
        self.assertEqual(set(re.findall(r"^- \*\*`([a-z]+)`\*\*: ", self.skill, re.M)), STATUSES)
        self.assertEqual(set(re.findall(r"^\| `([a-z]+)` \| ", self.readme, re.M)), STATUSES)

    def test_every_step_a_build_can_fail_at_is_explained(self):
        failed = re.search(r"^- \*\*`failed`\*\*: (.*?)\n- ", self.skill, re.M | re.S)[1]
        self.assertEqual({step for step in STEPS if f"`{step}`: " in re.sub(r"\s+", " ", failed)}, STEPS)
        row = re.search(r"^\| `failed` \|.*$", self.readme, re.M)[0]
        self.assertEqual({step for step in STEPS if f"`{step}`" in row}, STEPS)

    def test_every_verdict_is_explained(self):
        for verdict in build.VERDICTS:
            with self.subTest(verdict=verdict):
                self.assertIn(f"`{verdict}`", self.skill)
                self.assertIn(f"`{verdict}`", self.readme)

    def test_the_readme_names_every_field_of_the_report(self):
        section = self.readme.split("## The report\n")[1].split("\n## ")[0]
        for name in (*build.SHOWN, "clone", "folder", "bring"):
            with self.subTest(field=name):
                self.assertIn(f"`{name}`", section)


class Promised(unittest.TestCase):
    def test_the_skill_and_the_readme_give_the_agents_times(self):
        self.assertEqual(build.TIME, {"builder": 2 * 3600, "root-cause": 20 * 60})
        for text, said in ((SKILL, "the builder may take up to two hours, and the root-cause agent up to twenty "
                                   "minutes"),
                           (README, "builder is stopped after two hours, the root-cause agent after twenty minutes")):
            with self.subTest(text.name):
                self.assertIn(said, re.sub(r"\s+", " ", text.read_text()))

    def test_a_folder_in_use_is_never_the_one_to_delete(self):
        self.assertIn("Never do it for a story whose `status` is `running` and not cut off",
                      re.sub(r"\s+", " ", SKILL.read_text()))


class ThePersonDecides(unittest.TestCase):
    def test_what_is_the_persons_stays_theirs(self):
        text = re.sub(r"\s+", " ", SKILL.read_text())
        for rule in ("**Resume**, only when the person says so",
                     "**Accept**, only for `held`, and only when the person says in this session",
                     "**Start again**, only when the person says so",
                     "Never edit, commit or run anything in the clone",
                     "Never push, never open a pull request",
                     "run it only when they ask, exactly as the report gives it"):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_one_of_a_runs_own_agents_does_nothing_with_it(self):
        self.assertIn("Then do nothing with this skill", SKILL.read_text())
        self.assertIn(f"`${build.gate.CLONE_ENV}` is set", SKILL.read_text())


if __name__ == "__main__":
    unittest.main()

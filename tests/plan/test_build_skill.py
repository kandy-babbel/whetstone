"""The skill that builds a story, and the extension's README, say what build.py does: every command they name is one it
takes, in the form the install's ask rule matches, and every status, step, verdict and field it reports is explained."""
import re
import subprocess
import unittest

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

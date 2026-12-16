"""preflight.py: the harness rules, the checkout's top level, and Spec Kit's git extension and lifecycle hooks.

The workflow-level cases are in test_drive_workflow.py; here the script runs on its own, in throwaway checkouts.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from paths import PY, SCRIPTS

import preflight
import yaml  # Spec Kit's own dependency, which writes extensions.yml

SCRIPT = SCRIPTS / "preflight.py"
REGISTRY = {"extensions": {
    "grill": {"enabled": True, "registered_commands": {"claude": ["speckit.grill.me"]}},
    "critique": {"enabled": True, "registered_commands": {"claude": ["speckit.critique.run"]}},
}}
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "init.defaultBranch=main")


def hook(extension, command, enabled=True):
    """A hook entry as Spec Kit registers it."""
    return {"extension": extension, "command": command, "enabled": enabled, "optional": True, "priority": 10,
            "prompt": f"Execute {command}?", "description": "a description long enough to wrap " * 3,
            "condition": None}


def extensions_yml(hooks, **dump):
    """extensions.yml as Spec Kit writes it (HookExecutor.save_project_config)."""
    return yaml.dump({"installed": sorted({h["extension"] for hs in hooks.values() for h in hs}),
                      "settings": {"auto_execute_hooks": True}, "hooks": hooks},
                     default_flow_style=False, sort_keys=False, allow_unicode=True, **dump)


class LiveHooks(unittest.TestCase):
    """live_hooks(text): the hooks Spec Kit's specify, plan or tasks command would run, read without PyYAML."""

    def test_an_enabled_lifecycle_hook_is_live_and_a_disabled_one_is_not(self):
        text = extensions_yml({
            "before_specify": [hook("git", "speckit.git.feature")],
            "after_tasks": [hook("git", "speckit.git.commit", enabled=False), hook("tick", "speckit.tick.x")],
            "before_implement": [hook("lint", "speckit.lint.run")],
        })
        self.assertEqual(preflight.live_hooks(text), ["before_specify (git)", "after_tasks (tick)"])

    def test_hooks_that_specify_extension_disable_turned_off_are_not_live(self):
        hooks = {e: [hook("git", "speckit.git.commit", enabled=False)] for e in preflight.LIFECYCLE}
        for dump in ({}, {"indent": 4}):
            with self.subTest(dump=dump):
                self.assertEqual(preflight.live_hooks(extensions_yml(hooks, **dump)), [])

    def test_only_a_bare_false_disables_a_hook(self):
        """`'false'` is a string, which Spec Kit runs."""
        for enabled, live in (("false", []), ("False", []), ("'false'", ["before_plan (z)"]),
                              ("no", ["before_plan (z)"]), ("true", ["before_plan (z)"])):
            with self.subTest(enabled=enabled):
                text = f"hooks:\n  before_plan:\n    -\n      extension: z\n      enabled: {enabled}  # note\n"
                self.assertEqual(preflight.live_hooks(text), live)

    def test_a_hook_with_no_enabled_field_is_live(self):
        self.assertEqual(preflight.live_hooks("hooks:\n  after_plan:\n  - command: speckit.x\n"),
                         ["after_plan (no extension named)"])

    def test_hooks_written_in_another_form_count_as_live(self):
        for text in ("hooks: {before_specify: [{extension: git, enabled: false}]}\n",
                     "hooks:\n  after_specify: [{extension: git}]\n",
                     "{hooks: {before_tasks: [{extension: git}]}}\n"):
            with self.subTest(text=text):
                self.assertTrue(preflight.live_hooks(text))
                self.assertIn("(unread)", preflight.live_hooks(text)[0])

    def test_no_hooks_is_nothing(self):
        for text in ("", "installed: []\n", "hooks: {}\n", "hooks:\n  after_specify: []\n", "hooks:\n- x\n"):
            with self.subTest(text=text):
                self.assertEqual(preflight.live_hooks(text), [])


class Issue(unittest.TestCase):
    def test_a_github_number_or_a_linear_identifier_in_lower_case_passes_and_anything_else_stops(self):
        for issue, stopped in (("7", False), ("abc-7", False), ("ABC-7", True), ("abc-07", True), ("abc", True),
                               ("7-x", True), ("abc-7-x", True)):
            with self.subTest(issue):
                found = preflight.stops(issue, [], REGISTRY, "")
                self.assertEqual(any("the issue is" in f for f in found), stopped, found)


class GitExtension(unittest.TestCase):
    def test_spec_kits_git_extension_enabled_is_a_stop_and_disabled_is_not(self):
        for enabled, stopped in ((True, True), (False, False)):
            registry = json.loads(json.dumps(REGISTRY))
            registry["extensions"]["git"] = {"enabled": enabled, "registered_commands": {}}
            found = preflight.stops("7", [], registry, "")
            self.assertEqual(any("`git` extension" in f for f in found), stopped, found)


class Layout(unittest.TestCase):
    """The project is a checkout's top level; a `repo` entry there makes it a harness, valid only with a local clone
    of its own at `repo/`."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root = self.tmp / "harness"
        self.git("init", "-q", str(self.root))
        (self.root / ".specify" / "extensions").mkdir(parents=True)
        (self.root / ".specify" / "extensions" / ".registry").write_text(json.dumps(REGISTRY))

    def git(self, *args, cwd=None):
        subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True)

    def clone(self, name):
        """A repository with a commit, outside the harness."""
        path = self.tmp / name
        self.git("init", "-q", str(path))
        self.git("-C", str(path), "commit", "-q", "--allow-empty", "-m", "x")
        return path

    def preflight(self, cwd=None):
        return subprocess.run([*PY, str(SCRIPT), "7"], cwd=cwd or self.root, capture_output=True, text=True,
                              env={**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                                   "TYPESAFE_API_KEY": "test-key"})

    def assert_stopped(self, *said, cwd=None):
        proc = self.preflight(cwd)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(len(proc.stderr.strip().splitlines()), 1, proc.stderr)
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, proc.stderr)

    def test_a_repository_passes(self):
        proc = self.preflight()
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_a_harness_with_a_local_clone_at_repo_passes(self):
        self.git("clone", "-q", str(self.clone("origin")), str(self.root / "repo"))
        proc = self.preflight()
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_a_repo_that_is_a_link_or_a_file_stops(self):
        (self.root / "repo").symlink_to(self.clone("elsewhere"), target_is_directory=True)
        self.assert_stopped("`repo` is a symbolic link", "install.sh --plan --harness")
        (self.root / "repo").unlink()
        (self.root / "repo").write_text("")
        self.assert_stopped("`repo` is not a directory")

    def test_a_repo_without_a_git_directory_of_its_own_stops(self):
        """A plain folder, a worktree of another repository, and a `.git` that is a link are not local clones."""
        repo = self.root / "repo"
        repo.mkdir()
        self.assert_stopped("`repo/.git` is not a directory", "rename `repo/`")
        repo.rmdir()
        other = self.clone("other")
        self.git("-C", str(other), "worktree", "add", "-q", str(repo))
        self.assert_stopped("`repo/.git` is not a directory")
        self.git("-C", str(other), "worktree", "remove", "--force", str(repo))
        repo.mkdir()
        (repo / ".git").symlink_to(other / ".git", target_is_directory=True)
        self.assert_stopped("`repo/.git` is not a directory")

    def test_a_repo_whose_git_directory_git_does_not_take_stops(self):
        """An empty `.git` is no repository, so git answers for the harness around it."""
        (self.root / "repo" / ".git").mkdir(parents=True)
        self.assert_stopped("git sees", "as the repository under `repo/`")

    def test_a_project_outside_any_checkout_stops(self):
        plain = self.tmp / "plain"
        (plain / ".specify" / "extensions").mkdir(parents=True)
        (plain / ".specify" / "extensions" / ".registry").write_text(json.dumps(REGISTRY))
        self.assert_stopped("not in a git checkout", cwd=plain)

    def test_a_project_below_the_top_level_stops_naming_it(self):
        below = self.root / "dev" / "demo"
        (below / ".specify" / "extensions").mkdir(parents=True)
        (below / ".specify" / "extensions" / ".registry").write_text(json.dumps(REGISTRY))
        self.assert_stopped("below the top level", str(self.root), cwd=below)

    def test_a_usage_error_exits_2(self):
        for args in ((), ("7", "build"), ("7", "design", "x")):
            with self.subTest(args=args):
                proc = subprocess.run([*PY, str(SCRIPT), *args], cwd=self.root, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(len(proc.stderr.strip().splitlines()), 1, proc.stderr)
                self.assertIn("Next step:", proc.stderr)


class Gate(unittest.TestCase):
    """The tool gate needs its key, and stop limits it can read."""

    def test_no_key_or_a_bad_limit_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "whetstone-plan-config.yml"
            with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": "k"}), \
                    mock.patch.object(preflight.gate, "CONFIG", config):
                self.assertEqual(preflight.gate_stops(), [])
                config.write_text("adr_folders: []\ngate_denials_in_all: 0\n")
                [stop] = preflight.gate_stops()
                self.assertIn("gate_denials_in_all", stop)
                self.assertIn("Next step:", stop)
            with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(preflight.gate, "CONFIG", config):
                config.unlink()
                [stop] = preflight.gate_stops()
                self.assertIn("TYPESAFE_API_KEY", stop)


class Modes(unittest.TestCase):
    """Intent mode runs grill and critique; Design mode runs Spec Kit's own plan and tasks, and needs neither."""

    def test_intent_mode_needs_grill_and_critique_and_design_mode_neither(self):
        for mode, stopped in (("intent", {"grill", "critique"}), ("design", set())):
            with self.subTest(mode=mode):
                found = preflight.stops("7", [], {"extensions": {}}, "", preflight.MODES[mode])
                self.assertEqual({e for e in ("grill", "critique") if any(f"`{e}` extension" in f for f in found)},
                                 stopped, found)

    def test_design_mode_still_stops_on_the_git_extension_and_a_live_plan_or_tasks_hook(self):
        registry = {"extensions": {"git": {"enabled": True, "registered_commands": {}}}}
        hooks = extensions_yml({"after_tasks": [hook("other", "speckit.other.commit")]})
        found = preflight.stops("7", [], registry, hooks, preflight.MODES["design"])
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any("`git` extension" in f for f in found), found)

    def test_the_cli_takes_the_mode_after_the_issue_and_defaults_to_intent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            subprocess.run([*GIT, "init", "-q", str(root)], check=True, capture_output=True)
            (root / ".specify" / "extensions").mkdir(parents=True)
            (root / ".specify" / "extensions" / ".registry").write_text(json.dumps({"extensions": {}}))
            env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "TYPESAFE_API_KEY": "k"}
            for args, code in ((("7",), 1), (("7", "intent"), 1), (("7", "design"), 0)):
                with self.subTest(args=args):
                    proc = subprocess.run([*PY, str(SCRIPT), *args], cwd=root, capture_output=True, text=True,
                                          env=env)
                    self.assertEqual(proc.returncode, code, proc.stderr)


if __name__ == "__main__":
    unittest.main()

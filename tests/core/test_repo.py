"""The repository under review stays what `setup` recorded: its layout, its HEAD and, new, the tree of the change. A
`repo/` that is not a plain local clone is refused before an earlier run's files are moved."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from paths import PY, SCRIPTS
import lockdown
from gitfixture import GIT_ENV, commit, git, init, install, tempdir, tmpdir

IGNORE = ".review/\n.specify/workflows/runs/\n.specify/**/.cache/\n.specify/.*.lock\n__pycache__/\n"
# A step of Whetstone's own, run in the project: record what setup records, or check as the guard does.
DRIVER = f"""
import json, sys
sys.path.insert(0, {str(SCRIPTS)!r})
import repo
from pathlib import Path
R = Path(".review")
if sys.argv[1] == "record":
    R.mkdir(exist_ok=True)
    (R / "root").write_text(str(repo.ROOT) + "\\n")
    (R / "head").write_text(repo.git("rev-parse", "HEAD") + "\\n")
    (R / "tree").write_text(repo.change_tree() + "\\n")
else:
    print(json.dumps(repo.errors()))
"""


def step(project, what):
    done = subprocess.run([*PY, "-c", DRIVER, what], cwd=project, capture_output=True, text=True, env=GIT_ENV)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout) if what == "errors" else None


class TreeFreeze(unittest.TestCase):
    """Agents read the files as they are now; the report must describe the tree setup recorded. So before every agent
    step the working tree must still give that tree."""

    def in_repo(self):
        project = init(tempdir(self) / "project")
        commit(project, "base", {"a.py": "a = 1\n", ".gitignore": IGNORE})
        return project, project

    def harness(self):
        origin = init(tempdir(self) / "origin")
        commit(origin, "base", {"a.py": "a = 1\n"})
        harness = init(tempdir(self) / "harness")
        commit(harness, "install", {".gitignore": IGNORE + "repo/\n"})
        git(harness, "clone", "-q", str(origin), "repo")
        return harness, harness / "repo"

    def test_each_layout(self):
        for layout in (self.in_repo, self.harness):
            with self.subTest(layout.__name__):
                project, code = layout()
                (code / "b.py").write_text("b = 2\n")  # an uncommitted change is part of the change under review
                step(project, "record")
                self.assertEqual(step(project, "errors"), [])
                # The guard builds its tree apart: the recorded tree's objects stay, and nothing is left behind.
                self.assertTrue((project / ".review" / "tmp" / "objects").is_dir())
                self.assertEqual(sorted(p.name for p in (project / ".review").iterdir()),
                                 ["head", "root", "tmp", "tree"])
                for change in (lambda: (code / "a.py").write_text("a = 2\n"),
                               lambda: (code / "c.py").write_text("new\n"),
                               lambda: (code / "b.py").unlink()):
                    change()
                    errors = step(project, "errors")
                    self.assertEqual(len(errors), 1, errors)
                    self.assertIn("the working tree changed during the run", errors[0])
                    self.assertIn("start a new run", errors[0])
                    git(code, "checkout", "-q", "--", "a.py")
                    (code / "c.py").unlink(missing_ok=True)
                    (code / "b.py").write_text("b = 2\n")
                    self.assertEqual(step(project, "errors"), [])

    def test_an_ignored_file_is_not_the_change(self):
        project, code = self.in_repo()
        step(project, "record")
        (project / ".review" / "scratch.json").write_text("{}")
        self.assertEqual(step(project, "errors"), [])


class Setup(unittest.TestCase):
    """`whetstone.py setup` and `guard`, run as the workflow runs them, in a project with Whetstone installed."""

    def env(self):
        env = {k: v for k, v in GIT_ENV.items() if k not in ("SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE", "CLAUDE_CONFIG_DIR")}
        return {**env, lockdown.ENV: lockdown.EXTRA_ARGS, "TMPDIR": str(tmpdir(self)),
                "PYTHONPYCACHEPREFIX": str(tempdir(self)), "HOME": str(tempdir(self)), "WHETSTONE_RUN_ID": "test-run",
                "TYPESAFE_API_KEY": "test-key"}

    def whetstone(self, project, command, env):
        script = ".specify/extensions/whetstone-core/scripts/whetstone.py"
        return subprocess.run([sys.executable, "-I", "-B", script, command], cwd=project, capture_output=True,
                              text=True, env=env)

    def install(self, project, extra=None):
        install(project)
        files = {".gitignore": IGNORE + (extra or ""),
                 ".specify/extensions/whetstone-core/whetstone-core-config.yml": "base_ref: main\n"}
        commit(project, "install Whetstone", files)

    def earlier_run(self, project):
        review = project / ".review"
        (review / "current").mkdir(parents=True)
        (review / "branch").write_text("old\n")
        (review / "ledger.json").write_text("{}\n")
        return sorted(str(p.relative_to(review)) for p in review.rglob("*"))

    def test_a_repo_that_is_not_a_plain_clone_is_refused_before_the_earlier_run_moves(self):
        origin = init(tempdir(self) / "origin")
        commit(origin, "base", {"a.py": "a = 1\n"})
        elsewhere = tempdir(self)
        git(origin, "worktree", "add", "-q", str(elsewhere / "wt"))
        git(elsewhere, "clone", "-q", str(origin), "clone")
        for name, make in (("a link", lambda h: (h / "repo").symlink_to(elsewhere / "clone")),
                           ("a worktree's .git file", lambda h: shutil.copytree(elsewhere / "wt", h / "repo",
                                                                                 symlinks=True))):
            with self.subTest(name):
                harness = init(tempdir(self) / "harness")
                self.install(harness, "repo/\n")
                make(harness)
                before = self.earlier_run(harness)
                done = self.whetstone(harness, "setup", self.env())
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("the repository under review", done.stderr)
                self.assertIn("repo", done.stderr)
                after = sorted(str(p.relative_to(harness / ".review")) for p in (harness / ".review").rglob("*"))
                self.assertEqual(after, before)

    def test_the_guard_and_the_report_refuse_a_working_tree_that_changed(self):
        project = init(tempdir(self) / "project")
        commit(project, "base", {"a.py": "a = 1\n"})
        self.install(project)
        git(project, "checkout", "-q", "-b", "feature")
        commit(project, "feature", {"a.py": "a = 2\n"})
        env = self.env()
        done = self.whetstone(project, "setup", env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout)["changed_files"], 1)
        done = self.whetstone(project, "guard", env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        (project / "a.py").write_text("a = 3\n")
        done = self.whetstone(project, "guard", env)
        self.assertEqual(done.returncode, 1)
        self.assertIn("the working tree changed during the run", done.stderr)
        done = self.whetstone(project, "report", env)  # after the last agent step, as before every other
        self.assertEqual(done.returncode, 1)
        self.assertIn("the working tree changed during the run", done.stderr)
        self.assertFalse((project / ".review" / "report.json").exists())

    def test_setup_refuses_files_a_branch_commits_under_whetstones_state(self):
        """Ignored is not untracked: a compiled script, a claim cache or a ledger a branch commits there would be
        trusted as Whetstone's own."""
        for path in (".review/pyc/x.cpython-313.pyc", ".review/claim-cache.json",
                     ".specify/workflows/runs/r1/state.json"):
            with self.subTest(path):
                project = init(tempdir(self) / "project")
                commit(project, "base", {"a.py": "a = 1\n"})
                self.install(project)
                git(project, "checkout", "-q", "-b", "feature")
                (project / path).parent.mkdir(parents=True, exist_ok=True)
                (project / path).write_text("planted\n")
                git(project, "add", "-f", path)
                commit(project, "plant", {"a.py": "a = 2\n"})
                done = self.whetstone(project, "setup", self.env())
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("git tracks files under .review/ or .specify/workflows/runs/", done.stderr)
                self.assertIn(path, done.stderr)

    def test_setup_refuses_a_widening_project_settings_file(self):
        project = init(tempdir(self) / "project")
        self.install(project)
        commit(project, "settings", {".claude/settings.json": json.dumps(
            {"permissions": {"additionalDirectories": ["/"]}})})
        done = self.whetstone(project, "setup", self.env())
        self.assertEqual(done.returncode, 1)
        self.assertIn(".claude/settings.json sets permissions.additionalDirectories", done.stderr)
        self.assertFalse((project / ".review").exists())

    def test_setup_needs_the_gates_key_and_readable_stop_limits(self):
        project = init(tempdir(self) / "project")
        self.install(project)
        env = {k: v for k, v in self.env().items() if k != "TYPESAFE_API_KEY"}
        done = self.whetstone(project, "setup", env)
        self.assertEqual(done.returncode, 1)
        self.assertIn("TYPESAFE_API_KEY is not set", done.stderr)
        commit(project, "limits", {".specify/extensions/whetstone-core/whetstone-core-config.yml":
                                   "base_ref: main\ngate_denials_in_a_row: 0\n"})
        done = self.whetstone(project, "setup", self.env())
        self.assertEqual(done.returncode, 1)
        self.assertIn("gate_denials_in_a_row", done.stderr)

    def test_setup_refuses_the_0_9_0_flags_naming_the_export(self):
        project = init(tempdir(self) / "project")
        self.install(project)
        env = self.env()
        env[lockdown.ENV] = env[lockdown.ENV].replace(',"Edit(~/**)","WebFetch","WebSearch"', "")
        done = self.whetstone(project, "setup", env)
        self.assertEqual(done.returncode, 1)
        self.assertIn("lockdown.py flags", done.stderr)


if __name__ == "__main__":
    unittest.main()

"""Whetstone's own git ignores replace refs and grafts: whoever can write the reviewed clone's .git could otherwise
change the diff the agents review, or the base it is taken from."""
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from paths import REPO
import lockdown
from gitfixture import commit, git, init, tempdir


class ReplaceRefs(unittest.TestCase):
    def setUp(self):
        self.repo = init(tempdir(self) / "r")
        self.base = commit(self.repo, "base", {"a.py": "ok()\n"})
        self.head = commit(self.repo, "feature", {"f.py": "evil()\n"})
        evil = git(self.repo, "rev-parse", "HEAD:f.py")
        (self.repo / "benign.txt").write_text("benign()\n")
        benign = git(self.repo, "hash-object", "-w", "benign.txt")
        (self.repo / "benign.txt").unlink()
        git(self.repo, "replace", evil, benign)

    def test_plain_git_shows_the_replacement(self):
        # The attack works on git as it is configured by default: otherwise the next test would prove nothing.
        self.assertIn("+benign()", git(self.repo, "diff", self.base, self.head))

    def test_whetstone_git_shows_the_real_blob(self):
        diff = lockdown.git("-C", str(self.repo), "diff", self.base, self.head)
        self.assertIn("+evil()", diff)
        self.assertNotIn("benign", diff)


class Grafts(unittest.TestCase):
    def setUp(self):
        self.repo = init(tempdir(self) / "r")
        self.base = commit(self.repo, "base", {"a.py": "ok()\n"})
        self.main = commit(self.repo, "main moves on", {"b.py": "later()\n"})
        git(self.repo, "checkout", "-q", "-b", "feature", self.base)
        self.feature = commit(self.repo, "feature", {"f.py": "evil()\n"})
        # A graft that makes the feature commit a child of main's tip: the merge-base would move up to it, and the
        # diff from there would hide everything main does not have.
        grafts = Path(git(self.repo, "rev-parse", "--absolute-git-dir")) / "info" / "grafts"
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(f"{self.feature} {self.main}\n")

    def test_plain_git_moves_the_merge_base(self):
        self.assertEqual(git(self.repo, "merge-base", "main", "feature"), self.main)

    def test_whetstone_git_keeps_the_true_merge_base(self):
        self.assertEqual(lockdown.git("-C", str(self.repo), "merge-base", "main", "feature"), self.base)


class Environment(unittest.TestCase):
    def test_every_trusted_git_call_gets_the_environment(self):
        env = lockdown.git_env()
        for key, value in {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null",
                           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}.items():
            with self.subTest(key=key):
                self.assertEqual(env[key], value)
        self.assertIn("core.hooksPath=/dev/null", lockdown.git_cmd())


# What every one of Whetstone's own gits must set: no user or system config or attributes, no prompt, no replace refs
# or grafts, no hooks or file system monitor, and no grafts hint in its error messages.
ISOLATING_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1",
                 "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null"}
ISOLATING_OPTS = {"core.hooksPath=/dev/null", "core.fsmonitor=false", "core.attributesFile=/dev/null",
                  "advice.graftFileDeprecated=false"}


def planner_git():
    sys.path.insert(0, str(REPO / "extensions" / "whetstone-plan" / "scripts"))
    try:
        import isolated_git
    finally:
        sys.path.pop(0)
    return isolated_git


def wgit_body() -> str:
    return re.search(r"^wgit\(\) \(\n(.*?)\n\)", (REPO / "install.sh").read_text(), re.S | re.M).group(1)


def install_git() -> str:
    """install.sh's git as the install sets it up: `die`, the read of your ignore rules, then wgit."""
    text = (REPO / "install.sh").read_text()
    die = re.search(r"^die\(\) .*$", text, re.M).group(0)
    read = re.search(r"^read_excludes\(\) \{\n.*?\n\}\n", text, re.S | re.M).group(0)
    return f"{die}\n{read}read_excludes\nwgit() (\n{wgit_body()}\n)\n"


class ThreeGits(unittest.TestCase):
    """The review's git, the planner's and install.sh's are written apart, since they install apart; they must not
    drift."""

    def test_each_sets_what_isolates_it(self):
        isolated_git = planner_git()
        shell = " ".join(wgit_body().replace("\\\n", " ").split())
        gits = {"review": (lockdown.GIT_ENV, lockdown.GIT_OPTS), "planner": (isolated_git.ENV, isolated_git.OPTS),
                "install.sh": (dict(re.findall(r"\b(GIT_[A-Z_]+)=(\S+)", shell)), re.findall(r"-c (\S+)", shell))}
        for name, (env, opts) in gits.items():
            with self.subTest(name):
                self.assertLessEqual(ISOLATING_ENV.items(), env.items())
                self.assertLessEqual(ISOLATING_OPTS, {o for o in opts if o != "-c"})

    def gits(self, env):
        """Each git, run in `env` as the caller's environment: a function of git's arguments to its stdout."""
        isolated_git = planner_git()

        def review(*args):
            with mock.patch.dict(os.environ, env, clear=True):
                return subprocess.run(lockdown.git_cmd(*args), capture_output=True, text=True,
                                      env=lockdown.git_env()).stdout

        def planner(*args):
            with mock.patch.dict(os.environ, env, clear=True):
                return isolated_git.run(*args).stdout

        def install(*args):
            script = f"set -eu\n{install_git()}wgit \"$@\""
            return subprocess.run(["sh", "-c", script, "wgit", *args], capture_output=True, text=True,
                                  env=env).stdout
        return {"review": review, "planner": planner, "install.sh": install}

    def test_each_keeps_your_ignores_and_drops_your_attributes_and_git_variables(self):
        """A file your git ignores is ignored, by your core.excludesFile or, with none set, by git's default per-user
        ignore file; your attributes file is not read; a GIT_* variable you exported does not reach it."""
        home = tempdir(self)
        repo = init(home / "r")
        commit(repo, "base", {"a.txt": "a\n"})
        for name in ("yours.log", "default.log", "seen.log"):
            (repo / name).write_text("x\n")
        (home / "my-ignore").write_text("yours.log\n")
        (home / "xdg" / "git").mkdir(parents=True)
        (home / "xdg" / "git" / "ignore").write_text("default.log\n")
        (home / "xdg" / "git" / "attributes").write_text("*.txt filter=planted\n")
        base = {"PATH": os.environ["PATH"], "HOME": str(home), "XDG_CONFIG_HOME": str(home / "xdg"),
                "GIT_INDEX_FILE": str(home / "no-such-index")}
        cases = {"core.excludesFile set": ("[core]\n\texcludesFile = ~/my-ignore\n", {"seen.log", "default.log"}),
                 "none set": ("", {"seen.log", "yours.log"})}
        for case, (config, untracked) in cases.items():
            (home / ".gitconfig").write_text(config)
            for name, git_ in self.gits(base).items():
                with self.subTest(case=case, git=name):
                    status = git_("-C", str(repo), "status", "--porcelain", "--untracked-files=all")
                    self.assertEqual({line[3:] for line in status.splitlines()}, untracked, status)
                    attr = git_("-C", str(repo), "check-attr", "filter", "--", "a.txt")
                    self.assertEqual(attr.strip(), "a.txt: filter: unspecified")

    def test_each_reads_your_ignores_from_the_config_git_config_global_names(self):
        home = tempdir(self)
        repo = init(home / "r")
        commit(repo, "base", {"a.txt": "a\n"})
        for name in ("yours.log", "seen.log"):
            (repo / name).write_text("x\n")
        (home / "my-ignore").write_text("yours.log\n")
        (home / "elsewhere.gitconfig").write_text("[core]\n\texcludesFile = ~/my-ignore\n")
        base = {"PATH": os.environ["PATH"], "HOME": str(home), "XDG_CONFIG_HOME": str(home / "xdg"),
                "GIT_CONFIG_GLOBAL": str(home / "elsewhere.gitconfig")}
        for name, git_ in self.gits(base).items():
            with self.subTest(git=name):
                status = git_("-C", str(repo), "status", "--porcelain", "--untracked-files=all")
                self.assertEqual({line[3:] for line in status.splitlines()}, {"seen.log"}, status)

    def test_a_config_git_cannot_read_stops_the_review_the_planner_and_the_install(self):
        home = tempdir(self)
        (home / ".gitconfig").write_text("[core\n")
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "XDG_CONFIG_HOME": str(home / "xdg")}
        for name, module in (("review", lockdown), ("planner", planner_git())):
            with self.subTest(name), mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(SystemExit) as stopped:
                    module.person_excludes()
                self.assertIn("git could not read your core.excludesFile", str(stopped.exception.code))
        with self.subTest("install.sh"):
            done = subprocess.run(["sh", "-c", f"set -eu\n{install_git()}wgit status 2>/dev/null || die wrong"],
                                  capture_output=True, text=True, env=env)
            self.assertEqual(done.returncode, 1)
            self.assertIn("install.sh: git could not read your core.excludesFile", done.stderr)
            self.assertNotIn("wrong", done.stderr)

    def test_a_command_that_reads_a_commit_prints_no_grafts_hint(self):
        # Plain git with GIT_GRAFT_FILE set prints a five-line hint here, which error messages would quote.
        repo = init(tempdir(self) / "r")
        commit(repo, "base", {"a.py": "ok()\n"})
        done = subprocess.run(lockdown.git_cmd("log", "-1", "--format=%h"), cwd=repo, capture_output=True, text=True,
                              env=lockdown.git_env())
        self.assertEqual((done.returncode, done.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()

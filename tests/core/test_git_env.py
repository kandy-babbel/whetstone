"""Whetstone's own git ignores replace refs and grafts: whoever can write the reviewed clone's .git could otherwise
change the diff the agents review, or the base it is taken from."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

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


# What every one of Whetstone's own gits must set: no user or system config, no prompt, no replace refs or grafts, no
# hooks or file system monitor, and no grafts hint in its error messages.
ISOLATING_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
                 "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null"}
ISOLATING_OPTS = {"core.hooksPath=/dev/null", "core.fsmonitor=false", "advice.graftFileDeprecated=false"}


class ThreeGits(unittest.TestCase):
    """The review's git, the planner's and install.sh's are written apart, since they install apart; they must not
    drift."""

    def test_each_sets_what_isolates_it(self):
        sys.path.insert(0, str(REPO / "extensions" / "whetstone-plan" / "scripts"))
        try:
            import isolated_git
        finally:
            sys.path.pop(0)
        wgit = re.search(r"^wgit\(\) \{\n(.*?)\n\}", (REPO / "install.sh").read_text(), re.S | re.M).group(1)
        shell = " ".join(wgit.replace("\\\n", " ").split())
        gits = {"review": (lockdown.GIT_ENV, lockdown.GIT_OPTS), "planner": (isolated_git.ENV, isolated_git.OPTS),
                "install.sh": (dict(re.findall(r"\b(GIT_[A-Z_]+)=(\S+)", shell)), re.findall(r"-c (\S+)", shell))}
        for name, (env, opts) in gits.items():
            with self.subTest(name):
                self.assertLessEqual(ISOLATING_ENV.items(), env.items())
                self.assertLessEqual(ISOLATING_OPTS, {o for o in opts if o != "-c"})

    def test_a_command_that_reads_a_commit_prints_no_grafts_hint(self):
        # Plain git with GIT_GRAFT_FILE set prints a five-line hint here, which error messages would quote.
        repo = init(tempdir(self) / "r")
        commit(repo, "base", {"a.py": "ok()\n"})
        done = subprocess.run(lockdown.git_cmd("log", "-1", "--format=%h"), cwd=repo, capture_output=True, text=True,
                              env=lockdown.git_env())
        self.assertEqual((done.returncode, done.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()

"""Whetstone's own git ignores replace refs and grafts: whoever can write the reviewed clone's .git could otherwise
change the diff the agents review, or the base it is taken from."""
import unittest
from pathlib import Path

import paths  # noqa: F401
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


if __name__ == "__main__":
    unittest.main()

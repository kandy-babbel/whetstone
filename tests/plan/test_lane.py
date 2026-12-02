"""lane.py: a planning step may change only the paths it is given; HEAD and the branch stay; in a harness, nothing in
repo/ changes.

Each case marks a throwaway checkout, changes it as a step might, and checks it, running the script as a workflow step
does, from the project root.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import PY, SCRIPTS

SCRIPT = SCRIPTS / "lane.py"
GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "init.defaultBranch=main")
BASELINE = ".specify/workflows/runs/r1/lane-plan.json"
DESIGN = "specs/design/7-demo"


def git(where, *args) -> str:
    return subprocess.run([*GIT, "-C", str(where), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


class Checkout:
    """A committed checkout with a tracked file, one dirty file and one untracked file; in a harness, with a clone of
    its own at repo/, which the harness ignores."""

    def __init__(self, harness=False):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "project"
        git(self._tmp.name, "init", "-q", str(self.root))
        self.write("src/app.py", "x = 1\n")
        self.write("dirty.txt", "committed\n")
        self.write(".gitignore", "build/\n" + ("repo/\n" if harness else ""))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "start")
        self.write("dirty.txt", "dirty at mark\n")
        self.write("notes.txt", "untracked at mark\n")
        if harness:
            self.repo = self.root / "repo"
            git(self.root, "init", "-q", str(self.repo))
            (self.repo / "lib.py").write_text("y = 1\n")
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-q", "-m", "code")

    def close(self):
        self._tmp.cleanup()

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text)

    def lane(self, *args, cwd=None) -> subprocess.CompletedProcess:
        return subprocess.run([*PY, str(SCRIPT), *args], cwd=cwd or self.root, env=GIT_ENV, capture_output=True,
                              text=True)

    def mark(self, baseline=BASELINE):
        done = self.lane("mark", baseline)
        assert done.returncode == 0, done.stderr
        return done

    def check(self, *paths, baseline=BASELINE):
        return self.lane("check", baseline, *paths)


class Lane(unittest.TestCase):
    def setUp(self):
        self.checkout = Checkout()
        self.addCleanup(self.checkout.close)
        self.checkout.mark()

    def assert_passes(self, done):
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")

    def assert_refused(self, done, *said, lines=None):
        self.assertEqual(done.returncode, 1, done.stderr)
        found = done.stderr.strip().splitlines()
        for line in found:
            self.assertIn("Next step:", line)
        if lines is not None:
            self.assertEqual(len(found), lines, done.stderr)
        for phrase in said:
            self.assertIn(phrase, done.stderr)

    def test_writes_in_the_paths_given_pass(self):
        self.checkout.write(f"{DESIGN}/plan.md", "a plan\n")
        self.checkout.write(f"{DESIGN}/contracts/api.md", "an api\n")
        self.checkout.write(".specify/feature.json", '{"feature_directory": "specs/design/7-demo"}\n')
        self.assert_passes(self.checkout.check(DESIGN, ".specify/feature.json"))
        self.assert_passes(self.checkout.check(f"./{DESIGN}/", ".specify/feature.json"))

    def test_nothing_changed_passes_with_no_path_given(self):
        self.assert_passes(self.checkout.check())

    def test_a_new_file_elsewhere_fails_naming_it_and_the_lane(self):
        self.checkout.write(f"{DESIGN}/plan.md", "a plan\n")
        self.checkout.write("src/new.py", "z = 1\n")
        self.assert_refused(self.checkout.check(DESIGN), "`src/new.py` was added", f"(`{DESIGN}`)", lines=1)

    def test_a_path_given_allows_what_is_under_it_not_a_sibling_sharing_its_prefix(self):
        self.checkout.write(f"{DESIGN}-other/plan.md", "x\n")
        self.assert_refused(self.checkout.check(DESIGN), f"`{DESIGN}-other/plan.md` was added")

    def test_changing_or_removing_a_tracked_file_fails(self):
        self.checkout.write("src/app.py", "x = 2\n")
        self.assert_refused(self.checkout.check(DESIGN), "`src/app.py` was changed")
        git(self.checkout.root, "checkout", "--", "src/app.py")
        self.assert_passes(self.checkout.check(DESIGN))
        (self.checkout.root / "src" / "app.py").unlink()
        self.assert_refused(self.checkout.check(DESIGN), "`src/app.py` was removed")

    def test_a_file_dirty_at_mark_fails_once_changed_and_passes_untouched(self):
        self.assert_passes(self.checkout.check(DESIGN))
        self.checkout.write("dirty.txt", "changed again\n")
        self.assert_refused(self.checkout.check(DESIGN), "`dirty.txt` was changed")
        self.checkout.write("dirty.txt", "committed\n")
        self.assert_refused(self.checkout.check(DESIGN), "`dirty.txt` was changed")

    def test_an_untracked_file_removed_or_a_file_staged_fails(self):
        (self.checkout.root / "notes.txt").unlink()
        self.assert_refused(self.checkout.check(DESIGN), "`notes.txt` was removed")
        self.checkout.write("notes.txt", "untracked at mark\n")
        git(self.checkout.root, "add", "dirty.txt")
        self.assert_refused(self.checkout.check(DESIGN), "`dirty.txt` was changed", lines=1)

    def test_spec_kits_run_state_may_change_and_feature_json_only_when_given(self):
        self.checkout.write(".specify/workflows/runs/r1/state.json", "{}\n")
        self.checkout.write(".specify/workflows/runs/r2/state.json", "{}\n")
        self.assert_passes(self.checkout.check(DESIGN))
        self.checkout.write(".specify/feature.json", "{}\n")
        self.assert_refused(self.checkout.check(DESIGN), "`.specify/feature.json` was added")
        self.assert_passes(self.checkout.check(DESIGN, ".specify/feature.json"))

    def test_files_git_ignores_are_not_compared(self):
        self.checkout.write("build/out.txt", "ignored\n")
        self.assert_passes(self.checkout.check(DESIGN))

    def test_a_moved_head_fails(self):
        before = git(self.checkout.root, "rev-parse", "HEAD")
        git(self.checkout.root, "commit", "-q", "--allow-empty", "-m", "a step's commit")
        self.assert_refused(self.checkout.check(DESIGN), f"HEAD moved from `{before}`", "commits nothing")
        git(self.checkout.root, "reset", "-q", "--soft", before)
        self.assert_passes(self.checkout.check(DESIGN))

    def test_a_switched_branch_fails(self):
        git(self.checkout.root, "switch", "-q", "-c", "7-demo")
        self.assert_refused(self.checkout.check(DESIGN), "branch changed from `refs/heads/main` to `refs/heads/7-demo`",
                            lines=1)
        git(self.checkout.root, "switch", "-q", "--detach")
        self.assert_refused(self.checkout.check(DESIGN), "to `None`")

    def test_mark_refuses_an_existing_baseline(self):
        before = (self.checkout.root / BASELINE).read_bytes()
        done = self.checkout.lane("mark", BASELINE)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("exists", done.stderr)
        self.assertIn("Next step:", done.stderr)
        self.assertEqual((self.checkout.root / BASELINE).read_bytes(), before)

    def test_a_baseline_in_the_project_is_not_itself_a_change(self):
        self.checkout.mark("lane.json")
        self.assert_passes(self.checkout.check(baseline="lane.json"))

    def test_the_baseline_records_head_the_branch_and_the_listed_paths(self):
        record = json.loads((self.checkout.root / BASELINE).read_text())
        self.assertEqual(record["schema"], "whetstone.lane/1")
        self.assertIsNone(record["repo"])
        project = record["project"]
        self.assertEqual(project["head"], git(self.checkout.root, "rev-parse", "HEAD"))
        self.assertEqual(project["branch"], "refs/heads/main")
        self.assertEqual(sorted(project["status"]), ["dirty.txt", "notes.txt"])
        self.assertEqual(project["status"]["notes.txt"][0], "??")

    def test_a_path_outside_the_project_cannot_be_given(self):
        for path in ("../x", "/abs", ".", "", f"{DESIGN}/../../.."):
            with self.subTest(path=path):
                done = self.checkout.check(path)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn("not a path inside the project", done.stderr)

    def test_a_baseline_it_cannot_read_stops_the_check(self):
        for text in (None, "{", '{"schema": "other"}', '{"schema": "whetstone.lane/1", "project": {}}'):
            with self.subTest(text=text):
                if text is not None:
                    self.checkout.write("bad.json", text)
                done = self.checkout.check(DESIGN, baseline="bad.json" if text is not None else "missing.json")
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn("start the run again", done.stderr)

    def test_outside_a_git_checkout_or_below_its_top_level_it_cannot_run(self):
        with tempfile.TemporaryDirectory() as outside:
            env = {**GIT_ENV, "GIT_CEILING_DIRECTORIES": str(Path(outside).parent)}
            done = subprocess.run([*PY, str(SCRIPT), "mark", "lane.json"], cwd=outside, env=env, capture_output=True,
                                  text=True)
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertFalse((Path(outside) / "lane.json").exists())
        done = self.checkout.lane("mark", "lane.json", cwd=self.checkout.root / "src")
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("below the top level", done.stderr)

    def test_usage_other_than_mark_or_check_is_refused(self):
        for args in ((), ("mark",), ("mark", "a", "b"), ("check",), ("verify", BASELINE)):
            with self.subTest(args=args):
                done = self.checkout.lane(*args)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn("Usage:", done.stderr)


class Harness(unittest.TestCase):
    """In a harness the clone at repo/ is the code, which no planning step changes."""

    def setUp(self):
        self.checkout = Checkout(harness=True)
        self.addCleanup(self.checkout.close)
        self.checkout.mark()

    def test_writes_in_the_harness_lane_pass(self):
        self.checkout.write(f"{DESIGN}/plan.md", "a plan\n")
        done = self.checkout.check(DESIGN)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_write_under_repo_fails(self):
        (self.checkout.repo / "lib.py").write_text("y = 2\n")
        (self.checkout.repo / "new.py").write_text("z = 1\n")
        done = self.checkout.check(DESIGN)
        self.assertEqual(done.returncode, 1, done.stderr)
        for said in ("`repo/lib.py` was changed", "`repo/new.py` was added", "never changes the code under `repo/`"):
            self.assertIn(said, done.stderr)

    def test_a_commit_or_a_switch_in_repo_fails(self):
        git(self.checkout.repo, "commit", "-q", "--allow-empty", "-m", "a step's commit")
        done = self.checkout.check(DESIGN)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("`repo/`'s HEAD moved", done.stderr)
        git(self.checkout.repo, "reset", "-q", "--soft", "HEAD~1")
        git(self.checkout.repo, "switch", "-q", "-c", "other")
        done = self.checkout.check(DESIGN)
        self.assertIn("`repo/`'s branch changed", done.stderr)

    def test_no_path_under_repo_may_be_given(self):
        for path in ("repo", "repo/src", "./repo/x"):
            with self.subTest(path=path):
                done = self.checkout.check(path)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn("under `repo/`", done.stderr)

    def test_repo_going_away_fails(self):
        (self.checkout.root / "repo").rename(self.checkout.root / "moved")
        done = self.checkout.check(DESIGN, "moved")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("`repo/` went away", done.stderr)

    def test_a_repo_that_is_no_clone_of_its_own_stops_the_mark(self):
        other = Checkout()
        self.addCleanup(other.close)
        (other.root / "repo").mkdir()
        done = other.lane("mark", BASELINE)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("`repo/.git` is not a directory", done.stderr)


if __name__ == "__main__":
    unittest.main()

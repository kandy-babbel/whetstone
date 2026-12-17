"""story.py: the spec a build is made from, as committed: copied out, checked, and the story read from it.

Each case runs in a throwaway project, a repository or a harness, with a signed intent and its whole design committed.
"""
import contextlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from paths import PY, REPO, SCRIPTS
from test_design import FILES, SPEC

import story

FEATURE = "7-demo"
ADR = "docs/adr/0001-store.md"
GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"}
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "init.defaultBranch=main")


def git(where, *args) -> str:
    return subprocess.run([*GIT, "-C", str(where), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


class Project(unittest.TestCase):
    harness = False
    feature = FEATURE

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.dest = Path(tmp.name).resolve() / "project", Path(tmp.name).resolve() / "spec"
        git(tmp.name, "init", "-q", str(self.root))
        code = self.root / "repo" if self.harness else self.root
        if self.harness:
            git(tmp.name, "init", "-q", str(code))
            (self.root / ".gitignore").write_text("repo/\n")
        self.write(code / ADR, "# Store\n")
        self.commit(code)
        self.intent, self.design = (self.root / "specs" / tier / self.feature for tier in ("intent", "design"))
        self.write(self.intent / "spec.md", SPEC)
        for name, text in FILES.items():
            self.write(self.design / name, text)
        here = contextlib.chdir(self.root)
        here.__enter__()
        self.addCleanup(here.__exit__, None, None, None)
        self.sign()
        self.commit()

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def sign(self):
        git(self.root, "add", "-A", "specs")
        subprocess.run([*PY, str(SCRIPTS / "freeze.py"), "sign", self.feature], check=True, capture_output=True)

    def commit(self, where=None):
        git(where or self.root, "add", "-A")
        git(where or self.root, "commit", "-q", "-m", "x")

    def edit(self, name, old, new):
        path = self.design / name
        self.assertIn(old, path.read_text())
        path.write_text(path.read_text().replace(old, new))
        self.commit()

    def export(self, at="HEAD"):
        story.export(at, self.feature, self.dest)

    def read(self, name="US1"):
        self.export()
        return story.read(self.dest, self.feature, name)

    def assert_stops(self, code, *said, call):
        with self.assertRaises(story.Stop) as stopped:
            call()
        self.assertEqual(stopped.exception.code, code, stopped.exception.lines)
        for line in stopped.exception.lines:
            self.assertIn("Next step:", line)
            self.assertNotIn("\n", line)
        for phrase in said:
            self.assertIn(phrase, str(stopped.exception))
        return stopped.exception.lines


class Export(Project):
    def test_both_tiers_are_copied_as_the_commit_has_them_not_as_the_working_tree_does(self):
        self.write(self.design / "contracts/api.md", "café\r\n")
        self.commit()
        (self.design / "plan.md").write_text("edited since\n")
        self.write(self.design / "new.md", "untracked\n")
        self.export()
        copied = {p.relative_to(self.dest).as_posix() for p in self.dest.rglob("*") if p.is_file()}
        self.assertEqual(copied, {f"specs/intent/{FEATURE}/{n}" for n in ("spec.md", "FREEZE")}
                         | {f"specs/design/{FEATURE}/{n}" for n in (*FILES, "contracts/api.md")})
        design = self.dest / "specs/design" / FEATURE
        self.assertEqual((design / "plan.md").read_text(), FILES["plan.md"])
        self.assertEqual((design / "contracts/api.md").read_bytes(),
                         git_bytes(self.root, f"HEAD:specs/design/{FEATURE}/contracts/api.md"))

    def test_a_missing_tier_names_the_step_that_writes_it(self):
        for tier, step in (("design", "/speckit-whetstone-plan-design"), ("intent", "/speckit-whetstone-plan-scope")):
            with self.subTest(tier=tier):
                git(self.root, "rm", "-rq", f"specs/{tier}")
                self.commit()
                self.assert_stops(1, f"specs/{tier}/{FEATURE}", step, "commit it", call=self.export)
        self.assertFalse(self.dest.exists())

    def test_a_link_a_linked_tier_or_a_submodule_is_refused(self):
        (self.design / "notes.md").symlink_to("/etc/hostname")
        self.commit()
        self.assert_stops(1, "links or submodules", "notes.md", call=self.export)
        (self.design / "notes.md").unlink()
        git(self.root, "update-index", "--add", "--cacheinfo",
            f"160000,{git(self.root, 'rev-parse', 'HEAD')},specs/design/{FEATURE}/sub")
        git(self.root, "commit", "-q", "-m", "x")
        self.assert_stops(1, "links or submodules", "sub", call=self.export)
        self.design.rename(self.root / "elsewhere")
        self.design.symlink_to("../../elsewhere")
        self.commit()
        self.assert_stops(1, "there is no folder", call=self.export)
        self.assertFalse(self.dest.exists())

    def test_a_path_that_leaves_the_folder_is_refused_before_anything_is_written(self):
        """git writes no such tree itself, but a forged one can be fetched."""
        def tree(name, oid, mode=b"40000"):
            return self.made(["hash-object", "-t", "tree", "-w", "--literally", "--stdin"],
                             mode + b" " + name.encode() + b"\0" + bytes.fromhex(oid))
        out = tree("evil", self.made(["hash-object", "-w", "--stdin"], b"x\n"), b"100644")
        for _ in range(4):
            out = tree("..", out)
        tiers = {tier: self.made(["mktree"], f"040000 tree {oid}\t{FEATURE}\n".encode()) for tier, oid in (
            ("design", out), ("intent", git(self.root, "rev-parse", f"HEAD:specs/intent/{FEATURE}")))}
        specs = self.made(["mktree"], "".join(f"040000 tree {oid}\t{tier}\n" for tier, oid in tiers.items()).encode())
        top = self.made(["mktree"], f"040000 tree {specs}\tspecs\n".encode())
        commit = git(self.root, "commit-tree", "-m", "x", top)
        self.assert_stops(1, "../../../../evil", call=lambda: story.export(commit, FEATURE, self.dest))
        self.assertFalse((self.dest.parent / "evil").exists() or self.dest.exists())

    def made(self, args, data) -> str:
        return subprocess.run([*GIT, "-C", str(self.root), *args], input=data, check=True, capture_output=True,
                              env=GIT_ENV).stdout.decode().strip()

    def test_a_name_that_is_no_feature_or_no_commit_is_refused(self):
        self.assert_stops(2, "is not a feature", call=lambda: story.export("HEAD", "../7-demo", self.dest))
        for at in ("nowhere", "--all"):
            self.assert_stops(2, "is no commit", call=lambda: self.export(at))


def git_bytes(where, name) -> bytes:
    return subprocess.run([*GIT, "-C", str(where), "cat-file", "blob", name], check=True, capture_output=True,
                          env=GIT_ENV).stdout


class Check(Project):
    def check(self):
        self.export()
        story.check("HEAD", self.feature, self.dest)

    def test_a_signed_intent_with_a_design_that_traces_passes(self):
        self.check()

    def test_an_intent_changed_since_it_was_signed_stops(self):
        self.write(self.intent / "spec.md", SPEC + "\nMore.\n")
        self.commit()
        self.assert_stops(1, "differs from what FREEZE signed", call=self.check)

    def test_what_is_signed_but_not_committed_does_not_count(self):
        self.write(self.intent / "spec.md", SPEC + "\nMore.\n")
        self.commit()
        self.sign()
        self.assert_stops(1, "differs from what FREEZE signed", call=self.check)

    def test_a_design_that_does_not_trace_stops_with_every_line(self):
        self.edit("tasks.md", "[US2]", "[US1]")
        self.edit("plan.md", "A refund flips its order.", "[NEEDS CLARIFICATION: which?]")
        lines = self.assert_stops(1, "US2 has no task", "Open clarification markers", call=self.check)
        self.assertGreater(len(lines), 1)

    def test_a_design_check_that_cannot_run_says_so(self):
        (self.design / "plan.md").write_bytes(b"\xff\xfe")
        self.commit()
        self.assert_stops(2, "could not run", call=self.check)


class CheckInAHarness(Check):
    harness = True

    def test_a_path_written_from_the_harness_stops(self):
        self.edit("tasks.md", "src/refund.py", "repo/src/refund.py")
        lines = self.assert_stops(1, "writes a path from the harness", call=self.check)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith(f"`specs/design/{FEATURE}/tasks.md` line"), lines)


class Read(Project):
    def test_a_story_is_its_title_its_branch_and_its_task_lines(self):
        self.assertEqual(self.read("us1"), story.Story(
            FEATURE, "7", "US1", "A refund marks its order unpaid", "7-us1-a-refund-marks-its-order",
            ("- [ ] T001 [US1] Add the refund hook in src/refund.py",
             "- [x] T002 [P] [US1] Test it in tests/test_refund.py")))
        self.assertEqual(self.read("US2").tasks, ("- [ ] T003 [US2] Keep refunds in src/store.py",))

    def test_a_task_or_story_in_a_comment_or_an_example_is_none(self):
        self.edit("tasks.md", "## Phase 2",
                  "<!--\n- [ ] T001 [US1] no\n-->\n```text\n- [ ] T001 [US1] no\n```\n## Phase 2")
        self.edit("plan.md", "### US2", "<!--\n### US3: Not one\n-->\n### US2")
        self.assertEqual(len(self.read().tasks), 2)
        self.assert_stops(1, "US1, US2", call=lambda: self.read("US3"))

    def test_a_story_plan_md_does_not_have_names_those_it_has(self):
        for code, name in ((1, "US9"), (2, "1"), (2, "US01"), (2, "../US1")):
            with self.subTest(name=name):
                self.assert_stops(code, f"`{name}`", "US1, US2", call=lambda: self.read(name))


class Branch(unittest.TestCase):
    def test_the_slug_is_at_most_five_words_and_forty_characters(self):
        for title, slug in (("A `Refund`: marks, its ORDER unpaid today", "a-refund-marks-its-order"),
                            ("Internationalisation of administration interfaces",
                             "internationalisation-of-administration"),
                            ("x" * 50, "x" * 40), ("café au lait", "caf-au-lait"), ("../../etc.lock", "etc-lock")):
            with self.subTest(title=title):
                self.assertEqual(story.branch("7-demo", "US2", title), f"7-us2-{slug}")

    def test_a_title_with_no_word_stops(self):
        with self.assertRaises(story.Stop) as stopped:
            story.branch("7-demo", "US1", "→ 日本")
        self.assertIn("Next step:", str(stopped.exception))

    def test_the_review_reads_the_issue_back_from_it(self):
        core = REPO / "extensions" / "whetstone-core" / "scripts"
        ask = "import sys; sys.path.insert(0, sys.argv[1]); import spec; print(spec.branch_issue(sys.argv[2]))"
        for feature, issue in (("7-demo", "7"), ("123-9-lives", "123"), ("abc-123-demo", "abc-123")):
            for title in ("3 retries", "A refund"):
                branch = story.branch(feature, "US1", title)
                with self.subTest(branch=branch):
                    said = subprocess.run([sys.executable, "-B", "-c", ask, str(core), branch], check=True,
                                          capture_output=True, text=True).stdout.strip()
                    self.assertEqual(said, issue)


if __name__ == "__main__":
    unittest.main()

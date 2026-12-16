"""no_spec.py: the spec.md of a `no spec needed` pick, written from the premise report, and told apart from a spec."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import PY, SCRIPTS
from test_premise_report import report
from test_design import SPEC

import no_spec
from premise_report import NO_SPEC

REASON = "a typo, fixed by the request"
NO_SPEC_REPORT = report(NO_SPEC, rests_on="needs-spec", reason=REASON, wrong="no")


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "specs" / "7-demo"
        self.report = self.root / "premise-report.md"
        self.report.write_text(NO_SPEC_REPORT)

    def run_cli(self, *args):
        return subprocess.run([*PY, str(SCRIPTS / "no_spec.py"), *args], cwd=self.root,
                              capture_output=True, text=True, check=False)

    def test_write_creates_the_folder_with_a_spec_md_that_says_no_spec_is_needed_and_nothing_else(self):
        done = self.run_cli("write", str(self.folder), str(self.report))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual([p.name for p in self.folder.iterdir()], ["spec.md"])
        lines = (self.folder / "spec.md").read_text().splitlines()
        self.assertIn("no spec", lines[0].lower())
        self.assertIn("Rests on: needs-spec", lines)
        self.assertIn(f"Reason: {REASON}", lines)

    def test_what_it_writes_is_a_no_spec_spec_md_and_a_spec_is_not(self):
        self.assertTrue(no_spec.is_no_spec(no_spec.text(NO_SPEC_REPORT)))
        for spec in (SPEC, "", "# Demo\n\nRests on: needs-spec\n"):
            with self.subTest(spec=spec[:20]):
                self.assertFalse(no_spec.is_no_spec(spec))

    def test_a_leading_front_matter_block_does_not_hide_which_one_it_is(self):
        """A person or another tool may put a front matter block at the top of either."""
        front_matter = "---\nowner: platform\nstatus: draft\n---\n"
        self.assertTrue(no_spec.is_no_spec(front_matter + no_spec.text(NO_SPEC_REPORT)))
        self.assertFalse(no_spec.is_no_spec(front_matter + SPEC))

    def test_a_second_no_spec_pick_writes_the_spec_md_again_from_its_own_report(self):
        """A rescope of a no-spec folder that picks `no spec needed` again."""
        self.run_cli("write", str(self.folder), str(self.report))
        self.report.write_text(report(NO_SPEC, rests_on="change-alters", reason="the request fixes it", wrong="no"))
        done = self.run_cli("write", str(self.folder), str(self.report))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        lines = (self.folder / "spec.md").read_text().splitlines()
        self.assertIn("Rests on: change-alters", lines)
        self.assertIn("Reason: the request fixes it", lines)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["spec.md"])

    def assert_kept(self, *said):
        done = self.run_cli("write", str(self.folder), str(self.report))
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        for phrase in (f"`{self.folder}/spec.md`", "Next step:", *said):
            self.assertIn(phrase, done.stderr)

    def test_a_spec_md_the_person_wrote_is_kept_naming_both_ways_on(self):
        self.folder.mkdir(parents=True)
        for spec in (SPEC.encode(), b"notes\r\n", b"", b"\xff\xfe not text"):
            with self.subTest(spec=spec[:20]):
                (self.folder / "spec.md").write_bytes(spec)
                self.assert_kept("rescope", "move it out of the folder")
                self.assertEqual((self.folder / "spec.md").read_bytes(), spec)

    def test_a_spec_md_that_is_a_link_is_not_written_through(self):
        """Not even one to a no-spec spec.md, or to nothing."""
        self.folder.mkdir(parents=True)
        target = self.root / "elsewhere.md"
        (self.folder / "spec.md").symlink_to(target)
        self.assert_kept("move it out of the folder")
        self.assertFalse(target.exists())
        target.write_text("# No spec needed\n")
        self.assert_kept("move it out of the folder")
        self.assertEqual(target.read_text(), "# No spec needed\n")

    def test_a_folder_named_spec_md_is_kept(self):
        (self.folder / "spec.md").mkdir(parents=True)
        self.assert_kept("move it out of the folder")

    def test_a_no_spec_spec_md_the_person_added_to_is_kept(self):
        """Its first line still says no spec is needed, so a rescope from it would start at the premise again."""
        self.folder.mkdir(parents=True)
        written = no_spec.text(NO_SPEC_REPORT)
        for spec in (written + "\n## Notes\n\nMine.\n", "---\nowner: platform\n---\n" + written,
                     written.replace("Reason:", "Mine.\nReason:"),
                     written.replace("Rests on: needs-spec", "Rests on: needs-spec, but see my notes"),
                     "# No spec needed\n" + SPEC):
            with self.subTest(spec=spec[:40]):
                (self.folder / "spec.md").write_text(spec)
                self.assert_kept("take the no-spec text out, from `# No spec needed` to the `Reason:` line", "rescope")
                self.assertEqual((self.folder / "spec.md").read_text(), spec)

    def test_a_spec_md_that_is_not_utf_8_is_to_be_saved_as_that_before_the_rescope_reads_it(self):
        self.folder.mkdir(parents=True)
        (self.folder / "spec.md").write_bytes(SPEC.encode("utf-16"))
        self.assert_kept("save it as UTF-8, leave this run and rescope")

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_a_spec_md_that_cannot_be_read_is_to_be_made_readable(self):
        self.folder.mkdir(parents=True)
        (self.folder / "spec.md").write_text(SPEC)
        (self.folder / "spec.md").chmod(0o200)
        self.assert_kept("make it readable, leave this run and rescope")

    def test_a_report_without_the_question_or_the_reason_writes_nothing_and_names_the_next_step(self):
        for unreadable in (report(NO_SPEC, reason=REASON, wrong="no"),
                           report(NO_SPEC, rests_on="needs-spec", wrong="no"),
                           NO_SPEC_REPORT + "Reason: another\n"):
            with self.subTest(unreadable=unreadable[-40:]):
                self.report.write_text(unreadable)
                done = self.run_cli("write", str(self.folder), str(self.report))
                self.assertEqual(done.returncode, 2)
                self.assertIn("Next step: run `premise_report.py check", done.stderr)
                self.assertFalse(self.folder.exists())

    def test_a_folder_that_cannot_be_written_names_the_path_and_says_to_clear_it(self):
        """The report is good: what is wrong is the path, and checking the report again would not fix it. Whether
        the run resumes is the skill's to say, not the script's."""
        (self.root / "specs").write_text("in the way\n")
        done = self.run_cli("write", str(self.folder), str(self.report))
        self.assertEqual(done.returncode, 2)
        for said in (str(self.root / "specs"), "Next step: make that path writable or clear what is in its way."):
            self.assertIn(said, done.stderr)
        for unsaid in ("premise_report.py check", "resume", "DRIVE"):
            self.assertNotIn(unsaid, done.stderr)

    def test_a_report_that_is_not_there_writes_nothing(self):
        done = self.run_cli("write", str(self.folder), str(self.root / "gone.md"))
        self.assertEqual(done.returncode, 2)
        self.assertFalse(self.folder.exists())

    def test_anything_but_write_with_a_folder_and_a_report_cannot_run(self):
        for args in ((), ("write", str(self.folder)), ("read", str(self.folder), str(self.report))):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args).returncode, 2)


if __name__ == "__main__":
    unittest.main()

"""critique_report.py: the review gate shows the report this run's critique step wrote, never an older one."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import PY, SCRIPTS

SCRIPT = SCRIPTS / "critique_report.py"
FEATURE = "specs/7-demo"
# Where the workflow keeps it: the run's own folder, which a Whetstone review ignores.
BASELINE = ".specify/workflows/runs/r1/critique-baseline.json"


class CritiqueReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / ".specify" / "workflows" / "runs" / "r1").mkdir(parents=True)
        # The folder is the one the script is given: what feature.json names is never read for it.
        (self.root / ".specify" / "feature.json").write_text(json.dumps({"feature_directory": "specs/8-other"}))
        (self.root / "specs" / "8-other" / "critiques").mkdir(parents=True)
        self.critiques = self.root / FEATURE / "critiques"
        self.critiques.mkdir(parents=True)

    def run_script(self, action, baseline=BASELINE):
        return subprocess.run([*PY, str(SCRIPT), action, FEATURE, baseline], cwd=self.root, capture_output=True,
                              text=True)

    def assert_one_line(self, proc, code, *said):
        """One line naming its next step, and no traceback."""
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertEqual(len(proc.stderr.strip().splitlines()), 1, proc.stderr)
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, proc.stderr)

    def test_an_earlier_runs_report_is_not_shown_when_this_run_wrote_none(self):
        (self.critiques / "critique-20990101-000000.md").write_text("old")
        self.assertEqual(self.run_script("mark").returncode, 0)
        self.assert_one_line(self.run_script("find"), 1, "wrote no report")

    def test_the_report_this_run_wrote_is_shown_even_when_an_older_one_sorts_after_it(self):
        (self.critiques / "critique-20990101-000000.md").write_text("old")
        self.run_script("mark")
        (self.critiques / "critique-20260930-120000.md").write_text("new")
        found = self.run_script("find")
        self.assertEqual(found.returncode, 0, found.stderr)
        self.assertEqual(json.loads(found.stdout), {"path": f"{FEATURE}/critiques/critique-20260930-120000.md"})

    def test_two_new_reports_are_refused(self):
        self.run_script("mark")
        (self.critiques / "critique-1.md").write_text("a")
        (self.critiques / "critique-2.md").write_text("b")
        self.assert_one_line(self.run_script("find"), 1, "2 reports")

    def test_mark_writes_only_the_baseline_it_is_given(self):
        before = sorted(p.relative_to(self.root) for p in (self.root / ".specify").rglob("*"))
        self.assertEqual(self.run_script("mark").returncode, 0)
        after = sorted(p.relative_to(self.root) for p in (self.root / ".specify").rglob("*"))
        self.assertEqual(sorted(set(after) - set(before)), [Path(BASELINE)])

    def test_find_without_mark_is_refused(self):
        (self.critiques / "critique-1.md").write_text("a")
        self.assert_one_line(self.run_script("find"), 1, "mark step did not run")

    def test_a_usage_error_exits_2_naming_the_next_step(self):
        for args in ((), ("mark", FEATURE), ("list", FEATURE, BASELINE)):
            with self.subTest(args=args):
                proc = subprocess.run([*PY, str(SCRIPT), *args], cwd=self.root, capture_output=True, text=True)
                self.assert_one_line(proc, 2, "Usage:")

    def test_a_baseline_it_cannot_write_or_read_exits_2_naming_the_next_step(self):
        self.assert_one_line(self.run_script("mark", ".specify/workflows/runs/r1"), 2, "IsADirectoryError")
        (self.root / BASELINE).write_text("not json")
        self.assert_one_line(self.run_script("find"), 2, "could not run")

    @unittest.skipIf(os.geteuid() == 0, "root reads any folder")
    def test_a_critiques_folder_it_cannot_list_exits_2_rather_than_reading_as_empty(self):
        self.critiques.chmod(0)
        self.addCleanup(self.critiques.chmod, 0o755)
        self.assert_one_line(self.run_script("mark"), 2, "PermissionError")


if __name__ == "__main__":
    unittest.main()

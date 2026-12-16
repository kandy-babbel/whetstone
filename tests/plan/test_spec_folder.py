"""spec_folder.py: the one check of the run's folder input before anything is written, of the folder `specify`
recorded after it ran, and the release of Spec Kit's pointer to it at the end of a run.

The checks are pure: they are handed what the project's `specs/`, the folder's spec.md and `.specify/feature.json`
hold, and read nothing.
"""
import itertools
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import PY, SCRIPTS

import no_spec
import spec_folder
from premise_report import NO_SPEC
from test_premise_report import report
from test_design import SPEC

FORM = "specs/intent/<issue>-<short-name>"
# K1: the form of a feature's name.
FEATURE = re.compile(r"^([1-9][0-9]*|[a-z][a-z0-9]*-[1-9][0-9]*)-[a-z0-9]+(-[a-z0-9]+)*$")
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "init.defaultBranch=main")


def problems(folder, issue, kind, existing, project="", left=()):
    """A project at the checkout's root, unless a test says where in the checkout it is."""
    return spec_folder.problems(folder, issue, kind, existing, project, list(left))


class Layout(unittest.TestCase):
    """A feature is `<issue>-<short-name>`: its intent in specs/intent/<feature>/, its design in
    specs/design/<feature>/."""

    def test_the_tiers_of_a_feature(self):
        self.assertEqual(spec_folder.intent_folder("7-demo"), "specs/intent/7-demo")
        self.assertEqual(spec_folder.design_folder("7-demo"), "specs/design/7-demo")

    def test_a_feature_name_is_the_issue_then_a_short_name(self):
        for name in ("7-x", "79-spec-folder-by-issue", "7-a1-b2", "10-0", "7", "07-x", "0-x", "7-", "7-X", "7-a_b",
                     "7-a--b", "7--a", "7-a-", "x-7", "7-a b", "7-x/y", "", "-7-x", "7-x\n", "abc-7-x", "a2-7-x-y", "abc-7",
                     "abc-07-x", "ABC-7-x", "abc-x-7", "2a-7-x", "abc--7-x", "abc-7-", "7-8-x"):
            with self.subTest(name=name):
                self.assertEqual(bool(spec_folder.FEATURE.fullmatch(name)), bool(FEATURE.fullmatch(name)))
        # `$` alone would let a trailing newline through.
        self.assertIsNone(spec_folder.FEATURE.fullmatch("7-x\n"))

    def test_a_feature_names_one_issue_shown_as_its_tracker_writes_it(self):
        for feature, issue, shown in (("7-x", "7", "#7"), ("7-8-x", "7", "#7"), ("abc-7-x", "abc-7", "ABC-7"),
                                      ("abc-7-8-x", "abc-7", "ABC-7"), ("a2-7-x", "a2-7", "A2-7")):
            with self.subTest(feature):
                self.assertEqual(spec_folder.issue_of(feature), issue)
                self.assertEqual(spec_folder.shown(issue), shown)


class Check(unittest.TestCase):
    """problems(folder, issue, kind, existing): `existing` maps each feature folder under `specs/` (either tier, or
    0.9.0's `specs/<feature>`) to whether it holds a spec.md."""

    def assert_one_problem(self, found, *said):
        self.assertEqual(len(found), 1, found)
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, found[0])

    def test_a_new_intent_folder_named_by_its_issue_passes(self):
        for folder, issue in (("specs/intent/79-spec-folder-by-issue", "79"), ("specs/intent/7-a1-b2", "7"),
                              ("specs/intent/7-x", "7"), ("specs/intent/abc-7-x", "abc-7")):
            with self.subTest(folder):
                self.assertEqual(problems(folder, issue, "new", {}), [])

    def test_a_folder_not_of_the_form_is_refused_naming_the_form(self):
        """Only the intent folder starts a run: not the design folder, and not 0.9.0's `specs/<feature>`."""
        for kind in ("new", "rescope"):
            for folder in ("79-x", "specs/79-x", "specs/design/79-x", "intent/79-x", "specs/intent/79-",
                           "specs/intent/79", "specs/intent/79-X", "specs/intent/79-a_b", "specs/intent/79-a b",
                           "specs/intent/79-a--b", "specs/intent/79--a", "specs/intent/79-a-", "specs/intent/79-x/y",
                           "specs/intent/../79-x", "dev/planner/specs/intent/79-x", "specs/intent/x-79",
                           "specs/intent/079-x", "specs/intent/", "", "specs/intent/79-x'; touch PWNED; '"):
                with self.subTest(kind=kind, folder=folder):
                    self.assert_one_problem(problems(folder, "79", kind, {"specs/intent/79-x": True}), FORM)

    def test_a_folder_numbered_for_another_issue_is_refused_naming_the_prefix_it_needs(self):
        """The hyphen is part of the prefix."""
        for kind in ("new", "rescope"):
            for folder, issue in (("specs/intent/79-x", "7"), ("specs/intent/7-x", "79"),
                                  ("specs/intent/abc-7-x", "7"), ("specs/intent/7-x", "abc-7"),
                                  ("specs/intent/abc-79-x", "abc-7")):
                with self.subTest(kind=kind, folder=folder, issue=issue):
                    self.assert_one_problem(problems(folder, issue, kind, {folder: True}),
                                            f"does not start with `{issue}-`")

    def test_a_new_scope_of_an_issue_that_has_a_spec_is_refused_naming_the_rescope_form(self):
        for existing in ({"specs/intent/7-demo": True}, {"specs/intent/7-demo": True, "specs/design/7-demo": False}):
            for folder in ("specs/intent/7-other", "specs/intent/7-demo"):
                with self.subTest(folder=folder, existing=existing):
                    self.assert_one_problem(problems(folder, "7", "new", existing),
                                            "`rescope specs/intent/7-demo #7`")

    def test_a_new_scope_refused_for_a_spec_names_only_the_folders_a_rescope_would_take(self):
        found = problems("specs/intent/7-other", "7", "new", {"specs/intent/7-demo": True, "specs/intent/7-other": False})
        self.assert_one_problem(found, "`rescope specs/intent/7-demo #7`")
        self.assertNotIn("rescope specs/intent/7-other", found[0])
        self.assert_one_problem(problems("specs/intent/7-a", "7", "new", {"specs/intent/7-a": True, "specs/intent/7-b": True}),
                                "`rescope specs/intent/7-a #7`, `rescope specs/intent/7-b #7`")

    EMPTY = ({"specs/intent/7-demo": False}, {"specs/design/7-demo": False},
             {"specs/intent/7-demo": False, "specs/design/7-demo": False})

    def test_a_new_scope_goes_on_in_the_folder_a_stopped_one_left(self):
        for existing in self.EMPTY:
            with self.subTest(existing=existing):
                self.assertEqual(problems("specs/intent/7-demo", "7", "new", existing), [])

    def test_a_new_scope_is_refused_while_the_folders_hold_more_naming_each(self):
        """A design kept there would pass for the new intent's."""
        left = ["specs/design/7-demo/plan.md", "specs/intent/7-demo/criticise.md"]
        for folder in ("specs/intent/7-demo", "specs/intent/7-other"):
            with self.subTest(folder):
                found = problems(folder, "7", "new", self.EMPTY[2], left=left)
                self.assert_one_problem(found, *(f"`{path}`" for path in left), "move each away", "with `#7`")

    def test_a_new_scope_in_another_folder_than_the_one_left_is_refused_naming_that_one(self):
        """One feature for the issue: a second one would stop its every later rescope."""
        for existing in self.EMPTY:
            with self.subTest(existing=existing):
                found = problems("specs/intent/7-other", "7", "new", existing)
                self.assert_one_problem(found, "with `#7`, on `specs/intent/7-demo`")
                self.assertNotIn("rescope", found[0])

    def test_a_new_scope_beside_two_features_with_no_spec_is_refused_until_one_is_kept(self):
        """The one whose spec.md is in the design tier is named: it is the one to keep."""
        existing = {"specs/intent/7-demo": False, "specs/design/7-other": True}
        for folder in ("specs/intent/7-demo", "specs/intent/7-other", "specs/intent/7-third"):
            with self.subTest(folder):
                found = problems(folder, "7", "new", existing)
                self.assert_one_problem(found, "`specs/design/7-other` (holds a spec.md), `specs/intent/7-demo`.",
                                        "keep one feature", "with `#7`")
                self.assertNotIn("rescope", found[0])

    def test_a_spec_in_the_design_tier_is_moved_before_either_run(self):
        """Neither run reads it there: passed over, it would be written a second time."""
        for kind in ("new", "rescope"):
            for existing in ({"specs/design/7-demo": True}, {"specs/design/7-demo": True, "specs/intent/7-demo": False}):
                for folder in ("specs/intent/7-demo", "specs/intent/7-other"):
                    with self.subTest(kind=kind, existing=existing, folder=folder):
                        self.assert_one_problem(problems(folder, "7", kind, existing),
                                                "create `specs/intent/7-demo/`",
                                                "move `specs/design/7-demo/spec.md` into it",
                                                "`rescope specs/intent/7-demo #7`")

    def test_a_spec_in_the_design_tier_stops_nothing_beside_one_in_the_intent_tier(self):
        existing = {"specs/intent/7-demo": True, "specs/design/7-demo": True}
        self.assertEqual(problems("specs/intent/7-demo", "7", "rescope", existing), [])
        self.assert_one_problem(problems("specs/intent/7-demo", "7", "new", existing), "already has a spec.md,")

    def ways_out(self, folder, kind, existing, seen=()):
        """Whether the next step a run's answer names, followed as written, ends in a run that starts or in files for
        the person to move, and not back where it began."""
        if (folder, kind) in seen:
            return False
        found = problems(folder, "7", kind, existing)
        if not found or "keep one feature" in found[0] or "into it, then" in found[0]:
            return True
        seen = (*seen, (folder, kind))
        named = [(path, "rescope") for path in re.findall(r"`rescope (\S+) #7`", found[0])]
        if "scope the issue with `#7`" in found[0]:
            # The skill takes the name of a folder the issue has, or one from the title when it has none.
            names = {path.rsplit("/", 1)[1] for path in existing} or {"7-title"}
            named += [(f"specs/intent/{name}", "new") for name in names]
        return bool(named) and all(self.ways_out(path, then, existing, seen) for path, then in named)

    def test_no_two_refusals_send_the_person_back_and_forth(self):
        """Whatever folders the issue has in the two tiers, with or without a spec.md."""
        paths = [f"{tier}/7-{name}" for tier in ("specs/intent", "specs/design") for name in ("a", "b")]
        for states in itertools.product((None, False, True), repeat=len(paths)):
            existing = {path: state for path, state in zip(paths, states) if state is not None}
            for folder, kind in itertools.product(("specs/intent/7-a", "specs/intent/7-b"), ("new", "rescope")):
                with self.subTest(existing=existing, folder=folder, kind=kind):
                    self.assertTrue(self.ways_out(folder, kind, existing), problems(folder, "7", kind, existing))

    def test_an_issue_with_a_folder_in_the_0_9_0_layout_is_refused_naming_the_move(self):
        for kind in ("new", "rescope"):
            existing = {"specs/7-demo": True, "specs/intent/7-demo": True}
            with self.subTest(kind=kind):
                self.assert_one_problem(problems("specs/intent/7-demo", "7", kind, existing),
                                        "0.9.0", "`specs/7-demo`", "`specs/intent/`", "`specs/design/`", "README")

    def test_every_refusal_names_its_folders_from_the_checkout_the_project_is_in(self):
        """A rescope's folder is read from the checkout, so a refusal names every folder from there."""
        cases = {
            "form": (("specs/intent/7_x", "7", "new", {}), ["`dev/x/specs/intent/7_x`"]),
            "not this issue": (("specs/intent/8-x", "7", "new", {}), ["`dev/x/specs/intent/8-x`"]),
            "rescope form": (("specs/intent/7-x", "7", "new", {"specs/intent/7-demo": True}),
                             ["`rescope dev/x/specs/intent/7-demo #7`"]),
            "the folder left": (("specs/intent/7-x", "7", "new", {"specs/design/7-demo": False}),
                                ["`dev/x/specs/intent/7-demo`"]),
            "two left": (("specs/intent/7-x", "7", "new", {"specs/design/7-demo": False, "specs/intent/7-x": False}),
                         ["`dev/x/specs/design/7-demo`, `dev/x/specs/intent/7-x`"]),
            "spec in the design tier": (("specs/intent/7-demo", "7", "new", {"specs/design/7-demo": True}),
                                        ["`dev/x/specs/design/7-demo/spec.md`", "`dev/x/specs/intent/7-demo/`",
                                         "`rescope dev/x/specs/intent/7-demo #7`"]),
            "old layout": (("specs/intent/7-x", "7", "new", {"specs/7-demo": True}),
                           ["`dev/x/specs/7-demo`", "`dev/x/specs/intent/`"]),
            "no spec.md": (("specs/intent/7-demo", "7", "rescope", {"specs/intent/7-demo": False}),
                           ["`dev/x/specs/intent/7-demo`"]),
            "besides and other folders": (("specs/intent/7-demo", "7", "rescope",
                                           {"specs/intent/7-demo": True, "specs/design/7-other": True}),
                                          ["besides `dev/x/specs/intent/7-demo`", "`dev/x/specs/design/7-other`"]),
        }
        for refusal, (args, said) in cases.items():
            with self.subTest(refusal):
                self.assert_one_problem(problems(*args, project="dev/x/"), *said)
        self.assert_one_problem(problems("specs/intent/7-demo", "7", "new", {"specs/design/7-demo": False}, "dev/x/",
                                         ["specs/design/7-demo/plan.md"]), "`dev/x/specs/design/7-demo/plan.md`")

    def test_a_rescope_of_the_issues_one_folder_passes_in_a_project_under_the_checkout(self):
        self.assertEqual(problems("specs/intent/7-demo", "7", "rescope",
                                  {"specs/intent/7-demo": True, "specs/intent/8-other": True}, project="dev/x/"), [])

    def test_folders_of_other_issues_do_not_refuse_a_new_scope(self):
        existing = {f"{parent}/{name}": True for parent in ("specs", "specs/intent", "specs/design")
                    for name in ("70-x", "17-y", "8-z", "007-old")}
        self.assertEqual(problems("specs/intent/7-demo", "7", "new", existing), [])

    def test_a_rescope_of_the_issues_own_folder_passes_beside_its_design_folder(self):
        existing = {"specs/intent/7-demo": True, "specs/design/7-demo": False, "specs/intent/8-other": True}
        self.assertEqual(problems("specs/intent/7-demo", "7", "rescope", existing), [])

    def test_a_rescope_of_a_folder_with_no_spec_md_is_refused(self):
        for existing in ({}, {"specs/intent/7-demo": False}, {"specs/design/7-demo": True}):
            with self.subTest(existing=existing):
                self.assert_one_problem(problems("specs/intent/7-demo", "7", "rescope", existing),
                                        "specs/intent/7-demo", "spec.md")

    def test_a_rescope_of_another_issues_folder_is_refused_saying_its_name_does_not_start_with_the_issue(self):
        self.assert_one_problem(problems("specs/intent/7-demo", "8", "rescope", {"specs/intent/7-demo": True}),
                                "specs/intent/7-demo", "does not start with `8-`")

    def test_a_rescope_while_the_issue_has_a_second_feature_in_either_tier_is_refused_naming_it(self):
        for other in ("specs/intent/7-other", "specs/design/7-other"):
            with self.subTest(other=other):
                found = problems("specs/intent/7-demo", "7", "rescope", {"specs/intent/7-demo": True, other: False})
                self.assert_one_problem(found, other)

    def test_a_linear_issue_is_told_from_the_github_issue_of_its_number_and_named_as_linear_writes_it(self):
        self.assertEqual(problems("specs/intent/abc-7-x", "abc-7", "new", {"specs/intent/7-demo": True}), [])
        self.assertEqual(problems("specs/intent/7-x", "7", "new", {"specs/intent/abc-7-demo": True}), [])
        self.assert_one_problem(problems("specs/intent/abc-7-x", "abc-7", "new", {"specs/intent/abc-7-demo": True}),
                                "issue ABC-7 already", "`rescope specs/intent/abc-7-demo ABC-7`")
        self.assert_one_problem(problems("specs/intent/abc-7-x", "abc-7", "rescope", {}), "scope the issue with `ABC-7`")

    def test_an_issue_that_is_neither_a_github_number_nor_a_linear_identifier_is_refused(self):
        for issue in ("", "07", "x", "#7", "7 ", "ABC-7", "abc-07", "abc-", "abc-7-x"):
            with self.subTest(issue=issue):
                self.assert_one_problem(problems("specs/intent/7-demo", issue, "new", {}),
                                        "neither a GitHub issue's number")

    def test_a_kind_other_than_new_or_rescope_cannot_be_checked(self):
        with self.assertRaises(ValueError):
            problems("specs/intent/7-demo", "7", "", {})


class Cli(unittest.TestCase):
    def test_shown_prints_the_issue_as_its_tracker_writes_it_and_refuses_anything_else(self):
        for issue, code, said in (("7", 0, "#7\n"), ("abc-7", 0, "ABC-7\n"), ("abc-7-x", 1, "")):
            with self.subTest(issue):
                proc = subprocess.run([*PY, str(SCRIPTS / "spec_folder.py"), "shown", issue], capture_output=True,
                                      text=True)
                self.assertEqual((proc.returncode, proc.stdout), (code, said), proc.stderr)

    ISSUE_TEXT = "https://github.test/acme/demo/issues/7\n# Demo\n\nIt fails."

    def run_check(self, cwd, *args, env=None, text=ISSUE_TEXT):
        """`text` is the issue as the run read it, None for an inputs.json that holds none."""
        with tempfile.TemporaryDirectory() as run:
            inputs = Path(run) / "inputs.json"
            inputs.write_text(json.dumps({"inputs": {"spec": text} if text else {}}))
            return subprocess.run([*PY, str(SCRIPTS / "spec_folder.py"), "check", *args, str(inputs)], cwd=cwd,
                                  env=env, capture_output=True, text=True)

    def test_a_new_scope_goes_on_only_beside_the_idea_md_a_stopped_one_left(self):
        intent, design = "specs/intent/7-demo", "specs/design/7-demo"
        text = self.ISSUE_TEXT + "\n"

        def put(path, said=text):
            def write(root):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_bytes(said.encode())
            return write

        def link(path, to="../../../elsewhere"):
            def write(root):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).symlink_to(to)
            return write

        passes = {
            "idea.md as the issue reads": [put(f"{intent}/idea.md")],
            "with CRLF line ends": [put(f"{intent}/idea.md", text.replace("\n", "\r\n"))],
            "an empty intent folder": [lambda root: (root / intent).mkdir(parents=True)],
            "an empty design folder beside it": [put(f"{intent}/idea.md"), lambda root: (root / design).mkdir(parents=True)],
            "another issue's files": [put("specs/design/70-demo/plan.md"), put("specs/intent/8-x/criticise.md")],
        }
        refused = {
            f"{intent}/idea.md": [put(f"{intent}/idea.md", "# Demo\n\nIt failed before.\n")],
            f"{intent}/criticise.md": [put(f"{intent}/idea.md"), put(f"{intent}/criticise.md")],
            f"{intent}/FREEZE": [put(f"{intent}/FREEZE")],
            f"{intent}/spec.md": [link(f"{intent}/spec.md")],  # dangling, so it is no spec.md to rescope either
            f"{design}/plan.md": [put(f"{design}/plan.md")],
            f"{design}/idea.md": [put(f"{design}/idea.md")],
            f"{design}/critiques": [put(f"{intent}/idea.md"), put(f"{design}/critiques/critique-1.md")],
            f"{intent}": [lambda root: (root / "elsewhere").mkdir(), link(intent, "../../elsewhere")],
        }
        for case, writes in {**passes, **refused}.items():
            with self.subTest(case), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                subprocess.run([*GIT, "init", "-q", tmp], check=True)
                for write in writes:
                    write(root)
                done = self.run_check(root, intent, "7", "new")
                if case in passes:
                    self.assertEqual((done.returncode, done.stderr), (0, ""))
                else:
                    self.assertEqual(done.returncode, 1, done.stdout)
                    self.assertIn(f"would not have left: `{case}`. Next step:", done.stderr)

    def test_an_idea_md_that_is_a_link_is_not_one_a_stopped_scope_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([*GIT, "init", "-q", tmp], check=True)
            folder = Path(tmp, "specs/intent/7-demo")
            folder.mkdir(parents=True)
            Path(tmp, "notes.md").write_text(self.ISSUE_TEXT + "\n")
            (folder / "idea.md").symlink_to("../../../notes.md")
            done = self.run_check(tmp, "specs/intent/7-demo", "7", "new")
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("would not have left: `specs/intent/7-demo/idea.md`.", done.stderr)

    def test_a_new_scope_without_the_issues_text_cannot_be_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([*GIT, "init", "-q", tmp], check=True)
            done = self.run_check(tmp, "specs/intent/7-demo", "7", "new", text=None)
            self.assertEqual(done.returncode, 2, done.stdout)
            self.assertIn("Next step:", done.stderr)

    def test_a_linear_issues_folder_on_disk_is_rescoped_and_not_scoped_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([*GIT, "init", "-q", tmp], check=True)
            folder = "specs/intent/abc-7-demo"
            (Path(tmp) / folder).mkdir(parents=True)
            (Path(tmp) / folder / "spec.md").write_text(SPEC)
            done = self.run_check(tmp, folder, "abc-7", "rescope")
            self.assertEqual(done.returncode, 0, done.stderr)
            done = self.run_check(tmp, "specs/intent/abc-7-new", "abc-7", "new")
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn(f"`rescope {folder} ABC-7`", done.stderr)

    def test_a_check_outside_a_git_checkout_cannot_run_and_says_why(self):
        """The project's folder in the checkout comes from git, so git's own reason is what the step shows."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        with tempfile.TemporaryDirectory() as outside:
            done = self.run_check(outside, "specs/intent/7-x", "7", "new",
                                  env={**env, "GIT_CEILING_DIRECTORIES": str(Path(outside).parent)})
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("not a git repository", done.stderr)

    def test_the_script_reads_both_tiers_and_the_old_layout_from_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run([*GIT, "init", "-q", str(root)], check=True)
            for folder, spec in (("specs/intent/7-demo", SPEC),
                                 ("specs/design/8-x", None), ("specs/9-old", "# Old\n"), ("specs/intent/notes", None),
                                 ("specs/design/11-z", SPEC)):
                (root / folder).mkdir(parents=True)
                if spec is not None:
                    (root / folder / "spec.md").write_text(spec)
            for args, code, said in ((("specs/intent/7-demo", "7", "rescope"), 0, '{"starts_at": "grill"}'),
                                     (("specs/intent/7-y", "7", "new"), 1, "`rescope specs/intent/7-demo #7`"),
                                     (("specs/intent/8-y", "8", "new"), 1, "with `#8`, on `specs/intent/8-x`"),
                                     (("specs/intent/8-x", "8", "new"), 0, '{"starts_at": "premise"}'),
                                     (("specs/intent/9-new", "9", "new"), 1, "`specs/9-old`"),
                                     (("specs/intent/11-z", "11", "new"), 1, "move `specs/design/11-z/spec.md`"),
                                     (("specs/intent/10-new", "10", "new"), 0, '{"starts_at": "premise"}')):
                with self.subTest(args=args):
                    done = self.run_check(root, *args)
                    self.assertEqual(done.returncode, code, done.stderr)
                    self.assertIn(said, done.stdout + done.stderr)


class StartsAt(unittest.TestCase):
    """starts_at(kind, spec): where a run whose folder passed the check starts, decided once for the run."""

    def test_a_new_scope_starts_at_the_premise(self):
        self.assertEqual(spec_folder.starts_at("new", None), "premise")

    def test_a_rescope_of_a_no_spec_folder_starts_at_the_premise_and_of_a_spec_at_grill(self):
        """A no-spec spec.md has nothing to grill."""
        no_spec_md = no_spec.text(report(NO_SPEC, rests_on="needs-spec", reason="a typo", wrong="no"))
        self.assertEqual(spec_folder.starts_at("rescope", no_spec_md), "premise")
        self.assertEqual(spec_folder.starts_at("rescope", SPEC), "grill")


class Recorded(unittest.TestCase):
    """recorded_problems(folder, recorded, roots): `recorded` is the folder `.specify/feature.json` names, None for
    none; `roots` are the absolute paths the project root goes by."""
    ROOTS = ("/work/demo", "/home/me/demo")

    def test_the_folder_the_run_was_given_passes(self):
        self.assertEqual(spec_folder.recorded_problems("specs/intent/7-new", "specs/intent/7-new"), [])

    def test_the_folder_written_from_the_project_root_or_with_a_leading_dot_passes(self):
        """Spec Kit asks for the resolved path, and its own scripts drop the root's absolute path."""
        for recorded in ("./specs/intent/7-new", "././specs/intent/7-new", "/work/demo/specs/intent/7-new",
                         "/home/me/demo/specs/intent/7-new", "/work/demo/./specs/intent/7-new"):
            with self.subTest(recorded=recorded):
                self.assertEqual(spec_folder.recorded_problems("specs/intent/7-new", recorded, self.ROOTS), [])

    def test_another_folder_written_either_way_is_refused(self):
        for recorded in ("./specs/intent/7-other", "/work/demo/specs/intent/7-other",
                         "/elsewhere/specs/intent/7-new", "/work/demo2/specs/intent/7-new",
                         "/work/demospecs/intent/7-new"):
            with self.subTest(recorded=recorded):
                self.assertEqual(len(spec_folder.recorded_problems("specs/intent/7-new", recorded, self.ROOTS)), 1)

    def test_the_script_takes_the_folder_named_by_the_projects_absolute_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / ".specify").mkdir()
            for recorded, code in ((f"{root}/specs/intent/7-new", 0), ("./specs/intent/7-new", 0),
                                   (f"{root}/specs/intent/7-x", 1)):
                with self.subTest(recorded=recorded):
                    (root / ".specify" / "feature.json").write_text(f'{{"feature_directory": "{recorded}"}}')
                    proc = subprocess.run([*PY, str(SCRIPTS / "spec_folder.py"), "recorded", "specs/intent/7-new"],
                                          cwd=root, capture_output=True, text=True)
                    self.assertEqual(proc.returncode, code, proc.stderr)

    def test_another_folder_or_none_is_refused_naming_both_and_the_next_step(self):
        for recorded, said in (("specs/001-new", "`specs/001-new`"),
                               ("specs/intent/7-new/", "`specs/intent/7-new/`"), (None, "no folder")):
            with self.subTest(recorded=recorded):
                found = spec_folder.recorded_problems("specs/intent/7-new", recorded)
                self.assertEqual(len(found), 1, found)
                for phrase in (said, "`specs/intent/7-new`", "Next step:"):
                    self.assertIn(phrase, found[0])


class Release(unittest.TestCase):
    """release(folder, recorded, roots): at the end of a run, `.specify/feature.json` goes when it is the run's own
    pointer to its folder, and stays when it names another."""
    ROOTS = ("/work/demo",)

    def test_the_runs_own_pointer_is_released_however_it_is_written(self):
        for recorded in ("specs/intent/7-new", "./specs/intent/7-new", "/work/demo/specs/intent/7-new"):
            with self.subTest(recorded=recorded):
                self.assertTrue(spec_folder.release("specs/intent/7-new", recorded, self.ROOTS))

    def test_a_pointer_to_another_folder_or_none_is_kept(self):
        for recorded in ("specs/intent/7-other", "specs/design/7-new", "/elsewhere/specs/intent/7-new", None):
            with self.subTest(recorded=recorded):
                self.assertFalse(spec_folder.release("specs/intent/7-new", recorded, self.ROOTS))

    def test_the_script_removes_only_the_runs_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / ".specify").mkdir()
            feature = root / ".specify" / "feature.json"
            for recorded, kept in (("specs/intent/7-x", True), (None, False), ("specs/intent/7-new", False)):
                with self.subTest(recorded=recorded):
                    if recorded is not None:
                        feature.write_text(f'{{"feature_directory": "{recorded}"}}')
                    proc = subprocess.run([*PY, str(SCRIPTS / "spec_folder.py"), "release", "specs/intent/7-new"],
                                          cwd=root, capture_output=True, text=True)
                    self.assertEqual((proc.returncode, proc.stderr), (0, ""))
                    self.assertEqual(feature.exists(), kept)
                    feature.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()

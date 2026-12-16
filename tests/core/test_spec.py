"""The spec a review grades against (spec.py): the feature found from the run's `spec` input; its intent and design
read from a commit, the merge-base in a repository or spec_ref in a harness, never a working tree; FREEZE checked
against the intent and the ADRs it pins; the copies under .review/current/spec/. Every refusal and every warning, in
both sources. Then setup, summarize and report, run as the workflow runs them: a bound intent keeps triage from
dismissing a goal-alignment finding, and the report carries the binding. Needs PyYAML and jsonschema for the last
part: run under the uv test command."""
import hashlib
import json
import shutil
import os
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

from paths import EXTENSION, PY, REPO, SCRIPTS
import lockdown
import spec
from gitfixture import GIT_ENV, commit, git, init, install, tempdir, tmpdir, write

PLAN_SCRIPTS = REPO / "extensions" / "whetstone-plan" / "scripts"
FEATURE = "123-add-login"
ADR = {"docs/adr/0001-use-postgres.md": "# Use Postgres\n\nStatus: accepted\n"}
INTENT = {"spec.md": "# Add login\n\n## Acceptance scenarios\n\n- AS-1: a user logs in with a password.\n",
          "idea.md": "Users want to log in.\n", "criticise.md": "- What if the password is empty?\n"}
DESIGN = {"requirements.md": "FR-1: a login form (AS-1).\n", "research.md": "No library needed.\n",
          "plan.md": "US-1: the form (FR-1).\n", "tasks.md": "T-1: add the form (US-1).\n"}
NO_SPEC = "# No spec needed\n\nThe premise found that this issue needs no spec.\n"
IGNORE = ".review/\n"
OUT = Path(".review/current/spec")
# One bind, as setup makes it: the merge-base with main, the branch, and the change's files from the change tree.
DRIVER = """
import json, sys
sys.path.insert(0, SCRIPTS)
import repo, spec
base = repo.git("merge-base", "main", "HEAD")
branch = repo.git("branch", "--show-current") or "detached"
tree = repo.change_tree()
files = sorted(repo.git_paths("diff", "--name-only", "--no-renames", base, tree, env=repo.objects_env()))
try:
    print(json.dumps({"binding": spec.bind(base, branch, files, json.loads(sys.argv[1]), sys.argv[2])}))
except spec.Refusal as e:
    print(json.dumps({"refusal": str(e), "code": e.code}))
""".replace("SCRIPTS", repr(str(SCRIPTS)))


def sha(text) -> str:
    return hashlib.sha256(text if isinstance(text, bytes) else text.encode()).hexdigest()


def freeze(intent: dict, root: str, pinned: str, adr: dict = ADR, feature: str = FEATURE,
           folders=("docs/adr",)) -> str:
    """FREEZE as the planner signs it (whetstone.freeze/1), computed here apart from spec.py."""
    record = {"schema": "whetstone.freeze/1", "feature": feature, "intent": {p: sha(t) for p, t in intent.items()},
              "adr": {"root": root, "commit": pinned, "folders": sorted(folders),
                      "files": {p: sha(t) for p, t in adr.items()}}}
    core = {k: record[k] for k in ("schema", "feature", "intent", "adr")}
    record["hash"] = "sha256:" + sha(json.dumps(core, sort_keys=True, separators=(",", ":"),
                                                ensure_ascii=False).encode("utf-8"))
    record.update(signed_by="tester", signed_at="2026-12-02T10:00:00Z")
    return json.dumps(record, indent=2, sort_keys=True) + "\n"


def tiers(intent: dict = INTENT, design: dict | None = DESIGN, signed: str | None = None,
          feature: str = FEATURE) -> dict:
    files = {f"specs/intent/{feature}/{p}": t for p, t in intent.items()}
    files.update({f"specs/design/{feature}/{p}": t for p, t in (design or {}).items()})
    if signed is not None:
        files[f"specs/intent/{feature}/FREEZE"] = signed
    return files


class Case(unittest.TestCase):
    def bind(self, project, spec_input="auto", **cfg) -> dict:
        done = subprocess.run([*PY, "-c", DRIVER, json.dumps(cfg), spec_input], cwd=project, capture_output=True,
                              text=True, env=GIT_ENV)
        if done.returncode != 0:
            raise AssertionError(done.stderr)
        return json.loads(done.stdout)

    def bound(self, project, spec_input="auto", **cfg) -> dict:
        found = self.bind(project, spec_input, **cfg)
        self.assertIn("binding", found, found.get("refusal"))
        saved = json.loads((project / ".review" / "current" / "spec.json").read_text())
        self.assertEqual(saved, found["binding"])
        return found["binding"]

    def refused(self, project, fragment, spec_input="auto", code=1, **cfg) -> str:
        found = self.bind(project, spec_input, **cfg)
        self.assertIn("refusal", found, found)
        self.assertIn(fragment, found["refusal"])
        self.assertNotIn("\n", found["refusal"])
        self.assertEqual(found["code"], code, found["refusal"])
        return found["refusal"]

    def warned(self, binding, *fragments):
        for fragment in fragments:
            self.assertTrue(any(fragment in w for w in binding["warnings"]), (fragment, binding["warnings"]))

    def in_repo(self, *, branch=FEATURE, specs=None, signed=lambda pinned: freeze(INTENT, ".", pinned), later=None,
                change=None, side=False) -> tuple[Path, str]:
        """A repository (Mode 2): the ADRs at `pinned`, the feature's tiers merged on main after it, and a branch with
        a code change. `side`: pin a commit on a branch main never merged instead."""
        project = init(tempdir(self) / "project")
        pinned = commit(project, "base", {"a.py": "a = 1\n", ".gitignore": IGNORE, **ADR})
        if side:
            git(project, "checkout", "-q", "-b", "side")
            pinned = commit(project, "side", {"side.txt": "x\n"})
            git(project, "checkout", "-q", "main")
        commit(project, "spec", tiers(signed=signed(pinned) if signed else None) if specs is None else specs(pinned))
        if later:  # None deletes the file
            for name in [n for n, text in later.items() if text is None]:
                (project / name).unlink()
            commit(project, "later", {n: text for n, text in later.items() if text is not None})
        git(project, "checkout", "-q", "-b", branch)
        commit(project, "code", {"a.py": "a = 2\n"} if change is None else change)
        return project, pinned

    def harness(self, *, branch=FEATURE, signed=lambda pinned: freeze(INTENT, "repo", pinned), specs=True,
                origin_files=None) -> tuple[Path, str]:
        """A harness (Mode 1): the ADRs in the repository cloned at repo/, the feature's tiers committed in the
        harness, and a branch with a code change checked out in repo/."""
        origin = init(tempdir(self) / "origin")
        pinned = commit(origin, "base", {"a.py": "a = 1\n", **ADR})
        if origin_files:
            commit(origin, "more", origin_files(pinned))
        harness = init(tempdir(self) / "harness")
        commit(harness, "install", {".gitignore": IGNORE + "repo/\n",
                                    **(tiers(signed=signed(pinned) if signed else None) if specs else {})})
        git(harness, "clone", "-q", str(origin), "repo")
        git(harness / "repo", "checkout", "-q", "-b", branch)
        commit(harness / "repo", "code", {"a.py": "a = 2\n"})
        return harness, pinned


class Input(unittest.TestCase):
    def test_the_issue_of_a_branch(self):
        for branch, issue in (("123-x", "123"), ("feature/123-x", "123"), ("a/b/45-y-z", "45"), ("x-123", None),
                              ("0123-x", None), ("123", None), ("detached", None), ("123-x/topic", None),
                              ("123-4-x", "123"), ("feature/abc-123-x", "abc-123"), ("ABC-123-Fix-Login", "abc-123"),
                              ("a/b/x2-45-6-y", "x2-45"), ("abc-0123-x", None), ("abc-def-123-x", None),
                              ("2x-123-y", None), ("abc-123x-y", None)):
            with self.subTest(branch):
                self.assertEqual(spec.branch_issue(branch), issue)

    def test_the_spec_input(self):
        self.assertEqual(spec.wanted("auto"), ("auto", None))
        self.assertEqual(spec.wanted("none"), ("none", None))
        self.assertEqual(spec.wanted("123"), ("issue", "123"))
        self.assertEqual(spec.wanted("ABC-123"), ("issue", "abc-123"))
        for bad in ("", "0", "012", "12a", "#12", "spec=12", "abc-", "abc-012", "abc-123-x", "#abc-123", "2x-12"):
            with self.subTest(bad), self.assertRaises(spec.Refusal) as caught:
                spec.wanted(bad)
            self.assertIn("--input spec=auto", str(caught.exception))

    def test_no_spec_is_what_the_planner_writes(self):
        sys.path.insert(0, str(PLAN_SCRIPTS))
        try:
            import no_spec
        finally:
            sys.path.remove(str(PLAN_SCRIPTS))
        self.assertEqual(spec.NO_SPEC, no_spec.TITLE)
        for text in (NO_SPEC, "---\ntitle: x\n---\n" + NO_SPEC, "# No spec needed\r\n", "# Add login\n",
                     "\n# No spec needed\n", "---\n# No spec needed\n", "# No spec needed.\n", ""):
            with self.subTest(text=text):
                self.assertEqual(spec.is_no_spec(text), no_spec.is_no_spec(text))


class InRepo(Case):
    """spec_source: repo. The specs are read at the merge-base; the ADRs at the commit FREEZE pins."""

    def test_binds_the_feature_of_the_branch_and_copies_what_the_reviewer_reads(self):
        for branch in (FEATURE, "feature/" + FEATURE):
            with self.subTest(branch):
                project, pinned = self.in_repo(branch=branch)
                b = self.bound(project)
                self.assertEqual((b["schema"], b["issue"], b["feature"], b["kind"], b["source"], b["ref"]),
                                 ("whetstone.spec-binding/1", "123", FEATURE, "spec", "repo", None))
                self.assertEqual(b["commit"], git(project, "merge-base", "main", "HEAD"))
                self.assertEqual(b["warnings"], [])
                self.assertEqual(b["intent"], sorted(INTENT))
                self.assertEqual(b["design"], sorted(DESIGN))
                self.assertEqual(b["adr"], {"commit": pinned, "folders": ["docs/adr"], "files": sorted(ADR)})
                self.assertEqual(b["freeze"]["signed_by"], "tester")
                out = project / OUT
                for name, text in INTENT.items():
                    self.assertEqual((out / "intent" / name).read_text(), text)
                for name, text in DESIGN.items():
                    self.assertEqual((out / "design" / name).read_text(), text)
                for name, text in ADR.items():
                    self.assertEqual((out / "adr" / name).read_text(), text)
                self.assertFalse((out / "intent" / "FREEZE").exists())

    def test_the_branch_s_own_design_and_adrs_are_not_read(self):
        project, _ = self.in_repo()
        (project / "specs" / "design" / FEATURE / "tasks.md").write_text("T-9: rewrite everything.\n")
        write(project, {"docs/adr/0001-use-postgres.md": "# Use anything\n"})
        b = self.bound(project)
        self.warned(b, f"the change edits the design (specs/design/{FEATURE}/tasks.md)",
                    "the change edits the ADR folders (docs/adr/0001-use-postgres.md)")
        self.assertEqual((project / OUT / "design" / "tasks.md").read_text(), DESIGN["tasks.md"])
        self.assertEqual((project / OUT / "adr" / "docs" / "adr" / "0001-use-postgres.md").read_text(),
                         ADR["docs/adr/0001-use-postgres.md"])

    def test_an_explicit_issue(self):
        project, _ = self.in_repo(branch="topic")
        self.assertEqual(self.bound(project, "123")["feature"], FEATURE)
        self.refused(project, "no spec folder for issue 456 at the merge-base", "456")

    def test_auto_finds_no_issue_or_no_folder(self):
        project, _ = self.in_repo(branch="topic")
        b = self.bound(project)
        self.assertEqual((b["feature"], b["kind"], b["issue"]), (None, None, None))
        self.warned(b, "the branch name topic names no issue (its last part does not start with <issue>-)")
        self.assertFalse((project / OUT).exists())
        project, _ = self.in_repo(branch="77-other")
        b = self.bound(project)
        self.assertEqual((b["feature"], b["kind"], b["issue"]), (None, None, "77"))
        self.warned(b, "no spec folder for issue 77 at the merge-base")
        # A name that only looks like a Linear issue's binds nothing either, and the warning says how to name one.
        project, _ = self.in_repo(branch="release-2-notes")
        b = self.bound(project)
        self.assertEqual((b["feature"], b["kind"], b["issue"]), (None, None, "release-2"))
        self.warned(b, "no spec folder for issue release-2 at the merge-base")
        self.warned(b, "name it with --input spec=<issue>")

    def test_none_while_a_folder_exists(self):
        project, _ = self.in_repo()
        b = self.bound(project, "none")
        self.assertEqual((b["feature"], b["kind"], b["input"]), (None, None, "none"))
        self.warned(b, f"spec=none, but {FEATURE} is at the merge-base")
        project, _ = self.in_repo(branch="77-other")
        self.assertEqual(self.bound(project, "none")["warnings"], [])

    def test_several_folders_for_the_issue(self):
        project, _ = self.in_repo(later={"specs/design/123-other/plan.md": "x\n"})
        self.refused(project, f"several spec folders for issue 123 at the merge-base")
        self.refused(project, f"({FEATURE}, 123-other); keep one folder per issue, or run with --input spec=none")

    def test_the_issue_number_matches_whole(self):
        other = "12-add-logout"
        self.assertEqual(spec.features([other, FEATURE], "12"), [other])
        self.assertEqual(spec.features([other, FEATURE], "123"), [FEATURE])
        def both(pinned):
            return {**tiers(signed=freeze(INTENT, ".", pinned)),
                    **tiers(feature=other, signed=freeze(INTENT, ".", pinned, feature=other))}
        for branch, feature in ((other, other), ("12-fix", other), (FEATURE, FEATURE)):
            with self.subTest(branch):
                project, _ = self.in_repo(branch=branch, specs=both)
                self.assertEqual(self.bound(project)["feature"], feature)

    def test_a_linear_issue_binds_its_own_feature_in_either_case(self):
        """Beside the folders of the GitHub issue of the same number and of another Linear key."""
        linear = "abc-123-add-login"
        names = [linear, FEATURE, "xabc-123-other", "abc-12-other", "abc-1234-other"]
        self.assertEqual(spec.features(names, "abc-123"), [linear])
        self.assertEqual(spec.features(names, "123"), [FEATURE])
        def both(pinned):
            return {**tiers(signed=freeze(INTENT, ".", pinned)),
                    **tiers(feature=linear, signed=freeze(INTENT, ".", pinned, feature=linear))}
        for branch, spec_input, feature in (("feature/ABC-123-add-login", "auto", linear),
                                            ("someone/abc-123-fix", "auto", linear), ("topic", "ABC-123", linear),
                                            (FEATURE, "auto", FEATURE)):
            with self.subTest(branch=branch, spec_input=spec_input):
                project, _ = self.in_repo(branch=branch, specs=both)
                b = self.bound(project, spec_input)
                self.assertEqual((b["feature"], b["kind"]), (feature, "spec"))

    def test_a_spec_not_yet_approved(self):
        new = tiers(feature="124-new", signed="{}")
        project, _ = self.in_repo(branch="124-new", change={"a.py": "a = 2\n", **new})
        self.refused(project, "the change edits the intent tier (specs/intent/124-new/FREEZE, ")
        self.refused(project, "land intent changes in a change of their own, with a new FREEZE")
        # A change that touches only specs/ is the spec's own pull request: reviewed with no spec bound.
        project, _ = self.in_repo(branch="124-new", change=new)
        b = self.bound(project)
        self.assertEqual((b["feature"], b["kind"]), ("124-new", "spec-change"))
        self.warned(b, "the change touches only specs/ and adds 124-new")
        self.assertIsNone(b["adr"])
        self.assertFalse((project / OUT).exists())

    def test_a_change_that_edits_any_intent_alongside_code_whatever_is_bound(self):
        other = {"a.py": "a = 2\n", "specs/intent/9-other/spec.md": "# Rewritten\n"}
        for spec_input in ("auto", "none"):
            with self.subTest(spec_input):
                project, _ = self.in_repo(change=other)
                self.refused(project, "the change edits the intent tier (specs/intent/9-other/spec.md)", spec_input)
        project, _ = self.in_repo(branch="7-fix", change=other)
        self.refused(project, "the change edits the intent tier (specs/intent/9-other/spec.md)")

    def test_a_change_that_edits_its_own_intent(self):
        edit = {f"specs/intent/{FEATURE}/spec.md": "# Add login\n\nAnything goes.\n"}
        project, _ = self.in_repo(change={"a.py": "a = 2\n", **edit})
        self.refused(project, f"the change edits the intent tier (specs/intent/{FEATURE}/spec.md) alongside other")
        project, _ = self.in_repo(change=edit)
        b = self.bound(project)
        self.assertEqual((b["feature"], b["kind"]), (FEATURE, "spec-change"))
        self.warned(b, f"the change touches only specs/ and edits the intent of {FEATURE}")

    def test_require_spec(self):
        project, _ = self.in_repo(branch="topic")
        self.refused(project, "require_spec is true in whetstone-core-config.yml, but the branch name topic names no "
                              "issue", require_spec=True)
        project, _ = self.in_repo()
        self.refused(project, "but the run has spec=none", "none", require_spec=True)
        self.assertEqual(self.bound(project, require_spec=True)["kind"], "spec")
        project, _ = self.in_repo(specs=lambda pinned: tiers({"spec.md": NO_SPEC}, None))
        self.assertEqual(self.bound(project, require_spec=True)["kind"], "no_spec")
        project, _ = self.in_repo(branch="124-new", change=tiers(feature="124-new", signed="{}"))
        self.assertEqual(self.bound(project, require_spec=True)["kind"], "spec-change")

    def test_no_spec_is_bound_and_needs_no_freeze(self):
        for text in (NO_SPEC, "---\nissue: 123\n---\n" + NO_SPEC):
            with self.subTest(text=text[:12]):
                project, _ = self.in_repo(specs=lambda pinned: tiers({"spec.md": text}, None))
                b = self.bound(project)
                self.assertEqual((b["kind"], b["freeze"], b["adr"], b["intent"], b["warnings"]),
                                 ("no_spec", None, None, ["spec.md"], []))
                self.assertEqual((project / OUT / "intent" / "spec.md").read_text(), text)

    def test_a_signed_intent_turned_no_spec_without_a_new_freeze(self):
        project, _ = self.in_repo(later={f"specs/intent/{FEATURE}/spec.md": NO_SPEC})
        message = self.refused(project, f"FREEZE of {FEATURE} does not match the merge-base")
        self.assertIn("intent changed spec.md", message)

    def test_freeze_missing(self):
        project, _ = self.in_repo(signed=None)
        self.refused(project, f"specs/intent/{FEATURE}/FREEZE is not at the merge-base")
        self.refused(project, f"freeze.py sign {FEATURE}) and land the FREEZE, or run with --input spec=none")

    def test_freeze_not_a_record(self):
        for text, fragment in (("not json", "it is not UTF-8 JSON"), ("[]", "it is not a JSON object"),
                               (freeze(INTENT, ".", "0" * 40, feature="123-other"), "it signs feature '123-other'")):
            with self.subTest(fragment):
                project, _ = self.in_repo(signed=lambda pinned: text)
                self.refused(project, f"specs/intent/{FEATURE}/FREEZE at the merge-base")
                self.refused(project, f"is not a whetstone.freeze/1 record ({fragment}")

    def test_freeze_edited_after_signing(self):
        def edited(pinned):
            record = json.loads(freeze(INTENT, ".", pinned))
            record["adr"]["folders"] = []
            return json.dumps(record)
        project, _ = self.in_repo(signed=edited)
        self.refused(project, "its hash does not match its record (FREEZE was edited after it was signed)")

    def test_intent_changed_after_signing(self):
        project, _ = self.in_repo(later={f"specs/intent/{FEATURE}/spec.md": "# Add login\n\nChanged.\n",
                                         f"specs/intent/{FEATURE}/notes.md": "new\n"})
        message = self.refused(project, f"FREEZE of {FEATURE} does not match the merge-base")
        self.assertIn("intent added notes.md, intent changed spec.md", message)
        self.assertIn(f"re-sign it (python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign {FEATURE})",
                      message)
        project, _ = self.in_repo(later={f"specs/intent/{FEATURE}/idea.md": None})
        self.refused(project, "intent removed idea.md")

    def test_pinned_adrs_that_do_not_match(self):
        project, _ = self.in_repo(signed=lambda pinned: freeze(INTENT, ".", pinned,
                                                               adr={"docs/adr/0001-use-postgres.md": "other\n"}))
        self.refused(project, "ADR changed docs/adr/0001-use-postgres.md")
        project, _ = self.in_repo(signed=lambda pinned: freeze(INTENT, ".", pinned, adr={},
                                                               folders=("docs/adr", "docs/decisions")))
        self.refused(project, "ADR folder docs/decisions is absent at")
        self.refused(project, "ADR added docs/adr/0001-use-postgres.md")

    def test_a_new_adr_at_the_base_warns(self):
        project, pinned = self.in_repo(later={"docs/adr/0002-use-redis.md": "# Use Redis\n"})
        b = self.bound(project)
        self.assertEqual(b["kind"], "spec")
        self.warned(b, f"the ADR folders at the review base {b['commit'][:12]} differ from the ADRs FREEZE pins at "
                       f"{pinned[:12]} (added docs/adr/0002-use-redis.md)")
        self.assertEqual(sorted(p.name for p in (project / OUT / "adr" / "docs" / "adr").iterdir()),
                         ["0001-use-postgres.md"])

    def test_the_pinned_commit_missing(self):
        missing = "1234567890" * 4
        project, _ = self.in_repo(signed=lambda pinned: freeze(INTENT, ".", missing))
        self.refused(project, f"the repository under review lacks commit {missing}, at which FREEZE of {FEATURE} pins "
                              "its ADRs; fetch it (git fetch origin) and run again", code=2)

    def test_the_pinned_commit_not_an_ancestor_of_the_base_warns(self):
        project, pinned = self.in_repo(side=True)
        b = self.bound(project)
        self.assertEqual(b["adr"]["commit"], pinned)
        self.warned(b, f"FREEZE pins its ADRs at {pinned[:12]}, which is not an ancestor of the review base")

    def test_a_link_in_the_intent(self):
        project = init(tempdir(self) / "project")
        pinned = commit(project, "base", {"a.py": "a = 1\n", ".gitignore": IGNORE, **ADR})
        write(project, tiers(signed=freeze(INTENT, ".", pinned)))
        os.symlink("spec.md", project / "specs" / "intent" / FEATURE / "more.md")
        commit(project, "spec")
        git(project, "checkout", "-q", "-b", FEATURE)
        commit(project, "code", {"a.py": "a = 2\n"})
        self.refused(project, f"specs/intent/{FEATURE}/more.md at the merge-base")
        self.refused(project, "is a link; the intent tier holds regular files only")

    def test_a_design_without_an_intent(self):
        project, _ = self.in_repo(specs=lambda pinned: {f"specs/design/{FEATURE}/plan.md": "x\n"})
        self.refused(project, f"specs/intent/{FEATURE}/ is not at the merge-base")
        self.refused(project, f", only specs/design/{FEATURE}/: no signed intent backs the design")

    def test_an_intent_without_a_design_warns(self):
        project, _ = self.in_repo(specs=lambda pinned: tiers(design=None, signed=freeze(INTENT, ".", pinned)))
        b = self.bound(project)
        self.assertEqual((b["kind"], b["design"]), ("spec", []))
        self.warned(b, f"specs/design/{FEATURE}/ is not at the merge-base")

    def test_a_freeze_signed_in_a_harness(self):
        project, _ = self.in_repo(signed=lambda pinned: freeze(INTENT, "repo", pinned))
        self.refused(project, "adr.root is 'repo', but with spec_source repo the ADRs it pins must be the "
                              "repository's at '.'")

    def test_bad_settings(self):
        project, _ = self.in_repo()
        self.refused(project, "spec_source must be repo or harness, not 'elsewhere'", spec_source="elsewhere")
        self.refused(project, "spec_source is harness, but this project has no repo/", spec_source="harness")
        self.refused(project, "require_spec must be true or false", require_spec="yes")
        self.refused(project, "spec must be auto, none or an issue (123, or ABC-123 in Linear), not 'all'", "all")


class Harness(Case):
    """spec_source: harness. The specs are read at the harness's spec_ref; the ADRs come from repo/, at the commit
    FREEZE pins."""

    def test_binds_from_spec_ref(self):
        harness, pinned = self.harness()
        b = self.bound(harness)
        self.assertEqual((b["feature"], b["kind"], b["source"], b["ref"], b["warnings"]),
                         (FEATURE, "spec", "harness", "HEAD", []))
        self.assertEqual(b["commit"], git(harness, "rev-parse", "HEAD"))
        self.assertEqual(b["adr"]["commit"], pinned)
        for name, text in ADR.items():
            self.assertEqual((harness / OUT / "adr" / name).read_text(), text)
        self.assertEqual((harness / OUT / "intent" / "spec.md").read_text(), INTENT["spec.md"])

    def test_the_code_repositorys_own_specs_folder_is_not_the_intent_tier(self):
        harness, _ = self.harness()
        commit(harness / "repo", "its own specs", {"specs/intent/9-other/spec.md": "# Theirs\n"})
        self.assertEqual(self.bound(harness)["feature"], FEATURE)

    def test_spec_ref_is_what_counts(self):
        harness, _ = self.harness()
        git(harness, "checkout", "-q", "-b", "draft")
        commit(harness, "draft", {f"specs/intent/{FEATURE}/spec.md": "# Add login\n\nUnsigned.\n"})
        self.refused(harness, f"FREEZE of {FEATURE} does not match spec_ref HEAD")
        b = self.bound(harness, spec_ref="main")
        self.assertEqual((b["ref"], b["commit"]), ("main", git(harness, "rev-parse", "main")))
        self.assertEqual((harness / OUT / "intent" / "spec.md").read_text(), INTENT["spec.md"])
        self.refused(harness, "spec_ref nope is not a commit of the harness", spec_ref="nope")
        self.refused(harness, "spec_ref must name a branch or commit", spec_ref="--all")

    def test_a_spec_in_the_working_tree_only(self):
        harness, _ = self.harness(branch="124-new")
        write(harness, tiers(feature="124-new", signed="{}"))
        self.refused(harness, "the harness's working tree has 124-new, which is not at spec_ref HEAD")
        self.refused(harness, "commit it to HEAD in the harness first, or run with --input spec=none")

    def test_the_pinned_commit_missing(self):
        missing = "1234567890" * 4
        harness, _ = self.harness(signed=lambda pinned: freeze(INTENT, "repo", missing))
        self.refused(harness, "fetch it (git -C repo fetch origin) and run again", code=2)

    def test_a_new_adr_in_the_repository_warns(self):
        harness, pinned = self.harness(origin_files=lambda pinned: {"docs/adr/0002-use-redis.md": "# Use Redis\n"})
        b = self.bound(harness)
        self.warned(b, f"differ from the ADRs FREEZE pins at {pinned[:12]} (added docs/adr/0002-use-redis.md)")

    def test_a_freeze_signed_in_the_repository(self):
        harness, _ = self.harness(signed=lambda pinned: freeze(INTENT, ".", pinned))
        self.refused(harness, "adr.root is '.', but with spec_source harness the ADRs it pins must be the "
                              "repository's at 'repo'")

    def test_specs_in_the_repository_reviewed_from_a_harness(self):
        harness, pinned = self.harness(specs=False,
                                       origin_files=lambda pinned: tiers(signed=freeze(INTENT, ".", pinned)))
        b = self.bound(harness, spec_source="repo")
        self.assertEqual((b["feature"], b["kind"], b["source"], b["warnings"]), (FEATURE, "spec", "repo", []))
        self.assertEqual(b["commit"], git(harness / "repo", "merge-base", "main", "HEAD"))
        b = self.bound(harness)
        self.assertEqual(b["kind"], None)
        self.warned(b, "no spec folder for issue 123 at spec_ref HEAD")


class Texts(unittest.TestCase):
    """The workflow passes the input to setup; the prompts point at the spec, and never carry it."""

    def test_the_spec_input_reaches_setup(self):
        workflow = yaml.safe_load((REPO / "workflows" / "whetstone.yml").read_text())
        self.assertEqual(workflow["inputs"]["spec"], {"type": "string", "default": "auto"})
        setup = next(s for s in workflow["steps"] if s["id"] == "setup")
        self.assertEqual(setup["env"]["WHETSTONE_SPEC"], "s={{ inputs.spec }}")

    def test_the_prompts(self):
        prompt = " ".join((REPO / "workflows" / "whetstone-review.yml").read_text().split())
        self.assertIn('When .review/current/spec.json binds a spec, follow the section "The spec" of reviewer.md',
                      prompt)
        self.assertNotIn("specs/intent", prompt)
        reviewer = " ".join((REPO / "extensions" / "whetstone-review" / "reviewer.md").read_text().split())
        self.assertIn("## The spec", reviewer)
        self.assertIn("is category `goal-alignment`, severity `Important`", reviewer)
        self.assertIn("The design never overrides the intent.", reviewer)
        skill = " ".join((EXTENSION / "commands" / "review.md").read_text().split())
        self.assertIn("Never add `--input spec=...` unless the person asked for it", skill)

    def test_the_script_is_registered(self):
        manifest = yaml.safe_load((EXTENSION / "extension.yml").read_text())
        self.assertIn("scripts/spec.py", [s["file"] for s in manifest["provides"]["scripts"]])

    def test_the_config_keys_are_commented_out(self):
        template = (EXTENSION / "whetstone-core-config.template.yml").read_text()
        self.assertEqual(yaml.safe_load(template), {"base_ref": "origin/main"})
        for key in ("spec_source", "spec_ref", "require_spec"):
            self.assertIn(f"# {key}: ", template)


class Run(Case):
    """setup, summarize and report, run as the workflow runs them, in a repository with Whetstone installed."""
    LOCAL = ".review/\n.specify/workflows/runs/\n.specify/**/.cache/\n.specify/.*.lock\n__pycache__/\n"

    def env(self, spec_input="s=auto"):
        env = {k: v for k, v in GIT_ENV.items()
               if k not in ("SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE", "CLAUDE_CONFIG_DIR")}
        return {**env, lockdown.ENV: lockdown.EXTRA_ARGS, "TMPDIR": str(tmpdir(self)),
                "PYTHONPYCACHEPREFIX": str(tempdir(self)), "HOME": str(tempdir(self)), "WHETSTONE_RUN_ID": "test-run",
                "WHETSTONE_SPEC": spec_input, "TYPESAFE_API_KEY": "test-key"}

    def whetstone(self, project, command, env, code=0) -> dict:
        done = subprocess.run([sys.executable, "-I", "-B", ".specify/extensions/whetstone-core/scripts/whetstone.py",
                               command], cwd=project, capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def project(self, signed=lambda pinned: freeze(INTENT, ".", pinned), config="") -> Path:
        project = init(tempdir(self) / "project")
        install(project)
        pinned = commit(project, "base", {".gitignore": self.LOCAL, "a.py": "a = 1\n", **ADR,
                                          ".specify/extensions/whetstone-core/whetstone-core-config.yml":
                                              "base_ref: main\n" + config})
        commit(project, "spec", tiers(signed=signed(pinned)))
        git(project, "checkout", "-q", "-b", FEATURE)
        commit(project, "code", {"a.py": "a = 2\n"})
        return project

    def review(self, project, env, triage_dismisses=True):
        """What the review and triage steps would leave: a goal-alignment finding and a correctness finding, both
        Important, both judged bikeshedding by triage."""
        review = project / ".review"
        base, head = (review / "base").read_text().strip(), (review / "head").read_text().strip()
        finding = {"severity": "Important", "confidence": 90, "file": "a.py", "line_start": 1, "description": "d",
                   "rationale": "r", "fix": "f", "source_agent": "code-reviewer", "resolution": "pending",
                   "round_found": 1}
        findings = {"schema_version": "whetstone.findings/1", "round": 1, "base": base, "head": head,
                    "agents_run": ["code-reviewer"], "files_reviewed": ["a.py"],
                    "findings": [{**finding, "id": "FINDING-1", "category": "goal-alignment"},
                                 {**finding, "id": "FINDING-2", "category": "correctness"}]}
        triage = {"schema_version": "whetstone.triage/1", "round": 1, "backend": "test", "threshold": 0.5,
                  "results": [{"finding_id": i, "p_bikeshedding": 0.9, "basis": "taste",
                               "dismissed": triage_dismisses} for i in ("FINDING-1", "FINDING-2")]}
        (review / "current" / "findings.json").write_text(json.dumps(findings))
        (review / "current" / "triage.json").write_text(json.dumps(triage))
        # The run state Spec Kit keeps: one agent step, whose answer lists a call it was refused.
        answer = {"type": "result", "subtype": "success", "result": "{}",
                  "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "curl x"}}]}
        node = {"result": {"status": "completed", "output": {"command": "speckit.whetstone-shim-check.run",
                                                             "exit_code": 0, "stdout": json.dumps(answer)}}}
        state = project / ".specify" / "workflows" / "runs" / "test-run" / "state.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"execution": {"sequence": {"nodes": [node]}}}))
        return self.whetstone(project, "summarize", env)

    def reviewed(self):
        """A project set up and reviewed, with the drafts the agents leave in TMPDIR."""
        project, env = self.project(), self.env()
        self.whetstone(project, "setup", env)
        self.review(project, env)
        (Path(env["TMPDIR"]) / "findings-draft.json").write_text("{}")
        return project, env

    def test_the_agents_drafts_in_tmpdir_do_not_stop_the_report(self):
        """The guard's checks, not setup's: TMPDIR is fresh at setup, and the agents write it after."""
        project, env = self.reviewed()
        self.whetstone(project, "report", env)
        self.assertTrue((project / ".review" / "report.json").exists())

    def test_the_report_refuses_what_the_last_agent_left_that_only_the_integrity_check_sees(self):
        """Compiled Python beside Whetstone's own scripts is ignored, so the tree of the change does not show it; the
        integrity check, which the guard runs before every agent step, catches it after the last one."""
        project, env = self.reviewed()
        planted = project / ".specify" / "extensions" / "whetstone-core" / "scripts" / "__pycache__"
        planted.mkdir()
        (planted / "whetstone.cpython-313.pyc").write_bytes(b"\0")
        self.whetstone(project, "report", env, code=1)
        self.assertFalse((project / ".review" / "report.json").exists())
        shutil.rmtree(planted)  # without it, the same report goes out: the refusal was the plant's
        self.whetstone(project, "report", env)

    def test_setup_binds_and_the_report_carries_it(self):
        project = self.project()
        env = self.env()
        done = self.whetstone(project, "setup", env)
        self.assertEqual({k: done["spec"][k] for k in ("feature", "kind", "source", "warnings")},
                         {"feature": FEATURE, "kind": "spec", "source": "repo", "warnings": []})
        self.assertTrue((project / OUT / "intent" / "spec.md").is_file())
        summary = self.review(project, env)
        self.assertEqual((summary["dismissed"], summary["actionable"], summary["goal_alignment_kept"]), (1, 1, 1))
        saved = json.loads((project / ".review" / "current" / "summary.json").read_text())
        self.assertEqual((saved["actionable_ids"], saved["dismissed_ids"], saved["goal_alignment_kept_ids"]),
                         (["FINDING-1"], ["FINDING-2"], ["FINDING-1"]))
        done = self.whetstone(project, "report", env)
        report = json.loads((project / ".review" / "report.json").read_text())
        self.assertEqual(report["spec"]["feature"], FEATURE)
        self.assertEqual(report["denied_calls"], [{"agent": "speckit.whetstone-shim-check.run", "tool": "Bash",
                                                   "input": {"command": "curl x"}}])
        self.assertEqual(done["denied_calls"], 1)
        self.assertEqual(report["spec"], json.loads((project / ".review" / "current" / "spec.json").read_text()))

    def test_unbound_triage_dismisses_as_before_and_the_report_says_null(self):
        project = self.project()
        env = self.env("s=none")
        done = self.whetstone(project, "setup", env)
        self.assertIsNone(done["spec"]["kind"])
        summary = self.review(project, env)
        self.assertEqual((summary["dismissed"], summary["actionable"], summary["goal_alignment_kept"]), (2, 0, 0))
        self.whetstone(project, "report", env)
        report = json.loads((project / ".review" / "report.json").read_text())
        self.assertIsNone(report["spec"])
        self.assertEqual(len(report["warnings"]), 1)
        self.assertTrue(report["warnings"][0]["warning"].startswith(f"spec=none, but {FEATURE} is at the merge-base"))

    def test_every_warning_reaches_the_report(self):
        project = self.project()
        git(project, "checkout", "-q", "main")
        commit(project, "adr", {"docs/adr/0002-use-redis.md": "x\n", "docs/adr/0003-use-kafka.md": "y\n"})
        git(project, "checkout", "-q", FEATURE)
        git(project, "merge", "-q", "--no-edit", "main")
        write(project, {f"specs/design/{FEATURE}/tasks.md": "changed\n"})
        env = self.env()
        self.assertEqual(len(self.whetstone(project, "setup", env)["spec"]["warnings"]), 2)
        state = project / ".specify" / "workflows" / "runs" / "test-run" / "state.json"
        state.parent.mkdir(parents=True)
        state.write_text("{}")
        self.whetstone(project, "report", env)
        report = json.loads((project / ".review" / "report.json").read_text())
        self.assertEqual(len(report["warnings"]), 2)

    def test_setup_refuses_naming_the_next_step(self):
        missing = "1234567890" * 4
        project = self.project(signed=lambda pinned: freeze(INTENT, ".", missing))
        done = self.whetstone(project, "setup", self.env(), code=2)
        self.assertIn(f"the spec: the repository under review lacks commit {missing}", done["error"])
        project = self.project(config="spec_source: harness\n")
        done = self.whetstone(project, "setup", self.env(), code=1)
        self.assertIn("the spec: spec_source is harness, but this project has no repo/", done["error"])
        self.assertFalse((project / ".review").exists())  # refused before .review/ is touched


if __name__ == "__main__":
    unittest.main()

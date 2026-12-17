"""freeze.py: the sign-off on a feature's intent tier and the ADRs it rests on, in a repository and in a harness.

Each case runs the script as the person does, from the project root of a throwaway checkout. The record's format is
recomputed here from the contract, not with the script's own functions.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from paths import PY, SCRIPTS

import drive
import freeze

SCRIPT = SCRIPTS / "freeze.py"
FEATURE = "7-demo"
INTENT = Path("specs/intent") / FEATURE
CONFIG = Path(".specify/extensions/whetstone-plan/whetstone-plan-config.yml")
# The test's own git: no user or system config, so no hook or setting of this machine reaches the fixtures.
GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "init.defaultBranch=main")
INTENT_FILES = {"spec.md": b"# Intent\n\n- **AS-001**: Given x, When y, Then z\n", "idea.md": b"The issue.\n",
                "criticise.md": b"- an edge case\n", "notes/caf\u00e9.md": "\u00e9t\u00e9\n".encode()}
ADRS = {"0001-store.md": b"# Store in a file\n", "drafts/0002-cache.md": b"# Cache\n"}


def git(where, *args) -> str:
    return subprocess.run([*GIT, "-C", str(where), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def contract_hash(record: dict) -> str:
    """K2: sha256 of the canonical JSON of the record's schema, feature, intent and adr."""
    core = {k: record[k] for k in ("schema", "feature", "intent", "adr")}
    return "sha256:" + sha256(json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                              .encode("utf-8"))


class Project:
    """A checkout with ADRs committed under docs/adr and a feature's intent staged, as the person stages it before
    signing. In a harness the code repository is a clone of its own at repo/, and the ADRs are there."""

    def __init__(self, harness: bool):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "project"
        git(self._tmp.name, "init", "-q", str(self.root))
        self.harness = harness
        self.code = self.root / "repo" if harness else self.root
        if harness:
            (self.root / ".gitignore").write_text("repo/\n")
            self.commit(self.root, "the harness")
            git(self.root, "init", "-q", str(self.code))
        self.write(self.code / "docs" / "adr", ADRS)
        (self.code / "src.py").write_text("x = 1\n")
        self.commit(self.code, "ADRs")
        # A commit of the project's own repository that holds no intent.
        self.first = git(self.root, "rev-parse", "HEAD")
        self.write(self.root / INTENT, INTENT_FILES)
        self.stage()
        self.env = {**GIT_ENV, "USER": "tester"}

    def stage(self):
        git(self.root, "add", "-A", "--", str(INTENT))

    def close(self):
        self._tmp.cleanup()

    @staticmethod
    def write(folder: Path, files: dict):
        for name, data in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)

    def commit(self, where: Path, message: str) -> str:
        git(where, "add", "-A", ".")
        git(where, "commit", "-q", "--allow-empty", "-m", message)
        return git(where, "rev-parse", "HEAD")

    def config(self, text: str):
        (self.root / CONFIG).parent.mkdir(parents=True, exist_ok=True)
        (self.root / CONFIG).write_text(text)

    def run(self, *args, env=None) -> subprocess.CompletedProcess:
        return subprocess.run([*PY, str(SCRIPT), *args], cwd=self.root, env=env or self.env, capture_output=True,
                              text=True)

    def sign(self) -> subprocess.CompletedProcess:
        done = self.run("sign", FEATURE)
        assert done.returncode == 0, done.stderr
        return done

    @property
    def freeze(self) -> Path:
        return self.root / INTENT / "FREEZE"

    def record(self) -> dict:
        return json.loads(self.freeze.read_text(encoding="utf-8"))

    def rewrite(self, change):
        """FREEZE edited by `change` and sealed again, as anyone who can write it could."""
        record = self.record()
        change(record)
        record["hash"] = contract_hash(record)
        self.freeze.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


class Base:
    """The cases every mode shares; a subclass says which mode."""
    HARNESS = False

    def setUp(self):
        self.project = Project(self.HARNESS)
        self.addCleanup(self.project.close)

    def assert_problem(self, done, code, *said):
        """Exits `code`, every line naming its next step, and says each of `said`."""
        self.assertEqual(done.returncode, code, done.stderr)
        lines = done.stderr.strip().splitlines()
        self.assertTrue(lines)
        for line in lines:
            self.assertIn("Next step:", line)
        for phrase in said:
            self.assertIn(phrase, done.stderr)

    def prefix(self):
        return "repo/" if self.HARNESS else ""

    # Round trip

    def test_a_signed_intent_checks(self):
        signed = self.project.sign()
        self.assertIn("Next step: commit", signed.stdout)
        done = self.project.run("check", FEATURE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("FREEZE checks", done.stdout)

    def test_a_folder_renamed_to_a_linear_issues_feature_is_signed_again_under_its_new_name(self):
        """A Linear issue that moved team has its folder renamed. The sign-off names the feature, so the old one does
        not check under the new name, and signing again replaces it."""
        self.project.sign()
        self.project.stage()
        renamed = "abc-7-demo"
        git(self.project.root, "mv", str(INTENT), str(INTENT.with_name(renamed)))
        self.assert_problem(self.project.run("check", renamed), 1)
        done = self.project.run("sign", renamed)
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.project.run("check", renamed)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_record_holds_the_intent_the_adrs_at_head_and_who_signed(self):
        self.project.sign()
        record = self.project.record()
        self.assertEqual(set(record), {"schema", "feature", "intent", "adr", "hash", "signed_by", "signed_at"})
        self.assertEqual((record["schema"], record["feature"]), ("whetstone.freeze/1", FEATURE))
        self.assertEqual(record["intent"], {name: sha256(data) for name, data in INTENT_FILES.items()})
        self.assertEqual(record["adr"], {
            "root": "repo" if self.HARNESS else ".",
            "commit": git(self.project.code, "rev-parse", "HEAD"),
            "folders": ["docs/adr"],
            "files": {f"docs/adr/{name}": sha256(data) for name, data in ADRS.items()}})
        self.assertEqual(record["signed_by"], "tester")
        self.assertRegex(record["signed_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_the_file_and_its_hash_are_the_contracts_bytes(self):
        """The file is JSON with an indent of 2 and sorted keys, ASCII-escaped; the hash is over compact, sorted,
        UTF-8 JSON of the core."""
        self.project.sign()
        data = self.project.freeze.read_bytes()
        record = json.loads(data)
        self.assertEqual(data, (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        self.assertIn(b'"notes/caf\\u00e9.md"', data)
        self.assertEqual(record["hash"], contract_hash(record))
        self.assertEqual(freeze.seal(record), contract_hash(record))

    def test_no_user_signs_as_unknown(self):
        env = {k: v for k, v in self.project.env.items() if k != "USER"}
        self.assertEqual(self.project.run("sign", FEATURE, env=env).returncode, 0)
        self.assertEqual(self.project.record()["signed_by"], "unknown")

    def test_signing_again_replaces_the_record_and_leaves_nothing_else(self):
        self.project.sign()
        (self.project.root / INTENT / "spec.md").write_text("# Intent, changed\n")
        self.project.stage()
        self.project.sign()
        self.assertEqual(self.project.record()["intent"]["spec.md"], sha256(b"# Intent, changed\n"))
        self.assertEqual(sorted(p.name for p in (self.project.root / INTENT).iterdir()),
                         ["FREEZE", "criticise.md", "idea.md", "notes", "spec.md"])
        self.assertEqual(list(SCRIPTS.parent.rglob("__pycache__")), [])

    def test_the_folders_the_config_lists_are_pinned_each_and_sorted(self):
        self.project.write(self.project.code / "arch" / "decisions", {"0001-a.md": b"a\n"})
        self.project.commit(self.project.code, "more ADRs")
        self.project.config("adr_folders:\n  - docs/adr\n  - arch/decisions\n")
        self.project.sign()
        adr = self.project.record()["adr"]
        self.assertEqual(adr["folders"], ["arch/decisions", "docs/adr"])
        self.assertEqual(sorted(adr["files"]), ["arch/decisions/0001-a.md", "docs/adr/0001-store.md",
                                                "docs/adr/drafts/0002-cache.md"])

    def test_no_adr_folder_pins_no_adr(self):
        self.project.config("adr_folders: []\n")
        self.project.sign()
        self.assertEqual((self.project.record()["adr"]["folders"], self.project.record()["adr"]["files"]), ([], {}))
        self.assertEqual(self.project.run("check", FEATURE).returncode, 0)

    # What check finds

    def test_check_names_every_intent_file_added_changed_or_removed(self):
        self.project.sign()
        folder = self.project.root / INTENT
        (folder / "spec.md").write_text("changed\n")
        (folder / "notes" / "new.md").write_text("new\n")
        (folder / "idea.md").unlink()
        self.project.stage()
        done = self.project.run("check", FEATURE)
        self.assert_problem(done, 1, "added `notes/new.md`", "changed `spec.md`", "removed `idea.md`", "signs again")
        self.assertEqual(len(done.stderr.strip().splitlines()), 1)

    def test_an_adr_merged_later_or_a_changed_config_does_not_break_a_sign_off(self):
        """FREEZE pins the ADRs at its commit, and check reads the folders from FREEZE, never from the config."""
        self.project.sign()
        self.project.write(self.project.code / "docs" / "adr", {"0003-later.md": b"later\n"})
        self.project.commit(self.project.code, "a later ADR")
        self.project.config("adr_folders:\n  - elsewhere\n")
        done = self.project.run("check", FEATURE)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_freeze_edited_after_signing_does_not_check(self):
        self.project.sign()
        record = self.project.record()
        record["intent"]["spec.md"] = sha256(b"something else")
        self.project.freeze.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        self.assert_problem(self.project.run("check", FEATURE), 1, "does not match its own hash", "changed `spec.md`")

    def test_adrs_a_resealed_freeze_misstates_are_named(self):
        self.project.sign()

        def change(record):
            files = record["adr"]["files"]
            files["docs/adr/0001-store.md"] = sha256(b"other")
            files["docs/adr/0009-gone.md"] = sha256(b"gone")
            del files["docs/adr/drafts/0002-cache.md"]
        self.project.rewrite(change)
        self.assert_problem(self.project.run("check", FEATURE), 1, "the ADRs at",
                            "added `docs/adr/drafts/0002-cache.md`", "changed `docs/adr/0001-store.md`",
                            "removed `docs/adr/0009-gone.md`")

    def test_a_folder_git_cannot_read_is_not_one_the_commit_lacks(self):
        self.project.sign()
        self.assertEqual(self.project.run("check", FEATURE).returncode, 0)
        on_the_way = git(self.project.code, "rev-parse", "HEAD:docs")
        (self.project.code / ".git/objects" / on_the_way[:2] / on_the_way[2:]).unlink()
        done = self.project.run("check", FEATURE)
        self.assert_problem(done, 2, "git could not", on_the_way)
        self.assertNotIn("signs again", done.stderr)

    def test_a_folder_the_pinned_commit_lacks_is_named(self):
        self.project.sign()
        self.project.rewrite(lambda r: r["adr"].update(folders=["docs/adr", "docs/none"]))
        self.assert_problem(self.project.run("check", FEATURE), 1, "has no ADR folder `docs/none`")

    def test_a_pinned_commit_the_code_repository_lacks_cannot_be_checked_and_names_the_fetch(self):
        self.project.sign()
        self.project.rewrite(lambda r: r["adr"].update(commit="1" * 40))
        fetch = f"`git {'-C repo ' if self.HARNESS else ''}fetch origin {'1' * 40}`"
        self.assert_problem(self.project.run("check", FEATURE), 2, "1" * 40, fetch)

    def test_a_record_that_is_not_one_is_refused_naming_why(self):
        self.project.sign()
        signed = self.project.freeze.read_text()
        cases = {
            "not JSON": ("{", "JSONDecodeError"),
            "not an object": ("[]", "its keys are not"),
            "a key missing": (json.dumps({k: v for k, v in json.loads(signed).items() if k != "signed_at"}),
                              "its keys are not"),
            "another schema": (signed.replace("whetstone.freeze/1", "whetstone.freeze/2"), "`schema`"),
            "another feature": (signed.replace(f'"feature": "{FEATURE}"', '"feature": "7-other"'), "`feature`"),
            "a commit that is no id": (re.sub(r'"commit": "[0-9a-f]+"', '"commit": "HEAD"', signed), "`adr.commit`"),
            "a folder that leaves the repository": (signed.replace('"docs/adr"\n', '"../docs/adr"\n'), "`adr.folders`"),
            "a file outside the folders": (signed.replace('"docs/adr/0001-store.md"', '"src.py"'), "`adr.files`"),
            "a root that is a list": (re.sub(r'"root": "[^"]*"', '"root": ["repo"]', signed), "`adr.root`"),
        }
        for case, (text, said) in cases.items():
            with self.subTest(case):
                self.project.freeze.write_text(text)
                self.assert_problem(self.project.run("check", FEATURE), 1, "is not a whetstone.freeze/1 record", said)

    def test_a_freeze_signed_in_the_other_mode_is_refused(self):
        self.project.sign()
        self.project.rewrite(lambda r: r["adr"].update(root="." if self.HARNESS else "repo"))
        self.assert_problem(self.project.run("check", FEATURE), 1, "signs again here",
                            f"signed in {'a repository' if self.HARNESS else 'a harness'}")

    def test_an_unsigned_intent_does_not_check(self):
        self.assert_problem(self.project.run("check", FEATURE), 1, "not signed", f"freeze.py sign {FEATURE}")

    # check --at

    def test_check_at_a_commit_reads_the_intent_and_freeze_there(self):
        self.project.sign()
        before = self.project.commit(self.project.root, "the signed intent")
        (self.project.root / INTENT / "spec.md").write_text("an edit nobody signed\n")
        (self.project.root / INTENT / "FREEZE").unlink()
        done = self.project.run("check", FEATURE, "--at", before)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.project.run("check", FEATURE, "--at", "HEAD").returncode, 0)
        self.assert_problem(self.project.run("check", FEATURE), 1, "not signed")

    def test_check_at_a_commit_names_its_differences(self):
        self.project.sign()
        (self.project.root / INTENT / "spec.md").write_text("changed after signing\n")
        self.project.commit(self.project.root, "an unsigned change")
        self.assert_problem(self.project.run("check", FEATURE, "--at", "HEAD"), 1, "in `HEAD`", "changed `spec.md`")

    def test_check_at_a_commit_without_the_freeze_or_the_folder_is_refused(self):
        unsigned = self.project.commit(self.project.root, "the intent, unsigned")
        self.assert_problem(self.project.run("check", FEATURE, "--at", unsigned), 1, "has no FREEZE")
        self.assert_problem(self.project.run("check", FEATURE, "--at", self.project.first), 1,
                            "so there is no intent there")

    def test_check_at_what_is_no_commit_cannot_run(self):
        self.project.commit(self.project.root, "x")
        for at in ("nope", "-h", "HEAD:specs", "1" * 40, "A" * 40):
            with self.subTest(at=at):
                self.assert_problem(self.project.run("check", FEATURE, "--at", at), 2, "is no commit")

    def test_a_link_at_the_commit_is_refused(self):
        self.project.sign()
        os.symlink("spec.md", self.project.root / INTENT / "alias.md")
        self.project.commit(self.project.root, "a link")
        self.assert_problem(self.project.run("check", FEATURE, "--at", "HEAD"), 1, "`alias.md`", "links")

    # Refusals of sign

    def assert_unsigned(self, done, code, *said):
        self.assert_problem(done, code, *said)
        self.assertFalse(self.project.freeze.exists())
        self.assertEqual([p.name for p in (self.project.root / INTENT).iterdir() if p.name.startswith(".FREEZE")],
                         [])

    def test_a_name_that_is_no_feature_cannot_be_signed_or_checked(self):
        for action in ("sign", "check"):
            for name in ("7_demo", "07-demo", "specs/intent/7-demo", "7-demo/", "../7-demo", ""):
                with self.subTest(action=action, name=name):
                    self.assert_problem(self.project.run(action, name), 2, "is not a feature")

    def test_usage_other_than_sign_or_check_is_refused(self):
        for args in ((), ("sign",), ("check", FEATURE, "--at"), ("check", FEATURE, "--from", "HEAD"),
                     ("verify", FEATURE)):
            with self.subTest(args=args):
                self.assert_problem(self.project.run(*args), 2, "Usage:")

    def test_no_intent_folder_or_no_spec_md_is_not_signed(self):
        (self.project.root / INTENT / "spec.md").unlink()
        self.project.stage()
        self.assert_unsigned(self.project.run("sign", FEATURE), 1, "holds no spec.md")
        self.assert_problem(self.project.run("sign", "8-none"), 1, "there is no `specs/intent/8-none`")

    def test_a_link_in_the_intent_is_refused(self):
        folder = self.project.root / INTENT
        for name, make in (("to-file.md", lambda p: os.symlink("spec.md", p)),
                           ("to-folder", lambda p: os.symlink("notes", p)),
                           ("dangling.md", lambda p: os.symlink("/nonexistent", p)),
                           ("notes/outside.md", lambda p: os.symlink("/etc/hostname", p))):
            with self.subTest(name=name):
                make(folder / name)
                self.project.stage()
                self.assert_unsigned(self.project.run("sign", FEATURE), 1, f"`{name}`", "A link is refused")
                (folder / name).unlink()
                self.project.stage()

    def test_a_file_git_ignores_in_the_intent_is_neither_signed_nor_refused(self):
        """No commit holds it, so the intent at a commit checks without it."""
        (self.project.root / ".gitignore").write_text(("repo/\n" if self.HARNESS else "") + ".*.swp\n")
        (self.project.root / INTENT / ".spec.md.swp").write_text("swap\n")
        self.project.sign()
        self.assertNotIn(".spec.md.swp", self.project.record()["intent"])
        self.assertEqual(self.project.run("check", FEATURE).returncode, 0)

    def test_what_is_signed_is_what_is_staged_never_the_working_tree(self):
        (self.project.root / INTENT / "spec.md").write_text("# An edit not staged\n")
        self.project.sign()
        self.assertEqual(self.project.record()["intent"]["spec.md"], sha256(INTENT_FILES["spec.md"]))
        self.assertEqual(self.project.run("check", FEATURE).returncode, 0)

    def test_the_intent_is_signed_as_git_stores_it(self):
        """The person's git converts line ends as their settings say; FREEZE hashes the blob it stored, so a commit
        of the intent checks whatever those settings are."""
        (self.project.root / ".gitattributes").write_text("*.md text eol=crlf\n")
        (self.project.root / INTENT / "spec.md").write_bytes(b"# Intent\r\n\r\nCRLF in the working tree.\r\n")
        git(self.project.root, "-c", "core.autocrlf=true", "add", "-A", "--", str(INTENT), ".gitattributes")
        self.project.sign()
        self.assertEqual(self.project.record()["intent"]["spec.md"],
                         sha256(b"# Intent\n\nCRLF in the working tree.\n"))
        self.project.commit(self.project.root, "the signed intent")
        self.assertEqual(self.project.run("check", FEATURE, "--at", "HEAD").returncode, 0)

    def test_a_linked_intent_tier_is_refused(self):
        specs = self.project.root / "specs"
        shutil.move(specs / "intent", self.project.root / "elsewhere")
        os.symlink("../elsewhere", specs / "intent")
        self.assert_problem(self.project.run("sign", FEATURE), 1, "`specs/intent` is a link")

    def test_a_freeze_that_is_no_regular_file_is_refused(self):
        for case, make, remove in (("link", lambda p: os.symlink("spec.md", p), Path.unlink),
                                   ("folder", Path.mkdir, Path.rmdir)):
            with self.subTest(case):
                make(self.project.freeze)
                self.assert_problem(self.project.run("sign", FEATURE), 1, "is not a regular file")
                self.assert_problem(self.project.run("check", FEATURE), 1)
                remove(self.project.freeze)

    def test_changes_to_an_adr_folder_head_does_not_hold_are_not_signed(self):
        """FREEZE pins what HEAD holds: an ADR edited, added or staged but not committed is left out, and signing
        reads no working tree, so a file only the person's own git ignores cannot make it refuse."""
        adr = self.project.code / "docs" / "adr"
        self.project.sign()
        head = self.project.record()["adr"]
        (adr / "0001-store.md").write_text("edited\n")
        (adr / "0003-new.md").write_text("new\n")
        (adr / "0004.md").write_text("x\n")
        git(self.project.code, "add", "docs/adr/0004.md")
        self.project.sign()
        self.assertEqual(self.project.record()["adr"], head)
        done = self.project.run("check", FEATURE)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_an_adr_folder_head_lacks_or_that_holds_a_link_is_refused(self):
        self.project.config("adr_folders:\n  - docs/adr\n  - docs/none\n")
        self.assert_unsigned(self.project.run("sign", FEATURE), 1, "has no ADR folder `docs/none`", str(CONFIG),
                             "adr_folders: []")
        self.project.config("adr_folders:\n  - src.py\n")
        self.assert_unsigned(self.project.run("sign", FEATURE), 1, "has no ADR folder `src.py`")
        self.project.config("adr_folders:\n  - docs/adr\n")
        os.symlink("0001-store.md", self.project.code / "docs" / "adr" / "alias.md")
        self.project.commit(self.project.code, "a link among the ADRs")
        self.assert_unsigned(self.project.run("sign", FEATURE), 1, "`alias.md`", "links")

    def test_a_config_it_cannot_read_stops_it(self):
        self.project.config("adr_folders: docs/adr\n")
        self.assert_unsigned(self.project.run("sign", FEATURE), 2, "adr_folders", str(CONFIG))


class InARepository(Base, unittest.TestCase):
    HARNESS = False

    def test_a_project_below_its_checkouts_top_level_cannot_sign(self):
        below = self.project.root / "dev"
        (below / INTENT).mkdir(parents=True)
        (below / INTENT / "spec.md").write_text("x\n")
        done = subprocess.run([*PY, str(SCRIPT), "sign", FEATURE], cwd=below, env=self.project.env,
                              capture_output=True, text=True)
        self.assert_problem(done, 2, "below the top level")

    def test_a_repository_with_no_commit_cannot_sign(self):
        shutil.rmtree(self.project.root / ".git")
        git(self.project.root.parent, "init", "-q", str(self.project.root))
        self.project.stage()
        self.assert_unsigned(self.project.run("sign", FEATURE), 2, "no commit at HEAD")

    def test_the_deny_rule_names_this_script_as_the_person_runs_it(self):
        self.assertEqual(drive.FREEZE_SIGN, f"Bash({freeze.SIGN}*)")
        self.assertEqual(freeze.SIGN.split()[3], ".specify/extensions/whetstone-plan/scripts/freeze.py")
        self.assertEqual(freeze.SIGN.split()[:3], ["python3", "-I", "-B"])


class InAHarness(Base, unittest.TestCase):
    """The intent is in the harness; the ADRs are read from the clone at repo/."""
    HARNESS = True

    def test_a_harness_whose_repo_is_no_clone_of_its_own_cannot_sign_or_check(self):
        shutil.rmtree(self.project.code / ".git")
        for action in ("sign", "check"):
            with self.subTest(action=action):
                self.assert_problem(self.project.run(action, FEATURE), 2, "`repo/.git` is not a directory")

    def test_a_clone_that_lost_the_pinned_commit_names_the_fetch(self):
        """As a clone that never fetched it: the ADR change is reset away and pruned."""
        self.project.write(self.project.code / "docs" / "adr", {"0003-new.md": b"new\n"})
        self.project.commit(self.project.code, "an ADR")
        self.project.sign()
        pinned = self.project.record()["adr"]["commit"]
        git(self.project.code, "reset", "-q", "--hard", "HEAD~1")
        git(self.project.code, "update-ref", "-d", "ORIG_HEAD")
        git(self.project.code, "reflog", "expire", "--expire=now", "--all")
        git(self.project.code, "gc", "-q", "--prune=now")
        self.assert_problem(self.project.run("check", FEATURE), 2, f"lacks `{pinned}`",
                            f"`git -C repo fetch origin {pinned}`")

    def test_the_intent_at_a_commit_is_the_harnesss_not_the_clones(self):
        self.project.sign()
        signed = self.project.commit(self.project.root, "the signed intent")
        self.assertEqual(self.project.run("check", FEATURE, "--at", signed).returncode, 0)
        clone_head = git(self.project.code, "rev-parse", "HEAD")
        self.assert_problem(self.project.run("check", FEATURE, "--at", clone_head), 2, "is no commit")


if __name__ == "__main__":
    unittest.main()

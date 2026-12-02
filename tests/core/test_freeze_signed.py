"""A FREEZE the planner signs is one the review accepts. The planner's freeze.py and the review's spec.py install
apart and each computes the record on its own, so this runs the real `freeze.py sign` in a repository and in a harness,
then binds the review to it. Paths with spaces and non-ASCII letters, a nested file, an executable ADR and CRLF line
ends are in the intent and the ADRs, since those are where two hashers drift. Then one changed byte, signed by neither,
is refused by both. Run under the uv test command."""
import json
import os
import subprocess

from paths import REPO
from gitfixture import GIT_ENV, commit, git, init, tempdir, write
from test_spec import ADR, DESIGN, FEATURE, IGNORE, INTENT, OUT, Case

FREEZE_PY = REPO / "extensions" / "whetstone-plan" / "scripts" / "freeze.py"
INTENT_X = {**INTENT, "notes/Grüße und mehr.md": "Ünïcode, a space,\r\nand CRLF.\r\n"}
ADR_X = {**ADR, "docs/adr/0002 räum auf.md": "# Clean up\r\n\r\nStatus: accepted\r\n"}
RUN = "#!/bin/sh\necho adr\n"


class SignedByThePlanner(Case):
    def freeze_py(self, project, *args, code=0) -> str:
        done = subprocess.run(["python3", "-I", "-B", str(FREEZE_PY), *args], cwd=project, capture_output=True,
                              text=True, env={**GIT_ENV, "USER": "planner"})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def tiers(self, root, *git_options: str):
        """The feature's tiers written and staged, as the person stages the intent before signing it."""
        write(root, {f"specs/intent/{FEATURE}/{p}": t for p, t in INTENT_X.items()})
        write(root, {f"specs/design/{FEATURE}/{p}": t for p, t in DESIGN.items()})
        git(root, *git_options, "add", "-A", "--", "specs")

    def adrs(self, root, ignore: str | None = None) -> str:
        """The code repository's first commit, which FREEZE pins: it is HEAD when the intent is signed."""
        write(root, {"a.py": "a = 1\n", **ADR_X, "docs/adr/run.sh": RUN, **({".gitignore": ignore} if ignore else {})})
        os.chmod(root / "docs/adr/run.sh", 0o755)
        return commit(root, "base")

    def accepted(self, project, pinned, root):
        b = self.bound(project)
        self.assertEqual(b["warnings"], [])
        self.assertEqual((b["feature"], b["kind"], b["freeze"]["signed_by"]), (FEATURE, "spec", "planner"))
        self.assertEqual(b["adr"]["commit"], pinned)
        self.assertEqual(b["adr"]["files"], sorted([*ADR_X, "docs/adr/run.sh"]))
        signed = json.loads((project / f"specs/intent/{FEATURE}/FREEZE").read_text())
        self.assertEqual((signed["adr"]["root"], sorted(signed["intent"])), (root, sorted(INTENT_X)))
        for name, text in INTENT_X.items():
            self.assertEqual((project / OUT / "intent" / name).read_bytes(), text.encode())
        for name, text in ADR_X.items():
            self.assertEqual((project / OUT / "adr" / name).read_bytes(), text.encode())
        return b

    def test_a_repository(self):
        project = init(tempdir(self) / "project")
        pinned = self.adrs(project, IGNORE)
        self.tiers(project)
        self.freeze_py(project, "sign", FEATURE)
        spec = commit(project, "spec", {})
        self.freeze_py(project, "check", FEATURE, "--at", spec)
        git(project, "checkout", "-q", "-b", FEATURE)
        commit(project, "code", {"a.py": "a = 2\n"})
        self.accepted(project, pinned, ".")

        git(project, "checkout", "-q", "main")
        commit(project, "an unsigned edit", {f"specs/intent/{FEATURE}/notes/Grüße und mehr.md": "Ünïcode.\n"})
        self.freeze_py(project, "check", FEATURE, "--at", "HEAD", code=1)
        git(project, "checkout", "-q", FEATURE)
        git(project, "merge", "-q", "--no-edit", "main")
        self.refused(project, f"FREEZE of {FEATURE} does not match")

    def test_line_ends_the_persons_git_converts(self):
        """The person's git, with its own settings, stores the intent; whatever it converts, the review checks the
        blobs it stored, which is what FREEZE signs."""
        project = init(tempdir(self) / "project")
        pinned = self.adrs(project, IGNORE)
        (project / ".gitattributes").write_text("specs/**/*.md text eol=crlf\n")
        self.tiers(project, "-c", "core.autocrlf=true")
        self.freeze_py(project, "sign", FEATURE)
        git(project, "-c", "core.autocrlf=true", "add", "-A")
        git(project, "-c", "core.autocrlf=true", "commit", "-q", "-m", "spec")
        self.freeze_py(project, "check", FEATURE, "--at", "HEAD")
        git(project, "checkout", "-q", "-b", FEATURE)
        commit(project, "code", {"a.py": "a = 2\n"})
        self.assertEqual(self.bound(project)["warnings"], [])

    def test_a_harness(self):
        origin = init(tempdir(self) / "origin")
        pinned = self.adrs(origin)
        harness = init(tempdir(self) / "harness")
        commit(harness, "install", {".gitignore": IGNORE + "repo/\n"})
        git(harness, "clone", "-q", str(origin), "repo")
        self.tiers(harness)
        self.freeze_py(harness, "sign", FEATURE)
        spec = commit(harness, "spec", {})
        self.freeze_py(harness, "check", FEATURE, "--at", spec)
        git(harness / "repo", "checkout", "-q", "-b", FEATURE)
        commit(harness / "repo", "code", {"a.py": "a = 2\n"})
        self.accepted(harness, pinned, "repo")

        commit(harness, "an unsigned edit", {f"specs/intent/{FEATURE}/spec.md": INTENT["spec.md"] + "\n"})
        self.freeze_py(harness, "check", FEATURE, "--at", "HEAD", code=1)
        self.refused(harness, f"FREEZE of {FEATURE} does not match spec_ref HEAD")

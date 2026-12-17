"""install.sh, run with sh against a local bare repository, with stand-ins for the tools it calls.

The stand-in `specify` keeps every call, makes `.specify/` on init, and on a bundle install or update writes what the
real one would that install.sh then reads or edits: each config file of the bundle's extensions, from the extension's
template, unless it is there already, and the bundle's record. `uv`, `claude` and `gh` keep any call made to them;
install.sh makes none. Git runs without your user and system config, so the harness commit is Whetstone's.
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from paths import REPO

INSTALL = REPO / "install.sh"
VERSION = re.search(r"^VERSION=(\S+)$", INSTALL.read_text(), re.M)[1]
BUNDLES = {"whetstone": REPO / "bundle" / "bundle.yml", "whetstone-planner": REPO / "bundle-plan" / "bundle.yml"}
CORE_CONFIG = ".specify/extensions/whetstone-core/whetstone-core-config.yml"
PLAN_CONFIG = ".specify/extensions/whetstone-plan/whetstone-plan-config.yml"
SETTINGS = ".claude/settings.json"
# The planner's config as its template gives it (adr_folders, default docs/adr), for a source tree whose extension
# ships no template yet.
PLAN_TEMPLATE = ("# Repository settings for whetstone-plan.\n\n"
                 "# The folders that hold the repository's ADRs, relative to its root.\n"
                 "adr_folders:\n  - docs/adr\n\n# A setting after the list.\nother: 1\n")

PLAN_ASK = ["Bash(python3 -I -B .specify/extensions/whetstone-plan/scripts/drive.py verdict *)",
            "Bash(specify workflow run whetstone-plan*)",
            "Bash(specify workflow run whetstone-design*)",
            "Bash(specify workflow resume *)",
            "Bash(python3 -I -B .specify/extensions/whetstone-build/scripts/build.py *)",
            "Bash(python3 -I -B .specify/extensions/whetstone-plan/scripts/freeze.py sign*)"]
REVIEW_ASK = ["Bash(specify workflow resume *)"]
INTENT = "Edit(./specs/intent/**)"
FREEZE_SIGN = PLAN_ASK[-1]
LOCAL = ".claude/settings.local.json"
GATE = REPO / "extensions" / "whetstone-plan" / "scripts" / "gate.py"
# The tool gate's hook as an install before this one wrote it.
OLD_GATE = 'python3 -I -B "$CLAUDE_PROJECT_DIR"/.specify/extensions/whetstone-plan/scripts/gate.py you'
OLD_HOOKS = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": OLD_GATE, "timeout": 30}]}],
             "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": OLD_GATE, "timeout": 60,
                                                       "onFailure": "block"}]}]}
LOCAL_DENY = ["Edit(./.specify/scripts/**)", "Edit(./.specify/extensions/**)", "Edit(./.specify/workflows/**)",
              "Edit(./.specify/presets/**)", "Edit(./.specify/templates/**)", "Edit(./.specify/integrations/**)",
              "Edit(./.specify/extensions.yml)", "Edit(./.specify/init-options.json)",
              "Edit(./.specify/integration.json)", "Edit(./.claude/**)", "Edit(~/.claude/**)"]

SPECIFY = '''#!PYTHON
import json, sys
from pathlib import Path
args = sys.argv[1:]
with open(CALLS, "a") as log:
    log.write(json.dumps(args) + "\\n")
spec = Path(".specify")
if args[:1] == ["init"]:
    spec.mkdir()
elif args[:2] in (["bundle", "install"], ["bundle", "update"]):
    bundle = args[2]
    version = args[args.index("--version") + 1] if args[1] == "install" else VERSION
    for name, text in json.loads(Path(CONFIGS).read_text())[bundle].items():
        config = spec / "extensions" / name
        if not config.exists():  # Spec Kit never overwrites a config file
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(text)
    if bundle == "whetstone-planner":  # the one script the install itself reads: the tool gate, which it copies
        gate = spec / "extensions" / "whetstone-plan" / "scripts" / "gate.py"
        gate.parent.mkdir(parents=True, exist_ok=True)
        gate.write_bytes(Path(GATE).read_bytes())
        if not Path(NO_BUILDER).exists():  # the one script the install looks for, to say the builder is there
            build = spec / "extensions" / "whetstone-build" / "scripts" / "build.py"
            build.parent.mkdir(parents=True, exist_ok=True)
            build.write_text("# build.py\\n")
    records = spec / "bundle-records.json"
    kept = json.loads(records.read_text())["bundles"] if records.exists() else []
    kept = [b for b in kept if b["bundle_id"] != bundle] + [{"bundle_id": bundle, "version": version}]
    records.write_text(json.dumps({"bundles": kept}))
'''


def configs(bundle):
    """{config file under .specify/extensions/: its template's text}, for each extension the bundle provides."""
    block = re.search(r"^  extensions:\n((?:  [- ] .*\n)+)", BUNDLES[bundle].read_text(), re.M)[1]
    found = {}
    for extension in re.findall(r"- id: (\S+)", block):
        for template in sorted((REPO / "extensions" / extension).glob("*-config.template.yml")):
            found[f"{extension}/{template.name.replace('.template.yml', '.yml')}"] = template.read_text()
    if bundle == "whetstone-planner":
        found.setdefault("whetstone-plan/whetstone-plan-config.yml", PLAN_TEMPLATE)
    return found


CONFIGS = {bundle: configs(bundle) for bundle in BUNDLES}


def adr_folders(text):
    """The items of the adr_folders block list."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("adr_folders:"))
    found = []
    for line in lines[start + 1:]:
        s = line.strip()
        if s.startswith("- "):
            found.append(s[2:].split(" #")[0].strip())
        elif s and not s.startswith("#"):
            break
    return found


def without_adr_folders(text):
    return re.sub(r"^adr_folders:.*\n(?:[ \t]*-.*\n)*", "", text, flags=re.M)


class Sandbox:
    """A temporary directory with the stand-ins on PATH and a bare repository, `origin`, holding docs/adr/."""

    def __init__(self, case):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        (self.dir / "home").mkdir()
        self.calls = self.dir / "specify.log"
        self.others = self.dir / "others.log"
        self.calls.write_text("")
        self.others.write_text("")
        (self.dir / "configs.json").write_text(json.dumps(CONFIGS))
        self.stand_in("specify", SPECIFY.replace("PYTHON", sys.executable).replace("CALLS", repr(str(self.calls)))
                      .replace("CONFIGS", repr(str(self.dir / "configs.json"))).replace("VERSION", repr(VERSION))
                      .replace("GATE", repr(str(GATE))).replace("NO_BUILDER", repr(str(self.dir / "no-builder"))))
        for name in ("uv", "claude", "gh"):
            self.stand_in(name, f'#!/bin/sh\nprintf "%s\\n" "{name} $*" >> "{self.others}"\nexit 1\n')
        self.env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "HOME": str(self.dir / "home"),
                    "XDG_STATE_HOME": str(self.dir / "state"), "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "PROTO_HOME"):
            self.env.pop(name, None)
        work = self.dir / "work"
        self.git("init", "-q", str(work))
        (work / "docs" / "adr").mkdir(parents=True)
        (work / "docs" / "adr" / "0001-record.md").write_text("# Record architecture decisions\n")
        (work / "README.md").write_text("# App\n")
        self.git("-C", str(work), "add", "-A")
        self.git("-C", str(work), "commit", "-q", "-m", "start")
        self.origin = self.dir / "origin.git"
        self.git("clone", "-q", "--bare", str(work), str(self.origin))

    def stand_in(self, name, script):
        path = self.bin / name
        path.write_text(script)
        path.chmod(0o755)

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@localhost", *args],
                              cwd=self.dir, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def install(self, cwd, *args):
        return subprocess.run(["sh", str(INSTALL), *args], cwd=cwd, env=self.env, capture_output=True, text=True,
                              check=False)

    def repository(self, name="app"):
        """A clone of origin, to install into as a repository of yours."""
        self.git("clone", "-q", str(self.origin), name)
        return self.dir / name

    def harness_by_hand(self, name="h"):
        """A git repository with a clone of origin at repo/, as a harness made without install.sh."""
        self.git("init", "-q", name)
        self.git("clone", "-q", str(self.origin), f"{name}/repo")
        return self.dir / name

    def specify_calls(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def commits(self, root):
        return self.git("-C", str(root), "log", "--format=%s").splitlines()


def settings(root):
    """Your own settings file in the project, which the install writes its rules to."""
    return json.loads((root / LOCAL).read_text())


def gate_copy(box):
    """Where the install copies the tool gate: outside every project, under a name its content gives."""
    name = f"gate-{hashlib.sha256(GATE.read_bytes()).hexdigest()[:16]}.py"
    return box.dir / "state" / "whetstone" / "gate" / "bin" / name


def gate_deny(box):
    """The deny rule on the gate's folder outside the project: its copy, its log and its session records."""
    return f"Edit(/{box.dir / 'state' / 'whetstone' / 'gate'}/**)"


def gate_entry(box, root):
    """The tool gate's hook in your sessions: the python3 install.sh ran, the gate's copy and the project, by their
    absolute paths."""
    command = shlex.join([shutil.which("python3", path=box.env["PATH"]), "-I", "-B", str(gate_copy(box)), "you",
                          "PreToolUse", os.path.realpath(root)])
    return {"matcher": "*", "hooks": [{"type": "command", "command": command, "timeout": 60, "onFailure": "block"}]}


def local_file(box, root, adr="Edit(./docs/adr/**)", **hooks):
    return {"permissions": {"ask": PLAN_ASK, "deny": [INTENT, *([adr] if adr else []), *LOCAL_DENY, gate_deny(box)]},
            "hooks": {**hooks, "PreToolUse": [*hooks.get("PreToolUse", []), gate_entry(box, root)]},
            "disableAllHooks": False, "plansDirectory": ".whetstone/plans"}


class Case(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)

    def assertInstalled(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.box.others.read_text(), "")

    def assertRefused(self, result, *names):
        """One line on stderr naming each of `names`, nothing run, nothing installed."""
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        lines = result.stderr.splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        self.assertTrue(lines[0].startswith("install.sh: "), lines[0])
        for name in names:
            self.assertIn(name, lines[0])
        self.assertEqual(self.box.specify_calls(), [])
        self.assertEqual(self.box.others.read_text(), "")


class PlanInAHarness(Case):
    def test_plan_harness_clones_ignores_repo_commits_and_sets_no_base_ref(self):
        result = self.box.install(self.box.dir, "--plan", "--harness", str(self.box.origin), "h")
        self.assertInstalled(result)
        h = self.box.dir / "h"
        self.assertTrue((h / "repo" / ".git").is_dir())
        self.assertEqual(self.box.git("-C", str(h / "repo"), "remote", "get-url", "origin"), str(self.box.origin))
        self.assertIn("repo/", (h / ".gitignore").read_text().splitlines())
        agents = (h / "AGENTS.md").read_text()
        self.assertIn("## Planning with Whetstone", agents)
        self.assertIn("/speckit-whetstone-plan-scope #<issue>", agents)
        self.assertIn("`/speckit-whetstone-build-story <feature> US1`", agents)
        self.assertNotIn("## Code review with Whetstone", agents)
        self.assertIn("/speckit-whetstone-build-story <feature> US1", result.stdout)
        self.assertIn("@AGENTS.md", (h / "CLAUDE.md").read_text().splitlines())
        self.assertEqual(self.box.commits(h), [f"Whetstone {VERSION} planning harness"])
        self.assertEqual(self.box.git("-C", str(h), "status", "--porcelain"), "")
        self.assertFalse((h / SETTINGS).exists())
        self.assertFalse((h / CORE_CONFIG).exists())
        self.assertNotIn("base_ref", result.stdout)
        self.assertEqual(adr_folders((h / PLAN_CONFIG).read_text()), ["docs/adr"])
        self.assertEqual(settings(h), local_file(self.box, h, "Edit(./repo/docs/adr/**)"))
        self.assertIn(".whetstone/", (h / ".gitignore").read_text().splitlines())
        self.assertNotIn(LOCAL, self.box.git("-C", str(h), "ls-files").splitlines())
        calls = self.box.specify_calls()
        self.assertIn(["bundle", "install", "whetstone-planner", "--version", VERSION], calls)
        self.assertFalse([c for c in calls if c[:2] == ["workflow", "step"]])

    def test_a_second_run_changes_nothing(self):
        self.assertInstalled(self.box.install(self.box.dir, "--plan", "--harness", str(self.box.origin), "h"))
        h = self.box.dir / "h"
        before = (h / LOCAL).read_bytes()
        again = self.box.install(self.box.dir, "--plan", "--harness", str(self.box.origin), "h")
        self.assertInstalled(again)
        self.assertIn(f"whetstone-planner {VERSION} is already installed here.", again.stdout)
        self.assertNotIn("added to", again.stdout)
        self.assertEqual((h / LOCAL).read_bytes(), before)
        for section in ("## Planning with Whetstone", "## Building a story with Whetstone"):
            self.assertEqual((h / "AGENTS.md").read_text().count(section), 1)
        self.assertEqual(len(self.box.commits(h)), 1)
        self.assertEqual(self.box.git("-C", str(h), "status", "--porcelain"), "")

    def test_an_upgrade_adds_the_builders_section_to_the_agents_file_and_keeps_the_rest(self):
        h = self.box.harness_by_hand()
        old = "# Mine\n\n## Planning with Whetstone\n\nUse `speckit-whetstone-plan-scope`.\n"
        (h / "AGENTS.md").write_text(old)
        self.assertInstalled(self.box.install(h, "--plan"))
        agents = (h / "AGENTS.md").read_text()
        self.assertTrue(agents.startswith(old + "\n## Building a story with Whetstone\n"), agents)
        self.assertEqual(agents.count("## Planning with Whetstone"), 1)

    def test_an_install_without_the_builder_names_none_until_a_later_one_brings_it(self):
        """This version's bundle from a catalog older than the builder: installed, then found already installed."""
        h, rule = self.box.harness_by_hand(), PLAN_ASK[4]
        (self.box.dir / "no-builder").touch()
        for said in ("", "is already installed here."):
            with self.subTest(said=said):
                result = self.box.install(h, "--plan")
                self.assertInstalled(result)
                self.assertIn(said, result.stdout)
                self.assertNotIn("build-story", result.stdout + (h / "AGENTS.md").read_text())
                self.assertEqual(settings(h)["permissions"]["ask"], [each for each in PLAN_ASK if each != rule])
        (self.box.dir / "no-builder").unlink()
        (h / ".specify/bundle-records.json").write_text(
            json.dumps({"bundles": [{"bundle_id": "whetstone-planner", "version": "0.1.0"}]}))
        result = self.box.install(h, "--plan")
        self.assertInstalled(result)
        self.assertIn("/speckit-whetstone-build-story", result.stdout)
        self.assertIn("## Building a story with Whetstone", (h / "AGENTS.md").read_text())
        self.assertIn(rule, settings(h)["permissions"]["ask"])

    def test_the_planner_bundle_installs_the_builder_and_the_review_does_not(self):
        for bundle, has in (("whetstone-planner", True), ("whetstone", False)):
            with self.subTest(bundle):
                self.assertEqual("- id: whetstone-build\n" in BUNDLES[bundle].read_text(), has)

    def test_plan_inside_an_existing_harness_installs_there_without_cloning(self):
        h = self.box.harness_by_hand()
        (h / "repo" / "untracked.txt").write_text("mine\n")
        git_dir = (h / "repo" / ".git").stat().st_ino
        result = self.box.install(h, "--plan")
        self.assertInstalled(result)
        self.assertNotIn("Cloning", result.stderr)
        self.assertEqual((h / "repo" / "untracked.txt").read_text(), "mine\n")
        self.assertEqual((h / "repo" / ".git").stat().st_ino, git_dir)
        self.assertIn("## Planning with Whetstone", (h / "AGENTS.md").read_text())
        self.assertIn("repo/", (h / ".gitignore").read_text().splitlines())
        self.assertEqual(self.box.commits(h), [f"Whetstone {VERSION} planning harness"])
        self.assertEqual(self.box.git("-C", str(h), "status", "--porcelain"), "")
        self.assertIn("Edit(./repo/docs/adr/**)", settings(h)["permissions"]["deny"])

    def test_an_install_commits_only_what_it_writes(self):
        h = self.box.harness_by_hand()
        (h / "specs" / "intent" / "1-x").mkdir(parents=True)
        (h / "specs" / "intent" / "1-x" / "spec.md").write_text("# Staged, not signed\n")
        self.box.git("-C", str(h), "add", "specs")
        (h / "notes.txt").write_text("mine\n")
        self.assertInstalled(self.box.install(h, "--plan"))
        self.assertEqual(self.box.commits(h), [f"Whetstone {VERSION} planning harness"])
        committed = self.box.git("-C", str(h), "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertFalse([p for p in committed if p.startswith("specs/") or p == "notes.txt"], committed)
        self.assertEqual(self.box.git("-C", str(h), "status", "--porcelain").splitlines(),
                         ["A  specs/intent/1-x/spec.md", "?? notes.txt"])

    def test_a_path_git_ignores_is_left_out_of_the_commit(self):
        h = self.box.harness_by_hand()
        (h / ".git" / "info" / "exclude").write_text("CLAUDE.md\n")
        self.assertInstalled(self.box.install(h, "--plan"))
        self.assertEqual(self.box.commits(h), [f"Whetstone {VERSION} planning harness"])
        committed = self.box.git("-C", str(h), "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertIn("AGENTS.md", committed)
        self.assertNotIn("CLAUDE.md", committed)

    def test_the_harness_commit_runs_no_hooks(self):
        h = self.box.harness_by_hand()
        markers = [self.box.dir / f"{hook}.ran" for hook in ("pre-commit", "post-commit")]
        for marker in markers:
            hook = h / ".git" / "hooks" / marker.stem
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
            hook.chmod(0o755)
        self.assertInstalled(self.box.install(h, "--plan"))
        self.assertEqual(self.box.commits(h), [f"Whetstone {VERSION} planning harness"])
        self.assertEqual([m.name for m in markers if m.exists()], [])

    def test_the_review_and_the_planner_share_a_harness(self):
        self.assertInstalled(self.box.install(self.box.dir, "--harness", str(self.box.origin), "h"))
        self.assertInstalled(self.box.install(self.box.dir, "--plan", "--harness", str(self.box.origin), "h"))
        h = self.box.dir / "h"
        agents = (h / "AGENTS.md").read_text()
        self.assertIn("## Code review with Whetstone", agents)
        self.assertIn("## Planning with Whetstone", agents)
        ask = settings(h)["permissions"]["ask"]
        self.assertEqual(sorted(ask), sorted(PLAN_ASK))
        self.assertEqual(ask[0], REVIEW_ASK[0])
        core = (h / CORE_CONFIG).read_text().splitlines()
        self.assertIn("spec_source: harness", core)
        self.assertEqual(len([line for line in core if line.startswith("base_ref:")]), 1)
        self.assertEqual(self.box.commits(h), [f"Whetstone {VERSION} planning harness", f"Whetstone {VERSION} harness"])
        self.assertEqual(self.box.git("-C", str(h), "status", "--porcelain"), "")


class NoValidHarness(Case):
    """A repo entry at the root makes the project a harness, for both bundles; one that is no local clone stops the
    install before anything runs."""

    def make(self, root, kind):
        repo = root / "repo"
        if kind == "a plain folder":
            repo.mkdir()
            (repo / "notes.md").write_text("notes\n")
        elif kind == "a file":
            repo.write_text("notes\n")
        elif kind == "a link to a clone":
            self.box.git("clone", "-q", str(self.box.origin), "elsewhere")
            repo.symlink_to(self.box.dir / "elsewhere")
        elif kind == "a worktree":
            self.box.git("clone", "-q", str(self.box.origin), "elsewhere")
            self.box.git("-C", str(self.box.dir / "elsewhere"), "worktree", "add", "-q", "--detach", str(repo))
        elif kind == "a clone whose .git is a link":
            self.box.git("clone", "-q", str(self.box.origin), str(repo))
            (repo / ".git").rename(self.box.dir / "moved.git")
            (repo / ".git").symlink_to(self.box.dir / "moved.git")
        elif kind == "an empty .git":
            (repo / ".git").mkdir(parents=True)
        elif kind == "a .git that shares another clone's":
            # A worktree's own git directory, copied in, with its link to the clone it belongs to made absolute.
            self.box.git("clone", "-q", str(self.box.origin), "elsewhere")
            self.box.git("-C", str(self.box.dir / "elsewhere"), "worktree", "add", "-q", "--detach", "../wt")
            shutil.copytree(self.box.dir / "elsewhere" / ".git" / "worktrees" / "wt", repo / ".git")
            (repo / ".git" / "commondir").write_text(f"{self.box.dir / 'elsewhere' / '.git'}\n")
        else:
            raise AssertionError(kind)

    KINDS = ("a plain folder", "a file", "a link to a clone", "a worktree", "a clone whose .git is a link",
             "an empty .git", "a .git that shares another clone's")

    def test_plan_in_a_repository_with_a_repo_entry_that_is_no_clone_stops(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.box = Sandbox(self)
                app = self.box.repository()
                self.make(app, kind)
                result = self.box.install(app, "--plan")
                self.assertRefused(result, "repo", "git clone <repository> repo", "--harness <repository>")
                if kind == "a .git that shares another clone's":
                    self.assertIn("repo/ shares its git directory with", result.stderr)
                self.assertFalse((app / ".specify").exists())
                self.assertFalse((app / ".claude").exists())

    def test_the_review_stops_the_same_way(self):
        app = self.box.repository()
        self.make(app, "a plain folder")
        self.assertRefused(self.box.install(app), "repo/.git is not a directory", "git clone <repository> repo")

    def test_a_harness_install_stops_on_a_linked_repo(self):
        for args in (("--plan",), ()):
            with self.subTest(args=args):
                self.box = Sandbox(self)
                self.box.git("init", "-q", "h")
                self.make(self.box.dir / "h", "a link to a clone")
                result = self.box.install(self.box.dir, *args, "--harness", str(self.box.origin), "h")
                self.assertRefused(result, "repo/ is a symbolic link")
                self.assertTrue((self.box.dir / "h" / "repo").is_symlink())

    def test_the_review_does_not_install_into_a_harness_without_harness(self):
        h = self.box.harness_by_hand()
        self.assertRefused(self.box.install(h), "--harness <repository> .")


class Settings(Case):
    """Ask and deny rules go into your own .claude/settings.local.json at the install root, which git ignores. The
    shared .claude/settings.json is written only to take out the rules an earlier install put there."""

    def test_moves_the_rules_out_of_the_shared_file_keeping_its_other_keys_and_entries(self):
        app = self.box.repository()
        (app / ".claude").mkdir()
        (app / SETTINGS).write_text(json.dumps({
            "model": "opus", "env": {"A": "1"},
            "permissions": {"allow": ["Bash(ls *)"], "ask": ["Bash(mine *)", "Bash(specify workflow resume *)"],
                            "deny": [INTENT], "defaultMode": "default"}}))
        result = self.box.install(app, "--plan")
        self.assertInstalled(result)
        self.assertEqual(json.loads((app / SETTINGS).read_text()), {
            "model": "opus", "env": {"A": "1"},
            "permissions": {"allow": ["Bash(ls *)"], "ask": ["Bash(mine *)"], "deny": [], "defaultMode": "default"}})
        self.assertEqual(settings(app), local_file(self.box, app))
        for kind, rule in (("ask", "Bash(specify workflow resume *)"), ("deny", INTENT)):
            self.assertIn(f"took out of permissions.{kind} in {SETTINGS}, into {LOCAL}: {rule}", result.stdout)
        self.assertIn(".claude/ (its skills)", result.stdout)

    def test_writes_no_shared_file(self):
        app = self.box.repository()
        for args in (("--plan",), ()):
            with self.subTest(args=args):
                self.assertInstalled(self.box.install(app, *args))
                self.assertFalse((app / SETTINGS).exists())

    def test_a_second_install_adds_nothing(self):
        app = self.box.repository()
        for args in (("--plan",), ()):
            with self.subTest(args=args):
                self.assertInstalled(self.box.install(app, *args))
                before = (app / LOCAL).read_bytes()
                again = self.box.install(app, *args)
                self.assertInstalled(again)
                self.assertFalse([line for line in again.stdout.splitlines()
                                  if line.startswith(("added ", "took ", "set "))], again.stdout)
                self.assertEqual((app / LOCAL).read_bytes(), before)

    def test_a_review_install_adds_only_the_resume_rule(self):
        app = self.box.repository()
        result = self.box.install(app)
        self.assertInstalled(result)
        self.assertEqual(settings(app), {"permissions": {"ask": REVIEW_ASK}})
        self.assertIn(f"added to permissions.ask in {LOCAL}: {REVIEW_ASK[0]}", result.stdout)
        self.assertIn(LOCAL, (app / ".gitignore").read_text().splitlines())
        self.assertNotIn(".whetstone/", (app / ".gitignore").read_text().splitlines())
        self.assertFalse(gate_copy(self.box).exists())

    def test_your_sessions_get_the_gate_in_your_local_file_which_git_ignores(self):
        """One gate hook, by absolute paths; an older one is replaced, hooks are switched on, plans are kept in the
        project, and the Edit and Write tools are kept off Whetstone's own files and Claude Code's settings."""
        app = self.box.repository()
        (app / ".claude").mkdir()
        own = {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-hook"}]}
        (app / LOCAL).write_text(json.dumps({"model": "opus", "disableAllHooks": True, "hooks": {
            "PreToolUse": [own, *OLD_HOOKS["PreToolUse"]], "UserPromptSubmit": OLD_HOOKS["UserPromptSubmit"]}}))
        result = self.box.install(app, "--plan")
        self.assertInstalled(result)
        self.assertEqual(json.loads((app / LOCAL).read_text()),
                         {"model": "opus", **local_file(self.box, app, PreToolUse=[own])})
        for line in (f"took an older tool gate hook out of hooks.PreToolUse in {LOCAL}",
                     f"took an older tool gate hook out of hooks.UserPromptSubmit in {LOCAL}",
                     f"added the tool gate's hook to {LOCAL}", f"set disableAllHooks to false in {LOCAL}",
                     f'set plansDirectory to ".whetstone/plans" in {LOCAL}'):
            self.assertIn(line, result.stdout)
        for line in (LOCAL, ".whetstone/"):
            self.assertIn(line, (app / ".gitignore").read_text().splitlines())
        self.assertEqual(gate_copy(self.box).read_bytes(), GATE.read_bytes())

    def test_the_hook_runs_the_gates_copy_on_the_rules_in_your_local_file(self):
        """The copy outside the project judges a call made in it, with the rules the install wrote beside the hook."""
        app = self.box.repository()
        self.assertInstalled(self.box.install(app, "--plan"))
        [hook] = settings(app)["hooks"]["PreToolUse"][-1]["hooks"]
        event = json.dumps({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                            "tool_input": {"command": "git status"}, "cwd": str(app)})

        def why():
            done = subprocess.run(hook["command"], shell=True, input=event, capture_output=True, text=True,
                                  cwd=self.box.dir, env={**self.box.env, "TYPESAFE_API_KEY": ""})
            return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("TYPESAFE_API_KEY is not set", why())  # the rules were read: the gate went on to ask
        local = settings(app)
        del local["permissions"]["ask"]
        (app / LOCAL).write_text(json.dumps(local))
        self.assertIn("holds no ask rules", why())

    def test_a_local_file_that_cannot_be_written_leaves_the_rules_in_the_shared_one(self):
        """Your file is saved first: if that fails, the rules an earlier install put in the shared file stay there."""
        app = self.box.repository()
        (app / ".claude").mkdir()
        (app / SETTINGS).write_text(json.dumps({"permissions": {"deny": [INTENT]}}))
        (app / (LOCAL + ".whetstone-new")).mkdir()  # the local file's temporary name: its save fails
        result = self.box.install(app, "--plan")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(INTENT, json.loads((app / SETTINGS).read_text())["permissions"]["deny"])

    def test_the_deny_rule_and_the_copy_are_in_the_folder_the_gate_writes(self):
        """The install takes the folder from the gate itself; here with XDG_STATE_HOME unset, so ~/.local/state."""
        app = self.box.repository()
        del self.box.env["XDG_STATE_HOME"]
        self.assertInstalled(self.box.install(app, "--plan"))
        [rule] = [r for r in settings(app)["permissions"]["deny"] if r.startswith("Edit(//")]
        folder = Path(rule[len("Edit(/"):-len("/**)")])
        self.assertEqual(folder, self.box.dir / "home" / ".local" / "state" / "whetstone" / "gate")
        [hook] = settings(app)["hooks"]["PreToolUse"][-1]["hooks"]
        self.assertEqual(Path(shlex.split(hook["command"])[3]).parent, folder / "bin")
        event = json.dumps({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                            "tool_input": {"command": "git status"}, "cwd": str(app)})
        subprocess.run(hook["command"], shell=True, input=event, capture_output=True, text=True, cwd=self.box.dir,
                       env={**self.box.env, "TYPESAFE_API_KEY": ""}, check=True)
        self.assertTrue((folder / "log.jsonl").is_file())

    def test_running_the_install_again_writes_the_gates_copy_again(self):
        """The copy's name comes from its content, so a copy changed since keeps its name: the install rewrites it."""
        app = self.box.repository()
        self.assertInstalled(self.box.install(app, "--plan"))
        gate_copy(self.box).write_text("changed since")
        self.assertInstalled(self.box.install(app, "--plan"))
        self.assertEqual(gate_copy(self.box).read_bytes(), GATE.read_bytes())

    def test_a_gate_hook_edited_by_hand_is_replaced(self):
        app = self.box.repository()
        self.assertInstalled(self.box.install(app, "--plan"))
        local = json.loads((app / LOCAL).read_text())
        local["hooks"]["PreToolUse"][-1]["hooks"][0]["timeout"] = 1
        (app / LOCAL).write_text(json.dumps(local))
        self.assertInstalled(self.box.install(app, "--plan"))
        self.assertEqual(json.loads((app / LOCAL).read_text()), local_file(self.box, app))

    def test_refuses_a_local_file_it_cannot_add_the_gate_to_and_leaves_it_as_it_is(self):
        app = self.box.repository()
        (app / ".claude").mkdir()
        for text in ("[]", '{"hooks": []}', '{"hooks": {"PreToolUse": {}}}', '{"hooks": {"PreToolUse": [1]}}',
                     '{"permissions": {"deny": "x"}}'):
            with self.subTest(text=text):
                (app / LOCAL).write_text(text)
                for args in (("--plan",), ()):
                    self.assertRefused(self.box.install(app, *args), LOCAL, "fix it and run this again")
                    self.assertEqual((app / LOCAL).read_text(), text)
                    self.assertFalse((app / ".specify").exists())

    def test_refuses_a_file_it_cannot_merge_into_and_leaves_it_as_it_is(self):
        app = self.box.repository()
        (app / ".claude").mkdir()
        for args in (("--plan",), ()):
            for text in ("[]", '"rules"', '{"permissions": ', '{"permissions": []}', '{"permissions": {"ask": "x"}}',
                         '{"permissions": {"deny": [1]}}', '{"permissions": {"ask": {"x": 1}}}'):
                with self.subTest(args=args, text=text):
                    (app / SETTINGS).write_text(text)
                    self.assertRefused(self.box.install(app, *args), SETTINGS, "fix it and run this again")
                    self.assertEqual((app / SETTINGS).read_text(), text)
                    self.assertFalse((app / ".specify").exists())

    def test_refuses_a_settings_file_that_is_a_link(self):
        app = self.box.repository()
        (app / ".claude").mkdir()
        target = self.box.dir / "settings.json"
        target.write_text("{}")
        (app / SETTINGS).symlink_to(target)
        self.assertRefused(self.box.install(app, "--plan"), SETTINGS, "symbolic link")
        self.assertEqual(target.read_text(), "{}")


class AdrFolders(Case):
    """--adr-folder sets the planner's ADR folders; the config keeps its own without it."""

    def test_a_new_install_keeps_the_templates_folders(self):
        app = self.box.repository()
        result = self.box.install(app, "--plan")
        self.assertInstalled(result)
        template = CONFIGS["whetstone-planner"]["whetstone-plan/whetstone-plan-config.yml"]
        self.assertEqual((app / PLAN_CONFIG).read_text(), template)
        self.assertEqual(adr_folders(template), ["docs/adr"])
        self.assertIn("ADR folders: docs/adr", result.stdout)
        self.assertNotIn("note: there is no", result.stdout)

    def test_given_folders_replace_the_list_and_keep_every_other_line(self):
        app = self.box.repository()
        result = self.box.install(app, "--plan", "--adr-folder", "docs/decisions", "--adr-folder", "./arch/adr/",
                                  "--adr-folder", "docs/decisions")
        self.assertInstalled(result)
        text = (app / PLAN_CONFIG).read_text()
        self.assertEqual(adr_folders(text), ["docs/decisions", "arch/adr"])
        template = CONFIGS["whetstone-planner"]["whetstone-plan/whetstone-plan-config.yml"]
        self.assertEqual(without_adr_folders(text), without_adr_folders(template))
        self.assertEqual(settings(app)["permissions"]["deny"],
                         [INTENT, "Edit(./docs/decisions/**)", "Edit(./arch/adr/**)", *LOCAL_DENY,
                          gate_deny(self.box)])
        self.assertIn("note: there is no docs/decisions in the repository yet", result.stdout)

    def test_an_upgrade_keeps_the_configured_folders_and_the_option_still_sets_them(self):
        app = self.box.repository()
        self.assertInstalled(self.box.install(app, "--plan", "--adr-folder", "arch/adr"))
        records = app / ".specify" / "bundle-records.json"
        records.write_text(records.read_text().replace(VERSION, "0.8.0"))
        upgrade = self.box.install(app, "--plan")
        self.assertInstalled(upgrade)
        self.assertIn(f"Upgrading whetstone-planner 0.8.0 to {VERSION}.", upgrade.stdout)
        self.assertIn(["bundle", "update", "whetstone-planner"], self.box.specify_calls())
        self.assertEqual(adr_folders((app / PLAN_CONFIG).read_text()), ["arch/adr"])
        self.assertInstalled(self.box.install(app, "--plan", "--adr-folder", "docs/adr"))
        self.assertEqual(adr_folders((app / PLAN_CONFIG).read_text()), ["docs/adr"])
        # Folder rules are only ever added: the one for a folder no longer listed stays until you remove it.
        self.assertEqual(settings(app)["permissions"]["deny"],
                         [INTENT, "Edit(./arch/adr/**)", *LOCAL_DENY, gate_deny(self.box), "Edit(./docs/adr/**)"])

    def test_an_empty_list_gives_no_adr_rules(self):
        app = self.box.repository()
        self.assertInstalled(self.box.install(app, "--plan"))
        config = app / PLAN_CONFIG
        config.write_text(re.sub(r"^adr_folders:.*\n(?:[ \t]*-.*\n)*", "adr_folders: []\n", config.read_text(),
                                 flags=re.M))
        (app / LOCAL).unlink()
        result = self.box.install(app, "--plan")
        self.assertInstalled(result)
        self.assertIn("ADR folders: none", result.stdout)
        self.assertEqual(settings(app)["permissions"]["deny"], [INTENT, *LOCAL_DENY, gate_deny(self.box)])

    def test_a_config_without_the_list_gets_it_from_the_option_and_stops_without_it(self):
        app = self.box.repository()
        self.assertInstalled(self.box.install(app, "--plan"))
        config = app / PLAN_CONFIG
        config.write_text("# Kept.\nother: 1")
        result = self.box.install(app, "--plan")
        self.assertEqual(result.returncode, 1)
        self.assertIn("has no adr_folders: add it, or run this again with --adr-folder <folder>", result.stderr)
        self.assertInstalled(self.box.install(app, "--plan", "--adr-folder", "adr"))
        self.assertEqual(config.read_text(), "# Kept.\nother: 1\nadr_folders:\n  - adr\n")

    def test_refuses_a_list_it_cannot_read(self):
        app = self.box.repository()
        self.assertInstalled(self.box.install(app, "--plan"))
        config = app / PLAN_CONFIG
        template = config.read_text()
        for listed, says in (("adr_folders: [docs/adr]\n", "must be a block list"),
                             ('adr_folders:\n  - "docs/adr"\n', "lists '\"docs/adr\"'"),
                             ("adr_folders:\n  - ../adr\n", "lists '../adr'"),
                             ("adr_folders:\n  - a\nadr_folders:\n  - b\n", "more than once")):
            with self.subTest(listed=listed):
                config.write_text(re.sub(r"^adr_folders:.*\n(?:[ \t]*-.*\n)*", listed, template, flags=re.M))
                result = self.box.install(app, "--plan")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                self.assertIn(says, result.stderr)

    def test_refuses_a_folder_that_is_not_plainly_inside_the_repository(self):
        app = self.box.repository()
        for folder in ("/abs", "../up", "docs/../..", "", ".", "./", "a b", "docs/*", "-x", "docs/-x", "docs//adr",
                       "décisions", "adr]"):
            with self.subTest(folder=folder):
                self.assertRefused(self.box.install(app, "--plan", "--adr-folder", folder), "--adr-folder")
                self.assertFalse((app / ".specify").exists())
        self.assertRefused(self.box.install(app, "--plan", "--adr-folder"), "--adr-folder needs a folder")

    def test_adr_folder_is_the_planners_option(self):
        app = self.box.repository()
        self.assertRefused(self.box.install(app, "--adr-folder", "docs/adr"), "--adr-folder", "--plan")


class ReviewConfig(Case):
    """Where the review reads the approved spec: spec_source, and spec_ref in a harness."""

    def core(self, root):
        return (root / CORE_CONFIG).read_text().splitlines()

    def test_in_a_repository_specs_come_from_the_repository(self):
        app = self.box.repository()
        self.assertInstalled(self.box.install(app))
        origin_head = self.box.git("-C", str(app), "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        core = self.core(app)
        self.assertIn(f"base_ref: '{origin_head}'", core)
        self.assertIn("spec_source: repo", core)
        self.assertFalse([line for line in core if line.startswith("spec_ref:")])

    def test_in_a_harness_specs_come_from_the_harness_at_its_branch(self):
        self.assertInstalled(self.box.install(self.box.dir, "--harness", str(self.box.origin), "h"))
        h = self.box.dir / "h"
        branch = self.box.git("-C", str(h), "symbolic-ref", "--short", "HEAD")
        core = self.core(h)
        self.assertIn("spec_source: harness", core)
        self.assertIn(f"spec_ref: '{branch}'", core)
        self.assertEqual(self.box.git("-C", str(h), "status", "--porcelain"), "")
        self.assertEqual(settings(h), {"permissions": {"ask": REVIEW_ASK}})
        self.assertIn("speckit-whetstone-core-review", (h / "AGENTS.md").read_text())

    def test_a_branch_named_like_a_number_or_a_boolean_is_written_as_a_string(self):
        for n, branch in enumerate(("2024", "on", "it's")):
            with self.subTest(branch):
                h = self.box.dir / f"h-{n}"
                self.assertInstalled(self.box.install(self.box.dir, "--harness", str(self.box.origin), h.name))
                self.box.git("-C", str(h), "checkout", "-q", "-b", branch)
                config = h / CORE_CONFIG
                config.write_text(re.sub(r"^spec_ref:.*\n", "", config.read_text(), flags=re.M))
                self.assertInstalled(self.box.install(self.box.dir, "--harness", str(self.box.origin), h.name))
                quoted = branch.replace("'", "''")
                self.assertIn(f"spec_ref: '{quoted}'", self.core(h))
                # base_ref, read back from its quotes and written again, keeps one pair of them.
                self.assertEqual(len([l for l in self.core(h) if re.fullmatch(r"base_ref: '[^']+'", l)]), 1)

    def test_a_reinstall_leaves_the_config_as_it_is_written(self):
        app = self.box.repository()
        self.assertInstalled(self.box.install(app))
        config = app / CORE_CONFIG
        text = re.sub(r"^base_ref:.*$", 'base_ref: "origin/main"  # trunk', config.read_text(), flags=re.M)
        config.write_text(text)
        self.assertInstalled(self.box.install(app))
        self.assertEqual(config.read_text(), text)
        self.assertInstalled(self.box.install(app, "--base-ref", "origin/dev"))
        self.assertEqual(config.read_text(), text.replace('base_ref: "origin/main"  # trunk', "base_ref: 'origin/dev'"))

    def test_settings_already_there_are_kept(self):
        self.assertInstalled(self.box.install(self.box.dir, "--harness", str(self.box.origin), "h"))
        h = self.box.dir / "h"
        config = h / CORE_CONFIG
        text = re.sub(r"^spec_ref:.*$", "spec_ref: approved", config.read_text(), flags=re.M)
        config.write_text(text.replace("spec_source: harness", "spec_source: repo"))
        self.assertInstalled(self.box.install(self.box.dir, "--harness", str(self.box.origin), "h"))
        core = self.core(h)
        self.assertEqual([line for line in core if line.startswith("spec_")], ["spec_source: repo", "spec_ref: approved"])


class Options(Case):
    def test_help_gives_every_form_and_option(self):
        result = self.box.install(self.box.dir, "--help")
        self.assertEqual(result.returncode, 0)
        for text in ("sh install.sh --plan --harness <repository> [dir]", "--adr-folder P", "--base-ref R",
                     "--version V", "--catalog URL", "--no-defaults"):
            self.assertIn(text, result.stdout)
        self.assertEqual(self.box.specify_calls(), [])

    def test_base_ref_is_the_reviews_option(self):
        app = self.box.repository()
        self.assertRefused(self.box.install(app, "--plan", "--base-ref", "origin/main"), "--base-ref")


if __name__ == "__main__":
    unittest.main()

"""build.py against a throwaway project, a repository or a harness, with the planner and the builder installed in it as
the bundle installs them, and a signed and designed feature committed.

No test runs the real agent or reaches the network. The stand-in `claude` keeps its arguments and its environment, runs
the gate's hook at its prompt as Claude Code does, then does what the test wrote for that agent: Python run in the
clone, which sets what the agent answers. Builds live under an XDG_STATE_HOME of the test's own.
"""
import contextlib
import fcntl
import io
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from paths import BUILD_EXTENSION, EXTENSION, PY, REPO
from test_build_story import ADR, FEATURE, GIT_ENV, Project, git

import build
import drive

SCRIPT = ".specify/extensions/whetstone-build/scripts/build.py"
BRANCH = "7-us1-a-refund-marks-its-order"
PLACE = "7-us1"
TITLE = "A refund marks its order unpaid"
PERSON = ("Ada L", "ada@example.test")

CLAUDE = '''#!{python}
import json, os, subprocess, sys, time, uuid
from pathlib import Path
args = sys.argv[1:]
agent = args[1].splitlines()[0].removeprefix("Whetstone agent: ")
with open({calls!r}, "a") as log:
    log.write(json.dumps({{"agent": agent, "args": args, "cwd": os.getcwd(), "env": dict(os.environ),
                           "stdin": sys.stdin.read()}}) + "\\n")
session = uuid.uuid4().hex
def hook(event, **fields):
    command = json.loads(args[args.index("--settings") + 1])["hooks"][event][0]["hooks"][0]["command"]
    return subprocess.run(command, shell=True, check=True, text=True, capture_output=True,
                          env={{**os.environ, "CLAUDE_PROJECT_DIR": os.getcwd()}},
                          input=json.dumps({{"hook_event_name": event, "session_id": session, "cwd": os.getcwd(),
                                             **fields}})).stdout
def write(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text)
acts = Path({acts!r})
if not (acts / "no-hooks").exists():
    hook("UserPromptSubmit", prompt=args[1])
said, code, envelope = "", 0, {{}}
exec((acts / agent).read_text())
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "session_id": session, "result": said,
                   **envelope}}))
sys.exit(code)
'''
DONE = 'said = "Outcome: done\\n\\nT001 and T002, tests pass."\n'
WORK = 'write("src/refund.py", "def refund(): pass\\n"); write("tests/test_refund.py", "ok = 1\\n")\n' + DONE
BLOCKED = 'said = "Outcome: blocked\\n\\nWhich store keeps it?"\n'


def ruling(verdict, why="src/refund.py:1 marks it."):
    return f"said = json.dumps({{'verdict': {verdict!r}, 'why': {why!r}}})\n"


def agent_git(*args):
    """An agent's own git command in the clone."""
    return f"subprocess.run(['git', *{args!r}], check=True, capture_output=True)\n"


class Case(Project):
    def setUp(self):
        super().setUp()
        self.tmp = self.root.parent
        self.code = self.root / "repo" if self.harness else self.root
        installed = self.root / ".specify" / "extensions"
        for extension in (EXTENSION, BUILD_EXTENSION):
            shutil.copytree(extension, installed / extension.name, ignore=shutil.ignore_patterns("__pycache__"))
        self.commit()
        self.publish()
        self.acts, self.calls_log, self.bin = self.tmp / "acts", self.tmp / "calls", self.tmp / "bin"
        self.acts.mkdir()
        self.write(self.bin / "claude", CLAUDE.format(python=sys.executable, calls=str(self.calls_log),
                                                      acts=str(self.acts)))
        (self.bin / "claude").chmod(0o755)
        self.write(self.tmp / "gitconfig", f"[user]\n\tname = {PERSON[0]}\n\temail = {PERSON[1]}\n")
        self.env = {**{k: v for k, v in GIT_ENV.items() if k != "GIT_CONFIG_NOSYSTEM"},
                    "GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig"), "HOME": str(self.tmp / "home"),
                    "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "TYPESAFE_API_KEY": "test-key",
                    "XDG_STATE_HOME": str(self.tmp / "state")}
        self.act(builder=WORK, root_cause=ruling("AT_CAUSE"))

    def publish(self):
        """The code repository's HEAD is what `origin` has, as last fetched."""
        git(self.code, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.code, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def act(self, builder=None, root_cause=None):
        for name, text in (("builder", builder), ("root-cause", root_cause)):
            if text is not None:
                (self.acts / name).write_text(text)

    def build(self, action, *args, feature=FEATURE, name="US1"):
        return subprocess.run([*PY, SCRIPT, action, feature, name, *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True, input="the caller's input\n")

    def go(self, action="start", *args, status="built", step=None):
        """A build command that reports; the report, once its status is as expected."""
        done = self.build(action, *args)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        report = json.loads(done.stdout)
        self.assertEqual((report["status"], report.get("step")), (status, step), report)
        for line in report.get("stderr", []):
            self.assertIn("Next step:", line)
        self.folder, self.clone = Path(report["folder"]), Path(report["clone"])
        return report

    def stops(self, code, action, *args, said=(), **how):
        done = self.build(action, *args, **how)
        self.assertEqual((done.returncode, done.stdout), (code, ""), done.stderr)
        for line in done.stderr.splitlines():
            self.assertIn("Next step:", line)
        for phrase in said:
            self.assertIn(phrase, done.stderr)
        return done.stderr

    def calls(self, agent=None):
        rows = [json.loads(line) for line in self.calls_log.read_text().splitlines()] if self.calls_log.exists() else []
        return [row for row in rows if agent in (None, row["agent"])]

    def builds(self):
        """What is in this project's folder of builds."""
        return sorted(p.name for p in (self.tmp / "state/whetstone/build").glob("*/*"))

    def again(self):
        """Takes the story's folder away, as its next step says."""
        shutil.rmtree(self.folder)

    @contextlib.contextmanager
    def in_process(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            yield

    def wait(self, done):
        end = time.monotonic() + 30
        while not done():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)

    @contextlib.contextmanager
    def held(self):
        """Another process holds the story's lock, as a run does."""
        with open(self.folder / "lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def record(self, **changes):
        """build.json with some of its fields changed; None takes one away."""
        path = self.folder / "build.json"
        record = {**json.loads(path.read_text()), **changes}
        path.write_text(json.dumps({k: v for k, v in record.items() if v is not None}))

    def bring(self, report):
        return subprocess.run(report["bring"], shell=True, cwd=self.root, env=self.env, capture_output=True, text=True)

    def untouched(self):
        """Nothing was committed on the story's branch."""
        self.assertEqual(git(self.clone, "rev-parse", "HEAD"), git(self.code, "rev-parse", "origin/HEAD"))


def everything(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file() and not p.is_symlink()}


def behind_a_filter(case, away, kind, to=None, branch="main"):
    """Makes the code repository a `git clone --filter` of `away`, by a remote only the person's git config has; or the
    harness at `to`, with no file of `specs/` checked out."""
    for key in ("allowFilter", "allowAnySHA1InWant"):
        git(away, "config", f"uploadpack.{key}", "true")
    with open(case.tmp / "gitconfig", "a") as config:
        config.write(f'[url "file://{case.tmp}/"]\n\tinsteadOf = theirs:\n')
    def run(*args):
        subprocess.run(["git", *args], check=True, env=case.env, capture_output=True)
    run("clone", "-q", f"--filter={kind}", "-b", branch, *(["--no-checkout"] if to else []), f"theirs:{away.name}",
        str(to or case.code))
    if to:
        run("-C", str(to), "sparse-checkout", "set", "--no-cone", "/*", "!/specs/")
        run("-C", str(to), "checkout", "-q")


class ToBuilt(Case):
    def test_a_story_is_built_in_a_clone_of_its_own_and_fetched_with_the_command_it_gives(self):
        self.write(self.code / "src/open.py", "the person's own work\n")
        before = everything(self.root)
        report = self.go()
        self.assertEqual(everything(self.root), before)
        base = git(self.code, "rev-parse", "HEAD")
        self.assertEqual({k: report[k] for k in ("feature", "story", "branch", "base", "base_ref", "spec_ref",
                                                 "root_cause")}, {
            "feature": FEATURE, "story": "US1", "branch": BRANCH, "base": base,
            "base_ref": "refs/remotes/origin/main",
            "spec_ref": "refs/heads/main" if self.harness else "refs/remotes/origin/main",
            "root_cause": {"verdict": "AT_CAUSE", "why": "src/refund.py:1 marks it."}})
        self.assertEqual(report["tasks"], ["- [ ] T001 [US1] Add the refund hook in src/refund.py",
                                           "- [x] T002 [P] [US1] Test it in tests/test_refund.py"])
        self.assertTrue(Path(report["answer"]).read_text().startswith("Outcome: done"))
        self.assertFalse({"stderr", "denied_calls", "gate_log"} & report.keys())

        self.assertEqual(git(self.clone, "log", "-1", "--format=%H%n%P%n%an <%ae>%n%cn <%ce>%n%B").splitlines(), [
            report["commit"], base, *["{} <{}>".format(*PERSON)] * 2, TITLE, "",
            f"Builds US1 of {FEATURE}: T001, T002."])
        self.assertEqual(git(self.clone, "diff", "--name-only", base, BRANCH).split(),
                         ["src/refund.py", "tests/test_refund.py"])
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")

        subprocess.run(report["bring"], shell=True, check=True, cwd=self.root, env=self.env, capture_output=True)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), report["commit"])
        self.assertEqual(json.loads(self.build("status").stdout), report)
        self.stops(1, "resume", said=["is built", report["bring"]])
        self.stops(1, "accept", said=["is built", report["bring"]])
        self.stops(1, "start", said=["already, `built`", report["bring"], "delete that folder"])

    def test_what_is_brought_over_is_the_commit_that_was_checked_wherever_the_branch_is_by_then(self):
        report = self.go()
        git(self.clone, "commit", "-q", "--allow-empty", "-m", "by a process that was left")
        self.assertNotEqual(git(self.clone, "rev-parse", BRANCH), report["commit"])
        self.assertEqual(self.bring(report).returncode, 0)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), report["commit"])

    def test_what_is_written_after_the_check_is_not_committed(self):
        unfiltered = build.workspace.unfiltered

        def late(clone, tree):
            for path in ("late.py", "src/refund.py"):
                (clone / path).write_text("by a process that was left\n")
            return unfiltered(clone, tree)
        with self.in_process(), mock.patch.object(build.workspace, "unfiltered", side_effect=late):
            report = build.start(FEATURE, "US1", None)
        self.assertEqual((report["status"], report.get("stderr")), ("built", None))
        self.assertEqual(git(Path(report["folder"]) / "trusted.git", "show", f"{report['commit']}:src/refund.py"),
                         "def refund(): pass")
        self.assertEqual(git(Path(report["folder"]) / "trusted.git", "show", "--name-only", "--format=",
                             report["commit"]).split(), ["src/refund.py", "tests/test_refund.py"])

    def test_the_command_it_gives_works_from_a_folder_with_a_space_in_its_name(self):
        self.env["XDG_STATE_HOME"] = str(self.tmp / "my state")
        report = self.go()
        self.assertEqual(self.bring(report).returncode, 0)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), report["commit"])

    def test_a_partial_clone_is_built_from_and_takes_the_branch(self):
        # As `git clone --filter=blob:none` makes one; here nothing of the base is in it but its commit and folders.
        away = self.tmp / "upstream"
        self.code.rename(away)
        for key in ("allowFilter", "allowAnySHA1InWant"):
            git(away, "config", f"uploadpack.{key}", "true")
        git(self.tmp, "clone", "-q", "--filter=blob:none", f"file://{away}", str(self.code))
        if self.harness:
            self.write(away / "src/later.py", "x\n")
            self.commit(away)
            git(self.code, "fetch", "-q", "origin")
        report = self.go()
        self.assertEqual(report["base"], git(away, "rev-parse", "HEAD"))
        self.assertEqual(self.bring(report).returncode, 0)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), report["commit"])

    def test_the_review_reads_the_issue_from_the_branch(self):
        branch = self.go()["branch"]
        ask = "import sys; sys.path.insert(0, sys.argv[1]); import spec; print(spec.branch_issue(sys.argv[2]))"
        core = REPO / "extensions/whetstone-core/scripts"
        said = subprocess.run([sys.executable, "-B", "-c", ask, str(core), branch], check=True, capture_output=True,
                              text=True).stdout
        self.assertEqual(said.strip(), "7")


class Brought(Case):
    """Whatever the code repository has become since the start, `bring` makes the branch at the checked commit, or fails
    and leaves the repository's branches as they were. It is never a success without the branch."""

    def setUp(self):
        super().setUp()
        git(self.code, "switch", "-q", "-c", "later")
        for n in range(2):  # so that the base comes after a commit that goes with it
            self.write(self.code / "src/later.py", f"{n}\n")
            self.commit(self.code)
        self.report = self.go("start", "--base", "later")
        git(self.code, "switch", "-q", "main")

    def forget(self, prune=False):
        """No branch, tag or log of the repository has the base any more."""
        git(self.code, "branch", "-D", "later")
        git(self.code, "update-ref", "refs/remotes/origin/main", "main")
        git(self.code, "reflog", "expire", "--expire=now", "--all")
        if prune:
            git(self.code, "gc", "-q", "--prune=now")

    def branches(self):
        return git(self.code, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")

    def brought(self):
        done = self.bring(self.report)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), self.report["commit"])
        git(self.code, "fsck", "--strict", "--connectivity-only")
        self.assertFalse((self.code / ".git/FETCH_HEAD").exists())

    def refused(self, why):
        before = self.branches()
        for _ in range(2):  # the first leaves the commit itself in the repository
            done = self.bring(self.report)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn(why, done.stderr)
            self.assertEqual(self.branches(), before)

    def test_it_makes_the_branch_and_can_be_run_again(self):
        self.brought()
        self.brought()

    def test_with_the_clones_own_git_directory_broken(self):
        shutil.rmtree(self.clone / ".git")
        self.brought()

    def test_with_no_ref_on_the_base(self):
        self.forget()
        self.brought()

    def test_with_the_base_held_by_a_tag_or_a_remote_branch_alone(self):
        for ref in ("refs/tags/v1", "refs/remotes/origin/later"):
            with self.subTest(ref):
                git(self.code, "update-ref", ref, self.report["base"])
                if "later" in git(self.code, "branch", "--format=%(refname:short)").split():
                    self.forget()
                self.brought()
                git(self.code, "branch", "-D", BRANCH)
                git(self.code, "update-ref", "-d", ref)

    def test_with_only_another_worktree_on_the_base(self):
        git(self.code, "worktree", "add", "-q", "--detach", str(self.tmp / "linked"), "later")
        self.forget()
        self.brought()

    def test_with_the_base_gone(self):
        git(self.tmp, "clone", "-q", "--bare", str(self.code), str(self.tmp / "keep"))
        self.forget(prune=True)
        self.refused("Could not read")
        git(self.code, "fetch", "-q", str(self.tmp / "keep"), "later:later")
        (self.code / ".git/FETCH_HEAD").unlink()
        self.brought()

    def test_with_a_branch_of_that_name_at_the_base(self):
        git(self.code, "branch", BRANCH, "later")
        self.brought()

    def test_with_a_branch_of_that_name_that_has_other_work(self):
        git(self.code, "switch", "-q", "-c", BRANCH, "later")
        git(self.code, "commit", "-q", "--allow-empty", "-m", "another build of the story")
        git(self.code, "switch", "-q", "main")
        self.refused("non-fast-forward")
        git(self.code, "branch", "-m", BRANCH, "older")
        self.brought()

    def test_with_the_branch_checked_out_here_or_in_another_worktree(self):
        git(self.code, "switch", "-q", "-c", BRANCH, "later")
        self.refused(f"checked out at '{self.code}'")
        git(self.code, "switch", "-q", "main")
        git(self.code, "worktree", "add", "-q", str(self.tmp / "linked"), BRANCH)
        self.refused(f"checked out at '{self.tmp / 'linked'}'")
        git(self.code, "worktree", "remove", str(self.tmp / "linked"))
        self.brought()

    def test_into_a_shallow_clone(self):
        self.code.rename(self.tmp / "full")
        git(self.tmp, "clone", "-q", "--depth=1", "-b", "later", f"file://{self.tmp / 'full'}", str(self.code))
        for extra in (".specify", "specs"):
            if not self.harness and not (self.code / extra).exists():
                shutil.copytree(self.tmp / "full" / extra, self.code / extra)
        os.chdir(self.root)
        self.brought()


class BroughtInAHarness(Brought):
    harness = True


class AnyClone(Case):
    """Every command does in a partial clone what it does in a full one: whatever it reads there is fetched first, from
    a remote only the person's own git reaches, and what it does not read is not asked for."""

    def life(self):
        """A story's whole life, with every command; what each said of it, without what differs between two builds."""
        said = []

        def does(action, *args, **how):
            report = self.go(action, *args, **how)
            said.append({key: report.get(key) for key in ("status", "step", "base", "tasks", "root_cause")})
            return report
        self.act(builder=BLOCKED)
        does("start", status="blocked")
        does("status", status="blocked")
        self.act(builder=WORK, root_cause=ruling("AT_SYMPTOM"))
        does("resume", status="held")
        does("accept")
        report = does("status")
        self.assertEqual(self.bring(report).returncode, 0)
        said.append(git(self.code, "show", "--format=%P %s", "--stat", BRANCH))
        self.again()
        return said

    def test_a_storys_whole_life(self):
        # The ADRs and the code have changed since the sign-off, and the project is on a commit of its own.
        self.write(self.code / ADR, "# Store, as it is now\n")
        self.write(self.code / "src/app.py", "x = 2\n")
        self.commit(self.code)
        self.publish()
        full = self.life()
        git(self.code, "branch", "-D", BRANCH)
        git(self.code, "branch", "older", "HEAD~1")  # what the partial clone has checked out: not the base
        away = {self.tmp / "away-code": self.code, **({self.tmp / "away": self.root} if self.harness else {})}
        for to, where in away.items():
            where.rename(to)
        for n, kind in enumerate(("blob:none", "tree:0")):
            with self.subTest(kind=kind):
                if self.harness:
                    behind_a_filter(self, self.tmp / "away", kind, self.root)
                behind_a_filter(self, self.tmp / "away-code", kind, branch="older")
                os.chdir(self.root)
                self.assertEqual(self.life(), full)
                os.chdir(self.tmp)
                self.root.rename(self.tmp / f"done-{n}")


    def test_git_fetches_nothing_on_its_own(self):
        """A read that `complete` did not see to fails, whether or not git could have fetched for it."""
        away = self.tmp / "away-code"
        self.write(self.code / ADR, "# Store, as it is now\n")
        self.commit(self.code)
        self.code.rename(away)
        behind_a_filter(self, away, "blob:none")
        git(self.code, "config", "remote.origin.url", f"file://{away}")
        os.chdir(self.root)
        said = io.StringIO()
        with self.in_process(), mock.patch.object(build.workspace, "complete"), \
                mock.patch.object(build, "STOPPING", ()), mock.patch.dict(build.isolated_git.ENV), \
                contextlib.redirect_stderr(said), \
                mock.patch.object(sys, "argv", ["build.py", "start", FEATURE, "US1"]), \
                self.assertRaises(SystemExit) as stopped:
            build.main()
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("git could not read", said.getvalue())


class AnyCloneInAHarness(AnyClone):
    harness = True


class Committed(Case):
    def test_a_long_title_is_cut_in_the_commits_first_line(self):
        title = "A refund marks its order unpaid " + "and says so again " * 5
        self.edit("plan.md", TITLE, title.strip())
        self.publish()
        self.go()
        subject = git(self.clone, "log", "-1", "--format=%s")
        self.assertEqual(subject, title[:72].rstrip())

    def test_a_file_committed_without_its_filter_is_told(self):
        self.write(self.root / ".gitattributes", "*.png filter=lfs\n")
        self.commit()
        self.publish()
        self.act(builder='write("a.png", "raw\\n")\n' + WORK, root_cause=ruling("AT_SYMPTOM"))
        self.go(status="held")
        report = self.go("accept")
        self.assertEqual(len(report["stderr"]), 1)
        self.assertIn("`a.png` has the filter `lfs`", report["stderr"][0])
        self.assertEqual(self.go("status"), report)


class ToBuiltInAHarness(ToBuilt):
    harness = True

    def test_a_harness_that_is_a_partial_clone_without_the_specs_is_completed(self):
        away = self.tmp / "upstream"
        for n, kind in enumerate(("blob:none", "tree:0")):
            with self.subTest(kind=kind):
                if not n:
                    self.code.rename(self.tmp / "repo")
                    self.root.rename(away)
                behind_a_filter(self, away, kind, self.root)
                shutil.copytree(self.tmp / "repo", self.code)
                os.chdir(self.root)
                self.assertFalse((self.root / "specs").exists())
                self.go()
                self.again()
                self.root.rename(self.tmp / f"done-{n}")

    def test_the_commit_is_by_whom_the_code_repository_names(self):
        git(self.code, "config", "user.email", "ada@work.test")
        self.act(root_cause=ruling("AT_SYMPTOM"))
        self.go(status="held")
        self.go("accept")
        self.assertEqual(git(self.clone, "log", "-1", "--format=%ae %ce"), "ada@work.test ada@work.test")
        self.again()
        self.act(root_cause=ruling("AT_CAUSE"))
        self.go()
        self.assertEqual(git(self.clone, "log", "-1", "--format=%ae %ce"), "ada@work.test ada@work.test")


class Agents(Case):
    def test_each_agent_gets_exactly_these_flags_in_the_clone_with_its_input_closed(self):
        self.go()
        self.assertEqual([call["agent"] for call in self.calls()], ["builder", "root-cause"])
        shared = [*(f"Edit(./{p}/**)" for p in (".git", ".claude", ".specify", "specs", ".review", ".whetstone",
                                                "docs/adr")),
                  "Edit(./.gitmodules)", "WebFetch", "WebSearch", "TaskStop",
                  *(f"Bash(git {c} *)" for c in ("push", "commit", "remote", "config")),
                  *(f"Bash(git -* {c} *)" for c in ("push", "commit", "remote", "config")),
                  "Bash(gh *)", "Bash(claude *)", "Bash(specify *)"]
        for call in self.calls():
            with self.subTest(call["agent"]):
                args = call["args"]
                self.assertEqual((args[0], args[2:-1]), (
                    "-p", ["--output-format", "json", "--setting-sources", "", "--permission-mode", "default",
                           "--strict-mcp-config", "--settings"]))
                settings = json.loads(args[-1])
                hooks = json.dumps(drive.HOOKS).replace(str(EXTENSION),
                                                        str(self.root / ".specify/extensions/whetstone-plan"))
                # Without the shell's quotes, which a path with a space in it has.
                self.assertEqual(json.dumps(settings.pop("hooks")).replace("'", ""), hooks.replace("'", ""))
                self.assertEqual(settings, {
                    "disableAllHooks": False, "disableAutoMode": "disable", "permissions": {
                        "disableBypassPermissionsMode": "disable",
                        "deny": [*shared, *(["Edit(./**)"] if call["agent"] == "root-cause" else [])]}})
                self.assertEqual((call["cwd"], call["stdin"]), (str(self.clone), ""))

    def test_every_adr_folder_of_the_planner_config_is_denied(self):
        self.write(self.root / ".specify/extensions/whetstone-plan/whetstone-plan-config.yml",
                   "adr_folders:\n  - docs/adr\n  - team/decisions\n")
        self.act(builder='write("team/decisions/1.md", "x")\n' + WORK)
        report = self.go(status="failed", step="lane")
        self.assertIn("`team/decisions`", report["stderr"][0])
        self.assertIn('"Edit(./team/decisions/**)"', self.calls("builder")[0]["args"][-1])

    def test_each_agent_gets_the_callers_environment_without_its_keys_and_its_git(self):
        gone = {"LINEAR_API_KEY", "LINEAR_TOKEN", "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_PAT",
                "GITHUB_ENTERPRISE_TOKEN", "GITHUB_PERSONAL_ACCESS_TOKEN", "HOMEBREW_GITHUB_API_TOKEN", "my_github_key",
                "SSH_AUTH_SOCK", "SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS", "GIT_DIR_OF_MINE"}
        mine = {"KEPT": "yes", "GITHUB_REPOSITORY": "o/r", "GITHUB_PATH": "/p", "NPM_TOKEN": "n", "HIGHEST_KEY": "h",
                # Folders and names that only begin as a key does.
                "VIRTUAL_ENV": "/p/ghg_model/.venv", "FOLDERS": "/p/gha_runner:/p/lin_reg_2:/p/ghp_tools/bin",
                "RUN": "lin_reg_with_a_long_name_for_an_experiment_2026", "GITHUB_AUTHOR": "me"}
        end = "A1b2C3d4E5" * 4
        keys = {"ONE": f"ghp_{end}", "TWO": f"github_pat_{end[:22]}_{end}", "THREE": f"lin_api_{end}",
                "FOUR": f"gho_{end}", "FIVE": f"ghs_123456_{end}", "GITHUB_AUTH": "x",
                "COMPOSER_AUTH": json.dumps({"github-oauth": {"github.com": f"ghp_{end}"}}),
                "PIP_INDEX_URL": f"https://me:ghp_{end}@host/"}
        self.env.update(dict.fromkeys(gone, "secret"), GIT_SSH_COMMAND="ssh -i key", **mine, **keys)
        named = {*gone, *keys} - {"SSH_AUTH_SOCK", "SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS", "GIT_DIR_OF_MINE"}
        self.assertEqual(self.go()["withheld"], sorted(named))  # one that is no key after all can be seen
        for call in self.calls():
            with self.subTest(call["agent"]):
                env = call["env"]
                self.assertFalse([k for k, v in env.items() if v == "secret" or k in gone or k in keys])
                self.assertEqual({k: env.get(k) for k in mine}, mine)
                given = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
                         "GIT_SSH_COMMAND": "false", "GIT_AUTHOR_NAME": "Whetstone builder",
                         "GIT_AUTHOR_EMAIL": "builder@whetstone.invalid", "GIT_COMMITTER_NAME": "Whetstone builder",
                         "GIT_COMMITTER_EMAIL": "builder@whetstone.invalid"}
                self.assertEqual({k: v for k, v in env.items() if k.startswith("GIT_")}, given)
                self.assertEqual({k: env[k] for k in ("SPECIFY_FEATURE_DIRECTORY", "WHETSTONE_BUILD_CLONE",
                                                      "WHETSTONE_BUILD_SPEC", "TYPESAFE_API_KEY", "HUSKY")}, {
                    "SPECIFY_FEATURE_DIRECTORY": f"specs/design/{FEATURE}",
                    "WHETSTONE_BUILD_CLONE": str(self.clone), "WHETSTONE_BUILD_SPEC": str(self.folder / "spec"),
                    "TYPESAFE_API_KEY": "test-key", "HUSKY": "0"})
                gh = Path(env["GH_CONFIG_DIR"])
                self.assertEqual(gh.parent, self.folder / "runs/1")  # not where the builder may write
                self.assertEqual(list(gh.iterdir()), [])
                self.assertRegex(env["WHETSTONE_GATE_RUN"], r"^[0-9a-f]{32}$")

    def test_the_prompts_name_the_story_and_the_folders_and_leave_no_placeholder(self):
        self.go()
        calls = [self.calls(agent)[0] for agent in ("builder", "root-cause")]
        builder, root_cause = (call["args"][1] for call in calls)
        for call, prompt in zip(calls, (builder, root_cause)):
            for said in (TITLE, "US1", "T001", str(self.clone), f"{self.folder}/spec/specs/intent/{FEATURE}/",
                         f"{self.folder}/spec/specs/design/{FEATURE}/", f"`{call['env']['TMPDIR']}`"):
                self.assertIn(said, prompt)
            self.assertNotIn("T003", prompt)
            self.assertNotRegex(prompt, r"\{[a-z]+\}")
        self.assertIn("`docs/adr/`", builder)
        self.assertNotIn("started before", builder)
        self.assertIn(f"{self.folder}/runs/1/change.diff", root_cause)

    def test_claude_is_started_by_its_whole_path_so_the_clone_cannot_supply_it(self):
        self.env["PATH"] = f"bin{os.pathsep}{self.env['PATH']}"
        self.write(self.root / "bin/claude", "#!/bin/sh\necho planted\n")
        (self.root / "bin/claude").chmod(0o755)
        self.commit()
        self.publish()
        # The person's own is found by the same relative entry, from the project; from the clone it is the planted one.
        shutil.copy(self.bin / "claude", self.root / "bin/claude")
        (self.bin / "claude").unlink()
        self.go()

    def test_a_relative_state_folder_counts_for_neither_the_builds_nor_the_gate(self):
        self.env["XDG_STATE_HOME"] = "state"
        report = self.go()
        self.assertTrue(self.folder.is_relative_to(self.tmp / "home/.local/state/whetstone/build"))
        self.assertTrue((self.tmp / "home/.local/state/whetstone/gate").is_dir())
        self.assertEqual(git(self.clone, "diff", "--name-only", report["base"], BRANCH).split(),
                         ["src/refund.py", "tests/test_refund.py"])

    def test_each_agent_gets_an_empty_gh_configuration_of_its_own(self):
        self.act(builder='write(os.environ["GH_CONFIG_DIR"] + "/hosts.yml", "a login")\n' + WORK,
                 root_cause='assert not os.listdir(os.environ["GH_CONFIG_DIR"])\n' + ruling("AT_CAUSE"))
        self.go()

    def test_a_tool_can_make_a_socket_in_the_scratch_folder_however_long_every_other_path_is(self):
        self.env["XDG_STATE_HOME"] = str(self.tmp / ("a-long-name" * 8))
        long = self.tmp / ("another-long-name" * 5)
        long.mkdir()
        binds = ('import socket\nsocket.socket(socket.AF_UNIX).bind(os.environ["TMPDIR"] + "/" + "s" * 40)\n'
                 'assert os.stat(os.environ["TMPDIR"]).st_mode & 0o777 == 0o700\n')
        self.act(builder=binds + WORK, root_cause=binds + ruling("AT_CAUSE"))
        for given in (str(long), "", "tmp", "/nowhere", str(self.root)):
            with self.subTest(given=given):
                self.env["TMPDIR"] = given
                self.go()
                self.again()
        self.assertEqual(list(long.iterdir()), [])
        for call in self.calls():  # as the skills tell one of a run's own agents by
            self.assertTrue(call["env"]["TMPDIR"].startswith("/tmp/whet."))

    def test_each_agent_has_a_scratch_folder_of_its_own_that_goes_with_it_and_nothing_outside_is_touched(self):
        away = self.tmp / "away"
        self.write(away / "gh/hosts.yml", "the person's login\n")
        tmp = "import shutil\ntmp = os.environ['TMPDIR']\nshutil.rmtree(tmp)\n"
        read_only = "os.makedirs(tmp + '/go/mod'); write(tmp + '/go/mod/a', 'x'); os.chmod(tmp + '/go/mod', 0o500)\n"
        for how in ("", f"os.symlink({str(away)!r}, tmp)\n", "write(tmp, 'a file')\n", read_only):
            with self.subTest(how=how):
                self.act(builder=tmp + how + WORK, root_cause='write(os.environ["TMPDIR"] + "/note", "x")\n'
                         + ruling("AT_CAUSE"))
                self.go()
                self.assertEqual(everything(away), {"gh/hosts.yml": b"the person's login\n"})
                folders = [call["env"]["TMPDIR"] for call in self.calls()[-2:]]
                self.assertEqual(len(set(folders)), 2)
                self.assertFalse([folder for folder in folders if os.path.lexists(folder)])
                self.again()

    def test_a_scratch_folder_that_cannot_be_removed_is_told(self):
        with self.in_process(), mock.patch.object(build.workspace, "_remove", side_effect=PermissionError("not mine")):
            report = build.start(FEATURE, "US1", None)
        left = [line for line in report["stderr"] if "scratch folder" in line]
        for line in left:
            self.assertRegex(line, "`/tmp/whet.*`, could not be removed: not mine. Next step: ")
            shutil.rmtree(line.split("`")[1])
        self.assertEqual(len(left), 2)

    def test_a_link_to_what_an_install_makes_or_into_a_submodule_holds_no_story_up(self):
        """Wherever the link leads, and whatever is there by then: git refuses to answer for some of these paths."""
        own = "os.makedirs('node_modules/@acme/kit/skill'); write('node_modules/@acme/kit/skill/S.md', 'x')\n"
        pnpm = ("os.makedirs('node_modules/.pnpm/kit/skill'); os.makedirs('node_modules/@acme')\n"
                "write('node_modules/.pnpm/kit/skill/S.md', 'x')\n"
                "os.symlink('../.pnpm/kit', 'node_modules/@acme/kit')\n")
        package = ("write('packages/ui/node_modules/pad/index.js', 'x')\n"
                   "write('node_modules/@acme/kit/skill/S.md', 'x')\n")
        workspaces = "os.makedirs('node_modules/@acme'); os.symlink('../../packages/kit', 'node_modules/@acme/kit')\n"
        self.write(self.code / ".gitignore", "node_modules/\n")
        self.write(self.code / "packages/kit/skill/S.md", "x\n")
        self.write(self.code / ".gitmodules", '[submodule "shared"]\n\tpath = shared\n\turl = ../shared\n')
        (self.code / ".claude/skills").mkdir(parents=True, exist_ok=True)
        (self.code / ".claude/skills/kit").symlink_to("../../node_modules/@acme/kit/skill")
        (self.code / ".claude/skills/rules").symlink_to("../../shared/rules")
        self.write(self.code / "packages/ui/a.js", "x\n")
        (self.code / ".claude/skills/ui").symlink_to("../../packages/ui")
        git(self.code, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},shared")
        (self.code / "shared").mkdir()
        self.commit(self.code)
        self.publish()
        for install in (own, pnpm, workspaces, package):
            with self.subTest(install=install):
                self.act(builder=install + BLOCKED)
                self.assertIn("node_modules/", self.go(status="blocked")["ignored"])
                self.act(builder=WORK)
                self.go("resume")
                self.assertTrue((self.clone / "node_modules/@acme/kit/skill/S.md").exists())
                self.again()

    def test_work_on_what_a_protected_folder_links_to_is_built_and_told(self):
        self.write(self.code / ".agents/rules/a.md", "Be kind.\n")
        (self.code / ".claude").mkdir(exist_ok=True)
        (self.code / ".claude/rules").symlink_to("../.agents/rules")
        self.commit(self.code)
        self.publish()
        self.act(builder='write(".agents/rules/a.md", "Be quick.\\n")\n' + WORK)
        told, = self.go()["stderr"]
        self.assertIn("lead to: `.agents/rules/a.md` (by `.claude/rules`). ", told)
        self.again()
        self.act(builder=f"for n in range({build.MANY} + 3): write(f'.agents/rules/{{n}}.md', 'x')\n" + WORK)
        told, = self.go()["stderr"]
        self.assertIn(" and 3 more. ", told)

    def test_work_on_what_an_adr_folder_links_to_is_told_also_when_it_is_accepted(self):
        (self.code / "docs/adr/latest.md").symlink_to("../guide.md")
        self.commit(self.code)
        self.publish()
        self.act(builder='write("docs/guide.md", "x")\n' + WORK)
        self.assertIn("`docs/guide.md` (by `docs/adr/latest.md`). ", self.go()["stderr"][0])
        self.again()
        self.act(builder='write("docs/guide.md", "x")\n' + WORK, root_cause=ruling("AT_SYMPTOM"))
        self.go(status="held")
        self.assertIn("`docs/guide.md` (by `docs/adr/latest.md`). ", self.go("accept")["stderr"][0])

    def test_what_git_ignores_is_in_the_report_and_told_to_the_root_cause_agent(self):
        self.write(self.code / ".gitignore", "lib/\n*.log\n")
        self.commit(self.code)
        self.publish()
        self.act(builder='write("src/lib/store.py", "x"); write("a.log", "x")\n' + WORK,
                 root_cause=ruling("AT_SYMPTOM"))
        self.assertEqual(self.go(status="held")["ignored"], ["a.log", "src/lib/"])
        self.assertIn("will not have it: `a.log`, `src/lib/`.", self.calls("root-cause")[0]["args"][1])
        self.assertEqual(self.go("accept")["ignored"], ["a.log", "src/lib/"])
        self.again()
        self.act(builder=f"for n in range({build.MANY} + 3): write(f'{{n:03}}.log', 'x')\n" + WORK)
        ignored = self.go(status="held")["ignored"]
        whole = self.folder / "runs/1/ignored.txt"
        self.assertEqual((len(ignored), ignored[-1]), (build.MANY + 1, "and 3 more, all of them under `ignored` in "
                                                                       f"{self.folder / build.RECORD}"))
        self.assertEqual(len(json.loads((self.folder / build.RECORD).read_text())["ignored"]), build.MANY + 3)
        self.assertIn(f"`049.log`, and 3 more, all of them listed in `{whole}`.",
                      self.calls("root-cause")[-1]["args"][1])
        self.assertEqual(len(whole.read_text().splitlines()), build.MANY + 3)
        self.assertEqual(self.go("accept")["ignored"], ignored)

    def test_a_source_file_git_ignores_is_listed_however_many_folders_the_tests_leave(self):
        self.write(self.code / ".gitignore", "__pycache__/\nsecrets.py\n")
        self.commit(self.code)
        self.publish()
        self.act(builder="for n in range(60): write(f'a/p{n}/m.py', 'x'); write(f'a/p{n}/__pycache__/m.pyc', 'x')\n"
                         "write('src/secrets.py', 'x')\n" + WORK)
        self.assertEqual(self.go()["ignored"], ["src/secrets.py", "__pycache__/ in 60 folders"])
        self.assertIn("will not have it: `src/secrets.py`, `__pycache__/` in 60 folders.",
                      self.calls("root-cause")[0]["args"][1])

    def test_the_diff_shows_what_a_gitattributes_would_hide(self):
        self.act(builder='write(".gitattributes", "*.py -diff\\n")\n' + WORK)
        self.go()
        self.assertIn("+def refund(): pass", (self.folder / "runs/1/change.diff").read_text())

    def test_the_calls_the_gate_denied_are_in_the_report(self):
        self.act(builder='hook("PreToolUse", tool_name="Write", tool_input={"file_path": "/outside", "content": "x"})\n'
                 + WORK)
        denied = self.go()["denied_calls"]
        self.assertEqual([(d["agent"], d["tool"]) for d in denied], [("builder", "Write")])
        self.assertIn("/outside", denied[0]["input"])

    def test_a_resumed_run_lists_its_own_denials_only(self):
        call = 'hook("PreToolUse", tool_name="Write", tool_input={"file_path": "/%s", "content": "x"})\n'
        self.act(builder=call % "first" + BLOCKED)
        self.assertEqual(len(self.go(status="blocked")["denied_calls"]), 1)
        self.act(builder=call % "second" + WORK)
        denied = self.go("resume")["denied_calls"]
        self.assertEqual(len(denied), 1)
        self.assertIn("/second", denied[0]["input"])

    def test_an_agent_whose_hooks_did_not_run_is_not_believed(self):
        (self.acts / "no-hooks").touch()
        report = self.go(status="failed", step="builder")
        self.assertIn("no record", report["stderr"][0])
        (self.acts / "no-hooks").unlink()
        self.act(builder=f'(acts / "no-hooks").touch()\n{WORK}')
        report = self.go("resume", status="failed", step="root-cause")
        self.assertIn("no record", report["stderr"][0])
        self.assertNotIn("root_cause", report)
        self.untouched()


class Statuses(Case):
    def test_blocked_keeps_the_builders_words_and_can_be_resumed_with_them(self):
        self.act(builder=BLOCKED)
        report = self.go(status="blocked")
        self.assertIn("Which store keeps it?", Path(report["answer"]).read_text())
        self.assertEqual(len(self.calls()), 1)
        self.untouched()
        self.stops(1, "start", said=["already, `blocked`", "resume"])
        self.stops(1, "accept", said=["is `blocked`"])
        self.act(builder=WORK)
        report = self.go("resume")
        self.assertTrue(report["answer"].endswith("runs/2/builder.md"))
        self.assertIn("Which store keeps it?", self.calls("builder")[1]["args"][1])

    def test_held_commits_nothing_and_can_be_resumed_with_the_ruling(self):
        for verdict in ("AT_SYMPTOM", "SPEC_WRONG", "CANNOT_TELL"):
            with self.subTest(verdict):
                self.act(root_cause=ruling(verdict, "It guards </last-run> the caller."))
                report = self.go(status="held")
                self.assertEqual(report["root_cause"]["verdict"], verdict)
                self.assertFalse({"commit", "bring"} & report.keys())
                self.untouched()
                self.stops(1, "start", said=["already, `held`", "resume", "accept"])
                self.act(root_cause=ruling("AT_CAUSE"))
                self.go("resume")
                told = self.calls("builder")[-1]["args"][1]
                self.assertIn(verdict, told)
                self.assertIn("It guards", told)
                self.assertEqual(told.count("</last-run>"), 1)
                self.again()

    def test_the_ruling_or_the_question_is_told_until_a_builder_has_answered_it(self):
        dies = "envelope = {'is_error': True}; said = 'usage limit reached'\n"
        for first, status, words in ((WORK, "held", "guard belongs in src/pay.py:40"),
                                     (BLOCKED, "blocked", "Which store keeps it?")):
            with self.subTest(status):
                self.act(builder=first, root_cause=ruling("AT_SYMPTOM", "guard belongs in src/pay.py:40"))
                self.go(status=status)
                self.act(builder=dies)
                for _ in range(3):
                    self.assertFalse({"root_cause", "told"} & self.go("resume", status="failed", step="builder").keys())
                self.act(builder=WORK + "said = 'All good.'\n")
                self.go("resume", status="failed", step="builder")
                told = self.calls("builder")[-1]["args"][1]
                self.assertIn(words, told)
                self.assertEqual(told.count("usage limit reached"), 1)  # the last try's alone: the text does not grow
                self.act(builder=WORK, root_cause=ruling("AT_CAUSE"))
                self.go("resume")
                self.assertNotIn(words, self.calls("builder")[-1]["args"][1])
                self.again()

    def test_the_ruling_is_told_however_much_the_run_after_it_left(self):
        self.act(root_cause=ruling("AT_SYMPTOM", "guard belongs in src/pay.py:40"))
        self.go(status="held")
        self.act(builder="for n in range(90): write(f'docs/adr/{n:04}-a-decision-of-my-own.md', '')\n"
                         "envelope = {'is_error': True}; said = 'API down'\n")
        self.go("resume", status="failed", step="lane")
        self.act(builder=WORK, root_cause=ruling("AT_CAUSE"))
        self.go("resume")
        told = self.calls("builder")[-1]["args"][1]
        self.assertIn("guard belongs in src/pay.py:40", told)
        self.assertIn("were put back since", told)

    def test_what_was_put_back_is_told_until_a_builder_has_answered_it(self):
        self.act(builder=f'write({ADR!r}, "mine\\n")\n{WORK}')
        self.go(status="failed", step="lane")
        self.act(builder="envelope = {'is_error': True}; said = 'API down'\n")
        for _ in range(2):
            self.go("resume", status="failed", step="builder")
        self.act(builder=BLOCKED)
        self.go("resume", status="blocked")
        self.assertRegex(self.calls("builder")[-1]["args"][1], f"put back since.*`{re.escape(ADR)}`")
        self.go("resume", status="blocked")
        self.assertNotIn("put back since", self.calls("builder")[-1]["args"][1])

    def test_attributes_the_builder_gets_wrong_stop_nothing_and_neither_does_a_large_move(self):
        for n in range(1100):
            self.write(self.code / f"many/{n}.txt", f"{n}\n" * 9)
        self.commit(self.code)
        self.publish()
        self.act(builder="os.rename('many', 'moved')\n"
                         "for n in range(1100):\n    open(f'moved/{n}.txt', 'a').write('x')\n"
                         "write('.gitattributes', '!*.png binary\\n')\n" + BLOCKED)
        self.go(status="blocked")
        self.act(builder=WORK)
        self.go("resume")

    def test_git_settings_the_person_breaks_while_the_builder_works_stop_nothing(self):
        self.act(builder=f"write({str(self.tmp / 'gitconfig')!r}, '[half a')\n" + WORK)
        self.go()

    def test_a_blocked_build_whose_answer_is_gone_can_be_resumed(self):
        self.act(builder=BLOCKED)
        Path(self.go(status="blocked")["answer"]).unlink()
        self.act(builder=WORK)
        self.go("resume")
        self.assertIn("is gone", self.calls("builder")[-1]["args"][1])

    def test_an_agent_that_failed_and_left_what_cannot_be_read_is_told_with_both(self):
        if os.geteuid() == 0:
            self.skipTest("root lists every folder")
        for path in ("docs", "../spec/specs"):  # told by git, and by Python
            with self.subTest(path):
                self.act(builder=f"os.chmod({path!r}, 0); envelope = {{'is_error': True}}; said = 'API down'\n")
                report = self.go(status="failed", step="lane")
                (self.clone / path).chmod(0o700)
                self.assertIn("API down", report["stderr"][0])
                self.assertRegex(report["stderr"][1], "ermission denied")
                self.again()

    def test_a_report_that_cannot_be_saved_is_still_given(self):
        for verdict, status in (("AT_CAUSE", "built"), ("AT_SYMPTOM", "held")):
            with self.subTest(status), self.in_process():
                self.act(root_cause=ruling(verdict))
                save, kept = build._save, []

                def full(folder, record):
                    # Full from the moment the clone is settled, or the story held.
                    if record["status"] == status and (kept or status == "held"):
                        raise OSError("No space left on device")
                    kept.append(record["status"]) if record["status"] == status else None
                    save(folder, record)
                with mock.patch.object(build, "_save", side_effect=full):
                    report = build.start(FEATURE, "us1", None)
                self.assertEqual(report["status"], status)
                self.assertIn("could not be saved", report["stderr"][-1])
                self.folder = Path(report["folder"])
                self.assertEqual(json.loads((self.folder / "build.json").read_text())["status"],
                                 "built" if status == "built" else "running")
                self.again()

    def test_built_stays_built_when_the_clone_and_its_note_both_fail(self):
        save, calls = build._save, []

        def second(folder, record):
            if record["status"] == "built":
                calls.append(1)
                if len(calls) == 2:
                    raise OSError("No space left on device")
            save(folder, record)
        with self.in_process(), mock.patch.object(build, "_save", side_effect=second), \
                mock.patch.object(build.workspace, "settle", side_effect=OSError("No space left on device")):
            report = build.start(FEATURE, "us1", None)
        self.assertEqual(report["status"], "built")
        self.assertEqual(self.go("status")["commit"], report["commit"])

    def test_a_builder_that_gives_no_answer_that_counts_has_failed(self):
        for act, said in (("envelope = {'is_error': True}; said = 'API down'\n", "API down"),
                          (DONE + "code = 3\n", "exit code 3"),
                          (DONE + "envelope = {'subtype': 'error_max_turns'}\n", "error_max_turns"),
                          ("envelope = {'result': None}\n", "empty"), ("said = ' '\n", "empty"),
                          ("print('broken'); sys.exit(1)\n", "no JSON result: broken"),
                          ("print('why', file=sys.stderr); sys.exit(1)\n", "no JSON result: why"),
                          (DONE + "envelope = {'type': 'assistant'}\n", "no JSON result")):
            with self.subTest(said=said):
                self.act(builder='write("src/a.py", "x")\n' + act)
                report = self.go(status="failed", step="builder")
                self.assertIn(said, report["stderr"][0])
                self.untouched()
                self.again()
        self.assertEqual(len(self.calls("root-cause")), 0)

    def test_a_resumed_run_that_fails_reports_nothing_of_the_run_before(self):
        self.act(root_cause=ruling("AT_SYMPTOM"))
        self.go(status="held")
        self.act(builder="code = 1\n")
        report = self.go("resume", status="failed", step="builder")
        self.assertFalse({"root_cause", "answer"} & report.keys())

    def test_an_answer_no_file_or_argument_can_hold_is_kept_without_what_cannot_be(self):
        self.act(builder=BLOCKED + 'said += "\\ud800 and \\x00 stay out"\n')
        report = self.go(status="blocked")
        self.assertIn("? and  stay out", Path(report["answer"]).read_text())
        self.act(builder=WORK, root_cause="said = json.dumps({'verdict': 'CANNOT_TELL', 'why': 'x\\ud800\\x00y'})\n")
        report = self.go("resume", status="held")
        self.assertIn("? and  stay out", self.calls("builder")[-1]["args"][1])
        self.assertEqual(report["root_cause"]["why"], "x?y")
        self.act(builder="print('\\x00 died'); sys.exit(1)\n")
        self.go("resume", status="failed", step="builder")
        self.act(builder=WORK, root_cause=ruling("AT_CAUSE"))
        self.go("resume")

    def test_a_long_answer_is_cut_in_what_the_next_run_is_told(self):
        self.act(builder=BLOCKED + "said += 'w' * 20000\n")
        self.go(status="blocked")
        self.act(builder=WORK)
        self.go("resume")
        told = self.calls("builder")[1]["args"][1].split("<last-run>\n")[1].split("\n</last-run>")[0]
        self.assertLessEqual(len(told), build.TOLD + 100)
        self.assertGreater(told.count("w"), 1000)

    def test_a_run_the_system_stops_is_recorded_as_failed(self):
        for error in (OSError("disk full"), ValueError("embedded null byte")):
            with self.subTest(error=error):
                with self.in_process(), mock.patch.object(build, "_steps", side_effect=error):
                    report = build.start(FEATURE, "US1", None)
                self.assertEqual((report["status"], report["step"]), ("failed", "builder"))
                self.assertIn(str(error), report["stderr"][0])
                self.assertIn("Next step:", report["stderr"][0])
                self.folder = Path(report["folder"])
                self.again()

    def test_an_answer_with_no_outcome_first_or_done_with_nothing_changed_has_failed(self):
        for act, said in ((WORK + "said = 'All good.\\nOutcome: done'\n", "is not exactly"),
                          (WORK + "said = 'Outcome: done, except T002, which is blocked'\n", "is not exactly"),
                          (WORK + "said = 'Outcome: doneish'\n", "is not exactly"),
                          (DONE, "nothing in the clone differs")):
            with self.subTest(said=said):
                self.act(builder=act)
                report = self.go(status="failed", step="builder")
                self.assertIn(said, report["stderr"][0])
                self.assertIn("answer", report)
                self.again()

    def test_a_root_cause_answer_that_is_not_the_object_fails_and_a_resume_builds(self):
        self.act(root_cause="said = '[' * 200000\n")
        self.go(status="failed", step="root-cause")
        self.again()
        self.act(root_cause="said = 'AT_CAUSE'\n")
        report = self.go(status="failed", step="root-cause")
        self.assertIn("not the one JSON object", report["stderr"][0])
        self.untouched()
        self.act(root_cause="said = '```json\\n' + json.dumps({'verdict': 'AT_CAUSE', 'why': 'x'}) + '\\n```'\n")
        self.go("resume")
        self.assertIn("not the one JSON object", self.calls("builder")[-1]["args"][1])

    def test_a_commit_that_fails_can_be_resumed(self):
        with self.in_process(), mock.patch.object(build.workspace, "commit", side_effect=build.Stop(2, "Next step: x")):
            report = build.start(FEATURE, "us1", None)
        self.assertEqual((report["status"], report["step"], report["stderr"]), ("failed", "commit", ["Next step: x"]))
        self.go("resume")

    def fails_at_the_commit(self, action="start", *more):
        """git cannot write the commit: a run up to there, its report."""
        run = build.workspace._run

        def full(*args, **how):
            if "commit-tree" in args:
                return run("rev-parse", "nowhere", **how)
            return run(*args, **how)
        with self.in_process(), mock.patch.object(build.workspace, "_run", side_effect=full):
            report = getattr(build, action)(FEATURE, "US1", *more)
        self.assertEqual((report["status"], report["step"]), ("failed", "commit"))
        self.folder, self.clone = Path(report["folder"]), Path(report["clone"])
        return report

    def test_a_commit_that_failed_is_made_by_a_resume_or_an_accept_and_no_agent_runs_again(self):
        for action in ("resume", "accept"):
            with self.subTest(action):
                said = self.fails_at_the_commit("start", None)["stderr"]
                self.assertEqual(len(said), 1)
                self.assertRegex(said[0], "could not commit the work: .* Next step: .*, then `.*build.py resume")
                self.assertNotIn("run this again", said[0])
                self.fails_at_the_commit("resume")
                before = len(self.calls())
                report = self.go(action)
                self.assertEqual(len(self.calls()), before)
                self.assertEqual(report["root_cause"]["verdict"], "AT_CAUSE")
                self.assertTrue(Path(report["answer"]).read_text().startswith("Outcome: done"))
                self.assertEqual(git(self.clone, "diff", "--name-only", "HEAD~1", "HEAD").split(),
                                 ["src/refund.py", "tests/test_refund.py"])
                self.again()

    def test_work_that_changed_since_it_was_ruled_on_is_built_and_ruled_on_again(self):
        self.fails_at_the_commit("start", None)
        self.write(self.clone / "src/more.py", "x\n")
        self.go("resume")
        self.assertEqual([call["agent"] for call in self.calls()], ["builder", "root-cause"] * 2)

    def test_an_agent_that_runs_too_long_is_stopped_with_its_children(self):
        late = self.tmp / "late"
        waits = f"touch '{late}.started'; sleep 6; touch '{late}'"
        self.act(builder=f"subprocess.Popen(['sh', '-c', {waits!r}])\n"
                         "time.sleep(60)\n")
        with self.in_process(), mock.patch.dict(build.TIME, {"builder": 3}):
            report = build.start(FEATURE, "US1", None)
        self.assertTrue(Path(f"{late}.started").exists())
        self.assertEqual((report["status"], report["step"]), ("failed", "builder"))
        self.assertIn("was stopped after", report["stderr"][0])
        time.sleep(6)
        self.assertFalse(late.exists())

    def test_the_root_cause_agent_has_a_limit_of_its_own(self):
        self.act(root_cause="time.sleep(15)\n" + ruling("AT_CAUSE"))
        with self.in_process(), mock.patch.dict(build.TIME, {"root-cause": 1}):
            report = build.start(FEATURE, "US1", None)
        self.assertEqual((report["status"], report["step"]), ("failed", "root-cause"))
        self.assertIn("was stopped after", report["stderr"][0])

    def test_an_outcome_in_bold_counts(self):
        for first in ("**Outcome: done.**", "**Outcome: done**."):
            with self.subTest(first):
                self.act(builder=WORK + f"said = '{first}\\n\\nT001 and T002.'\n")
                self.go()
                self.again()

    def test_a_gate_log_that_cannot_be_read_is_told_in_the_report(self):
        with self.in_process(), mock.patch.object(drive.gate, "records", side_effect=OSError("no such disk")):
            self.assertIn("no such disk", build.start(FEATURE, "US1", None)["gate_log"])

    def test_what_an_agent_leaves_running_is_ended_with_it(self):
        """Also in a session of its own, where Claude Code starts every command."""
        for own in (False, True):
            with self.subTest(own=own):
                late = self.tmp / f"late-{own}"
                waits = f"sleep 5; touch '{late}'"
                self.act(builder="subprocess.Popen(['sh', '-c', %r], start_new_session=%s)\n%s"
                         % (waits, own, WORK))
                self.go()
                self.assertFalse(late.exists())
                time.sleep(5)
                self.assertFalse(late.exists())
                self.again()

    def test_a_process_that_cannot_be_ended_fails_the_run(self):
        left = build._left
        with self.in_process(), mock.patch.object(build, "GRACE", 0), mock.patch.object(
                build, "_left", side_effect=lambda folder: [2 ** 30] if self.calls() else left(folder)):
            report = build.start(FEATURE, "US1", None)
        self.assertEqual((report["status"], report["step"]), ("failed", "builder"))
        self.assertIn(f"cannot be ended: process {2 ** 30}. Next step:", report["stderr"][0])

    def test_where_there_is_no_proc_the_processes_are_read_from_ps(self):
        name = build.gate.CLONE_ENV
        rows = f"    7 sh -c x {name}=/b/7-us1/clone A=1\n   81 sh {name}=/b/7-us2/clone\n"
        ps = mock.Mock(stdout=rows.encode(), stderr=b"not permitted", returncode=0)
        with mock.patch.object(build.Path, "exists", return_value=False), \
                mock.patch.object(build.subprocess, "run", return_value=ps):
            self.assertEqual(build._left(Path("/b/7-us1")), [7])
            ps.returncode = 1
            with self.assertRaisesRegex(build.Stop, "left running is not known: not permitted. Next step:"):
                build._left(Path("/b/7-us1"))


class Accept(Case):
    def setUp(self):
        super().setUp()
        self.act(root_cause=ruling("AT_SYMPTOM"))
        self.go(status="held")

    def test_a_report_that_cannot_be_saved_says_so(self):
        save, calls = build._save, []

        def second(folder, record):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("No space left on device")
            save(folder, record)
        with self.in_process(), mock.patch.object(build, "_save", side_effect=second), \
                mock.patch.object(build.workspace, "settle", side_effect=OSError("No space left on device")):
            report = build.accept(FEATURE, "US1")
        self.assertEqual([line.partition(",")[0] for line in report["stderr"]],
                         ["the work is committed", "this report could not be saved"])
        self.assertEqual(self.go("status")["commit"], report["commit"])

    def test_the_held_work_is_committed_as_the_check_saw_it(self):
        report = self.go("accept")
        self.assertEqual(report["root_cause"]["verdict"], "AT_SYMPTOM")
        self.assertEqual(git(self.clone, "rev-parse", BRANCH), report["commit"])
        self.assertEqual(git(self.clone, "log", "-1", "--format=%an"), PERSON[0])
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")
        self.assertIn("bring", report)
        self.assertEqual(len(self.calls()), 2)

    def test_it_waits_for_no_run_that_is_going_on(self):
        with self.held():
            self.stops(1, "accept", said=["is going on", f"{self.folder}/lock"])
        self.untouched()

    def test_work_that_changed_since_the_check_is_refused(self):
        self.write(self.clone / "src/refund.py", "changed since\n")
        self.stops(1, "accept", said=["not what the root-cause check saw"])
        if os.geteuid():
            (self.clone / "src").chmod(0)
            self.addCleanup((self.clone / "src").chmod, 0o700)
            self.stops(1, "accept", said=["`src`, which may be part of the change, cannot be read"])
            (self.clone / "src").chmod(0o700)
        self.untouched()
        self.assertEqual(json.loads(self.build("status").stdout)["status"], "held")

    def test_one_that_is_cut_off_before_its_record_can_be_run_again(self):
        with self.in_process(), mock.patch.object(build, "_save", side_effect=OSError("No space left on device")):
            self.assertRaises(OSError, build.accept, FEATURE, "us1")
        self.assertEqual(self.go("status", status="held")["status"], "held")
        self.go("accept")

    def test_it_takes_the_work_also_after_a_run_that_left_it_as_it_was_ruled_on(self):
        self.act(builder="envelope = {'is_error': True}; said = 'API down'\n")
        self.go("resume", status="failed", step="builder")
        self.record(status="running", step="builder", stderr=None)  # as one that was cut off leaves it
        report = self.go("accept")
        self.assertEqual(report["root_cause"]["verdict"], "AT_SYMPTOM")
        self.assertTrue(Path(report["answer"]).is_file())
        self.assertEqual(len(self.calls()), 3)

    def test_work_no_check_has_ruled_on_is_refused(self):
        self.again()
        self.act(builder=BLOCKED)
        self.go(status="blocked")
        self.stops(1, "accept", said=["is `blocked`", "nothing to accept"])
        self.untouched()

    def test_a_spec_that_changed_since_is_told_with_the_work(self):
        self.edit("plan.md", "A refund flips its order.", "A refund marks its order.")
        self.publish()
        said = self.go("accept")["stderr"]
        self.assertEqual(len(said), 1)
        self.assertIn("is no longer the one this build was started with", said[0])

    def test_one_that_is_cut_off_once_the_commit_is_made_says_the_clone_may_not_show_it(self):
        with self.in_process(), mock.patch.object(build.workspace, "settle", side_effect=SystemExit(143)):
            self.assertRaises(SystemExit, build.accept, FEATURE, "US1")
        report = self.go("status")
        self.assertIn("could not be made to show it: it was cut off", report["stderr"][0])
        self.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="protocol.version", GIT_CONFIG_VALUE_0="0")
        done = self.bring(report)
        self.assertEqual((done.returncode, git(self.code, "rev-parse", BRANCH)), (0, report["commit"]), done.stderr)

    def test_a_branch_that_cannot_be_moved_loses_nothing(self):
        (self.folder / "trusted.git/refs/heads" / f"{BRANCH}.lock").touch()
        report = self.go("accept")
        self.assertEqual(len(report["stderr"]), 1)
        self.assertIn("could not be made to show it", report["stderr"][0])
        self.assertEqual(report["stderr"][0].count("Next step:"), 1)
        self.assertEqual(self.go("status"), report)
        subprocess.run(report["bring"], shell=True, check=True, cwd=self.root, env=self.env, capture_output=True)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), report["commit"])

    def test_a_clone_whose_git_state_moved_is_refused(self):
        git(self.clone, "config", "core.hooksPath", "x")
        self.stops(1, "accept", said=[".git/config", f"delete `{self.folder}`"])
        self.untouched()


class Lane(Case):
    def test_git_state_the_builder_moved_fails_and_cannot_be_resumed_or_built_on(self):
        who = ("-c", "user.name=b", "-c", "user.email=b@b.test")
        for act, said in ((agent_git("add", "-A") + agent_git(*who, "commit", "-qm", "x"), "HEAD"),
                          (agent_git("branch", "other"), "refs/heads/other"),
                          (agent_git("update-ref", "refs/replace/" + "1" * 40, "HEAD"), "refs/replace"),
                          (agent_git("config", "core.hooksPath", ".husky"), ".git/config"),
                          ('write(".git/objects/info/commit-graph", "x")\n', ".git/objects/info/commit-graph"),
                          ('write(".git/hooks/pre-commit", "x")\n', ".git/hooks/pre-commit")):
            with self.subTest(said=said):
                self.act(builder=WORK + act)
                report = self.go(status="failed", step="lane")
                self.assertIn(said, "\n".join(report["stderr"]))
                self.assertIn(f"delete `{self.folder}`", report["stderr"][0])
                self.assertIn("answer", report)
                self.stops(1, "resume", said=[said, f"delete `{self.folder}`"])
                self.again()
        self.assertEqual(self.calls("root-cause"), [])

    def test_git_state_a_failed_builder_moved_is_reported_with_its_failure(self):
        self.act(builder=agent_git("branch", "other") + "code = 1\n")
        report = self.go(status="failed", step="lane")
        self.assertIn("gave no answer that counts", report["stderr"][0])
        self.assertIn("refs/heads/other", report["stderr"][1])

    def test_a_path_that_is_not_the_builders_fails_and_a_resume_puts_it_back(self):
        """build.py does: the builder's own deny rules and permission keep it from those paths."""
        spec = f"specs/intent/{FEATURE}/spec.md"
        for path in (spec, ADR, "docs/adr/0002-new.md", ".claude/settings.json", ".specify/new", ".gitmodules"):
            with self.subTest(path):
                self.act(builder=f'write({path!r}, "mine\\n")\n{WORK}')
                report = self.go(status="failed", step="lane")
                self.assertEqual(len(report["stderr"]), 1)
                self.assertIn(f"`{path}`", report["stderr"][0])
                self.assertIn("resume, which puts it back", report["stderr"][0])
                self.untouched()
                self.act(builder=DONE)
                self.go("resume")
                self.assertRegex(self.calls("builder")[-1]["args"][1], f"put back since.*`{re.escape(path)}`")
                self.assertEqual(git(self.clone, "diff", "--name-only", "HEAD~1", "HEAD").split(),
                                 ["src/refund.py", "tests/test_refund.py"])
                self.again()

    def test_a_resume_puts_back_what_a_run_that_was_cut_off_had_changed(self):
        self.act(builder=f'write({ADR!r}, "mine\\n")\n{WORK}')
        self.go(status="failed", step="lane")
        self.record(status="running", step="builder", stderr=None)
        self.act(builder=DONE)
        self.go("resume")

    def test_a_blocked_builder_is_held_to_its_lane_too(self):
        self.act(builder=f'write({ADR!r}, "mine\\n")\n{BLOCKED}')
        self.go(status="failed", step="lane")

    def test_a_copied_spec_that_was_changed_fails_and_cannot_be_resumed(self):
        self.act(builder='write(os.environ["WHETSTONE_BUILD_SPEC"] + "/specs/design/7-demo/plan.md", "x")\n' + WORK)
        report = self.go(status="failed", step="lane")
        self.assertIn("copy of the spec", report["stderr"][0])
        self.stops(1, "resume", said=["no longer the one", f"delete `{self.folder}`"])

    def test_a_root_cause_agent_that_writes_fails_whatever_it_rules(self):
        ignored = 'write(".claude/settings.local.json", "{}")\n'
        self.write(self.root / ".gitignore", "*.local.json\n")
        self.commit()
        self.publish()
        for act, said in (('write("src/refund.py", "mine\\n")\n', "changed while the root-cause agent read it"),
                          ('write("new.py", "mine\\n")\n', "changed while"), (ignored, "settings.local.json"),
                          (agent_git("branch", "other"), "refs/heads/other")):
            with self.subTest(said=said):
                self.act(root_cause=act + ruling("AT_CAUSE"))
                report = self.go(status="failed", step="root-cause")
                self.assertIn(said, report["stderr"][0])
                self.assertFalse({"commit", "root_cause"} & report.keys())
                self.untouched()
                self.again()


class CutOff(Case):
    def started(self, then="time.sleep(120)", hangup=signal.SIG_DFL):
        """A build whose builder wrote a file and goes on, started with `hangup` for SIGHUP, whatever these tests run
        under; its process and the agent's."""
        mark = self.tmp / "mark"
        self.act(builder=f'write("src/half.py", "half\\n"); write({str(mark)!r}, str(os.getpid()))\n{then}\n')
        run = subprocess.Popen([*PY, SCRIPT, "start", FEATURE, "US1"], cwd=self.root, env=self.env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               preexec_fn=lambda: (signal.signal(signal.SIGHUP, hangup),
                                                   signal.signal(signal.SIGINT, signal.default_int_handler)))
        self.addCleanup(run.communicate)
        self.addCleanup(run.kill)
        self.wait(lambda: mark.exists() and mark.read_text())
        agent = int(mark.read_text())
        self.addCleanup(lambda: self.alive(agent) and os.kill(agent, signal.SIGKILL))
        return run, agent

    @staticmethod
    def alive(pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False

    def sees(self, pid):
        """A builder that does its work, and whether `pid` still ran when it began, for `gone` to ask."""
        self.act(builder=f"""
try:
    state = Path("/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
except OSError:
    state = "gone"
write({str(self.tmp / 'seen')!r}, state)
""" + WORK)

    def gone(self):
        """The leftover had ended before the new builder began, not only before the run was over."""
        self.assertIn((self.tmp / "seen").read_text(), ("gone", "Z"))

    def resumes(self, pid=2 ** 30):
        report = self.go("status", status="running", step="builder")
        self.assertIn("cut off", report["stderr"][0])
        self.stops(1, "start", said=["already, `running`", "resume"])
        self.sees(pid)
        self.go("resume")
        self.gone()
        self.assertIn("cut off", self.calls("builder")[1]["args"][1])
        self.assertIn("src/half.py", git(self.clone, "show", "--stat", "--format=", "HEAD"))

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_a_build_whose_agent_outlived_it_says_so_and_a_resume_ends_that_first(self):
        run, agent = self.started()
        self.assertNotIn("stderr", self.go("status", status="running", step="builder"))
        said = self.stops(1, "start", said=["already, `running`", "wait", f"{self.folder}/lock"])
        said += self.stops(1, "start", said=["is going on", "wait"], feature="7-other")
        (self.folder / "build.json").rename(self.tmp / "record")
        for action in ("start", "status", "resume", "accept"):
            said += self.stops(1, action, said=["is going on", "wait"])
        (self.tmp / "record").rename(self.folder / "build.json")
        self.assertNotIn("delete", said)  # the agent would go on writing in the new build's clone
        self.stops(1, "resume", said=["is going on"])
        run.kill()
        run.wait()
        self.assertTrue(self.alive(agent))
        report = self.go("status", status="running", step="builder")
        said = self.stops(1, "start", said=["was cut off", f"still runs (process {agent})", "build.py resume"])
        (self.folder / "build.json").rename(self.tmp / "record")
        for action in ("start", "status", "resume", "accept"):
            said += self.stops(1, action, said=[f"still runs in `{self.folder}` (process {agent})"])
        (self.tmp / "record").rename(self.folder / "build.json")
        for line in (*report["stderr"], said):
            self.assertIn(f"still runs (process {agent})", line)
            self.assertNotIn("delete", line)
            self.assertNotIn("wait", line)
        self.assertTrue(self.alive(agent))  # nothing but a resume ends it
        self.resumes(agent)

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_an_agent_whose_environment_does_not_tell_is_found_by_the_lock_it_was_given(self):
        run, agent = self.started(
            "os.execve(sys.executable, [sys.executable, '-c', 'import time; time.sleep(120)'], {})")
        run.kill()
        run.wait()
        self.wait(lambda: Path(f"/proc/{agent}/environ").read_bytes() == b"")
        self.go("status", status="running", step="builder")
        self.assertIn(f"still runs (process {agent})", self.stops(1, "start", said=["was cut off"]))
        # And where no process can be asked what it has open, nothing starts beside it.
        with self.in_process(), mock.patch.object(build, "_left", return_value=[]), \
                mock.patch.object(build, "GRACE", 0):
            for action in (build.resume, build.accept):
                with self.assertRaisesRegex(
                        build.Stop, "cannot be ended: a process that holds `.*agents.lock`.*then run this"):
                    action(FEATURE, "US1")
        self.assertTrue(self.alive(agent))
        self.resumes(agent)

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_a_process_that_only_reads_the_storys_files_is_left_alone(self):
        """Also where the folder of the builds is a link: the lock an agent holds is known by what it is."""
        (self.tmp / "state").mkdir()
        (self.tmp / "way").symlink_to("state")
        self.env["XDG_STATE_HOME"] = str(self.tmp / "way")
        run, agent = self.started(
            "os.execve(sys.executable, [sys.executable, '-c', 'import time; time.sleep(120)'], {})")
        run.kill()
        run.wait()
        self.wait(lambda: Path(f"/proc/{agent}/environ").read_bytes() == b"")
        folder = next((self.tmp / "state/whetstone/build").glob("*/*"))
        reads = subprocess.Popen(["tail", "-f", folder / "agents.lock", folder / "build.json"],
                                 stdout=subprocess.DEVNULL)
        self.addCleanup(reads.wait)
        self.addCleanup(reads.kill)
        self.assertIn(f"still runs (process {agent})", self.stops(1, "start", said=["was cut off"]))
        self.resumes(agent)
        self.assertIsNone(reads.poll())

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_a_start_in_place_of_a_deleted_folder_ends_the_agent_that_worked_there(self):
        run, agent = self.started()
        run.kill()
        run.wait()
        self.go("status", status="running", step="builder")
        self.again()
        self.sees(agent)
        self.go()
        self.gone()

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_a_build_told_to_stop_ends_its_agent_first(self):
        for told in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(told=told):
                self.calls_log.unlink(missing_ok=True)
                (self.tmp / "mark").unlink(missing_ok=True)
                run, agent = self.started()
                run.send_signal(told)
                self.assertEqual(run.communicate(timeout=20), (b"", b""))
                self.assertEqual(run.returncode, 128 + told)
                self.assertFalse(self.alive(agent))
                self.resumes()
                self.again()

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_told_to_stop_twice_it_still_ends_an_agent_that_will_not(self):
        deaf = self.tmp / "deaf"
        run, agent = self.started("import signal\n"
                                  f"signal.signal(signal.SIGTERM, lambda *_: write({str(deaf)!r}, 'x'))\n"
                                  "write('src/ready.py', ''); end = time.monotonic() + 120\n"
                                  "while time.monotonic() < end: time.sleep(0.1)")
        clone = next((self.tmp / "state/whetstone/build").glob("*/7-*/clone"))
        self.wait((clone / "src/ready.py").exists)
        run.send_signal(signal.SIGTERM)
        self.wait(deaf.exists)
        run.send_signal(signal.SIGINT)
        self.assertEqual(run.communicate(timeout=30), (b"", b""))
        self.assertEqual(run.returncode, 128 + signal.SIGTERM)
        self.assertFalse(self.alive(agent))

    def test_a_build_under_nohup_outlives_its_terminal(self):
        go = self.tmp / "go"
        run, _ = self.started(f"while not os.path.exists({str(go)!r}): time.sleep(0.05)\n{WORK}", signal.SIG_IGN)
        run.send_signal(signal.SIGHUP)
        go.touch()
        self.assertEqual(json.loads(run.communicate(timeout=60)[0])["status"], "built")

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_a_resume_ends_what_a_killed_run_left_before_it_goes_on(self):
        self.act(builder="import signal\nsubprocess.Popen(['sleep', '60'], start_new_session=True)\n"
                         "os.kill(os.getppid(), signal.SIGKILL)\n")
        done = self.build("start")
        self.assertEqual(done.returncode, -signal.SIGKILL)
        self.go("status", status="running", step="builder")
        left = build._left(self.folder)
        self.assertEqual(len(left), 1)
        self.sees(left[0])
        self.go("resume")
        self.gone()


class Start(Case):
    def test_a_stop_while_the_folder_is_made_leaves_nothing(self):
        for where in ("create", "_fetch"):
            with self.subTest(where), self.in_process(), \
                    mock.patch.object(build.workspace, where, side_effect=SystemExit(143)):
                with self.assertRaises(SystemExit):
                    build.start(FEATURE, "US1", None)
                self.assertEqual(self.builds(), [])

    def test_a_second_start_at_the_same_moment_leaves_the_first_ones_build(self):
        report = self.go()
        with self.in_process(), mock.patch.object(build, "_folder", side_effect=[None, self.folder]):
            with self.assertRaisesRegex(build.Stop, "has a build already, `built`"):
                build.start(FEATURE, "US1", None)
        self.assertEqual(self.builds(), [PLACE])
        self.assertEqual(self.go("status"), report)

    def test_a_record_that_could_not_be_written_leaves_the_one_before(self):
        self.go()
        with mock.patch("os.replace", side_effect=OSError("No space left on device")), self.assertRaises(OSError):
            build._save(self.folder, {"status": "failed"})
        self.go("status")

    def test_us1_is_not_us10(self):
        self.go()
        self.folder.rename(self.folder.with_name("7-us10"))
        for action in ("status", "resume", "accept"):
            self.stops(1, action, said=["there is no build of US1"])

    def test_a_state_folder_that_cannot_be_made_is_one_line_with_its_next_step(self):
        self.write(self.tmp / "file", "")
        self.env["XDG_STATE_HOME"] = str(self.tmp / "file")
        self.assertEqual(len(self.stops(2, "start", said=["the build could not run"]).splitlines()), 1)

    def test_a_value_in_a_prompt_is_not_filled_in_itself(self):
        values = {"story": "US1", "title": "{tasks}", "tasks": "T1"}
        self.assertIn('US1, "{tasks}"', build._filled("builder", values))

    def test_what_cannot_start_leaves_no_folder_behind(self):
        key, path = self.env["TYPESAFE_API_KEY"], self.env["PATH"]
        self.stops(2, "start", "--base", "nowhere", said=["`nowhere` is no commit", "--base"])
        self.stops(2, "start", "--base", "", said=["`` is no commit", "--base"])  # as an unset variable gives it
        self.stops(1, "start", said=["no such story", "US1, US2"], name="US9")
        self.stops(2, "start", said=["is named `US<n>`"], name="../US1")
        self.stops(2, "start", said=["is not a feature"], feature="../7-demo")
        self.env["TYPESAFE_API_KEY"] = ""
        self.env["PATH"] = os.pathsep.join(p for p in path.split(os.pathsep) if not Path(p, "claude").exists())
        self.stops(1, "start", said=["TYPESAFE_API_KEY", "no `claude` on PATH"])
        self.env.update(TYPESAFE_API_KEY=key, PATH=path)
        self.write(self.tmp / "gitconfig", "")
        self.stops(2, "start", said=["user.name"])
        self.assertEqual((self.builds(), self.calls()), ([], []))

    def test_a_base_without_the_signed_spec_says_where_the_spec_is_read(self):
        self.write(self.intent / "spec.md", "changed\n")
        self.commit()
        self.publish()
        self.stops(1, "start", said=["differs from what FREEZE signed", "the spec is read at the build's base"])
        self.assertEqual(self.builds(), [])
        self.go("start", "--base", "HEAD~1")

    def test_with_no_default_branch_of_origin_a_base_is_asked_for(self):
        git(self.root, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self.stops(2, "start", said=["refs/remotes/origin/HEAD", "--base"])

    def test_a_story_has_one_build_whatever_its_title_and_its_feature(self):
        self.go()
        self.edit("plan.md", TITLE, "Another title")
        self.publish()
        self.stops(1, "start", said=["already, `built`"])
        for action in ("start", "status", "resume", "accept"):
            said = self.stops(1, action, said=["another feature of the same issue"], feature="7-other")
            self.assertNotIn("bring", said)
        self.stops(1, "status", said=["there is no build of US2"], name="US2")
        self.assertEqual(self.builds(), [PLACE])

    def test_a_folder_that_holds_no_build_is_named_to_be_deleted(self):
        self.go()
        whole = (self.folder / "build.json").read_text()
        (self.folder / "build.json").write_text("{")
        for action in ("start", "resume"):
            self.stops(2, action, said=["cannot be read", f"delete `{self.folder}`"])
        for change in ({"schema": "whetstone.build/0"}, {"status": None}, {"feature": None}, {"snapshot": None},
                       {"commit": None}, {"status": "paused"}):
            with self.subTest(change):
                (self.folder / "build.json").write_text(whole)
                self.record(**change)
                for action in ("start", "resume", "accept", "status"):
                    self.stops(2, action, said=["cannot be read", *change, f"delete `{self.folder}`"])

    def test_a_record_that_is_only_unreadable_is_not_named_to_be_deleted(self):
        if os.geteuid() == 0:
            self.skipTest("root reads every file")
        self.go()
        (self.folder / "build.json").chmod(0)
        for action in ("start", "resume", "accept", "status"):
            self.assertNotIn("delete", self.stops(2, action, said=["cannot be read", "make it readable"]))

    def test_it_starts_only_from_the_projects_top_level(self):
        inner = self.root / "src"
        shutil.copytree(self.root / ".specify", inner / ".specify")
        done = subprocess.run([*PY, SCRIPT, "start", FEATURE, "US1"], cwd=inner, env=self.env, capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("top level", done.stderr)
        self.assertEqual(self.builds(), [])

    def test_the_folders_are_the_persons_alone(self):
        self.go()
        for folder in (self.folder, *self.folder.iterdir(), *list(self.folder.parents)[:3]):
            if folder.is_dir() and folder.name != "spec":
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700, folder)

    def test_without_the_planner_it_names_the_install(self):
        alone = self.tmp / "alone" / "whetstone-build"
        shutil.copytree(BUILD_EXTENSION, alone)
        done = subprocess.run([*PY, str(alone / "scripts/build.py"), "status", FEATURE, "US1"], capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("Next step: install the planner", done.stderr)


    def test_a_name_that_is_a_branch_and_a_tag_is_asked_for_in_full(self):
        git(self.code, "branch", "rel")
        self.write(self.code / "src/else.py", "x\n")
        self.commit(self.code)
        git(self.code, "tag", "rel")
        # Also where git itself would not say so.
        for warns in ("true", "false"):
            git(self.code, "config", "core.warnAmbiguousRefs", warns)
            for name in ("rel", "rel~0", "rel^{commit}", "rel@{0}"):
                self.stops(2, "start", "--base", name, said=["`rel` is the name of more than one",
                                                                      "in full: `refs/heads/rel` or `refs/tags/rel`"])
        self.assertEqual(self.builds(), [])
        report = self.go("start", "--base", "refs/heads/rel")
        self.assertEqual((report["base_ref"], report["base"]),
                         ("refs/heads/rel", git(self.code, "rev-parse", "HEAD~1")))

    def test_spec_files_that_are_not_committed_as_they_are_here_are_told(self):
        with open(self.design / "plan.md", "a") as plan:
            plan.write("\nAnother line.\n")
        self.write(self.intent / "more.md", "x\n")
        (self.intent / "spec.md").unlink()  # one that is only missing: the checkout may be on a branch without specs
        with open(self.tmp / "gitconfig", "a") as config:  # what their git calls unchanged is
            config.write("[core]\n\tautocrlf = true\n")
        tasks = self.design / "tasks.md"
        tasks.write_bytes(tasks.read_bytes().replace(b"\n", b"\r\n"))
        for action in ("start", "status"):
            said = self.go(action)["stderr"]
            self.assertEqual(len(said), 1)
            self.assertIn(f"`specs/design/{FEATURE}/plan.md`, `specs/intent/{FEATURE}/more.md`. Next step:", said[0])

    def test_what_killed_starts_left_is_taken_away_and_what_another_makes_is_not(self):
        self.go()
        self.again()
        home = self.folder.parent
        for name, age, held in (("old", 2, False), ("new", 0, False), ("slow", 2, True)):
            (home / f".new-{name}").mkdir()
            lock = open(home / f".new-{name}/lock", "a")
            self.addCleanup(lock.close)
            if held:
                fcntl.flock(lock, fcntl.LOCK_EX)
            then = time.time() - age * 3600
            os.utime(home / f".new-{name}", (then, then))
        self.go()
        self.assertEqual(self.builds(), [".new-new", ".new-slow", PLACE])


class Resume(Case):
    def setUp(self):
        super().setUp()
        self.act(builder=BLOCKED)
        self.go(status="blocked")
        self.act(builder=WORK)

    def test_a_spec_changed_since_the_start_is_refused(self):
        self.edit("plan.md", "A refund flips its order.", "A refund marks its order.")
        self.publish()
        self.stops(1, "resume", said=["no longer the one", f"delete `{self.folder}`"])
        self.assertEqual(len(self.calls()), 1)

    def test_it_needs_what_a_start_needs(self):
        self.env["TYPESAFE_API_KEY"] = ""
        self.stops(1, "resume", said=["TYPESAFE_API_KEY"])
        self.assertEqual(len(self.calls()), 1)

    def test_a_base_that_moved_on_with_the_same_spec_goes_on_from_the_old_one(self):
        base = git(self.root, "rev-parse", "HEAD")
        self.write(self.root / "src/else.py", "x\n")
        self.commit()
        self.publish()
        self.assertEqual(self.go("resume")["base"], base)


class ResumeFromABase(Case):
    """In a repository the spec is read at the base, which may be gone, or another commit, by the time of a resume."""

    def blocked(self, base):
        self.act(builder=BLOCKED)
        self.go("start", "--base", base, status="blocked")
        self.act(builder=WORK)

    def without_specs(self):
        """The person's checkout is on a branch that has no specs."""
        git(self.root, "switch", "-q", "-c", "other")
        git(self.root, "rm", "-rq", "specs")
        self.commit()

    def test_a_base_branch_that_was_deleted_does_not_stop_it(self):
        git(self.root, "branch", "specs-pr")
        self.blocked("specs-pr")
        git(self.root, "branch", "-D", "specs-pr")
        for action in ("resume", "status"):
            self.assertIn("could not be seen: `refs/heads/specs-pr`, where it was read, is gone",
                          "\n".join(self.go(action)["stderr"]))

    def test_what_was_to_know_of_one_run_is_not_said_of_the_next(self):
        git(self.root, "branch", "specs-pr")
        self.blocked("specs-pr")
        at = git(self.root, "rev-parse", "specs-pr")
        git(self.root, "branch", "-D", "specs-pr")
        self.act(builder=BLOCKED)
        self.assertEqual(len(self.go("resume", status="blocked")["stderr"]), 1)
        git(self.root, "branch", "specs-pr", at)
        self.act(builder=WORK)
        self.assertNotIn("stderr", self.go("resume"))

    def test_a_base_branch_that_no_longer_holds_the_spec_does_not_stop_it(self):
        self.blocked("main")
        git(self.root, "rm", "-rq", "specs")
        self.commit()
        self.assertIn("could not be seen: `refs/heads/main`, where it was read, no longer holds it",
                      "\n".join(self.go("resume")["stderr"]))

    def test_a_base_branch_whose_commit_cannot_be_read_is_not_one_that_is_gone(self):
        self.blocked("main")
        self.edit("plan.md", "A refund flips its order.", "A refund marks its order.")
        lost = git(self.root, "rev-parse", "HEAD")
        git(self.root, "tag", "-a", "v1", "-m", "v1")
        (self.root / ".git/objects" / lost[:2] / lost[2:]).unlink()
        self.stops(2, "resume", said=[f"could not read `{lost}`, which `refs/heads/main` names"])
        self.assertEqual(len(self.calls()), 1)
        with self.in_process(), self.assertRaisesRegex(build.freeze.Stop, "which `refs/tags/v1` names"):
            build.freeze._commit(".", "refs/tags/v1")  # the tag itself is there

    def test_a_detached_head_is_the_commit_it_was_at_the_start(self):
        git(self.root, "switch", "-q", "--detach")
        self.blocked("HEAD")
        self.edit("plan.md", "A refund flips its order.", "A refund marks its order.")
        self.assertNotIn("stderr", self.go("resume"))

    def test_one_tier_gone_or_a_changed_spec_on_the_base_branch_stops_it(self):
        self.blocked("HEAD")
        self.without_specs()
        git(self.root, "switch", "-q", "main")
        git(self.root, "rm", "-rq", f"specs/design/{FEATURE}")
        self.commit()
        self.stops(1, "resume", said=["no longer the one", f"delete `{self.folder}`"])

    def test_a_changed_spec_a_partial_clone_has_not_fetched_is_told_as_changed(self):
        away = self.tmp / "upstream"
        self.root.rename(away)
        for n, kind in enumerate(("blob:none", "tree:0")):
            with self.subTest(kind=kind):
                behind_a_filter(self, away, kind)
                os.chdir(self.root)
                self.act(builder=BLOCKED)
                self.go(status="blocked")
                with open(away / f"specs/design/{FEATURE}/plan.md", "a") as plan:
                    plan.write("\nAnother line.\n")
                self.commit(away)
                subprocess.run(["git", "-C", str(self.root), "fetch", "-q"], check=True, env=self.env,
                               capture_output=True)
                self.stops(1, "resume", said=["no longer the one", f"delete `{self.folder}`"])
                self.again()
                self.root.rename(self.tmp / f"done-{n}")

    def test_adrs_changed_since_the_sign_off_are_fetched_as_they_were_signed(self):
        away = self.tmp / "upstream"
        self.write(self.root / ADR, "# Store, as it is now\n")
        self.commit()
        self.root.rename(away)
        for n, kind in enumerate(("blob:none", "tree:0")):
            with self.subTest(kind=kind):
                behind_a_filter(self, away, kind)
                os.chdir(self.root)
                self.go()
                self.again()
                # Once it has them, nothing else of that commit is asked for.
                away.rename(self.tmp / "gone")
                self.go()
                self.again()
                (self.tmp / "gone").rename(away)
                self.root.rename(self.tmp / f"done-{n}")

    def test_files_changed_since_the_sign_off_are_not_fetched_as_they_were_then(self):
        away = self.tmp / "upstream"
        self.write(self.root / "src/app.py", "x = 1\n")
        self.commit()
        self.sign()
        self.commit()
        self.write(self.root / "src/app.py", "x = 2\n")
        self.commit()
        self.root.rename(away)
        behind_a_filter(self, away, "blob:none")
        os.chdir(self.root)
        away.rename(self.tmp / "gone")
        self.go()

    def test_a_ref_that_moved_on_without_the_spec_asks_no_remote(self):
        away = self.tmp / "upstream"
        self.root.rename(away)
        behind_a_filter(self, away, "blob:none")
        os.chdir(self.root)
        self.act(builder=BLOCKED)
        self.go(status="blocked")
        git(away, "rm", "-rq", "specs")
        self.write(away / "src/else.py", "x\n")
        self.commit(away)
        subprocess.run(["git", "-C", str(self.root), "fetch", "-q"], check=True, env=self.env, capture_output=True)
        away.rename(self.tmp / "gone")
        self.act(builder=WORK)
        self.go("resume")

    def test_head_is_the_branch_it_was_at_the_start(self):
        self.blocked("HEAD")
        self.without_specs()
        self.write(self.root / f"specs/design/{FEATURE}/plan.md", "another\n")
        self.commit()
        self.go("resume")

    def test_a_ref_counted_from_head_is_the_commit_it_was_at_the_start(self):
        self.write(self.root / "src/else.py", "x\n")
        self.commit()
        self.blocked("HEAD~1")
        self.edit("plan.md", "A refund flips its order.", "A refund marks its order.")
        self.write(self.root / "src/else.py", "y\n")
        self.commit()
        self.go("resume")


class ResumeInAHarness(Resume):
    harness = True

    def test_a_branch_switched_while_the_build_starts_is_not_taken_for_the_specs(self):
        self.again()
        create = build.workspace.create

        def meanwhile(*args):
            git(self.root, "switch", "-q", "-c", "other")
            return create(*args)
        self.act(builder=BLOCKED)
        with self.in_process(), mock.patch.object(build.workspace, "create", side_effect=meanwhile):
            report = build.start(FEATURE, "US1", None)
        self.assertEqual((report["status"], report["spec_ref"]), ("blocked", "refs/heads/main"))
        self.edit("plan.md", "A refund flips its order.", "A refund marks its order.")
        self.act(builder=WORK)
        self.go("resume")

    def test_another_branch_of_the_harness_checked_out_does_not_stop_it(self):
        git(self.root, "switch", "-q", "-c", "other")
        self.edit("plan.md", "A refund flips its order.", "A refund marks its order.")
        self.go("resume")

    def test_a_base_that_moved_on_with_the_same_spec_goes_on_from_the_old_one(self):
        base = git(self.code, "rev-parse", "HEAD")
        self.write(self.code / "src/else.py", "x\n")
        self.commit(self.code)
        self.publish()
        self.assertEqual(self.go("resume")["base"], base)


class Verdict(unittest.TestCase):
    def test_only_one_object_with_a_known_verdict_and_a_reason_counts(self):
        good = '{"verdict": "AT_CAUSE", "why": " x "}'
        for said in (good, f"\n{good}\n", f"```json\n{good}\n```", f"```\n{good}\n```\n"):
            self.assertEqual(build._verdict(said), {"verdict": "AT_CAUSE", "why": "x"})
        for said in ("", "AT_CAUSE", f"Here it is: {good}", f"{good}\n{good}", f"[{good}]", '{"verdict": "AT_CAUSE"}',
                     '{"verdict": "FINE", "why": "x"}', '{"verdict": ["AT_CAUSE"], "why": "x"}',
                     '{"verdict": "AT_CAUSE", "why": " "}', f"```json\n{good}\n```\n```json\n{good}\n```"):
            self.assertIsNone(build._verdict(said), said)


if __name__ == "__main__":
    unittest.main()

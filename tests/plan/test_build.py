"""build.py against a throwaway project, a repository or a harness, with the planner and the builder installed in it as
the bundle installs them, and a signed and designed feature committed.

No test runs the real agent or reaches the network. The stand-in `claude` keeps its arguments and its environment, runs
the gate's hook at its prompt as Claude Code does, then does what the test wrote for that agent: Python run in the
clone, which sets what the agent answers. Builds live under an XDG_STATE_HOME of the test's own.
"""
import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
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

    def untouched(self):
        """Nothing was committed on the story's branch."""
        self.assertEqual(git(self.clone, "rev-parse", "HEAD"), git(self.code, "rev-parse", "origin/HEAD"))


def everything(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file() and not p.is_symlink()}


class ToBuilt(Case):
    def test_a_story_is_built_in_a_clone_of_its_own_and_fetched_with_the_command_it_gives(self):
        self.write(self.code / "src/open.py", "the person's own work\n")
        before = everything(self.root)
        report = self.go()
        self.assertEqual(everything(self.root), before)
        base = git(self.code, "rev-parse", "HEAD")
        self.assertEqual({k: report[k] for k in ("feature", "story", "branch", "base", "root_cause")}, {
            "feature": FEATURE, "story": "US1", "branch": BRANCH, "base": base,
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
        self.stops(1, "accept", said=["is `built`"])
        self.stops(1, "start", said=["already, `built`", report["bring"], "delete that folder"])

    def bring(self, report):
        return subprocess.run(report["bring"], shell=True, cwd=self.root, env=self.env, capture_output=True, text=True)

    def test_what_is_brought_over_is_the_commit_that_was_checked_wherever_the_branch_is_by_then(self):
        report = self.go()
        git(self.clone, "commit", "-q", "--allow-empty", "-m", "by a process that was left")
        self.assertNotEqual(git(self.clone, "rev-parse", BRANCH), report["commit"])
        self.assertEqual(self.bring(report).returncode, 0)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), report["commit"])

    def test_a_branch_left_from_an_earlier_build_is_told_with_how_to_make_way(self):
        first = self.go()
        self.assertNotIn("stderr", first)
        self.assertEqual(self.bring(first).returncode, 0)
        git(self.code, "switch", "-q", BRANCH)
        git(self.code, "commit", "-q", "--allow-empty", "-m", "the person's own, on top")
        self.assertNotIn("stderr", self.go("status"))
        self.again()
        self.act(builder='write("src/refund.py", "another\\n")\n' + DONE)
        git(self.code, "switch", "-q", "-")
        report = self.go()
        self.assertEqual(len(report["stderr"]), 1)
        # Refused, and git keeps the commit it had fetched by then: that alone is no branch brought over.
        self.assertNotEqual(self.bring(report).returncode, 0)
        git(self.code, "cat-file", "-e", report["commit"])
        self.assertEqual(self.go("status")["stderr"], report["stderr"])
        git(self.code, "switch", "-q", BRANCH)
        self.assertNotEqual(self.bring(report).returncode, 0)
        self.stops(1, "start", said=[report["stderr"][0]])
        self.stops(1, "resume", said=[report["stderr"][0]])
        rename = re.search(r"`(git .*branch -m .*) <another name>`", report["stderr"][0])[1]
        subprocess.run(f"{rename} earlier", shell=True, check=True, cwd=self.root, env=self.env)
        self.assertEqual(self.bring(report).returncode, 0)
        self.assertEqual(git(self.code, "rev-parse", BRANCH), report["commit"])
        self.assertNotIn("stderr", self.go("status"))

    def test_a_branch_the_person_reworked_or_one_at_the_base_is_not_in_the_way(self):
        git(self.code, "branch", BRANCH)
        report = self.go()
        self.assertNotIn("stderr", report)
        self.assertEqual(self.bring(report).returncode, 0)
        git(self.code, "switch", "-q", BRANCH)
        git(self.code, "commit", "-q", "--amend", "-m", "reworded")
        self.assertNotIn("stderr", self.go("status"))
        self.assertNotIn("rename", self.stops(1, "start", said=["already, `built`"]))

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


class Committed(Case):
    def test_a_base_the_repository_no_longer_has_is_told_since_bring_would_say_nothing(self):
        main = git(self.code, "rev-parse", "HEAD")
        git(self.code, "switch", "-q", "-c", "later")
        self.write(self.code / "src/later.py", "x\n")
        self.commit(self.code)
        base = git(self.code, "rev-parse", "HEAD")
        report = self.go("start", "--base", "later")
        self.assertNotIn("stderr", report)
        git(self.code, "switch", "-q", "main")
        git(self.code, "branch", "-D", "later")
        git(self.code, "update-ref", "refs/remotes/origin/main", main)
        git(self.code, "reflog", "expire", "--expire=now", "--all")
        git(self.code, "gc", "-q", "--prune=now")
        self.assertIn(f"no longer has this build's base, `{base}`", self.go("status")["stderr"][0])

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
                hooks = json.loads(json.dumps(drive.HOOKS).replace(
                    str(EXTENSION), str(self.root / ".specify/extensions/whetstone-plan")))
                self.assertEqual(settings, {
                    "disableAllHooks": False, "hooks": hooks, "disableAutoMode": "disable", "permissions": {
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
        gone = {"LINEAR_API_KEY", "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
                "SSH_AUTH_SOCK", "SPECKIT_INTEGRATION_CLAUDE_EXTRA_ARGS", "GIT_DIR_OF_MINE"}
        self.env.update(dict.fromkeys(gone, "secret"), KEPT="yes", GIT_SSH_COMMAND="ssh -i key")
        self.go()
        for call in self.calls():
            with self.subTest(call["agent"]):
                env = call["env"]
                self.assertFalse([k for k, v in env.items() if v == "secret" or k in gone])
                given = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
                         "GIT_SSH_COMMAND": "false", "GIT_AUTHOR_NAME": "Whetstone builder",
                         "GIT_AUTHOR_EMAIL": "builder@whetstone.invalid", "GIT_COMMITTER_NAME": "Whetstone builder",
                         "GIT_COMMITTER_EMAIL": "builder@whetstone.invalid"}
                self.assertEqual({k: v for k, v in env.items() if k.startswith("GIT_")}, given)
                self.assertEqual({k: env[k] for k in ("TMPDIR", "SPECIFY_FEATURE_DIRECTORY", "WHETSTONE_BUILD_CLONE",
                                                      "WHETSTONE_BUILD_SPEC", "TYPESAFE_API_KEY", "KEPT", "HUSKY")}, {
                    "TMPDIR": str(self.folder / "tmp"), "SPECIFY_FEATURE_DIRECTORY": f"specs/design/{FEATURE}",
                    "WHETSTONE_BUILD_CLONE": str(self.clone), "WHETSTONE_BUILD_SPEC": str(self.folder / "spec"),
                    "TYPESAFE_API_KEY": "test-key", "KEPT": "yes", "HUSKY": "0"})
                gh = Path(env["GH_CONFIG_DIR"])
                self.assertEqual(gh.parent, self.folder / "runs/1")  # not where the builder may write
                self.assertEqual(list(gh.iterdir()), [])
                self.assertRegex(env["WHETSTONE_GATE_RUN"], r"^[0-9a-f]{32}$")

    def test_the_prompts_name_the_story_and_the_folders_and_leave_no_placeholder(self):
        self.go()
        builder, root_cause = (self.calls(agent)[0]["args"][1] for agent in ("builder", "root-cause"))
        for prompt in (builder, root_cause):
            for said in (TITLE, "US1", "T001", str(self.clone), f"{self.folder}/spec/specs/intent/{FEATURE}/",
                         f"{self.folder}/spec/specs/design/{FEATURE}/", f"{self.folder}/tmp"):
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

    def test_each_agent_gets_an_empty_gh_configuration_of_its_own(self):
        self.act(builder='write(os.environ["GH_CONFIG_DIR"] + "/hosts.yml", "a login")\n' + WORK,
                 root_cause='assert not os.listdir(os.environ["GH_CONFIG_DIR"])\n' + ruling("AT_CAUSE"))
        self.go()

    def test_a_scratch_folder_the_builder_took_away_or_replaced_is_made_anew_and_nothing_outside_is_touched(self):
        away = self.tmp / "away"
        self.write(away / "gh/hosts.yml", "the person's login\n")
        tmp = "import shutil\ntmp = os.environ['TMPDIR']\nshutil.rmtree(tmp)\n"
        for how in ("", f"os.symlink({str(away)!r}, tmp)\n", "write(tmp, 'a file')\n"):
            with self.subTest(how=how):
                self.act(builder=tmp + how + WORK, root_cause='write(os.environ["TMPDIR"] + "/note", "x")\n'
                         + ruling("AT_CAUSE"))
                self.go()
                self.assertEqual(everything(away), {"gh/hosts.yml": b"the person's login\n"})
                self.assertTrue((self.folder / "tmp/note").is_file())
                self.assertEqual(stat.S_IMODE((self.folder / "tmp").lstat().st_mode), 0o700)
                self.again()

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
                self.assertEqual(told.count("</last-run>"), 1)
                self.again()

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
        for act, said in ((WORK + "said = 'All good.\\nOutcome: done'\n", "does not start with"),
                          (WORK + "said = 'Outcome: doneish'\n", "does not start with"),
                          (DONE, "nothing in the clone differs")):
            with self.subTest(said=said):
                self.act(builder=act)
                report = self.go(status="failed", step="builder")
                self.assertIn(said, report["stderr"][0])
                self.assertIn("answer", report)
                self.again()

    def test_a_root_cause_answer_that_is_not_the_object_fails_and_a_resume_builds(self):
        self.act(root_cause="said = 'AT_CAUSE'\n")
        report = self.go(status="failed", step="root-cause")
        self.assertIn("not the one JSON object", report["stderr"][0])
        self.untouched()
        self.act(root_cause="said = '```json\\n' + json.dumps({'verdict': 'AT_CAUSE', 'why': 'x'}) + '\\n```'\n")
        self.go("resume")
        self.assertIn("not the one JSON object", self.calls("builder")[1]["args"][1])

    def test_a_commit_that_fails_can_be_resumed(self):
        with self.in_process(), mock.patch.object(build.workspace, "commit", side_effect=build.Stop(2, "Next step: x")):
            report = build.start(FEATURE, "us1", None)
        self.assertEqual((report["status"], report["step"], report["stderr"]), ("failed", "commit", ["Next step: x"]))
        self.go("resume")

    def test_an_agent_that_runs_too_long_is_stopped_with_its_children(self):
        late = self.tmp / "late"
        self.act(builder=f"subprocess.Popen(['sh', '-c', 'sleep 3; touch {late}'])\ntime.sleep(60)\n")
        with self.in_process(), mock.patch.dict(build.TIME, {"builder": 1}):
            report = build.start(FEATURE, "US1", None)
        self.assertEqual((report["status"], report["step"]), ("failed", "builder"))
        self.assertIn("was stopped after", report["stderr"][0])
        time.sleep(3)
        self.assertFalse(late.exists())

    def test_what_an_agent_leaves_running_is_ended_with_it(self):
        """Also in a session of its own, where Claude Code starts every command."""
        for own in (False, True):
            with self.subTest(own=own):
                late = self.tmp / f"late-{own}"
                self.act(builder="subprocess.Popen(['sh', '-c', 'sleep 5; touch %s'], start_new_session=%s)\n%s"
                         % (late, own, WORK))
                self.go()
                self.assertFalse(late.exists())
                time.sleep(5)
                self.assertFalse(late.exists())
                self.again()

    def test_a_process_that_cannot_be_ended_fails_the_run(self):
        with self.in_process(), mock.patch.object(build, "_tagged", return_value=[2 ** 30]), \
                mock.patch.object(build, "GRACE", 0):
            report = build.start(FEATURE, "US1", None)
        self.assertEqual((report["status"], report["step"]), ("failed", "builder"))
        self.assertIn(f"cannot be ended: {2 ** 30}. Next step:", report["stderr"][0])

    def test_where_there_is_no_proc_the_processes_are_read_from_ps(self):
        tag = "0" * 32
        rows = f"    7 sh -c x {build.gate.RUN_ENV}={tag} A=1\n   81 sh {build.gate.RUN_ENV}={'1' * 32}\n"
        with mock.patch.object(build.Path, "exists", return_value=False), \
                mock.patch.object(build.subprocess, "run", return_value=mock.Mock(stdout=rows.encode())):
            self.assertEqual(build._tagged(tag), [7])


class Accept(Case):
    def setUp(self):
        super().setUp()
        self.act(root_cause=ruling("AT_SYMPTOM"))
        self.go(status="held")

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
        self.untouched()
        self.assertEqual(json.loads(self.build("status").stdout)["status"], "held")

    def test_one_that_is_cut_off_before_its_record_can_be_run_again(self):
        with self.in_process(), mock.patch.object(build, "_save", side_effect=OSError("No space left on device")):
            self.assertRaises(OSError, build.accept, FEATURE, "us1")
        self.assertEqual(self.go("status", status="held")["status"], "held")
        self.go("accept")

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
    def started(self):
        """A build whose builder wrote a file and goes on; its process and the agent's."""
        mark = self.tmp / "mark"
        self.act(builder=f'write("src/half.py", "half\\n"); write({str(mark)!r}, str(os.getpid())); time.sleep(120)\n')
        run = subprocess.Popen([*PY, SCRIPT, "start", FEATURE, "US1"], cwd=self.root, env=self.env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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

    def resumes(self):
        report = self.go("status", status="running", step="builder")
        self.assertIn("cut off", report["stderr"][0])
        self.stops(1, "start", said=["already, `running`", "resume"])
        self.act(builder=WORK)
        self.go("resume")
        self.assertIn("cut off", self.calls("builder")[1]["args"][1])
        self.assertIn("src/half.py", git(self.clone, "show", "--stat", "--format=", "HEAD"))

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads /proc")
    def test_a_killed_build_still_holds_its_lock_while_its_agent_runs_and_is_resumed_after(self):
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
        self.stops(1, "resume", said=["is going on"])
        os.kill(agent, signal.SIGKILL)
        self.wait(lambda: not self.alive(agent))
        self.resumes()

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
    def test_a_resume_ends_what_a_killed_run_left_before_it_goes_on(self):
        self.act(builder="import signal\nsubprocess.Popen(['sleep', '60'], start_new_session=True)\n"
                         "os.kill(os.getppid(), signal.SIGKILL)\n")
        done = self.build("start")
        self.assertEqual(done.returncode, -signal.SIGKILL)
        self.go("status", status="running", step="builder")
        tag = json.loads((self.folder / "build.json").read_text())["gate_run"]
        self.assertEqual(len(build._tagged(tag)), 1)
        self.act(builder=WORK)
        self.go("resume")
        self.assertEqual(build._tagged(tag), [])


class Start(Case):
    def test_what_cannot_start_leaves_no_folder_behind(self):
        key, path = self.env["TYPESAFE_API_KEY"], self.env["PATH"]
        self.stops(2, "start", "--base", "nowhere", said=["`nowhere` is no commit", "--base"])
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
        self.assertEqual(self.builds(), [BRANCH])

    def test_a_folder_that_holds_no_build_is_named_to_be_deleted(self):
        self.go()
        whole = (self.folder / "build.json").read_text()
        (self.folder / "build.json").write_text("{")
        for action in ("start", "resume"):
            self.stops(2, action, said=["cannot be read", f"delete `{self.folder}`"])
        for change in ({"schema": "whetstone.build/0"}, {"status": None}, {"feature": None}, {"snapshot": None},
                       {"commit": None}):
            with self.subTest(change):
                (self.folder / "build.json").write_text(whole)
                self.record(**change)
                for action in ("start", "resume", "accept", "status"):
                    self.stops(2, action, said=["cannot be read", *change, f"delete `{self.folder}`"])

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
        self.go("resume")

    def test_a_base_branch_that_no_longer_holds_the_spec_does_not_stop_it(self):
        self.blocked("main")
        git(self.root, "rm", "-rq", "specs")
        self.commit()
        self.go("resume")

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
        for key in ("allowFilter", "allowAnySHA1InWant"):
            git(away, "config", f"uploadpack.{key}", "true")
        # A remote only the person's own configuration reaches.
        with open(self.tmp / "gitconfig", "a") as config:
            config.write(f'[url "file://{self.tmp}/"]\n\tinsteadOf = theirs:\n')
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", "theirs:upstream", str(self.root)], check=True,
                       env=self.env, capture_output=True)
        os.chdir(self.root)
        self.act(builder=BLOCKED)
        self.go(status="blocked")
        plan = away / f"specs/design/{FEATURE}/plan.md"
        plan.write_text(plan.read_text().replace("A refund flips its order.", "A refund marks its order."))
        self.commit(away)
        subprocess.run(["git", "-C", str(self.root), "fetch", "-q"], check=True, env=self.env, capture_output=True)
        self.stops(1, "resume", said=["no longer the one", f"delete `{self.folder}`"])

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

"""The lockdown's rules: the agents' flags (only the flags and settings keys Whetstone sets), the settings files
merged with them, and the removal of what a leaky sandbox let an agent create."""
import json
import os
import re
import shlex
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from paths import PY, REPO, SCRIPTS
import lockdown
from gitfixture import commit, init, tempdir

FLAGS_ONLY = ("--setting-sources project --permission-mode acceptEdits --no-session-persistence --strict-mcp-config "
              "--output-format json")


def flags(settings=None, before=FLAGS_ONLY, after="") -> str:
    """The flags Whetstone sets, with other inline settings or other flags."""
    s = lockdown.SETTINGS if settings is None else settings
    return f"{before} --settings {shlex.quote(json.dumps(s))} {after}".strip()


def settings(**changes) -> dict:
    """Whetstone's settings with keys changed: `a.b=value`, or None to delete one."""
    s = json.loads(lockdown.SETTINGS_JSON)
    for dotted, value in changes.items():
        *parents, last = dotted.split("__")
        node = s
        for p in parents:
            node = node.setdefault(p, {})
        if value is None:
            node.pop(last, None)
        else:
            node[last] = value
    return s


class Flags(unittest.TestCase):
    def errors(self, value):
        return lockdown.agent_flag_errors(value, executable="")

    def assertRefused(self, value, fragment):
        errors = self.errors(value)
        self.assertTrue(any(fragment in e for e in errors), errors)
        self.assertIn(lockdown.REEXPORT, errors[-1])  # every refusal names the flags to export

    def test_the_flags_whetstone_prints_pass(self):
        self.assertEqual(self.errors(lockdown.EXTRA_ARGS), [])

    def test_the_printed_flags_are_extra_args(self):
        out = subprocess.run([*PY, str(SCRIPTS / "lockdown.py"), "flags"], capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout, lockdown.EXTRA_ARGS + "\n")

    def test_the_readme_exports_the_printed_flags(self):
        """The flags name the pr-review-toolkit you installed, so the README has you export what `flags` prints."""
        readme = (REPO / "README.md").read_text()
        section = readme[readme.index("## Lock down Claude Code"):]
        self.assertIn(lockdown.REEXPORT, section)
        self.assertNotIn("cat <<'EOF'", section)

    def test_the_gate_runs_and_only_the_projects_settings_are_read(self):
        s = json.loads(lockdown.SETTINGS_JSON)
        self.assertIs(s["disableAllHooks"], False)
        gate = 'python3 -I -B "$CLAUDE_PROJECT_DIR"/.specify/extensions/whetstone-core/scripts/gate.py agent'
        self.assertEqual(s["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"], f"{gate} UserPromptSubmit")
        [pre] = s["hooks"]["PreToolUse"]
        self.assertEqual((pre["matcher"], pre["hooks"][0]["command"], pre["hooks"][0]["onFailure"]),
                         ("*", f"{gate} PreToolUse", "block"))
        self.assertIn("--setting-sources project", lockdown.EXTRA_ARGS)
        self.assertRefused(flags(before=FLAGS_ONLY.replace("--setting-sources project ", "")), "--setting-sources")
        self.assertRefused(flags(before=FLAGS_ONLY.replace("project", "user,project")), "--setting-sources")
        self.assertRefused(flags(settings(disableAllHooks=True)), "disableAllHooks to false")
        self.assertRefused(flags(settings(hooks={})), "hooks must be exactly the tool gate's")
        self.assertRefused(flags(settings(hooks__PreToolUse=[])), "hooks must be exactly the tool gate's")

    def test_pr_review_toolkit_is_the_one_plugin_enabled(self):
        for plugins in ({"pr-review-toolkit@claude-plugins-official": True},
                        {"pr-review-toolkit@anthropic-plugin-directory": True}):
            with self.subTest(plugins):
                self.assertEqual(self.errors(flags(settings(enabledPlugins=plugins))), [])
        for plugins in ({}, {"pr-review-toolkit@x": False}, {"other@x": True},
                        {"pr-review-toolkit@x": True, "other@x": True}):
            with self.subTest(plugins):
                self.assertRefused(flags(settings(enabledPlugins=plugins)), "enabledPlugins")

    def test_the_plugin_id_is_the_one_your_settings_enable(self):
        home = tempdir(self)
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        with mock.patch.dict(os.environ, {**env, "HOME": str(home)}, clear=True):
            self.assertEqual(lockdown.review_plugin(), lockdown.DEFAULT_PLUGIN)
            (home / ".claude").mkdir()
            (home / ".claude" / "settings.json").write_text(json.dumps(
                {"enabledPlugins": {"pr-review-toolkit@anthropic-plugin-directory": True, "x@y": True}}))
            self.assertEqual(lockdown.review_plugin(), "pr-review-toolkit@anthropic-plugin-directory")

    def test_the_settings_carry_the_disable_keys_and_the_deny_rules(self):
        s = json.loads(lockdown.SETTINGS_JSON)
        self.assertEqual(s["disableAutoMode"], "disable")
        self.assertEqual(s["permissions"]["disableBypassPermissionsMode"], "disable")
        for rule in ("Edit(./**)", "Edit(~/**)", "WebFetch(domain:*)", "WebSearch"):
            self.assertIn(rule, s["permissions"]["deny"])

    def test_the_0_9_0_flags_are_refused(self):
        old = flags({"sandbox": lockdown.SETTINGS["sandbox"], "disableAllHooks": True,
                     "claudeMdExcludes": ["**/CLAUDE.md", "**/CLAUDE.local.md"],
                     "permissions": {"allow": ["Edit(//tmp/whet.*/**)"], "deny": ["Edit(./**)"]}})
        self.assertRefused(old, "disableAutoMode")

    def test_the_permission_mode_is_required_once_and_must_be_accept_edits(self):
        without = FLAGS_ONLY.replace("--permission-mode acceptEdits ", "")
        cases = {"missing": flags(before=without),
                 "twice": flags(after="--permission-mode acceptEdits"),
                 "twice, as =": flags(after="--permission-mode=acceptEdits")}
        cases.update({mode: flags(before=FLAGS_ONLY.replace("acceptEdits", mode))
                      for mode in ("auto", "bypassPermissions", "default", "dontAsk", "plan")})
        for name, value in cases.items():
            with self.subTest(name):
                self.assertRefused(value, "--permission-mode acceptEdits exactly once")

    def test_session_persistence_off_and_strict_mcp_are_required(self):
        for flag in ("--no-session-persistence", "--strict-mcp-config"):
            with self.subTest(flag):
                self.assertRefused(flags(before=FLAGS_ONLY.replace(flag + " ", "")), f"must contain {flag}")

    def test_json_output_once(self):
        self.assertRefused(flags(before=FLAGS_ONLY.replace("json", "stream-json")), "--output-format json, once")
        self.assertRefused(flags(after="--output-format json"), "--output-format json, once")

    def test_exactly_one_inline_settings(self):
        self.assertRefused(FLAGS_ONLY, "exactly one --settings")
        self.assertRefused(flags(after="--settings '{}'"), "exactly one --settings")
        self.assertRefused(f"{FLAGS_ONLY} --settings .claude/settings.json", "inline JSON")

    def test_every_flag_whetstone_does_not_set_is_refused(self):
        for extra in ("--add-dir /", "--add-dir=/", "--allowedTools Edit", "--allowed-tools Edit", "--mcp-config x.json",
                      "--plugin-dir p", "--permission-prompt-tool mcp__x", "--verbose",
                      "-d", "--", "--dangerously-skip-permissions", "--allow-dangerously-skip-permissions",
                      "--dangerously-disable-sandbox"):
            with self.subTest(extra):
                flag = extra.split()[0].split("=")[0]
                self.assertRefused(flags(after=extra), f"contains {flag}")

    def test_a_stray_value_is_refused(self):
        self.assertRefused(flags(after="Edit"), "'Edit', which is not the value of a flag")

    def test_a_flag_without_a_value_or_with_one_it_does_not_take(self):
        self.assertRefused(flags() + " --permission-mode", "--permission-mode has no value")
        self.assertRefused(flags(before=FLAGS_ONLY + " --strict-mcp-config=false"), "takes no value")

    def test_the_mode_keys_are_required(self):
        self.assertRefused(flags(settings(disableAutoMode=None)), "disableAutoMode")
        self.assertRefused(flags(settings(disableAutoMode="true")), "disableAutoMode")
        self.assertRefused(flags(settings(permissions__disableBypassPermissionsMode=None)),
                           "disableBypassPermissionsMode")

    def test_the_deny_rules_are_required_and_more_are_accepted(self):
        for rule in lockdown.REQUIRED_DENY:
            with self.subTest(rule):
                deny = [d for d in lockdown.REQUIRED_DENY if d != rule]
                self.assertRefused(flags(settings(permissions__deny=deny)), rule)
        more = settings(permissions__deny=[*lockdown.REQUIRED_DENY, "Read(~/.ssh/**)"])
        self.assertEqual(self.errors(flags(more)), [])

    def test_the_allow_rule_is_exactly_the_tmpdir(self):
        self.assertRefused(flags(settings(permissions__allow=[lockdown.REQUIRED_ALLOW, "Edit(//tmp/**)"])),
                           "permissions.allow must be exactly")

    def test_every_settings_key_whetstone_does_not_set_is_refused(self):
        for key, value in (("permissions__defaultMode", "auto"), ("permissions__additionalDirectories", ["/"]),
                           ("permissions__ask", []), ("permissions__disableAutoMode", "disable"),
                           ("sandbox__filesystem", {"allowWrite": ["/"]}), ("sandbox__network", {"allowedDomains": ["*"]}),
                           ("sandbox__excludedCommands", ["git *"]), ("autoMode", {"allow": ["x"]}),
                           ("env", {"A": "1"}), ("defaultMode", "auto")):
            with self.subTest(key):
                self.assertRefused(flags(settings(**{key: value})),
                                   f"--settings {key.replace('__', '.')} is not a key Whetstone sets")

    def test_the_sandbox_keys_are_required(self):
        for key in lockdown.SETTINGS["sandbox"]:
            with self.subTest(key):
                self.assertTrue(self.errors(flags(settings(**{f"sandbox__{key}": None}))))

    def test_the_executable_override_is_refused(self):
        self.assertIn("SPECKIT_INTEGRATION_CLAUDE_EXECUTABLE is set",
                      lockdown.agent_flag_errors(lockdown.EXTRA_ARGS, executable="/bin/sh")[0])


class SettingsSources(unittest.TestCase):
    """The project's settings file, the one Claude Code merges with the inline settings, lists included: the keys that
    widen what agents may write or reach are refused there. Your own settings file and the local one are not read."""

    def setUp(self):
        self.home = tempdir(self)
        self.project = tempdir(self)
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        patcher = mock.patch.dict(os.environ, {**env, "HOME": str(self.home)}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        cwd = os.getcwd()
        os.chdir(self.project)
        self.addCleanup(os.chdir, cwd)

    def put(self, where: Path, doc, name="settings.json") -> Path:
        path = where / ".claude" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
        return path

    def test_no_file_and_harmless_keys_pass(self):
        self.assertEqual(lockdown.settings_source_errors(), [])
        self.put(self.project, {"model": "opus", "permissions": {"allow": ["Bash(npm test)", "Read(**)",
                                                                           lockdown.REQUIRED_ALLOW],
                                                                 "deny": ["Edit(./x)"], "defaultMode": "auto"},
                                "hooks": {"PreToolUse": []}, "disableAllHooks": True,
                                "sandbox": {"network": {"allowedDomains": ["github.com"]},
                                            "filesystem": {"denyRead": ["~/.ssh"]},
                                            "excludedCommands": []}})
        self.assertEqual(lockdown.settings_source_errors(), [])

    def test_each_widening_key_is_refused(self):
        cases = {"permissions.additionalDirectories": {"permissions": {"additionalDirectories": ["/srv"]}},
                 "sandbox.filesystem.allowWrite": {"sandbox": {"filesystem": {"allowWrite": ["~/.kube"]}}},
                 "sandbox.filesystem.disabled": {"sandbox": {"filesystem": {"disabled": True}}},
                 "sandbox.excludedCommands": {"sandbox": {"excludedCommands": ["docker *"]}},
                 "sandbox.network.allowAllUnixSockets": {"sandbox": {"network": {"allowAllUnixSockets": True}}},
                 "sandbox.network.httpProxyPort": {"sandbox": {"network": {"httpProxyPort": 8080}}},
                 "sandbox.network.allowUnixSockets": {"sandbox": {"network": {"allowUnixSockets": ["/run/d.sock"]}}},
                 "sandbox.network.allowLocalBinding": {"sandbox": {"network": {"allowLocalBinding": True}}},
                 "sandbox.enableWeakerNestedSandbox": {"sandbox": {"enableWeakerNestedSandbox": True}},
                 "sandbox.socatPath": {"sandbox": {"socatPath": "/tmp/socat"}},
                 "sandbox.someSettingAddedLater": {"sandbox": {"someSettingAddedLater": True}},
                 "sandbox.aProtectionAddedLater": {"sandbox": {"aProtectionAddedLater": False}}}
        for key, doc in cases.items():
            with self.subTest(key=key):
                path = self.put(self.project, doc)
                errors = lockdown.settings_source_errors()
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f".claude/settings.json sets {key}", errors[0])
                self.assertIn("remove it from that file", errors[0])
                path.unlink()

    def test_write_allow_rules_are_refused(self):
        for rule in ("Edit", "Edit(//opt/**)", "Write(~/x)", "NotebookEdit(./n.ipynb)", "Edit(./**)"):
            with self.subTest(rule):
                self.put(self.project, {"permissions": {"allow": [rule]}})
                errors = lockdown.settings_source_errors()
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f"allows {rule}", errors[0])

    def test_your_own_and_the_local_settings_files_are_not_read(self):
        """--setting-sources project: Claude Code reads neither, so neither can widen what the agents may do."""
        widening = {"permissions": {"allow": ["Write"]}, "sandbox": {"excludedCommands": ["*"]}}
        self.put(self.home, widening)
        self.put(self.project, widening, "settings.local.json")
        self.assertEqual(lockdown.settings_source_errors(), [])

    def test_an_unreadable_file_is_refused(self):
        self.put(self.project, "{not json")
        self.assertIn("cannot be read as JSON", lockdown.settings_source_errors()[0])


class Check(unittest.TestCase):
    """`lockdown.py check`, which the review skill runs before it starts a run: setup's own integrity check, and the
    settings files."""

    def run_check(self, project, home):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        return subprocess.run([*PY, str(SCRIPTS / "lockdown.py"), "check"], cwd=project, capture_output=True,
                              text=True, env={**env, "HOME": str(home)})

    def test_clean_then_not(self):
        project, home = init(tempdir(self) / "p"), tempdir(self)
        commit(project, "install", {".specify/x.txt": "x\n", ".gitignore": ".specify/workflows/runs/\n"})
        (project / ".specify" / "workflows" / "runs" / "r1").mkdir(parents=True)
        (project / ".specify" / "workflows" / "runs" / "r1" / "state.json").write_text("{}")
        done = self.run_check(project, home)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        (project / ".specify" / "stray.py").write_text("x\n")
        (project / ".claude").mkdir()
        (project / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Edit"]}}))
        done = self.run_check(project, home)
        self.assertEqual(done.returncode, 1)
        self.assertIn(".specify/stray.py", done.stdout)
        self.assertIn("allows Edit", done.stdout)

    def test_only_your_local_settings_file_may_be_there_uncommitted(self):
        """The planner's install writes it for your own sessions, and the agents do not read it. They read the
        project's, and nothing else is left out."""
        project, home = init(tempdir(self) / "p"), tempdir(self)
        commit(project, "install", {".claude/settings.json": "{}\n", ".specify/x.txt": "x\n"})
        local = project / ".claude" / "settings.local.json"
        local.write_text('{"hooks": {}}')
        done = self.run_check(project, home)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        for name in ("settings.json", "settings.local.json.bak", "settings.jsonx"):
            with self.subTest(name):
                path = project / ".claude" / name
                path.write_text('{"hooks": {}}')
                done = self.run_check(project, home)
                self.assertEqual(done.returncode, 1)
                self.assertIn(f".claude/{name}", done.stdout)
                subprocess.run(["git", "checkout", "-q", "--", ".claude/settings.json"], cwd=project, check=True)
                if name != "settings.json":
                    path.unlink()

    def test_usage(self):
        done = subprocess.run([*PY, str(SCRIPTS / "lockdown.py"), "nonsense"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)


class RemoveLeaked(unittest.TestCase):
    def test_removes_files_trees_and_links_never_their_targets(self):
        d = tempdir(self)
        outside = tempdir(self)
        (outside / "keep.txt").write_text("keep\n")
        (d / "file").write_text("x")
        (d / "tree" / "deep").mkdir(parents=True)
        (d / "tree" / "deep" / "f").write_text("x")
        (d / "tree" / "link-out").symlink_to(outside)
        (d / "dangling").symlink_to(d / "nowhere")
        (d / "dirlink").symlink_to(outside)
        (d / "filelink").symlink_to(outside / "keep.txt")
        leaked = [str(d / n) for n in ("file", "tree", "dangling", "dirlink", "filelink", "absent")]
        lockdown.remove_leaked(leaked)
        self.assertEqual(sorted(p.name for p in d.iterdir()), [])
        self.assertEqual((outside / "keep.txt").read_text(), "keep\n")


if __name__ == "__main__":
    unittest.main()

"""workspace.py: the clone a builder works in, what is seen of its git state and its changes, and the commit.

Each case makes a clone from a throwaway repository and changes it as an agent could: the limits are tried with what
would hide a change from a plain `git status`.
"""
import contextlib
import hashlib
import json
import os
import stat
import subprocess
import tempfile
import unittest
import unittest.mock
import zlib
from pathlib import Path

import paths  # noqa: F401  puts the scripts on the path

import workspace

BRANCH = "7-us1-demo"
ADRS = ["docs/adr"]
WHO = ("Ada L", "ada@example.test")
GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "init.defaultBranch=main")
FILES = {"src/app.py": "x = 1\n", "src/lib.py": "y = 1\n", "specs/intent/7-demo/spec.md": "# Intent\n",
         "docs/adr/0001.md": "# One\n", ".claude/settings.json": "{}\n", ".gitignore": "build/\n*.local.json\n"}


def git(where, *args, env=GIT_ENV) -> str:
    return subprocess.run([*GIT, "-C", str(where), *args], check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.source, self.clone = self.tmp / "source", self.tmp / "story" / "clone"
        git(self.tmp, "init", "-q", str(self.source))
        for path, text in FILES.items():
            self.write(path, text, self.source)
        self.base = self.save()

    def write(self, path, text, where=None):
        target = (where or self.clone) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def save(self) -> str:
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "more")
        return git(self.source, "rev-parse", "HEAD")

    def create(self):
        workspace.create(self.source, self.base, BRANCH, self.clone)

    def commit(self, message="Demo\n") -> str:
        """Commits what is in the clone and moves its branch there, as a build does."""
        made = workspace.commit(self.clone, workspace.tree(self.clone), message, WHO)
        workspace.settle(self.clone, made)
        return made

    def assert_stops(self, code, *said, call):
        with self.assertRaises(workspace.Stop) as stopped:
            call()
        self.assertEqual(stopped.exception.code, code)
        self.assert_lines(stopped.exception.lines, *said)

    def assert_lines(self, lines, *said):
        for line in lines:
            self.assertIn("Next step:", line)
            self.assertNotIn("\n", line)
        for phrase in said:
            self.assertIn(phrase, "\n".join(lines))


class Cloned(Case):
    """A case whose clone is made, with its git state as it was then."""

    def setUp(self):
        super().setUp()
        self.create()
        self.before = json.loads(json.dumps(workspace.snapshot(self.clone)))

    def outside(self, *said, lines=1):
        found = workspace.outside(self.clone, ADRS)
        self.assertEqual(len(found), lines, found)
        self.assert_lines(found, *said)

    def moved(self, *said):
        found = workspace.moved(self.clone, self.before)
        self.assertTrue(found)
        self.assert_lines(found, *said, f"delete `{self.clone.parent}`")


class Where(Case):
    def test_home_is_the_state_folder_and_a_relative_one_does_not_count(self):
        for env, home in (({"XDG_STATE_HOME": "/s", "HOME": "/h"}, "/s"), ({"HOME": "/h"}, "/h/.local/state"),
                          ({"XDG_STATE_HOME": "s", "HOME": "/h"}, "/h/.local/state")):
            with self.subTest(env=env):
                self.assertEqual(workspace.home(env), Path(home, "whetstone", "build"))

    def test_a_project_has_one_folder_by_whatever_path_it_is_reached_and_never_inside_itself(self):
        (self.tmp / "link").symlink_to(self.source)
        env = {"XDG_STATE_HOME": str(self.tmp / "state")}
        found = []
        for path in (self.source, self.tmp / "link"):
            with contextlib.chdir(path):
                found.append(workspace.project_folder(env))
        self.assertEqual(found[0], found[1])
        self.assertRegex(found[0].name, r"^source-[0-9a-f]{12}$")
        with contextlib.chdir(self.source):
            self.assert_stops(2, "inside this project", call=lambda: workspace.project_folder(
                {"XDG_STATE_HOME": str(self.source / ".state")}))


class Create(Case):
    def test_the_clone_is_a_repository_of_its_own_with_the_base_checked_out(self):
        git(self.source, "tag", "v1")
        git(self.source, "branch", "other")
        self.write("src/app.py", "not committed\n", self.source)
        self.create()
        self.assertEqual(git(self.clone, "for-each-ref", "--format=%(refname) %(objectname)"),
                         f"refs/heads/{BRANCH} {self.base}")
        self.assertEqual(git(self.clone, "symbolic-ref", "--short", "HEAD"), BRANCH)
        self.assertEqual((git(self.clone, "remote"), git(self.clone, "status", "--porcelain")), ("", ""))
        self.assertEqual((self.clone / "src/app.py").read_text(), FILES["src/app.py"])
        self.assertEqual(stat.S_IMODE(self.clone.stat().st_mode), 0o700)
        left = {p.name for p in (self.clone / ".git").iterdir()}
        self.assertFalse(left & {"hooks", "info", "FETCH_HEAD"}, left)
        self.assertNotIn(str(self.source), (self.clone / ".git/config").read_text())
        trusted = workspace.trusted(self.clone)
        self.assertEqual(trusted.parent, self.clone.parent)
        self.assertEqual(stat.S_IMODE(trusted.stat().st_mode), 0o700)
        self.assertEqual(git(trusted, "rev-parse", "HEAD"), self.base)

    def test_no_object_is_shared_with_the_source(self):
        git(self.source, "gc", "-q")
        self.create()
        self.assertFalse((self.clone / ".git/objects/info/alternates").exists())
        self.source.rename(self.tmp / "gone")
        for git_dir in (self.clone / ".git", workspace.trusted(self.clone)):
            files = [p for p in (git_dir / "objects").rglob("*") if p.is_file()]
            self.assertTrue(files)
            self.assertEqual({p.stat().st_nlink for p in files}, {1})
            git(git_dir, "fsck", "--full", "--strict")

    def test_a_base_no_ref_holds_is_fetched(self):
        git(self.source, "checkout", "-q", "--detach")
        self.write("src/app.py", "x = 2\n", self.source)
        self.base = self.save()
        git(self.source, "checkout", "-q", "main")
        self.create()
        self.assertEqual(git(self.clone, "rev-parse", "HEAD"), self.base)

    def test_the_persons_hooks_and_filters_do_not_run(self):
        ran = self.tmp / "ran"
        for name in ("post-checkout", "reference-transaction"):
            self.write(f".git/hooks/{name}", f"#!/bin/sh\ntouch {ran}\n", self.source)
            (self.source / ".git/hooks" / name).chmod(0o755)
        self.create()
        self.assertFalse(ran.exists())

    def test_what_cannot_be_cloned_stops_and_leaves_nothing(self):
        self.assert_stops(2, "no commit id", call=lambda: workspace.create(self.source, "f" * 40, BRANCH, self.clone))
        self.assert_stops(2, "no commit id", call=lambda: workspace.create(self.source, "main", BRANCH, self.clone))
        self.assert_stops(2, "git could not", call=lambda: workspace.create(self.source, self.base, "a..b", self.clone))
        self.assertFalse(self.clone.exists())
        with unittest.mock.patch.object(workspace.shutil, "copytree", side_effect=OSError), self.assertRaises(OSError):
            self.create()
        self.assertEqual(list(self.clone.parent.iterdir()), [])

    def test_it_holds_the_base_alone_and_a_full_or_a_shallow_source_takes_the_branch_back_on_its_own_history(self):
        first = self.base
        self.write("src/app.py", "x = 2\n", self.source)
        self.base = self.save()
        shallow = self.tmp / "shallow"
        git(self.tmp, "clone", "-q", "--depth", "1", f"file://{self.source}", str(shallow))
        for source, before in ((self.source, [self.base, first]), (shallow, [self.base])):
            with self.subTest(source=source.name):
                self.clone = self.tmp / f"of-{source.name}" / "clone"
                workspace.create(source, self.base, BRANCH, self.clone)
                for git_dir in (self.clone / ".git", workspace.trusted(self.clone)):
                    self.assertEqual(git(git_dir, "rev-list", "--all"), self.base)
                self.write("src/app.py", "x = 3\n")
                made = self.commit()
                git(source, "fetch", "-q", "--no-tags", str(self.clone), f"{BRANCH}:{BRANCH}")
                self.assertEqual(git(source, "rev-list", BRANCH).split(), [made, *before])
                git(source, "fsck", "--full", "--strict")
        self.assertFalse((self.source / ".git/shallow").exists())

    def partial(self, kind) -> Path:
        git(self.source, "config", "uploadpack.allowFilter", "true")
        git(self.source, "config", "uploadpack.allowAnySHA1InWant", "true")
        partial = self.tmp / kind.replace(":", "-")
        git(self.tmp, "clone", "-q", "--no-checkout", f"--filter={kind}", f"file://{self.source}", str(partial))
        return partial

    def test_a_partial_source_is_completed_first_and_takes_the_branch_back(self):
        for kind in ("blob:none", "tree:0"):
            with self.subTest(kind=kind):
                partial = self.partial(kind)
                self.clone = self.tmp / f"of-{partial.name}" / "clone"
                refs = git(partial, "for-each-ref")
                self.assert_stops(2, "git could not copy",
                                  call=lambda: workspace.create(partial, self.base, BRANCH, self.clone))
                workspace.complete(partial, self.base)
                self.assertEqual(git(partial, "for-each-ref"), refs)
                self.assertFalse((partial / ".git/FETCH_HEAD").exists())
                workspace.create(partial, self.base, BRANCH, self.clone)
                self.assertEqual((self.clone / "src/app.py").read_text(), FILES["src/app.py"])
                self.write("src/app.py", "x = 3\n")
                made = self.commit()
                git(partial, "fetch", "-q", "--no-tags", str(self.clone), f"{BRANCH}:{BRANCH}")
                self.assertEqual(git(partial, "rev-parse", BRANCH), made)

    def test_a_partial_source_marked_the_older_way_is_completed_and_no_setting_is_written(self):
        for keep, drop in (("remote.origin.promisor", ("remote.origin.partialclonefilter",)),
                           ("extensions.partialClone", ("remote.origin.partialclonefilter", "remote.origin.promisor"))):
            with self.subTest(keep=keep):
                partial = self.partial("blob:none")
                git(partial, "config", "extensions.partialClone", "origin")
                for key in (*drop, *(["extensions.partialClone"] if keep != "extensions.partialClone" else [])):
                    git(partial, "config", "--unset", key)
                config = (partial / ".git/config").read_bytes()
                workspace.complete(partial, self.base)
                self.assertEqual(workspace._missing(partial, self.base), [])
                self.assertEqual((partial / ".git/config").read_bytes(), config)
                partial.rename(self.tmp / f"done-{len(drop)}")

    def test_each_remote_a_partial_source_left_files_at_is_asked(self):
        partial = self.partial("blob:none")
        fork, self.source = self.source, self.tmp / "upstream"
        git(self.tmp, "clone", "-q", str(fork), str(self.source))
        self.write("src/app.py", "only upstream\n", self.source)
        self.base = self.save()
        git(self.source, "config", "uploadpack.allowFilter", "true")
        git(self.source, "config", "uploadpack.allowAnySHA1InWant", "true")
        git(partial, "remote", "add", "upstream", f"file://{self.source}")
        git(partial, "fetch", "-q", "--filter=blob:none", "upstream")
        workspace.complete(partial, self.base)
        self.assertEqual(workspace._missing(partial, self.base), [])

    def test_folders_alone_are_completed_and_also_when_the_commit_did_not_change_them(self):
        self.write("src/app.py", "x = 9\n", self.source)
        self.base = self.save()
        for kind in ("blob:none", "tree:0"):
            with self.subTest(kind=kind):
                partial = self.partial(kind)
                workspace.complete(partial, self.base, "docs/adr", "no/such")
                self.assertEqual(workspace._missing(partial, self.base, "docs/adr"), [])
                self.assertTrue(workspace._missing(partial, self.base, "src"))

    def test_a_source_that_lacks_nothing_asks_no_remote(self):
        partial = self.partial("blob:none")
        workspace.complete(partial, self.base)
        self.source.rename(self.tmp / "gone")
        workspace.complete(partial, self.base)
        with unittest.mock.patch.object(workspace, "_persons_git", side_effect=AssertionError):
            workspace.complete(self.tmp / "gone", self.base)

    def test_a_partial_source_whose_remote_cannot_be_reached_stops_with_how_to_see_why(self):
        partial = self.partial("blob:none")
        self.source.rename(self.tmp / "gone")
        self.assert_stops(2, "partial clone", "`origin`: ", f"git -C {partial} fetch <remote>",
                          call=lambda: workspace.complete(partial, self.base))

    def test_a_clone_already_there_is_kept(self):
        self.create()
        self.write("src/app.py", "work\n")
        self.assert_stops(1, "already there", call=self.create)
        self.assertEqual((self.clone / "src/app.py").read_text(), "work\n")


class Moved(Cloned):
    def test_a_link_in_the_clones_place_is_told(self):
        self.clone.rename(self.tmp / "elsewhere")
        self.clone.symlink_to(self.tmp / "elsewhere")
        self.moved()

    def test_the_agents_work_and_reading_git_move_nothing(self):
        self.write("src/new.py", "z = 1\n")
        git(self.clone, "status")
        git(self.clone, "log", "-p")
        self.assertEqual(workspace.moved(self.clone, self.before), [])

    def test_packing_the_refs_moves_nothing(self):
        git(self.clone, "pack-refs", "--all")
        self.assertFalse((self.clone / ".git/refs/heads" / BRANCH).exists())
        self.assertEqual(workspace.moved(self.clone, self.before), [])

    def test_a_commit_a_branch_a_switch_or_another_ref_is_told(self):
        git(self.clone, "commit", "-q", "--allow-empty", "-m", "mine")
        self.moved("HEAD was", f"ref `refs/heads/{BRANCH}` was changed")
        git(self.clone, "reset", "-q", "--hard", self.base)
        self.assertEqual(workspace.moved(self.clone, self.before), [])
        git(self.clone, "replace", "-f", "HEAD:src/app.py", "HEAD:src/lib.py")
        self.moved("ref `refs/replace/")
        git(self.clone, "replace", "-d", git(self.clone, "rev-parse", "HEAD:src/app.py"))
        git(self.clone, "checkout", "-q", "--detach")
        self.moved("branch was")
        git(self.clone, "checkout", "-q", BRANCH)
        git(self.clone, "tag", "t")
        git(self.clone, "pack-refs", "--all")
        self.moved("ref `refs/tags/t` was added")

    def test_each_file_that_changes_what_git_reads_or_runs_is_told(self):
        for path in ("config", "config.worktree", "commondir", "shallow", "objects/info/alternates",
                     "objects/info/commit-graph", "objects/info/commit-graphs/x.graph", "info/exclude",
                     "info/attributes", "info/grafts", "info/sparse-checkout", "hooks/pre-commit", "hooks/d/x"):
            with self.subTest(path=path):
                target = self.clone / ".git" / path
                old = target.read_bytes() if target.exists() else None
                self.write(f".git/{path}", "[core]\n")
                self.moved(f"`.git/{path}` was")
                target.unlink() if old is None else target.write_bytes(old)
                self.assertEqual(workspace.moved(self.clone, self.before), [])

    def test_a_link_in_place_of_a_file_or_folder_is_told(self):
        away = self.tmp / "away"
        (self.clone / ".git/config").rename(away)
        (self.clone / ".git/config").symlink_to(away)
        self.moved("`.git/config` was changed")
        (self.clone / ".git/config").unlink()
        away.rename(self.clone / ".git/config")
        (self.tmp / "hooks").mkdir()
        (self.clone / ".git/hooks").symlink_to(self.tmp / "hooks")
        self.moved("`.git/hooks` was added")

    def test_a_git_directory_that_is_not_its_own_is_told(self):
        dot_git, away = self.clone / ".git", self.tmp / "away"
        dot_git.rename(away)
        self.moved("no longer a directory of its own")
        dot_git.write_text(f"gitdir: {away}\n")
        self.moved("no longer a directory of its own")
        dot_git.unlink()
        dot_git.symlink_to(away)
        self.moved("no longer a directory of its own")

    def test_a_changed_config_runs_nothing(self):
        ran = self.tmp / "ran"
        git(self.clone, "config", "filter.x.clean", f"touch {ran}; cat")
        self.write(".gitattributes", "*.py filter=x\n")
        self.write("src/app.py", "x = 2\n")
        self.moved("`.git/config` was changed")
        self.assertFalse(ran.exists())


class ChangedByWhatTheBaseOrThePersonHas(Case):
    def test_a_bare_repository_the_base_has_is_not_the_builders_doing(self):
        for path in ("HEAD", "objects/x", "refs/y"):
            self.write(f"fixtures/repo.git/{path}", "x\n", self.source)
        self.base = self.save()
        self.create()
        self.assertEqual((workspace.changed(self.clone), workspace.outside(self.clone, ADRS)), ([], []))

    def test_a_gitignore_that_is_a_link_fails_nothing(self):
        """git warns of one, and takes no rule from it."""
        (self.source / ".gitignore").rename(self.source / "ignored")
        (self.source / ".gitignore").symlink_to("ignored")
        self.base = self.save()
        self.create()
        self.write("build/out.o", "")
        self.assertEqual(workspace.changed(self.clone), ["build/out.o"])

    def test_what_the_person_ignores_everywhere_is_no_change(self):
        self.write("ignore", ".idea/\n", self.tmp)
        self.write("gitconfig", f"[core]\n\texcludesFile = {self.tmp / 'ignore'}\n", self.tmp)
        self.create()
        self.write(".idea/workspace.xml", "x\n")
        with unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig")}):
            self.assertEqual(workspace.changed(self.clone), [])


class Changed(Cloned):
    def changed(self, *expected):
        self.assertEqual(workspace.changed(self.clone), sorted(expected))

    def test_changed_removed_new_and_chmodded_files_are_listed_and_ignored_ones_are_not(self):
        self.changed()
        self.write("src/app.py", "x = 2\n")
        (self.clone / "src/lib.py").unlink()
        self.write("a/b/new.py", "")
        self.write("build/out.o", "")
        (self.clone / ".gitignore").chmod(0o755)
        self.changed("src/app.py", "src/lib.py", "a/b/new.py", ".gitignore")

    def test_what_the_clones_own_index_says_hides_nothing(self):
        git(self.clone, "update-index", "--skip-worktree", "src/app.py")
        git(self.clone, "update-index", "--assume-unchanged", "src/lib.py")
        self.write("src/app.py", "x = 2\n")
        self.write("src/lib.py", "y = 2\n")
        git(self.clone, "add", "-N", ".")
        # A file staged and then put back is no change; one taken out of the index is none either.
        git(self.clone, "rm", "-q", "--cached", "docs/adr/0001.md")
        self.assertNotIn("src/app.py", git(self.clone, "status", "--porcelain"))
        self.changed("src/app.py", "src/lib.py")
        (self.clone / ".git/index").write_bytes(b"broken")
        self.changed("src/app.py", "src/lib.py")

    def test_a_tracked_file_stays_seen_when_a_rule_ignores_it(self):
        self.write(".gitignore", "*\n")
        self.write("src/app.py", "x = 2\n")
        self.changed(".gitignore", "src/app.py")

    def test_odd_names_are_listed_as_they_are(self):
        names = ["-n", "a b", ":(exclude)x", "café", "line\nbreak", "quote\"`", "tab\t", os.fsdecode(b"\xff.py")]
        for name in names:
            self.write(name, "x\n")
        self.changed(*names)

    def test_a_link_is_one_path_and_is_not_followed(self):
        (self.tmp / "big").mkdir()
        self.write("f", "x\n", self.tmp / "big")
        (self.clone / "big").symlink_to(self.tmp / "big")
        self.changed("big")

    def test_a_file_stored_against_its_attributes_is_no_change_until_it_is_changed(self):
        (self.source / "run.bat").write_bytes(b"a\r\nb\r\n")
        self.write(".gitattributes", "*.bat text eol=crlf\n", self.source)
        git(self.source, "add", ".gitattributes")
        stored = git(self.source, "hash-object", "-w", "--no-filters", "run.bat")
        git(self.source, "update-index", "--add", "--cacheinfo", f"100644,{stored},run.bat")
        git(self.source, "commit", "-q", "-m", "x")
        self.base = git(self.source, "rev-parse", "HEAD")
        self.clone = self.tmp / "second" / "clone"
        self.create()
        # git itself calls it changed once it looks, in a checkout nobody touched.
        os.utime(self.clone / "run.bat", (1, 1))
        self.assertIn("run.bat", git(self.clone, "status", "--porcelain"))
        self.changed()
        self.assertEqual(workspace.tree(self.clone), git(self.source, "rev-parse", "HEAD^{tree}"))
        (self.clone / "run.bat").write_bytes(b"a\r\nc\r\n")
        self.changed("run.bat")


class Planted(Cloned):
    """What code run in the clone left in its `.git/`, that git would believe: none of it reaches the checks."""

    def forged(self, *index):
        """The tree of HEAD after an index command, as the clone's own git would write it."""
        git(self.clone, *index)
        tree = git(self.clone, "write-tree")
        git(self.clone, "read-tree", "HEAD")
        return tree

    def sees_the_removed_adr(self):
        self.assertEqual(workspace.changed(self.clone), ["docs/adr/0001.md"])
        self.outside("`docs/adr/0001.md` was removed")
        made = workspace.tree(self.clone)
        self.assertEqual(git(workspace.trusted(self.clone), "diff", "--name-status", self.base, made),
                         "D\tdocs/adr/0001.md")

    def commit_with(self, tree) -> bytes:
        """The base commit's bytes, naming another tree."""
        own = git(self.clone, "rev-parse", "HEAD^{tree}")
        body = subprocess.run([*GIT, "-C", str(self.clone), "cat-file", "commit", self.base], check=True,
                              capture_output=True, env=GIT_ENV).stdout
        return body.replace(own.encode(), tree.encode())

    def test_a_commit_graph_that_gives_head_another_tree_hides_nothing(self):
        tree = self.forged("rm", "-q", "--cached", "docs/adr/0001.md")
        # git neither writes nor reads one in a shallow repository, so whoever plants it makes the clone none.
        (self.clone / ".git/shallow").unlink(missing_ok=True)
        git(self.source, "commit-graph", "write", "--reachable")
        graph = self.clone / ".git/objects/info/commit-graph"
        graph.parent.mkdir(exist_ok=True)
        (self.source / ".git/objects/info/commit-graph").rename(graph)
        own = bytes.fromhex(git(self.clone, "rev-parse", "HEAD^{tree}"))
        data = graph.read_bytes()
        self.assertEqual(data.count(own), 1)
        data = data.replace(own, bytes.fromhex(tree))[:-20]
        graph.chmod(0o644)
        graph.write_bytes(data + hashlib.sha1(data).digest())
        (self.clone / "docs/adr/0001.md").unlink()
        self.assertEqual(git(self.clone, "diff", "--name-only", "HEAD"), "")  # the clone's own git is taken in
        self.sees_the_removed_adr()
        self.moved("`.git/objects/info/commit-graph` was added")

    def test_an_object_rewritten_in_place_hides_nothing(self):
        tree = self.forged("rm", "-q", "--cached", "docs/adr/0001.md")
        body = self.commit_with(tree)
        loose = self.clone / ".git/objects" / self.base[:2] / self.base[2:]
        loose.chmod(0o644)
        loose.write_bytes(zlib.compress(b"commit %d\0" % len(body) + body))
        (self.clone / "docs/adr/0001.md").unlink()
        self.sees_the_removed_adr()


class Restore(Cloned):
    def restores(self, *back):
        self.assertTrue(workspace.outside(self.clone, ADRS))
        self.assertEqual(sorted(workspace.restore(self.clone, ADRS)), sorted(back))
        self.assertEqual(workspace.outside(self.clone, ADRS), [])
        self.assertEqual(workspace.moved(self.clone, self.before), [])

    def test_guarded_paths_are_as_head_has_them_again_and_the_work_is_kept(self):
        self.write("src/app.py", "x = 2\n")
        self.write("docs/guide.md", "new\n")
        self.write("specs/intent/7-demo/spec.md", "changed\n")
        (self.clone / "docs/adr/0001.md").unlink()
        (self.clone / ".claude/settings.json").chmod(0o755)
        for path in (".claude/x.local.json", ".specify/a/b", ".gitmodules", "specs/a\nb"):
            self.write(path, "x\n")
        self.restores("specs/intent/7-demo/spec.md", "docs/adr/0001.md", ".claude/settings.json",
                      ".claude/x.local.json", ".specify/a/b", ".gitmodules", "specs/a\nb")
        self.assertEqual(workspace.changed(self.clone), ["docs/guide.md", "src/app.py"])
        self.assertEqual(workspace.restore(self.clone, ADRS), [])

    def test_a_guarded_path_in_another_case_goes(self):
        if (self.clone / "SPECS").exists():
            self.skipTest("this file system ignores case")
        self.write("Specs/x.md", "x\n")
        self.write("Docs/ADR/2.md", "x\n")
        (self.clone / "DOCS").symlink_to(self.tmp)
        self.restores("Specs/x.md", "Docs/ADR/2.md", "DOCS")

    def test_a_link_over_a_guarded_folder_goes_and_what_it_points_to_stays(self):
        for name in ("specs", "docs"):
            with self.subTest(name):
                away = self.tmp / name
                (self.clone / name).rename(away)
                (self.clone / name).symlink_to(away)
                held = {p: p.read_bytes() for p in away.rglob("*") if p.is_file()}
                self.assertTrue(workspace.outside(self.clone, ADRS))
                workspace.restore(self.clone, ADRS)
                self.assertEqual(workspace.changed(self.clone), [])
                self.assertEqual({p: p.read_bytes() for p in away.rglob("*") if p.is_file()}, held)

    def test_a_nested_repository_is_one_no_more_and_its_files_stay(self):
        self.write("new/a.py", "x\n")
        self.write("new/in/b.py", "x\n")
        for path in ("new", "new/in", "src"):
            git(self.tmp, "init", "-q", str(self.clone / path))
        git(self.tmp, "init", "-q", "--bare", str(self.clone / "bare.git"))
        self.restores("new", "new/in", "src", "bare.git")
        self.assertEqual(workspace.changed(self.clone), ["new/a.py", "new/in/b.py"])

    def test_a_repository_behind_a_link_is_not_the_clones_and_is_never_touched(self):
        for head in ("vendor/lib/HEAD", "vendor/lib/objects/x", "vendor/lib/refs/y", "deep/er/lib/z"):
            self.write(head, "x\n", self.source)
        self.base, self.clone = self.save(), self.tmp / "other" / "clone"
        self.create()
        self.before = workspace.snapshot(self.clone)
        away = self.tmp / "away"
        away.mkdir()
        for name in ("vendor", "deep"):
            (self.clone / name).rename(away / name)
            (self.clone / name).symlink_to(away / name)
        git(self.tmp, "init", "-q", "--bare", str(away / "deep/er/lib"))
        (away / "vendor/lib/mine").write_text("the person's\n")
        held = {p: p.read_bytes() for p in away.rglob("*") if p.is_file()}
        self.assertEqual(workspace.outside(self.clone, ADRS), [])
        self.assertEqual(workspace.restore(self.clone, ADRS), [])
        self.assertEqual({p: p.read_bytes() for p in away.rglob("*") if p.is_file()}, held)

    def test_nothing_is_put_back_through_a_link(self):
        away = self.tmp / "away"
        self.write("mine", "x\n", away)
        (self.clone / "link").symlink_to(self.tmp)
        self.assert_stops(2, "behind a link", call=lambda: workspace._put_back(self.clone, ["link/away"]))
        self.assertTrue((away / "mine").exists())

    def test_work_git_cannot_read_is_left_to_the_builder_with_the_guarded_paths_put_back(self):
        self.write("src/GIT~1/config", "x\n")
        self.write("docs/adr/2.md", "x\n")
        self.assertEqual(workspace.restore(self.clone, ADRS), ["docs/adr/2.md"])
        self.assertTrue((self.clone / "src/GIT~1/config").exists())


class Outside(Cloned):
    def test_work_beside_the_guarded_folders_is_the_builders(self):
        for path in ("src/app.py", "specs.md", "docs/adr.md", "docs/guide/a.md", "src/specs/a.md", ".github/x.yml"):
            self.write(path, "x\n")
        (self.clone / "src/lib.py").unlink()
        self.outside(lines=0)

    def test_every_guarded_path_is_told_whatever_was_done_to_it(self):
        self.write("specs/intent/7-demo/spec.md", "changed\n")
        (self.clone / "docs/adr/0001.md").unlink()
        new = (".claude/skills/x/SKILL.md", ".specify/memory.md", ".review/r.json", ".whetstone/x", ".gitmodules")
        for path in new:
            self.write(path, "x\n")
        self.outside("`specs/intent/7-demo/spec.md` was changed", "`docs/adr/0001.md` was removed",
                     *(f"`{path}` was added" for path in new), lines=7)

    def test_a_guarded_path_in_another_case_is_told(self):
        if (self.clone / "SPECS").exists():
            self.skipTest("this file system ignores case")
        for path in ("Specs/x.md", "Docs/ADR/2.md", ".Claude/x", ".GITMODULES", ".Claude/b.local.json"):
            self.write(path, "x\n")
        self.outside("`Specs/x.md`", "`Docs/ADR/2.md`", "`.Claude/x`", "`.GITMODULES`", "`.Claude/b.local.json`",
                     lines=5)

    def test_a_guarded_file_git_ignores_is_told(self):
        self.write(".claude/settings.local.json", "{}\n")
        self.write("specs/design/.gitignore", "*\n")
        self.write("specs/design/hidden.md", "x\n")
        self.outside("`.claude/settings.local.json` was added where git ignores it", "`specs/design/hidden.md`",
                     "`specs/design/.gitignore`", lines=3)

    def test_a_folder_that_cannot_be_listed_is_a_problem_wherever_it_is(self):
        if os.geteuid() == 0:
            self.skipTest("root lists every folder")
        for path, mode, told in (("src/pay", 0, True), ("src/pay", 0o300, True), (".claude", 0, True),
                                 ("build", 0, False)):  # git ignores `build/`, so it is no part of the change
            with self.subTest(path=path, mode=oct(mode)):
                self.write(f"{path}/hidden.py", "x\n")
                folder = self.clone / path
                folder.chmod(mode)
                try:
                    if told:
                        self.outside("could not open directory", "make that folder readable or remove it")
                        self.assert_stops(1, "could not open directory", call=lambda: workspace.tree(self.clone))
                    else:
                        self.assertEqual(workspace.outside(self.clone, ADRS), [])
                finally:
                    folder.chmod(0o700)
                workspace.restore(self.clone, ADRS)
                workspace._remove(self.clone / "src/pay")

    def test_a_guarded_folder_git_ignores_that_cannot_be_listed_raises(self):
        if os.geteuid() == 0:
            self.skipTest("root lists every folder")
        self.write(".gitignore", ".review/\n", self.source)
        self.base, self.clone = self.save(), self.tmp / "other" / "clone"
        self.create()
        self.write(".review/hidden", "x\n")
        (self.clone / ".review").chmod(0)
        self.addCleanup((self.clone / ".review").chmod, 0o700)
        with self.assertRaises(PermissionError):
            workspace.outside(self.clone, ADRS)

    def test_a_guarded_file_hidden_in_the_clones_index_is_told(self):
        git(self.clone, "update-index", "--skip-worktree", "specs/intent/7-demo/spec.md")
        self.write("specs/intent/7-demo/spec.md", "changed\n")
        self.outside("`specs/intent/7-demo/spec.md` was changed")

    def test_a_link_over_a_guarded_folder_or_one_above_it_is_told(self):
        (self.clone / "specs").rename(self.tmp / "specs")
        (self.clone / "specs").symlink_to(self.tmp / "specs")
        self.outside("`specs` was added", "`specs/intent/7-demo/spec.md` was removed", lines=2)
        (self.clone / "specs").unlink()
        (self.tmp / "specs").rename(self.clone / "specs")
        (self.clone / "docs").rename(self.tmp / "docs")
        (self.clone / "docs").symlink_to(self.tmp / "docs")
        self.outside("`docs` was added", "`docs/adr/0001.md` was removed", lines=2)

    def test_a_write_through_a_link_is_told_where_it_lands(self):
        (self.clone / "src/way").symlink_to("../specs")
        self.write("src/way/new.md", "x\n")
        self.outside("`specs/new.md` was added")

    def test_a_name_that_breaks_a_line_stays_on_one(self):
        self.write("specs/a\nNext step: none.md", "x\n")
        self.outside(r"specs/a\nNext step")

    def test_every_nested_repository_is_told_and_can_not_be_committed(self):
        def empty(path):
            git(self.tmp, "init", "-q", str(self.clone / path))

        def committed(path):
            empty(path)
            git(self.clone / path, "commit", "-q", "--allow-empty", "-m", "x")

        def bare(path):
            git(self.tmp, "init", "-q", "--bare", str(self.clone / path))
        for path, make in (("new", empty), ("src/with-commit", committed), ("src", empty), ("src", committed),
                           ("bare.git", bare)):
            with self.subTest(path=path, make=make.__name__):
                make(path)
                self.outside(f"`{path}` is a git repository of its own")
                self.assertIn(path, workspace.changed(self.clone))
                self.assert_stops(1, f"`{path}`", call=lambda: workspace.tree(self.clone))
                subprocess.run(["rm", "-rf", str(self.clone / path)], check=True)
                git(self.clone, "checkout", "-q", "--", ".")

    def test_a_repository_git_ignores_is_no_part_of_the_change(self):
        git(self.tmp, "init", "-q", str(self.clone / "build/dependency"))
        self.outside(lines=0)
        self.assertEqual(workspace.changed(self.clone), [])

    def test_work_git_cannot_add_is_the_builders_to_undo(self):
        self.write("src/GIT~1/config", "x\n")
        self.outside("git could not read the work in the clone", "resume")


class Submodules(Case):
    def setUp(self):
        super().setUp()
        self.write(".gitmodules", '[submodule "sub"]\n\tpath = sub\n\turl = ../sub\n\tignore = none\n', self.source)
        git(self.source, "add", "-A")
        self.first = self.base
        for path in ("sub", "deep/sub"):
            git(self.source, "update-index", "--add", "--cacheinfo", f"160000,{self.first},{path}")
        git(self.source, "commit", "-q", "-m", "sub")
        self.base = git(self.source, "rev-parse", "HEAD")
        self.create()

    def test_one_left_as_the_clone_was_made_is_no_change(self):
        self.assertEqual(workspace.changed(self.clone), [])
        self.assertEqual(workspace.outside(self.clone, ADRS), [])
        self.assertEqual(workspace.tree(self.clone), git(self.source, "rev-parse", "HEAD^{tree}"))

    def test_one_behind_a_link_is_the_builders_to_undo_and_what_the_link_points_to_stays(self):
        away = self.tmp / "away"
        self.write("sub/mine", "x\n", away)
        (self.clone / "deep/sub").rmdir()
        (self.clone / "deep").rmdir()
        (self.clone / "deep").symlink_to(away)
        self.assert_lines(workspace.outside(self.clone, ADRS), "deep/sub", "the builder puts it right")
        self.assertEqual(workspace.restore(self.clone, ADRS), [])
        self.assertTrue((away / "sub/mine").exists())

    def test_one_filled_removed_or_replaced_is_told_and_git_does_not_run_in_it(self):
        ran, sub = self.tmp / "ran", self.clone / "sub"

        def filled():
            self.write("sub/hidden.py", "x\n")

        def repository():
            # At the commit HEAD names, so that git would look inside for changes.
            git(self.tmp, "clone", "-q", str(self.source), str(sub))
            git(sub, "checkout", "-q", self.first)
            git(sub, "config", "filter.x.clean", f"touch {ran}; cat")
            self.write("sub/.gitattributes", "* filter=x\n")
            self.write("sub/src/app.py", "x = 2\n")

        def link():
            sub.rmdir()
            (self.tmp / "empty").mkdir()
            sub.symlink_to(self.tmp / "empty")
        for change in (filled, repository, sub.rmdir, link):
            with self.subTest(change=change.__name__):
                change()
                found = workspace.outside(self.clone, ADRS)
                self.assertEqual(len(found), 1, found)
                self.assert_lines(found, "`sub` is a submodule")
                self.assertEqual(workspace.changed(self.clone), ["sub"])
                self.assert_stops(1, "`sub`", call=lambda: workspace.tree(self.clone))
                self.assertFalse(ran.exists())
                self.assertEqual(workspace.restore(self.clone, ADRS), ["sub"])
                self.assertEqual(workspace.changed(self.clone), [])
                self.assertFalse(ran.exists())


class Commit(Cloned):
    def work(self):
        self.write("src/app.py", "x = 2\n")
        (self.clone / "src/lib.py").unlink()
        self.write("src/new.py", "z = 1\n")
        self.write("build/out.o", "x\n")

    def test_a_tree_leaves_the_clones_state_and_index_as_they_were(self):
        self.work()
        git(self.clone, "add", "src/new.py")
        index = (self.clone / ".git/index").read_bytes()
        tree = workspace.tree(self.clone)
        self.assertEqual((self.clone / ".git/index").read_bytes(), index)
        self.assertEqual(workspace.moved(self.clone, self.before), [])
        self.assertEqual(tree, workspace.tree(self.clone))
        trusted = workspace.trusted(self.clone)
        self.assertEqual(git(trusted, "diff", "--name-status", "--no-renames", self.base, tree),
                         "M\tsrc/app.py\nD\tsrc/lib.py\nA\tsrc/new.py")
        self.assertEqual([p.name for at in (trusted, self.clone / ".git") for p in at.glob("whetstone-*")], [])

    def test_it_commits_that_tree_on_the_branch_as_the_person_and_reads_clean(self):
        self.work()
        git(self.clone, "update-index", "--skip-worktree", "src/app.py")
        tree = workspace.tree(self.clone)
        made = self.commit("Demo\n\nBuilds US1 of 7-demo: T001.\n")
        self.assertEqual(git(self.clone, "rev-parse", f"refs/heads/{BRANCH}", "HEAD^{tree}", "HEAD^"),
                         f"{made}\n{tree}\n{self.base}")
        self.assertEqual(git(self.clone, "show", "-s", "--format=%an <%ae> %cn <%ce>%n%B%G?"),
                         "Ada L <ada@example.test> Ada L <ada@example.test>\nDemo\n\nBuilds US1 of 7-demo: T001.\nN")
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")
        self.assertNotIn("S ", git(self.clone, "ls-files", "-v"))
        self.assertEqual(workspace.changed(self.clone), [])

    def test_the_person_can_fetch_the_branch(self):
        self.work()
        made = self.commit()
        git(self.source, "fetch", "-q", "--no-tags", str(self.clone), f"{BRANCH}:{BRANCH}")
        self.assertEqual(git(self.source, "rev-parse", BRANCH), made)

    def test_a_commit_moves_nothing_until_it_is_settled_and_is_fetched_by_its_id(self):
        self.work()
        made = workspace.commit(self.clone, workspace.tree(self.clone), "Demo\n", WHO)
        self.assertEqual(workspace.moved(self.clone, self.before), [])
        git(self.source, "fetch", "-q", "--no-tags", str(workspace.trusted(self.clone)), f"{made}:refs/heads/{BRANCH}")
        self.assertEqual(git(self.source, "rev-parse", BRANCH), made)

    def test_nothing_is_written_through_what_the_agent_left_in_its_git_directory(self):
        away = self.tmp / "away"
        for name in ("log", "logs/mine", "objects/mine"):
            self.write(name, "the person's\n", away)
        self.work()
        git_dir = self.clone / ".git"
        workspace._remove(git_dir / "logs")
        tree = workspace.tree(self.clone)
        for plant in (lambda: (git_dir / "logs").symlink_to(away / "logs"),
                      lambda: ((git_dir / "logs").mkdir(), (git_dir / "logs/HEAD").hardlink_to(away / "log")),
                      lambda: [(git_dir / "objects" / f"{n:02x}").symlink_to(away / "objects") for n in range(256)
                               if not (git_dir / "objects" / f"{n:02x}").exists()]):
            plant()
            held = {p: p.read_bytes() for p in away.rglob("*") if p.is_file()}
            made = workspace.commit(self.clone, tree, "Demo\n", WHO)
            workspace.settle(self.clone, made)
            self.assertEqual({p: p.read_bytes() for p in away.rglob("*") if p.is_file()}, held)
            self.assertEqual(git(self.clone, "rev-parse", BRANCH), made)
            self.assertEqual(git(self.clone, "status", "--porcelain"), "")
            git(self.clone, "fsck", "--full", "--strict")
            workspace._remove(git_dir / "logs")

    def test_an_index_that_is_a_link_is_replaced_not_written_through(self):
        self.work()
        precious = self.tmp / "precious"
        precious.write_text("mine\n")
        (self.clone / ".git/index").unlink()
        (self.clone / ".git/index").symlink_to(precious)
        self.commit()
        self.assertEqual(precious.read_text(), "mine\n")
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")

    def test_no_hook_runs(self):
        ran = self.tmp / "ran"
        for name in ("pre-commit", "commit-msg", "post-commit", "reference-transaction", "post-index-change"):
            self.write(f".git/hooks/{name}", f"#!/bin/sh\ntouch {ran}\n")
            (self.clone / ".git/hooks" / name).chmod(0o755)
        self.work()
        self.commit()
        self.assertFalse(ran.exists())

    def test_without_its_git_directories_git_never_reaches_one_above(self):
        git(self.tmp, "init", "-q", str(self.clone.parent))
        git(self.clone.parent, "commit", "-q", "--allow-empty", "-m", "not the clone")
        tree = workspace.tree(self.clone)
        for n, git_dir in enumerate((self.clone / ".git", workspace.trusted(self.clone))):
            git_dir.rename(self.tmp / f"away-{n}")
            git_dir.mkdir()
        self.assert_stops(2, "git could not", call=lambda: workspace.commit(self.clone, tree, "Demo\n", WHO))
        self.assert_stops(2, "git could not", call=lambda: workspace.tree(self.clone))

    def test_a_file_with_a_filter_the_clone_lacks_is_named(self):
        self.write(".gitattributes", "*.png filter=lfs\nsrc/* filter\n*.txt -filter\n0.bin filter=\n")
        self.write("0.bin", "raw\n")
        self.work()
        self.assertEqual(workspace.unfiltered(self.clone), [])
        for path in ("a.png", "b.txt"):
            self.write(path, "raw\n")
        found = workspace.unfiltered(self.clone)
        self.assertEqual(len(found), 1, found)
        self.assert_lines(found, "`a.png` has the filter `lfs`")


class Person(Case):
    def test_the_persons_own_name_and_email_are_read_in_the_source(self):
        config = self.tmp / "gitconfig"
        config.write_text('[user]\n\tname = Global\n\temail = g@example.test\n')
        git(self.source, "config", "user.name", "Here")
        with unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config), "GIT_DIR": str(self.tmp)}):
            self.assertEqual(workspace.person(self.source), ("Here", "g@example.test"))

    def test_one_that_is_not_set_stops_with_how_to_set_it(self):
        config = self.tmp / "gitconfig"
        for text, key in (("", "user.name"), ("[user]\n\tname = A\n\temail =\n", "user.email")):
            config.write_text(text)
            with self.subTest(key=key), unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
                self.assert_stops(2, f"git config --global {key}", call=lambda: workspace.person(self.source))


if __name__ == "__main__":
    unittest.main()

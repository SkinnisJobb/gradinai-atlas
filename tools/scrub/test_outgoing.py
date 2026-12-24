#!/usr/bin/env python3
"""Self-test for tools/scrub/outgoing.py. Run: python tools/scrub/test_outgoing.py

Real pushes between throwaway repositories, with the hook installed the documented way. Every
fixture term is invented, and git's global and system configuration is left out of it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTGOING = HERE / "outgoing.py"
WORD = "Zorblax"
LAN_IP = ".".join(["192", "168", "7", "42"])
RETINA = "img/logo" + "@" + "2x.png"        # looks like a mailbox to the email pattern


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "SCRUB_", "GITHUB_"))}
        self.env |= {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        self.deny = self.tmp / "deny list.txt"            # a space, on purpose
        self.deny.write_text(f"# invented\n{WORD}\n", encoding="utf-8")
        self.repo = self.tmp / "a clone"
        self.git("init", "-q", "-b", "master", str(self.repo), cwd=self.tmp)
        self.commit("start", {"README.md": "hello\n"})

    def run_cmd(self, argv, cwd=None, **env):
        return subprocess.run(argv, cwd=cwd or self.repo, env=self.env | env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace")

    def git(self, *args, cwd=None):
        res = self.run_cmd(["git", *args], cwd)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout.strip()

    def commit(self, message, files, cwd=None):
        for rel, data in files.items():
            path = (cwd or self.repo) / rel
            if data is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data if isinstance(data, bytes) else data.encode())
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-q", "--allow-empty", "-m", message, cwd=cwd)


class PrePush(Base):
    def setUp(self):
        super().setUp()
        self.remote = self.tmp / "remote.git"
        self.git("init", "-q", "--bare", str(self.remote), cwd=self.tmp)
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-q", "origin", "master")
        res = self.install("--denylist", str(self.deny))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.git("switch", "-q", "-c", "topic")

    def install(self, *args):
        return self.run_cmd([sys.executable, str(OUTGOING), "install", *args])

    def push(self, *args, cwd=None, **env):
        return self.run_cmd(["git", "push", *(args or ("origin", "HEAD"))], cwd, **env)

    def stopped(self, res, *expected):
        self.assertNotEqual(res.returncode, 0, res.stderr)
        self.assertIn("PUSH STOPPED", res.stderr)
        for text in expected:
            self.assertIn(text, res.stderr)

    def passed(self, res):
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("scrub: ", res.stderr)

    def test_clean_new_branch_passes(self):
        self.commit("add", {"a.txt": "fine\n"})
        res = self.push()
        self.passed(res)
        self.assertIn("1 new commit(s) checked, denylist loaded (1 patterns)", res.stderr)

    def test_content_gives_file_line_rule_and_not_the_word(self):
        self.commit("add", {"docs/a.txt": f"one\ntwo\nask {WORD} now\n"})
        res = self.push()
        self.stopped(res, "docs/a.txt:3", "denylist[1]")
        self.assertNotIn(WORD.lower(), res.stderr.lower())
        self.assertEqual(self.git("ls-remote", "origin", "topic"), "")

    def test_content_removed_by_a_later_commit(self):
        self.commit("add", {"a.txt": f"{WORD}\n"})
        self.commit("remove", {"a.txt": None})
        self.stopped(self.push(), "a.txt:1")

    def test_commit_message(self):
        self.commit(f"subject\n\nfor {WORD}", {"a.txt": "fine\n"})
        res = self.push()
        self.stopped(res, "message, line 3", "denylist[1]")
        self.assertNotIn(WORD, res.stderr)

    def test_identity_trailer_address(self):
        mailbox = "someone" + "@" + "mail-fixture.org"
        self.commit(f"subject\n\nSigned-off-by: Some One <{mailbox}>", {"a.txt": "fine\n"})
        self.passed(self.push())
        self.commit(f"mail {mailbox}\n\nCo-authored-by: {WORD} <{mailbox}>", {"a.txt": "ok\n"})
        self.stopped(self.push(), "message, line 1  email", "message, line 3  denylist[1]")

    def test_file_name(self):
        self.commit("add", {f"docs/{WORD}_plan.txt": "fine\n"})
        res = self.push()
        self.stopped(res, "file name", "docs/[denylist[1]]_plan.txt")
        self.assertNotIn(WORD, res.stderr)

    def test_branch_name(self):
        res = self.push("origin", f"HEAD:refs/heads/fix/{WORD}-thing")
        self.stopped(res, "branch or tag name fix/[denylist[1]]-thing")

    def test_annotated_tag_message(self):
        self.git("tag", "-a", "v1", "-m", f"thanks {WORD}")
        self.stopped(self.push("origin", "v1"), "tag message, line 1")

    def test_text_added_only_by_a_merge(self):
        self.commit("one", {"a.txt": "topic\n"})
        self.git("switch", "-q", "-c", "other", "master")
        self.commit("two", {"a.txt": "other\n"})
        self.run_cmd(["git", "merge", "-q", "topic"])     # conflicts, and is resolved below
        self.commit("merge", {"a.txt": f"topic\nother\n{WORD}\n"})
        self.assertEqual(len(self.git("log", "-1", "--format=%P").split()), 2)
        self.stopped(self.push(), "a.txt:3")

    def test_line_that_was_already_public_is_not_new(self):
        self.commit("old", {"a.txt": f"{WORD}\n"})
        self.assertEqual(self.push("--no-verify", "origin", "HEAD").returncode, 0)
        self.commit("more", {"a.txt": f"above\n{WORD}\n"})
        self.passed(self.push())
        self.commit("again", {"a.txt": f"above\n{WORD}\nand {WORD}\n"})
        self.stopped(self.push(), "a.txt:3")

    def test_commits_of_another_remote_are_new_here(self):
        other = self.tmp / "other.git"
        self.git("init", "-q", "--bare", str(other), cwd=self.tmp)
        self.git("remote", "add", "other", str(other))
        self.commit("private", {"a.txt": f"{WORD}\n"})
        self.assertEqual(self.push("--no-verify", "other", "HEAD").returncode, 0)
        self.stopped(self.push(), "a.txt:1")

    def test_push_by_url(self):
        self.commit("add", {"a.txt": "fine\n"})
        res = self.push(str(self.remote), "HEAD")
        self.passed(res)
        self.assertIn("1 new commit(s)", res.stderr)

    def test_force_push(self):
        self.commit("one", {"a.txt": "one\n"})
        self.passed(self.push())
        self.git("reset", "-q", "--hard", "master")
        self.commit("two", {"a.txt": f"{WORD}\n"})
        self.stopped(self.push("--force", "origin", "HEAD"), "a.txt:1")
        self.git("reset", "-q", "--hard", "master")
        self.commit("three", {"a.txt": "three\n"})
        self.passed(self.push("--force", "origin", "HEAD"))

    def test_deletion_passes(self):
        self.passed(self.push())
        res = self.push("origin", "--delete", "topic")
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_worktree_whose_branch_has_no_scanner(self):
        tree = self.tmp / "tree"
        self.git("worktree", "add", "-q", "-b", "side", str(tree))
        self.commit("add", {"b.txt": f"{WORD}\n"}, cwd=tree)
        self.stopped(self.push(cwd=tree), "b.txt:1")

    def test_binary_is_listed_and_passes(self):
        self.commit("add", {RETINA: b"\x89PNG\0\0" + WORD.encode()})
        res = self.push()
        self.passed(res)
        self.assertIn(RETINA, res.stderr)

    def test_without_a_denylist_the_generic_patterns_run(self):
        self.git("config", "--unset", "scrub.denylist")
        self.commit("add", {"a.txt": f"{WORD}\n"})
        res = self.push()
        self.passed(res)
        self.assertIn("generic patterns only", res.stderr)
        self.commit("add", {"b.txt": f"{LAN_IP}\n"})
        self.stopped(self.push(), "b.txt:1", "rfc1918-ipv4")

    def test_environment_variable_and_unreadable_denylist(self):
        self.commit("add", {"a.txt": "fine\n"})
        res = self.push(SCRUB_DENYLIST_FILE=str(self.tmp / "gone.txt"))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("could not run", res.stderr)
        second = self.tmp / "second.txt"
        second.write_text("fine\n", encoding="utf-8")
        self.stopped(self.push(SCRUB_DENYLIST_FILE=str(second)), "a.txt:1")

    def test_allowlist_of_the_pushed_commit(self):
        self.commit("add", {"a.txt": f"{LAN_IP}\n",
                            "tools/scrub/allowlist.txt": "# example\na.txt rfc1918-ipv4\n"})
        self.passed(self.push())

    def test_install_again_updates_and_a_foreign_hook_is_kept(self):
        self.assertEqual(self.install().returncode, 0)
        hook = self.repo / ".git" / "hooks" / "pre-push"
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.assertEqual(self.install().returncode, 2)
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")


class PullRequest(Base):
    def check(self, files, title="A title", body="", ref="topic", login="someone", event=None):
        self.commit("change", files)
        path = self.tmp / "event.json"
        path.write_text(json.dumps(event if event is not None else {"pull_request": {
            "title": title, "body": body, "head": {"ref": ref}, "user": {"login": login}}}),
            encoding="utf-8")
        summary = self.tmp / "summary.md"
        res = self.run_cmd([sys.executable, str(OUTGOING), "pull-request",
                            "--mask-github-owner", "octo-example"],
                           GITHUB_EVENT_PATH=str(path), GITHUB_STEP_SUMMARY=str(summary),
                           SCRUB_DENYLIST_FILE=str(self.deny))
        self.assertNotIn(WORD, res.stdout + res.stderr)
        return res, summary.read_text(encoding="utf-8") if summary.exists() else ""

    def test_clean(self):
        res, summary = self.check({"a.txt": "x\n"}, body=None)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("No findings", summary)

    def test_title_body_and_branch(self):
        for field, where in (("title", "title, line 1"), ("body", "body, line 1"),
                             ("ref", "branch name")):
            with self.subTest(field):
                res, summary = self.check({}, **{field: f"for-{WORD}"})
                self.assertEqual(res.returncode, 1, res.stderr)
                self.assertIn(where, summary)
                self.assertIn("denylist[1]", summary)

    def test_text_is_data(self):
        marker = self.tmp / "ran"
        res, _ = self.check({}, title=f'$(touch "{marker}")`touch "{marker}"`', body="\n::error::x")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(marker.exists())
        self.assertNotIn("::error", res.stdout)

    def test_binaries_need_a_human_look(self):
        res, summary = self.check({"shot.png": b"\x89PNG\0", "a.txt": "x\n"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Needs a human look", summary)
        self.assertIn("`shot.png`", summary)
        self.assertNotIn("a.txt", summary)

    def test_added_file_name(self):
        res, _ = self.check({f"{WORD}.png": b"\0"})
        self.assertEqual(res.returncode, 1)

    def test_dependabot_body_is_quoted_release_notes(self):
        res, _ = self.check({}, body=WORD, login="dependabot[bot]")
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_merge_queue_event_has_no_text(self):
        res, _ = self.check({"a.txt": "x\n"}, event={"merge_group": {}})
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)

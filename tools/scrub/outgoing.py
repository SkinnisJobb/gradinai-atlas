#!/usr/bin/env python3
"""Scrub checks for what leaves a clone: a pre-push hook, and pull request text in CI.

``scan.py`` reads the contents of the tracked files. This module applies the same patterns,
denylist and allowlist to the rest of what a push or a pull request publishes:

* ``install`` turns the pre-push hook on for this clone, all its worktrees included::

      python tools/scrub/outgoing.py install [--denylist FILE]

  It copies this module and ``scan.py`` into the clone's own hooks directory, so a push from a
  branch that lacks or changes them is checked by the installed copy. Run it again to update.
  It never replaces a pre-push hook it did not write. ``--denylist`` stores the file's path in
  the clone's git config as ``scrub.denylist``; ``SCRUB_DENYLIST_FILE`` overrides it.
* ``pre-push`` is what the hook runs. It reads the commits the remote does not have yet, one by
  one, so text added in one commit and removed in a later one is still found: added content,
  new file names, commit and tag messages, and the name of the branch or tag.
* ``pull-request`` is the CI half: title, body and branch name out of the event file, the names
  of added files, and the list of changed files that no pattern can read.

A finding is reported as place, line and rule. Matched text is never printed, and a name that
matches is printed with the match replaced by the rule. Binary files, and text files over
scan.py's size limit, are listed for a person to look at and never fail the check.

A commit's author and committer are not checked, nor is the address in a ``Signed-off-by`` or
``Co-authored-by`` trailer that repeats them; the denylist still applies to the trailer.

Exit codes: 0 clean, 1 findings, 2 the check could not run (the push is stopped then too).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan  # noqa: E402

ALLOWLIST_PATH = "tools/scrub/allowlist.txt"
HOOK_MARK = "# atlas-scrub-pre-push"
MAX_LISTED = 50
# These trailers repeat an author's address, which the commit carries in its header anyway.
IDENTITY_TRAILER = re.compile(r"(?:signed-off|co-authored)-by:", re.IGNORECASE)
# "@2x" before an image extension is a density suffix, not a mailbox.
DENSITY_SUFFIX = re.compile(r"@[1-9]x\.", re.IGNORECASE)


class CheckError(Exception):
    """The check could not run."""


def git(*args: str, stdin: bytes | None = None, ok: tuple[int, ...] = (0,)) -> bytes:
    res = subprocess.run(["git", *args], input=stdin, capture_output=True)
    if res.returncode not in ok:
        # git's own message can repeat a ref or a path, so only the command is named.
        raise CheckError(f"git {args[0]} failed (exit {res.returncode})")
    return res.stdout


def is_zero(sha: str) -> bool:
    return not sha.strip("0")


class Objects:
    """Reads objects through one ``git cat-file --batch`` process."""

    def __enter__(self) -> "Objects":
        self.proc = subprocess.Popen(["git", "cat-file", "--batch"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        return self

    def __exit__(self, *exc) -> None:
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.proc.wait()

    def get(self, sha: str) -> tuple[str, bytes] | None:
        self.proc.stdin.write(sha.encode() + b"\n")
        self.proc.stdin.flush()
        header = self.proc.stdout.readline().split()
        if len(header) == 2 and header[1] == b"missing":
            return None
        if len(header) != 3:
            raise CheckError("git cat-file gave an unexpected answer")
        data = self.proc.stdout.read(int(header[2]))
        self.proc.stdout.read(1)
        return header[1].decode(), data

    def text(self, sha: str) -> str | None:
        """A blob as text; None when it is binary or over the size limit."""
        obj = self.get(sha)
        if obj is None:
            raise CheckError("an object to check is missing from this clone")
        data = obj[1]
        if len(data) > scan.MAX_BYTES or b"\0" in data[:scan.BINARY_SNIFF]:
            return None
        return data.decode("utf-8", "replace")


def raw_changes(data: bytes):
    """Yield (commit, old blobs, new mode, new blob, path) from ``diff-tree --raw -z`` output.

    A merge (``-c``) has one old blob per parent and lists only files that differ from them all.
    """
    commit = ""
    tokens = iter(data.decode("utf-8", "replace").split("\0"))
    for token in tokens:
        if not token.startswith(":"):
            commit = token.strip() or commit
            continue
        parents = len(token) - len(token.lstrip(":"))
        fields = token.lstrip(":").split()
        shas = fields[parents + 1:2 * parents + 2]
        yield commit, shas[:-1], fields[parents], shas[-1], next(tokens)


class Checker:
    def __init__(self, patterns, allow, owner: str | None):
        self.patterns = patterns
        self.allow = allow
        self.mask = scan.github_owner_mask(owner) if owner else None
        self.findings: dict[tuple[str, str], None] = {}   # ordered and unique
        self.unscanned: dict[str, None] = {}
        self._hits: dict[str, list[tuple[str, int, str]] | None] = {}

    def masked(self, text: str) -> str:
        if self.mask is None:
            return text
        return self.mask.sub(lambda m: m.group(1) + scan.OWNER_PLACEHOLDER, text)

    def hits(self, text: str) -> list[tuple[str, int, str]]:
        """(rule, line number, the full line or lines matched) for each match."""
        text = self.masked(text)
        out = []
        for p in self.patterns:
            for m in p.regex.finditer(text):
                begin = text.rfind("\n", 0, m.start()) + 1
                end = text.find("\n", m.end())
                out.append((p.name, text.count("\n", 0, begin) + 1,
                            text[begin:end if end >= 0 else len(text)]))
        return out

    def name_spans(self, name: str) -> list[tuple[int, int, str]]:
        # The denylist's terms are word-bounded and "_" is a word character, so a name is also
        # read with "_" as a space. Same length, so the positions still hold.
        spans = set()
        for text in {name, name.replace("_", " ")}:
            for p in self.patterns:
                for m in p.regex.finditer(text):
                    if p.name == "email" and DENSITY_SUFFIX.search(m.group()):
                        continue
                    spans.add((m.start(), m.end(), p.name))
        return sorted(spans)

    def show(self, name: str) -> str:
        """A name that is safe to print: matches replaced, no control characters or backticks."""
        out, pos = [], 0
        for start, end, rule in self.name_spans(name):
            if end <= pos:
                continue
            out += [name[pos:max(start, pos)], f"[{rule}]"]
            pos = end
        out.append(name[pos:])
        return "".join(c if c.isprintable() and c != "`" else "?" for c in "".join(out))

    def add(self, where: str, rule: str) -> None:
        self.findings[(where, rule)] = None

    def check_text(self, label: str, text: str) -> None:
        for rule, line, segment in self.hits(text):
            if rule == "email" and IDENTITY_TRAILER.match(segment):
                continue
            self.add(f"{label}, line {line}", rule)

    def check_name(self, label: str, name: str, path: str | None = None) -> None:
        for _, _, rule in self.name_spans(name):
            if path is None or not scan.is_allowed(path, rule, self.allow):
                self.add(f"{label} {self.show(name)}", rule)

    def check_change(self, objects: Objects, change, content: bool = True) -> None:
        commit, olds, mode, new, path = change
        if is_zero(new) or mode == "160000":              # a deletion; a submodule pointer
            return
        at = f" (commit {commit[:10]})" if commit else ""
        if all(is_zero(o) for o in olds):
            self.check_name(f"file name{at}", path, path)
        if new in olds:                                   # only the mode changed
            return
        if new not in self._hits:
            text = objects.text(new)
            self._hits[new] = None if text is None else self.hits(text) if content else []
        hits = self._hits[new]
        if hits is None:
            self.unscanned[self.show(path)] = None
            return
        hits = [h for h in hits if not scan.is_allowed(path, h[0], self.allow)]
        if not hits:
            return
        # Only what this commit adds: a line the previous version already had is not new.
        before = [f"\n{self.masked(t)}\n" for t in
                  (objects.text(o) for o in olds if not is_zero(o)) if t is not None]
        for rule, line, segment in hits:
            if not any(f"\n{segment}\n" in b for b in before):
                self.add(f"{self.show(path)}:{line}{at}", rule)


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #


def load_patterns() -> tuple[list[scan.Pattern], str]:
    """The patterns, and a sentence on the denylist. A denylist that is set must be readable."""
    source = os.environ.get("SCRUB_DENYLIST_FILE") or git(
        "config", "--type=path", "--get", "scrub.denylist", ok=(0, 1)).decode("utf-8", "replace").strip()
    patterns = scan.generic_patterns()
    if not source:
        return patterns, "no denylist configured - generic patterns only"
    deny = scan.load_denylist(Path(source))
    if not deny:
        return patterns, "the denylist is empty - generic patterns only"
    return patterns + deny, f"denylist loaded ({len(deny)} patterns)"


def owner_of(url: str) -> str | None:
    """The account in a GitHub remote's URL, which scan.py allows inside github.com links."""
    m = re.search(r"github[^/:]*(?::\d+)?[:/]+([^/:]+)/[^/]+/?$", url, re.IGNORECASE)
    return m.group(1) if m and scan.GITHUB_ACCOUNT.fullmatch(m.group(1)) else None


# --------------------------------------------------------------------------- #
# pre-push
# --------------------------------------------------------------------------- #


def published_refs(remote: str, url: str) -> list[str]:
    """Commits this clone knows the remote has: its remote-tracking refs."""
    names = git("remote").decode("utf-8", "replace").split()
    if remote not in names:               # pushed by URL: use the remotes with that same URL
        names = [n for n in names
                 if url in git("remote", "get-url", "--all", n).decode("utf-8", "replace").split("\n")]
    else:
        names = [remote]
    return [sha for n in names for sha in
            git("for-each-ref", "--format=%(objectname)", f"refs/remotes/{n}/").decode().split()]


def pre_push(remote: str, url: str, updates: str) -> int:
    pushed = [line.split() for line in updates.splitlines() if line.strip()]
    if any(len(u) != 4 for u in pushed):
        raise CheckError("unexpected input from git push")
    pushed = [u for u in pushed if not is_zero(u[1])]     # a deletion publishes nothing
    if not pushed:
        return 0
    patterns, state = load_patterns()

    with Objects() as objects:
        allow = []
        for _, sha, _, _ in pushed:
            rules = objects.get(f"{sha}:{ALLOWLIST_PATH}")
            allow += scan.parse_allowlist(rules[1].decode("utf-8", "replace")) if rules else []
        checker = Checker(patterns, allow, owner_of(url))

        for _, sha, remote_ref, _ in pushed:
            checker.check_name("branch or tag name", re.sub(r"^refs/(heads|tags)/", "", remote_ref))
            obj = objects.get(sha)
            while obj and obj[0] == "tag":                # an annotated tag carries a message
                head, _, message = obj[1].decode("utf-8", "replace").partition("\n\n")
                checker.check_text("tag message", message)
                obj = objects.get(head.split()[1])

        known = published_refs(remote, url) + [
            old for _, _, _, old in pushed if not is_zero(old) and objects.get(old)]
        revs = [sha for _, sha, _, _ in pushed] + [f"^{sha}" for sha in dict.fromkeys(known)]
        commits = git("rev-list", "--stdin", stdin="\n".join(revs + [""]).encode()).decode().split()
        for sha in commits:
            message = objects.get(sha)[1].decode("utf-8", "replace").partition("\n\n")[2]
            checker.check_text(f"commit {sha[:10]} message", message)
        changes = git("diff-tree", "--stdin", "--root", "-r", "-c", "--raw", "-z", "--no-abbrev",
                      "--no-renames", stdin="\n".join(commits + [""]).encode()) if commits else b""
        for change in raw_changes(changes):
            checker.check_change(objects, change)

    say = lambda text: print(text, file=sys.stderr)       # noqa: E731  (stdout may be --porcelain)
    say(f"scrub: {len(commits)} new commit(s) checked, {state}")
    if checker.unscanned:
        say("scrub: these files cannot be scanned, look at them yourself:")
        say_list(say, list(checker.unscanned))
    if not checker.findings:
        return 0
    say("scrub: PUSH STOPPED. Nothing was sent. Findings (place, rule):")
    say_list(say, [f"{where}  {rule}" for where, rule in checker.findings])
    say("Rewrite the unpushed commits that hold these; a later commit that removes the text is not\n"
        "enough. For a real exception see 'The scrub gate' in docs/oss/CONTRIBUTING.md.")
    return 1


def say_list(say, items: list[str], prefix: str = "  ") -> None:
    for item in items[:MAX_LISTED]:
        say(prefix + item)
    if len(items) > MAX_LISTED:
        say(f"{prefix}... and {len(items) - MAX_LISTED} more")


# --------------------------------------------------------------------------- #
# pull-request (CI)
# --------------------------------------------------------------------------- #


def pull_request(owner: str | None) -> int:
    """HEAD is the checked-out merge commit, and its first parent the base branch."""
    patterns, state = load_patterns()
    allow = scan.load_allowlist(Path(ALLOWLIST_PATH))
    checker = Checker(patterns, allow, owner)
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    pr = event.get("pull_request")
    if pr:
        checker.check_name("branch name", pr["head"]["ref"])
        checker.check_text("pull request title", pr["title"] or "")
        # Dependabot's body quotes the public release notes of the dependency.
        if pr["user"]["login"] != "dependabot[bot]":
            checker.check_text("pull request body", pr["body"] or "")
    changes = git("diff-tree", "-r", "--raw", "-z", "--no-abbrev", "--no-renames", "HEAD^1", "HEAD")
    with Objects() as objects:
        for change in raw_changes(changes):
            checker.check_change(objects, change, content=False)   # scan.py reads the contents

    lines = ["## Pull request text and changed files", "", f"Scrub patterns: {state}.", ""]
    if checker.findings:
        lines += ["**Findings** (place, rule):", ""]
        say_list(lines.append, [f"`{where}` `{rule}`" for where, rule in checker.findings], "- ")
        lines += ["", "Edit the title or body to run this check again.", ""]
    if checker.unscanned:
        lines += ["**Needs a human look**: these new or changed files cannot be scanned.", ""]
        say_list(lines.append, [f"`{path}`" for path in checker.unscanned], "- ")
        lines.append("")
    if not checker.findings and not checker.unscanned:
        lines += ["No findings, and no file that needs a human look.", ""]
    print("\n".join(lines))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    return 1 if checker.findings else 0


# --------------------------------------------------------------------------- #
# install
# --------------------------------------------------------------------------- #


def install(denylist: str | None) -> int:
    if git("config", "--get", "core.hooksPath", ok=(0, 1)).strip():
        raise CheckError("core.hooksPath is set, so git ignores this clone's own hooks directory; "
                         "unset it, or call `outgoing.py pre-push \"$@\"` from your own pre-push hook")
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir").decode("utf-8").strip()
    hooks = Path(common) / "hooks"
    hook = hooks / "pre-push"
    if hook.exists() and HOOK_MARK not in hook.read_text(encoding="utf-8", errors="replace"):
        raise CheckError("this clone already has another pre-push hook; it was left as it is")
    if denylist:
        path = Path(denylist).expanduser().resolve()
        scan.load_denylist(path)                          # readable and valid, or stop here
        git("config", "--local", "scrub.denylist", path.as_posix())
    target = hooks / "scrub"
    target.mkdir(parents=True, exist_ok=True)
    for name in ("outgoing.py", "scan.py"):
        shutil.copyfile(Path(__file__).resolve().parent / name, target / name)
    command = " ".join(shlex.quote(Path(p).as_posix()) for p in (sys.executable, target / "outgoing.py"))
    hook.write_text(f"#!/bin/sh\n{HOOK_MARK}: written by tools/scrub/outgoing.py install\n"
                    f"exec {command} pre-push \"$@\"\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    print(f"scrub: pre-push hook is on for this clone and its worktrees; {load_patterns()[1]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("install", help="turn the pre-push hook on for this clone")
    p.add_argument("--denylist", metavar="FILE", help="remember this denylist file (kept outside the repo)")
    p = sub.add_parser("pre-push", help="run by the hook; reads git's ref list on stdin")
    p.add_argument("remote")
    p.add_argument("url")
    p = sub.add_parser("pull-request", help="run by the scrub workflow")
    p.add_argument("--mask-github-owner", metavar="NAME", help="as in scan.py")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        if args.command == "install":
            return install(args.denylist)
        if args.command == "pull-request":
            return pull_request(args.mask_github_owner)
        return pre_push(args.remote, args.url, sys.stdin.buffer.read().decode("utf-8", "replace"))
    except (CheckError, scan.ConfigError) as exc:
        print(f"scrub: the check could not run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

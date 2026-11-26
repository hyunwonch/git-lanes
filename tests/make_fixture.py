#!/usr/bin/env python3
"""Build a small synthetic git repository that exercises every case git-lanes handles.

Usage: python3 make_fixture.py <empty-folder>
Creates <folder>/origin.git (bare, plays the remote) and <folder>/repo (the working clone).
All dates are fixed, so the history is the same on every run (commit ids differ only
if git's object format differs).
"""

import os
import subprocess
import sys
from pathlib import Path

EVIL = "</script><script>alert(1)</script> fix & <b>bold</b>"


def git(cwd, *args, date=None, cdate=None, author=None):
    env = dict(os.environ)
    env.update({
        "GIT_AUTHOR_NAME": "Ada Example", "GIT_AUTHOR_EMAIL": "ada@example.invalid",
        "GIT_COMMITTER_NAME": "Ada Example", "GIT_COMMITTER_EMAIL": "ada@example.invalid",
        "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(cwd), "LC_ALL": "C",
    })
    if author:
        env["GIT_AUTHOR_NAME"] = author
        env["GIT_AUTHOR_EMAIL"] = author.split()[0].lower() + "@example.invalid"
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = cdate or date
    return subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "init.defaultBranch=main",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"] + list(args),
                          cwd=str(cwd), env=env, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout.decode("utf-8", "replace").strip()


def write(root, rel, text):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(str(p), "w", encoding="utf-8", newline="\n") as fh:  # LF on every OS, so commit ids match
        fh.write(text)


def build(base):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    origin = base / "origin.git"
    repo = base / "repo"
    git(base, "init", "-q", "--bare", str(origin))
    git(base, "init", "-q", str(repo))
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")  # git < 2.28 has no init.defaultBranch
    git(repo, "remote", "add", "origin", str(origin))

    d = "2024-03-0{} 10:00:00 +0100"
    # 1 root commit: three lanes
    write(repo, "README.md", "hello\n")
    write(repo, "a/one.txt", "1\n")
    write(repo, "b/two.txt", "2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Initial layout", date=d.format(1))
    # 2 one lane
    write(repo, "a/x.txt", "x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Add a/x", date=d.format(2))
    # 3 multi-lane, unicode path, nested packages
    write(repo, "a/y.txt", "y\n")
    write(repo, "b/z.txt", "z\n")
    write(repo, "docs/naïve 文件.md", "unicode\n")
    write(repo, "packages/foo/src/index.js", "f\n")
    write(repo, "packages/bar/lib.js", "b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Touch a, b, docs and packages", date=d.format(3))
    git(repo, "tag", "-a", "a/v1.0", "-m", "Release a 1.0", date=d.format(3))
    git(repo, "tag", "foo@1.2.0", date=d.format(3))
    # 4 move a file from lane b to lane a
    git(repo, "mv", "b/two.txt", "a/two.txt")
    git(repo, "commit", "-q", "-m", "Move two from b to a", date=d.format(4))
    git(repo, "tag", "b@2.0", date=d.format(4))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "branch", "--set-upstream-to=origin/main", "main")
    # 5 side branch and a merge
    git(repo, "checkout", "-q", "-b", "feature")
    write(repo, "c/new.txt", "c\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Add c on a branch", date=d.format(5))
    git(repo, "checkout", "-q", "main")
    write(repo, "a/after.txt", "after\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Work on main", date=d.format(6))
    git(repo, "merge", "-q", "--no-ff", "feature", "-m", "Merge feature", date=d.format(7))
    git(repo, "tag", "-a", "v3.0", "-m", "Repo release 3.0", date=d.format(7))
    # 6 hostile subject, local only
    write(repo, "c/evil.txt", "e\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", EVIL, date=d.format(8))
    return repo


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(build(sys.argv[1]))

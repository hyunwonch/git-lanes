#!/usr/bin/env python3
"""git-lanes: show the commits and tags of one git repository as lanes, one lane per folder.

Reads the repository with plain `git` commands (read-only), groups every commit by the
folders it touched, links tags to lanes, marks what is on the upstream branch, merges
hand-written notes, and writes:

  git-lanes.json   one file with everything (schema "git-lanes/1")
  index.html       a self-contained viewer (no network, data inlined)
  commits.json, tags.json, lanes.json   (with --format ...,split: flat arrays for data tools)

Standard library only. Python 3.8+, git 2.20+.
Run `python3 git_lanes.py --help` for the options.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import subprocess
import sys
from collections import OrderedDict, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

TOOL_VERSION = "1.0.0"
SCHEMA = "git-lanes/1"
ROOT_LANE = "(root)"
REPO_WIDE = "(repo)"
OTHER_LANE = "(other)"

# `git log -z` output is split on NUL, which git never allows inside a commit message,
# author, tag message or path. Each commit header starts with this marker token; the
# marker can only be mistaken for a status token, and status tokens look like "M" or "R100".
_MARK = "@@git-lanes@@"
_HEADER_FIELDS = ["%H", "%P", "%an", "%ae", "%aI", "%cI", "%s", "%b"]
_STATUS = re.compile(r"^[ACDMRTUXB][0-9]{0,3}$")


class GitError(RuntimeError):
    pass


# --------------------------------------------------------------------------- git access


def run_git(repo: Path, args: Sequence[str], check: bool = True) -> str:
    """Run one git command read-only and return stdout as text (UTF-8, errors replaced)."""
    cmd = ["git", "-C", str(repo), "-c", "core.quotepath=false", "-c", "log.showSignature=false"]
    cmd += list(args)
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"  # never take index.lock: we only read
    env["LC_ALL"] = env.get("LC_ALL", "C")
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    except FileNotFoundError as exc:  # git not installed
        raise GitError("git was not found on PATH") from exc
    out = proc.stdout.decode("utf-8", errors="replace")
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise GitError("git {} failed: {}".format(" ".join(args[:3]), err.splitlines()[-1] if err else proc.returncode))
    return out


def git_version(repo: Path) -> Tuple[int, int]:
    text = run_git(repo, ["--version"])
    m = re.search(r"(\d+)\.(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def try_git(repo: Path, args: Sequence[str]) -> Optional[str]:
    try:
        out = run_git(repo, args)
    except GitError:
        return None
    out = out.strip()
    return out or None


# --------------------------------------------------------------------------- path rules


def glob_to_regex(pattern: str) -> re.Pattern:
    """Translate a path glob to a regex.

    `**` matches any number of folders, `*` matches inside one path part, `?` one character.
    A pattern without glob characters matches that path and everything below it.
    """
    pat = pattern.strip().replace("\\", "/")
    while pat.startswith("./"):
        pat = pat[2:]
    if pat in (".", "/"):
        pat = ""
    pat = pat.lstrip("/")
    if not any(ch in pat for ch in "*?["):
        pat = pat.rstrip("/")
        if not pat:
            return re.compile(r"^.*$")
        return re.compile("^" + re.escape(pat) + r"(/.*)?$")
    out = []
    i = 0
    while i < len(pat):
        c = pat[i]
        if pat.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
            continue
        if pat.startswith("**", i):
            out.append(r".*")
            i += 2
            continue
        if c == "*":
            out.append(r"[^/]*")
        elif c == "?":
            out.append(r"[^/]")
        elif c == "[":
            # character class: [abc], [a-z], [!abc] or [^abc] (negated); a "]" right after the
            # opening (or after the negation) is a literal "]"; an unclosed "[" is a literal "["
            j = i + 1
            neg = j < len(pat) and pat[j] in "!^"
            if neg:
                j += 1
            start = j
            if j < len(pat) and pat[j] == "]":
                j += 1
            k = pat.find("]", j)
            if k == -1:
                out.append(r"\[")
            else:
                body = pat[start:k].replace("\\", "\\\\").replace("[", "\\[")
                if body.startswith("^"):
                    body = "\\" + body
                body = body.replace("]", "\\]")
                out.append("[" + ("^" if neg else "") + body + "]")
                i = k
        else:
            out.append(re.escape(c))
        i += 1
    if pat.endswith("/"):
        out.append(r".*")
    try:
        return re.compile("^" + "".join(out) + "$")
    except re.error:  # anything still malformed: match the pattern text literally
        return re.compile("^" + re.escape(pat.rstrip("/")) + r"(/.*)?$")


class LaneRules:
    """Decide which lane a path belongs to."""

    def __init__(self, mode: str = "auto", depth: int = 1, rules: Optional[List[dict]] = None,
                 fallback: str = "auto", ignore: Optional[List[str]] = None, root_lane: str = ROOT_LANE,
                 expand: Optional[List[str]] = None):
        self.mode = mode  # "auto" (folders at a depth) or "rules"
        self.depth = max(1, int(depth))
        # folders whose children are lanes of their own (apps/web, packages/ui, ...)
        self.expand = sorted({e.strip().strip("/") for e in (expand or []) if e.strip().strip("/")},
                             key=lambda e: (-e.count("/"), e))
        self.fallback = fallback  # for rules mode: "auto" | "other" | "drop"
        self.root_lane = root_lane
        self.rules = []  # (lane_id, [regex])
        for r in rules or []:
            lane = str(r.get("name") or r.get("id") or "").strip()
            paths = r.get("paths") or []
            if isinstance(paths, str):
                paths = [paths]
            if lane and paths:
                self.rules.append((lane, [glob_to_regex(p) for p in paths]))
        self.ignore = [glob_to_regex(p) for p in (ignore or [])]
        self._cache: Dict[str, Optional[str]] = {}

    def folder_lane(self, path: str) -> str:
        parts = path.split("/")
        if len(parts) <= 1:
            return self.root_lane
        lane = None
        for e in self.expand:
            ep = e.split("/")
            if parts[: len(ep)] == ep and len(parts) > len(ep) + 1:
                lane = "/".join(parts[: min(max(len(ep) + 1, self.depth), len(parts) - 1)])
                break
        if lane is None:
            lane = "/".join(parts[: min(self.depth, len(parts) - 1)])
        if lane in (self.root_lane, ROOT_LANE, REPO_WIDE, OTHER_LANE):
            lane += "/"  # a folder that happens to be named like a special lane stays a folder
        return lane

    def lane_of(self, path: str) -> Optional[str]:
        hit = self._cache.get(path, "\0")
        if hit != "\0":
            return hit
        lane: Optional[str]
        if any(rx.match(path) for rx in self.ignore):
            lane = None
        elif self.mode == "rules":
            lane = None
            for lane_id, rxs in self.rules:
                if any(rx.match(path) for rx in rxs):
                    lane = lane_id
                    break
            if lane is None:
                if self.fallback == "auto":
                    lane = self.folder_lane(path)
                elif self.fallback == "other":
                    lane = OTHER_LANE
                else:
                    lane = None
        else:
            lane = self.folder_lane(path)
        self._cache[path] = lane
        return lane


# --------------------------------------------------------------------------- reading history


def parse_status(toks: List[str], i: int) -> Tuple[List[Tuple[str, Optional[str], str]], int]:
    """Read `--name-status -z` entries from toks[i:] until the next commit marker.

    Returns the (code, old_path, new_path) entries and the index of the marker (or the end).
    """
    entries = []
    while i < len(toks):
        st = toks[i].strip("\n")
        if st == _MARK:
            break
        if not _STATUS.match(st):  # empty separator token (or anything unexpected)
            i += 1
            continue
        code = st[0]
        if code in "RC" and i + 2 < len(toks):
            entries.append((code, toks[i + 1], toks[i + 2]))
            i += 3
        elif code not in "RC" and i + 1 < len(toks):
            entries.append((code, None, toks[i + 1]))
            i += 2
        else:
            i += 1
    return entries, i


def parse_log(text: str) -> List[dict]:
    """Parse `git log -z --name-status --format=%x00<MARK>%x00<fields joined by %x00>` output."""
    toks = text.split("\0")
    n_fields = len(_HEADER_FIELDS)
    commits = []
    i = 0
    while i < len(toks):
        if toks[i].strip("\n") != _MARK:
            i += 1
            continue
        fields = (toks[i + 1 : i + 1 + n_fields] + [""] * n_fields)[:n_fields]
        sha, parents, author, email, adate, cdate, subject, body = fields
        entries, i = parse_status(toks, i + 1 + n_fields)
        commits.append({
            "sha": sha.strip(),
            "parents": [p for p in parents.split() if p],
            "author": author,
            "email": email,
            "date": adate,
            "committed": cdate,
            "subject": subject,
            "body": body.strip("\n"),
            "entries": entries,
        })
    return commits


def first_parent_entries(repo: Path, sha: str, parent: str) -> List[Tuple[str, Optional[str], str]]:
    """Files a merge changed against its first parent (used for git older than 2.31)."""
    text = run_git(repo, ["diff-tree", "-r", "-z", "--name-status", "-M", "--no-commit-id", parent, sha, "--"])
    entries, _ = parse_status(text.split("\0"), 0)
    return entries


def read_history(repo: Path, revs: List[str], since: Optional[str], max_commits: Optional[int],
                 first_parent: bool, gitver: Tuple[int, int]) -> List[dict]:
    fmt = "%x00" + _MARK + "%x00" + "%x00".join(_HEADER_FIELDS)
    args = ["log", "-z", "--name-status", "-M", "--date-order", "--format=" + fmt]
    exact_merges = gitver >= (2, 31)
    if exact_merges:
        args.append("--diff-merges=first-parent")
    if first_parent:
        args.append("--first-parent")
    if since:
        args.append("--since=" + since)
    if max_commits:
        args.append("--max-count={}".format(int(max_commits)))
    args += revs
    args.append("--")
    commits = parse_log(run_git(repo, args))
    if not exact_merges:
        # older git prints no files for merges here; ask for the first-parent diff of each one
        for c in commits:
            if len(c["parents"]) > 1:
                c["entries"] = first_parent_entries(repo, c["sha"], c["parents"][0])
    return commits


_TAG_FIELDS = [
    "%(refname)", "%(objectname)", "%(objecttype)", "%(*objectname)", "%(*objecttype)",
    "%(taggerdate:iso-strict)", "%(creatordate:iso-strict)", "%(taggername)", "%(contents:subject)",
]


def read_tags(repo: Path) -> List[dict]:
    # every field ends with NUL; for-each-ref adds a newline after each record
    fmt = "".join(f + "%00" for f in _TAG_FIELDS)
    toks = run_git(repo, ["for-each-ref", "--format=" + fmt, "refs/tags"]).split("\0")
    n = len(_TAG_FIELDS)
    tags = []
    for k in range(0, len(toks) - n + 1, n):
        f = toks[k : k + n]
        f[0] = f[0].lstrip("\n")
        refname, obj, otype, deref, dtype, tdate, cdate, tagger, subject = f
        if not refname.startswith("refs/tags/"):
            continue
        name = refname[len("refs/tags/"):]
        annotated = otype == "tag"
        target = deref if annotated else obj
        ttype = dtype if annotated else otype
        if annotated and dtype == "tag":  # tag of a tag: peel to the commit, by full ref name
            peeled = try_git(repo, ["rev-parse", "--verify", "-q", refname + "^{commit}"])
            target, ttype = (peeled, "commit") if peeled else (target, dtype)
        tags.append({
            "name": name,
            "target": target,
            "target_type": ttype,
            "object": obj if annotated else None,
            "annotated": annotated,
            "date": tdate or cdate or None,
            "tagger": tagger or None,
            "subject": subject if annotated else None,
        })
    return tags


def read_upstream(repo: Path, upstream: Optional[str], revs: List[str], warnings: List[str]) -> Optional[dict]:
    """The ref to compare with, and how many commits of `revs` it lacks (ahead) or has extra (behind)."""
    if upstream in ("none", ""):
        return None
    ref = upstream
    if ref is None:
        ref = try_git(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"])
        if not ref:
            return None
    sha = try_git(repo, ["rev-parse", "--verify", "-q", ref + "^{commit}"])
    if not sha:
        if upstream is not None:  # asked for by name: say so instead of silently dropping it
            warnings.append("upstream {} not found; nothing is marked as pushed".format(upstream))
        return None
    ahead = try_git(repo, ["rev-list", "--count"] + revs + ["--not", ref, "--"])
    behind = try_git(repo, ["rev-list", "--count", ref, "--not"] + revs + ["--"])
    return {"ref": ref, "sha": sha,
            "ahead": int(ahead) if ahead and ahead.isdigit() else None,
            "behind": int(behind) if behind and behind.isdigit() else None}


def read_not_on(repo: Path, revs: List[str], ref: str) -> set:
    text = run_git(repo, ["rev-list"] + revs + ["--not", ref, "--"], check=False)
    return {line.strip() for line in text.splitlines() if line.strip()}


def read_remote_updates(repo: Path, ref: str) -> List[dict]:
    """Best effort: the local reflog of the upstream ref (updates seen by this clone only)."""
    text = run_git(repo, ["reflog", "show", "--date=iso-strict", "--format=%H%x00%gd%x00%gs%x00", ref, "--"],
                   check=False)
    toks = text.split("\0")
    out = []
    for k in range(0, len(toks) - 2, 3):
        sha, selector, action = toks[k].lstrip("\n"), toks[k + 1], toks[k + 2]
        if not sha:
            continue
        m = re.search(r"@\{(.+)\}$", selector)
        when = m.group(1) if m else None
        low = action.lower()
        kind = "push" if "push" in low else ("fetch" if ("fetch" in low or "pull" in low) else "update")
        # the raw reflog message is not kept: it can name remote URLs and local paths
        out.append({"ref": ref, "sha": sha, "date": when, "kind": kind})
    return out


# --------------------------------------------------------------------------- config and notes


def load_json(path: Optional[Path], what: str) -> dict:
    if not path:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        raise SystemExit("{} file not found: {}".format(what, path))
    except json.JSONDecodeError as exc:
        raise SystemExit("{} file is not valid JSON ({}): {}".format(what, exc, path))
    if not isinstance(data, dict):
        raise SystemExit("{} file must hold a JSON object: {}".format(what, path))
    return data


def find_default(repo: Path, names: Iterable[str], warnings: List[str]) -> Optional[Path]:
    """A side file found in the repository; one that resolves outside it (a symlink) is skipped."""
    for n in names:
        p = repo / n
        if p.is_file():
            if not _inside(p, repo):
                warnings.append("{} points outside the repository; ignored".format(n))
                return None
            return p
    return None


def whole_number(value: object, name: str, minimum: int) -> int:
    """An integer from the CLI or a config: a JSON integer or a string of digits, nothing looser."""
    ok = (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, str) and re.fullmatch(r"\s*-?[0-9]+\s*", value) is not None)
    if not ok or int(value) < minimum:
        raise SystemExit("{} must be a whole number of at least {}, not {!r}".format(name, minimum, value))
    return int(value)


# --------------------------------------------------------------------------- tag to lane


def tag_lane_candidates(name: str) -> List[str]:
    """Lane names a tag may carry by common monorepo conventions."""
    cands = []
    if "/" in name:  # lane/v1.2, packages/foo/v1
        cands.append(name.rsplit("/", 1)[0])
        cands.append(name.split("/", 1)[0])
    m = re.match(r"^(@?[^@]+)@v?\d", name)  # foo@1.2.3, @scope/foo@1.2
    if m:
        cands.append(m.group(1))
    # foo-v1.2, foo_1.0, web-2-v1.0 (tries "web-2" before "web"), api_v2_rc1
    cuts = [m.start() for m in re.finditer(r"[-_]v?\d", name) if m.start() > 0]
    cands += [name[:c] for c in reversed(cuts)]
    out = []
    for c in cands:
        c = c.strip("/")
        if c and c not in out:
            out.append(c)
    return out


AMBIGUOUS = "\0ambiguous"


def match_lane(candidate: str, lane_ids: List[str], aliases: Dict[str, str]) -> Optional[str]:
    """Lane id for a name taken from a tag; AMBIGUOUS when the name fits several lanes."""
    if candidate in lane_ids:
        return candidate
    key = candidate.lower()
    if key in aliases:
        return aliases[key]
    base = candidate.rsplit("/", 1)[-1].lower()
    return aliases.get(base)


# --------------------------------------------------------------------------- build


def iso_epoch(value: Optional[str]) -> float:
    """Seconds since the epoch for an ISO 8601 date with offset (0 when missing or unreadable)."""
    if not value:
        return 0.0
    try:
        return _dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def resolve_sha(prefix: str, shas: List[str]) -> Optional[str]:
    prefix = prefix.lower().strip()
    if len(prefix) < 4:
        return None
    hits = [s for s in shas if s.startswith(prefix)]
    return hits[0] if len(hits) == 1 else None


_REV_OPTIONS = re.compile(r"^--(?:all|branches|tags|remotes)(?:=[^-\s][^\s]*)?$")


def check_revs(revs: List[object], source: str) -> List[str]:
    """Revisions reach `git log` and `git rev-list` before "--": refuse anything that git would
    read as an option (for example --output=<file>), except the ref-selecting ones."""
    out = []
    for r in revs:
        r = str(r)
        if not r or r.startswith("-") and not _REV_OPTIONS.match(r):
            raise SystemExit("{}: {!r} is not accepted; give revisions or ranges, or one of --all, "
                             "--branches[=<pattern>], --tags[=<pattern>], --remotes[=<pattern>]".format(source, r))
        out.append(r)
    return out


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def build(repo: Path, opts: argparse.Namespace) -> dict:
    repo = repo.resolve()
    top = try_git(repo, ["rev-parse", "--show-toplevel"])
    if not top:
        raise SystemExit("not a git repository: {}".format(repo))
    repo = Path(top)
    gitver = git_version(repo)
    warnings: List[str] = []

    # A config found inside the repository may come from someone else (a cloned project), so
    # what it says is checked: revisions and refs never reach git as options, and its notes
    # file must sit inside the repository. A config passed with --config is the user's own.
    cfg_path = Path(opts.config) if opts.config else find_default(repo, [".git-lanes.json"], warnings)
    cfg_trusted = bool(opts.config)
    cfg = load_json(cfg_path, "config")
    if opts.notes:
        notes_path: Optional[Path] = Path(opts.notes)
    elif cfg.get("notes"):
        notes_path = Path(str(cfg["notes"]))
        if not notes_path.is_absolute() and cfg_path:
            notes_path = cfg_path.parent / notes_path
        if not cfg_trusted and not _inside(notes_path, repo):
            warnings.append("notes file {} named by {} is outside the repository; ignored "
                            "(pass --notes or --config to use it)".format(cfg["notes"], cfg_path.name))
            notes_path = None
    else:
        notes_path = find_default(repo, [".git-lanes-notes.json"], warnings)
    notes = load_json(notes_path, "notes")
    for key, kind in (("lanes", list), ("tags", list), ("ignore", list), ("expand", list)):
        if isinstance(cfg.get(key), str) and key in ("ignore", "expand"):
            cfg[key] = [cfg[key]]
        val = cfg.get(key)
        if val is not None and (not isinstance(val, kind) or
                                (key in ("lanes", "tags") and not all(isinstance(r, dict) for r in val))):
            raise SystemExit("config '{}' must be a list{}".format(
                key, " of objects" if key in ("lanes", "tags") else " of strings"))
        if key in ("ignore", "expand") and val and not all(isinstance(e, str) for e in val):
            raise SystemExit("config '{}' must be a list of strings".format(key))
    for r in cfg.get("lanes") or []:
        p = r.get("paths")
        if p is not None and not isinstance(p, str) and not (
                isinstance(p, list) and all(isinstance(e, str) for e in p)):
            raise SystemExit("config lane {!r}: 'paths' must be a string or a list of strings".format(
                r.get("name") or r.get("id")))

    # lane rules: the CLI wins over the config
    lanes_opt = opts.lanes or cfg.get("lanes_mode") or ("rules" if cfg.get("lanes") else "auto")
    depth = 1
    mode = "auto"
    m = re.match(r"^depth:(\d+)$", str(lanes_opt))
    if m and int(m.group(1)) >= 1:
        depth = int(m.group(1))
    elif lanes_opt == "rules":
        mode = "rules"
    elif lanes_opt != "auto":
        raise SystemExit("--lanes must be auto, depth:N (N >= 1) or rules, not {!r}".format(lanes_opt))
    if cfg.get("depth") is not None and not opts.lanes and not m:
        depth = whole_number(cfg["depth"], "config 'depth'", 1)
    expand = opts.expand.split(",") if opts.expand else cfg.get("expand")
    if isinstance(expand, str):
        expand = [expand]
    rules = LaneRules(mode=mode, depth=depth, rules=cfg.get("lanes"), fallback=cfg.get("fallback", "auto"),
                      ignore=cfg.get("ignore"), root_lane=cfg.get("root_lane") or ROOT_LANE, expand=expand)
    if mode == "rules" and not rules.rules:
        warnings.append("lanes mode 'rules' but the config has no lanes; folders are used instead")
        rules.mode = "auto"

    # history
    cfg_revs = cfg.get("revs") or []
    if isinstance(cfg_revs, str):
        cfg_revs = [cfg_revs]
    revs = check_revs(list(opts.rev or cfg_revs), "--rev" if opts.rev else "config 'revs'")
    if opts.all:
        revs = ["--branches", "--tags"]
    if not revs:
        revs = ["HEAD"]
    head_sha = try_git(repo, ["rev-parse", "--verify", "-q", "HEAD"])
    branch = try_git(repo, ["symbolic-ref", "--short", "-q", "HEAD"])
    if not head_sha:
        raise SystemExit("the repository has no commits yet")
    max_commits = opts.max_commits if opts.max_commits is not None else cfg.get("max_commits")
    if max_commits is not None:
        max_commits = whole_number(max_commits, "max_commits", 1)
    since = opts.since or cfg.get("since")
    # read one commit more than asked, so "truncated" is only claimed when something was cut
    raw = read_history(repo, revs, since, max_commits + 1 if max_commits else None, opts.first_parent, gitver)
    truncated = bool(max_commits and len(raw) > max_commits)
    if truncated:
        raw = raw[:max_commits]

    shallow = try_git(repo, ["rev-parse", "--is-shallow-repository"]) == "true"
    boundary = set()
    if shallow:
        rel = try_git(repo, ["rev-parse", "--git-path", "shallow"])
        spath = Path(rel) if rel and Path(rel).is_absolute() else repo / (rel or ".git/shallow")
        try:
            boundary = {l.strip() for l in spath.read_text(encoding="utf-8").splitlines() if l.strip()}
        except OSError:
            boundary = set()
        warnings.append("shallow clone: history stops at {} boundary commit(s); a boundary commit lists every "
                        "file it holds as added. Run `git fetch --unshallow` for the full history.".format(
                            len(boundary) or "its"))

    upstream_ref = opts.upstream if opts.upstream is not None else cfg.get("upstream")
    if upstream_ref is not None and str(upstream_ref).startswith("-"):
        raise SystemExit("upstream ref {!r} looks like an option; refused".format(upstream_ref))
    upstream = read_upstream(repo, upstream_ref, revs, warnings)
    not_on_upstream = read_not_on(repo, revs, upstream["ref"]) if upstream else set()

    max_files = opts.max_files if opts.max_files is not None else cfg.get("max_files")
    max_files = 200 if max_files is None else whole_number(max_files, "max_files", 0)
    include_emails = opts.emails or bool(cfg.get("emails"))
    include_body = opts.body or bool(cfg.get("body"))

    lane_stats: Dict[str, dict] = OrderedDict()
    commits = []
    sha_index = {}
    for c in raw:
        per_lane: Dict[str, dict] = OrderedDict()
        total = 0
        for code, old, new in c["entries"]:
            # one (lane, entry) per side; a move between lanes shows in both lanes
            placed = []
            if old is None:
                lane = rules.lane_of(new)
                if lane is not None:
                    placed.append((lane, {"s": code, "p": new}))
            else:
                lane_old, lane_new = rules.lane_of(old), rules.lane_of(new)
                if lane_old is not None and lane_old == lane_new:
                    placed.append((lane_new, {"s": code, "p": new, "from": old}))
                else:
                    if lane_old is not None:
                        placed.append((lane_old, {"s": code + "-out", "p": old, "to": new}))
                    if lane_new is not None:
                        placed.append((lane_new, {"s": code + "-in", "p": new, "from": old}))
            for lane, entry in placed:
                slot = per_lane.setdefault(lane, {"files": 0, "status": defaultdict(int), "paths": []})
                slot["files"] += 1
                slot["status"][entry["s"]] += 1
                if len(slot["paths"]) < max_files:
                    slot["paths"].append(entry)
            if placed:
                total += 1
        lanes_out = OrderedDict()
        for lane, slot in per_lane.items():
            lanes_out[lane] = {
                "files": slot["files"],
                "status": dict(sorted(slot["status"].items())),
                "paths": slot["paths"],
                "more": max(0, slot["files"] - len(slot["paths"])),
            }
            st = lane_stats.setdefault(lane, {"commits": 0, "files": 0, "first": None, "last": None,
                                               "last_sha": None, "last_subject": None})
            st["commits"] += 1
            st["files"] += slot["files"]
        rec = OrderedDict()
        rec["sha"] = c["sha"]
        rec["short"] = c["sha"][:7]
        rec["parents"] = c["parents"]
        rec["merge"] = len(c["parents"]) > 1
        rec["author"] = c["author"]
        if include_emails:
            rec["email"] = c["email"]
        rec["date"] = c["date"]
        rec["committed"] = c["committed"]
        rec["subject"] = c["subject"]
        if include_body and c["body"]:
            rec["body"] = c["body"]
        rec["files"] = total
        rec["lanes"] = lanes_out
        rec["on_upstream"] = (c["sha"] not in not_on_upstream) if upstream else None
        if c["sha"] in boundary:
            rec["boundary"] = True  # shallow clone: git has no parents for this commit
        rec["tags"] = []
        commits.append(rec)
        sha_index[c["sha"]] = rec

    # first/last per lane by author date (rebases and cherry-picks make history order and
    # author dates disagree); last_sha/last_subject are the newest commit in history order
    for rec in commits:  # newest first
        t = iso_epoch(rec["date"])
        for lane in rec["lanes"]:
            st = lane_stats[lane]
            if st["last_sha"] is None:
                st["last_sha"], st["last_subject"] = rec["sha"], rec["subject"]
            if st["first"] is None or t < iso_epoch(st["first"]):
                st["first"] = rec["date"]
            if st["last"] is None or t > iso_epoch(st["last"]):
                st["last"] = rec["date"]

    # lanes, in config order first, then by activity; the root and "(other)" lanes go last
    def is_special(lid: str) -> bool:
        return lid in (rules.root_lane, OTHER_LANE)

    lane_meta = notes.get("lanes", {}) if isinstance(notes.get("lanes"), dict) else {}
    cfg_order = [lid for lid, _ in rules.rules] if rules.mode == "rules" else []
    order = [l for l in cfg_order if l in lane_stats]
    rest = [l for l in lane_stats if l not in order]
    special = [l for l in rest if is_special(l)]
    rest = sorted([l for l in rest if not is_special(l)], key=lambda l: (-lane_stats[l]["commits"], l))
    order += rest + special
    cfg_paths = {}
    for r in cfg.get("lanes") or []:
        lid = str(r.get("name") or r.get("id") or "")
        p = r.get("paths") or []
        cfg_paths[lid] = [p] if isinstance(p, str) else list(p)
    lanes = []
    aliases: Dict[str, str] = {}
    for lid in order:
        st = lane_stats[lid]
        meta = lane_meta.get(lid, {}) if isinstance(lane_meta.get(lid, {}), dict) else {}
        cfg_lane = next((r for r in cfg.get("lanes") or [] if str(r.get("name") or r.get("id")) == lid), {})
        lane = OrderedDict()
        lane["id"] = lid
        lane["title"] = meta.get("title") or cfg_lane.get("title") or lid
        if meta.get("description") or cfg_lane.get("description"):
            lane["description"] = meta.get("description") or cfg_lane.get("description")
        if meta.get("color") or cfg_lane.get("color"):
            lane["color"] = meta.get("color") or cfg_lane.get("color")
        lane["paths"] = cfg_paths.get(lid) or ([] if is_special(lid) else [lid if lid.endswith("/") else lid + "/"])
        lane["commits"] = st["commits"]
        lane["files"] = st["files"]
        lane["first"] = st["first"]
        lane["last"] = st["last"]
        lane["last_sha"] = st["last_sha"]
        lane["last_subject"] = st["last_subject"]
        lane["latest_tag"] = None
        lanes.append(lane)
        names = {lid.lower(), lid.rsplit("/", 1)[-1].lower(), str(lane["title"]).lower()}
        names |= {str(a).lower() for a in (cfg_lane.get("aliases") or [])}
        for key in names:
            if aliases.get(key, lid) != lid:  # two lanes share this name: never guess between them
                aliases[key] = AMBIGUOUS
            else:
                aliases[key] = lid
    lane_ids = [l["id"] for l in lanes]
    for lid in lane_ids:  # a lane's own id always means that lane
        aliases[lid.lower()] = lid

    # tags
    tag_rules = []
    for r in cfg.get("tags") or []:
        try:
            tag_rules.append((re.compile(r["pattern"]), r.get("lane")))
        except (KeyError, TypeError, re.error) as exc:
            warnings.append("tag rule skipped ({}): {}".format(exc, r))
    tag_notes = notes.get("tags", {}) if isinstance(notes.get("tags"), dict) else {}
    tag_fallback = opts.tag_fallback or cfg.get("tag_fallback") or "commit"
    if tag_fallback not in ("commit", "repo"):
        warnings.append("tag_fallback must be 'commit' or 'repo'; using 'commit'")
        tag_fallback = "commit"
    tags_out = []

    def lane_for(tag_name: str, cand: str) -> Optional[str]:
        hit = match_lane(cand, lane_ids, aliases)
        if hit == AMBIGUOUS:
            owners = sorted(l for l in lane_ids if cand.lower() in
                            {l.lower(), l.rsplit("/", 1)[-1].lower()})
            warnings.append("tag {}: '{}' fits several lanes ({}); add a tag rule or a notes entry".format(
                tag_name, cand, ", ".join(owners) or "several"))
            return None
        return hit

    for t in read_tags(repo):
        if t["target_type"] != "commit":
            warnings.append("tag {} points to a {}, not a commit; skipped".format(t["name"], t["target_type"]))
            continue
        lanes_t: List[str] = []
        source = "none"
        tn = tag_notes.get(t["name"], {}) if isinstance(tag_notes.get(t["name"], {}), dict) else {}
        if tn.get("lanes"):
            lanes_t = [l for l in tn["lanes"] if l in lane_ids or l == REPO_WIDE]
            source = "notes"
        if not lanes_t:
            for rx, fixed in tag_rules:
                m = rx.search(t["name"])
                if not m:
                    continue
                cand = fixed or (m.groupdict().get("lane") if m.groupdict() else None)
                if cand == REPO_WIDE:
                    lanes_t, source = [REPO_WIDE], "rule"
                    break
                hit = lane_for(t["name"], cand) if cand else None
                if hit:
                    lanes_t, source = [hit], "rule"
                    break
        if not lanes_t:
            for cand in tag_lane_candidates(t["name"]):
                hit = lane_for(t["name"], cand)
                if hit:
                    lanes_t, source = [hit], "name"
                    break
        target_rec = sha_index.get(t["target"])
        if not lanes_t and tag_fallback == "commit" and target_rec is not None and target_rec["lanes"]:
            lanes_t, source = list(target_rec["lanes"].keys()), "commit"
        if not lanes_t:
            lanes_t, source = [REPO_WIDE], "none"
        rec = OrderedDict()
        rec["name"] = t["name"]
        rec["sha"] = t["target"]
        rec["short"] = t["target"][:7]
        rec["annotated"] = t["annotated"]
        rec["date"] = t["date"]
        if t["annotated"]:
            rec["tagger"] = t["tagger"]
            rec["subject"] = t["subject"]
        rec["lanes"] = lanes_t
        rec["lane_source"] = source
        rec["in_range"] = target_rec is not None
        rec["on_upstream"] = (t["target"] not in not_on_upstream) if (upstream and target_rec is not None) else None
        for k in ("note", "flag", "label"):
            if tn.get(k):
                rec[k] = tn[k]
        tags_out.append(rec)
        if target_rec is not None:
            target_rec["tags"].append(t["name"])
    for t in tags_out:
        if t["date"] is None and t["sha"] in sha_index:
            t["date"] = sha_index[t["sha"]]["committed"]
    tags_out.sort(key=lambda t: (iso_epoch(t["date"]), t["name"]), reverse=True)
    for lane in lanes:  # a tag named for the lane wins over one that only shares a commit
        named = [t for t in tags_out if lane["id"] in t["lanes"] and t["lane_source"] != "commit"]
        shared = [t for t in tags_out if lane["id"] in t["lanes"] and t["lane_source"] == "commit"]
        pick = (named or shared or [None])[0]
        lane["latest_tag"] = pick["name"] if pick else None

    # commit notes
    all_shas = [c["sha"] for c in commits]
    for key, val in (notes.get("commits") or {}).items():
        if not isinstance(val, dict):
            continue
        full = resolve_sha(key, all_shas)
        if not full:
            warnings.append("note for commit {} not applied: no single commit in range starts with it".format(key))
            continue
        for k in ("label", "flag", "note"):
            if val.get(k):
                sha_index[full][k] = val[k]
    for name in tag_notes:
        if not any(t["name"] == name for t in tags_out):
            warnings.append("note for tag {} not applied: no such tag".format(name))

    # remote updates (best effort, local reflog)
    remote_updates = []
    if upstream and not opts.no_reflog:
        for u in read_remote_updates(repo, upstream["ref"]):
            u["in_range"] = u["sha"] in sha_index
            remote_updates.append(u)

    title = opts.title or cfg.get("title") or notes.get("title") or repo.name
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch and epoch.isdigit():
        generated = _dt.datetime.fromtimestamp(int(epoch), _dt.timezone.utc).isoformat()
    else:
        generated = _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")

    meta = OrderedDict()
    meta["title"] = title
    meta["repo"] = repo.name
    meta["generated_at"] = generated
    meta["tool"] = "git-lanes {}".format(TOOL_VERSION)
    meta["git"] = "{}.{}".format(*gitver)
    meta["head"] = {"sha": head_sha, "branch": branch}
    meta["revs"] = revs
    meta["upstream"] = upstream
    meta["lanes_mode"] = "rules" if rules.mode == "rules" else "depth:{}".format(rules.depth)
    if rules.expand:
        meta["expand"] = rules.expand
    meta["commit_count"] = len(commits)
    meta["truncated"] = truncated
    meta["shallow"] = shallow
    # a root commit of HEAD (the smallest sha when there are several): a stable id for the repository;
    # the viewer keys saved settings on it
    roots = (try_git(repo, ["rev-list", "--max-parents=0", "HEAD", "--"]) or "").split()
    meta["root"] = sorted(roots)[0] if roots else None
    meta["since"] = since
    meta["first_parent"] = bool(opts.first_parent)
    meta["config"] = cfg_path.name if cfg_path else None
    meta["notes"] = notes_path.name if notes_path else None
    if notes.get("description") or cfg.get("description"):
        meta["description"] = notes.get("description") or cfg.get("description")

    data = OrderedDict()
    data["schema"] = SCHEMA
    data["meta"] = meta
    data["lanes"] = lanes
    data["commits"] = commits
    data["tags"] = tags_out
    data["remote_updates"] = remote_updates
    data["warnings"] = warnings
    return data


# --------------------------------------------------------------------------- output


def json_for_html(data: dict) -> str:
    """JSON that is safe inside <script type="application/json">."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


_WRAPPER_LINES = re.compile(
    r"^\s*(<!doctype html>|<html[^>]*>|</html>|<head>|</head>|<body>|</body>|"
    r"<meta charset=[^>]*>|<meta name=\"viewport\"[^>]*>)\s*$", re.I)


def render_html(data: dict, template: str, artifact: bool, external_data: bool) -> str:
    payload = "" if external_data else json_for_html(data)
    title = _html_escape(" ".join(str(data["meta"]["title"]).split()))  # one line, no control characters
    # one pass, so text inserted for one placeholder is never scanned for the other
    html = re.sub(r"__GIT_LANES_(DATA|TITLE)__", lambda m: payload if m.group(1) == "DATA" else title, template)
    if artifact:
        # split on "\n" only: splitlines() would also cut at U+0085 or U+2028 inside the inline JSON
        html = "\n".join(l for l in html.split("\n") if not _WRAPPER_LINES.match(l))
    return html


def _html_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:  # same bytes on every OS
        fh.write(text)


def write_outputs(data: dict, out: Path, fmt: List[str], artifact: bool, external_data: bool) -> List[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    if "json" in fmt or external_data:
        p = out / "git-lanes.json"
        _write(p, json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        written.append(p)
    if "split" in fmt:
        for key in ("commits", "tags", "lanes"):
            p = out / "{}.json".format(key)
            rows = data[key]
            if key == "commits":  # flat rows for table tools: one row per commit and lane
                rows = []
                for c in data["commits"]:
                    for lane, slot in (c["lanes"].items() or [(None, None)]):
                        rows.append({"sha": c["short"], "date": c["date"], "lane": lane,
                                     "files": slot["files"] if slot else 0, "subject": c["subject"],
                                     "tags": ",".join(c["tags"]), "on_upstream": c["on_upstream"],
                                     "label": c.get("label", ""), "flag": c.get("flag", "")})
            elif key == "tags":
                rows = [{"name": t["name"], "sha": t["short"], "date": t["date"], "lanes": ",".join(t["lanes"]),
                         "annotated": t["annotated"], "subject": t.get("subject") or "",
                         "note": t.get("note", ""), "label": t.get("label", ""),
                         "flag": t.get("flag", "")} for t in data["tags"]]
            _write(p, "[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n")
            written.append(p)
    if "html" in fmt:
        tpl_path = Path(__file__).resolve().parent.parent / "assets" / "viewer.html"
        template = tpl_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        p = out / "index.html"
        _write(p, render_html(data, template, artifact, external_data))
        written.append(p)
    return written


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="git_lanes.py",
        description="Show the commits and tags of one git repository as lanes, one lane per folder.")
    ap.add_argument("--repo", default=".", help="repository path (default: current folder)")
    ap.add_argument("--out", default="git-lanes-out", help="output folder (default: ./git-lanes-out)")
    ap.add_argument("--format", default="html,json",
                    help="comma list of html, json, split (default: html,json)")
    ap.add_argument("--config", help="lane config JSON (default: <repo>/.git-lanes.json if present)")
    ap.add_argument("--notes", help="notes JSON with labels and flags (default: <repo>/.git-lanes-notes.json)")
    ap.add_argument("--lanes", help="auto | depth:N | rules (default: rules when the config has lanes, else depth:1)")
    ap.add_argument("--expand", help="comma list of folders whose sub-folders are lanes (e.g. apps,packages)")
    ap.add_argument("--rev", action="append", help="revision or range to read (repeatable; default HEAD)")
    ap.add_argument("--all", action="store_true", help="read all local branches and tags")
    ap.add_argument("--first-parent", action="store_true", help="follow only the first parent of merges")
    ap.add_argument("--since", help="only commits after this date (git --since syntax)")
    ap.add_argument("--max-commits", type=int, help="read at most this many commits")
    ap.add_argument("--upstream", help="ref to compare with (default: the branch's upstream; 'none' to skip)")
    ap.add_argument("--no-reflog", action="store_true", help="do not read the local reflog of the upstream ref")
    ap.add_argument("--tag-fallback", choices=["commit", "repo"],
                    help="lanes for a tag whose name names no lane: the lanes its commit touched "
                         "(commit, default) or the whole repository (repo)")
    ap.add_argument("--max-files", type=int, help="paths listed per commit and lane (default 200)")
    ap.add_argument("--emails", action="store_true", help="include author e-mail addresses (off by default)")
    ap.add_argument("--body", action="store_true", help="include commit message bodies")
    ap.add_argument("--title", help="page title (default: config title or the repository folder name)")
    ap.add_argument("--artifact", action="store_true",
                    help="write index.html without the html/head/body wrapper (for hosts that add their own)")
    ap.add_argument("--external-data", action="store_true",
                    help="do not inline the data; index.html loads git-lanes.json beside it (needs a web server)")
    ap.add_argument("--check", action="store_true", help="build and print a summary, write nothing")
    ap.add_argument("--version", action="version", version="git-lanes " + TOOL_VERSION)
    return ap.parse_args(argv)


def summary(data: dict) -> str:
    m = data["meta"]
    lines = ["{}: {} commits, {} lanes, {} tags{}".format(
        m["title"], m["commit_count"], len(data["lanes"]), len(data["tags"]),
        " (truncated)" if m["truncated"] else "")]
    up = m.get("upstream")
    if up:
        lines.append("upstream {}: ahead {}, behind {}".format(up["ref"], up["ahead"], up["behind"]))
    else:
        lines.append("no upstream")
    for lane in data["lanes"][:40]:
        lines.append("  {:<32} {:>5} commits {:>7} files  latest tag {}".format(
            lane["id"][:32], lane["commits"], lane["files"], lane["latest_tag"] or "-"))
    for w in data["warnings"]:
        lines.append("warning: " + w)
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    opts = parse_args(argv)
    try:
        data = build(Path(opts.repo), opts)
    except GitError as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2
    print(summary(data))
    if opts.check:
        return 0
    fmt = [f.strip() for f in opts.format.split(",") if f.strip()]
    for p in write_outputs(data, Path(opts.out), fmt, opts.artifact, opts.external_data):
        print("wrote {}".format(p))
    return 0


if __name__ == "__main__":
    sys.exit(main())

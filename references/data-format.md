# Data format: `git-lanes/1`

`git-lanes.json` is one object. Every date is ISO 8601 with the offset git recorded (for example `2024-03-07T10:00:00+01:00`). Arrays are ordered newest first unless stated.

```text
{
  "schema": "git-lanes/1",
  "meta": {
    "title": str, "repo": str (folder name), "description": str?,
    "generated_at": ISO, "tool": "git-lanes 1.0.0", "git": "2.43",
    "head": { "sha": str, "branch": str|null },
    "revs": [str],                       # what was read, e.g. ["HEAD"]
    "upstream": { "ref": "origin/main", "sha": str, "ahead": int|null, "behind": int|null } | null,
    "lanes_mode": "depth:1" | "rules",
    "expand": [str]?,                    # only when --expand / "expand" was used
    "commit_count": int, "truncated": bool, "since": str|null, "first_parent": bool,
    "shallow": bool,                     # a shallow clone: history stops at boundary commits
    "root": str|null,                    # a root commit of HEAD (smallest sha if several): a stable repository id
    "config": str|null, "notes": str|null       # file names only
  },
  "lanes": [{
    "id": str,                           # folder path, rule name, "(root)" or "(other)"
    "title": str, "description": str?, "color": str?,
    "paths": [str],                      # globs from the config, or "<id>/"
    "commits": int, "files": int,        # commits that touched the lane; file changes in it
    "first": ISO, "last": ISO, "last_sha": str, "last_subject": str,
    "latest_tag": str|null               # newest tag named for the lane, else newest that shares a commit
  }],
  "commits": [{
    "sha": str, "short": str, "parents": [str], "merge": bool,
    "author": str, "email": str?,        # email only with --emails
    "date": ISO (author), "committed": ISO, "subject": str, "body": str?,   # body only with --body
    "files": int,                        # changed files in kept lanes (a move between lanes counts once)
    "lanes": {
      "<lane id>": {
        "files": int,
        "status": { "A": int, "M": int, "D": int, "R": int, "R-in": int, "R-out": int, ... },
        "paths": [{ "s": "A|M|D|T|R|C|R-in|R-out|C-in|C-out", "p": path, "from": path?, "to": path? }],
        "more": int                      # paths not listed because of --max-files
      }
    },
    "on_upstream": bool|null,            # null when there is no upstream
    "boundary": true?,                   # shallow clone: git has no parents for this commit
    "tags": [str],
    "label": str?, "flag": str?, "note": str?     # from the notes file
  }],
  "tags": [{
    "name": str, "sha": str (peeled commit), "short": str,
    "annotated": bool, "date": ISO, "tagger": str?, "subject": str?,
    "lanes": [str],                      # lane ids, or ["(repo)"]
    "lane_source": "notes" | "rule" | "name" | "commit" | "none",
    "in_range": bool,                    # its commit is among the commits read
    "on_upstream": bool|null,
    "note": str?, "flag": str?, "label": str?
  }],
  "remote_updates": [{                   # local reflog of the upstream ref, best effort
    "ref": str, "sha": str, "date": ISO, "kind": "push" | "fetch" | "update", "in_range": bool
  }],
  "warnings": [str]
}
```

Notes on meaning:

- A merge commit's files are its change against the first parent (git's `--diff-merges=first-parent`).
- A rename inside one lane is one `R` entry with `from`. A move between lanes is an `R-out` entry in the old lane and an `R-in` entry in the new one; the commit's `files` counts it once.
- `on_upstream` is false for commits reachable from the revisions read but not from the upstream ref.
- `--format html,json,split` also writes flat rows: `commits.json` has one row per commit and lane (`sha, date, lane, files, subject, tags, on_upstream, label, flag`), `tags.json` one row per tag (`name, sha, date, lanes, annotated, subject, note, label, flag`), `lanes.json` the lane list. These suit table tools and data artifacts.
- `lanes[].first` and `last` are the oldest and newest author dates in the lane; `last_sha` and `last_subject` are the newest commit in history order. After a rebase or cherry-pick the two can differ.
- A tag name that fits several lanes (for example `api/v1` with both `apps/api` and `services/api`) is never guessed: the build adds a warning and the tag falls back to its commit's lanes.

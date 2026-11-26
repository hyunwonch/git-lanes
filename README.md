# git-lanes

**See which commits and tags belong to which part of a repository.** git-lanes turns the history of one git repository into lanes, one per folder or package, so a monorepo's `git log` stops being one mixed list. It also shows which tag belongs to which project and what is not pushed yet.

[**Live demo**](https://hyunwonch.github.io/git-lanes/) · [Quick start](#quick-start) · [Use with Claude](#use-with-claude) · [Config](references/config.md)

![Timeline of a demo monorepo: one rail per package, tags as flags, commits not on origin/main marked, and one commit opened to show its files per lane](docs/images/timeline.png)

| Lanes: activity of each package on one time axis | Tags: the lane of every tag, and whether it is pushed |
|---|---|
| ![Lanes view: one card per package with commit counts, an activity strip and the latest tag](docs/images/lanes.png) | ![Tags view in the dark theme](docs/images/tags-dark.png) |

## Quick start

```bash
git clone https://github.com/hyunwonch/git-lanes.git
python3 git-lanes/scripts/git_lanes.py --repo /path/to/your/repo --out lanes-out
```

Open `lanes-out/index.html`. That is all: one Python file using only the standard library, and a page that works offline and makes no network requests. Needs Python 3.8+ and git 2.20+.

## Why

Monorepos, hardware repositories with several chips, research repositories with several papers: one `git log` mixes everything. Tags such as `web/v1.4.0`, `api@2.0` or `board_v3` name a project, but nothing shows the projects side by side. git-lanes does, and it keeps what only people know (labels such as "final" or "abandoned", lane titles, notes) in a side file so every rebuild keeps them.

## More ways to run it

```bash
python3 scripts/git_lanes.py --repo /path/to/repo --check            # show the lanes it would use, write nothing
```

Common variations:

```bash
python3 scripts/git_lanes.py --expand apps,packages                # apps/web, packages/ui, ... and docs/, infra/ as they are
python3 scripts/git_lanes.py --lanes depth:2                       # every folder two levels deep
python3 scripts/git_lanes.py --config lanes.json --notes notes.json
python3 scripts/git_lanes.py --since 2024-01-01 --max-commits 3000  # big repositories
python3 scripts/git_lanes.py --format html,json,split              # also flat rows for spreadsheets
python3 scripts/git_lanes.py --artifact                            # page without its html/body wrapper, for hosts that add one
```

## What you get

- **Timeline**: newest first, one rail per lane; a dot where a commit touched the lane (bigger for more files, a diamond for merges), tags as flags, commits not on the upstream branch marked. Click a row for the files per lane, renames included.
- **Lanes**: one card per lane with commit and file counts, first and last activity, the latest tag, and an activity strip on a time axis shared by all lanes.
- **Tags**: every tag with its lanes, how the lane was decided, its message and whether it is pushed.
- Search across messages, shas, tags, authors and paths; filter by lane; light and dark themes; works at phone width.

## Lanes and tags

By default each top-level folder is a lane, and files at the top of the repository go to `(root)`. Use `--lanes depth:N` for deeper folders, or a `.git-lanes.json` config when a project spans several folders:

```json
{
  "lanes": [
    { "name": "web", "paths": ["apps/web/**", "e2e/web/**"] },
    { "name": "api", "paths": ["services/api/", "proto/"] }
  ],
  "fallback": "other",
  "tags": [{ "pattern": "^v\\d", "lane": "(repo)" }]
}
```

A tag goes to a lane by, in order: the notes file, a config rule, its name (`web/v1`, `web@1.2`, `web-v1`, `web_v1`), or the lanes its commit touched. Details: [references/config.md](references/config.md).

## Notes that survive rebuilds

```json
{
  "commits": { "a1b2c3d": { "label": "v0", "flag": "dim", "note": "abandoned approach" } },
  "tags":    { "web/v1.4.0": { "note": "first public release" } },
  "lanes":   { "web": { "title": "Web app", "color": "#2563eb" } }
}
```

Save it as `.git-lanes-notes.json` (or pass `--notes`). Unknown shas or tags produce warnings, not failures.

## Privacy

E-mail addresses and commit bodies are left out unless you ask (`--emails`, `--body`). The page still shows subjects, author names, tag messages and paths: review them before you publish a page outside your team. git-lanes only reads the repository (no fetch, no lock files). "Pushed" means reachable from the upstream ref as your clone last saw it; push markers come from your local reflog and are labelled as best effort.

## Use with Claude

Copy this folder to `~/.claude/skills/git-lanes` (Claude Code) or upload it as a skill. Then ask, for example, "make a commit map of this repo with one lane per package" or "show which tags belong to which chip". `SKILL.md` tells Claude how to pick lanes, check tags, keep notes, and publish the page as an artifact.

## Data format

`git-lanes.json` follows the `git-lanes/1` schema in [references/data-format.md](references/data-format.md). Use it to build your own views.

## Development

```bash
python3 -m unittest discover -s tests -v     # builds synthetic repositories and checks every case
python3 tests/make_fixture.py /tmp/fixture   # the small test repository, to try the page by hand
python3 tests/make_demo.py /tmp/demo         # the synthetic monorepo behind the live demo (about 80 commits)
python3 scripts/git_lanes.py --repo /tmp/demo/shop --expand apps,services,packages \
        --notes examples/demo-notes.json --title "git-lanes demo: a synthetic shop monorepo" \
        --out /tmp/demo/site   # the live demo page
```

The viewer test runs only when Node.js is installed; it executes the page script against a small DOM stand-in, so no browser is needed.

## License

MIT, see [LICENSE](LICENSE).

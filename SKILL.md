---
name: git-lanes
description: Turn the history of one git repository into lanes, one per folder or folder group, showing which commits touched which part, which tags belong to which part, and what is not pushed yet. Output is a self-contained HTML page plus JSON, optionally published as a Claude artifact and rebuilt after every commit or tag. Use this whenever someone wants a commit map, release map, per-folder or per-package history, a per-subproject tag overview of a monorepo, or a page that tracks commits and tags for several projects living in one repository, even if they never say "lanes".
---

# git-lanes

One repository often holds several projects: packages in a monorepo, chips or boards in a hardware repo, services, papers, datasets. `git log` mixes them all together. git-lanes splits the history into **lanes** (one per folder or folder group) and shows, on one page:

- which commits touched which lanes (a commit that touched three folders shows in all three);
- which tags belong to which lane (`web/v1.2`, `core@2.0.1`, `board_v3`, or by rule);
- what is on the upstream branch and what exists only in this clone;
- labels and notes people add by hand, kept in a side file so a rebuild never loses them.

Everything is derived from git on each run. The script only reads the repository.

## Quick start

```bash
python3 <skill-dir>/scripts/git_lanes.py --repo /path/to/repo --check          # print lanes, write nothing
python3 <skill-dir>/scripts/git_lanes.py --repo /path/to/repo --out lanes-out   # index.html + git-lanes.json
```

Open `lanes-out/index.html` in a browser. It has no external requests: data, styles and scripts are inline. Needs Python 3.8+ and git 2.20+; no packages. (With git older than 2.31, each merge costs one extra `git diff-tree` call.)

## Workflow

1. **Look before building.** Run `--check` first and read the lane list it prints. Folder lanes at depth 1 (`src`, `docs`, `packages`) are the default. When the projects sit one level down (`packages/web`, `hw/chip_a`), use `--expand packages` (only that folder's children become lanes) or `--lanes depth:2` (every folder two levels deep). When a project spans several folders (RTL in `module/x`, its tests in `sim/x`), write a config with lane rules. Show the user the proposed lanes and ask before building a big page on lanes they did not want.

2. **Write a config when folders are not the projects.** Put `.git-lanes.json` in the repo root (picked up automatically) or pass `--config`. Lanes are matched in order, first match wins; `fallback` decides what happens to other paths (`auto` = folder lanes, `other` = one "(other)" lane, `drop` = leave them out); `ignore` hides noise such as generated files. Format and examples: `references/config.md`.

3. **Check the tags.** Tags are linked to lanes in this order: notes file, config tag rules, the tag name (`<lane>/v1`, `<lane>@1.2`, `<lane>-v3`, `<lane>_v3`; matched against lane ids, their last folder name, titles and aliases), and last the lanes the tagged commit touched. Look at the `lane_source` of each tag in the output. A name that fits several lanes (`api/v1` with both `apps/api` and `services/api`) is never guessed: the build warns, and a config tag rule or a notes entry settles it. If a release tag like `v2.0` belongs to the whole repository, set `"tag_fallback": "repo"` or add a rule `{"pattern": "^v\\d", "lane": "(repo)"}`.

4. **Keep human knowledge in the notes file.** Labels ("final", "taped out"), flags (`dim` for abandoned work), lane titles, descriptions and colours go into `.git-lanes-notes.json`, keyed by commit sha prefix (at least 4 characters; 7 or more recommended), tag name or lane id. Never hand-edit the generated JSON or HTML: the next build overwrites it. The build warns about notes whose sha or tag no longer exists. Format: `references/config.md`.

5. **Build and look.** `--format html,json` is the default; add `split` for flat `commits.json`, `tags.json`, `lanes.json` rows (one row per commit and lane) that spreadsheets and data tools take directly. The page has three views: Timeline (rails per lane, newest first, click a row for files), Lanes (one card per lane with an activity strip on a shared time axis) and Tags.

6. **Keep it current.** Rebuild after each commit, tag, push or notes change, into the same output folder (and the same artifact). The build is deterministic apart from its build time; set `SOURCE_DATE_EPOCH` for byte-identical output in CI.

## Publishing as a Claude artifact

Build with `--artifact`: the page then omits its own `<html>`, `<head>` and `<body>` wrapper, which the artifact host adds. Publish `index.html` with the Artifact tool; to update, rebuild and publish the same file path again so the link stays the same. The page follows the viewer's light or dark theme.

For large histories (the inlined data passes a few MB), build with `--artifact --external-data` and publish `git-lanes.json` beside the page as a supporting file; the page fetches it by relative URL. A standalone file opened from disk needs the inline data (browsers block `fetch` on `file://`), so keep the default there.

Artifacts start private. Before sharing one, or before putting the page anywhere public, read the next section.

## Privacy and safety

- Author e-mail addresses are left out unless `--emails` is given. Commit bodies are left out unless `--body` is given.
- The page shows commit subjects, author names, tag messages, branch names and file paths. Check them before publishing outside the team: paths and messages can name customers, hosts or unreleased products. Use `ignore` rules or `--max-files 0` to drop paths, and `--since` or `--max-commits` to limit the range.
- All text from git reaches the page through `textContent` and JSON that escapes `<`, `>` and `&`, so a hostile commit message cannot run script.
- The script runs only read commands (`log`, `for-each-ref`, `rev-list`, `rev-parse`, `symbolic-ref -q`, `diff-tree`, `reflog show`) with `GIT_OPTIONAL_LOCKS=0`; it does not fetch, so "on upstream" means the upstream ref as this clone last saw it. Fetch first if the user wants the current remote state, and ask before fetching in someone else's clone.
- Push markers come from the local reflog of the upstream ref: best effort, only what this clone saw, labelled as such on the page. Only the date and the kind (push, fetch, update) are kept, never the reflog message, which can name remote URLs and local paths. `--no-reflog` skips the reflog entirely.
- A `.git-lanes.json` found inside the repository may come from someone else, for example in a cloned project. Its revisions and upstream ref can never reach git as options (anything starting with `-` other than `--all`, `--branches`, `--tags` and `--remotes` stops the build), and a notes file it names must lie inside the repository. An auto-found `.git-lanes.json` or `.git-lanes-notes.json` that is a symlink pointing outside the repository is ignored with a warning. A config passed with `--config` is treated as the user's own.

## Options worth knowing

| Option | Use |
|---|---|
| `--lanes depth:N` | folder lanes N levels deep |
| `--expand apps,packages` | children of these folders are lanes; everything else stays at `depth` |
| `--rev A..B`, `--all`, `--first-parent` | choose the history read (default `HEAD`) |
| `--since 2024-01-01`, `--max-commits N` | limit the range for big repositories |
| `--upstream origin/release` / `none` | compare with another ref, or skip |
| `--tag-fallback repo` | unmatched tags are repository-wide instead of taking their commit's lanes |
| `--max-files N` | paths kept per commit and lane (counts stay exact) |
| `--title`, `--notes`, `--config` | page title and side files |

Full data layout: `references/data-format.md`.

## When things look wrong

- **A lane is missing or too coarse:** the files sit deeper than the lane depth; use `depth:2` or rules.
- **A tag lands in the wrong lane:** read its `lane_source`; add a config tag rule or a notes entry with `"lanes": [...]`.
- **Every commit shows as not on upstream:** the branch has no upstream, or the clone never fetched; pass `--upstream <ref>` or fetch.
- **A shallow clone:** history stops at the shallow boundary, and a boundary commit lists every file it holds as added. The build warns, sets `meta.shallow`, and the page marks those commits "history cut here"; `git fetch --unshallow` gives the full history.
- **Merges with no files:** the files of a merge are its change against the first parent; a clean merge of already-present work can be empty.

## Files

- `scripts/git_lanes.py`: the generator (CLI and importable module).
- `assets/viewer.html`: the page template the generator fills.
- `references/config.md`: config and notes files, with examples.
- `references/data-format.md`: the `git-lanes/1` JSON schema.
- `tests/`: fixture builders and the unit tests (`python3 -m unittest discover -s tests`); with Node.js installed they also run the viewer script against a small DOM stand-in.

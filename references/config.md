# Config and notes files

Both are plain JSON objects. Both are optional. git-lanes reads `.git-lanes.json` and `.git-lanes-notes.json` from the repository root when they exist; `--config` and `--notes` point elsewhere.

Keep the two apart on purpose:

- the **config** says how to cut the repository into lanes and how to read tag names. It changes rarely and fits in the repository;
- the **notes** hold what people know that git does not: labels, flags, lane titles, explanations. They change often and may stay outside the repository.

## Config: `.git-lanes.json`

```json
{
  "title": "Hardware repo",
  "description": "Two chips and their shared blocks",
  "lanes": [
    { "name": "chip-a", "title": "Chip A", "paths": ["module/chip_a/**", "sim/chip_a/**"], "aliases": ["chipa", "a"] },
    { "name": "chip-b", "title": "Chip B", "paths": ["module/chip_b/", "sim/chip_b/"] },
    { "name": "common", "paths": ["module/common/**", "lib/"] },
    { "name": "docs",   "paths": ["**/*.md", "docs/"] }
  ],
  "fallback": "auto",
  "depth": 1,
  "expand": ["module", "packages"],
  "ignore": ["**/*.log", "build/**"],
  "root_lane": "(root)",
  "tags": [
    { "pattern": "^chip_v\\d", "lane": "chip-a" },
    { "pattern": "^(?P<lane>[a-z-]+)/v\\d" },
    { "pattern": "^v\\d", "lane": "(repo)" }
  ],
  "tag_fallback": "commit",
  "upstream": "origin/main",
  "revs": ["HEAD"],
  "since": "2024-01-01",
  "max_commits": 5000,
  "max_files": 200,
  "notes": "../private/lanes-notes.json"
}
```

| Key | Meaning | Default |
|---|---|---|
| `title`, `description` | page heading and subtitle | repository folder name |
| `lanes_mode` | `auto`, `depth:N` or `rules`; the `--lanes` option wins | `rules` when `lanes` is set, else `auto` |
| `lanes` | ordered lane rules; a path goes to the first lane whose pattern matches | none: folder lanes |
| `lanes[].name` | lane id (shown when no title; used in notes and tag rules) | required |
| `lanes[].paths` | globs; `**` = any folders, `*` = within one folder, `?` = one character, `[abc]` / `[!abc]` = a character class; a pattern without `*?[` = that path and everything below it | required |
| `lanes[].title`, `description`, `color` | display only; notes override them | |
| `lanes[].aliases` | extra names that tag names may use for this lane | |
| `fallback` | paths no rule matches: `auto` (folder lanes), `other` (one `(other)` lane), `drop` | `auto` |
| `depth` | folder lane depth (with no rules, or for `fallback: auto`); `--lanes` wins | 1 |
| `expand` | folders whose sub-folders become lanes (`packages` gives `packages/web`, `packages/ui`); deeper entries win; a larger `depth` still applies inside them | none |
| `ignore` | globs left out entirely | none |
| `root_lane` | lane for files at the top of the repository (always listed last) | `(root)` |
| `tags` | tag rules, tried in order: a regex `pattern`, and either a fixed `lane` or a named group `(?P<lane>...)` | none |
| `tag_fallback` | tags no rule or name matches: `commit` (lanes their commit touched) or `repo` | `commit` |
| `upstream`, `since`, `max_commits`, `max_files`, `emails`, `body` | same as the CLI options; the CLI wins | |
| `revs` | revisions or ranges to read; options are refused except `--all`, `--branches[=…]`, `--tags[=…]`, `--remotes[=…]`; `--rev` wins | `["HEAD"]` |
| `notes` | path to the notes file, relative to the config file; from a config found in the repository it must stay inside the repository | `.git-lanes-notes.json` |

The special lane `(repo)` in a tag rule means "the whole repository". A folder that happens to be named `(repo)`, `(root)` or `(other)` becomes the lane `(repo)/` and so on, so it never mixes with the special lanes.

Lane order on the page: config lanes in config order, then other lanes by number of commits, then `(root)` and `(other)`.

## Notes: `.git-lanes-notes.json`

```json
{
  "title": "Optional page title",
  "description": "Optional subtitle",
  "lanes": {
    "chip-a": { "title": "Chip A (taped out)", "description": "First test chip", "color": "#0f7b6c" }
  },
  "commits": {
    "a1b2c3d": { "label": "proto_v0", "flag": "dim", "note": "abandoned approach" },
    "9f8e7d6c": { "label": "v1", "flag": "final" }
  },
  "tags": {
    "chip_v3": { "note": "sent to the foundry", "flag": "final", "lanes": ["chip-a"] }
  }
}
```

- Commit keys are sha prefixes of at least 4 characters (7 or more recommended) that match exactly one commit in the range read. A key that matches nothing produces a build warning instead of failing.
- `label` shows as a small badge before the subject; `note` shows in the detail panel and is searchable; `flag` shows as a badge, except `dim`, which greys the commit out (abandoned work).
- `tags.<name>.lanes` overrides every other way of placing a tag.
- `color` must be a hex colour (`#rgb`, `#rrggbb`, with or without alpha); anything else is ignored by the page.

The notes file is the place for decisions that only people know ("this layout went to the foundry"). Write them there, rebuild, and the page shows them; never edit the generated files.

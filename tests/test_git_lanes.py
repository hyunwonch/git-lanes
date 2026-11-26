#!/usr/bin/env python3
"""Tests for git-lanes. Run: python3 -m unittest discover -s tests -v   (needs git on PATH)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))

import git_lanes  # noqa: E402
import make_fixture  # noqa: E402


def build(repo, *extra):
    opts = git_lanes.parse_args(["--repo", str(repo)] + list(extra))
    return git_lanes.build(Path(opts.repo), opts)


def by_subject(data, subject):
    hits = [c for c in data["commits"] if c["subject"] == subject]
    assert len(hits) == 1, subject
    return hits[0]


def tag(data, name):
    return next(t for t in data["tags"] if t["name"] == name)


class FixtureCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="git-lanes-test-"))
        cls.repo = make_fixture.build(cls.tmp / "fx")
        cls.data = build(cls.repo)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ---- lanes
    def test_folder_lanes(self):
        ids = [l["id"] for l in self.data["lanes"]]
        self.assertEqual(set(ids), {"a", "b", "c", "docs", "packages", "(root)"})
        self.assertEqual(ids[-1], "(root)", "special lanes go last")
        a = next(l for l in self.data["lanes"] if l["id"] == "a")
        self.assertEqual(a["commits"], 5)

    def test_multi_lane_commit(self):
        c = by_subject(self.data, "Touch a, b, docs and packages")
        self.assertEqual(set(c["lanes"]), {"a", "b", "docs", "packages"})
        self.assertEqual(c["lanes"]["packages"]["files"], 2)
        self.assertEqual(c["files"], 5)

    def test_rename_across_lanes(self):
        c = by_subject(self.data, "Move two from b to a")
        self.assertEqual(c["lanes"]["b"]["paths"][0], {"s": "R-out", "p": "b/two.txt", "to": "a/two.txt"})
        self.assertEqual(c["lanes"]["a"]["paths"][0], {"s": "R-in", "p": "a/two.txt", "from": "b/two.txt"})
        self.assertEqual(c["files"], 1, "one moved file counts once for the commit")

    def test_merge_uses_first_parent(self):
        c = by_subject(self.data, "Merge feature")
        self.assertTrue(c["merge"])
        self.assertEqual(len(c["parents"]), 2)
        self.assertEqual(list(c["lanes"]), ["c"])

    def test_unicode_path(self):
        c = by_subject(self.data, "Touch a, b, docs and packages")
        self.assertEqual(c["lanes"]["docs"]["paths"][0]["p"], "docs/naïve 文件.md")

    def test_root_lane(self):
        c = by_subject(self.data, "Initial layout")
        self.assertIn("(root)", c["lanes"])
        self.assertEqual(c["lanes"]["(root)"]["paths"][0]["p"], "README.md")

    def test_dates_are_iso_with_offset(self):
        c = by_subject(self.data, "Initial layout")
        self.assertEqual(c["date"], "2024-03-01T10:00:00+01:00")

    def test_no_emails_by_default(self):
        self.assertNotIn("email", self.data["commits"][0])
        self.assertNotIn("example.invalid", json.dumps(self.data))

    # ---- tags
    def test_tag_named_for_lane(self):
        t = tag(self.data, "a/v1.0")
        self.assertEqual((t["lanes"], t["lane_source"], t["annotated"]), (["a"], "name", True))
        self.assertEqual(t["subject"], "Release a 1.0")
        t = tag(self.data, "b@2.0")
        self.assertEqual((t["lanes"], t["lane_source"], t["annotated"]), (["b"], "name", False))

    def test_tag_falls_back_to_commit_lanes(self):
        t = tag(self.data, "v3.0")
        self.assertEqual((t["lanes"], t["lane_source"]), (["c"], "commit"))
        data = build(self.repo, "--tag-fallback", "repo")
        self.assertEqual(tag(data, "v3.0")["lanes"], ["(repo)"])

    def test_tags_attached_to_commits(self):
        c = by_subject(self.data, "Touch a, b, docs and packages")
        self.assertEqual(sorted(c["tags"]), ["a/v1.0", "foo@1.2.0"])

    def test_latest_tag_prefers_named(self):
        a = next(l for l in self.data["lanes"] if l["id"] == "a")
        self.assertEqual(a["latest_tag"], "a/v1.0")

    # ---- upstream
    def test_upstream(self):
        up = self.data["meta"]["upstream"]
        self.assertEqual((up["ref"], up["ahead"], up["behind"]), ("origin/main", 4, 0))
        self.assertTrue(by_subject(self.data, "Move two from b to a")["on_upstream"])
        self.assertFalse(by_subject(self.data, "Work on main")["on_upstream"])
        self.assertFalse(tag(self.data, "v3.0")["on_upstream"])
        self.assertTrue(tag(self.data, "b@2.0")["on_upstream"])

    def test_reflog_marks_push(self):
        kinds = [u["kind"] for u in self.data["remote_updates"]]
        self.assertIn("push", kinds)

    def test_no_upstream(self):
        data = build(self.repo, "--upstream", "none")
        self.assertIsNone(data["meta"]["upstream"])
        self.assertTrue(all(c["on_upstream"] is None for c in data["commits"]))

    # ---- options
    def test_depth_two(self):
        data = build(self.repo, "--lanes", "depth:2")
        ids = {l["id"] for l in data["lanes"]}
        self.assertTrue({"packages/foo", "packages/bar", "a"} <= ids)
        self.assertEqual(tag(data, "foo@1.2.0")["lanes"], ["packages/foo"])

    def test_expand(self):
        data = build(self.repo, "--expand", "packages")
        ids = {l["id"] for l in data["lanes"]}
        self.assertTrue({"packages/foo", "packages/bar", "a", "b", "docs"} <= ids)
        self.assertNotIn("packages", ids)
        self.assertEqual(data["meta"]["expand"], ["packages"])

    def test_rules_config(self):
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({
            "title": "Fixture",
            "lanes": [{"name": "app", "title": "Application", "paths": ["a/**", "b/"]},
                      {"name": "web", "paths": ["packages/foo/**"], "aliases": ["foo"]}],
            "fallback": "other",
            "ignore": ["docs/**"],
            "tags": [{"pattern": "^v\\d", "lane": "(repo)"}],
        }), encoding="utf-8")
        data = build(self.repo, "--config", str(cfg))
        ids = [l["id"] for l in data["lanes"]]
        self.assertEqual(ids[:2], ["app", "web"], "config order first")
        self.assertIn("(other)", ids)
        self.assertNotIn("docs", ids)
        moved = by_subject(data, "Move two from b to a")
        self.assertEqual(moved["lanes"]["app"]["paths"][0]["s"], "R", "a move inside one lane is a plain rename")
        self.assertEqual(tag(data, "v3.0")["lanes"], ["(repo)"])
        self.assertEqual(tag(data, "foo@1.2.0")["lanes"], ["web"])
        self.assertEqual(data["meta"]["title"], "Fixture")

    def test_notes(self):
        first = by_subject(self.data, "Initial layout")["sha"]
        notes = self.tmp / "notes.json"
        notes.write_text(json.dumps({
            "commits": {first[:8]: {"label": "v0", "flag": "final", "note": "first cut"}, "deadbeef": {"label": "x"}},
            "tags": {"a/v1.0": {"note": "shipped"}},
            "lanes": {"a": {"title": "Alpha", "color": "#123456"}},
        }), encoding="utf-8")
        data = build(self.repo, "--notes", str(notes))
        c = by_subject(data, "Initial layout")
        self.assertEqual((c["label"], c["flag"], c["note"]), ("v0", "final", "first cut"))
        self.assertEqual(tag(data, "a/v1.0")["note"], "shipped")
        a = next(l for l in data["lanes"] if l["id"] == "a")
        self.assertEqual((a["title"], a["color"]), ("Alpha", "#123456"))
        self.assertTrue(any("deadbeef" in w for w in data["warnings"]))

    def test_max_commits_and_files(self):
        data = build(self.repo, "--max-commits", "3", "--max-files", "1")
        self.assertEqual(len(data["commits"]), 3)
        self.assertTrue(data["meta"]["truncated"])
        data = build(self.repo, "--max-files", "1")
        c = by_subject(data, "Touch a, b, docs and packages")
        self.assertEqual((len(c["lanes"]["packages"]["paths"]), c["lanes"]["packages"]["more"]), (1, 1))

    def test_all_branches(self):
        data = build(self.repo, "--all")
        self.assertEqual(len(data["commits"]), 8)

    def test_reproducible_with_source_date_epoch(self):
        os.environ["SOURCE_DATE_EPOCH"] = "1700000000"
        try:
            a = json.dumps(build(self.repo, "--no-reflog"))
            b = json.dumps(build(self.repo, "--no-reflog"))
        finally:
            del os.environ["SOURCE_DATE_EPOCH"]
        self.assertEqual(a, b)

    # ---- output
    def test_html_is_self_contained_and_escaped(self):
        out = self.tmp / "out"
        rc = git_lanes.main(["--repo", str(self.repo), "--out", str(out), "--format", "html,json,split"])
        self.assertEqual(rc, 0)
        html = (out / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("</script><script>alert", html)
        self.assertIn("\\u003c/script\\u003e", html)
        self.assertNotIn("__GIT_LANES_DATA__\"", html.replace('"__GIT_LANES" + "_DATA__"', ""))
        self.assertNotRegex(html, r"<script[^>]+src=", "no external scripts")
        self.assertNotRegex(html, r"<link[^>]+href=\"http", "no external stylesheets")
        # the inlined data parses back to the same commits
        start = html.index('<script id="git-lanes-data" type="application/json">') + len('<script id="git-lanes-data" type="application/json">')
        payload = json.loads(html[start:html.index("</script>", start)])
        self.assertEqual(len(payload["commits"]), 8)
        for name in ("git-lanes.json", "commits.json", "tags.json", "lanes.json"):
            self.assertTrue((out / name).is_file(), name)
        rows = json.loads((out / "commits.json").read_text(encoding="utf-8"))
        self.assertTrue(any(r["lane"] == "docs" for r in rows))

    def test_artifact_mode_drops_wrapper(self):
        out = self.tmp / "art"
        git_lanes.main(["--repo", str(self.repo), "--out", str(out), "--format", "html", "--artifact"])
        html = (out / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<html", html.lower())
        self.assertNotIn("<body>", html.lower())
        self.assertIn("<title>", html)

    def test_external_data(self):
        out = self.tmp / "ext"
        git_lanes.main(["--repo", str(self.repo), "--out", str(out), "--format", "html", "--external-data"])
        html = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script id="git-lanes-data" type="application/json"></script>', html)
        self.assertTrue((out / "git-lanes.json").is_file())

    def test_read_only(self):
        before = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], stdout=subprocess.PIPE).stdout
        refs = subprocess.run(["git", "-C", str(self.repo), "for-each-ref"], stdout=subprocess.PIPE).stdout
        build(self.repo)
        self.assertEqual(before, subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], stdout=subprocess.PIPE).stdout)
        self.assertEqual(refs, subprocess.run(["git", "-C", str(self.repo), "for-each-ref"], stdout=subprocess.PIPE).stdout)


def build_edge_repo(base):
    """Hostile or unusual input: separator bytes in messages, odd tag names, prototype-like lane names."""
    git, write = make_fixture.git, make_fixture.write
    repo = Path(base) / "edge"
    git(Path(base), "init", "-q", str(repo))
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    d = "2024-05-0{} 10:00:00 +0000"
    for folder in ("constructor", "toString", "__proto__", "normal", "(repo)"):
        write(repo, folder + "/f.txt", folder + "\n")
    write(repo, "normal/old.js", "old\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Prototype-named lanes", date=d.format(1))
    c1 = git(repo, "rev-parse", "HEAD")
    msg = Path(base) / "msg.txt"
    msg.write_bytes("Before\x1dAfter_END and\x1eAfter_RS\n\nBody with\x1eRS and\x1fFS inside\n".encode("utf-8"))
    write(repo, "normal/ctrl.txt", "c\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-F", str(msg), date=d.format(2))
    write(repo, "normal/x.txt", "x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Fix __GIT_LANES_TITLE__ placeholder", date=d.format(3))
    write(repo, "normal/nel.txt", "n\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Next\u0085line and separator", date=d.format(3))
    git(repo, "mv", "normal/old.js", "normal/new.js")
    git(repo, "commit", "-q", "-m", "Rename old.js", date=d.format(4))
    # a cherry-pick: authored long before it was committed
    write(repo, "constructor/late.txt", "late\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Cherry-picked fix", date="2024-01-15 10:00:00 +0000", cdate=d.format(5))
    # merge -s ours: no change against the first parent
    git(repo, "checkout", "-q", "-b", "side")
    write(repo, "side_only/s.txt", "s\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Side work", date=d.format(6))
    git(repo, "checkout", "-q", "main")
    write(repo, "main_only/m.txt", "m\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Main work", date=d.format(7))
    git(repo, "merge", "-q", "-s", "ours", "side", "-m", "Merge side (ours)", date=d.format(8))
    # two lanes named api once expanded
    write(repo, "apps/api/a.txt", "a\n")
    write(repo, "services/api/s.txt", "s\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Two api folders", date=d.format(9))
    git(repo, "tag", "api/v1.0")
    # tags whose messages hold separator characters, a tag of a tag, and a tag ref named HEAD
    git(repo, "tag", "-a", "u2028_tag", "-m", "hello\u2028world", c1, date=d.format(9))
    git(repo, "tag", "-a", "fs_tag", "-m", "foo\x1fbar", c1, date=d.format(9))
    git(repo, "tag", "-a", "inner", "-m", "inner", c1, date=d.format(9))
    git(repo, "tag", "-a", "outer", "-m", "outer", "inner", date=d.format(9))
    git(repo, "update-ref", "refs/tags/HEAD", git(repo, "rev-parse", "refs/tags/outer"))
    git(repo, "tag", "-a", "normal/v1.0", "-m", "shipped", date=d.format(9))
    return repo, c1


class EdgeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="git-lanes-edge-"))
        cls.repo, cls.c1 = build_edge_repo(cls.tmp)
        cls.notes = cls.tmp / "notes.json"
        cls.notes.write_text(json.dumps({"tags": {"normal/v1.0": {"note": "shipped", "flag": "final", "label": "REL1"}}}),
                             encoding="utf-8")
        cls.data = build(cls.repo, "--notes", str(cls.notes), "--upstream", "none")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_separator_bytes_in_messages(self):
        count = int(make_fixture.git(self.repo, "rev-list", "--count", "HEAD"))
        self.assertEqual(len(self.data["commits"]), count)
        c = by_subject(self.data, "Before\x1dAfter_END and\x1eAfter_RS")
        self.assertEqual(list(c["lanes"]), ["normal"])
        data = build(self.repo, "--body", "--upstream", "none")
        c = by_subject(data, "Before\x1dAfter_END and\x1eAfter_RS")
        self.assertEqual(c["body"], "Body with\x1eRS and\x1fFS inside")

    def test_tag_subjects_with_separators(self):
        self.assertEqual(tag(self.data, "u2028_tag")["subject"], "hello\u2028world")
        self.assertEqual(tag(self.data, "fs_tag")["subject"], "foo\x1fbar")
        self.assertFalse([w for w in self.data["warnings"] if "not a commit" in w], self.data["warnings"])

    def test_tag_of_tag_peels_by_full_ref(self):
        self.assertEqual(tag(self.data, "outer")["sha"], self.c1)
        self.assertEqual(tag(self.data, "HEAD")["sha"], self.c1)

    def test_merge_ours_has_no_files(self):
        self.assertEqual(by_subject(self.data, "Merge side (ours)")["lanes"], {})
        old = git_lanes.read_history(self.repo, ["HEAD"], None, None, False, (2, 25))
        merge = next(c for c in old if c["subject"] == "Merge side (ours)")
        self.assertEqual(merge["entries"], [])
        new = git_lanes.read_history(self.repo, ["HEAD"], None, None, False, (2, 43))
        self.assertEqual([(c["sha"], c["entries"]) for c in old], [(c["sha"], c["entries"]) for c in new])

    def test_first_last_by_author_date(self):
        lane = next(l for l in self.data["lanes"] if l["id"] == "constructor")
        self.assertLessEqual(git_lanes.iso_epoch(lane["first"]), git_lanes.iso_epoch(lane["last"]))
        self.assertTrue(lane["first"].startswith("2024-01-15"))

    def test_title_and_placeholders(self):
        out = self.tmp / "html"
        git_lanes.main(["--repo", str(self.repo), "--out", str(out), "--format", "html", "--upstream", "none",
                        "--title", "Line1\nLine2 \\"])
        html = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn("<title>Line1 Line2 \\</title>", html)
        start = html.index('type="application/json">') + len('type="application/json">')
        payload = json.loads(html[start:html.index("</script>", start)])
        self.assertTrue(any(c["subject"] == "Fix __GIT_LANES_TITLE__ placeholder" for c in payload["commits"]))

    def test_artifact_mode_keeps_json_intact(self):
        out = self.tmp / "artifact"
        git_lanes.main(["--repo", str(self.repo), "--out", str(out), "--format", "html", "--upstream", "none",
                        "--artifact"])
        html = (out / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<body>", html)
        start = html.index('type="application/json">') + len('type="application/json">')
        payload = json.loads(html[start:html.index("</script>", start)])
        self.assertTrue(any(c["subject"] == "Next\u0085line and separator" for c in payload["commits"]))

    def test_folder_named_like_special_lane(self):
        lane = next(l for l in self.data["lanes"] if l["id"] == "(repo)/")
        self.assertEqual(lane["paths"], ["(repo)/"])
        self.assertNotIn("(repo)", [l["id"] for l in self.data["lanes"]])

    def test_ambiguous_tag_name(self):
        data = build(self.repo, "--expand", "apps,services", "--upstream", "none")
        t = tag(data, "api/v1.0")
        self.assertNotEqual(t["lane_source"], "name")
        self.assertTrue(any("fits several lanes" in w for w in data["warnings"]), data["warnings"])

    def test_custom_root_lane(self):
        cfg = self.tmp / "root.json"
        cfg.write_text(json.dumps({"root_lane": "top"}), encoding="utf-8")
        data = build(make_fixture_repo(self), "--config", str(cfg))
        top = next(l for l in data["lanes"] if l["id"] == "top")
        self.assertEqual(top["paths"], [])
        self.assertEqual(data["lanes"][-1]["id"], "top")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_viewer_runs(self):
        out = self.tmp / "viewer"
        git_lanes.main(["--repo", str(self.repo), "--out", str(out), "--format", "html", "--upstream", "none",
                        "--notes", str(self.notes)])
        proc = subprocess.run(["node", str(HERE / "viewer_smoke.js"), str(out / "index.html"), "old.js"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        res = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(res["errors"], [])
        self.assertTrue(all(p == "true" for _, p in res["pressed"]), res["pressed"])
        self.assertTrue({"constructor", "toString", "__proto__"} <= set(res["labels"]))
        self.assertEqual(res["rows"], len(self.data["commits"]))
        self.assertGreaterEqual(res["nodes"], 6)
        self.assertEqual(res["detail"], 1)
        self.assertEqual(res["rowsAfterSearch"], 2)  # added as old.js, then renamed from it
        self.assertEqual(res["cardsAll"], len(self.data["lanes"]))
        self.assertIn("REL1", res["tagText"])
        self.assertIn("final", res["tagText"])
        self.assertTrue(all(p == "true" for p in res["pressedAfterAll"]))


def make_fixture_repo(case):
    base = case.tmp / "fx-root"
    if not (base / "repo").exists():
        make_fixture.build(base)
    return base / "repo"


class OptionCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="git-lanes-opt-"))
        cls.repo = make_fixture.build(cls.tmp / "fx")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_examples_are_valid(self):
        for p in sorted((HERE.parent / "examples").glob("*.json")):
            json.loads(p.read_text(encoding="utf-8"))
        data = build(self.repo, "--config", str(HERE.parent / "examples" / "git-lanes.json"))
        self.assertIn("(other)", [l["id"] for l in data["lanes"]])

    def test_bad_lanes_option(self):
        for bad in ("bogus", "depth:foo", "depth:0"):
            with self.assertRaises(SystemExit):
                build(self.repo, "--lanes", bad)

    def test_cli_wins_over_config_depth(self):
        cfg = self.tmp / "depth.json"
        cfg.write_text(json.dumps({"depth": 2}), encoding="utf-8")
        self.assertEqual(build(self.repo, "--config", str(cfg))["meta"]["lanes_mode"], "depth:2")
        self.assertEqual(build(self.repo, "--config", str(cfg), "--lanes", "auto")["meta"]["lanes_mode"], "depth:1")

    def test_null_max_files(self):
        cfg = self.tmp / "null.json"
        cfg.write_text(json.dumps({"max_files": None}), encoding="utf-8")
        build(self.repo, "--config", str(cfg))

    def test_missing_upstream_warns(self):
        data = build(self.repo, "--upstream", "origin/nope")
        self.assertIsNone(data["meta"]["upstream"])
        self.assertTrue(any("origin/nope" in w for w in data["warnings"]))

    def clone(self, name, *extra):
        dest = self.tmp / name
        if not dest.exists():
            make_fixture.git(self.tmp, "clone", "-q", *extra, (self.tmp / "fx" / "origin.git").as_uri(), str(dest))
        return dest

    def test_repo_config_cannot_pass_options_to_git(self):
        repo = self.clone("untrusted")
        victim = self.tmp / "victim.txt"
        victim.write_text("keep me\n", encoding="utf-8")
        cfg = repo / ".git-lanes.json"
        for bad in ({"revs": ["--output=" + str(victim), "HEAD"]}, {"revs": "--output=" + str(victim)},
                    {"upstream": "--output=" + str(victim)}):
            cfg.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(SystemExit):
                build(repo, "--check")
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep me\n", bad)
        with self.assertRaises(SystemExit):
            build(self.repo, "--rev=--output=" + str(victim))
        cfg.write_text(json.dumps({"revs": ["--branches", "--tags=v*"]}), encoding="utf-8")
        self.assertGreater(len(build(repo)["commits"]), 0)
        cfg.unlink()

    def test_repo_config_notes_stay_inside(self):
        repo = self.clone("untrusted-notes")
        (self.tmp / "outside.json").write_text(json.dumps({"title": "LEAKED"}), encoding="utf-8")
        (repo / ".git-lanes.json").write_text(json.dumps({"notes": "../outside.json"}), encoding="utf-8")
        data = build(repo)
        self.assertNotEqual(data["meta"]["title"], "LEAKED")
        self.assertTrue(any("outside the repository" in w for w in data["warnings"]))
        data = build(repo, "--config", str(repo / ".git-lanes.json"))  # the user's own choice
        self.assertEqual(data["meta"]["title"], "LEAKED")

    def test_shallow_clone_is_flagged(self):
        repo = self.clone("shallow", "--depth", "2")
        data = build(repo)
        self.assertTrue(data["meta"]["shallow"])
        self.assertEqual([c["subject"] for c in data["commits"] if c.get("boundary")], ["Touch a, b, docs and packages"])
        self.assertTrue(any("shallow" in w for w in data["warnings"]))
        self.assertFalse(build(self.repo)["meta"]["shallow"])

    def test_truncated_only_when_cut(self):
        total = len(build(self.repo)["commits"])
        data = build(self.repo, "--max-commits", str(total))
        self.assertEqual((len(data["commits"]), data["meta"]["truncated"]), (total, False))
        data = build(self.repo, "--max-commits", str(total - 1))
        self.assertEqual((len(data["commits"]), data["meta"]["truncated"]), (total - 1, True))

    def test_bad_max_commits(self):
        cfg = self.tmp / "maxc.json"
        for bad in ({"max_commits": "abc"}, {"max_commits": -3}, {"max_commits": 0}, {"max_commits": 2.5},
                    {"max_commits": True}, {"max_files": "x"}, {"depth": 1.5}, {"lanes": "abc"},
                    {"lanes": ["a"]}, {"tags": "x"}, {"max_commits": "²"}, {"max_commits": "--5"},
                    {"ignore": [1]}, {"expand": [1]}, {"lanes": [{"name": "x", "paths": 5}]},
                    {"lanes": [{"name": "x", "paths": ["a/", 3]}]}):
            cfg.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(SystemExit, msg=bad):
                build(self.repo, "--config", str(cfg))
        cfg.write_text(json.dumps({"max_commits": " 3 "}), encoding="utf-8")
        self.assertEqual(len(build(self.repo, "--config", str(cfg))["commits"]), 3)
        cfg.write_text(json.dumps({"ignore": "docs/"}), encoding="utf-8")
        self.assertNotIn("docs", [lane["id"] for lane in build(self.repo, "--config", str(cfg))["lanes"]])

    def test_symlinked_side_files_stay_inside(self):
        repo = self.clone("untrusted-link")
        outside = self.tmp / "outside_notes.json"
        outside.write_text(json.dumps({"title": "LEAKED"}), encoding="utf-8")
        link = repo / ".git-lanes-notes.json"
        try:
            os.symlink(str(outside), str(link))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symlinks here")
        try:
            data = build(repo)
            self.assertNotEqual(data["meta"]["title"], "LEAKED")
            self.assertTrue(any("points outside the repository" in w for w in data["warnings"]))
        finally:
            link.unlink()

    def test_root_commit_in_meta(self):
        data = build(self.repo)
        self.assertEqual(data["meta"]["root"], by_subject(data, "Initial layout")["sha"])

    def test_reflog_message_not_kept(self):
        data = build(self.repo)
        self.assertTrue(data["remote_updates"])
        self.assertTrue(all(set(u) == {"ref", "sha", "date", "kind", "in_range"} for u in data["remote_updates"]))

    def test_ahead_counts_what_was_read(self):
        for extra in ([], ["--all"]):
            data = build(self.repo, *extra)
            local = sum(1 for c in data["commits"] if c["on_upstream"] is False)
            self.assertEqual(data["meta"]["upstream"]["ahead"], local, extra)


class GlobCase(unittest.TestCase):
    def test_globs(self):
        g = git_lanes.glob_to_regex
        self.assertTrue(g("src").match("src/a/b.py"))
        self.assertFalse(g("src").match("srcx/a.py"))
        self.assertTrue(g("src/").match("src/a.py"))
        self.assertTrue(g("**/*.md").match("README.md"))
        self.assertTrue(g("**/*.md").match("docs/x/y.md"))
        self.assertTrue(g("pkg/*/src/**").match("pkg/foo/src/a/b.c"))
        self.assertFalse(g("pkg/*/src/**").match("pkg/foo/bar/src/a.c"))
        self.assertTrue(g(".github/").match(".github/workflows/ci.yml"))
        self.assertTrue(g("./tools").match("tools/x"))
        self.assertTrue(g("src/[]/x").match("src/[]/x"))  # unclosed class: literal text, no crash
        self.assertTrue(g("src/[a!b]/x").match("src/!/x"))
        self.assertFalse(g("src/[a!b]/x").match("src/^/x"))
        self.assertTrue(g("[!a]x").match("bx"))
        self.assertFalse(g("[!a]x").match("ax"))
        self.assertTrue(g("[]a]x").match("]x"))

    def test_expand_with_depth(self):
        rules = git_lanes.LaneRules(depth=3, expand=["apps"])
        self.assertEqual(rules.lane_of("apps/api/sub/f.txt"), "apps/api/sub")
        self.assertEqual(git_lanes.LaneRules(expand=["apps"]).lane_of("apps/api/sub/f.txt"), "apps/api")

    def test_tag_candidates(self):
        c = git_lanes.tag_lane_candidates
        self.assertIn("web", c("web/v1.2.0"))
        self.assertIn("packages/foo", c("packages/foo/v2"))
        self.assertIn("@scope/foo", c("@scope/foo@1.0.0"))
        self.assertIn("core", c("core-v1.4"))
        self.assertIn("board", c("board_v3"))
        self.assertEqual(c("v1.0.0"), [])
        self.assertEqual(c("web-2-v1.0")[0], "web-2")
        self.assertIn("api", c("api_v2_rc1"))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Build a realistic-looking demo monorepo (synthetic, fixed seed) for screenshots and trying the page.

Usage: python3 make_demo.py <empty-folder>
Creates <folder>/origin.git and <folder>/shop (a web app, an API, a shared UI package, docs, infra),
about 80 commits over three months, per-package tags, a merged feature branch and a few unpushed commits.
"""

import random
from datetime import datetime, timedelta
import sys
from pathlib import Path

from make_fixture import git, write

PARTS = {
    "apps/web": ["src/pages/cart.tsx", "src/pages/checkout.tsx", "src/pages/home.tsx", "src/api.ts", "package.json"],
    "services/api": ["src/orders.go", "src/payments.go", "src/server.go", "migrations/0001_init.sql", "go.mod"],
    "packages/ui": ["src/Button.tsx", "src/Modal.tsx", "src/theme.ts", "package.json"],
    "docs": ["guide/setup.md", "guide/deploy.md", "api/orders.md"],
    "infra": ["terraform/main.tf", "k8s/api.yaml", "k8s/web.yaml"],
}
AUTHORS = {
    "apps/web": ["Mina Park", "Leo Garcia"],
    "services/api": ["Sam Okafor", "Ines Duarte"],
    "packages/ui": ["Mina Park"],
    "docs": ["Ines Duarte", "Leo Garcia"],
    "infra": ["Sam Okafor"],
}
VERBS = {
    "apps/web": ["Fix cart total rounding", "Add promo code field", "Lazy-load product images", "Show order history",
                 "Handle checkout timeout", "Polish mobile header", "Track add-to-cart events"],
    "services/api": ["Add idempotency keys to payments", "Paginate order list", "Retry card capture once",
                     "Validate postal codes", "Log slow queries", "Add refund endpoint"],
    "packages/ui": ["Add focus ring to Button", "Modal traps focus", "Dark theme tokens", "Shrink bundle size"],
    "docs": ["Document deploy steps", "Explain refund flow", "Update setup for Node 20"],
    "infra": ["Raise API memory limit", "Add staging namespace", "Pin Terraform provider"],
}


def build(base):
    rnd = random.Random(7)
    clock = [datetime(2024, 1, 8, 9, 30)]

    def tick(days):
        """The next commit time: some days later in working hours, always after the last one."""
        t = (clock[0] + timedelta(days=days)).replace(hour=rnd.randint(9, 17), minute=rnd.randint(0, 59))
        clock[0] = max(t, clock[0] + timedelta(minutes=rnd.randint(15, 90)))
        return clock[0].strftime("%Y-%m-%d %H:%M:00 -0500")

    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    origin, repo = base / "origin.git", base / "shop"
    git(base, "init", "-q", "--bare", str(origin))
    git(base, "init", "-q", str(repo))
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "remote", "add", "origin", str(origin))
    write(repo, "README.md", "# shop\n")
    for part, files in PARTS.items():
        for f in files:
            write(repo, part + "/" + f, "v0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Initial import", date="2024-01-08 09:30:00 -0500")
    versions = {"apps/web": [1, 0, 0], "services/api": [0, 9, 0], "packages/ui": [2, 0, 0]}
    tagname = {"apps/web": "web/v{}", "services/api": "api@{}", "packages/ui": "ui-v{}"}
    n = 0
    for week in range(1, 21):
        for _ in range(rnd.randint(3, 5)):
            n += 1
            part = rnd.choices(list(PARTS), weights=[5, 4, 2, 1, 1])[0]
            touched = [part] + ([rnd.choice(["packages/ui", "docs"])] if rnd.random() < 0.25 else [])
            for p in touched:
                for f in rnd.sample(PARTS[p], k=rnd.randint(1, 2)):
                    write(repo, p + "/" + f, "change {}\n".format(n))
            git(repo, "add", "-A")
            date = tick(rnd.choice([1, 1, 1, 2]))
            git(repo, "commit", "-q", "-m", rnd.choice(VERBS[part]), date=date, author=rnd.choice(AUTHORS[part]))
            if part in versions and rnd.random() < 0.18:
                v = versions[part]
                v[1] += 1
                v[2] = 0
                git(repo, "tag", "-a", tagname[part].format(".".join(map(str, v))), "-m",
                    "Release {} {}".format(part.split("/")[-1], ".".join(map(str, v))), date=date)
        if week == 12:
            git(repo, "checkout", "-q", "-b", "feature/refunds")
            for i, (p, f) in enumerate([("services/api", "src/refunds.go"), ("apps/web", "src/pages/refund.tsx"), ("docs", "api/refunds.md")]):
                write(repo, p + "/" + f, "refunds\n")
                git(repo, "add", "-A")
                git(repo, "commit", "-q", "-m", "Refunds: {}".format(f.rsplit("/", 1)[-1]), date=tick(1),
                    author="Sam Okafor")
            git(repo, "checkout", "-q", "main")
            git(repo, "merge", "-q", "--no-ff", "feature/refunds", "-m", "Merge branch 'feature/refunds'", date=tick(1))
            git(repo, "tag", "-a", "v2024.03", "-m", "March release train", date=tick(0))
        if week == 18:
            git(repo, "push", "-q", "origin", "main", date=date)
            git(repo, "branch", "--set-upstream-to=origin/main", "main")
    return repo


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(build(sys.argv[1]))

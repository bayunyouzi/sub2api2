"""Build/check the static bundle. Never ship an HTML page or runtime settings."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

BASE = "1f11761e7dc45e4578d23f902c562743d44fca52"
REPO = "bayunyouzi/sub2api2"
PREFIX = "/youzi-ui/v1/"
FILENAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,166}\.(?:js|css|svg|png|jpe?g|woff2?|webp)")
HASH = re.compile(r"[0-9a-f]{64}")
REV = re.compile(r"[0-9a-f]{40}")
ROOT = Path(__file__).resolve().parents[2]


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def contract(root=ROOT):
    routes = (root / "frontend/src/router/index.ts").read_text(encoding="utf-8")
    needed = ("home login register key-usage email-verify dashboard keys usage auth/callback "
              "model-plaza profile purchase redeem orders subscriptions monitor available-channels "
              "settings/mcp affiliate batch-image payment/result admin/dashboard").split()
    for route in needed:
        need(re.search(r"""\bpath\s*:\s*['"]/""" + re.escape(route) + """['"]""", routes),
             "Review missing frontend route /" + route)
    registered = set()
    for name in ("user", "auth", "payment", "model_plaza"):
        path = root / f"backend/internal/server/routes/{name}.go"
        groups = {"v1": "/api/v1"}
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r'^\s*(\w+)\s*:=\s*(\w+)\.Group\("([^"]*)"', line)
            if m and m[2] in groups:
                groups[m[1]] = groups[m[2]] + m[3]
            m = re.match(r'^\s*(\w+)\.(GET|POST|PUT|DELETE|PATCH)\("([^"]*)"', line)
            if m and m[1] in groups:
                registered.add(m[2] + " " + groups[m[1]] + m[3])
    expected = set(Path(__file__).with_name("contracts.txt").read_text().splitlines())
    need(len(expected) >= 29 and not expected - registered, "Review missing APIs: " + str(sorted(expected - registered)))
    print(f"Verified {len(needed)} critical frontend paths and {len(expected)} backend routes.")


# Only the presentation views checked in this overlay can change.
ADMIN_VIEWS = {
    'frontend/src/views/admin/AccountsView.vue',
    'frontend/src/views/admin/AnnouncementsView.vue',
    'frontend/src/views/admin/AuditLogView.vue',
    'frontend/src/views/admin/ChannelMonitorView.vue',
    'frontend/src/views/admin/ChannelsView.vue',
    'frontend/src/views/admin/DashboardView.vue',
    'frontend/src/views/admin/GroupsView.vue',
    'frontend/src/views/admin/PromoCodesView.vue',
    'frontend/src/views/admin/ProxiesView.vue',
    'frontend/src/views/admin/RedeemView.vue',
    'frontend/src/views/admin/SettingsView.vue',
    'frontend/src/views/admin/SubscriptionsView.vue',
    'frontend/src/views/admin/UsageView.vue',
    'frontend/src/views/admin/UsersView.vue',
    'frontend/src/views/admin/affiliates/AdminAffiliateRecordsTable.vue',
    'frontend/src/views/admin/orders/AdminPaymentPlansView.vue',
}


def apply():
    need(subprocess.check_output(["git", "status", "--porcelain", "--", "frontend"], cwd=ROOT) == b"",
         "Use a clean checkout")
    subprocess.run(["git", "apply", "--3way", "--index", "deploy/youzi-ui/site.patch"],
                   cwd=ROOT, check=True)
    names = subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=ROOT).decode().splitlines()
    need(names and all(n in ADMIN_VIEWS or n.startswith("frontend/src/") and not n.startswith((
        "frontend/src/api/", "frontend/src/stores/", "frontend/src/router/", "frontend/src/views/admin/"))
        for n in names), "Review changes outside the approved UI scope")
    contract()


def validate(m, sha):
    need(isinstance(sha, str) and REV.fullmatch(sha) and m.get("revision") == sha
         and m.get("repository") == REPO and m.get("schema") == 1, "Wrong release identity")
    need(m.get("scope", "user") in ("user", "console-v1"), "Unknown UI scope")
    files = m["files"]
    need(isinstance(files, dict) and 50 <= len(files) <= 2500, "Invalid bundle inventory")
    for n, h in files.items():
        need(FILENAME.fullmatch(n) and HASH.fullmatch(h), "Invalid file name or digest")
    need(m["entry"] in files and m["entry"].endswith(".js"), "Bad entry")
    for k, suffix in (("preload", ".js"), ("styles", ".css")):
        need(isinstance(m[k], list) and len(m[k]) <= 24 and all(
            x in files and x.endswith(suffix) for x in m[k]), "Bad link")
    need(m["styles"] and HASH.fullmatch(m["sha256"]) and 0 < m["size"] < 32 * 1024**2,
         "Bad asset metadata")


def package(dist, out, sha):
    need(REV.fullmatch(sha), "Invalid source commit")
    html = (dist / "index.html").read_text(encoding="utf-8")
    entries = re.findall(r'<script type="module" crossorigin src="/youzi-ui/v1/([^"]+)"></script>', html)
    links = re.findall(r'<link rel="(modulepreload|stylesheet)" crossorigin href="/youzi-ui/v1/([^"]+)">', html)
    need(len(entries) == 1 and html.count(PREFIX) == 1 + len(links), "Review changed HTML entry format")
    out.mkdir(exist_ok=True, parents=True)
    archive = out / "assets.tar.gz"
    files = {}
    admin_css = False
    with tarfile.open(archive, "w:gz", format=tarfile.GNU_FORMAT) as tf:
        for file in sorted((dist / PREFIX.strip("/")).iterdir()):
            need(file.is_file() and not file.is_symlink() and FILENAME.fullmatch(file.name), "Unexpected asset")
            data = file.read_bytes()
            need(0 < len(data) < 8*1024**2 and not any(p in data for p in (
                b"local-preview-only", b"demo-only-local", b"YOUZI-DEMO", b"/multi/manage",
                b"youzi@example.invalid", b"localhost:4180")), "Reject test or oversized file")
            if file.suffix == '.css' and b'.yz-admin-sidebar' in data and b'.yz-admin-overview' in data:
                admin_css = True
            files[file.name] = digest(data)
            tf.add(file, arcname=file.name, recursive=False)
    need(admin_css and any(n.startswith('UsersView-') and n.endswith('.js') for n in files),
         'Missing administration assets')
    meta = dict(schema=1, repository=REPO, revision=sha, entry=entries[0], scope='console-v1',
                preload=[v for k, v in links if k == "modulepreload"],
                styles=[v for k, v in links if k == "stylesheet"],
                files=files, size=archive.stat().st_size, sha256=digest(archive.read_bytes()))
    validate(meta, sha)
    (out / "web.json").write_text(json.dumps(meta, indent=2) + "\n")
    print("Verified", len(files), "files for", sha, meta["entry"])


if __name__ == "__main__":
    if sys.argv[1:] == ["apply"]:
        apply()
    elif sys.argv[1:] == ["contract"]:
        contract()
    elif len(sys.argv) == 5 and sys.argv[1] == "pack":
        package(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    else:
        sys.exit("usage: bundle.py apply | contract | pack DIST OUTPUT REVISION")

#!/usr/bin/env python3
"""Dong bo thu muc Google Drive AI_CDT_Elearning -> repo GitHub Pages.

Buoc 1 (plan):  python3 sync.py plan  --repo . --out plan.json LISTING.json [LISTING2.json ...]
    LISTING*.json la ket qua search_files ('<ROOT_ID>' in ancestors), moi trang mot file.
    Ghi plan.json: files can tai (download), file can xoa (delete), file bo qua (skipped).
Buoc 2 (apply): python3 sync.py apply --repo . --plan plan.json --downloads downloads.json
    downloads.json = {"duong/dan/trong/repo": "/duong/dan/file/da/tai", ...}
    Chep file vao repo, xoa file theo plan (co gioi han an toan), cap nhat state.json.
    Khong tu commit: buoc commit/push do nguoi chay lam (chi khi git status co thay doi).
"""
import json, os, sys, shutil, argparse, hashlib, datetime

ROOT_ID = "1YATXJF9PM0v3osW6XPTiry5XjBDhkThM"
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")
ALLOWED_EXT = {"html", "htm", "css", "js", "mjs", "json", "webp", "png", "jpg", "jpeg",
               "gif", "svg", "ico", "mp3", "mp4", "webm", "ogg", "wav", "m4a",
               "woff", "woff2", "ttf", "txt", "vtt"}
JUNK = {"desktop.ini", "thumbs.db", ".ds_store"}
PROTECTED_TOP = {".git", ".github", ".nojekyll", "README.md", "CNAME"}
MAX_BYTES = 95 * 1024 * 1024
MAX_DELETE = 15          # qua so nay thi khong xoa, chi bao cao
MAX_DELETE_RATIO = 0.25


def syncable(path):
    parts = path.split("/")
    name = parts[-1]
    if parts[0] in PROTECTED_TOP:
        return False
    if any(p.startswith(".") or p.startswith("~$") for p in parts):
        return False
    if name.lower() in JUNK or "." not in name:
        return False
    return name.rsplit(".", 1)[1].lower() in ALLOWED_EXT


def load_listing(files):
    out = []
    for fn in files:
        with open(fn, encoding="utf-8") as f:
            d = json.load(f)
        out.extend(d.get("files", []))
    return out


def tree_paths(items):
    byid = {f["id"]: f for f in items}
    def path(f):
        p = [f["title"]]
        q = f.get("parentId")
        seen = 0
        while q and q != ROOT_ID:
            if q not in byid or seen > 30:
                return None          # cha khong nam trong listing -> bo qua
            p.insert(0, byid[q]["title"])
            q = byid[q].get("parentId")
            seen += 1
        return "/".join(p) if q == ROOT_ID else None
    return path


def repo_files(repo):
    res = []
    for dp, dn, fn in os.walk(repo):
        dn[:] = [d for d in dn if not (dp == repo and d in PROTECTED_TOP) and not d.startswith(".")]
        for n in fn:
            rel = os.path.relpath(os.path.join(dp, n), repo).replace(os.sep, "/")
            res.append(rel)
    return res


def cmd_plan(a):
    items = [f for f in load_listing(a.listing) if not f.get("trashed")]
    path = tree_paths(items)
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    since = state.get("last_sync", "1970-01-01T00:00:00Z")
    chosen, skipped = {}, []
    for f in items:
        mt = f.get("mimeType", "")
        if mt == "application/vnd.google-apps.folder":
            continue
        p = path(f)
        if p is None:
            continue
        if mt.startswith("application/vnd.google-apps"):
            skipped.append({"path": p, "why": "file Google (Docs/Sheets...) khong dua len"}); continue
        if not syncable(p):
            skipped.append({"path": p, "why": "loai file khong dua len web"}); continue
        size = int(f.get("fileSize") or 0)
        if size > MAX_BYTES:
            skipped.append({"path": p, "why": "file qua lon (>95 MB)"}); continue
        cur = chosen.get(p)
        key = (size > 0, f.get("modifiedTime", ""), size)
        if cur is None or key > cur["key"]:
            chosen[p] = {"id": f["id"], "size": size, "modifiedTime": f.get("modifiedTime", ""), "key": key}
    downloads = []
    for p, c in sorted(chosen.items()):
        if c["size"] == 0:
            skipped.append({"path": p, "why": "file rong (0 byte) tren Drive"}); continue
        rp = os.path.join(a.repo, p)
        reason = None
        if not os.path.exists(rp):
            reason = "moi"
        elif os.path.getsize(rp) != c["size"]:
            reason = "khac kich thuoc"
        elif c["modifiedTime"] > since:
            reason = "sua sau lan dong bo truoc"
        if reason:
            downloads.append({"path": p, "id": c["id"], "size": c["size"], "reason": reason})
    drive_paths = set(chosen)
    existing = [x for x in repo_files(a.repo) if syncable(x)]
    deletes = sorted(x for x in existing if x not in drive_paths)
    plan = {"since": since, "listed": len(items), "download": downloads,
            "delete": deletes, "repo_syncable": len(existing), "skipped": skipped}
    json.dump(plan, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Drive: {len(items)} muc | can tai: {len(downloads)} | can xoa: {len(deletes)} | bo qua: {len(skipped)}")
    for d in downloads:
        print("  TAI ", d["path"], d["id"], d["reason"])
    for d in deletes:
        print("  XOA ", d)


def md5(fn):
    h = hashlib.md5()
    with open(fn, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def cmd_apply(a):
    plan = json.load(open(a.plan, encoding="utf-8"))
    dl = json.load(open(a.downloads, encoding="utf-8")) if a.downloads else {}
    changed, same, failed = [], [], []
    for d in plan["download"]:
        src = dl.get(d["path"])
        if not src or not os.path.exists(src):
            failed.append((d["path"], "chua tai duoc")); continue
        if os.path.getsize(src) != d["size"]:
            failed.append((d["path"], f"kich thuoc tai ve {os.path.getsize(src)} != {d['size']}")); continue
        dst = os.path.join(a.repo, d["path"])
        if os.path.exists(dst) and md5(dst) == md5(src):
            same.append(d["path"]); continue
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        shutil.copyfile(src, dst)
        changed.append(d["path"])
    deleted, held = [], []
    dels = plan["delete"]
    limit_ok = len(dels) <= MAX_DELETE and (plan["repo_syncable"] == 0 or
                                            len(dels) <= MAX_DELETE_RATIO * plan["repo_syncable"])
    if dels and (failed or not limit_ok or plan["listed"] == 0):
        held = dels
    else:
        for p in dels:
            os.remove(os.path.join(a.repo, p))
            deleted.append(p)
    if not failed:
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        st = {"last_sync": a.started or now}
        json.dump(st, open(STATE, "w"), indent=1)
    print(json.dumps({"cap_nhat": changed, "giong_het": same, "xoa": deleted,
                      "khong_xoa_vi_an_toan": held, "loi": failed}, ensure_ascii=False, indent=1))
    if failed:
        sys.exit(2)


ap = argparse.ArgumentParser()
sub = ap.add_subparsers(dest="cmd", required=True)
p1 = sub.add_parser("plan"); p1.add_argument("--repo", default="."); p1.add_argument("--out", default="plan.json")
p1.add_argument("listing", nargs="+")
p2 = sub.add_parser("apply"); p2.add_argument("--repo", default="."); p2.add_argument("--plan", default="plan.json")
p2.add_argument("--downloads"); p2.add_argument("--started", help="thoi diem bat dau liet ke Drive (UTC ISO)")
a = ap.parse_args()
cmd_plan(a) if a.cmd == "plan" else cmd_apply(a)

"""Command line interface.

    python3 -m kindle_sync scan              # what is on the Kindle (JSON)
    python3 -m kindle_sync sync --dry-run    # show what would change
    python3 -m kindle_sync sync              # write notes + state
    python3 -m kindle_sync status            # what was synced before

Configuration (first match wins): CLI flags, environment variables, then the
JSON config file (``$KINDLE_SYNC_CONFIG`` or
``~/.config/kindle-obsidian-sync/config.json``).
"""

import argparse
import json
import os
import sys

from . import sync as sync_mod
from .sync import build_entries, load_state
from .textutil import add_title_noise

DEFAULT_CONFIG = os.path.expanduser("~/.config/kindle-obsidian-sync/config.json")
DEFAULT_STATE = os.path.expanduser("~/.local/state/kindle-obsidian-sync/state.json")

DEFAULTS = {
    "kindle_root": "/Volumes/Kindle",
    "vault": None,
    "books_dir": None,                 # absolute, or relative to vault
    "state_file": DEFAULT_STATE,
    "create_missing": True,
    "highlights": True,
    "add_started": True,
    "min_percent_new_note": 1.0,
    "min_percent_journey": 1.0,
    "finished_percent": 99.0,
    "journey_heading": "Reading Journey",
    "highlights_heading": "Kindle Highlights",
    "new_note_properties": {},
    "title_noise": [],                 # regexes for trailing title tags to drop
    "lookup_pages": True,              # fill empty `pages` from Google Books / Open Library
    "google_books_api_key": None,      # or env GOOGLE_BOOKS_API_KEY
    "fill_covers": True,               # fill empty `cover`
    "covers_dir": "Attachments",       # vault folder for covers copied from the Kindle
}

ENV = {
    "KINDLE_SYNC_KINDLE": "kindle_root",
    "KINDLE_SYNC_VAULT": "vault",
    "KINDLE_SYNC_BOOKS_DIR": "books_dir",
    "KINDLE_SYNC_STATE": "state_file",
}


def load_config(args):
    cfg = dict(DEFAULTS)
    path = getattr(args, "config", None) or os.environ.get("KINDLE_SYNC_CONFIG") or DEFAULT_CONFIG
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            cfg.update(json.load(fh))
    for env, key in ENV.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    for key in ("kindle_root", "vault", "books_dir", "state_file"):
        val = getattr(args, key, None)
        if val:
            cfg[key] = val
    for key in ("kindle_root", "vault", "books_dir", "state_file"):
        if cfg.get(key):
            cfg[key] = os.path.expanduser(cfg[key])
    if cfg.get("books_dir") and not os.path.isabs(cfg["books_dir"]) and cfg.get("vault"):
        cfg["books_dir"] = os.path.join(cfg["vault"], cfg["books_dir"])
    cfg["_config_path"] = path
    return cfg


def _require(cfg, *keys):
    missing = [k for k in keys if not cfg.get(k)]
    if missing:
        sys.exit("missing configuration: %s (see README)" % ", ".join(missing))
    if "kindle_root" in keys and not os.path.isdir(os.path.join(cfg["kindle_root"], "documents")):
        sys.exit("Kindle not found at %s (is it connected over USB?)" % cfg["kindle_root"])
    if "books_dir" in keys and not os.path.isdir(cfg["books_dir"]):
        sys.exit("books folder not found: %s" % cfg["books_dir"])


def cmd_scan(cfg, args):
    _require(cfg, "kindle_root")
    add_title_noise(cfg.get("title_noise"))
    entries, warnings = build_entries(cfg["kindle_root"])
    out = []
    for e in sorted(entries, key=lambda e: (e.title or "").lower()):
        d = e.book.to_dict() if e.book else {"title": e.title, "authors": e.authors}
        d["title"] = e.title
        d["highlights"] = len(e.clips)
        if args.with_highlights:
            d["clippings"] = [c.to_dict() for c in e.clips]
        out.append(d)
    json.dump({"books": out, "warnings": warnings}, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def cmd_sync(cfg, args):
    _require(cfg, "kindle_root", "books_dir")
    report = sync_mod.sync(cfg, dry_run=args.dry_run)
    if args.json:
        json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return
    tag = "[dry-run] " if args.dry_run else ""
    for kind in ("created", "updated"):
        for item in report[kind]:
            print("%s%s: %s -> %s" % (tag, kind.upper(), item["title"], item["note"]))
            for ch in item["changes"]:
                print("    " + ch)
    print("%s%d created, %d updated, %d unchanged, %d skipped (no progress/highlights)" % (
        tag, len(report["created"]), len(report["updated"]),
        len(report["unchanged"]), len(report["skipped"])))
    for w in report["warnings"]:
        print("warning: " + w)


def cmd_pages(cfg, args):
    _require(cfg, "books_dir")
    state = load_state(cfg["state_file"])
    if args.retry:
        state["pages_lookup"] = {k: v for k, v in state.get("pages_lookup", {}).items() if not v.get("miss")}
    res = sync_mod.fill_pages(cfg, state, dry_run=args.dry_run, retry_days=0 if args.retry else 30)
    if not args.dry_run:
        sync_mod.save_state(cfg["state_file"], state)
    tag = "[dry-run] " if args.dry_run else ""
    for item in res["filled"]:
        print("%s%s: pages=%s (%s: %s)" % (tag, item["note"], item["pages"], item["source"], item["match"]))
    for name in res["not_found"]:
        print("%snot found: %s" % (tag, name))
    print("%s%d filled, %d not found" % (tag, len(res["filled"]), len(res["not_found"])))


def cmd_covers(cfg, args):
    _require(cfg, "books_dir")
    state = load_state(cfg["state_file"])
    if args.retry:
        state["cover_lookup"] = {k: v for k, v in state.get("cover_lookup", {}).items() if not v.get("miss")}
    res = sync_mod.fill_covers(cfg, state, dry_run=args.dry_run, retry_days=0 if args.retry else 30)
    if not args.dry_run:
        sync_mod.save_state(cfg["state_file"], state)
    tag = "[dry-run] " if args.dry_run else ""
    for item in res["filled"]:
        print("%s%s: %s (%s)" % (tag, item["note"], item["cover"], item["source"]))
    for name in res["not_found"]:
        print("%snot found: %s" % (tag, name))
    print("%s%d filled, %d not found (run `sync` with the Kindle connected to use its covers)" % (
        tag, len(res["filled"]), len(res["not_found"])))


def cmd_status(cfg, args):
    st = load_state(cfg["state_file"])
    if args.json:
        json.dump(st, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return
    runs = st.get("runs", [])
    print("state file: %s" % cfg["state_file"])
    print("last run: %s" % (runs[-1]["at"] if runs else "never"))
    for key, b in sorted(st.get("books", {}).items(), key=lambda kv: kv[1].get("title") or ""):
        print("- %s | %s%% | last read %s | %d highlights | %s" % (
            b.get("title"), b.get("last_percent"), (b.get("last_read") or "")[:10],
            len(b.get("highlights", [])), b.get("note")))


def main(argv=None):
    p = argparse.ArgumentParser(prog="kindle-sync", description="Sync Kindle progress and highlights into Obsidian book notes.")
    p.add_argument("--config", help="path to config.json")
    p.add_argument("--kindle", dest="kindle_root", help="Kindle mount point (default /Volumes/Kindle)")
    p.add_argument("--vault", help="Obsidian vault path")
    p.add_argument("--books-dir", dest="books_dir", help="book notes folder (absolute or relative to vault)")
    p.add_argument("--state", dest="state_file", help="state file path")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="print books, progress and highlight counts found on the Kindle")
    s.add_argument("--with-highlights", action="store_true")
    s = sub.add_parser("sync", help="update notes")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("pages", help="fill empty `pages` in all book notes from online catalogs")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--retry", action="store_true", help="retry books not found before")
    s = sub.add_parser("covers", help="fill empty `cover` from Open Library (no Kindle needed)")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--retry", action="store_true", help="retry books not found before")
    s = sub.add_parser("status", help="show what has been synced before")
    s.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return 1
    cfg = load_config(args)
    {"scan": cmd_scan, "sync": cmd_sync, "pages": cmd_pages, "covers": cmd_covers, "status": cmd_status}[args.cmd](cfg, args)
    return 0

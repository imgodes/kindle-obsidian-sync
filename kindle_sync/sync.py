"""Merge device progress + clippings and write them into Obsidian book notes."""

import datetime
import json
import os
import re
import shutil

from . import clippings as clip_mod
from . import device, lookup
from .notes import Note, authors_overlap, load_notes, safe_filename
from .textutil import add_title_noise, norm_text, norm_title, strip_noise

STATE_VERSION = 1


# --------------------------------------------------------------------- state
def load_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            st = json.load(fh)
        if st.get("version") == STATE_VERSION:
            return st
    except (OSError, ValueError):
        pass
    return {"version": STATE_VERSION, "runs": [], "books": {}}


def save_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, path)


# --------------------------------------------------------------------- model
class Entry(object):
    """A book as seen by the sync: device data and/or clippings."""

    def __init__(self, book=None, title=None, authors=None):
        self.book = book
        self.title = book.title if book else title
        self.authors = list(book.authors) if book else list(authors or [])
        self.clips = []

    @property
    def key(self):
        if self.book and self.book.asin:
            return "asin:" + self.book.asin
        return "title:" + norm_title(self.title or "", drop_subtitle=True)

    @property
    def percent(self):
        return self.book.percent if self.book else None

    @property
    def last_activity(self):
        dates = [c.added for c in self.clips if c.added]
        if self.book and self.book.last_read:
            dates.append(self.book.last_read)
        return max(dates) if dates else None

    @property
    def first_activity(self):
        dates = [c.added for c in self.clips if c.added]
        if self.book and self.book.last_read:
            dates.append(self.book.last_read)
        return min(dates) if dates else None


def _same_book(title_a, authors_a, title_b, authors_b):
    ka = {norm_title(title_a, drop_subtitle=True), norm_title(title_a)}
    kb = {norm_title(title_b, drop_subtitle=True), norm_title(title_b)}
    ka.discard("")
    kb.discard("")
    return bool(ka & kb) and authors_overlap(authors_a, authors_b)


def clean_title(title, authors):
    """Drop configured source tags, '(Author)' and ' - Author' from a title."""
    title = strip_noise(title)
    for a in authors:
        for suffix in ("(%s)" % a, " - %s" % a):
            if title.endswith(suffix) and len(title) > len(suffix):
                title = title[:-len(suffix)].strip()
    if " " not in title and title.count(".") >= 2:
        title = title.replace(".", " ").title()
    return title


def build_entries(kindle_root):
    books, warnings = device.scan(kindle_root)
    for b in books:
        b.title = clean_title(b.title, b.authors)
    entries = [Entry(book=b) for b in books]
    clip_path = os.path.join(kindle_root, "documents", "My Clippings.txt")
    clips = clip_mod.load(clip_path) if os.path.exists(clip_path) else []
    for c in clips:
        c_authors = [a for a in re.split(r"\s*;\s*", c.author) if a]
        title = clean_title(c.title, c_authors)
        target = None
        for e in entries:
            if _same_book(e.title or "", e.authors, title, c_authors):
                target = e
                break
        if target is None:
            target = Entry(title=title, authors=device._clean_authors(c_authors))
            entries.append(target)
        target.clips.append(c)
    for e in entries:
        e.clips.sort(key=lambda c: (c.loc_start or 0, c.added or datetime.datetime.min))
    return entries, warnings


# --------------------------------------------------------------------- notes
def find_note(entry, notes, state_book):
    if state_book and state_book.get("note"):
        for n in notes:
            if os.path.basename(n.path) == state_book["note"]:
                return n
    asin = entry.book.asin if entry.book else None
    for n in notes:
        if asin and n.fm_get("kindle-asin") == asin:
            return n
    keys = {norm_title(entry.title or "", drop_subtitle=True), norm_title(entry.title or "")}
    keys.discard("")
    for n in notes:
        if keys & n.match_keys() and authors_overlap(entry.authors, n.authors()):
            return n
    return None


def _fmt_date(dt):
    return dt.strftime("%Y-%m-%d") if dt else None


def _journey_latest_percent(note, heading):
    """Highest progress already logged in the Reading Journey, as a percent."""
    pages = note.fm_get("pages")
    try:
        pages = int(pages) if pages not in (None, "", []) else None
    except (TypeError, ValueError):
        pages = None
    best = None
    finished = False
    for line in note.section_text(heading).split("\n"):
        m = re.match(r"^\s*-\s*\d{4}-\d{2}-\d{2}:\s*(.+?)\s*$", line)
        if not m:
            continue
        val = m.group(1)
        if val.lower().startswith("finished"):
            finished = True
            continue
        pm = re.match(r"^(\d+(?:\.\d+)?)%$", val)
        nm = re.match(r"^(?:\d+-)?(\d+)$", val)
        pct = None
        if pm:
            pct = float(pm.group(1))
        elif nm and pages:
            pct = 100.0 * int(nm.group(1)) / pages
        if pct is not None:
            best = pct if best is None else max(best, pct)
    return best, finished


def _render_clip(c, cfg):
    meta = []
    if c.page:
        meta.append("pág. %s" % c.page)
    if c.loc_start:
        meta.append("pos. %s" % (c.loc_start if c.loc_end in (None, c.loc_start) else "%s-%s" % (c.loc_start, c.loc_end)))
    if c.added:
        meta.append(c.added.strftime("%Y-%m-%d"))
    tail = " · ".join(meta)
    bid = "^kh-%s" % c.id
    if c.kind == "note":
        return "- **Nota** (%s): %s %s\n" % (tail, c.text.replace("\n", " "), bid)
    quoted = "\n".join("> " + line if line else ">" for line in c.text.split("\n"))
    return "%s\n> — %s %s\n" % (quoted, tail, bid)


def _new_note_text(entry, cfg):
    b = entry.book
    title = entry.title or "Sem título"
    authors = entry.authors
    year = b.published if b else None
    publisher = b.publisher if b else None
    pages = (b.pages_in_book or b.calibre_pages) if b else None
    lines = ["---", 'title: "%s"' % title.replace('"', '\\"')]
    lines.append("author:" + "".join('\n  - "%s"' % a.replace('"', '\\"') for a in authors))
    lines.append('cover: ""')
    lines.append("published: %s" % (year or ""))
    lines.append("pages: %s" % (pages or ""))
    lines.append("genre:")
    lines.append("tags: []")
    asin = b.asin if b else None
    if asin and re.match(r"^B[0-9A-Z]{9}$", asin):
        lines.append('links:\n  - "https://www.amazon.com.br/dp/%s"' % asin)
    else:
        lines.append("links: []")
    if b and b.isbn:
        lines.append('isbn13: "%s"' % b.isbn)
    for k, v in cfg.get("new_note_properties", {}).items():
        lines.append("%s: %s" % (k, v))
    fonte = "%s - %s" % (", ".join(authors), title)
    if publisher or year:
        fonte += " (%s)" % ", ".join(x for x in (publisher, year) if x)
    lines.append('fonte: "%s"' % fonte.replace('"', '\\"'))
    lines.append('kindle-title: "%s"' % title.replace('"', '\\"'))
    lines.append("---")
    lines.append("# %s" % title)
    lines.append("")
    lines.append("<!-- Resumo curto, seletivo, com SUAS palavras. Anote só o que você acha que vai usar. -->")
    lines.append("")
    lines.append("")
    lines.append("## Notas")
    lines.append("")
    lines.append("")
    return "\n".join(lines) + "\n"


def _note_missing_pages(note):
    val = note.fm_get("pages")
    if val in (None, "", []):
        return True
    try:
        return int(str(val).strip()) <= 0
    except ValueError:
        return True


def fill_pages(cfg, state, notes=None, dry_run=False, retry_days=30, finder=None):
    """Fill the ``pages`` property of every book note that has none.

    Existing values are never overwritten. Lookups (hits and misses) are cached
    in the state file so books are not queried again on every run.
    """
    finder = finder or lookup.find_pages
    notes = notes if notes is not None else load_notes(cfg["books_dir"])
    cache = state.setdefault("pages_lookup", {})
    now = datetime.datetime.now()
    result = {"filled": [], "not_found": []}
    for note in notes:
        if not _note_missing_pages(note):
            continue
        name = os.path.basename(note.path)
        hit = cache.get(name)
        if hit and hit.get("miss"):
            when = datetime.datetime.fromisoformat(hit["at"])
            if (now - when).days < retry_days:
                result["not_found"].append(name)
                continue
            hit = None
        if not hit:
            title = note.fm_get("title")
            if not isinstance(title, str) or not title:
                title = os.path.splitext(name)[0].rsplit(" - ", 1)[0]
            isbn = note.fm_get("isbn13") or note.fm_get("isbn") or note.fm_get("isbn10")
            hit = finder(title, note.authors(), isbn if isinstance(isbn, str) else None,
                         cfg.get("google_books_api_key"))
            hit = dict(hit, at=now.isoformat(timespec="seconds")) if hit else \
                {"miss": True, "at": now.isoformat(timespec="seconds")}
            cache[name] = hit
        if hit.get("miss"):
            result["not_found"].append(name)
            continue
        note.fm_set("pages", int(hit["pages"]))
        if not dry_run:
            note.save()
        result["filled"].append({"note": name, "pages": hit["pages"],
                                 "source": hit["source"], "match": hit.get("match")})
    return result


def _note_missing_cover(note):
    for key in ("cover", "localCover"):
        val = note.fm_get(key)
        if isinstance(val, str) and val.strip():
            return False
    return True


def fill_covers(cfg, state, notes=None, books_by_note=None, dry_run=False, retry_days=30, finder=None):
    """Fill an empty ``cover`` property. Never overwrites an existing cover.

    Sources, best first: Amazon cover URL the Kindle recorded (store books),
    the Kindle's own thumbnail (copied into the vault, exact edition, works for
    sideloaded books), then Open Library by ISBN or title + author.
    """
    finder = finder or lookup.find_cover
    notes = notes if notes is not None else load_notes(cfg["books_dir"])
    books_by_note = books_by_note or {}
    cache = state.setdefault("cover_lookup", {})
    vault = cfg.get("vault") or os.path.dirname(cfg["books_dir"])
    covers_dir = cfg.get("covers_dir") or "Attachments"
    now = datetime.datetime.now()
    result = {"filled": [], "not_found": []}
    for note in notes:
        if not _note_missing_cover(note):
            continue
        name = os.path.basename(note.path)
        book = books_by_note.get(name)
        value, source = None, None
        if book is not None and book.cover_url:
            value, source = book.cover_url, "kindle-amazon"
        elif book is not None and book.thumbnail:
            rel = os.path.join(covers_dir, os.path.splitext(name)[0] + ".jpg")
            if not dry_run:
                dest = os.path.join(vault, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if not os.path.exists(dest):
                    shutil.copyfile(book.thumbnail, dest)
            value, source = rel, "kindle-thumbnail"
        else:
            hit = cache.get(name)
            if hit and hit.get("miss") and (now - datetime.datetime.fromisoformat(hit["at"])).days < retry_days:
                result["not_found"].append(name)
                continue
            if not hit or hit.get("miss"):
                title = note.fm_get("title")
                if not isinstance(title, str) or not title:
                    title = os.path.splitext(name)[0].rsplit(" - ", 1)[0]
                isbn = note.fm_get("isbn13") or note.fm_get("isbn") or note.fm_get("isbn10")
                hit = finder(title, note.authors(), isbn if isinstance(isbn, str) else None)
                hit = dict(hit, at=now.isoformat(timespec="seconds")) if hit else \
                    {"miss": True, "at": now.isoformat(timespec="seconds")}
                cache[name] = hit
            if hit.get("miss"):
                result["not_found"].append(name)
                continue
            value, source = hit["url"], hit["source"]
        note.fm_set("cover", value)
        if not dry_run:
            note.save()
        result["filled"].append({"note": name, "cover": value, "source": source})
    return result


def qualifies_for_new_note(entry, cfg):
    if entry.clips:
        return True
    pct = entry.percent
    return pct is not None and pct >= cfg.get("min_percent_new_note", 1.0)


def sync(cfg, dry_run=False, log=print):
    kindle = cfg["kindle_root"]
    folder = cfg["books_dir"]
    journey = cfg.get("journey_heading", "Reading Journey")
    hl_heading = cfg.get("highlights_heading", "Kindle Highlights")
    state = load_state(cfg["state_file"])
    add_title_noise(cfg.get("title_noise"))
    entries, warnings = build_entries(kindle)
    notes = load_notes(folder)
    report = {"updated": [], "created": [], "unchanged": [], "skipped": [], "warnings": warnings}
    books_by_note = {}
    now = datetime.datetime.now()

    for entry in sorted(entries, key=lambda e: (e.title or "").lower()):
        sb = state["books"].get(entry.key, {})
        note = find_note(entry, notes, sb)
        created = False
        if note is None:
            if not cfg.get("create_missing", True) or not qualifies_for_new_note(entry, cfg):
                report["skipped"].append({"title": entry.title, "percent": entry.percent,
                                          "highlights": len(entry.clips)})
                continue
            name = safe_filename("%s - %s" % (entry.title, ", ".join(entry.authors[:2]) or "Desconhecido")) + ".md"
            path = os.path.join(folder, name)
            if os.path.exists(path):
                note = Note(path)
            else:
                note = Note.__new__(Note)
                note.path = path
                note.original = ""
                note.text = _new_note_text(entry, cfg)
                created = True
            notes.append(note)

        changes = []
        b = entry.book
        if b is not None:
            books_by_note[os.path.basename(note.path)] = b
        pct = entry.percent

        # ---- progress (Reading Journey + properties)
        if b and b.last_read and (pct is not None or b.page):
            latest, finished = _journey_latest_percent(note, journey)
            journey_lines = []
            has_entries = latest is not None or finished or bool(
                re.search(r"^\s*-\s*\d{4}-\d{2}-\d{2}:", note.section_text(journey), re.M))
            if pct is not None and pct >= cfg.get("min_percent_journey", 1.0):
                if not has_entries and cfg.get("add_started", True):
                    start = entry.first_activity or b.last_read
                    journey_lines.append("- %s: Started" % _fmt_date(start))
                if (latest is None or pct > latest + 0.5) and not finished \
                        and sb.get("last_position") != b.lpr:
                    journey_lines.append("- %s: %d%%" % (_fmt_date(b.last_read), int(round(pct))))
                if pct >= cfg.get("finished_percent", 99.0) and not finished:
                    journey_lines.append("- %s: Finished" % _fmt_date(b.last_read))
            if journey_lines:
                note.append_to_section(journey, "\n".join(journey_lines))
                changes.append("journey: " + "; ".join(l[2:] for l in journey_lines))
            if pct is not None and note.fm_set("kindle-progress", int(round(pct))):
                changes.append("kindle-progress=%d" % int(round(pct)))
            if b.page and note.fm_set("kindle-page", b.page):
                changes.append("kindle-page=%s" % b.page)
            if note.fm_set("kindle-lastRead", _fmt_date(b.last_read)):
                changes.append("kindle-lastRead=%s" % _fmt_date(b.last_read))
            pages = b.pages_in_book or b.calibre_pages
            if pages and note.fm_get("pages") in (None, "", []):
                note.fm_set("pages", pages)
                changes.append("pages=%s" % pages)

        # ---- highlights
        synced = set(sb.get("highlights", []))
        body_norm = norm_text(note.text)
        new_clips = []
        for c in entry.clips:
            if c.id in synced or ("^kh-" + c.id) in note.text:
                synced.add(c.id)
                continue
            t = norm_text(c.text)
            if len(t) >= 12 and t in body_norm:
                synced.add(c.id)  # already in the note (e.g. Kindle Highlights plugin)
                continue
            new_clips.append(c)
        if new_clips and cfg.get("highlights", True):
            block = "\n".join(_render_clip(c, cfg) for c in new_clips)
            note.append_to_section(hl_heading, block)
            changes.append("+%d highlights" % len(new_clips))
            synced.update(c.id for c in new_clips)

        item = {"title": entry.title, "note": os.path.basename(note.path),
                "percent": round(pct, 1) if pct is not None else None,
                "page": b.page if b else None,
                "last_read": _fmt_date(b.last_read) if b else None,
                "highlights_total": len(entry.clips), "changes": changes}
        if created:
            report["created"].append(item)
        elif note.changed:
            report["updated"].append(item)
        else:
            report["unchanged"].append(item)

        if not dry_run:
            if note.changed:
                note.save()
            state["books"][entry.key] = {
                "title": entry.title,
                "note": os.path.basename(note.path),
                "last_position": b.lpr if b else sb.get("last_position"),
                "last_percent": round(pct, 1) if pct is not None else sb.get("last_percent"),
                "last_read": b.last_read.isoformat(timespec="seconds") if b and b.last_read else sb.get("last_read"),
                "highlights": sorted(synced),
                "synced_at": now.isoformat(timespec="seconds"),
            }

    extras = []
    if cfg.get("lookup_pages", True):
        report["pages"] = fill_pages(cfg, state, notes=notes, dry_run=dry_run)
        extras += [(i["note"], "pages=%s (%s)" % (i["pages"], i["source"])) for i in report["pages"]["filled"]]
    if cfg.get("fill_covers", True):
        report["covers"] = fill_covers(cfg, state, notes=notes, books_by_note=books_by_note, dry_run=dry_run)
        extras += [(i["note"], "cover (%s)" % i["source"]) for i in report["covers"]["filled"]]
    if extras:
        for note_name, change in extras:
            item = {"note": note_name, "changes": [change]}
            for kind in ("updated", "created", "unchanged"):
                hit = [x for x in report[kind] if x["note"] == item["note"]]
                if hit:
                    hit[0]["changes"].append(change)
                    if kind == "unchanged":
                        report["unchanged"].remove(hit[0])
                        report["updated"].append(hit[0])
                    break

    if not dry_run:
        state["runs"] = (state.get("runs", []) + [{
            "at": now.isoformat(timespec="seconds"),
            "created": len(report["created"]), "updated": len(report["updated"]),
        }])[-50:]
        save_state(cfg["state_file"], state)
    return report

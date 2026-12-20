"""Scan a USB-mounted Kindle for books and their reading progress.

Works for sideloaded files (MOBI/AZW3/KFX/PDF) and for store books, because
reading state lives in each book's ``.sdr`` sidecar folder on the device, not
in the cloud.
"""

import datetime
import json
import os
import re

from . import krds, mobi
from .textutil import nfc, norm_title, split_id_suffix, strip_noise

BOOK_EXTS = (".mobi", ".azw", ".azw3", ".kfx", ".pdf", ".epub", ".txt")
SKIP_DIRS = ("dictionaries", ".cache")
SKIP_TITLES = ("my clippings",)
_SIDECAR_EXTS = (".mbs", ".yjf", ".pdt", ".yjr", ".mbp1", ".pds", ".azw3f", ".azw3r")
_ACTIONS = re.compile(r"^(Start|End)Actions\.data\..*\.asc$")


def _ms_to_dt(ms):
    try:
        return datetime.datetime.fromtimestamp(ms / 1000.0)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _pos_number(s):
    """'Ac4DAAAAAAAA:16307' -> 16307, '56880:56841:31:...' -> 56880, '54 0 0 0' -> 54."""
    if not isinstance(s, str) or not s:
        return None
    if ":" in s:
        head, tail = s.split(":", 1)
        if head.isdigit():
            return int(head)
        num = tail.split(":")[0]
        return int(num) if num.isdigit() else None
    first = s.split()[0]
    return int(first) if first.isdigit() else None


class Book(object):
    """One book as seen on the device (file and/or sidecar)."""

    def __init__(self):
        self.path = None            # book file, relative to the Kindle root
        self.sdrs = []              # sidecar dirs, absolute
        self.title = None
        self.authors = []
        self.asin = None
        self.ids = set()            # every identifier seen (ASIN, calibre UUID, cdeKey)
        self.thumbnail = None       # absolute path of the device's cover thumbnail
        self.cover_url = None       # Amazon cover URL (store books)
        self.fmt = None             # mobi, kfx, pdf, ...
        self.publisher = None
        self.published = None
        self.isbn = None
        self.calibre_pages = None
        self.pages_in_book = None   # from Start/EndActions or apnx
        self.lpr = None             # last read position
        self.fpr = None             # furthest read position
        self.total = None           # denominator for percent
        self.last_read = None       # datetime
        self.page = None            # current page (apnx, pdf)
        self.unreadable = False
        self.device_pages = None    # page count shown by the device (apnx; may be approximate)
        self.store_title = None     # title from Amazon StartActions (store books)

    @property
    def percent(self):
        if self.fmt == "pdf" and self.page and self.pages_in_book:
            return min(100.0, 100.0 * self.page / self.pages_in_book)
        if self.lpr is not None and self.total:
            return min(100.0, 100.0 * self.lpr / self.total)
        return None

    @property
    def key(self):
        if self.asin:
            return "asin:" + self.asin
        return "title:" + norm_title(self.title or "")

    def to_dict(self):
        pct = self.percent
        return {
            "key": self.key, "title": self.title, "authors": self.authors, "asin": self.asin,
            "format": self.fmt, "path": self.path, "publisher": self.publisher,
            "published": self.published, "isbn": self.isbn,
            "pages": self.pages_in_book or self.calibre_pages, "page": self.page,
            "device_pages": self.device_pages,
            "position": self.lpr, "furthest": self.fpr, "total": self.total,
            "percent": round(pct, 1) if pct is not None else None,
            "last_read": self.last_read.isoformat(timespec="seconds") if self.last_read else None,
            "unreadable": self.unreadable,
        }


def _calibre_metadata(root):
    path = os.path.join(root, "metadata.calibre")
    out = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for entry in json.load(fh):
                out[nfc(entry.get("lpath", ""))] = entry
    except (OSError, ValueError):
        pass
    return out


def _clean_title(t):
    t = nfc(t or "")
    t, _ = split_id_suffix(t)
    t = re.sub(r"\s*\((?:Portuguese|English) Edition\)(?:\s*[A-Z0-9]{10})?$", "", t).strip()
    t = strip_noise(t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


def _clean_authors(authors):
    """'Chapple, Mike;Shimonski, Robert;' / 'Dowbor, Ladislau' -> ['Mike Chapple', ...]."""
    out = []
    for a in authors:
        for part in re.split(r"\s*;\s*", nfc(a or "")):
            part = part.strip(" ,;")
            if not part or part in (".", "Desconhecido", "Unknown") or part.startswith("http"):
                continue
            if part.count(",") == 1:
                last, first = [x.strip() for x in part.split(",")]
                part = (first + " " + last).strip()
            if part.lower() not in [o.lower() for o in out]:
                out.append(part)
    return out


def _title_from_filename(stem):
    stem, ident = split_id_suffix(stem)
    stem = strip_noise(stem)
    stem = re.sub(r"\s*\((?:Portuguese|English) Edition\)$", "", stem)
    author = None
    m = re.match(r"^(.*) \(([^()]+)\)$", stem)
    if m:
        stem, author = m.group(1), m.group(2)
    elif " - " in stem:
        stem, author = stem.rsplit(" - ", 1)
    # calibre "Article moved to end": "coragem de nao agradar, A"
    m = re.match(r"^(.*), (A|O|As|Os|The|Uma|Um)$", stem)
    if m:
        stem = m.group(2) + " " + m.group(1)
    return stem.replace("_ ", ": ").strip(), author, ident


def _read_sidecar(book, sdr):
    try:
        names = os.listdir(sdr)
    except OSError:
        book.unreadable = True
        return
    best = None
    for name in names:
        if name.startswith("._") or name.endswith(".bad_file"):
            continue
        full = os.path.join(sdr, name)
        ext = os.path.splitext(name)[1].lower()
        if ext in (".pdt", ".pds"):
            book.fmt = "pdf"
        if ext in _SIDECAR_EXTS:
            try:
                data = krds.parse_file(full)
            except (krds.KRDSError, OSError):
                continue
            if "lpr" in data and len(data["lpr"]) >= 2:
                pos = _pos_number(data["lpr"][1])
                ts = _ms_to_dt(data["lpr"][2]) if len(data["lpr"]) > 2 and isinstance(data["lpr"][2], int) else None
                if ts is None:
                    ts = datetime.datetime.fromtimestamp(os.path.getmtime(full))
                if pos is not None and (best is None or ts > best[1]):
                    best = (pos, ts)
            if "fpr" in data and data["fpr"]:
                fpr = _pos_number(data["fpr"][0])
                if fpr is not None:
                    book.fpr = max(book.fpr or 0, fpr)
            if "erl" in data and data["erl"]:
                erl = _pos_number(data["erl"][0])
                if erl and erl > 0:
                    book.total = max(book.total or 0, erl)
        elif _ACTIONS.match(name):
            try:
                with open(full, encoding="utf-8") as fh:
                    actions = json.load(fh)
            except (OSError, ValueError):
                continue
            info = actions.get("bookInfo") or {}
            if isinstance(info.get("erl"), int) and info["erl"] > 0:
                book.total = max(book.total or 0, info["erl"])
            if info.get("asin") and not book.asin:
                book.asin = info["asin"]
            if info.get("imageUrl") and str(info["imageUrl"]).startswith("https://"):
                book.cover_url = info["imageUrl"]
            data = actions.get("data") or {}
            pages = (data.get("readingPages") or {}).get("pagesInBook")
            if isinstance(pages, int) and pages > 0:
                book.pages_in_book = pages
            cur = data.get("currentBook") or {}
            if cur.get("title"):
                book.store_title = nfc(cur["title"])
            if cur.get("authors") and not book.authors:
                book.authors = [nfc(a) for a in cur["authors"] if isinstance(a, str)]
        elif ext == ".apnx" and book.fmt in ("mobi", "azw", "azw3"):
            ap = mobi.read_apnx(full)
            if ap and ap["pages"]:
                book._apnx = ap["pages"]
    if best and (book.last_read is None or best[1] > book.last_read):
        book.lpr, book.last_read = best


def scan(root):
    """Return (books, warnings). ``root`` is the Kindle mount point."""
    docs = os.path.join(root, "documents")
    calibre = _calibre_metadata(root)
    books = {}
    sdrs = {}
    warnings = []
    for dirpath, dirnames, filenames in os.walk(docs):
        rel = os.path.relpath(dirpath, docs)
        if rel.split(os.sep)[0] in SKIP_DIRS:
            dirnames[:] = []
            continue
        for d in list(dirnames):
            if d.endswith(".sdr") and not d.startswith("._"):
                sdrs.setdefault(dirpath, []).append(d)
                dirnames.remove(d)
        for f in filenames:
            if f.startswith("._") or not f.lower().endswith(BOOK_EXTS):
                continue
            full = os.path.join(dirpath, f)
            relpath = nfc(os.path.relpath(full, root))
            stem = os.path.splitext(f)[0]
            b = Book()
            b.path = relpath
            b.fmt = os.path.splitext(f)[1].lower().lstrip(".")
            if not os.path.exists(full):
                b.unreadable = True
            books[(dirpath, nfc(stem))] = b

    # Attach sidecars to their book (same stem) or create sidecar-only books.
    for dirpath, names in sdrs.items():
        for d in names:
            stem = nfc(d[:-4])
            target = books.get((dirpath, stem))
            if target is None:
                # Newer firmware also writes "<Store title>_<id>.sdr" next to the book.
                _t, ident = split_id_suffix(stem)
                for (dp, st), bk in books.items():
                    if dp == dirpath and ident and ident in st:
                        target = bk
                        break
            if target is None:
                target = Book()
                books[(dirpath, stem)] = target
            target.sdrs.append(os.path.join(dirpath, d))

    out = []
    for (dirpath, stem), b in books.items():
        meta = calibre.get(b.path) if b.path else None
        ftitle, fauthor, ident = _title_from_filename(stem)
        if meta:
            b.title = _clean_title(meta.get("title"))
            authors = [a for a in meta.get("authors", []) if a and a not in (".", "Desconhecido", "Unknown")]
            b.authors = [nfc(a).rstrip(",;") for a in authors]
            b.publisher = meta.get("publisher")
            if meta.get("pubdate") and not str(meta["pubdate"]).startswith("0101"):
                b.published = str(meta["pubdate"])[:4]
            ids = meta.get("identifiers") or {}
            b.isbn = ids.get("isbn")
            b.asin = ids.get("mobi-asin") or ids.get("asin")
            if isinstance(meta.get("pages"), int) and meta["pages"] > 0:
                b.calibre_pages = meta["pages"]
        if b.path and b.fmt in ("mobi", "azw", "azw3"):
            try:
                info = mobi.read_mobi(os.path.join(root, b.path))
            except OSError:
                info = None
            if info:
                b.total = info["text_length"]
                if info["asin"]:
                    b.ids.add(info["asin"])
                if not b.title and info["title"]:
                    b.title = nfc(info["title"])
                if not b.authors and info["authors"]:
                    b.authors = [nfc(a) for a in info["authors"]]
        if ident and not b.asin and re.match(r"^B[0-9A-Z]{9}$", ident):
            b.asin = ident
        for sdr in b.sdrs:
            _read_sidecar(b, sdr)
            _t, sid = split_id_suffix(os.path.basename(sdr)[:-4])
            if sid:
                b.ids.add(sid)
        b.ids.update(x for x in (b.asin, ident) if x)
        for i in b.ids:
            thumb = os.path.join(root, "system", "thumbnails", "thumbnail_%s_EBOK_portrait.jpg" % i)
            if os.path.exists(thumb):
                b.thumbnail = thumb
                break
        if b.store_title:
            b.title = b.store_title
        b.title = _clean_title(b.title)
        if not b.title or re.match(r"^[0-9]+\.pdf$|^[0-9a-f]{32}$", b.title):
            b.title = re.sub(r"\.pdf-cdeKey$", "", ftitle)
        b.authors = _clean_authors(b.authors)
        for a in b.authors:
            if b.title.endswith("(%s)" % a):
                b.title = b.title[:-len(a) - 2].strip()
        if b.title and re.search(r"\s[A-Z0-9]{10}$", b.title):
            b.title = re.sub(r"\s[A-Z0-9]{10}$", "", b.title)
        if not b.authors and fauthor:
            b.authors = [fauthor]
        apnx = getattr(b, "_apnx", None)
        if apnx and b.lpr is not None and b.fmt != "pdf":
            b.page = mobi.page_for_offset(apnx, b.lpr)
            b.device_pages = len(apnx)
        if b.fmt == "pdf" and b.lpr is not None:
            b.page = b.lpr + 1  # pdt positions are 0-based page indexes
            b.total = None
        if b.title and norm_title(b.title) in SKIP_TITLES:
            continue
        if b.unreadable:
            warnings.append("unreadable on this OS (filename encoding): %s" % (b.path or stem))
        if b.path is None and b.lpr is None:
            continue  # empty leftover sidecar
        out.append(b)
    return _merge_duplicates(out), warnings


def _merge_duplicates(books):
    """Same title present both as a file and as a leftover sidecar: keep newest progress."""
    by_title = {}
    for b in books:
        k = norm_title(b.title or "", drop_subtitle=True)
        if k in by_title:
            a = by_title[k]
            newer = b if (b.last_read or datetime.datetime.min) > (a.last_read or datetime.datetime.min) else a
            older = a if newer is b else b
            for attr in ("path", "asin", "publisher", "published", "isbn", "calibre_pages", "pages_in_book", "total", "fmt", "thumbnail", "cover_url"):
                if getattr(newer, attr) is None and getattr(older, attr) is not None:
                    setattr(newer, attr, getattr(older, attr))
            if not newer.authors:
                newer.authors = older.authors
            by_title[k] = newer
        else:
            by_title[k] = b
    return list(by_title.values())

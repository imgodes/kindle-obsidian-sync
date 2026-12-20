"""Look up a book's page count online (Google Books, Open Library).

Order: Google Books (only with an API key: anonymous quota is often zero),
Open Library by ISBN, Open Library full-text search by title + author.
Results are verified by author overlap so a different book is not picked.
"""

import json
import os
import re
import urllib.parse
import urllib.request

from .notes import authors_overlap
from .textutil import norm_author, norm_title

UA = "kindle-obsidian-sync (+https://github.com/imgodes/kindle-obsidian-sync)"
TIMEOUT = 15


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _isbn_clean(isbn):
    s = re.sub(r"[^0-9Xx]", "", str(isbn or ""))
    return s if len(s) in (10, 13) else None


def google_books(title, authors, isbn=None, api_key=None):
    if not api_key:
        return None
    if isbn:
        q = "isbn:%s" % isbn
    else:
        q = "intitle:%s" % title
        if authors:
            q += " inauthor:%s" % authors[0]
    url = "https://www.googleapis.com/books/v1/volumes?" + urllib.parse.urlencode(
        {"q": q, "maxResults": 5, "key": api_key,
         "fields": "items(volumeInfo(title,authors,pageCount))"})
    for item in (_get(url).get("items") or []):
        info = item.get("volumeInfo") or {}
        pages = info.get("pageCount")
        if isinstance(pages, int) and pages > 0 and (isbn or _accept(title, authors, info.get("title"), info.get("authors") or [])):
            return {"pages": pages, "source": "googlebooks", "match": info.get("title")}
    return None


def openlibrary_isbn(isbn):
    url = "https://openlibrary.org/api/books?" + urllib.parse.urlencode(
        {"bibkeys": "ISBN:%s" % isbn, "jscmd": "data", "format": "json"})
    for v in _get(url).values():
        pages = v.get("number_of_pages")
        if isinstance(pages, int) and pages > 0:
            return {"pages": pages, "source": "openlibrary-isbn", "match": v.get("title")}
    return None


def _surname(author):
    parts = re.sub(r"[^\w\s-]", " ", author or "").split()
    return parts[-1] if parts else ""


def _tokens(authors):
    return {t for t in " ".join(norm_author(a) for a in authors).split() if len(t) > 2}


def _accept(title, authors, doc_title, doc_authors):
    """Same author (both known), or the same title when the note's author is unreliable."""
    if authors and doc_authors and _tokens(authors) and _tokens(doc_authors) \
            and authors_overlap(authors, doc_authors):
        return True
    a = norm_title(title, drop_subtitle=True)
    return bool(a) and a == norm_title(doc_title or "", drop_subtitle=True)


def openlibrary_search(title, authors):
    short = norm_title(title, drop_subtitle=True) or norm_title(title)
    queries = []
    if authors:
        queries.append(short + " " + _surname(authors[0]))
    queries.append(short)
    words = short.split()
    if authors and len(words) > 2:
        queries.append(" ".join(words[:2]) + " " + _surname(authors[0]))
    for q in queries:
        url = "https://openlibrary.org/search.json?" + urllib.parse.urlencode(
            {"q": q, "limit": 10, "fields": "title,author_name,number_of_pages_median"})
        for doc in (_get(url).get("docs") or []):
            pages = doc.get("number_of_pages_median")
            if isinstance(pages, int) and pages > 0 and \
                    _accept(title, authors, doc.get("title"), doc.get("author_name") or []):
                return {"pages": pages, "source": "openlibrary-search", "match": doc.get("title")}
    return None


def _head_ok(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status == 200
    except Exception:
        return False


def find_cover(title, authors, isbn=None):
    """Return {"url", "source", "match"} for a cover image, or None."""
    isbn = _isbn_clean(isbn)
    if isbn:
        url = "https://covers.openlibrary.org/b/isbn/%s-L.jpg" % isbn
        if _head_ok(url + "?default=false"):
            return {"url": url, "source": "openlibrary-isbn", "match": isbn}
    short = norm_title(title, drop_subtitle=True) or norm_title(title)
    queries = [short + " " + _surname(authors[0])] if authors else []
    queries.append(short)
    for q in queries:
        try:
            docs = _get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(
                {"q": q, "limit": 10, "fields": "title,author_name,cover_i"})).get("docs") or []
        except Exception:
            docs = []
        for doc in docs:
            if doc.get("cover_i") and _accept(title, authors, doc.get("title"), doc.get("author_name") or []):
                return {"url": "https://covers.openlibrary.org/b/id/%s-L.jpg" % doc["cover_i"],
                        "source": "openlibrary-search", "match": doc.get("title")}
    return None


def find_pages(title, authors, isbn=None, api_key=None):
    """Return {"pages", "source", "match"} or None. Network errors are swallowed."""
    isbn = _isbn_clean(isbn)
    api_key = api_key or os.environ.get("GOOGLE_BOOKS_API_KEY")
    attempts = []
    if isbn:
        attempts.append(lambda: google_books(title, authors, isbn, api_key))
        attempts.append(lambda: openlibrary_isbn(isbn))
    attempts.append(lambda: google_books(title, authors, None, api_key))
    attempts.append(lambda: openlibrary_search(title, authors))
    for fn in attempts:
        try:
            res = fn()
        except Exception:  # network, JSON, HTTP errors: try the next source
            res = None
        if res:
            return res
    return None

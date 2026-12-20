"""Parser for the device's ``documents/My Clippings.txt``.

Supports the Portuguese (pt-BR) and English device languages. Each entry is:

    Title (Author)
    - Seu destaque na página 30 | posição 455-456 | Adicionado: terça-feira, 3 de setembro de 2024 19:40:09
    <blank>
    text
    ==========
"""

import datetime
import re

from .textutil import nfc, short_hash

SEPARATOR = "=========="

_PT_MONTHS = {m: i + 1 for i, m in enumerate(
    ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
     "agosto", "setembro", "outubro", "novembro", "dezembro"])}
_EN_MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}

_KIND = [
    (re.compile(r"\b(destaque|highlight)\b", re.I), "highlight"),
    (re.compile(r"\b(nota|note)\b", re.I), "note"),
    (re.compile(r"\b(marcador|bookmark)\b", re.I), "bookmark"),
]
_PAGE = re.compile(r"(?:página|page)\s+([0-9ivxlcdm]+)", re.I)
_LOC = re.compile(r"(?:posição|location|loc\.)\s+(\d+)(?:-(\d+))?", re.I)
_PT_DATE = re.compile(r"(\d{1,2}) de (\w+) de (\d{4}) (\d{1,2}):(\d{2}):(\d{2})", re.I)
_EN_DATE = re.compile(r"(\w+) (\d{1,2}), (\d{4}) (\d{1,2}):(\d{2}):(\d{2})(?: ?([AP]M))?", re.I)


def _parse_date(s):
    m = _PT_DATE.search(s)
    if m and m.group(2).lower() in _PT_MONTHS:
        d, mon, y, hh, mm, ss = m.groups()
        return datetime.datetime(int(y), _PT_MONTHS[mon.lower()], int(d), int(hh), int(mm), int(ss))
    m = _EN_DATE.search(s)
    if m and m.group(1).lower() in _EN_MONTHS:
        mon, d, y, hh, mm, ss, ampm = m.groups()
        hh = int(hh)
        if ampm:
            hh = hh % 12 + (12 if ampm.upper() == "PM" else 0)
        return datetime.datetime(int(y), _EN_MONTHS[mon.lower()], int(d), hh, int(mm), int(ss))
    return None


def split_title_author(line):
    """'Title (Author)' -> ('Title', 'Author'). Handles nested parens in title."""
    line = nfc(line).strip()
    if line.endswith(")"):
        depth = 0
        for i in range(len(line) - 1, -1, -1):
            if line[i] == ")":
                depth += 1
            elif line[i] == "(":
                depth -= 1
                if depth == 0:
                    return line[:i].strip(), line[i + 1:-1].strip()
    return line, ""


class Clipping(object):
    def __init__(self, title, author, kind, page, loc_start, loc_end, added, text):
        self.title = title
        self.author = author
        self.kind = kind
        self.page = page
        self.loc_start = loc_start
        self.loc_end = loc_end
        self.added = added
        self.text = text

    @property
    def id(self):
        return short_hash(self.title, self.kind, str(self.loc_start), self.text)

    def to_dict(self):
        return {
            "id": self.id, "title": self.title, "author": self.author, "kind": self.kind,
            "page": self.page, "loc_start": self.loc_start, "loc_end": self.loc_end,
            "added": self.added.isoformat() if self.added else None, "text": self.text,
        }


def parse(text):
    text = text.replace("\ufeff", "").replace("\r\n", "\n")
    out = []
    for block in text.split(SEPARATOR):
        lines = block.strip("\n").split("\n")
        if len(lines) < 2:
            continue
        title, author = split_title_author(lines[0])
        meta = lines[1]
        kind = "highlight"
        for rx, k in _KIND:
            if rx.search(meta):
                kind = k
                break
        page = _PAGE.search(meta)
        loc = _LOC.search(meta)
        body = nfc("\n".join(lines[2:]).strip())
        if kind != "bookmark" and not body:
            continue
        loc_start = int(loc.group(1)) if loc else None
        loc_end = int(loc.group(2)) if loc and loc.group(2) else loc_start
        out.append(Clipping(title, author, kind, page.group(1) if page else None,
                            loc_start, loc_end, _parse_date(meta), body))
    return out


def dedupe(clips):
    """Drop highlights that were later extended/shrunk (Kindle keeps both)."""
    clips = sorted(clips, key=lambda c: (c.title, c.loc_start or 0, c.added or datetime.datetime.min))
    keep = []
    for c in clips:
        replaced = False
        if c.kind == "highlight":
            for i in range(len(keep) - 1, max(-1, len(keep) - 6), -1):
                k = keep[i]
                if k.title != c.title or k.kind != "highlight":
                    continue
                overlap = (k.loc_start is not None and c.loc_start is not None
                           and k.loc_start <= (c.loc_end or c.loc_start)
                           and c.loc_start <= (k.loc_end or k.loc_start))
                if overlap and (k.text in c.text or c.text in k.text):
                    newer = (c.added or datetime.datetime.min) >= (k.added or datetime.datetime.min)
                    if newer:
                        keep[i] = c
                    replaced = True
                    break
        if not replaced and c.kind != "bookmark":
            keep.append(c)
    return keep


def load(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        return dedupe(parse(fh.read()))

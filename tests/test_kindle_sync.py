"""Self-contained tests with synthetic data (no device, no personal files)."""

import os
import shutil
import struct
import tempfile
import unittest

from kindle_sync import clippings, krds, sync
from kindle_sync.notes import Note


def _utf(s):
    b = s.encode("utf-8")
    return b"\x00" + struct.pack(">H", len(b)) + b


def make_krds(fields):
    out = krds.SIGNATURE + b"\x02" + struct.pack(">q", 1) + b"\x01" + struct.pack(">i", len(fields))
    for name, values in fields:
        out += b"\xfe" + _utf(name)
        for v in values:
            if isinstance(v, str):
                out += b"\x03" + _utf(v)
            elif isinstance(v, bool):
                out += b"\x00" + bytes([int(v)])
            elif isinstance(v, int) and v > 2 ** 31:
                out += b"\x02" + struct.pack(">q", v)
            else:
                out += b"\x07" + bytes([v])
        out += b"\xff"
    return out


CLIPS = """\ufeffA Test Book (Doe, Jane)
- Seu destaque na página 3 | posição 40-41 | Adicionado: terça-feira, 3 de setembro de 2024 19:40:09

first highlight
==========
A Test Book (Doe, Jane)
- Seu destaque na página 3 | posição 40-42 | Adicionado: terça-feira, 3 de setembro de 2024 19:41:00

first highlight extended
==========
Other Book (John Roe)
- Your Highlight on page 9 | Location 100-101 | Added on Tuesday, September 3, 2024 7:40:09 PM

english highlight
==========
"""


class KRDSTest(unittest.TestCase):
    def test_roundtrip(self):
        data = make_krds([("lpr", [2, "AAAA:1234", 1700000000000]), ("erl", ["BBBB:5000"]), ("sync_lpr", [True])])
        d = krds.parse(data)
        self.assertEqual(d["lpr"], [2, "AAAA:1234", 1700000000000])
        self.assertEqual(d["erl"], ["BBBB:5000"])
        self.assertEqual(d["sync_lpr"], [True])


class ClippingsTest(unittest.TestCase):
    def test_parse_and_dedupe(self):
        clips = clippings.dedupe(clippings.parse(CLIPS))
        self.assertEqual(len(clips), 2)
        a = [c for c in clips if c.title == "A Test Book"][0]
        self.assertEqual(a.text, "first highlight extended")
        self.assertEqual(a.author, "Doe, Jane")
        e = [c for c in clips if c.title == "Other Book"][0]
        self.assertEqual(e.added.hour, 19)
        self.assertEqual(e.page, "9")


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.kindle = os.path.join(self.tmp, "Kindle")
        docs = os.path.join(self.kindle, "documents", "Doe, Jane")
        sdr = os.path.join(docs, "A Test Book - Jane Doe.sdr")
        os.makedirs(sdr)
        with open(os.path.join(self.kindle, "documents", "My Clippings.txt"), "w", encoding="utf-8") as fh:
            fh.write(CLIPS)
        with open(os.path.join(sdr, "A Test Book - Jane Doe0000.yjf"), "wb") as fh:
            fh.write(make_krds([("lpr", [2, "AAAA:2500", 1725390000000])]))
        with open(os.path.join(sdr, "A Test Book - Jane Doe0000.yjr"), "wb") as fh:
            fh.write(make_krds([("erl", ["BBBB:5000"])]))
        with open(os.path.join(docs, "A Test Book - Jane Doe.kfx"), "wb") as fh:
            fh.write(b"\x00")
        self.books = os.path.join(self.tmp, "vault", "Books")
        os.makedirs(self.books)
        self.note = os.path.join(self.books, "A Test Book - Jane Doe.md")
        with open(self.note, "w", encoding="utf-8") as fh:
            fh.write("---\ntitle: A Test Book\nauthor:\n  - Jane Doe\nmine: keep\n---\n# A Test Book\n\nMy own text.\n")
        self.cfg = {
            "kindle_root": self.kindle, "books_dir": self.books,
            "state_file": os.path.join(self.tmp, "state.json"),
            "create_missing": True, "new_note_properties": {}, "lookup_pages": False,
            "fill_covers": False, "vault": os.path.join(self.tmp, "vault"),
        }

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_sync_is_additive_and_idempotent(self):
        r1 = sync.sync(self.cfg, log=lambda *a: None)
        self.assertEqual(len(r1["updated"]), 1)
        self.assertEqual(len(r1["created"]), 1)  # "Other Book" from clippings
        text = Note(self.note).text
        self.assertIn("mine: keep", text)
        self.assertIn("My own text.", text)
        self.assertIn("kindle-progress: 50", text)
        self.assertIn("## Reading Journey", text)
        self.assertIn(": 50%", text)
        self.assertIn("first highlight extended", text)
        r2 = sync.sync(self.cfg, log=lambda *a: None)
        self.assertEqual(r2["created"], [])
        self.assertEqual(r2["updated"], [])
        self.assertEqual(Note(self.note).text, text)


    def test_fill_pages_never_overwrites(self):
        other = os.path.join(self.books, "Has Pages.md")
        with open(other, "w", encoding="utf-8") as fh:
            fh.write("---\ntitle: Has Pages\npages: 123\n---\n")
        calls = []

        def finder(title, authors, isbn, key):
            calls.append(title)
            return {"pages": 321, "source": "stub", "match": title}

        state = {"version": 1}
        res = sync.fill_pages(self.cfg, state, finder=finder)
        self.assertEqual(calls, ["A Test Book"])
        self.assertIn("pages: 321", Note(self.note).text)
        self.assertIn("pages: 123", Note(other).text)
        self.assertEqual(len(res["filled"]), 1)
        sync.fill_pages(self.cfg, state, finder=finder)
        self.assertEqual(calls, ["A Test Book"])  # already has pages now


    def test_fill_covers_uses_device_thumbnail_and_keeps_existing(self):
        thumb = os.path.join(self.tmp, "thumb.jpg")
        with open(thumb, "wb") as fh:
            fh.write(b"jpg")
        other = os.path.join(self.books, "Has Cover.md")
        with open(other, "w", encoding="utf-8") as fh:
            fh.write("---\ntitle: Has Cover\ncover: https://example.com/c.jpg\n---\n")

        class B(object):
            cover_url = None
            thumbnail = thumb

        res = sync.fill_covers(dict(self.cfg, covers_dir="Att"), {"version": 1},
                               books_by_note={"A Test Book - Jane Doe.md": B()},
                               finder=lambda *a: None)
        self.assertEqual(len(res["filled"]), 1)
        self.assertIn('cover: "Att/A Test Book - Jane Doe.jpg"', Note(self.note).text)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "vault", "Att", "A Test Book - Jane Doe.jpg")))
        self.assertIn("cover: https://example.com/c.jpg", Note(other).text)


if __name__ == "__main__":
    unittest.main()

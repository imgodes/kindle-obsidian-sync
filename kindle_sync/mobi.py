"""Tiny MOBI / APNX helpers: text length, EXTH metadata, page map."""

import json
import struct


def _exth(data, rec0):
    out = {}
    try:
        if data[rec0 + 16:rec0 + 20] != b"MOBI":
            return out
        mlen = struct.unpack(">I", data[rec0 + 20:rec0 + 24])[0]
        exth = rec0 + 16 + mlen
        if data[exth:exth + 4] != b"EXTH":
            return out
        count = struct.unpack(">I", data[exth + 8:exth + 12])[0]
        off = exth + 12
        for _ in range(count):
            typ, length = struct.unpack(">II", data[off:off + 8])
            out.setdefault(typ, []).append(data[off + 8:off + length])
            off += length
    except (struct.error, IndexError):
        pass
    return out


def read_mobi(path):
    """Return dict(text_length, title, authors, asin) for a MOBI/AZW/AZW3 file.

    For combined MOBI6+KF8 files the KF8 section is what the device renders, so
    its text length is used.
    """
    with open(path, "rb") as fh:
        data = fh.read()
    if data[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
        return None
    nrec = struct.unpack(">H", data[76:78])[0]
    offsets = [struct.unpack(">I", data[78 + 8 * i:82 + 8 * i])[0] for i in range(nrec)]
    rec0 = offsets[0]
    exth = _exth(data, rec0)
    if 121 in exth:
        boundary = struct.unpack(">I", exth[121][0])[0]
        if 0 < boundary < nrec and boundary != 0xFFFFFFFF:
            kf8 = offsets[boundary]
            rec0 = kf8
            exth = _exth(data, rec0) or exth
    text_length = struct.unpack(">I", data[rec0 + 4:rec0 + 8])[0]

    def s(t):
        vals = exth.get(t)
        return vals[0].decode("utf-8", "replace").strip() if vals else None

    return {
        "text_length": text_length,
        "title": s(503),
        "authors": [v.decode("utf-8", "replace").strip() for v in exth.get(100, [])],
        "asin": s(113),
    }


def read_apnx(path):
    """Return list of page start offsets from an .apnx page map (or None)."""
    try:
        with open(path, "rb") as fh:
            a = fh.read()
        _ver, _x, off, _chl = struct.unpack(">HHII", a[:12])
        _y, phl, count, _bits = struct.unpack(">HHHH", a[off:off + 8])
        start = off + 8 + phl
        pages = struct.unpack(">%dI" % count, a[start:start + 4 * count])
        try:
            header = json.loads(a[off + 8:off + 8 + phl].decode("utf-8"))
        except ValueError:
            header = {}
        return {"pages": list(pages), "pageMap": header.get("pageMap")}
    except (OSError, struct.error):
        return None


def page_for_offset(pages, pos):
    """1-based page containing byte offset ``pos``."""
    lo, hi = 0, len(pages)
    while lo < hi:
        mid = (lo + hi) // 2
        if pages[mid] <= pos:
            lo = mid + 1
        else:
            hi = mid
    return max(lo, 1)

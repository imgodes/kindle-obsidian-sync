"""String normalization used to match books across sources."""

import hashlib
import re
import unicodedata

_NOISE = [
    r"\((?:portuguese|english|spanish) edition\)",
    r"\(edi[cç][aã]o (?:em )?portugu[eê]s\)",
]
# Extra regexes for trailing tags that download sources add to titles, e.g.
# "(Some Site)". Filled from the "title_noise" config option.
EXTRA_NOISE = []


def add_title_noise(patterns):
    for p in patterns or []:
        if p not in EXTRA_NOISE:
            EXTRA_NOISE.append(p)


def strip_noise(title):
    """Remove configured trailing tags from a display title."""
    t = title or ""
    for pat in EXTRA_NOISE:
        t = re.sub(r"\s*(?:%s)\s*$" % pat, "", t, flags=re.I)
    return t.strip()


_ID_SUFFIX = re.compile(
    r"[_ ](?:[A-Z0-9]{10}|[A-F0-9]{32}|[A-Z2-7]{32}|"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$"
)


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def split_id_suffix(name):
    """'Title_B00Z845LZW' -> ('Title', 'B00Z845LZW')."""
    name = nfc(name)
    m = _ID_SUFFIX.search(name)
    if m:
        return name[:m.start()], m.group(0)[1:]
    return name, None


def norm_title(s, drop_subtitle=False):
    """Aggressive normalization: lowercase, no accents, no punctuation/articles."""
    s = nfc(s).lower()
    s, _ = split_id_suffix(s)
    for pat in _NOISE + EXTRA_NOISE:
        s = re.sub(pat, " ", s, flags=re.I)
    s = s.replace("_", ":")
    if drop_subtitle:
        s = re.split(r"[:.;]| - | — ", s)[0]
    s = strip_accents(s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    words = [w for w in s.split() if w not in ("a", "o", "as", "os", "the", "uma", "um", "an")]
    return " ".join(words)


def norm_author(s):
    s = strip_accents(nfc(s).lower())
    if "," in s and ";" not in s:
        last, _, first = s.partition(",")
        s = first + " " + last
    return " ".join(sorted(re.sub(r"[^a-z ]+", " ", s).split()))


def short_hash(*parts):
    h = hashlib.sha1("\x1f".join(nfc(p) for p in parts).encode("utf-8")).hexdigest()
    return h[:8]


def norm_text(s):
    """For de-duplicating highlight text against note content."""
    s = strip_accents(nfc(s).lower())
    return re.sub(r"[^a-z0-9]+", "", s)

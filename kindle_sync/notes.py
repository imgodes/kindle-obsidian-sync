"""Minimal, format-preserving editing of Obsidian book notes.

We never re-serialize YAML: frontmatter keys are edited line by line so the
user's formatting, comments and unknown properties stay exactly as they were.
"""

import os
import re

from .textutil import nfc, norm_author, norm_title

FM_RE = re.compile(r"\A---\n(.*?\n)---\n?", re.S)
_KEY_RE = re.compile(r"^([A-Za-z0-9_\-]+):(.*)$")


class Note(object):
    def __init__(self, path):
        self.path = path
        with open(path, encoding="utf-8") as fh:
            self.text = fh.read().replace("\r\n", "\n")
        self.original = self.text

    # ---------------------------------------------------------------- frontmatter
    def _fm(self):
        m = FM_RE.match(self.text)
        return m

    def fm_get(self, key):
        m = self._fm()
        if not m:
            return None
        lines = m.group(1).split("\n")
        for i, line in enumerate(lines):
            km = _KEY_RE.match(line)
            if km and km.group(1) == key:
                val = km.group(2).strip()
                if val in ("", "[]"):
                    items = []
                    for nxt in lines[i + 1:]:
                        if re.match(r"^\s+-\s*", nxt):
                            items.append(_unquote(re.sub(r"^\s+-\s*", "", nxt)))
                        elif nxt.strip() == "":
                            continue
                        else:
                            break
                    return items if items or val == "[]" else None
                if val.startswith("[") and val.endswith("]"):
                    return [_unquote(v) for v in val[1:-1].split(",") if v.strip()]
                return _unquote(val)
        return None

    def fm_set(self, key, value):
        """Set a scalar frontmatter key, adding it if missing. Returns True if changed."""
        rendered = "%s: %s" % (key, _yaml_scalar(value))
        m = self._fm()
        if not m:
            self.text = "---\n%s\n---\n%s" % (rendered, self.text)
            return True
        lines = m.group(1).rstrip("\n").split("\n")
        for i, line in enumerate(lines):
            km = _KEY_RE.match(line)
            if km and km.group(1) == key:
                if line == rendered:
                    return False
                # drop list items that belonged to the old value
                j = i + 1
                while j < len(lines) and re.match(r"^\s+-\s*", lines[j]):
                    j += 1
                lines[i:j] = [rendered]
                break
        else:
            lines.append(rendered)
        new_fm = "---\n" + "\n".join(lines) + "\n---\n"
        self.text = new_fm + self.text[m.end():]
        return True

    # ---------------------------------------------------------------- sections
    def append_to_section(self, heading, block, level=2):
        """Append ``block`` at the end of section ``heading`` (created at the end if absent)."""
        lines = self.text.split("\n")
        hre = re.compile(r"^(#{1,6})\s+%s\s*$" % re.escape(heading))
        start = None
        for i, line in enumerate(lines):
            m = hre.match(line)
            if m:
                start, level = i, len(m.group(1))
                break
        if start is None:
            body = self.text.rstrip("\n")
            self.text = body + "\n\n" + "#" * level + " " + heading + "\n" + block.rstrip("\n") + "\n"
            return
        end = len(lines)
        for j in range(start + 1, len(lines)):
            m = re.match(r"^(#{1,6})\s", lines[j])
            if m and len(m.group(1)) <= level:
                end = j
                break
        # trim trailing blank lines inside the section
        k = end
        while k - 1 > start and lines[k - 1].strip() == "":
            k -= 1
        insert = block.rstrip("\n").split("\n")
        tail = [""] if end < len(lines) else []
        lines[k:end] = insert + tail
        self.text = "\n".join(lines)
        if not self.text.endswith("\n"):
            self.text += "\n"

    def section_text(self, heading):
        m = re.search(r"^(#{1,6})\s+%s\s*$" % re.escape(heading), self.text, re.M)
        if not m:
            return ""
        level = len(m.group(1))
        rest = self.text[m.end():]
        nm = re.search(r"^#{1,%d}\s" % level, rest, re.M)
        return rest[:nm.start()] if nm else rest

    @property
    def changed(self):
        return self.text != self.original

    def save(self):
        if self.changed:
            tmp = self.path + ".kindle-sync.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(self.text)
            os.replace(tmp, self.path)

    # ---------------------------------------------------------------- matching
    def match_keys(self):
        keys = set()
        for k in ("title", "kindle-title"):
            v = self.fm_get(k)
            if isinstance(v, str) and v:
                keys.add(norm_title(v, drop_subtitle=True))
                keys.add(norm_title(v))
        stem = os.path.splitext(os.path.basename(self.path))[0]
        stem = re.sub(r"\s*\(\d{4}\)$", "", stem)
        stem = re.sub(r"\s*\([^()]*\)$", "", stem)
        if " - " in stem:
            stem = stem.rsplit(" - ", 1)[0]
        keys.add(norm_title(stem, drop_subtitle=True))
        keys.discard("")
        return keys

    def authors(self):
        out = []
        for k in ("author", "kindle-author"):
            v = self.fm_get(k)
            if isinstance(v, str):
                out.extend(re.split(r",\s*| and | e ", v))
            elif isinstance(v, list):
                out.extend(v)
        return [a for a in out if a]


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    return v


def _yaml_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = nfc(str(value))
    if s == "" or re.search(r"[:#\[\]{}&*!|>'\"%@`]|^[-?]|^\s|\s$", s) or s.lower() in ("yes", "no", "null", "true", "false"):
        return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')
    return s


def authors_overlap(a_list, b_list):
    """True if any surname token is shared (or either side is unknown)."""
    if not a_list or not b_list:
        return True
    ta = set(" ".join(norm_author(a) for a in a_list).split())
    tb = set(" ".join(norm_author(b) for b in b_list).split())
    ta = {t for t in ta if len(t) > 2}
    tb = {t for t in tb if len(t) > 2}
    return bool(ta & tb) if ta and tb else True


def load_notes(folder):
    notes = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".md") and not name.startswith("."):
            notes.append(Note(os.path.join(folder, name)))
    return notes


def safe_filename(s):
    s = nfc(s)
    s = re.sub(r'[\\/:*?"<>|#^\[\]]', " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" .")
    return s[:150]

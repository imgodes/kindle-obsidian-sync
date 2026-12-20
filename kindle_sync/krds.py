"""Minimal reader for Kindle KRDS sidecar files (.mbs, .mbp1, .yjr, .yjf, .pds).

These files live in the ``*.sdr`` folder next to each book on the device and
hold reading state: last page read (``lpr``), furthest page read (``fpr``),
annotations, timers, etc. The format is a typed, big-endian serialization:

    signature  8 bytes  00 00 00 00 00 1A B1 26
    long       version
    int        number of top-level fields
    fields...  FE <name> <values...> FF

Values are prefixed by a one-byte type code. We decode them generically into
``(name, [values])`` pairs and leave interpretation to the caller.
"""

import struct

SIGNATURE = b"\x00\x00\x00\x00\x00\x1a\xb1\x26"

T_BOOL = 0x00
T_INT = 0x01
T_LONG = 0x02
T_UTF = 0x03
T_DOUBLE = 0x04
T_SHORT = 0x05
T_FLOAT = 0x06
T_BYTE = 0x07
T_CHAR = 0x09
T_BEGIN = 0xFE
T_END = 0xFF


class KRDSError(Exception):
    pass


class Field(object):
    __slots__ = ("name", "values")

    def __init__(self, name, values):
        self.name = name
        self.values = values

    def __repr__(self):
        return "Field(%r, %r)" % (self.name, self.values)


class _Reader(object):
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, n):
        if self.pos + n > len(self.data):
            raise KRDSError("unexpected end of data")
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def peek(self):
        if self.pos >= len(self.data):
            return None
        return self.data[self.pos]

    def utf(self):
        empty = self.take(1)[0]
        if empty:
            return ""
        (length,) = struct.unpack(">H", self.take(2))
        return self.take(length).decode("utf-8", "replace")

    def value(self):
        t = self.take(1)[0]
        if t == T_BOOL:
            return bool(self.take(1)[0])
        if t == T_INT:
            return struct.unpack(">i", self.take(4))[0]
        if t == T_LONG:
            return struct.unpack(">q", self.take(8))[0]
        if t == T_UTF:
            return self.utf()
        if t == T_DOUBLE:
            return struct.unpack(">d", self.take(8))[0]
        if t == T_SHORT:
            return struct.unpack(">h", self.take(2))[0]
        if t == T_FLOAT:
            return struct.unpack(">f", self.take(4))[0]
        if t == T_BYTE:
            return self.take(1)[0]
        if t == T_CHAR:
            return self.take(2).decode("utf-16-be", "replace")
        if t == T_BEGIN:
            name = self.utf()
            values = []
            while self.peek() != T_END:
                if self.peek() is None:
                    raise KRDSError("unterminated field %r" % name)
                values.append(self.value())
            self.take(1)
            return Field(name, values)
        raise KRDSError("unknown type 0x%02x at offset %d" % (t, self.pos - 1))


def parse(data):
    """Parse KRDS bytes into a dict of top-level field name -> list of values."""
    if not data.startswith(SIGNATURE):
        raise KRDSError("not a KRDS file")
    r = _Reader(data)
    r.take(len(SIGNATURE))
    r.value()  # version
    count = r.value()
    out = {}
    for _ in range(count):
        if r.peek() is None:
            break
        f = r.value()
        if isinstance(f, Field):
            out[f.name] = f.values
    return out


def parse_file(path):
    with open(path, "rb") as fh:
        return parse(fh.read())

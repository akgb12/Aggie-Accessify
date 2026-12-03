import codecs
import re
from dataclasses import dataclass

# A text file's bytes as text. Notes are saved as UTF-8 by most editors, as UTF-16 by Notepad's
# "Unicode" option, and as Windows-1252 by older Windows tools; UTF-8 read as Windows-1252 and
# saved again ("donâ€™t") is put back. Line endings become "\n".

# Bytes that never appear in text, apart from tab, line feed, form feed and carriage return.
# Text saved from a PDF has a few where a symbol had no character; a file with more than this
# share of them, or any NUL, is not text.
CONTROL = set(range(0, 32)) - {9, 10, 12, 13}
CONTROL_SHARE = 0.01
STRAY_ALLOWED = 8
STRAY = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
# What UTF-8 punctuation looks like once read as Windows-1252
MOJIBAKE = ("â€", "Ã©", "Ã¨", "Ã¶", "Ã¼", "Ã±", "Â ")


@dataclass(frozen=True)
class Decoded:
    text: str
    encoding: str
    repaired: bool


def decode_text(data: bytes) -> Decoded | None:
    # None when the bytes are not text
    text = None
    encoding = ""
    for bom, name in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            try:
                text, encoding = data.decode(name), name
            except UnicodeDecodeError:
                return None
            break
    if text is None:
        head = data[:65536]
        stray = sum(byte in CONTROL for byte in head)
        if 0 in head or stray > max(STRAY_ALLOWED, CONTROL_SHARE * len(head)):
            return None
        try:
            text, encoding = data.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            try:
                text, encoding = data.decode("cp1252"), "cp1252"
            except UnicodeDecodeError:
                text, encoding = data.decode("latin-1"), "latin-1"
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    # A stray control character marks a symbol that had no character; it says nothing
    text = STRAY.sub("", text)
    repaired = False
    if any(mark in text for mark in MOJIBAKE):
        try:
            fixed = text.encode("cp1252").decode("utf-8")
        except UnicodeError:
            fixed = None
        if fixed is not None and fixed != text:
            text, repaired = fixed, True
    return Decoded(text=text, encoding=encoding, repaired=repaired)

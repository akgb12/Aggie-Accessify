import json
import re
from functools import cache
from pathlib import Path

import pikepdf
from pikepdf import Dictionary, Name

# A font that stores no map from its character codes to text leaves a screen reader guessing
# what each glyph says (PDF/UA 7.21.7). TeX's fonts are the usual case: their glyphs have
# names but no map. A map is built from those names and added to the font. It changes what a
# reader extracts, never what is drawn.
#
# Glyph names are read with pdfTeX's own table (glyphtounicode.tex: the Adobe Glyph List and
# the TeX glyph lists of lcdf-typetools), with a few TeX maths pieces it leaves out.

SIMPLE_FONTS = {"/Type1", "/MMType1", "/TrueType", "/Type3"}
# Sizes of TeX's growing delimiters and big operators, read as the plain glyph
SIZE_SUFFIX = re.compile(r"^(.+?)(?:display|text|Bigg|bigg|Big|big)$")
UNI_NAME = re.compile(r"^uni((?:[0-9A-F]{4})+)$")
U_NAME = re.compile(r"^u([0-9A-F]{4,6})$")
BUILT_IN_CODE = re.compile(rb"dup\s+(\d+)\s*/([^\s/\[\]{}()<>]+)\s+put")
MAX_BFCHAR = 100
DINGBAT_NAME = re.compile(r"^a\d+$")

# Adobe's StandardEncoding, from code 32: the glyph names a font without its own encoding uses
STANDARD = dict(
    zip(
        list(range(32, 127)) + list(range(161, 176)) + list(range(177, 181)),
        (
            "space exclam quotedbl numbersign dollar percent ampersand quoteright parenleft "
            "parenright asterisk plus comma hyphen period slash zero one two three four five six "
            "seven eight nine colon semicolon less equal greater question at A B C D E F G H I J "
            "K L M N O P Q R S T U V W X Y Z bracketleft backslash bracketright asciicircum "
            "underscore quoteleft a b c d e f g h i j k l m n o p q r s t u v w x y z braceleft "
            "bar braceright asciitilde exclamdown cent sterling fraction yen florin section "
            "currency quotesingle quotedblleft guillemotleft guilsinglleft guilsinglright fi fl "
            "endash dagger daggerdbl periodcentered"
        ).split(),
        strict=True,
    )
)
STANDARD.update(
    {
        182: "paragraph", 183: "bullet", 184: "quotesinglbase", 185: "quotedblbase",
        186: "quotedblright", 187: "guillemotright", 188: "ellipsis", 189: "perthousand",
        191: "questiondown", 193: "grave", 194: "acute", 195: "circumflex", 196: "tilde",
        197: "macron", 198: "breve", 199: "dotaccent", 200: "dieresis", 202: "ring",
        203: "cedilla", 205: "hungarumlaut", 206: "ogonek", 207: "caron", 208: "emdash",
        225: "AE", 227: "ordfeminine", 232: "Lslash", 233: "Oslash", 234: "OE",
        235: "ordmasculine", 241: "ae", 245: "dotlessi", 248: "lslash", 249: "oslash",
        250: "oe", 251: "germandbls",
    }
)  # fmt: skip
# Encodings whose codes readers already turn into text
CODECS = {"/WinAnsiEncoding": "cp1252", "/MacRomanEncoding": "mac_roman"}


@cache
def _glyphs() -> dict[str, str]:
    path = Path(__file__).parent / "glyph_unicode.json"
    return json.loads(path.read_text(encoding="utf-8"))


def glyph_text(name: str) -> str | None:
    # The text a glyph name stands for, or None when the name says nothing
    glyphs = _glyphs()
    if name in glyphs:
        return glyphs[name]
    found = UNI_NAME.match(name)
    if found:
        return bytes.fromhex(found.group(1)).decode("utf-16-be", errors="ignore") or None
    found = U_NAME.match(name)
    if found:
        point = int(found.group(1), 16)
        return chr(point) if point <= 0x10FFFF else None
    if "." in name.strip("."):
        return glyph_text(name.split(".", 1)[0])
    found = SIZE_SUFFIX.match(name)
    if found and found.group(1) in glyphs:
        return glyphs[found.group(1)]
    return None


def add_unicode_maps(pdf: pikepdf.Pdf) -> list[str]:
    # Give every simple font a map of each code its glyph names can be read for. A map the font
    # already has is kept as it is and only completed, as TeX's often leave out the large
    # delimiters and operators. Returns the names of the fonts whose map grew.
    mapped: list[str] = []
    for item in pdf.objects:
        if not isinstance(item, Dictionary) or item.get("/Type") != Name.Font:
            continue
        if str(item.get("/Subtype", "")) not in SIMPLE_FONTS:
            continue
        existing = _existing_map(item.get("/ToUnicode"))
        if existing is None:
            continue
        texts = {**_code_texts(item), **existing}
        if len(texts) == len(existing):
            continue
        item.ToUnicode = pdf.make_stream(_cmap(texts))
        mapped.append(str(item.get("/BaseFont", "/Type3"))[1:])
    return mapped


def _existing_map(stream: object) -> dict[int, str] | None:
    # The codes a font's map already covers; None when it is a named map, or one too unusual
    # to read and so left alone
    if stream is None:
        return {}
    if not isinstance(stream, pikepdf.Stream):
        return None
    try:
        text = stream.read_bytes().decode("latin-1")
    except pikepdf.PdfError:
        return None
    if re.search(r"begincodespacerange\s*<[0-9A-Fa-f]{4,}>", text):
        return None
    found: dict[int, str] = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for code, target in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", block):
            found[int(code, 16)] = _utf16(target)
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for low, high, rest in re.findall(
            r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(\[[^\]]*\]|<[0-9A-Fa-f]*>)", block
        ):
            start, end = int(low, 16), int(high, 16)
            if rest.startswith("["):
                targets = re.findall(r"<([0-9A-Fa-f]*)>", rest)
                for offset, target in enumerate(targets[: end - start + 1]):
                    found[start + offset] = _utf16(target)
                continue
            base = bytes.fromhex(rest[1:-1])
            for offset in range(end - start + 1):
                value = base[:-1] + bytes([(base[-1] + offset) % 256]) if base else b""
                found[start + offset] = value.decode("utf-16-be", errors="replace")
    return found


def _utf16(target: str) -> str:
    return bytes.fromhex(target if len(target) % 2 == 0 else "0" + target).decode(
        "utf-16-be", errors="replace"
    )


def _code_texts(font: Dictionary) -> dict[int, str]:
    names = _code_names(font)
    first = int(font.get("/FirstChar", 0))
    last = int(font.get("/LastChar", 255))
    # The Adobe list gives ZapfDingbats' names ("a1"), which other fonts use as bare labels
    dingbats = "Dingbats" in str(font.get("/BaseFont", ""))
    texts: dict[int, str] = {}
    for code in range(first, last + 1):
        name = names.get(code)
        if name and not dingbats and DINGBAT_NAME.match(name):
            continue
        text = glyph_text(name) if name else None
        if text is None and name is None:
            text = _codec_text(font, code)
        if text:
            texts[code] = text
    return texts


def _code_names(font: Dictionary) -> dict[int, str]:
    # The glyph name of each code: the font's base encoding, then its differences
    encoding = font.get("/Encoding")
    base = encoding if isinstance(encoding, Name) else None
    if isinstance(encoding, Dictionary):
        base = encoding.get("/BaseEncoding")
    names: dict[int, str] = {}
    if base is None:
        names = _built_in(font)
    elif str(base) == "/StandardEncoding":
        names = dict(STANDARD)
    if isinstance(encoding, Dictionary) and isinstance(encoding.get("/Differences"), pikepdf.Array):
        code = 0
        for entry in encoding.Differences:
            if isinstance(entry, Name):
                names[code] = str(entry)[1:]
                code += 1
            else:
                code = int(entry)
    return names


def _built_in(font: Dictionary) -> dict[int, str]:
    # A Type 1 font program's own encoding, from its clear-text part
    if font.get("/Subtype") == Name.Type3:
        return {}
    descriptor = font.get("/FontDescriptor")
    program = descriptor.get("/FontFile") if isinstance(descriptor, Dictionary) else None
    if not isinstance(program, pikepdf.Stream):
        # A text font that is not embedded and has no encoding of its own uses StandardEncoding;
        # a symbol font's own encoding is not known here
        symbolic = isinstance(descriptor, Dictionary) and int(descriptor.get("/Flags", 0)) & 4
        named = str(font.get("/BaseFont", "")).lstrip("/").split("+")[-1]
        if symbolic or named in {"Symbol", "ZapfDingbats"} or descriptor is not None:
            return {}
        return dict(STANDARD)
    try:
        data = program.read_bytes()
    except pikepdf.PdfError:
        return {}
    clear = data[: int(program.get("/Length1", len(data)))]
    if b"/Encoding StandardEncoding" in clear:
        return dict(STANDARD)
    return {
        int(code): name.decode("latin-1")
        for code, name in BUILT_IN_CODE.findall(clear)
        if int(code) < 256 and name != b".notdef"
    }


def _codec_text(font: Dictionary, code: int) -> str | None:
    encoding = font.get("/Encoding")
    if isinstance(encoding, Dictionary):
        encoding = encoding.get("/BaseEncoding")
    codec = CODECS.get(str(encoding)) if encoding is not None else None
    if codec is None or code < 32:
        return None
    text = bytes([code]).decode(codec, errors="ignore")
    return text if text.isprintable() else None


def _cmap(texts: dict[int, str]) -> bytes:
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<00> <FF>",
        "endcodespacerange",
    ]
    codes = sorted(texts)
    for start in range(0, len(codes), MAX_BFCHAR):
        chunk = codes[start : start + MAX_BFCHAR]
        lines.append(f"{len(chunk)} beginbfchar")
        lines.extend(f"<{code:02X}> <{_hex(texts[code])}>" for code in chunk)
        lines.append("endbfchar")
    lines += [
        "endcmap",
        "CMapName currentdict /CMap defineresource pop",
        "end",
        "end",
    ]
    return "\n".join(lines).encode("ascii")


def _hex(text: str) -> str:
    return text.encode("utf-16-be", errors="surrogatepass").hex().upper()

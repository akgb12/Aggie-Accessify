from lxml import html as lxml_html

# The checks accessibility checkers such as Ally and axe make on a web page, on the page a
# run makes: each is True when the page passes it. A check with nothing to check, such as table
# headers on a page without tables, is left out.


def check_html(page: str) -> dict[str, bool]:
    root = lxml_html.document_fromstring(page)
    checks: dict[str, bool] = {
        "language": bool((root.get("lang") or "").strip()),
        "title": bool(" ".join(root.findtext(".//title") or "").strip()),
        "main_landmark": len(root.findall(".//main")) == 1,
        "one_top_heading": len(root.findall(".//h1")) >= 1,
        "heading_order": _heading_order(root),
    }
    images = root.findall(".//img")
    if images:
        checks["image_alt"] = all(image.get("alt") is not None for image in images)
    links = root.xpath(".//a[@href]")
    if links:
        checks["link_names"] = all(_named(link) for link in links)
    tables = root.findall(".//table")
    if tables:
        checks["table_headers"] = all(table.findall(".//th") for table in tables)
        checks["header_scope"] = all(cell.get("scope") for cell in root.findall(".//th"))
    frames = root.findall(".//iframe")
    if frames:
        checks["frame_titles"] = all((frame.get("title") or "").strip() for frame in frames)
    maths = root.xpath(".//*[local-name()='math']")
    if maths:
        checks["maths_text"] = all(m.get("alttext") or m.get("aria-label") for m in maths)
    return checks


def _heading_order(root) -> bool:
    previous = 0
    for heading in root.xpath(".//h1|.//h2|.//h3|.//h4|.//h5|.//h6"):
        level = int(heading.tag[1])
        if previous and level > previous + 1:
            return False
        if not previous and level > 2:
            return False
        previous = level
    return True


def _named(link) -> bool:
    if (link.get("aria-label") or "").strip():
        return True
    if " ".join(link.text_content().split()):
        return True
    return any((image.get("alt") or "").strip() for image in link.findall(".//img"))

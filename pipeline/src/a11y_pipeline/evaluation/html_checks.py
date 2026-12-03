import re

from lxml import html as lxml_html

# The checks accessibility checkers such as Ally and axe make on a web page, on the page a
# run makes: each is True when the page passes it. A check with nothing to check, such as table
# headers on a page without tables, is left out. A heading is an <h1> to <h6>, or anything with
# role="heading", at the level aria-level gives it when it gives one.

HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Form fields a person types into or chooses with, which need a label
LABELLED_INPUTS = {
    "text", "email", "password", "search", "tel", "url", "number", "date", "datetime-local",
    "month", "week", "time", "color", "file", "range", "checkbox", "radio", "",
}  # fmt: skip


# An XHTML page may start by naming its encoding, which text already decoded no longer has
XML_DECLARATION = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)


def parse_page(page: str):
    # The page as a browser builds it
    text = XML_DECLARATION.sub("", page, count=1)
    return lxml_html.document_fromstring(text if text.strip() else "<html></html>")


def check_html(page: str) -> dict[str, bool]:
    root = parse_page(page)
    checks: dict[str, bool] = {
        "language": bool((root.get("lang") or "").strip()),
        "title": bool(" ".join(root.findtext(".//title") or "").strip()),
        "main_landmark": len(root.xpath(".//main|.//*[@role='main']")) == 1,
        "one_top_heading": 1 in [level for _, level in _headings(root)],
        "heading_order": _heading_order(root),
    }
    images = root.findall(".//img")
    if images:
        checks["image_alt"] = all(_image_named(image) for image in images)
    links = root.xpath(".//a[@href]")
    if links:
        checks["link_names"] = all(_named(link) for link in links)
    tables = [
        table
        for table in root.findall(".//table")
        if table.get("role") not in {"presentation", "none"}
    ]
    if tables:
        checks["table_headers"] = all(table.findall(".//th") for table in tables)
        headers = [cell for table in tables for cell in table.findall(".//th")]
        if headers:
            checks["header_scope"] = all(cell.get("scope") or cell.get("id") for cell in headers)
    frames = root.findall(".//iframe")
    if frames:
        checks["frame_titles"] = all((frame.get("title") or "").strip() for frame in frames)
    maths = root.xpath(".//*[local-name()='math']")
    if maths:
        checks["maths_text"] = all(m.get("alttext") or m.get("aria-label") for m in maths)
    fields = [
        field
        for field in root.xpath(".//input|.//select|.//textarea")
        if field.tag != "input" or (field.get("type") or "").lower() in LABELLED_INPUTS
    ]
    if fields:
        checks["form_labels"] = all(_labelled(field, root) for field in fields)
    buttons = root.findall(".//button")
    if buttons:
        checks["button_names"] = all(_named(button) for button in buttons)
    viewport = root.xpath(".//meta[@name='viewport']")
    if viewport:
        content = (viewport[0].get("content") or "").replace(" ", "").lower()
        checks["zoom_allowed"] = (
            "user-scalable=no" not in content and "maximum-scale" not in content
        )
    return checks


def _headings(root) -> list[tuple[object, int]]:
    found = []
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if element.tag not in HEADING_TAGS and element.get("role") != "heading":
            continue
        written = (element.get("aria-level") or "").strip()
        if written.isdigit() and 1 <= int(written) <= 6:
            level = int(written)
        elif element.tag in HEADING_TAGS:
            level = int(element.tag[1])
        else:
            level = 2
        found.append((element, level))
    return found


def _image_named(image) -> bool:
    if image.get("alt") is not None:
        return True
    if (image.get("role") or "") in {"presentation", "none"}:
        return True
    return bool((image.get("aria-label") or image.get("aria-labelledby") or "").strip())


def _labelled(field, root) -> bool:
    if any(
        (field.get(name) or "").strip()
        for name in ("aria-label", "aria-labelledby", "title", "placeholder")
    ):
        return True
    if any(ancestor.tag == "label" for ancestor in field.iterancestors()):
        return True
    field_id = (field.get("id") or "").strip()
    return bool(field_id) and bool(root.xpath(".//label[@for=$id]", id=field_id))


def _heading_order(root) -> bool:
    previous = 0
    for _, level in _headings(root):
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

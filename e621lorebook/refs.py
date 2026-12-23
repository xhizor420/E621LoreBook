"""Turn whatever the user pastes into wiki references."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

HOSTS = {"e621.net", "www.e621.net", "e926.net", "www.e926.net"}
MAX_TITLE = 100  # WikiPage validates title length at 100


@dataclass(frozen=True)
class Ref:
    kind: str  # "id" or "title"
    value: str


class BadRef(ValueError):
    pass


def normalize_title(title: str) -> str:
    """The same normalization e621 applies: lowercase, spaces to underscores."""
    return re.sub(r"\s+", "_", title.strip().lower())


def _title(raw: str) -> Ref:
    title = normalize_title(raw)
    if not title:
        raise BadRef("empty title")
    if "*" in title:
        raise BadRef("wildcards only work in Find")
    if len(title) > MAX_TITLE:
        raise BadRef("too long to be a wiki title")
    return Ref("title", title)


def parse_ref(raw: str) -> Ref:
    text = raw.strip()
    link = re.fullmatch(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]", text)
    if link:
        return _title(link.group(1))
    if re.match(r"(?:www\.)?e(?:621|926)\.net(?:/|$)", text, re.I):
        text = "https://" + text
    if "://" not in text:
        return Ref("id", text) if text.isascii() and text.isdigit() else _title(text)

    url = urlsplit(text)
    if (url.hostname or "").lower() not in HOSTS:
        raise BadRef("not an e621 link")
    query = parse_qs(url.query)
    parts = [unquote(p) for p in url.path.split("/") if p]

    if parts and parts[0] in ("wiki_pages", "wpages"):
        for name in ("title", "search[title]"):
            if query.get(name):
                return _title(query[name][0])
        if len(parts) > 1 and parts[1] not in ("show_or_new", "search", "new"):
            page = re.sub(r"\.(json|html)$", "", parts[1])
            return Ref("id", page) if page.isascii() and page.isdigit() else _title(page)
    if parts == ["posts"] and query.get("tags"):
        tags = query["tags"][0].split()
        if len(tags) == 1 and tags[0][0] not in "-~" and ":" not in tags[0]:
            return _title(tags[0])
    raise BadRef("not a wiki page link")


def parse_refs(text: str) -> list[dict]:
    """One result per item, in order. Items are lines; plain names may also be comma separated."""
    results, seen = [], set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # e621 tag names cannot contain commas, but links can.
        for item in [line] if "://" in line else line.split(","):
            item = item.strip()
            if not item:
                continue
            row = {"raw": item, "ok": False, "duplicate": False, "error": "", "kind": "", "value": ""}
            try:
                ref = parse_ref(item)
            except (BadRef, ValueError) as e:
                row["error"] = str(e)
            else:
                row.update(ok=True, kind=ref.kind, value=ref.value, duplicate=ref in seen)
                seen.add(ref)
            results.append(row)
    return results

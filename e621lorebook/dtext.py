"""Convert DText (e621's wiki markup) to plain readable text.

The rules follow e621's own parser, https://github.com/e621ng/dtext. This is lossy on purpose:
it keeps the words and the structure and drops colours, thumbnails and link targets.
Double braces never survive, because SillyTavern would run them as macros.
"""

import re
from dataclasses import dataclass, field

INCLUDE = re.compile(r"^[ \t]*\[include=([^\]\n]*)\][ \t]*$", re.I | re.M)
_WIKI_LINK = re.compile(r"\[\[([^\[\]|]*)(?:\|([^\[\]|]*))?\]\]")
_SEARCH = re.compile(r"\{\{([^{}|]*)(?:\|([^{}|]*))?\}\}")
_URL = r"(?:https?://|[/#])"
_BLOCK_TAGS = re.compile(
    r"\[/?(?:b|i|u|s|sup|sub|color(?:=[^\]\n]*)?|spoilers?|quote(?:=[^\]\n]*)?|/?section|thead|tbody|table)\]",
    re.I,
)


@dataclass
class Text:
    text: str
    links: list[str] = field(default_factory=list)


def includes(body: str) -> list[str]:
    """Titles of the pages this body embeds with [include=title]."""
    return [m.strip().lower().replace(" ", "_") for m in INCLUDE.findall(body) if m.strip()]


def to_text(body: str) -> Text:
    links: list[str] = []
    protected: list[str] = []

    def protect(match):
        protected.append(match.group(1))
        return f"\x00{len(protected) - 1}\x00"

    def wiki_link(match):
        target = match.group(1).split("#")[0].strip()
        if target:
            title = re.sub(r"\s+", "_", target.lower())
            if title not in links:
                links.append(title)
        return (match.group(2) or target.replace("_", " ") or match.group(1).lstrip("#")).strip()

    def bullet(match):
        return "  " * (len(match.group(1)) - 1) + "- "

    text = body.replace("\ufeff", "").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\[code\]\n?(.*?)\n?\[/code\]", protect, text, flags=re.I | re.S)
    text = re.sub(r"(?<!\\)`([^`\n]+)`", protect, text)

    text = INCLUDE.sub("", text)
    text = _WIKI_LINK.sub(wiki_link, text)
    text = _SEARCH.sub(lambda m: (m.group(2) or m.group(1).replace("_", " ")).strip(), text)
    text = re.sub(rf'"([^"\n]+)":\[{_URL}[^\]\s]*\]', r"\1", text)
    text = re.sub(rf'"([^"\n]+)":{_URL}[^\s<>]*?(?=[.,;:!?)\]]*(?:\s|$))', r"\1", text)
    text = re.sub(r"<?https?://[^\s<>\])]+>?", "", text)
    text = re.sub(r"\[#[\w-]+\]", "", text)
    text = re.sub(r"\bthumb #\d+", "", text, flags=re.I)

    text = re.sub(r"\[section(?:,expanded)?=([^\]\n]+)\]", r"\n\n#### \1\n", text, flags=re.I)
    text = re.sub(r"\[section(?:,expanded)?\]", "\n", text, flags=re.I)
    text = re.sub(r"^[ \t]*h([1-6])\.[ \t]*(.+)$", lambda m: f"\n{'#' * int(m[1])} {m[2]}\n", text, flags=re.I | re.M)
    text = re.sub(r"^(\*+)[ \t]+", bullet, text, flags=re.M)

    text = re.sub(r"\[/t[dh]\]\s*\[t[dh]\]", " | ", text, flags=re.I)
    text = re.sub(r"\s*\[tr\]\s*", "\n", text, flags=re.I)
    text = re.sub(r"\s*\[/tr\]", "", text, flags=re.I)
    text = re.sub(r"\[/?t[dh]\]", "", text, flags=re.I)
    text = _BLOCK_TAGS.sub("", text)
    text = text.replace("\\`", "`")

    text = re.sub("\x00(\\d+)\x00", lambda m: protected[int(m.group(1))], text)
    text = re.sub(r"\{\{+", "{", text)
    text = re.sub(r"\}\}+", "}", text)

    # Emphasis tags inside a heading or bullet can leave stray spacing; blank bullets come from thumbnails.
    lines = [re.sub(r"(?<=\S)[ \t]{2,}", " ", line).rstrip() for line in text.split("\n")]
    lines = [line for line in lines if not re.fullmatch(r"\s*[-|]+(?:\s*\|)*", line)]
    return Text(_drop_empty_headings(re.sub(r"\n{3,}", "\n\n", "\n".join(lines))).strip(), links)


def _drop_empty_headings(text: str) -> str:
    """Remove headings with nothing under them, e.g. "Examples" once its thumbnails are gone."""
    out: list[str] = []
    level_below = 7  # 7 means the end of the page
    nothing_below = True
    for line in reversed(text.split("\n")):
        heading = re.match(r"(#{1,6}) ", line)
        if heading:
            level = len(heading.group(1))
            if nothing_below and (level_below == 7 or level_below <= level):
                continue
            level_below, nothing_below = level, True
        elif line.strip():
            nothing_below = False
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(reversed(out)))

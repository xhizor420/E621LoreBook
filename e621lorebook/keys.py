"""Trigger keys. The page's own names come first; the AI can add to them but never remove them."""

import re

FUNCTION_WORDS = set("""
a about above after again all also am an and any are as at be been before being below between both but by can did do
does doing down each every few for from further get got had has have having he her here hers him his how i if in into
is it its itself just like made make me more most my new no nor not now of off on once one only or other our out over
own same she should so some such than that the their them then there these they this those through to too two under
until up use used very was we were what when where which while who whom why will with would you your
""".split())
# Fine as a page's own name, but as an AI suggestion these fire on nearly every message.
TOO_BROAD = set("""
animal animals anthro art artist artwork body character characters color colour creature creatures e621 fandom female
females fur furry group human humans image images individual kind male males name people person post posts species tag
tags thing things type types various wiki
""".split())
IRREGULAR = {"wolf": "wolves", "mouse": "mice", "goose": "geese", "foot": "feet", "tooth": "teeth", "man": "men",
             "woman": "women", "child": "children", "calf": "calves", "hoof": "hooves", "elf": "elves",
             "dwarf": "dwarves", "leaf": "leaves", "wife": "wives", "ox": "oxen", "octopus": "octopuses"}
UNCOUNTABLE = {"sheep", "deer", "fish", "moose", "species", "clothing", "fur"}
PLURAL_CATEGORIES = {"general", "species"}


def spaced(name):
    # A comma separates keys in SillyTavern's editor, and /text/ would be read as a regular expression.
    return re.sub(r"\s+", " ", name.replace("_", " ").replace(",", " ")).strip().strip("/").strip()


def without_qualifier(name):
    """loona (helluva boss) -> loona"""
    return re.sub(r"\s*\([^()]*\)\s*$", "", name).strip() or name


def plural(name):
    head, _, last = name.rpartition(" ")
    low = last.lower()
    if not low.isascii() or not low.isalpha() or low in UNCOUNTABLE:
        return None
    if low in IRREGULAR:
        many = IRREGULAR[low]
    elif re.search(r"(?:s|x|z|ch|sh)$", low):
        if low.endswith("s") and not low.endswith("ss"):
            return None  # most likely plural already
        many = low + "es"
    elif re.search(r"[^aeiou]y$", low):
        many = low[:-1] + "ies"
    else:
        many = low + "s"
    return f"{head} {many}".strip()


def names_of(wiki):
    """Every name the page goes by, best first."""
    names = []
    for raw in [wiki["title"], *wiki["other_names"], *wiki["aliases"]]:
        name = spaced(raw)
        names += [without_qualifier(name), name]
    return [n for n in dict.fromkeys(names) if n]


def page_keys(wiki, plurals=True):
    names = names_of(wiki)
    keys = list(names)
    if "_" in wiki["title"]:
        keys.insert(min(2, len(keys)), wiki["title"])
    if plurals and wiki["category"] in PLURAL_CATEGORIES:
        keys += [p for p in map(plural, names) if p]
    return keys


def choose(own, suggested, max_keys=24, min_length=3):
    """Combine the page's own keys with the AI's. Returns (keys, [(dropped key, reason)])."""
    kept, seen, dropped = [], set(), []
    for index, (key, from_ai) in enumerate([(k, False) for k in own] + [(k, True) for k in suggested]):
        key = spaced(key) if from_ai else key
        low = key.lower()
        if not key or low in seen:
            continue
        main = index == 0 and not from_ai  # the page's own name always stays
        reason = None
        if not main:
            if len(key) < min_length and key.isascii():
                reason = "too short"
            elif key.isdigit():
                reason = "only a number"
            elif low in FUNCTION_WORDS:
                reason = "everyday word"
            elif from_ai and low in TOO_BROAD:
                reason = "too broad"
            elif len(kept) >= max_keys:
                reason = "over the key limit"
        if reason:
            dropped.append((key, reason))
            continue
        seen.add(low)
        kept.append(key)
    return kept, dropped

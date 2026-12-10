from dataclasses import dataclass
import re
import unicodedata


TOKEN = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]")


def words(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 300:
        raise ValueError("query must contain up to 300 characters")
    return tuple(TOKEN.findall(unicodedata.normalize("NFKC", text).casefold()))


def compile_aliases(raw):
    if not isinstance(raw, dict) or not 1 <= len(raw) <= 80:
        raise ValueError("require 1–80 aliases")
    aliases = {}
    for spelling, targets in raw.items():
        phrase = words(spelling)
        if not phrase or not isinstance(targets, list) or not 1 <= len(targets) <= 8:
            raise ValueError("each alias needs a searchable phrase and targets")
        if any(not isinstance(item, str) or not re.fullmatch(r"[a-z][a-z-]{1,40}", item) for item in targets):
            raise ValueError("invalid alias targets")
        current = frozenset(targets)
        if phrase in aliases and current != aliases[phrase]:
            raise ValueError("two spellings normalize to competing aliases")
        aliases[phrase] = current
    return aliases


@dataclass(frozen=True)
class Intent:
    candidates: frozenset
    spans: tuple


def resolve(text, aliases):
    tokens = words(text)
    ranks = sorted(aliases, key=lambda seq: (-len(seq), seq))
    found, intersection = [], None
    cursor = 0
    while cursor < len(tokens):
        match = next((seq for seq in ranks if tokens[cursor:cursor + len(seq)] == seq), None)
        if match is None:
            cursor += 1
            continue
        candidates = aliases[match]
        intersection = candidates if intersection is None else intersection & candidates
        found.append({"terms": list(match), "offset": cursor, "programs": sorted(candidates)})
        cursor += len(match)
    return Intent(intersection or frozenset(), tuple(found))

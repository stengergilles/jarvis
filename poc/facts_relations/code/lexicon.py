from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
LEXICON_PATH = BASE / "synonyms_en.json"
_CACHE: dict[str, list[str]] | None = None


def strip_accents(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    return "".join(char for char in value if not unicodedata.combining(char))


def _load() -> dict[str, list[str]]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    payload = json.loads(LEXICON_PATH.read_text(encoding="utf-8"))
    words = payload.get("words")
    if not isinstance(words, dict):
        words = {}
    _CACHE = {
        str(key).casefold(): [str(value) for value in values]
        for key, values in words.items()
        if isinstance(values, list)
    }
    return _CACHE


def synonyms(word: str) -> list[str]:
    index = _load()
    key = str(word).strip().casefold()
    if key in index:
        return list(index[key])
    folded = strip_accents(key)
    for candidate, values in index.items():
        if strip_accents(candidate) == folded:
            return list(values)
    return []


def is_synonym(left: str, right: str) -> bool:
    return str(right).casefold() in {value.casefold() for value in synonyms(left)}


def metadata() -> dict[str, Any]:
    payload = json.loads(LEXICON_PATH.read_text(encoding="utf-8"))
    return {
        "language": payload.get("language"),
        "source": payload.get("source"),
        "license": payload.get("license"),
        "entries": payload.get("entries"),
        "synsets": payload.get("synsets"),
        "words": len(payload.get("words") or {}),
    }


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: python lexicon.py word")
        raise SystemExit(2)
    word = sys.argv[1]
    print(json.dumps({"word": word, "synonyms": synonyms(word)}, ensure_ascii=False, indent=2))

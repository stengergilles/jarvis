from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import nltk

BASE = Path(__file__).resolve().parent
NLTK_DATA = BASE / "nltk_data"
nltk.data.path.insert(0, str(NLTK_DATA))

from nltk.corpus import wordnet as wn  # noqa: E402

POS_MAP = {"n": wn.NOUN, "v": wn.VERB, "a": wn.ADJ, "r": wn.ADV}


def _pos(pos: str | None):
    return POS_MAP.get(pos) if pos else None


def synsets(term: str, pos: str | None = None) -> list[dict[str, Any]]:
    result = []
    for synset in wn.synsets(str(term).replace("_", " "), pos=_pos(pos)):
        result.append(
            {
                "name": synset.name(),
                "pos": synset.pos(),
                "definition": synset.definition(),
                "lemmas": synset.lemma_names(),
                "examples": synset.examples(),
                "hypernyms": [hypernym.name() for hypernym in synset.hypernyms()],
            }
        )
    return result


def synonyms(term: str, pos: str | None = None) -> list[str]:
    values = set()
    for synset in wn.synsets(str(term).replace("_", " "), pos=_pos(pos)):
        for lemma in synset.lemma_names():
            if lemma.casefold() != str(term).replace(" ", "_").casefold():
                values.add(lemma)
    return sorted(values, key=lambda value: value.casefold())


def direct_hypernyms(term: str, pos: str | None = None) -> list[str]:
    values = set()
    for synset in wn.synsets(str(term).replace("_", " "), pos=_pos(pos)):
        values.update(hypernym.name() for hypernym in synset.hypernyms())
    return sorted(values, key=lambda value: value.casefold())


def hypernym_closure(term: str, pos: str | None = None, max_depth: int = 8) -> list[str]:
    seen: set[str] = set()
    frontier = list(wn.synsets(str(term).replace("_", " "), pos=_pos(pos)))
    depth = 0
    while frontier and depth <= max_depth:
        next_frontier = []
        for synset in frontier:
            for hypernym in synset.hypernyms():
                if hypernym.name() not in seen:
                    seen.add(hypernym.name())
                    next_frontier.append(hypernym)
        frontier = next_frontier
        depth += 1
    return sorted(seen, key=lambda value: value.casefold())


def same_synset(left: str, right: str) -> bool:
    left_names = {synset.name() for synset in wn.synsets(str(left).replace("_", " "))}
    right_names = {synset.name() for synset in wn.synsets(str(right).replace("_", " "))}
    return bool(left_names & right_names)


def shared_hypernyms(left: str, right: str, max_depth: int = 8) -> list[str]:
    left_closure = set(hypernym_closure(left, max_depth=max_depth))
    right_closure = set(hypernym_closure(right, max_depth=max_depth))
    return sorted(left_closure & right_closure, key=lambda value: value.casefold())


def lookup(term: str, pos: str | None = None) -> dict[str, Any]:
    return {
        "term": term,
        "synsets": synsets(term, pos),
        "synonyms": synonyms(term, pos),
        "direct_hypernyms": direct_hypernyms(term, pos),
        "hypernym_closure": hypernym_closure(term, pos),
    }


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: python dictionary.py word [n|v|a|r]")
        raise SystemExit(2)
    term = sys.argv[1]
    pos = sys.argv[2] if len(sys.argv) > 2 else None
    print(json.dumps(lookup(term, pos), ensure_ascii=False, indent=2))

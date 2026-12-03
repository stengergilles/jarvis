from __future__ import annotations

import json
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path(__file__).resolve().parent
LEXICAL = BASE / "lexical"
XML_PATH = LEXICAL / "omw-1.4" / "omw-en" / "omw-en.xml"
ARCHIVE = LEXICAL / "omw-1.4.tar.xz"
OUT_PATH = BASE / "synonyms_en.json"


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def ensure_xml() -> bool:
    if XML_PATH.exists():
        return True
    if not ARCHIVE.exists():
        print(f"missing: {XML_PATH} and {ARCHIVE}")
        return False
    member = "omw-1.4/omw-en/omw-en.xml"
    print(f"extracting once: {member}")
    with tarfile.open(ARCHIVE, "r:xz") as tar:
        tar.extract(member, path=LEXICAL)
    return XML_PATH.exists()


def main() -> int:
    if not ensure_xml():
        return 2

    synset_words: dict[str, set[str]] = {}
    entries = 0
    for _, elem in ET.iterparse(str(XML_PATH), events=("end",)):
        if local_name(elem.tag) != "LexicalEntry":
            continue
        lemma = None
        for child in elem:
            if local_name(child.tag) == "Lemma":
                lemma = (child.attrib.get("writtenForm") or "").strip()
                break
        if not lemma:
            elem.clear()
            continue
        entries += 1
        for child in elem:
            if local_name(child.tag) != "Sense":
                continue
            synset = (child.attrib.get("synset") or "").strip()
            if synset:
                synset_words.setdefault(synset, set()).add(lemma)
        elem.clear()

    word_synonyms: dict[str, set[str]] = {}
    for words in synset_words.values():
        if len(words) < 2:
            continue
        for word in words:
            others = {other for other in words if other.casefold() != word.casefold()}
            if others:
                word_synonyms.setdefault(word, set()).update(others)

    data = {
        "version": 1,
        "language": "en",
        "source": "Open Multilingual WordNet 1.4 / Princeton WordNet",
        "license": "WordNet",
        "entries": entries,
        "synsets": len(synset_words),
        "words": {
            word: sorted(synonyms, key=lambda value: value.casefold())
            for word, synonyms in sorted(word_synonyms.items(), key=lambda item: item[0].casefold())
        },
    }
    OUT_PATH.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "entries": entries,
                "synsets": len(synset_words),
                "words_with_synonyms": len(word_synonyms),
                "output": str(OUT_PATH),
                "size_bytes": OUT_PATH.stat().st_size,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent
SECTION_RE = re.compile(r"(?m)^==(?!=)\s*(.+?)\s*==(?!=)\s*$")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")
ARTICLE_SUBJECT = "Paris"


def norm(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def split_sentences(paragraph: str) -> list[str]:
    text = norm(paragraph)
    if not text:
        return []
    return [part.strip() for part in SENTENCE_RE.split(text) if part.strip()]


@dataclass
class Sentence:
    id: str
    paragraph_id: str
    section_id: str
    text: str
    previous_text: str | None = None


@dataclass
class Paragraph:
    id: str
    section_id: str
    text: str
    sentences: list[Sentence] = field(default_factory=list)


@dataclass
class Section:
    id: str
    title: str
    paragraphs: list[Paragraph] = field(default_factory=list)


@dataclass
class Document:
    title: str
    revid: int | None
    sections: list[Section] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)


def split_top_sections(text: str) -> tuple[str, dict[str, str]]:
    matches = list(SECTION_RE.finditer(text))
    lead = text[: matches[0].start()].strip() if matches else text.strip()
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[title] = text[start:end].strip()
    return lead, sections


def build_document(text: str, title: str = "Paris", revid: int | None = None) -> Document:
    lead, sections = split_top_sections(text)
    ordered = [("Introduction", lead), *sections.items()]
    document = Document(title=title, revid=revid)
    for section_index, (section_title, body) in enumerate(ordered, start=1):
        section = Section(id=f"s{section_index:03d}", title=section_title)
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", body) if part.strip()]
        for paragraph_index, paragraph_text in enumerate(paragraphs, start=1):
            paragraph = Paragraph(
                id=f"{section.id}-p{paragraph_index:03d}",
                section_id=section.id,
                text=paragraph_text,
            )
            previous = None
            for sentence_index, sentence_text in enumerate(split_sentences(paragraph_text), start=1):
                sentence = Sentence(
                    id=f"{paragraph.id}-s{sentence_index:03d}",
                    paragraph_id=paragraph.id,
                    section_id=section.id,
                    text=sentence_text,
                    previous_text=previous,
                )
                paragraph.sentences.append(sentence)
                document.sentences.append(sentence)
                previous = sentence_text
            section.paragraphs.append(paragraph)
        document.sections.append(section)
    return document


def find_sentence(document: Document, quote: str) -> Sentence | None:
    needle = norm(quote).lower()
    if not needle:
        return None
    for sentence in document.sentences:
        if needle in sentence.text.lower() or sentence.text.lower() in needle:
            return sentence
    return None


def sentence_context(document: Document, sentence: Sentence) -> dict[str, Any]:
    section = next((item for item in document.sections if item.id == sentence.section_id), None)
    paragraph = next(
        (item for section in document.sections for item in section.paragraphs if item.id == sentence.paragraph_id),
        None,
    )
    return {
        "document": document.title,
        "section_id": sentence.section_id,
        "section": section.title if section else None,
        "paragraph_id": sentence.paragraph_id,
        "sentence_id": sentence.id,
        "sentence": sentence.text,
        "previous_sentence": sentence.previous_text,
        "paragraph": paragraph.text if paragraph else None,
    }


def starts_with_ellipsis(text: str) -> bool:
    lowered = text.strip().lower()
    return any(
        lowered.startswith(prefix)
        for prefix in (
            "located ",
            "situated ",
            "the city ",
            "the capital ",
            "its ",
            "it ",
        )
    )


def resolve_subject(sentence: str, previous: str | None, article_subject: str = ARTICLE_SUBJECT) -> dict[str, Any]:
    text = norm(sentence)
    previous_text = norm(previous or "")
    if re.search(rf"\b{re.escape(article_subject)}\b", text, re.IGNORECASE):
        return {"subject": article_subject, "subject_source": "explicit", "antecedent": None}
    if starts_with_ellipsis(text) and re.search(rf"\b{re.escape(article_subject)}\b", previous_text, re.IGNORECASE):
        return {"subject": article_subject, "subject_source": "inherited", "antecedent": previous_text}
    if re.search(r"\b(the city|the capital)\b", text, re.IGNORECASE):
        return {
            "subject": article_subject,
            "subject_source": "explicit_reference",
            "antecedent": previous_text or None,
        }
    return {"subject": None, "subject_source": "unknown", "antecedent": previous_text or None}


if __name__ == "__main__":
    text = (BASE / "wiki_en" / "full" / "article.txt").read_text(encoding="utf-8")
    document = build_document(text, revid=1387264909)
    print(
        json.dumps(
            {
                "sections": len(document.sections),
                "paragraphs": sum(len(section.paragraphs) for section in document.sections),
                "sentences": len(document.sentences),
            },
            ensure_ascii=False,
            indent=2,
        )
    )

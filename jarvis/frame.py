#!/usr/bin/env python3
"""Parseur spaCy partagé et normalisation du moteur composite.

Le parseur est chargé paresseusement : l'import de ce module ne charge ni
spaCy ni le modèle français. Le coût n'est payé qu'au premier besoin.
"""

from __future__ import annotations

import importlib.util
import re
import threading
import unicodedata
from typing import Any

DEFAULT_SPACY_MODEL = "fr_core_news_md"

# spaCy n'est importé qu'au premier besoin. L'APK doit pouvoir exécuter le
# garde-fou mémoire avant de charger les bibliothèques natives de spaCy.
_SPACY_IMPORT_LOCK = threading.Lock()
_SPACY: Any | None = None
_SPACY_IMPORT_ERROR: str = ""

# Un seul parseur par processus. Le chargement est protégé par un verrou.
_PARSER_LOCK = threading.Lock()
_PARSER: "Parser | None" = None
_PARSER_ERROR: str = ""

# spaCy fr_core_news_md se trompe parfois sur les impératifs courts.
LEMMA_FIX = {
    "appelle": "appeler",
    "appelles": "appeler",
    "confirme": "confirmer",
    "confirment": "confirmer",
    "donne": "donner",
    "donnes": "donner",
    "envoie": "envoyer",
    "envoies": "envoyer",
    "fais": "faire",
    "faisons": "faire",
    "passe": "passer",
    "passes": "passer",
    "pense": "penser",
    "rappelle": "rappeler",
    "rappelles": "rappeler",
    "va": "aller",
    "vas": "aller",
    "dis": "dire",
}

MODAL_LEMMAS = {
    "aller",
    "pouvoir",
    "vouloir",
    "souhaiter",
    "aimer",
    "devoir",
    "falloir",
}

NEG_LEMMAS = {
    "ne",
    "pas",
    "jamais",
    "rien",
    "aucun",
    "aucune",
    "sans",
    "ni",
    "nul",
    "nulle",
}

PERSON_PRONOUNS = {
    "moi",
    "toi",
    "lui",
    "elle",
    "nous",
    "vous",
    "eux",
    "elles",
    "soi",
}

POLITE_RE = re.compile(
    r"\b("
    r"s'il te plaît|s'il vous plaît|"
    r"merci de|"
    r"je voudrais|j'aimerais|"
    r"pourrais-tu|pourriez-vous|"
    r"peux-tu|pouvez-vous"
    r")\b",
    re.IGNORECASE,
)


class FrameParserError(RuntimeError):
    """spaCy ou le modèle français n'est pas disponible."""


def _import_spacy() -> Any | None:
    """Importe spaCy une seule fois, sans charger de modèle."""
    global _SPACY, _SPACY_IMPORT_ERROR
    if _SPACY is not None:
        return _SPACY
    if _SPACY_IMPORT_ERROR:
        return None
    with _SPACY_IMPORT_LOCK:
        if _SPACY is not None:
            return _SPACY
        if _SPACY_IMPORT_ERROR:
            return None
        try:
            import spacy as spacy_module
        except Exception as exc:  # ImportError ou erreur native Android
            _SPACY_IMPORT_ERROR = str(exc)
            return None
        _SPACY = spacy_module
        return _SPACY


class Parser:
    """Parseur spaCy paresseux.

    L'instance ne charge le pipeline qu'au premier appel. Le verrou protège
    contre deux chargements concurrents dans la même session.
    """

    def __init__(self, model: str = DEFAULT_SPACY_MODEL) -> None:
        spacy_module = _import_spacy()
        if spacy_module is None:
            raise FrameParserError(
                "spaCy n'est pas installé dans ce runtime: "
                + (_SPACY_IMPORT_ERROR or "import impossible")
            )
        self.model = str(model or DEFAULT_SPACY_MODEL)
        self._spacy = spacy_module
        self._nlp: Any | None = None
        self._load_lock = threading.Lock()

    @property
    def nlp(self) -> Any:
        if self._nlp is not None:
            return self._nlp
        with self._load_lock:
            if self._nlp is None:
                try:
                    self._nlp = self._spacy.load(self.model)
                except Exception as exc:
                    raise FrameParserError(
                        f"Impossible de charger le modèle spaCy "
                        f"{self.model!r}: {exc}"
                    ) from exc
            return self._nlp

    def __call__(self, text: str) -> Any:
        return self.nlp(text)


def parser_available(model: str = DEFAULT_SPACY_MODEL) -> bool:
    """Vérifie l'import et la présence du modèle sans charger le pipeline."""
    if _import_spacy() is None:
        return False
    try:
        return (
            importlib.util.find_spec(
                str(model or DEFAULT_SPACY_MODEL)
            )
            is not None
        )
    except (ImportError, ValueError):
        return False


def get_parser(model: str = DEFAULT_SPACY_MODEL) -> Parser:
    """Retourne le parseur partagé, en le chargeant au besoin."""
    global _PARSER, _PARSER_ERROR
    if _PARSER is not None:
        return _PARSER
    if _PARSER_ERROR:
        raise FrameParserError(_PARSER_ERROR)
    with _PARSER_LOCK:
        if _PARSER is not None:
            return _PARSER
        if _PARSER_ERROR:
            raise FrameParserError(_PARSER_ERROR)
        try:
            _PARSER = Parser(model)
        except Exception as exc:
            _PARSER_ERROR = str(exc)
            raise FrameParserError(_PARSER_ERROR) from exc
        return _PARSER


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    value = re.sub(
        r"[^\w\s'À-ÖØ-öø-ÿ]+", " ", value, flags=re.UNICODE
    )
    return re.sub(r"\s+", " ", value).strip()


def fix_lemma(token: Any) -> str:
    lemma = token.lemma_.lower()
    return LEMMA_FIX.get(lemma, lemma)

#!/usr/bin/env python3
"""Extraction de frame de prompt pour le banc v1.

Principe :
- la mémoire est une table clé → valeur ;
- la clé est le prompt validé + son frame ;
- la valeur est une trajectoire opaque ;
- le matcher ne lit jamais la trajectoire.

Ce module ne fait donc aucune détection d'outil. Il extrait uniquement le sens
du prompt utilisateur : prédicat, slots, polarité, acte de langage, modalité,
temps, actionabilité, voix et conditions.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

try:
    import spacy
except ImportError:  # pragma: no cover - le probe affiche un message clair
    spacy = None


# ---------------------------------------------------------------------------
# Lexiques et corrections de lemmes
# ---------------------------------------------------------------------------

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

INTERROGATIVE_LEMMAS = {
    "quel",
    "quelle",
    "quels",
    "quelles",
    "qui",
    "que",
    "quoi",
    "quand",
    "où",
    "ou",
    "pourquoi",
    "comment",
    "combien",
}

PERSON_CONCEPTS = {
    "call_person",
    "lookup_phone_number",
    "send_sms",
    "confirm_appointment",
    "create_appointment",
    "remind_call",
}

READ_ONLY_CONCEPTS = {
    "calendar_list",
    "time_now",
    "weather",
    "lookup_phone_number",
    "battery_status",
    "wifi_status",
    "identity",
}

ACTION_CONCEPTS = {
    "call_person",
    "lookup_phone_number",
    "send_sms",
    "confirm_appointment",
    "create_appointment",
    "remind_call",
}

NON_PERSON_PROPN = {
    "paris",
    "londres",
    "marseille",
    "lyon",
    "toulouse",
    "nice",
    "sms",
    "s",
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

POLITENESS_TOKENS = {
    "stp",
    "svp",
    "please",
    "merci",
    "s'il",
    "te",
    "vous",
    "plaît",
    "plait",
    "je",
    "t'en",
    "prie",
}

COMPLEMENT_PREPS = {
    "avec",
    "pour",
    "sans",
    "sur",
    "sous",
    "dans",
    "en",
    "de",
    "du",
    "des",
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

REMINDER_RE = re.compile(
    r"\b("
    r"rappelle-moi|rappelle moi|"
    r"pense à|pense a|"
    r"n'oublie pas|n'oublie pas"
    r")\b",
    re.IGNORECASE,
)

TIME_RE = re.compile(
    r"\b("
    r"demain|aujourd'hui|hier|"
    r"ce soir|ce matin|cet après-midi|ce midi|"
    r"midi|minuit|"
    r"ce week[- ]?end|week[- ]?end|"
    r"la semaine prochaine|le mois prochain|"
    r"tout à l'heure|"
    r"noël|noel|pâques|paques|"
    r"plus tard|dans une heure|"
    r"lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|"
    r"\d{1,2} ?h(?:\s*\d{2})?|"
    r"\d{1,2}/\d{1,2}"
    r")\b",
    re.IGNORECASE,
)

LOCATION_RE = re.compile(
    r"\b("
    r"au travail|"
    r"à la maison|a la maison|"
    r"chez [a-zà-ÿ' -]+"
    r")\b",
    re.IGNORECASE,
)

CONDITION_RE = re.compile(
    r"\b("
    r"si|quand|dès que|des que|"
    r"à condition que|a condition que|"
    r"après|avant|pendant|depuis|"
    r"jusqu'à|jusqu a|dès|des|"
    r"une fois|parce que|parce qu'|car|puisque|puisqu'|lorsqu'"
    r")\b",
    re.IGNORECASE,
)

APPOINTMENT_RE = re.compile(
    r"\b(rendez[- ]?vous|rdv)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Frame
# ---------------------------------------------------------------------------


@dataclass
class Frame:
    """Frame de prompt. Aucun champ ne décrit un outil."""

    text: str
    concept: str = "unknown"
    predicate: str = ""
    slots: dict[str, list[str]] = field(default_factory=dict)
    roles: dict[str, str] = field(default_factory=dict)
    polarity: str = "unknown"
    speech_act: str = "unknown"
    modality: str = "unknown"
    tense: str = "unknown"
    actionability: str = "unknown"
    voice: str = "unknown"
    conditions: list[str] = field(default_factory=list)
    multi_clause: bool = False
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "concept": self.concept,
            "predicate": self.predicate,
            "slots": self.slots,
            "roles": self.roles,
            "polarity": self.polarity,
            "speech_act": self.speech_act,
            "modality": self.modality,
            "tense": self.tense,
            "actionability": self.actionability,
            "voice": self.voice,
            "conditions": self.conditions,
            "multi_clause": self.multi_clause,
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


class Parser:
    def __init__(self, model: str = "fr_core_news_md") -> None:
        if spacy is None:
            raise RuntimeError(
                "spaCy n'est pas installé. Utilise le venv de requirements.txt."
            )
        self.nlp = spacy.load(model)

    def __call__(self, text: str) -> Any:
        return self.nlp(text)


# ---------------------------------------------------------------------------
# Normalisation et petits extracteurs
# ---------------------------------------------------------------------------


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    value = re.sub(r"[^\w\s'À-ÖØ-öø-ÿ]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def fix_lemma(token: Any) -> str:
    lemma = token.lemma_.lower()
    return LEMMA_FIX.get(lemma, lemma)


def first_verb(doc: Any) -> Any | None:
    for token in doc:
        if token.pos_ in {"VERB", "AUX"}:
            return token
    return None


def xcomp_of(root: Any | None) -> Any | None:
    if root is None:
        return None
    for child in root.children:
        if child.dep_ in {"xcomp", "ccomp"} and child.pos_ == "VERB":
            return child
    return None


def clean_person(text: str) -> str:
    parts = text.split()
    while parts and normalize(parts[-1]) in POLITENESS_TOKENS:
        parts.pop()
    return " ".join(parts).strip()


def extract_persons(doc: Any) -> list[str]:
    persons = [ent.text for ent in doc.ents if ent.label_ == "PER"]
    if not persons:
        persons = [
            token.text
            for token in doc
            if token.pos_ == "PROPN"
            and normalize(token.text) not in NON_PERSON_PROPN
        ]

    seen: set[str] = set()
    result: list[str] = []
    for person in persons:
        cleaned = clean_person(person)
        key = normalize(cleaned)
        if key and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def extract_date(lower: str) -> str | None:
    match = TIME_RE.search(lower)
    return match.group(0).strip() if match else None


def extract_location(doc: Any, lower: str) -> str | None:
    match = LOCATION_RE.search(lower)
    if match:
        return match.group(0).strip()

    # Ne pas prendre un faux LOC spaCy (ex. "call Josette") pour un lieu.
    # On n'accepte un LOC/GPE que s'il est introduit par une préposition
    # locative.
    location_preps = {
        "à",
        "a",
        "au",
        "aux",
        "en",
        "dans",
        "vers",
        "chez",
        "sur",
        "sous",
        "de",
        "du",
        "des",
    }
    for ent in doc.ents:
        if ent.label_ not in {"LOC", "GPE"}:
            continue
        if ent.start == 0:
            continue
        previous = doc[ent.start - 1]
        if previous.lemma_.lower() in location_preps or previous.text.lower() in location_preps:
            return normalize(ent.text)
    return None


def roles_for_concept(concept: str) -> dict[str, str]:
    return {
        "call_person": {"patient": "person"},
        "lookup_phone_number": {"patient": "person"},
        "send_sms": {"recipient": "person"},
        "confirm_appointment": {
            "patient": "appointment",
            "with": "person",
            "date": "date",
        },
        "create_appointment": {
            "patient": "appointment",
            "with": "person",
            "date": "date",
        },
        "remind_call": {"patient": "person"},
    }.get(concept, {})


def infer_concept(
    lower: str,
    action_lemma: str,
    speech_act: str,
    reminder: bool,
) -> str:
    if reminder:
        return "remind_call"

    if any(
        phrase in lower
        for phrase in (
            "comment tu t'appelles",
            "comment t'appelles tu",
            "qui es-tu",
            "qui es tu",
            "ton nom",
            "ton prénom",
            "ton prenom",
        )
    ):
        return "identity"

    if "batterie" in lower:
        return "battery_status"

    if "wifi" in lower or "wi-fi" in lower:
        return "wifi_status"

    if action_lemma == "confirmer" or "confirme" in lower:
        return "confirm_appointment"

    if action_lemma == "envoyer" and any(
        word in lower for word in ("sms", "texto", "message")
    ):
        return "send_sms"

    if action_lemma in {"créer", "creer", "ajouter", "planifier", "programmer"} and any(
        word in lower
        for word in ("rendez-vous", "rendez vous", "rdv", "agenda")
    ):
        return "create_appointment"

    if any(
        word in lower
        for word in ("rendez-vous", "rendez vous", "rdv", "agenda", "planning")
    ):
        if speech_act == "question" or action_lemma in {
            "montrer",
            "lister",
            "voir",
            "afficher",
        }:
            return "calendar_list"
        if action_lemma == "confirmer":
            return "confirm_appointment"
        return "calendar_list" if speech_act == "question" else "unknown"

    if any(
        word in lower
        for word in (
            "numéro",
            "numero",
            "coordonnées",
            "coordonnees",
            "téléphone de",
            "telephone de",
        )
    ):
        if action_lemma in {
            "donner",
            "chercher",
            "trouver",
            "vouloir",
            "demander",
            "afficher",
        }:
            return "lookup_phone_number"

    if action_lemma in {"appeler", "téléphoner", "telephoner", "call"}:
        return "call_person"

    if "coup de fil" in lower:
        return "call_person"

    if "heure" in lower:
        return "time_now"

    if any(word in lower for word in ("temps", "météo", "meteo", "weather")):
        return "weather"

    return "unknown"


# ---------------------------------------------------------------------------
# Extraction du frame
# ---------------------------------------------------------------------------


def extract_frame(doc: Any, text: str) -> Frame:
    lower = normalize(text)
    frame = Frame(text=text)

    root = next((token for token in doc if token.dep_ == "ROOT"), None)
    verb = first_verb(doc)
    root_lemma = fix_lemma(root) if root is not None else ""

    action = root if root is not None and root.pos_ == "VERB" else verb
    modality = "none"

    if root is not None and root_lemma in MODAL_LEMMAS:
        embedded = xcomp_of(root)
        if root_lemma == "aller":
            modality = "future"
        elif root_lemma == "pouvoir":
            modality = "ability"
        elif root_lemma in {"vouloir", "souhaiter", "aimer"}:
            modality = "desire"
        elif root_lemma in {"devoir", "falloir"}:
            modality = "obligation"

        if embedded is not None:
            action = embedded
        else:
            action = root

    if root is not None and root.morph.get("Mood") == ["Cnd"] and modality == "none":
        modality = "conditional"

    action_lemma = fix_lemma(action) if action is not None else ""
    predicate = action_lemma or root_lemma
    frame.predicate = predicate

    has_question_mark = "?" in text
    interrogative = any(
        fix_lemma(token) in INTERROGATIVE_LEMMAS
        or token.morph.get("PronType") == ["Int"]
        for token in doc
    )
    negation = any(
        token.morph.get("Polarity") == ["Neg"]
        or fix_lemma(token) in NEG_LEMMAS
        for token in doc
    )

    reminder = bool(REMINDER_RE.search(lower))
    polite = bool(POLITE_RE.search(lower))

    # Les prompts multi-clauses sont volontairement hors v1. On les détecte
    # pour forcer le fallback LLM plutôt que de rejouer une seule clause.
    # Un verbe modal, un auxiliaire ou le xcomp d'un rappel ne compte pas
    # comme une seconde clause.
    action_index = action.i if action is not None else None
    additional_verbs = []
    for token in doc:
        if token.pos_ != "VERB" or token.i == action_index:
            continue
        if token.dep_ in {"aux", "aux:pass"}:
            continue
        if (
            root is not None
            and root_lemma in MODAL_LEMMAS
            and token.i == root.i
        ):
            continue
        if (
            reminder
            and root is not None
            and root_lemma in {"rappeler", "oublier", "penser"}
            and token.dep_ in {"xcomp", "ccomp"}
        ):
            continue
        if polite and fix_lemma(token) == "plaire":
            continue
        additional_verbs.append(token)

    multi_clause = bool(additional_verbs) or any(
        token.dep_ == "conj" and token.pos_ == "VERB"
        for token in doc
    )

    subject_before_action = any(
        token.dep_ in {"nsubj", "nsubj:pass"}
        and action is not None
        and token.i < action.i
        for token in doc
    )
    starts_with_verb = bool(doc) and (
        doc[0].pos_ == "VERB"
        or (
            doc[0].lemma_.lower() == "ne"
            and len(doc) > 1
            and doc[1].pos_ == "VERB"
        )
    )
    imperative = bool(
        action is not None
        and action.pos_ == "VERB"
        and not subject_before_action
        and not has_question_mark
        and starts_with_verb
    )

    request_pattern = imperative or polite

    if root is not None and root_lemma in {"vouloir", "souhaiter"}:
        has_object = any(child.dep_ in {"obj", "iobj"} for child in root.children)
        if xcomp_of(root) is not None or has_object:
            request_pattern = True

    if root is not None and root_lemma == "pouvoir":
        embedded = xcomp_of(root)
        subject_lemma = ""
        for child in root.children:
            if child.dep_ == "nsubj":
                subject_lemma = child.lemma_.lower()
                break
        if embedded is not None and subject_lemma in {"tu", "vous"}:
            request_pattern = True

    if root is not None and root_lemma in {"devoir", "falloir"}:
        if xcomp_of(root) is not None:
            request_pattern = True

    if reminder:
        speech_act = "reminder"
    elif request_pattern:
        speech_act = "request"
    elif has_question_mark or interrogative:
        speech_act = "question"
    else:
        speech_act = "assertion"

    concept = infer_concept(lower, action_lemma, speech_act, reminder)

    voice = "passive" if any(
        token.morph.get("Voice") == ["Pass"]
        or token.dep_ in {"nsubj:pass", "aux:pass"}
        for token in doc
    ) else "active"

    if action is not None:
        if action.morph.get("Tense") == ["Past"]:
            tense = "past"
        elif action.morph.get("Tense") == ["Fut"]:
            tense = "future"
        elif action.morph.get("Tense") == ["Pres"]:
            tense = "present"
        elif action.morph.get("Mood") == ["Cnd"]:
            tense = "conditional"
        elif action.morph.get("VerbForm") == ["Inf"]:
            tense = "infinitive"
        else:
            tense = "unknown"
    else:
        tense = "unknown"

    if modality == "future":
        tense = "future"

    if speech_act == "question":
        actionability = "query"
    elif speech_act == "reminder":
        actionability = "later"
    elif modality == "future":
        actionability = "later"
    elif tense == "past":
        actionability = "past"
    elif speech_act == "request":
        actionability = "now"
    elif speech_act == "assertion":
        actionability = "statement"
    else:
        actionability = "unknown"

    slots: dict[str, list[str]] = {}

    if concept in PERSON_CONCEPTS or concept == "unknown":
        persons = extract_persons(doc)
        if persons:
            slots["person"] = persons

    date = extract_date(lower)
    if date:
        slots["date"] = [date]

    location = extract_location(doc, lower)
    if location:
        slots["location"] = [location]

    if concept in {"confirm_appointment", "create_appointment"} and APPOINTMENT_RE.search(
        lower
    ):
        slots["appointment"] = ["rendez-vous"]

    if concept in ACTION_CONCEPTS:
        # Coordination du patient : "appelle Josette et moi" ou
        # "appelle Josette et le bureau" ne doivent pas rejouer le prompt simple.
        person_values = slots.get("person", [])
        person_keys = {normalize(person) for person in person_values}
        for token in doc:
            if token.dep_ != "conj":
                continue
            if normalize(token.head.text) not in person_keys:
                continue
            key = normalize(token.text)
            if key in person_keys:
                continue
            if token.text.lower() in PERSON_PRONOUNS:
                person_values.append(token.text)
                person_keys.add(key)
            elif token.pos_ in {"NOUN", "PROPN"}:
                slots.setdefault("object", []).append(token.text)
        if person_values:
            slots["person"] = person_values

        # Complément non modélisé : "appelle Josette avec moi", "pour moi",
        # "de ma part", etc. On le rend explicite pour que le slot extra échoue.
        date_values = {normalize(value) for value in slots.get("date", [])}
        location_values = {normalize(value) for value in slots.get("location", [])}
        for token in doc:
            if token.dep_ not in {"case", "mark"}:
                continue
            if token.lemma_.lower() not in COMPLEMENT_PREPS:
                continue
            head = token.head
            if head is None or head.pos_ == "VERB":
                continue
            head_key = normalize(head.text)
            if head_key in person_keys:
                continue
            if head_key in date_values or head_key in location_values:
                continue
            if head.lemma_.lower() == "suite" and (
                "tout de suite" in lower or "de suite" in lower
            ):
                continue
            if head.lemma_.lower() == "nouveau" and "de nouveau" in lower:
                continue
            if (
                head.lemma_.lower() == "fil"
                and "coup de fil" in lower
            ):
                continue
            if any(
                ent.start <= head.i < ent.end
                for ent in doc.ents
                if ent.label_ in {"PER", "DATE", "LOC", "GPE"}
            ):
                continue
            slots.setdefault("complement", []).append(
                normalize(f"{token.text} {head.text}")
            )

    conditions: list[str] = []
    condition_match = CONDITION_RE.search(lower)
    if condition_match:
        conditions.append(condition_match.group(0))

    notes: list[str] = []
    if imperative and root is not None and root.morph.get("Mood") != ["Imp"]:
        notes.append("impératif heuristique")
    if root is not None and root.lemma_.lower() in LEMMA_FIX:
        notes.append(f"lemme corrigé: {root.lemma_.lower()}→{root_lemma}")
    if voice == "passive":
        notes.append("voix passive")

    frame.concept = concept
    frame.slots = slots
    frame.roles = roles_for_concept(concept)
    frame.polarity = "negative" if negation else "positive"
    frame.speech_act = speech_act
    frame.modality = modality
    frame.tense = tense
    frame.actionability = actionability
    frame.voice = voice
    frame.conditions = conditions
    frame.multi_clause = multi_clause
    frame.notes = notes
    if multi_clause:
        frame.notes.append("multi-clause")
    return frame


# ---------------------------------------------------------------------------
# Comparaison de frames
# ---------------------------------------------------------------------------


def canonical_slot(name: str, value: str) -> str:
    value = normalize(value)
    if name == "appointment":
        if value in {"rdv", "rendez vous", "rendez-vous"}:
            return "rendez-vous"
    return value


def slots_compatible(
    memory_slots: dict[str, list[str]],
    query_slots: dict[str, list[str]],
) -> tuple[bool, str]:
    for name, expected in memory_slots.items():
        if name not in query_slots:
            return False, f"slot {name} manquant"

        values = query_slots[name]
        if expected:
            expected_values = [canonical_slot(name, value) for value in expected]
            actual_values = [canonical_slot(name, value) for value in values]
            if actual_values != expected_values:
                return False, f"slot {name} différent"
        else:
            if len(values) != 1:
                return False, f"slot {name} multiple"

    extra = sorted(set(query_slots) - set(memory_slots))
    if extra:
        return False, f"slot {', '.join(extra)} non supporté"

    return True, ""


def speech_act_compatible(memory: Frame, query: Frame) -> bool:
    if memory.speech_act == query.speech_act:
        return True
    if memory.concept in READ_ONLY_CONCEPTS and query.speech_act in {
        "question",
        "request",
    }:
        return True
    return False


def actionability_compatible(memory: Frame, query: Frame) -> bool:
    if memory.actionability == query.actionability:
        return True
    if memory.concept in READ_ONLY_CONCEPTS and {
        memory.actionability,
        query.actionability,
    } <= {"query", "now"}:
        return True
    return False


def modality_compatible(memory: Frame, query: Frame) -> bool:
    if memory.modality == query.modality:
        return True
    if (
        memory.modality == "none"
        and query.modality in {"ability", "desire"}
        and query.speech_act == "request"
        and query.actionability == "now"
    ):
        return True
    return False


def tense_compatible(memory: Frame, query: Frame) -> bool:
    if memory.tense == query.tense:
        return True
    if (
        memory.tense == "present"
        and query.tense in {"infinitive", "conditional"}
        and query.speech_act == "request"
        and query.actionability == "now"
    ):
        return True
    return False


def match_frames(memory: Frame, query: Frame) -> tuple[bool, str]:
    if query.multi_clause:
        return False, "multi-clause"
    if query.concept == "unknown":
        return False, "concept inconnu"
    if memory.concept != query.concept:
        return False, f"concept {memory.concept} ≠ {query.concept}"
    if memory.polarity != query.polarity:
        return False, f"polarité {query.polarity}"
    if not speech_act_compatible(memory, query):
        return False, f"acte {query.speech_act}"
    if not actionability_compatible(memory, query):
        return False, f"actionabilité {query.actionability}"
    if not modality_compatible(memory, query):
        return False, f"modalité {query.modality}"
    if not tense_compatible(memory, query):
        return False, f"temps {query.tense}"
    if memory.roles != query.roles:
        return False, "rôles différents"
    if memory.conditions != query.conditions:
        return False, "conditions différentes"

    ok, reason = slots_compatible(memory.slots, query.slots)
    if not ok:
        return False, reason

    return True, "frame"


# ---------------------------------------------------------------------------
# Match exact / alias
# ---------------------------------------------------------------------------


def fill_template(template: str, slots: dict[str, list[str]]) -> str | None:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        values = slots.get(name, [])
        if len(values) != 1:
            raise KeyError(name)
        return values[0]

    try:
        filled = re.sub(r"\{(\w+)\}", replace, template)
    except KeyError:
        return None
    return normalize(filled)


def exact_alias_match(
    text: str,
    slots: dict[str, list[str]],
    memory: list[dict[str, Any]],
) -> dict[str, Any] | None:
    normalized = normalize(text)
    for entry in memory:
        templates = [entry["canonical_prompt"], *entry.get("aliases", [])]
        for template in templates:
            filled = fill_template(template, slots)
            if filled is not None and filled == normalized:
                return entry
    return None

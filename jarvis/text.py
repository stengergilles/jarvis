from __future__ import annotations

import re
import unicodedata

_APOSTROPHES = str.maketrans(
    {
        "\u2019": "'",
        "\u2018": "'",
        "\u02bc": "'",
        "\u00b4": "'",
        "`": "'",
    }
)
_SPACE_RE = re.compile(r"\s+")
_LEADING_DETERMINER_RE = re.compile(
    r"^(?:(?:le|la|les|l|un|une|des|du|de|d|mon|ma|mes|ton|ta|tes|"
    r"son|sa|ses|ce|cet|cette|ces|notre|nos|votre|vos|leur|leurs)\s+)+"
)
_TRAILING_FILLER_RE = re.compile(
    r"\s+(?:s il te plait|s il vous plait|stp|svp|merci|please)\s*$"
)
_SMS_WORD_RE = re.compile(r"\b(?:sms|textos?|messages?)\b", re.IGNORECASE)
_SMS_SEND_INTENT_RE = re.compile(
    r"\b(?:envoie|envoyer|send|texto|textote|textoter|ecris|ecrire|"
    r"redige|rediger|reponds|repondre)\b",
    re.IGNORECASE,
)
_SMS_READ_INTENT_RE = re.compile(
    r"\b(?:lis|lire|liste|lister|affiche|afficher|montre|montrer|"
    r"cherche|chercher|combien|derniers?|dernieres?|recus?|recues?|"
    r"envoyes?|envoyees?|historique|boite|contenu|voir|trouve)\b",
    re.IGNORECASE,
)


def strip_accents(text: str) -> str:
    return "".join(
        ch
        for ch in unicodedata.normalize("NFD", text)
        if unicodedata.category(ch) != "Mn"
    )


def normalize(text: str) -> str:
    """Normalisation compacte pour la détection de domaines."""
    value = strip_accents(str(text).lower())
    value = re.sub(r"[^a-z0-9/+.]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def normalize_text(text: str) -> str:
    """Minuscules, sans accents, ponctuation réduite et espaces compactés."""
    value = unicodedata.normalize(
        "NFKD", str(text or "").translate(_APOSTROPHES)
    )
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.lower()
    value = re.sub(r"[^a-z0-9+@./' ]+", " ", value)
    value = value.replace("'", " ")
    return _SPACE_RE.sub(" ", value).strip()


def clean_subject(subject: str) -> str:
    value = normalize_text(subject)
    value = value.strip(" .,;:!?")
    value = _TRAILING_FILLER_RE.sub("", value).strip()
    previous = None
    while value and value != previous:
        previous = value
        value = _LEADING_DETERMINER_RE.sub("", value).strip()
        value = _TRAILING_FILLER_RE.sub("", value).strip()
    return value.strip(" .,;:!?")


def is_sms_read_request(text: str) -> bool:
    """Vrai pour une consultation de SMS, jamais pour un envoi."""
    low = normalize(text)
    if not _SMS_WORD_RE.search(low):
        return False
    if _SMS_SEND_INTENT_RE.search(low):
        return False
    return bool(
        _SMS_READ_INTENT_RE.search(low)
        or re.search(
            r"\b(?:mes|mon|notre|les)\s+(?:sms|textos?|messages?)\b", low
        )
    )

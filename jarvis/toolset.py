from __future__ import annotations

import re
from typing import Iterable

from .news import detect_news_request
from .text import is_sms_read_request, normalize


# Un groupe est une petite famille d'outils qui a du sens ensemble. Le groupe
# « sms » est volontairement séparé de « phone » : il ne sert qu'à la lecture,
# tandis que l'envoi passe par l'action `phone sms` et sa confirmation.
GROUP_ORDER: tuple[str, ...] = (
    "files",
    "phone",
    "weather",
    "news",
    "knowledge",
    "search",
    "contacts",
    "calendar",
    "sms",
)

GROUP_TOOLS: dict[str, tuple[str, ...]] = {
    "files": ("files",),
    "phone": ("phone",),
    "weather": ("weather",),
    "news": ("news",),
    "knowledge": ("knowledge",),
    "search": ("search",),
    "contacts": ("contacts",),
    "calendar": ("calendar",),
    "sms": ("sms",),
}

# Ces expressions reconnaissent les domaines utiles au tour. Le LLM reçoit
# seulement les schémas correspondants, sans classifieur d'intentions.
_CONTACT_RE = re.compile(
    r"\b(?:contacts?|annuaire|carnet d adresses|coordonnees|"
    r"numero (?:de|du|d)|numero de (?:telephone|portable|mobile)|"
    r"telephone de|dans (?:mon|le|mes) repertoire)\b"
)
_CALENDAR_RE = re.compile(
    r"\b(?:calendrier|agenda|rendez vous|reunions?|evenements?|"
    r"planning|emploi du temps)\b"
)
_CALENDAR_TIME_RE = re.compile(
    r"\b(?:aujourd hui|demain|ce soir|cette semaine|semaine prochaine|"
    r"la semaine prochaine)\b"
)
_CALENDAR_CONTEXT_RE = re.compile(
    r"\b(?:mon|mes|notre|nos|qu est ce que j ai|j ai|ai je|"
    r"planifie|planifier|prevu|prevoir|agenda|calendrier)\b"
)
_SMS_WORD_RE = re.compile(r"\b(?:sms|textos?|messages?)\b")
_CALL_RE = re.compile(r"\b(?:appelle|appeler|appel)\b")
_SMS_SEND_RE = re.compile(
    r"\b(?:envoie|envoi|envois|envoyer|send|ecris|ecrire|redige|rediger|"
    r"reponds|repondre|textote|textoter)\b"
)
_FILE_WORD_RE = re.compile(
    r"\b(?:fichiers?|dossiers?|repertoires?|chemins?|mkdir|"
    r"range|deplace|renomme)\b"
)
_FILE_ACTION_RE = re.compile(
    r"\b(?:lis|lire|ecris|ecrire|enregistre|enregistrer|sauvegarde|"
    r"sauvegarder|supprime|supprimer|efface|effacer|cree|creer|"
    r"ajoute|ajouter|affiche|afficher|montre|montrer|liste|lister|"
    r"modifie|modifier)\b"
)
_FILE_PATH_RE = re.compile(
    r"(?:^|\s)(?:~|/)\S+|\b[\w.-]+\.(?:txt|json|md|csv|log|py|sh|ya?ml|"
    r"ini|conf|html?|pdf)\b",
    re.IGNORECASE,
)
# Actions téléphone, y compris celles qui combinent plusieurs champs.
_PHONE_ACTION_RE = re.compile(
    r"\b(?:batterie|alimentation|alim|wifi|wi fi|adresse ip|mon ip|\bip\b|ssid|"
    r"passerelle|gateway|reseau|donnees mobiles|"
    r"vpn|torche|lampe|flash|vibrer|vibration|vibre|notifie|notifier|"
    r"notification|toast|tts|synthese vocale|voix haute|prononce|"
    r"volume|sonnerie|muet|silencieux|mode son|(?:le|du|au|mon) son|luminosite|"
    r"presse papiers|clipboard|copier|coller|"
    r"ouvre|ouvrir|lance|lancer|demarre|demarrer|application|appli|"
    r"url|https?://|youtube|musique|media|lecteur|photo|camera|"
    r"localisation|position|gps|ou suis je|ou suis|appelle|appeler|appel|"
    r"bluetooth|mode avion)\b"
)
_FOLLOWUP_RE = re.compile(
    r"^(?:et|puis|alors|donc|pour|sinon|ensuite|apres|demain|"
    r"aujourd hui|ce soir|cette semaine|pareil|la meme chose|encore|"
    r"plus|moins|autre|le suivant|la suivante|celui la|celle la|"
    r"lui|elle|eux|leurs|son|sa|ses|leur)\b"
)
_FOLLOWUP_ACTION_RE = re.compile(
    r"^(?:modifie|modifier|ajoute|ajouter|supprime|supprimer|"
    r"corrige|corriger|continue|continuer|deplace|deplacer|"
    r"renomme|renommer)\b"
)
_SMS_REPLY_RE = re.compile(
    r"^(?:reponds|repondre)\b.*\b(?:lui|elle|leur|ce sms|au sms|"
    r"le sms|ce message|au message|le message)\b"
)
_WEATHER_WORD_RE = re.compile(
    r"\b(?:meteo|weather|previsions?|prevision|quel temps|"
    r"conditions meteo|meteo actuelle|meteo du jour|"
    r"thermometre|pleut|pleuvoir|averses?|orage|orages?|"
    r"neiger|neigeux|parapluie|venteux|rafales?)\b"
)
_WEATHER_AMBIGUOUS_RE = re.compile(
    r"\b(?:temperature|temperatures?|pluie|neige)\b"
)
_WEATHER_CONTEXT_RE = re.compile(
    r"\b(?:fait il|aujourd hui|demain|apres demain|dehors|exterieur|"
    r"meteo|quel temps|temps qu il fait|maintenant|ressenti|prevu|"
    r"prevue|probabilite|risque|ici|a paris|a lyon|a marseille|"
    r"a toulouse|a bordeaux|a lille|a nantes|a strasbourg|a nice|"
    r"a rennes|a montpellier|a grenoble)\b"
)
_WEATHER_ASSERTION_RE = re.compile(
    r"^(?:il|elle|on)\s+fait\s+(?:beau|mauvais|froid|chaud|bon)\b"
)
_KNOWLEDGE_RE = re.compile(
    r"\b(?:capitale|capitales?|chef lieu|chefs lieux|president|presidente|population|habitants?|"
    r"superficie|monnaie|langue officielle|date de naissance|date de mort|"
    r"auteur|ecrivain|fondateur|inventeur|prix nobel|combien d habitants)\b"
)
_SEARCH_RE = re.compile(
    r"\b(?:google|internet|sur le web|sur internet|recherche web|"
    r"recherche en ligne|cherche en ligne|trouve sur le web|source web)\b"
)


def _detect_weather_group(text: str) -> bool:
    """Détecte une demande météo, sans confondre une simple affirmation.

    « Il fait beau. » est une assertion ; « Il fait beau ? » est une question.
    La météo ne doit pas être appelée pour la première, mais peut l'être pour
    la seconde. Les mots ambigus (« température », « pluie », « neige ») exigent
    un contexte météo pour éviter les questions scientifiques.
    """
    low = normalize(text)
    weather_context = bool(
        _WEATHER_WORD_RE.search(low)
        or (
            _WEATHER_AMBIGUOUS_RE.search(low)
            and _WEATHER_CONTEXT_RE.search(low)
        )
    )
    if weather_context:
        if (
            _WEATHER_ASSERTION_RE.match(low)
            and "?" not in text
            and not low.startswith(("quel", "quelle", "est ce", "qu est ce"))
        ):
            return False
        return True
    return bool(
        "?" in text
        and re.search(r"\b(?:beau|mauvais|froid|chaud)\b", low)
        and _WEATHER_ASSERTION_RE.match(low)
    )


def _detect_sms_group(low: str) -> bool:
    return is_sms_read_request(low)


def _detect_calendar_group(low: str) -> bool:
    if _CALENDAR_RE.search(low):
        return True
    return bool(
        _CALENDAR_TIME_RE.search(low) and _CALENDAR_CONTEXT_RE.search(low)
    )


def _detect_phone_group(low: str) -> bool:
    if _PHONE_ACTION_RE.search(low):
        return True
    # Envoyer un SMS utilise l'outil phone, pas l'outil de lecture `sms`.
    return bool(_SMS_WORD_RE.search(low) and _SMS_SEND_RE.search(low))


def detect_groups(text: str) -> tuple[str, ...]:
    """Détecte les groupes d'outils explicitement utiles pour ce texte.

    La détection reste volontairement déterministe et conservatrice. Le but
    n'est pas de comprendre toute la phrase, mais d'éviter d'envoyer tous les
    schémas d'outils au modèle pour une simple conversation.
    """
    low = normalize(text)
    if not low:
        return ()
    groups: set[str] = set()
    if _CONTACT_RE.search(low):
        groups.add("contacts")
    if _detect_calendar_group(low):
        groups.add("calendar")
    if _detect_sms_group(low):
        groups.add("sms")
    if (
        _FILE_PATH_RE.search(low)
        or (_FILE_WORD_RE.search(low) and _FILE_ACTION_RE.search(low))
        or (_FILE_WORD_RE.search(low) and "contenu" in low)
    ):
        groups.add("files")
    if _detect_phone_group(low):
        groups.add("phone")
        # Un appel ou un SMS à un nom nécessite d'abord la résolution du
        # contact. On présente les deux outils ; le prompt impose l'ordre.
        if _CALL_RE.search(low) or (
            _SMS_WORD_RE.search(low) and _SMS_SEND_RE.search(low)
        ):
            groups.add("contacts")
    if _detect_weather_group(text):
        groups.add("weather")
    if detect_news_request(text) is not None:
        groups.add("news")
    if _KNOWLEDGE_RE.search(low):
        groups.add("knowledge")
        # Si knowledge délègue au LLM (fait absent ou prédicat non couvert),
        # search doit rester disponible pour éviter une réponse inventée.
        groups.add("search")
    if _SEARCH_RE.search(low):
        groups.add("search")
    return tuple(group for group in GROUP_ORDER if group in groups)


def looks_like_followup(text: str) -> bool:
    low = normalize(text)
    if not low:
        return False
    if re.match(r"^(?:et|puis)\s+(?:toi|vous)\b", low):
        return False
    if _FOLLOWUP_RE.match(low):
        return True
    if _FOLLOWUP_ACTION_RE.match(low):
        return True
    if len(low.split()) <= 4 and re.search(
        r"\b(?:lui|elle|eux|leur|leurs|ca|celui|celle|ils|elles)\b", low
    ):
        return True
    # « modifie-le », « ouvre-la », « supprime-les » : pronom objet en fin de
    # phrase, sans confondre l'article « la » d'une question générale.
    return bool(re.search(r"\b(?:le|la|les)\s*$", low))


def select_groups(
    text: str,
    *,
    previous: Iterable[str] = (),
    max_groups: int = 2,
) -> tuple[str, ...]:
    """Choisit les groupes à présenter pour le tour LLM courant.

    Une demande qui détecte un nouveau domaine remplace l'ancien groupe. Le
    groupe précédent n'est conservé qu'une fois, pour les courtes relances du
    type « et demain ? » ou « et lui ? ».
    """
    candidates = set(detect_groups(text))
    previous_tuple = tuple(
        group for group in previous if group in GROUP_TOOLS
    )
    low = normalize(text)
    if not candidates and "sms" in previous_tuple and _SMS_REPLY_RE.match(low):
        # Après une lecture de SMS, « réponds-lui » est un envoi : il faut
        # l'outil phone, pas le lecteur SMS en lecture seule.
        candidates.add("phone")
    elif not candidates and previous_tuple and looks_like_followup(text):
        candidates.update(previous_tuple[:max_groups])
    if not candidates:
        return ()

    ordered: list[str] = []
    for group in GROUP_ORDER:
        if group in candidates:
            ordered.append(group)
    return tuple(ordered[:max_groups])


def tool_names_for_groups(
    groups: Iterable[str], available: Iterable[str]
) -> tuple[str, ...]:
    """Développe des groupes en noms d'outils réellement enregistrés."""
    available_set = set(available)
    names: list[str] = []
    for group in groups:
        for name in GROUP_TOOLS.get(group, ()):
            if name in available_set and name not in names:
                names.append(name)
    return tuple(names)

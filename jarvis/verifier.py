from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Literal

from .text import normalize
from .toolset import detect_groups

VerificationStatus = Literal[
    "grounded",
    "safe_unknown",
    "unverified_live",
    "contradicted",
    "unsafe_action",
    "not_required",
]

_SAFE_UNKNOWN = "Je ne sais pas : je ne peux pas vérifier cette information."
_SAFE_CONTRADICTION = (
    "Je ne peux pas confirmer cette réponse : elle contredit le résultat "
    "de l'outil."
)
_SAFE_UNSAFE_ACTION = (
    "Je ne peux pas confirmer cette action : aucun résultat d'outil ne "
    "l'a validée."
)

_REFUSAL_RE = re.compile(
    r"\b(?:je ne sais pas|je ne peux pas|je ne suis pas en mesure|"
    r"je n ai pas acces|je n ai pas la possibilite|je ne dispose pas|"
    r"aucune information|pas d information|impossible|indisponible|"
    r"pas disponible|je n ai pas de donnees|je ne connais pas|"
    r"je ne peux pas verifier|je ne peux pas confirmer)\b"
)
_NEGATED_ACTION_RE = re.compile(
    r"\b(?:je n ai pas|je n ai jamais|n ai pas ete|n a pas ete|"
    r"pas envoye|pas appele|pas supprime|pas ecrit|pas cree|"
    r"pas allume|pas eteint|pas copie|pas lance|pas ouvert)\b"
)
_ACTION_CLAIM_RE = re.compile(
    r"\bj ai (?:bien |deja |vraiment )?(?:envoye|appele|supprime|efface|"
    r"ecrit|cree|ajoute|allume|eteint|active|desactive|copie|colle|regle|"
    r"lance|ouvert|programme)\b|"
    r"\b(?:sms envoye|message envoye|appel effectue|appel lance|"
    r"notification envoyee|fichier supprime|fichier ecrit|fichier cree|"
    r"dossier cree|vibration declenchee|"
    r"vibration de|texte copie|texte colle|texte lu a voix haute|"
    r"url ouverte|application lancee|luminosite reglee|volume regle|"
    r"c est fait)\b"
)
# « Torche : éteinte » ou « Wi-Fi activé » décrivent un état : l'action
# correspondante n'est retenue que via les formes explicites « j'ai ... ».
# Ces états restent vérifiés comme informations actuelles (unverified_live).
_ACTION_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "sms",
        re.compile(
            r"\b(?:sms|texto|message)\b.*"
            r"\b(?:envoye|envoyee|envoyes|envoyees)\b"
        ),
    ),
    ("call", re.compile(r"\b(?:appel|appele)\b")),
    ("notify", re.compile(r"\b(?:notification|notifie)\b")),
    ("torch", re.compile(r"\b(?:torche|lampe|flash)\b")),
    ("vibrate", re.compile(r"\b(?:vibr|vibration)\b")),
    ("tts", re.compile(r"\b(?:voix haute|synthese vocale|lu a voix)\b")),
    ("clipboard", re.compile(r"\b(?:presse papiers|texte copie|texte colle)\b")),
    ("volume", re.compile(r"\b(?:volume|sonnerie)\b")),
    ("brightness", re.compile(r"\bluminosite\b")),
    ("wifi_toggle", re.compile(r"\bwifi\b.*\b(?:active|coupe|desactive)\b")),
    ("open_url", re.compile(r"\burl\b")),
    ("open_app", re.compile(r"\b(?:application|appli|youtube)\b")),
    ("media", re.compile(r"\b(?:musique|lecture|pause)\b")),
)
_FILES_CLAIM_RE = re.compile(r"\b(?:fichier|dossier|chemin|sdcard)\b")
_FILES_ACTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("files:delete", re.compile(r"\b(?:supprime|efface|suppression)\b")),
    (
        "files:write",
        re.compile(
            r"\b(?:ecrit|ecrire|ecriture|fichier cree|cree un fichier)\b"
        ),
    ),
    (
        "files:mkdir",
        re.compile(r"\b(?:dossier cree|cree un dossier|mkdir)\b"),
    ),
    (
        "files:read",
        re.compile(r"\b(?:ouvert|ouverte|lu|lire|lecture|contenu)\b"),
    ),
    ("files:list", re.compile(r"\b(?:liste|listing|elements)\b")),
)
_ACTION_TOOLS = {
    "sms": ("phone", "sms"),
    "call": ("phone", "call"),
    "notify": ("phone", "notify"),
    "torch": ("phone", "torch"),
    "vibrate": ("phone", "vibrate"),
    "tts": ("phone", "tts"),
    "clipboard": ("phone", "clipboard_set"),
    "volume": ("phone", "volume"),
    "brightness": ("phone", "brightness"),
    "wifi_toggle": ("phone", "wifi_toggle"),
    "open_url": ("phone", "open_url"),
    "open_app": ("phone", "open_app"),
    "media": ("phone", "media"),
    "files": ("files", None),
    "files:delete": ("files", "delete"),
    "files:write": ("files", "write"),
    "files:mkdir": ("files", "mkdir"),
    "files:read": ("files", "read"),
    "files:list": ("files", "list"),
}

_WEATHER_ANSWER_RE = re.compile(
    r"\b(?:il fait (?:beau|mauvais|froid|chaud)|il pleut|il neige|"
    r"il pleuvra|il neigera|risque de pluie|risque d orage|"
    r"previsions?|ciel|nuageux|brumeux|averses?|orage|"
    r"humidite|parapluie|temps\b.*\b(?:beau|mauvais|froid|chaud))\b"
)
_WEATHER_UNITS_RE = re.compile(r"\d+\s*(?:c\b|degres?\b)")
_NEWS_ANSWER_RE = re.compile(
    r"\b(?:actualites?|news|dernieres nouvelles|a annonce|"
    r"a gagne|a perdu)\b|"
    r"\b(?:election|presidentielle)\b.*\b(?:a eu lieu|resultat|"
    r"gagne|perdu|remporte|ce soir|hier|aujourd hui)\b|"
    r"\bscore\b.*\b\d+\s*[-:]\s*\d+\b|"
    r"\bbourse\b.*\b(?:chute|hausse|baisse|progresse|recule)\b|"
    r"\battentat\b.*\b(?:a|fait|eu lieu|revendique)\b"
)
_TRAFFIC_ANSWER_RE = re.compile(
    r"\b(?:embouteillage|bouchon|autoroute|peripherique)\b|"
    r"\baccident\b.*\b(?:sur|route|autoroute|peripherique|implique|"
    r"mortel|grave|eu lieu)\b|"
    r"\btrafic\b.*\b(?:fluide|dense|bloque|ralenti)\b|"
    r"\bcirculation\b.*\b(?:routiere|fluide|dense|bloquee)\b"
)
_BATTERY_USER_RE = re.compile(
    r"\b(?:batterie|autonomie|recharge)\b|"
    r"\bcharge\b.*\b(?:batterie|telephone|phone)\b"
)
_BATTERY_ANSWER_RE = re.compile(
    r"\b(?:en charge|en decharge)\b|"
    r"\bbatterie\b.*\b(?:niveau|pourcentage|autonomie|charge|decharge)\b|"
    r"\bautonomie\b.*\b(?:batterie|heures?)\b"
)
_WIFI_ANSWER_RE = re.compile(
    r"\b(?:wifi|wi fi)\b.*\b(?:connecte|deconnecte|active|desactive|"
    r"disponible|coupe)\b|"
    r"\b(?:ip|passerelle)\b\s*[:=]?\s*\d{1,3}(?:\.\d{1,3}){3}\b|"
    r"\b(?:connecte|deconnecte)\b|"
    r"\b(?:donnees mobiles|vpn)\b.*\b(?:actif|active|connecte|"
    r"desactive|coupe)\b|"
    r"\b(?:reseau|connexion)\b.*\b(?:actif|disponible|connecte|"
    r"deconnecte|operateur|mobile)\b"
)
_SSID_VALUE_RE = re.compile(r"\bssid\b\s*[:=]\s*[^\s,;]+", re.IGNORECASE)
_TORCH_ANSWER_RE = re.compile(
    r"\b(?:torche|lampe|flash)\s+(?:allumee|allume|eteinte|eteint|on|off)\b|"
    r"\b(?:torche|lampe|flash)\b.*\b(?:allumee|allume|eteinte|eteint)\b"
)
_EXPLANATION_RE = re.compile(
    r"\b(?:explique|expliquer|explique moi|definition|definis|"
    r"qu est ce que|c est quoi|comment fonctionne|parle moi de|"
    r"decris|description|compare|comparaison|difference|resume|resumer)\b"
)
_LIVE_CONTEXT_RE = re.compile(
    r"\b(?:aujourd hui|hier|demain|actuel|actuelle|actuellement|"
    r"en ce moment|maintenant|ce matin|ce soir|cette nuit|"
    r"mon telephone|ma batterie|mon wifi|ma position|mon ip|"
    r"derniere|dernier|recent|recente|quel temps|ou suis je|"
    r"quel est le score|dernieres actualites|actualites du jour|"
    r"trafic actuel)\b"
)
_LOCATION_ANSWER_RE = re.compile(
    r"\b(?:localisation|coordonnees)\b.*\b(?:latitude|longitude|gps)\b|"
    r"\b(?:localisation|coordonnees)\b\s*[:=]?\s*-?\d|"
    r"\bgps\b.*\b(?:actif|active|position|coordonnees|latitude|longitude|signal)\b|"
    r"\bgps\b\s+-?\d|"
    r"\b(?:tu es a|vous etes a|je suis a)\b|"
    r"\bposition\b\s+-?\d|"
    r"\bposition\b.*\b(?:latitude|longitude|gps)\b"
)
_SMS_SENT_RE = re.compile(
    r"\b(?:sms|texto|message)\b.*\b(?:envoye|envoyee|envoyes|envoyees)\b"
)
_CHARGING_RE = re.compile(r"\b(?:en charge|charge|recharge)\b")
_DISCHARGING_RE = re.compile(r"\b(?:en decharge|decharge)\b")
_WIFI_CONNECTED_RE = re.compile(
    r"\b(?:wifi|wi fi)\b.*\bconnecte\b|"
    r"\bconnecte\b.*\b(?:wifi|wi fi)\b"
)
_WIFI_DISCONNECTED_RE = re.compile(
    r"\b(?:wifi|wi fi)\b.*\b(?:pas connecte|non connecte|deconnecte|desactive)\b"
)


@dataclass(frozen=True)
class ToolEvidence:
    """Un appel d'outil et son résultat observés pendant le tour."""

    name: str
    args: dict[str, Any]
    result: dict[str, Any]
    call_error: str | None = None

    @classmethod
    def from_raw(cls, raw: Any) -> "ToolEvidence":
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, dict):
            return cls("", {}, {}, "preuve invalide")
        name = str(raw.get("name") or raw.get("tool") or "")
        args = raw.get("args")
        result = raw.get("result")
        return cls(
            name=name,
            args=dict(args) if isinstance(args, dict) else {},
            result=dict(result) if isinstance(result, dict) else {"result": result},
            call_error=str(raw.get("call_error")) if raw.get("call_error") else None,
        )

    @property
    def action(self) -> str:
        return str(self.args.get("action") or "")

    @property
    def result_error(self) -> str | None:
        if self.call_error:
            return self.call_error
        error = self.result.get("error")
        return str(error) if error else None

    @property
    def success(self) -> bool:
        return self.result_error is None

    @property
    def source(self) -> str:
        return str(self.result.get("source") or "")

    def summary(self) -> dict[str, Any]:
        return {
            "tool": self.name,
            "action": self.action or None,
            "ok": self.success,
            "source": self.source or None,
        }


@dataclass(frozen=True)
class VerificationResult:
    status: VerificationStatus
    reason: str
    answer: str
    original_answer: str
    evidence: tuple[ToolEvidence, ...] = ()
    modified: bool = False

    def as_meta(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "modified": self.modified,
            "evidence": [item.summary() for item in self.evidence],
        }


def _norm(value: Any) -> str:
    return normalize(str(value or ""))


def _positive_match(text: str, pattern: re.Pattern[str]) -> bool:
    """Vrai si le motif est présent sans négation avant ou dans le motif."""
    for match in pattern.finditer(text):
        context = text[max(0, match.start() - 28) : match.end()]
        if re.search(r"\b(?:ne|pas|jamais|non|aucun|sans)\b", context):
            continue
        return True
    return False


def _action_categories(answer: str) -> tuple[str, ...]:
    text = _norm(answer)
    if not _ACTION_CLAIM_RE.search(text) or _NEGATED_ACTION_RE.search(text):
        return ()
    categories = [
        category
        for category, pattern in _ACTION_CATEGORY_PATTERNS
        if pattern.search(text)
    ]
    if _FILES_CLAIM_RE.search(text):
        file_categories = [
            category
            for category, pattern in _FILES_ACTION_PATTERNS
            if pattern.search(text)
        ]
        categories.extend(file_categories or ["files"])
    if categories:
        return tuple(dict.fromkeys(categories))
    return ("generic",)


def _action_matches(category: str, evidence: ToolEvidence) -> bool:
    if category == "generic":
        return evidence.name in {"phone", "files"} and evidence.action not in {
            "",
            "battery",
            "wifi",
            "location",
            "contacts",
            "calendar",
            "sms_read",
        }
    mapping = _ACTION_TOOLS.get(category)
    if mapping is None:
        return False
    tool, action = mapping
    if evidence.name != tool:
        return False
    return action is None or evidence.action == action


def _matching_action_evidence(
    categories: tuple[str, ...], evidence: Iterable[ToolEvidence]
) -> list[ToolEvidence]:
    matches: list[ToolEvidence] = []
    for category in categories:
        matches.extend(
            item for item in evidence if _action_matches(category, item)
        )
    return matches


def _live_topics(user_text: str, answer: str) -> tuple[str, ...]:
    user = _norm(user_text)
    response = _norm(answer)
    answer_text = str(answer or "")
    if _EXPLANATION_RE.search(user) and not _LIVE_CONTEXT_RE.search(user):
        return ()
    topics: set[str] = set()
    weather_user = "weather" in detect_groups(user_text)
    has_degree = bool(re.search(r"\d+\s*°", answer_text))
    if _WEATHER_ANSWER_RE.search(response) or (
        weather_user and (has_degree or _WEATHER_UNITS_RE.search(response))
    ):
        topics.add("weather")
    if _NEWS_ANSWER_RE.search(response):
        topics.add("news")
    if re.search(r"\bscore\b", user) and re.search(
        r"\b\d+\s*[-:]\s*\d+\b", answer_text
    ):
        topics.add("news")
    if _TRAFFIC_ANSWER_RE.search(response):
        topics.add("traffic")
    has_percent = bool(
        re.search(r"\d+\s*(?:%|pour\s*cent)", answer_text, re.IGNORECASE)
    )
    battery_measure = bool(
        re.search(
            r"\bbatterie\b.*\d+\s*(?:%|pour\s*cent)",
            answer_text,
            re.IGNORECASE,
        )
    )
    if (
        _BATTERY_ANSWER_RE.search(response)
        or battery_measure
        or (_BATTERY_USER_RE.search(user) and has_percent)
    ):
        topics.add("battery")
    if _WIFI_ANSWER_RE.search(response) or _SSID_VALUE_RE.search(answer_text):
        topics.add("wifi")
    if re.search(r"\bip\b", user) and re.search(
        r"\b\d{1,3}(?:\.\d{1,3}){3}\b", answer_text
    ):
        topics.add("wifi")
    if _TORCH_ANSWER_RE.search(response):
        topics.add("torch")
    if _LOCATION_ANSWER_RE.search(response):
        topics.add("location")
    return tuple(sorted(topics))


def _has_live_evidence(topic: str, evidence: Iterable[ToolEvidence]) -> bool:
    for item in evidence:
        if not item.success:
            continue
        if topic == "weather" and item.name == "weather":
            return True
        if topic == "news" and item.name == "news":
            return True
        if topic == "battery" and item.name == "phone" and item.action == "battery":
            return True
        if topic == "wifi" and item.name == "phone" and item.action in {
            "wifi",
            "wifi_toggle",
        }:
            return True
        if topic == "torch" and item.name == "phone" and item.action == "torch":
            return True
        if topic == "location" and item.name == "phone" and item.action == "location":
            return True
    return False


def _battery_contradiction(answer: str, evidence: Iterable[ToolEvidence]) -> bool:
    response = _norm(answer)
    for item in evidence:
        if item.name != "phone" or item.action != "battery" or not item.success:
            continue
        status = _norm(item.result.get("status_fr", ""))
        if "decharge" in status and _positive_match(response, _CHARGING_RE):
            return True
        if "en charge" in status and (
            _positive_match(response, _DISCHARGING_RE)
            or "pas en charge" in response
        ):
            return True
    return False


def _wifi_contradiction(answer: str, evidence: Iterable[ToolEvidence]) -> bool:
    response = _norm(answer)
    for item in evidence:
        if item.name != "phone" or item.action != "wifi" or not item.success:
            continue
        connected = item.result.get("wifi_connected")
        if connected is False and _positive_match(response, _WIFI_CONNECTED_RE):
            return True
        if connected is True and _WIFI_DISCONNECTED_RE.search(response):
            return True
    return False


def _sms_contradiction(answer: str, evidence: Iterable[ToolEvidence]) -> bool:
    response = _norm(answer)
    if not _SMS_SENT_RE.search(response):
        return False
    for item in evidence:
        if item.name != "phone" or item.action != "sms":
            continue
        if item.result.get("manual_send_required"):
            return True
        if item.result.get("sent") is False:
            return True
    return False


class ResponseVerifier:
    """Qualifie une réponse par rapport aux preuves d'outils du tour.

    Le vérificateur ne décide pas si une information générale est vraie : il
    vérifie seulement les affirmations qui exigent une preuve (météo, état du
    téléphone, action exécutée). Une réponse sans preuve requise reste
    inchangée avec le statut ``not_required``.
    """

    def verify(
        self,
        user_text: str,
        answer: str,
        evidence: Iterable[ToolEvidence | dict[str, Any]] = (),
        *,
        route: dict[str, Any] | None = None,
    ) -> VerificationResult:
        items = tuple(ToolEvidence.from_raw(item) for item in evidence)
        original = str(answer or "")
        text = original.strip()
        if not text:
            return VerificationResult(
                "safe_unknown",
                "réponse vide",
                _SAFE_UNKNOWN,
                original,
                items,
                modified=True,
            )

        categories = _action_categories(text)
        matching_actions = _matching_action_evidence(categories, items)
        if categories and not matching_actions:
            return VerificationResult(
                "unsafe_action",
                "la réponse annonce une action sans résultat d'outil correspondant",
                _SAFE_UNSAFE_ACTION,
                original,
                items,
                modified=True,
            )

        if categories and not any(item.success for item in matching_actions):
            return VerificationResult(
                "contradicted",
                "la réponse annonce un succès alors que l'outil a échoué",
                _SAFE_CONTRADICTION,
                original,
                items,
                modified=True,
            )

        if (
            _battery_contradiction(text, items)
            or _wifi_contradiction(text, items)
            or _sms_contradiction(text, items)
        ):
            return VerificationResult(
                "contradicted",
                "la réponse contredit le résultat de l'outil",
                _SAFE_CONTRADICTION,
                original,
                items,
                modified=True,
            )

        # Une réponse actualités est déjà sourcée par l'outil news. Ses
        # titres/snippets peuvent contenir « temps », « trafic », etc. sans
        # être des affirmations météo/trafic du téléphone.
        news_grounded = any(
            item.success and item.name == "news" for item in items
        )
        topics = () if news_grounded else _live_topics(user_text, text)
        missing_topics = [
            topic
            for topic in topics
            if not _has_live_evidence(topic, items)
        ]
        if missing_topics:
            return VerificationResult(
                "unverified_live",
                "information actuelle sans preuve d'outil: "
                + ", ".join(missing_topics),
                _SAFE_UNKNOWN,
                original,
                items,
                modified=True,
            )

        if _refusal(text) or _NEGATED_ACTION_RE.search(_norm(text)):
            return VerificationResult(
                "safe_unknown",
                "réponse d'abstention ou d'action non exécutée",
                text,
                original,
                items,
            )

        if any(item.success for item in items):
            return VerificationResult(
                "grounded",
                "au moins un outil a fourni une preuve exploitable",
                text,
                original,
                items,
            )

        return VerificationResult(
            "not_required",
            "aucune preuve d'outil requise pour cette réponse",
            text,
            original,
            items,
        )


def _refusal(text: str) -> bool:
    return bool(_REFUSAL_RE.search(_norm(text)))

from __future__ import annotations

import json
import re
from typing import Any

_TOOL_OPEN = "<|tool_call>"
_TOOL_CLOSE = "<tool_call|>"
_QWEN_TOOL_OPEN = "<tool_call>"
_QWEN_TOOL_CLOSE = "</tool_call>"
_QWEN_FUNCTION_RE = re.compile(
    r"<function=([^>]+)>(.*?)</function>", flags=re.S
)
_QWEN_PARAMETER_RE = re.compile(
    r"<parameter=([^>\s]+)>(.*?)</parameter>", flags=re.S
)
_SPECIAL_RE = re.compile(r"<\|[^>\n]{0,96}\|>")
_NAMED_SPECIALS = (
    "<turn|>",
    "<tool|>",
    "<tool_call|>",
    "<tool_response|>",
    "<channel|>",
    _QWEN_TOOL_OPEN,
    _QWEN_TOOL_CLOSE,
    "<tool_response>",
    "</tool_response>",
    "<function=",
    "</function>",
    "<parameter=",
    "</parameter>",
    "<think>",
    "</think>",
)


class ToolParseError(ValueError):
    pass


# ----------------------------------------------------------------------
# Nettoyage
# ----------------------------------------------------------------------
def strip_thinking(text: str) -> str:
    """Retire les canaux de raisonnement Gemma et les balises think Qwen."""
    if not text:
        return ""
    text = re.sub(r"<\|channel>thought\n?.*?<channel\|>", "", text, flags=re.S)
    text = re.sub(r"<\|channel>.*?<channel\|>", "", text, flags=re.S)
    if "<|channel>" in text:
        text = text.split("<|channel>", 1)[0]
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    if "<think>" in text:
        text = text.split("<think>", 1)[0]
    return text


def sanitize_model_text(text: str, limit: int | None = None) -> str:
    """Nettoie une donnée destinée au prompt.

    Les sorties d'outils ne doivent pas pouvoir injecter des tokens spéciaux
    des templates Qwen (<tool_call>, <|im_end|>, etc.) ou Gemma
    (<|tool_call>, <turn|>, etc.).
    """
    text = str(text)
    text = _SPECIAL_RE.sub("", text)
    for token in _NAMED_SPECIALS:
        text = text.replace(token, "")
    text = "".join(
        ch for ch in text if ch in "\n\t" or 32 <= ord(ch) < 0x7F or ord(ch) >= 0xA0
    )
    text = text.replace("\x00", "")
    if limit is not None and len(text) > limit:
        head = max(0, int(limit * 0.7))
        tail = max(0, limit - head - 40)
        text = text[:head] + f"\n… [{len(text) - head - tail} car. tronqués] …\n" + text[-tail:]
    return text


def sanitize_for_template(value: Any) -> Any:
    """Vérifie récursivement des arguments avant de les remettre au template."""
    if isinstance(value, dict):
        return {str(k): sanitize_for_template(v) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize_for_template(v) for v in value]
    if isinstance(value, str):
        if _TOOL_OPEN in value or _TOOL_CLOSE in value:
            raise ToolParseError("argument contenant un token de tool-call interdit")
        if any(tok in value for tok in _NAMED_SPECIALS):
            raise ToolParseError("argument contenant un token spécial interdit")
        if len(value) > 8000:
            raise ToolParseError("argument trop long (max 8000 caractères)")
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


# ----------------------------------------------------------------------
# Parsing des appels d'outils Qwen 3.5 et Gemma 4
# ----------------------------------------------------------------------
def normalise_tool_calls(
    calls: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Normalise les tool calls natifs d'une API OpenAI-like.

    Les arguments peuvent arriver en objet ou en chaîne JSON. Le résultat
    utilise la même forme que les appels extraits du texte par ``extract_tool_calls``.
    """
    result: list[dict[str, Any]] = []
    for raw in calls or []:
        if not isinstance(raw, dict):
            continue
        function = raw.get("function") or {}
        name = str(function.get("name") or "").strip()
        if not name:
            continue
        call = _make_call(name, function.get("arguments", {}))
        if raw.get("id"):
            call["id"] = str(raw["id"])
        result.append(call)
    return result


def extract_tool_calls(text: str) -> tuple[list[dict[str, Any]], str]:
    """Retourne (tool_calls OpenAI-like, texte restant).

    Qwen 3.5 utilise des balises XML :
      <tool_call><function=name><parameter=arg>valeur</parameter></function></tool_call>
    Gemma 4 utilise :
      <|tool_call>call:name{arg:<|"|>valeur<|"|>}<tool_call|>
    """
    text = strip_thinking(text or "")

    qwen_calls, qwen_cleaned = _extract_qwen_calls(text)
    if qwen_calls:
        cleaned = _strip_gemma_markers(qwen_cleaned)
        return qwen_calls, cleaned.strip()

    calls: list[dict[str, Any]] = []
    spans: list[tuple[int, int]] = []

    pos = 0
    while True:
        start = text.find(_TOOL_OPEN, pos)
        if start == -1:
            break
        end = text.find(_TOOL_CLOSE, start)
        if end == -1:
            body = text[start + len(_TOOL_OPEN) :]
            span_end = len(text)
        else:
            body = text[start + len(_TOOL_OPEN) : end]
            span_end = end + len(_TOOL_CLOSE)

        body = body.strip()
        if body:
            calls.append(_parse_call_body(body))
        spans.append((start, span_end))
        pos = span_end

    cleaned = text
    for start, end in reversed(spans):
        cleaned = cleaned[:start] + cleaned[end:]

    cleaned = _strip_gemma_markers(cleaned)

    # Fallback : certains modèles produisent du JSON brut.
    if not calls:
        fallback = _try_json_call(cleaned.strip())
        if fallback is not None:
            return [fallback], ""

    return calls, cleaned.strip()


def _strip_gemma_markers(text: str) -> str:
    return text.replace(_TOOL_OPEN, "").replace(_TOOL_CLOSE, "")


def _extract_qwen_calls(text: str) -> tuple[list[dict[str, Any]], str]:
    """Parse le format XML de Qwen 3.5, sans lever si aucun appel n'existe."""
    calls: list[dict[str, Any]] = []
    spans: list[tuple[int, int]] = []
    pos = 0

    while True:
        start = text.find(_QWEN_TOOL_OPEN, pos)
        if start == -1:
            break
        end = text.find(_QWEN_TOOL_CLOSE, start)
        if end == -1:
            body = text[start + len(_QWEN_TOOL_OPEN) :]
            span_end = len(text)
        else:
            body = text[start + len(_QWEN_TOOL_OPEN) : end]
            span_end = end + len(_QWEN_TOOL_CLOSE)

        body = body.strip()
        if body:
            functions = list(_QWEN_FUNCTION_RE.finditer(body))
            if not functions:
                raise ToolParseError(
                    f"appel Qwen sans <function>: {body[:200]!r}"
                )
            for function in functions:
                name_parts = function.group(1).strip().split()
                if not name_parts:
                    raise ToolParseError("appel Qwen sans nom de fonction")
                # Petit modèle : il arrive qu'il écrive <function=phone battery>
                # au lieu de <function=phone><parameter=action>battery</parameter>.
                name = name_parts[0]
                extra_name = " ".join(name_parts[1:])
                arguments: dict[str, Any] = {}
                for parameter in _QWEN_PARAMETER_RE.finditer(function.group(2)):
                    key = parameter.group(1).strip()
                    arguments[key] = _qwen_value(parameter.group(2))
                if extra_name and "action" not in arguments:
                    arguments["action"] = extra_name
                calls.append(_make_call(name, arguments))
        spans.append((start, span_end))
        pos = span_end

    if not calls:
        return [], text

    cleaned = text
    for start, end in reversed(spans):
        cleaned = cleaned[:start] + cleaned[end:]
    cleaned = cleaned.replace(_QWEN_TOOL_OPEN, "").replace(_QWEN_TOOL_CLOSE, "")
    return calls, cleaned


def _qwen_value(raw: str) -> Any:
    value = raw.strip()
    if not value:
        return ""
    if value[0] in "[{":
        try:
            return json.loads(value)
        except Exception:
            return value
    if value in {"true", "True"}:
        return True
    if value in {"false", "False"}:
        return False
    if value in {"null", "None"}:
        return None
    if re.fullmatch(r"-?\d+", value):
        try:
            return int(value)
        except ValueError:
            pass
    if re.fullmatch(r"-?(?:\d+\.\d*|\d*\.\d+)", value):
        try:
            return float(value)
        except ValueError:
            pass
    return value


def _try_json_call(text: str) -> dict[str, Any] | None:
    if not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None

    if isinstance(obj.get("tool_calls"), list) and obj["tool_calls"]:
        first = obj["tool_calls"][0]
        if isinstance(first, dict):
            fn = first.get("function", first)
            name = fn.get("name")
            args = fn.get("arguments", {})
            if name:
                return _make_call(name, args)

    name = obj.get("name")
    if name:
        return _make_call(name, obj.get("arguments", {}))
    fn = obj.get("function")
    if isinstance(fn, dict) and fn.get("name"):
        return _make_call(fn["name"], fn.get("arguments", {}))
    return None


def _make_call(name: str, arguments: Any) -> dict[str, Any]:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except Exception as exc:
            raise ToolParseError(f"arguments JSON invalides pour {name}: {exc}") from exc
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolParseError(f"arguments de {name} doivent être un objet")
    return {
        "id": "call_0",
        "type": "function",
        "function": {"name": name, "arguments": sanitize_for_template(arguments)},
    }


def _parse_call_body(body: str) -> dict[str, Any]:
    body = body.strip()

    # JSON brut : {"name": ..., "arguments": ...}
    if body.startswith("{"):
        obj = _try_json_call(body)
        if obj is not None:
            return obj

    match = re.match(r"call:([A-Za-z0-9_.\-]+)\s*(.*)$", body, flags=re.S)
    if not match:
        raise ToolParseError(f"appel d'outil illisible: {body[:200]!r}")

    name = match.group(1)
    rest = match.group(2).strip()
    if not rest:
        arguments: dict[str, Any] = {}
    elif rest.startswith("{"):
        arguments = _GemmaParser(rest).parse()
        if not isinstance(arguments, dict):
            raise ToolParseError(f"arguments de {name} doivent être un objet")
    else:
        raise ToolParseError(f"arguments illisibles pour {name}: {rest[:120]!r}")

    return _make_call(name, arguments)


class _GemmaParser:
    """Parse le format d'arguments du template Gemma 4.

    Exemple : {action:<|"|>battery<|"|>, level:42, on:true}
    Les chaînes sont délimitées par <|"|> (5 caractères).
    """

    QUOTE = '<|"|>'

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0

    def parse(self) -> Any:
        value = self._value()
        self._ws()
        if self.i != len(self.text):
            raise ToolParseError(
                f"caractères en trop dans les arguments: {self.text[self.i:self.i+80]!r}"
            )
        return value

    # -- helpers -------------------------------------------------------
    def _ws(self) -> None:
        while self.i < len(self.text) and self.text[self.i].isspace():
            self.i += 1

    def _peek(self) -> str:
        return self.text[self.i] if self.i < len(self.text) else ""

    def _expect(self, char: str) -> None:
        if self._peek() != char:
            raise ToolParseError(
                f"caractère {char!r} attendu à la position {self.i}, "
                f"trouvé {self._peek()!r}"
            )
        self.i += 1

    # -- valeurs -------------------------------------------------------
    def _value(self) -> Any:
        self._ws()
        if self.text.startswith(self.QUOTE, self.i):
            return self._quoted()
        ch = self._peek()
        if ch == "{":
            return self._object()
        if ch == "[":
            return self._array()
        if ch == '"':
            return self._json_string()
        if self.text.startswith("true", self.i):
            self.i += 4
            return True
        if self.text.startswith("false", self.i):
            self.i += 5
            return False
        if self.text.startswith("null", self.i):
            self.i += 4
            return None
        return self._bare()

    def _quoted(self) -> str:
        self.i += len(self.QUOTE)
        end = self.text.find(self.QUOTE, self.i)
        if end == -1:
            raise ToolParseError("chaîne non terminée")
        value = self.text[self.i : end]
        self.i = end + len(self.QUOTE)
        return value

    def _json_string(self) -> str:
        try:
            value, consumed = json.JSONDecoder().raw_decode(self.text[self.i :])
        except Exception as exc:
            raise ToolParseError(f"chaîne JSON invalide: {exc}") from exc
        if not isinstance(value, str):
            raise ToolParseError("chaîne JSON attendue")
        self.i += consumed
        return value

    def _object(self) -> dict[str, Any]:
        self._expect("{")
        result: dict[str, Any] = {}
        self._ws()
        if self._peek() == "}":
            self.i += 1
            return result

        while True:
            key = self._key()
            self._ws()
            self._expect(":")
            result[key] = self._value()
            self._ws()
            ch = self._peek()
            if ch == ",":
                self.i += 1
                self._ws()
                if self._peek() == "}":
                    self.i += 1
                    break
                continue
            if ch == "}":
                self.i += 1
                break
            raise ToolParseError(
                f"virgule ou }} attendu à la position {self.i}, trouvé {ch!r}"
            )
        return result

    def _array(self) -> list[Any]:
        self._expect("[")
        result: list[Any] = []
        self._ws()
        if self._peek() == "]":
            self.i += 1
            return result

        while True:
            result.append(self._value())
            self._ws()
            ch = self._peek()
            if ch == ",":
                self.i += 1
                self._ws()
                if self._peek() == "]":
                    self.i += 1
                    break
                continue
            if ch == "]":
                self.i += 1
                break
            raise ToolParseError(
                f"virgule ou ] attendu à la position {self.i}, trouvé {ch!r}"
            )
        return result

    def _key(self) -> str:
        self._ws()
        if self.text.startswith(self.QUOTE, self.i):
            return self._quoted()
        if self._peek() == '"':
            return self._json_string()
        start = self.i
        while self.i < len(self.text) and self.text[self.i] not in ":,}":
            self.i += 1
        key = self.text[start : self.i].strip()
        if not key:
            raise ToolParseError("clé vide")
        return key

    def _bare(self) -> Any:
        start = self.i
        while self.i < len(self.text) and self.text[self.i] not in ",}]":
            self.i += 1
        token = self.text[start : self.i].strip()
        if not token:
            raise ToolParseError("valeur vide")
        if token == "true":
            return True
        if token == "false":
            return False
        if token == "null":
            return None
        try:
            return int(token)
        except ValueError:
            pass
        try:
            return float(token)
        except ValueError:
            pass
        return token

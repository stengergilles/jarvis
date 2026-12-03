from __future__ import annotations

import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent


def main() -> int:
    payload = json.loads((BASE / "facts.json").read_text(encoding="utf-8"))
    facts = payload["facts"]
    corrected_sections = 0
    corrected_approximations = 0

    for fact in facts:
        source = fact.setdefault("source", {})
        original = str(source.get("section") or "")
        if original != "Introduction":
            source["llm_section"] = original
            source["section"] = "Introduction"
            source["section_corrected"] = True
            corrected_sections += 1

        quote = str(source.get("quote") or "")
        qualifiers = fact.setdefault("qualifiers", {})
        if re.search(r"\b(quelque|environ|près de|plus de|moins de)\b", quote, re.IGNORECASE):
            if not any(key in qualifiers for key in ("approximate", "approx", "estimation")):
                qualifiers["approximate"] = True
                corrected_approximations += 1

    payload["postprocessed"] = {
        "corrected_sections": corrected_sections,
        "corrected_approximations": corrected_approximations,
    }
    (BASE / "facts.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "facts": len(facts),
                "corrected_sections": corrected_sections,
                "corrected_approximations": corrected_approximations,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

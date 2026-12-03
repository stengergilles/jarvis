from __future__ import annotations

import json
from pathlib import Path

from schema import normalize_relations

BASE = Path(__file__).resolve().parent
base = json.loads((BASE / "relations_claim_context_v4.json").read_text(encoding="utf-8"))["relations"]
new = json.loads((BASE / "mcp_output" / "schema_global_discovery_normalized.json").read_text(encoding="utf-8"))["relations"]

# Normalize both so scope relations such as metropolitan_population
# collapse into population + scope.
merged = normalize_relations(base + new)
for relation in merged:
    relation["origin"] = "global_discovery_candidate"
for index, relation in enumerate(merged, start=1):
    relation["id"] = f"r{index:03d}"

payload = {"version": 1, "language": "en", "article": "Paris", "revid": 1387264909, "relations": merged}
(BASE / "relations_claim_context_v5.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
print(json.dumps({"relation_count": len(merged), "names": [r["name"] for r in merged]}, ensure_ascii=False, indent=2))

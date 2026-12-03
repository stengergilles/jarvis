from __future__ import annotations

import json

from factbase import migrate_paris_v10


def main() -> int:
    bundle = migrate_paris_v10()
    print(
        json.dumps(
            {
                "document_id": bundle.document_id,
                "subject": bundle.subject,
                "facts": len(bundle.facts),
                "relations": len(bundle.relations),
                "contracts": len(bundle.contracts),
                "fact_id_example": bundle.facts[0]["id"] if bundle.facts else None,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Bounded, local-only choice history, separate from the data snapshot and release."""

import json
from pathlib import Path

from backend import MAX_PICKS
from backend.preferences import _replace

LIMIT = 10


class SelectionHistory:
    def __init__(self, profile: Path):
        self.path = profile / "records" / "augments.json"

    def entries(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_bytes())
        except (ValueError, OSError):
            return []
        if not isinstance(data, list):
            return []
        return [
            row
            for row in data[:LIMIT]
            if isinstance(row, dict)
            and all(isinstance(row.get(k), str) for k in ("key", "date", "hero"))
            and isinstance(row.get("cards"), list)
            and all(isinstance(k, str) for k in row["cards"])
        ]

    def update(self, item):
        entries = [row for row in self.entries() if row["key"] != item["key"]]
        if item["cards"]:
            entries.insert(0, item)
        _replace(
            self.path, (json.dumps(entries[:LIMIT], ensure_ascii=False, indent=2) + "\n").encode()
        )

    def view(self, db):
        return [
            {
                "date": row["date"][:16],
                "hero": db["champions"][row["hero"]]["name"],
                "cards": [
                    db["augments"][k]["name"]
                    for k in row["cards"][:MAX_PICKS]
                    if k in db["augments"]
                ],
            }
            for row in self.entries()
            if row["hero"] in db["champions"]
        ]

    def clear(self):
        self.path.unlink(missing_ok=True)

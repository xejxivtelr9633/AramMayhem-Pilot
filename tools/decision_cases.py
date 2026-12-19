"""Make private Rust Anything inputs from local rules and offline fixtures only.

Never commit the output. No game clients, user profiles or recordings are read.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

from backend.data_sync import load_db
from backend.engine import decisions
from backend.engine.build_engine import BuildEngine
from backend.engine.execution import Execution, Table
from backend.engine.offer_advisor import OfferAdvisor
from tests.test_build_engine import match

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / ".build" / "rust-anything" / "inputs.jsonl"


def games(engine, count=520):
    """Cycle every threat, own purchases, style locks and the four tier pools."""
    cases = list(json.loads((ROOT / "tests/fixtures/build_cases.json").read_bytes()).values())
    rng = random.Random(1966)
    heroes = list(engine.db["champions"].values())
    cards = sorted(set(engine.db["augments"]) - set(engine.db["excluded_augments"]))
    gear = sorted(engine.available)
    for i in range(count):
        case = cases[i % len(cases)]
        hero = heroes[i % len(heroes)]["alias"] if i >= len(cases) else case["champion"]
        cid = engine.champions.resolve(hero)
        styles = engine.styles.choices[cid]
        owned = rng.sample(gear, rng.randrange(7))
        items = ([], ["3031", "3006"], ["3084"], ["6664", "3118"], ["3153", "1052"], owned)
        selected = (
            [],
            ["3081"],
            ["1048", "1336"],
            ["1004", "1037", "1319"],
            ["1029", "1225", "3058"],
            rng.sample(cards, rng.randrange(5)),
        )
        live = match({**case, "champion": hero}, items[(i // 4 + i) % len(items)])
        if i % 9 == 8:
            live["allPlayers"] = live["allPlayers"][: 1 + rng.randrange(6)]
            for player in live["allPlayers"][1:]:
                player.update(level=rng.randint(1, 18), scores={"kills": rng.randrange(25)})
        yield (
            live,
            selected[(i + i // 5) % len(selected)],
            ("high", "mid", "casual", "all")[i % 4],
            rng.choice(styles) if styles and i % 3 else "auto",
        )


def write_inputs(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    with path.open("w", encoding="utf-8", newline="\n") as stream:

        def emit(fn, *args):
            counts[fn] += 1
            print(
                json.dumps(
                    {"fn": fn, "args": args},
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ),
                file=stream,
            )

        class Recording(Execution):
            def call(self, function, *args):
                values = [v.source if isinstance(v, Table) else v for v in args]
                emit(function.__name__, *values)
                return function(*values)

        engine = BuildEngine(load_db(), use_rust=False)
        engine.execution = engine.threats.execution = engine.styles.execution = Recording(False)
        advisor = OfferAdvisor(engine)
        for live, selected, tier, style in games(engine):
            plan = engine.evaluate(live, selected, tier, style)
            advisor.rank(
                plan["champion"], tier, plan["style"], selected, plan["purchases"], plan["threat"]
            )
        for other in (
            [{"level": 10, "scores": {"kills": 5}}, {"level": 12}],
            [{"level": 12, "scores": {"kills": 8, "deaths": 5, "assists": 2}}, {"level": 10}],
            [{"items": [{"itemID": -1, "price": 500}]}],
            [],
        ):
            engine.threats.evaluate(other)
        for locked in ("auto", "first", "unknown"):
            routes = [{"id": k, "anchors": ["7"], "signals": ["10"]} for k in ("first", "second")]
            emit(decisions.choose.__name__, routes, ["7"], ["10"], locked)
        # A 3.11 left-to-right sum is just above 88.5 here. The 3.12+ sum is exact.
        edge = [
            {
                "id": str(i),
                "name": "测试",
                "level": 10,
                "kda": [0, 0, 0],
                "prior": 0.5,
                "heal": i < 3,
                "shield": False,
                "tank": False,
                "items": [[price, []]],
            }
            for i, price in enumerate([6900, 6700, 2000, 14950, 14950])
        ]
        emit("assess", edge)
        emit(
            "assess",
            [
                {**row, "items": [[price, []]]}
                for row, price in zip(edge, [2700, 3100, 350, 6200, 6150], strict=True)
            ],
        )
        for price in (-710, 9007199254740993, 500.0):
            emit("assess", [{**edge[0], "level": 1, "items": [[price, []]]}])
        emit("assess", [{k: v for k, v in edge[0].items() if k != "id"}])
        emit("assess", [{"kda": [0, 0, 0]}])
        emit("choose", [{"id": "a", "anchors": []}], [], [], "a")
        emit("plan", {"bias": []}, {"core": []}, [], [], [])
        emit("rank", {"cards": {}}, [], {"role": "mage"})
        for name, args in (
            ("assess", [[{}]]),
            ("choose", [[{}], [], [], "auto"]),
            ("plan", [{}, {}, [], [], []]),
            ("rank", [{}, [], {}]),
        ):
            emit(name, *args)
    return dict(counts)


if __name__ == "__main__":
    print(write_inputs(INPUTS))

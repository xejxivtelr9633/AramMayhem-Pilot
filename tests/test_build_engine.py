import time

import pytest

from backend.engine.build_engine import BuildEngine, fed_weight
from backend.engine.threats import player_and_teams


@pytest.fixture(scope="module")
def engine(db):
    return BuildEngine(db)


def inventory(keys):
    return [{"itemID": key, "slot": n} for n, key in enumerate(keys)]


def match(case, own=()):
    enemies = [
        {
            "rawChampionName": f"game_character_displayname_{name}",
            "team": "CHAOS",
            "level": level,
            "scores": {"kills": k, "deaths": d, "assists": a},
            "items": inventory(keys),
        }
        for name, k, d, a, level, keys in case["enemies"]
    ]
    player = {
        "summonerName": "自己",
        "team": "ORDER",
        "championName": case["champion"],
        "items": inventory(own),
        "level": 11,
    }
    return {"activePlayer": {"summonerName": "自己"}, "allPlayers": [player, *enemies]}


@pytest.fixture
def cases(fixture_json):
    return fixture_json("build_cases.json")


def ids(plan):
    return [r["id"] for r in plan["slots"]]


def test_fed_weight_and_exact_alert_boundary(engine, cases):
    assert fed_weight({"scores": {"kills": 100}}, 5) == 1.8
    assert fed_weight({"scores": {"deaths": 100}}, 5) == 0.6
    enemy = {"level": 12, "scores": {"kills": 8, "deaths": 5, "assists": 2}}
    assert fed_weight(enemy, 11) == pytest.approx(1.35)
    threat = engine.threats.evaluate([enemy, {"level": 10}])
    assert len(threat["fed_alerts"]) == 1
    # 1 + .08 * 5 - .05 used to round just below 1.35 on this path.
    enemy = {"level": 10, "scores": {"kills": 5}}
    assert fed_weight(enemy, 11) == 1.35
    assert engine.threats.evaluate([enemy, {"level": 12}])["enemies"][0]["fed"]
    assert not engine.threats.evaluate([enemy, {"level": 13}])["enemies"][0]["fed"]


@pytest.mark.parametrize(
    "case,kind,item",
    [
        ("ap", "ap", "2504"),
        ("heal", "heal", "3033"),
        ("crit", "crit", "3143"),
        ("shield", "shield", "6695"),
        ("tank", "tank", "6653"),
    ],
)
def test_counters_by_role(case, kind, item, engine, cases):
    result = engine.evaluate(match(cases[case]))
    assert len(set(ids(result))) == 6
    assert item in ids(result)[2:]
    assert any(r["id"] == item and r["counter"] == kind and r["reason"] for r in result["slots"])
    threat = result["threat"]
    assert threat["ratio_ad"] == pytest.approx(
        threat["threat_ad"] / (threat["threat_ad"] + threat["threat_ap"]), abs=1e-5
    )
    assert all(0 <= score <= 100 for score in threat["scores"].values())
    if case == "ap":
        assert threat["ratio_ad"] < 0.35
        assert threat["fed_alerts"][0]["name"] == "拉克丝"
    if case == "crit":
        assert len(threat["fed_alerts"]) == 2


def test_inventory_gold_changes_balance(engine, cases):
    enemy = {"championName": "拉克丝", "level": 11, "items": []}
    adc = {"championName": "金克丝", "level": 11, "items": []}
    before = engine.threats.evaluate([enemy, adc])["ratio_ad"]
    adc["items"] = inventory([3031, 3032, 3036])
    after = engine.threats.evaluate([enemy, adc])["ratio_ad"]
    assert after > before
    adc["scores"] = {"kills": 10}
    assert engine.threats.evaluate([enemy, adc])["ratio_ad"] > after


def test_destiny_crit_and_required_core(engine, cases, db):
    case = cases["destiny"]
    live = match(case)
    normal = engine.evaluate(live)
    destiny = engine.evaluate(live, case["selected"])
    expected = db["hero_augment_items"]["222"]["3081"]["items"][0]["item"]
    assert ids(normal)[:2] == db["core_builds"]["222"][0]["items"][:2]
    assert ids(destiny)[0] == expected != ids(normal)[0]
    assert "命运之武器" in destiny["slots"][0]["reason"]
    actual = engine.evaluate(match(case, [3031]), [3081])
    assert ids(actual)[0] == "3031" and actual["slots"][0]["owned"]
    for aid in ("1048", "1336"):
        crit = engine.evaluate(live, [aid])
        assert ids(crit)[0] == "3031" and crit["slots"][0]["locked"]
    mage = engine.evaluate(match({**case, "champion": "Lux"}), [1156])
    assert ids(mage)[:2] == ["3089", "3157"]
    assert (
        engine.evaluate(match({**case, "champion": "Viego"}), [3081])["slots"][0]["kind"] == "core"
    )


def test_ownership_and_incompatible_items(engine, cases):
    case = cases["heal"]
    result = engine.evaluate(match(case, [3032, 3036, 3006, 1036]))
    assert {"3032", "3036", "3006"} == {r["id"] for r in result["slots"] if r["owned"]}
    assert result["next_item"]["id"] not in ("3032", "3036", "3006")
    assert "3033" not in ids(result)  # incompatible with an owned Last Whisper upgrade
    full = engine.evaluate(match(case, [3036, 3006, 3031, 3046, 3072, 6673]))
    assert full["next_item"] is None and all(r["owned"] for r in full["slots"])
    assert engine.completed({"items": inventory([3040, 3042, 3121, 2530])}) == [
        "3003",
        "3004",
        "3119",
        "2526",
    ]
    assert player_and_teams({}) == ({}, [], [])
    assert not engine.evaluate({"allPlayers": []})["slots"]


def test_all_heroes_safe_routes(engine, db, cases):
    assert {row["alias"] for row in db["champions"].values()} <= engine.roles.keys()
    for pools in engine.rules["counter_pools"].values():
        for role, pool in pools.items():
            assert set(pool) <= set(engine.rules["role_items"][role]) & engine.available
    for cid, champ in db["champions"].items():
        for case in cases.values():
            live = match({**case, "champion": champ["alias"]})
            selected = case.get("selected", [])
            result = engine.evaluate(live, selected)
            assert len(set(ids(result))) == 6
            assert set(ids(result)) <= engine.compatible(cid)
            if not selected:
                assert ids(result)[:2] == engine.baseline(cid, "high")[:2]
            for row in result["slots"]:
                assert not set(ids(result)).intersection(engine.conflicts.get(row["id"], ()))
                if row["kind"] == "counter":
                    assert row["slot"] >= 3 and row["reason"]
                    assert (
                        row["id"] in engine.rules["counter_pools"][row["counter"]][result["role"]]
                    )
            if champ["alias"] == "Cassiopeia":
                assert not set(ids(result)) & engine.boots


def test_latency(engine, cases):
    live = match(cases["crit"])
    elapsed = []
    for _ in range(500):
        t = time.perf_counter_ns()
        engine.evaluate(live, [3081, 1048, 1079, 1080])
        elapsed.append((time.perf_counter_ns() - t) / 1e6)
    print(f"单次出装 P95 {sorted(elapsed)[474]:.3f} ms，最慢 {max(elapsed):.3f} ms")
    assert sorted(elapsed)[494] < 10

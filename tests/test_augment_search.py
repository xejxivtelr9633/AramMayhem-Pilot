import time

import pytest

from backend.engine.augment_advisor import AugmentAdvisor, Selection


@pytest.fixture(scope="module")
def advisor(db):
    return AugmentAdvisor(db)


def test_all_champs_all_tiers(advisor, db):
    for cid, row in db["champions"].items():
        for key in [row["name"], row["title"], row["alias"], int(cid)]:
            assert advisor.champions.resolve(key) == cid
        for tier in ("all", "casual", "mid", "high"):
            top = advisor.top(row["alias"], tier)
            assert len(top) == 12
            assert all(r["id"] not in db["excluded_augments"] for r in top)
            assert all(
                r["games"] == db["tiers"][tier]["hero_augments"][cid][r["id"]]["games"] for r in top
            )
    assert advisor.top("亚索") == advisor.top("Yasuo", "top") == advisor.top("疾风剑豪", "high")
    assert advisor.top("亚索", "mid") != advisor.top("亚索")
    assert advisor.top("未识别英雄") == []


def test_internal_first(advisor):
    assert (
        advisor.champions.resolve(
            {"championName": "安妮", "rawChampionName": "game_character_displayname_Yasuo"}
        )
        == "157"
    )
    assert (
        advisor.champions.resolve({"championName": "疾风剑豪", "rawChampionName": "unknown"})
        == "157"
    )
    assert advisor.champions.resolve("Wukong") == "62"


def test_query_and_rarity(advisor):
    for query in ("zghs", "Z G H S", "zhuguanghushou", "珠光护手", "1048"):
        card = advisor.search(query, "亚索")[0]
        assert card["name"] == "珠光护手"
        assert card["id"] == "1048"
        assert card["rarity"] == "Prismatic"
    assert {"珠光护手", "珠光手镯"} <= {r["name"] for r in advisor.search("珠光", "亚索")}
    assert not advisor.search("zghs", rarity="Silver")
    assert all(r["rarity"] == "Gold" for r in advisor.top("亚索", rarity="Gold"))
    assert not advisor.search("zghs", selected=[1048])
    with pytest.raises(ValueError):
        advisor.top("亚索", "invalid")


def test_search_speed(advisor):
    times = []
    for _ in range(200):
        now = time.perf_counter_ns()
        assert advisor.search("zghs")[0]["name"] == "珠光护手"
        times.append((time.perf_counter_ns() - now) / 1e6)
    print(f"拼音检索 P95 {sorted(times)[189]:.3f} ms")
    assert sorted(times)[189] < 5


def test_locking_holes_capacity_and_exclusions(advisor):
    sel = Selection(advisor.cards)
    keys = list(advisor.cards)
    for aid in advisor.db["excluded_augments"]:
        with pytest.raises(ValueError):
            sel.lock(aid)
    for i, aid in enumerate(keys[:6]):
        assert sel.lock(aid) == sel.lock(aid) == i
        assert len(sel.slots) == (4 if i < 4 else 6)
        assert sel.full == (i == 5)
    with pytest.raises(ValueError):
        sel.lock(keys[6])
    sel.remove(keys[1])
    assert sel.slots[1] is None and sel.slots[2] == keys[2]
    assert sel.lock(keys[6]) == 1
    assert len(sel.ids) == len(set(sel.ids)) == 6
    sel.remove(keys[4])
    assert Selection(advisor.cards, sel.slots).slots == [*sel.slots[:4], None, keys[5]]
    sel.remove(keys[5])
    assert len(sel.slots) == 4 and not sel.full

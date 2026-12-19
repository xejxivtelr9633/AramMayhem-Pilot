"""Gameplay decisions and the local panel contract, entirely in memory."""

import asyncio
import json
import time
from copy import deepcopy

import httpx
import pytest

from backend.ai_coach.prompt_builder import build_prompt
from backend.ai_coach.trigger_guard import Scene
from backend.collectors.lcu_client import LCUSample
from backend.engine.playstyles import BY_HERO, OPENERS, STYLES
from backend.engine.synergies import LEGACY, Synergies
from backend.engine.threats import active_threats
from backend.main import create_app, load_settings
from backend.models.schemas import PlaystyleChoice
from backend.runtime import Runtime, Services
from tests.test_build_engine import ids, inventory, match


@pytest.fixture(scope="module")
def svc(db):
    return Services(db, load_settings())


@pytest.fixture
def pilot(svc):
    return Runtime(load_settings(), True, svc)


@pytest.fixture
def cases(fixture_json):
    return fixture_json("build_cases.json")


def state(pilot):
    return pilot.snapshot["state"]


def choice(pilot, style):
    current = state(pilot)["style"]
    return PlaystyleChoice(
        champion_id=int(current["champion_id"]), style=style, ticket=current["ticket"]
    )


def lock(pilot, style):
    pilot.set_style(choice(pilot, style))


def test_all_champions_and_all_styles_are_viable(svc, db, cases):
    engine = svc.engine
    assert set(BY_HERO) <= set(engine.roles)
    for alias, key in OPENERS:
        assert key in engine.styles.choices[engine.champions.resolve(alias)]
    for cid, champ in db["champions"].items():
        routes = engine.styles.choices[cid]
        assert len(routes) >= 2
        openers = set()
        for key in routes:
            style = STYLES[key]
            for case in ("destiny", "crit", "ap", "heal", "shield", "tank"):
                live = match({**cases[case], "champion": champ["alias"]})
                plan = engine.evaluate(live, style=key)
                gear = ids(plan)
                assert len(set(gear)) == 6, (champ["alias"], key)
                assert plan["role"] == style.role
                assert plan["style"]["locked"] and plan["style"]["id"] == key
                assert all(row["reason"] for row in plan["slots"])
                assert set(gear) <= engine.compatible(cid, "high", key)
                assert len(engine.boots.intersection(gear)) <= 1
                assert not any(engine.conflicts.get(k, set()).intersection(gear) for k in gear)
                if champ["alias"] in engine.rules["no_boots"]:
                    assert not set(gear).intersection(engine.boots)
                assert tuple(gear[:2]) == engine.styles.gear(cid, "high", key)[:2]
                assert set(gear[:2]).intersection(style.anchors), (champ["alias"], key)
                if case == "destiny":
                    assert tuple(gear[:2]) not in openers, (champ["alias"], key)
                    openers.add(tuple(gear[:2]))
                    board = svc.offers.rank(champ, "high", plan["style"])
                    assert len(board.top) == len(set(board.top)) == 12
                    assert not set(board.rows).intersection(db["excluded_augments"])
                    assert len(board.home) <= 36
                    assert all(0 <= row["value"] <= 100 for row in board.rows.values())
    print(
        f"{len(engine.styles.choices)} 位英雄，{sum(map(len, engine.styles.choices.values()))} 条路线，6 组阵容"
    )


def test_real_items_components_sales_and_selected_card_change_both_surfaces(pilot, cases):
    live = match(cases["destiny"])
    pilot.receive_live(live)
    groups = [["1077"], ["1225"], ["1336"], ["1195"]]
    pilot.receive_cards(groups)
    lock(pilot, "crit")
    initial = state(pilot)
    rows = [r[0] for r in initial["offers"]]
    assert "3031" in ids(initial["build"])
    assert not any("已购" in f for row in rows for f in row["factors"])

    def check():
        packet = state(pilot)
        assert packet["top"] == [row["id"] for row in packet["recommendations"][:12]]
        assert [r[0]["id"] for r in packet["offers"]] == [g[0] for g in groups]
        for row in (r[0] for r in packet["offers"]):
            assert row["value"] == packet["values"][row["id"]]
            assert row["value"] == pilot.search(row["id"], None, 1)[0]["value"]
            if row["id"] in packet["top"]:
                home = next(r for r in packet["recommendations"] if r["id"] == row["id"])
                assert home["value"] == row["value"] and home["factors"] == row["factors"]
                assert not home["best"]
        return packet["values"]["1077"]

    start = check()
    me = live["allPlayers"][0]
    me["items"] = inventory([1018])
    pilot.receive_live(live)
    component = check()
    assert not any(row["owned"] for row in state(pilot)["build"]["slots"])
    me["items"] = inventory([3031, 6676])
    pilot.receive_live(live)
    complete = check()
    assert start < component < complete
    assert "已购无尽之刃" in str(state(pilot)["offers"][2][0]["factors"])
    assert state(pilot)["top"] != initial["top"]
    pilot.change_card(1048)
    assert check() > complete and "珠光护手" in str(state(pilot)["offers"][0][0]["factors"])
    assert "1048" not in state(pilot)["values"]
    pilot.change_card(1048, True)
    assert check() == complete
    me["items"] = []
    pilot.receive_live(live)
    assert check() == start and state(pilot)["top"] == initial["top"]
    assert not any(row["best"] for row in pilot.board.rows.values())


@pytest.mark.parametrize(
    "case,aid,why",
    [
        ("tank", "1195", "前排"),
        ("crit", "3265", "暴击"),
        ("ap", "3264", "魔法"),
        ("heal", "1320", "回复"),
        ("shield", "1045", "护盾"),
    ],
)
def test_enemy_changes_rescore_identical_offers_and_unchanged_inventory(
    pilot, cases, case, aid, why
):
    pilot.receive_live(match(cases["destiny"]))
    lock(pilot, "crit")
    pilot.receive_cards([[aid], ["1077"], ["1225"]])
    old = state(pilot)
    pilot.receive_live(match({**cases[case], "champion": "Jinx"}))
    new = state(pilot)
    row = new["offers"][0][0]
    assert row["value"] == new["values"][aid] > old["values"][aid]
    assert why in str(row["factors"])
    assert new["recommendations"] != old["recommendations"]
    assert new["style"] == old["style"]
    assert new["build"]["purchases"] == old["build"]["purchases"] == ()


def test_lock_and_unlock_hero_route_affect_real_plan_preview_and_whitelist(pilot, cases):
    live = match({**cases["tank"], "champion": "Malphite"})
    pilot.receive_live(live)
    pilot.receive_cards([["1152"], ["1097"], ["1156"]])
    lock(pilot, "heartsteel")
    hp = state(pilot)
    assert hp["build"]["next_item"]["id"] == "3084"
    lock(pilot, "ap_burst")
    ap = state(pilot)
    assert ap["values"]["1152"] < hp["values"]["1152"]
    assert ap["values"]["1097"] > hp["values"]["1097"]
    assert hp["top"] != ap["top"]
    assert ap["build"]["role"] == "mage" and "3084" not in ids(ap["build"])
    assert "6653" in ids(ap["build"])
    prompt = build_prompt(Scene.GAME_START, live, [], ap["build"], pilot.svc.engine)
    assert "心之钢" not in prompt.valid_items and "法强爆发流" in prompt.text
    assert ap["build"]["next_item"]["name"] in prompt.valid_items and len(prompt.text) <= 1200
    before = pilot.revision
    preview = pilot.preview(1156)
    assert preview["style"] == ap["build"]["style"]
    assert preview["recommendation"]["value"] == ap["values"]["1156"]
    assert before == pilot.revision and pilot.selection.ids == []
    pilot.change_card(1156)
    assert ids(state(pilot)["build"])[:2] == ["3089", "3157"]
    assert preview["slots"] == state(pilot)["build"]["slots"]
    pilot.change_card(1156, True)
    live["allPlayers"][0]["items"] = inventory([3084, 3083, 3111])
    pilot.receive_live(live)
    assert state(pilot)["style"]["id"] == "ap_burst"
    assert {i["id"] for i in state(pilot)["build"]["slots"] if i["owned"]} == {
        "3084",
        "3083",
        "3111",
    }
    lock(pilot, "auto")
    assert state(pilot)["style"]["id"] == "heartsteel"
    assert not state(pilot)["style"]["locked"]


def test_flex_purchase_keeps_both_locked_cores_and_counter_slots(pilot, fixture_json):
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    lock(pilot, "on_hit")
    plan = state(pilot)["build"]
    assert ids(plan)[:2] == ["3153", "3124"]
    assert {"3032", "3085"} == {row["id"] for row in plan["slots"] if row["owned"]}
    assert all(row["kind"] == "counter" for row in plan["slots"][4:])
    assert plan["next_item"]["id"] == "3153"
    pilot.change_card(1048)
    assert ids(state(pilot)["build"])[:2] == ["3153", "3124"]
    lock(pilot, "auto")
    assert state(pilot)["build"]["next_item"]["id"] == "3031"


def test_auto_detect_conservative_and_cross_role(pilot, cases):
    case = {**cases["destiny"], "champion": "Varus"}
    for owned, key in [
        ([], "auto"),
        ([1018, 1036], "auto"),
        ([3031], "crit"),
        ([3124], "on_hit"),
        ([126697, 3042], "lethality"),
        ([6655, 3089], "ap_burst"),
        ([3153, 3031], "auto"),
        ([3153, 3031, 3124], "on_hit"),
    ]:
        pilot.receive_live(match(case, owned))
        assert state(pilot)["style"]["id"] == key
        assert not state(pilot)["style"]["locked"]
    pilot.receive_live(match(case))
    pilot.change_card(1225)
    assert state(pilot)["style"]["id"] == "on_hit"
    assert state(pilot)["build"]["next_item"]["id"] == "3153"
    lock(pilot, "ap_burst")
    pilot.change_card(1336)
    assert state(pilot)["build"]["role"] == "mage" and "3031" not in ids(state(pilot)["build"])
    pilot.set_tier("mid")
    assert state(pilot)["style"]["locked"] and state(pilot)["style"]["id"] == "ap_burst"


def test_manual_lock_survives_loading_and_refresh_but_not_swaps_or_rematch(pilot, fixture_json):
    session = fixture_json("mock_champ_select.json")
    pilot.receive_lcu(LCUSample("ChampSelect", session, first_picks=(157, 222)))
    assert not state(pilot)["style"]
    pilot.receive_lcu(LCUSample("ChampSelect", session))
    assert len(state(pilot)["style"]["suggestions"]) == 3
    old = choice(pilot, "on_hit")
    pilot.set_style(old)
    session["myTeam"][2]["championId"] = 157
    pilot.receive_lcu(LCUSample("ChampSelect", session))
    assert state(pilot)["style"]["champion_id"] == "157" and not state(pilot)["style"]["locked"]
    with pytest.raises(ValueError):
        pilot.set_style(old)
    session["myTeam"][2]["championId"] = 222
    pilot.receive_lcu(LCUSample("ChampSelect", session))
    assert state(pilot)["style"]["ticket"] != old.ticket
    lock(pilot, "on_hit")
    pilot.receive_lcu(LCUSample("GameStart"))
    assert not state(pilot)["style"]
    live = fixture_json("mock_live_allgamedata.json")
    pilot.receive_live(live)
    assert state(pilot)["style"]["locked"] and state(pilot)["style"]["id"] == "on_hit"
    pilot.svc = Services(pilot.svc.db, load_settings())
    pilot.recompute()
    assert state(pilot)["style"]["id"] == "on_hit"
    pilot.receive_live(None)
    assert state(pilot)["style"]["locked"]
    pilot.receive_live(None)
    pilot.receive_live(live)
    assert state(pilot)["style"]["locked"]
    pilot.receive_lcu(LCUSample("EndOfGame"))
    pilot.receive_live(None)
    pilot.receive_live(None)
    assert not state(pilot)["style"] and not state(pilot)["top"]
    pilot.receive_live(live)
    assert not state(pilot)["style"]["locked"]
    lock(pilot, "on_hit")
    restarted = fixture_json("mock_live_allgamedata.json")
    restarted["gameData"]["gameTime"] = 0
    pilot.receive_live(restarted)
    assert not state(pilot)["style"]["locked"]


async def test_panel_guard_and_search_and_snapshot_delivery(pilot, cases):
    pilot.receive_live(match(cases["destiny"]))
    app = create_app(runtime=pilot)
    app.state.pilot = pilot
    origin = "http://127.0.0.1:8765"
    queue = asyncio.Queue(maxsize=1)
    pilot.listeners.add(queue)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url=origin, headers={"Origin": origin}
    ) as client:
        path = "/api/playstyle"
        data = choice(pilot, "on_hit").model_dump()
        assert (await client.post(path, json=data)).status_code == 403
        token = await client.get("/api/panel", headers={"X-Pilot-Panel": "1"})
        client.headers["X-Pilot-Token"] = token.json()["token"]
        for invalid, status in [
            ({"champion_id": 157}, 409),
            ({"style": "support"}, 409),
            ({"ticket": "X" * 15}, 409),
            ({"style": "../"}, 422),
            ({"extra": 1}, 422),
        ]:
            assert (await client.post(path, json={**data, **invalid})).status_code == status
        assert queue.empty()
        response = await client.post(path, json=data)
        assert response.status_code == 200
        assert response.json()["revision"] == queue.get_nowait()["revision"]
        assert response.json()["state"]["style"]["locked"]
        search = (await client.get("/api/search")).json()
        assert [r["id"] for r in search] == state(pilot)["top"]
        assert [r["value"] for r in search] == [
            r["value"] for r in state(pilot)["recommendations"][:12]
        ]
        first = (await client.get("/api/search?q=zghs")).json()[0]
        assert first["name"] == "珠光护手" and first["value"] == state(pilot)["values"]["1048"]
        assert (await client.post(path, json={**data, "style": "auto"})).status_code == 200
        assert not state(pilot)["style"]["locked"]
    await pilot.close()


def test_no_guessing_no_data_fallback_and_conflicts(pilot, cases, db):
    pilot.receive_live(match(cases["destiny"]))
    pilot.receive_cards([["1048", "1077"], ["1225"], ["1336"], ["1337"]])
    assert not any(r["best"] for r in state(pilot)["offers"][0])
    assert not state(pilot)["offers"][3]
    pilot.change_card(1004)
    assert "冲突" in str(pilot.board.rows["1088"]["factors"])
    assert not set(db["excluded_augments"]) & set(pilot.board.rows)
    absent = next(k for k, v in pilot.board.rows.items() if not v["games"])
    assert absent not in state(pilot)["top"]
    pilot.receive_cards([[absent], ["1225"]])
    assert not any(row[0]["best"] for row in state(pilot)["offers"])
    for tier in ("casual", "all", "mid", "high"):
        pilot.set_tier(tier)
        for rarity in ("Silver", "Gold", "Prismatic"):
            shown = [
                r
                for r in state(pilot)["recommendations"]
                if db["augments"][r["id"]]["rarity"] == rarity
            ]
            assert len(shown) == 12
            assert [r["id"] for r in shown] == [r["id"] for r in pilot.search("", rarity, 12)]
        for aid, row in pilot.board.rows.items():
            if row["tier"] != tier:
                assert not db["tiers"][tier]["hero_augments"]["222"].get(aid, {}).get("games")
                assert row["tier"] == "all"


def test_legacy_profile_merges_explicit_edits_without_writing_back(svc, db):
    rules = deepcopy(svc.engine.rules)
    rules.pop("synergy_version")
    rules["synergy_tags"] = {tag: ids.split() for tag, ids in LEGACY.items()}
    rules["synergy_tags"]["destiny"] = ["3081"]
    assert Synergies(db, rules).cards == svc.engine.links.cards
    rules["synergy_tags"]["crit"].remove("1048")
    rules["synergy_tags"]["crit"].append("1116")
    before = deepcopy(rules)
    adjusted = Synergies(db, rules)
    assert before == rules
    assert "crit" not in adjusted.cards["1048"] and "crit" in adjusted.cards["1116"]
    assert "attack" in adjusted.cards["1007"] and "tank_hp" not in adjusted.cards["1007"]
    assert "burn" in adjusted.cards["1045"]


def test_gear_specific_effects_and_first_legendary_follow_the_real_inventory(pilot, cases):
    live = match(cases["destiny"], [3006, 3153, 3084])
    pilot.receive_live(live)
    assert "破败王者之刃" in str(pilot.board.rows["3081"]["factors"])
    pilot.change_card(3081)
    assert ids(state(pilot)["build"])[0] == "3153"
    live["allPlayers"][0]["items"] = inventory([3006, 3084, 3153])
    pilot.receive_live(live)
    assert "破败王者之刃" not in str(pilot.board.rows["3081"]["factors"])
    assert ids(state(pilot)["build"])[0] == "3084"
    pilot.receive_cards([["3081"], ["1048"], ["1077"]])
    lock(pilot, "on_hit")
    pilot.receive_live(match({**cases["ap"], "champion": "Malphite"}, [3118, 6664]))
    assert not state(pilot)["style"]["locked"]
    assert not state(pilot)["offers"] and not pilot.selection.ids
    assert "禁用大招" in str(pilot.board.rows["1004"]["factors"])
    assert "璀璨回响" in str(pilot.board.rows["1319"]["factors"])


def test_no_rounding_across_shared_counter_threshold(svc):
    threat = {"enemies": [{}], "scores": {"heal": 50}, "ratio_ad": 0.64999}
    assert set(active_threats(threat, svc.engine.thresholds)) == {"heal"}
    threat["ratio_ad"] = 0.65
    assert set(active_threats(threat, svc.engine.thresholds)) == {"ad", "heal"}
    threat["ratio_ad"] = 0.35
    assert set(active_threats(threat, svc.engine.thresholds)) == {"ap", "heal"}


def test_cold_rescore_budget_and_reuse_for_clock_only_updates(pilot, cases):
    live = match(cases["tank"])
    pilot.receive_live(live)
    pilot.receive_cards([["1077"], ["1195"], ["1225"]])
    board = pilot.board
    live["gameData"] = {"gameTime": 30}
    pilot.receive_live(live)
    assert pilot.board is board
    elapsed = []
    combinations = list(pilot.svc.advisor.cards)[:180]
    for aid in combinations:
        pilot.svc.offers.cached.cache_clear()
        t = time.perf_counter_ns()
        pilot.change_card(aid)
        elapsed.append((time.perf_counter_ns() - t) / 1e6)
        assert aid not in state(pilot)["values"]
        pilot.change_card(aid, True)
    elapsed.sort()
    size = len(json.dumps(pilot.snapshot, ensure_ascii=False).encode())
    p99 = elapsed[int(len(elapsed) * 0.99)]
    print(f"每次更改强化，全量重算 P99 {p99:.3f} ms，最长 {max(elapsed):.3f} ms，状态 {size} 字节")
    assert p99 < 15 and size < 48000

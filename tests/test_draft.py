"""Ready checks and bench comparisons through in-memory fixtures only."""

import httpx
import pytest

from backend.collectors.lcu_client import (
    GAMEFLOW,
    PHASE,
    PICKABLE,
    SELECT,
    SUBSET,
    Credentials,
    LCUClient,
    LCUSample,
    State,
    bench_rows,
    champion_cards,
    choosing_first,
    ready_status,
    seat,
)
from backend.main import load_settings
from backend.runtime import Runtime, Services


@pytest.fixture(scope="module")
def services(db):
    return Services(db, load_settings())


def test_bench_format_fallback_and_deduplication():
    raw = [99, 99, 0, None, True, False, "157", "123.bad", {}, {"championId": 2}]
    assert [r["championId"] for r in bench_rows({"benchChampionIds": raw})] == [99, "157", 2]
    assert not bench_rows({"benchChampions": [], "benchChampionIds": [3]})
    assert not bench_rows({"benchChampions": "unavailable"})


def test_opening_fixture_is_separate_from_bench(services):
    settings = load_settings()
    settings.enable_quick_swap = True
    pilot = Runtime(settings, True, services)
    pilot.mock_phase(State.CHAMP_SELECT, opening=True)
    opening = pilot.snapshot["state"]["draft"]
    assert [r["id"] for r in opening["opening"]] == ["222", "157", "99"]
    assert not opening["ticket"]
    assert not {"222", "157", "99"}.intersection(r["id"] for r in opening["bench"])
    pilot.mock_phase(State.CHAMP_SELECT)
    final = pilot.snapshot["state"]["draft"]
    assert final["opening"] is None and final["ticket"]
    assert final["champion_id"] == "222" and {"157", "99"} <= {r["id"] for r in final["bench"]}


@pytest.mark.parametrize(
    "raw", [[], [99], [1, 2, 3, 4], [99, 99], [0, 157], [True, 2], ["157", 22], {"ids": [99, 157]}]
)
def test_general_roster_or_invalid_hand_is_not_a_personal_offer(raw):
    assert champion_cards(raw) == ()


@pytest.mark.parametrize("cards", [[222, 157], [99, 222, 157]])
async def test_opening_cards_then_shared_bench(services, fixture_json, cards):
    session = fixture_json("mock_champ_select.json")
    session["allowSubsetChampionPicks"] = True
    session["myTeam"][2].update(championId=0, championPickIntent=99)
    session["benchChampions"] = [{"championId": 81}]
    action = {"actorCellId": 2, "type": "pick", "completed": False, "isInProgress": True}
    session["actions"] = [[{"actorCellId": 0, "type": "pick", "completed": True}, action]]
    calls = []

    def read(request):
        calls.append(request.url.path)
        assert request.method == "GET" and request.url.host == "127.0.0.1"
        return httpx.Response(
            200, json={PHASE: "ChampSelect", SELECT: session, SUBSET: cards}[request.url.path]
        )

    pilot = Runtime(load_settings(), True, services)
    client = LCUClient(transport=httpx.MockTransport(read))
    client.credentials = Credentials(30300, "mock")
    try:
        pilot.receive_lcu(await client.poll())
        assert calls == [PHASE, SELECT, SUBSET]
        for tier in ("high", "all"):
            pilot.set_tier(tier)
            draft = pilot.snapshot["state"]["draft"]
            assert [int(row["id"]) for row in draft["opening"]] == cards
            assert all(row["name"] and row["augments"] for row in draft["opening"])
            leader = max(draft["opening"], key=lambda row: row["win_rate"])
            assert leader["best"]
            assert draft["champion_id"] is None and not draft["ticket"]
            assert [r["id"] for r in draft["bench"]] == ["81"]
        session["myTeam"][2]["championId"] = 222
        assert choosing_first(session) and seat(session) is None
        action.update(completed=True, isInProgress=False)
        session["benchChampions"].append({"championId": 157})
        pilot.receive_lcu(await client.poll())
        draft = pilot.snapshot["state"]["draft"]
        assert draft["opening"] is None and draft["champion_id"] == "222"
        assert {r["id"] for r in draft["bench"]} == {"157", "81"}
        assert calls.count(SUBSET) == 1
    finally:
        await client.close()
        await pilot.close()


async def test_subset_missing_retry_fallback_and_no_quick_swap(fixture_json):
    session = fixture_json("mock_champ_select.json")
    session["myTeam"][2]["championId"] = 0
    options = list(range(1, 180))
    calls = []

    def handle(request):
        assert request.method == "GET"
        calls.append(request.url.path)
        if request.url.path == SUBSET:
            return httpx.Response(404)
        return httpx.Response(
            200, json={PHASE: "ChampSelect", SELECT: session, PICKABLE: options}[request.url.path]
        )

    client = LCUClient(transport=httpx.MockTransport(handle))
    client.credentials = Credentials(30011, "mock")
    client.configure(False, True)
    try:
        sample = await client.poll()
        assert sample.first_picks == () and sample.connected and sample.session == session
        options[:] = [103, 64]
        sample = await client.poll()
        assert sample.first_picks == (103, 64) and not sample.ticket
        assert calls == [PHASE, SELECT, SUBSET, PICKABLE] * 2
        options[:] = [157, 99]  # A short shared bench is not a personal hand.
        assert (await client.poll()).first_picks == ()
        assert not choosing_first({**session, "timer": {"phase": "FINALIZATION"}})
        assert not choosing_first({**session, "isSpectating": True})
    finally:
        await client.close()


@pytest.mark.parametrize("queue,shown", [(2400, True), (450, False), (0, False)])
async def test_early_session_before_bench_flag(queue, shown):
    session = {
        "localPlayerCellId": 0,
        "benchEnabled": False,
        "myTeam": [{"cellId": 0, "championId": 0}],
    }
    calls = []

    def answer(request):
        assert request.method == "GET"
        calls.append(request.url.path)
        data = {
            PHASE: "ChampSelect",
            SELECT: session,
            GAMEFLOW: {"phase": "ChampSelect", "gameData": {"queue": {"id": queue}}},
            "/lol-lobby/v2/lobby": {"gameConfig": {"queueId": queue}},
            SUBSET: [222, 157],
        }
        return httpx.Response(200, json=data[request.url.path])

    client = LCUClient(transport=httpx.MockTransport(answer))
    client.credentials = Credentials(30100, "mock")
    try:
        sample = await client.poll()
        assert sample.first_picks == ((222, 157) if shown else None)
        assert (SUBSET in calls) is shown
        session.clear()
        session["allowSubsetChampionPicks"] = True
        assert (await client.poll()).first_picks == (222, 157)
    finally:
        await client.close()


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"state": "InProgress", "playerResponse": "None"}, "pending"),
        ({"state": "InProgress", "playerResponse": "Accepted"}, "accepted"),
        ({"state": "InProgress", "playerResponse": "Declined"}, "declined"),
        ({"state": "EveryoneReady"}, "accepted"),
        ({"state": "InProgress"}, "unknown"),
        (None, "unknown"),
        ({"state": "Error", "playerResponse": "None"}, "unknown"),
    ],
)
async def test_ready_model_is_read_only_by_default(services, payload, expected):
    requests = []

    def handler(req):
        requests.append((req.method, req.url.path))
        if req.url.path.endswith("/gameflow-phase"):
            return httpx.Response(200, json="ReadyCheck")
        return httpx.Response(200, json=payload) if payload is not None else httpx.Response(404)

    assert ready_status(payload) == expected
    c = LCUClient(transport=httpx.MockTransport(handler))
    c.credentials = Credentials(44110, "inert-test-only")
    try:
        sample = await c.poll()
    finally:
        await c.close()
    assert requests == [
        ("GET", "/lol-gameflow/v1/gameflow-phase"),
        ("GET", "/lol-matchmaking/v1/ready-check"),
    ]
    assert sample.connected and sample.ready == expected
    pilot = Runtime(load_settings(), True, services)
    pilot.receive_lcu(sample)
    assert pilot.snapshot["state"]["ready"] == expected
    pilot.receive_lcu(LCUSample("ChampSelect"))
    assert not pilot.snapshot["state"]["ready"]


def test_preview_follows_current_bench_and_does_not_swap(services, fixture_json):
    pilot = Runtime(load_settings(), True, services)
    session = fixture_json("mock_champ_select.json")
    session["benchChampionIds"] = [r["championId"] for r in session.pop("benchChampions")]
    pilot.receive_lcu(LCUSample("ChampSelect", session))
    old = pilot.revision
    view = pilot.preview_bench(157)
    assert view["best"]["id"] == "157" and view["other"]["id"] == "222"
    assert len(view["cards"]) == 3
    assert pilot.preview_bench(22)["lower"]
    assert not pilot.preview_bench(222)
    assert pilot.revision == old
    session["benchChampionIds"].remove(157)
    pilot.receive_lcu(LCUSample("ChampSelect", session))
    assert not pilot.preview_bench(157)
    pilot.receive_lcu(LCUSample())
    assert not pilot.preview_bench(22)

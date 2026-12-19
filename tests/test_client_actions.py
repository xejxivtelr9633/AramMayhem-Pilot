"""All LCU requests use a fake transport. No discovery, windows or listening ports."""

import asyncio
import json
from copy import deepcopy

import httpx
import pytest

from backend.collectors.lcu_client import (
    GAMEFLOW,
    PHASE,
    READY,
    SELECT,
    Credentials,
    LCUClient,
    State,
)
from backend.main import create_app, load_settings
from backend.models.schemas import ClientOptions
from backend.preferences import Preferences
from backend.runtime import Runtime, Services


class FakeLCU:
    def __init__(self, session):
        self.session = session
        self.queue = 2400
        self.phase = "ReadyCheck"
        self.ready = {"state": "InProgress", "playerResponse": "None"}
        self.flow_status = 200
        self.custom_lobby = False
        self.posts = []
        self.status = 204
        self.calls = []
        self.timeout = False
        self.before = None
        self.client = LCUClient(transport=httpx.MockTransport(self.handle))
        self.client.credentials = Credentials(31111, "mock-only")

    async def handle(self, req):
        path = req.url.path
        assert req.url.host == "127.0.0.1" and req.url.port == 31111
        assert req.url.scheme == "https" and req.headers["authorization"].startswith("Basic ")
        self.calls.append((req.method, path))
        if self.before:
            self.before(path)
        if req.method == "POST":
            assert not req.content and not req.url.query
            self.posts.append(path)
            if self.timeout:
                raise httpx.ReadTimeout("no result")
            if path == SELECT + "/bench/swap/157" and self.status == 204:
                team = self.session["myTeam"]
                me = next(p for p in team if p["cellId"] == 2)
                other = next(p for p in self.session["benchChampions"] if p["championId"] == 157)
                me["championId"], other["championId"] = other["championId"], me["championId"]
            else:
                assert path in {READY + "/accept", SELECT + "/bench/swap/157"}
            return httpx.Response(self.status)
        assert req.method == "GET"
        data = {
            PHASE: self.phase,
            READY: self.ready,
            SELECT: self.session,
            GAMEFLOW: {"phase": self.phase, "gameData": {"queue": {"id": self.queue}}},
            "/lol-lobby/v2/lobby": {
                "gameConfig": {"queueId": self.queue, "isCustom": self.custom_lobby}
            },
        }
        return httpx.Response(self.flow_status if path == GAMEFLOW else 200, json=data[path])


@pytest.fixture
async def fake(fixture_json):
    fake = FakeLCU(fixture_json("mock_champ_select.json"))
    yield fake
    await fake.client.close()


async def test_accept_once_per_round_and_separate_toggles(fake):
    c = fake.client
    assert not load_settings().enable_quick_swap and not load_settings().enable_auto_accept
    c.configure(False, True)
    assert (await c.poll()).ready == "pending" and not fake.posts
    c.configure(True, False)
    for _ in range(20):
        assert (await c.poll()).ready == "submitted"
    assert fake.posts == [READY + "/accept"]
    fake.ready["playerResponse"] = "Accepted"
    assert (await c.poll()).ready == "accepted"
    fake.phase = "Matchmaking"
    await c.poll()
    fake.ready["playerResponse"] = "None"
    fake.phase = "ReadyCheck"
    await c.poll()
    assert fake.posts == [READY + "/accept"] * 2
    fake.phase = "ChampSelect"
    assert not (await c.poll()).ticket


@pytest.mark.parametrize(
    "change",
    ["other_queue", "missing_queue", "declined", "accepted", "suppress", "off", "late_reply"],
)
async def test_accept_fails_closed(fake, change):
    c = fake.client
    c.configure(True, True)
    if change in ("other_queue", "missing_queue"):
        fake.queue = 450 if change == "other_queue" else 0
    elif change == "suppress":
        fake.ready["suppressUx"] = True
    elif change in ("declined", "accepted"):
        fake.ready["playerResponse"] = change.title()
    else:

        def interrupt(path):
            if path == GAMEFLOW:
                if change == "off":
                    c.configure(False, True)
                else:
                    fake.ready["playerResponse"] = "Declined"

        fake.before = interrupt
    await c.poll()
    assert not fake.posts
    if change == "late_reply":
        assert fake.calls.count(("GET", READY)) == 2


@pytest.mark.parametrize("status", [403, 500, 302, 0])
async def test_failure_and_timeout_never_retry(fake, status):
    fake.client.configure(True, False)
    fake.status = status
    fake.timeout = not status
    for _ in range(4):
        assert (await fake.client.poll()).ready == "failed"
    assert fake.posts == [READY + "/accept"]


@pytest.mark.parametrize(
    "status,queue,custom,moved,allowed",
    [
        (404, 2400, False, False, True),
        (404, 2400, False, True, False),
        (404, 450, False, False, False),
        (404, 2400, True, False, False),
        (401, 2400, False, False, False),
        (500, 2400, False, False, False),
    ],
)
async def test_lobby_fallback_before_session_allocation(
    fake, status, queue, custom, moved, allowed
):
    fake.client.configure(True, False)
    fake.flow_status, fake.queue, fake.custom_lobby = status, queue, custom
    if moved:

        def changed(path):
            if path == "/lol-lobby/v2/lobby":
                fake.phase = "Matchmaking"

        fake.before = changed
    await fake.client.poll()
    assert fake.posts == ([READY + "/accept"] if allowed else [])


async def test_fresh_swap_click_once_then_revoke_ticket(fake):
    c = fake.client
    fake.phase = "ChampSelect"
    c.configure(False, True)
    sample = await c.poll()
    assert sample.ticket and not fake.posts
    assert (await c.poll()).ticket == sample.ticket
    results = await asyncio.gather(
        c.swap(157, sample.ticket), c.swap(157, sample.ticket), return_exceptions=True
    )
    assert isinstance(results[1], ValueError)
    assert results[0].session["myTeam"][2]["championId"] == 157
    assert results[0].ticket != sample.ticket
    assert fake.posts == [SELECT + "/bench/swap/157"]
    assert "mock-only" not in str(results)


@pytest.mark.parametrize(
    "condition",
    [
        "disabled",
        "queue",
        "phase",
        "gone",
        "current",
        "new-game",
        "spectating",
        "expired",
        "custom",
        "no_bench",
        "forged",
        "wrong-type",
        "teammate",
        "manual-change",
        "off_during_check",
    ],
)
async def test_stale_or_ineligible_swap_blocked(fake, condition):
    c = fake.client
    fake.phase = "ChampSelect"
    fake.session["gameId"] = 23456
    c.configure(False, True)
    ticket = (await c.poll()).ticket
    session = fake.session
    hero = 157
    if condition == "disabled":
        c.configure(False, False)
    if condition == "phase":
        fake.phase = "InProgress"
    if condition == "queue":
        fake.queue = 450
    if condition == "gone":
        session["benchChampions"] = []
    if condition == "current":
        hero = 222
    if condition == "spectating":
        session["isSpectating"] = True
    if condition == "custom":
        session["isCustomGame"] = True
    if condition == "expired":
        session["timer"] = {"phase": "GAME_STARTING"}
    if condition == "no_bench":
        session["benchEnabled"] = False
    if condition == "new-game":
        session["gameId"] += 1
    if condition == "forged":
        ticket = "fabricated"
    if condition == "wrong-type":
        hero = "157/other"
    if condition == "teammate":
        hero = 103
    if condition == "manual-change":
        session["myTeam"][2]["championId"] = 50
    if condition == "off_during_check":
        fake.before = lambda path: c.configure(False, False) if path == SELECT else None
    with pytest.raises(ValueError):
        await c.swap(hero, ticket)
    assert fake.posts == []


async def test_client_settings_and_swap_endpoint_are_scoped(tmp_path, db, fake):
    settings = load_settings()
    pilot = Runtime(settings, False, Services(db, settings))
    pilot.client = fake.client
    pilot.preferences = Preferences(tmp_path)
    pilot.preferences.settings.parent.mkdir()
    pilot.preferences.settings.write_text('{"enable_ai":false,"port":9987}')
    app = create_app(runtime=pilot)
    app.state.pilot = pilot
    origin = "http://127.0.0.1:8765"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=origin) as http:
        options = {"auto_accept": False, "quick_swap": True}
        assert (await http.post("/api/client/settings", json=options)).status_code == 403
        session = (await http.get("/api/panel", headers={"X-Pilot-Panel": "1"})).json()
        http.headers.update({"Origin": origin, "X-Pilot-Token": session["token"]})
        assert (await http.post("/api/client/settings", json=options)).is_success
        data = json.loads(pilot.preferences.settings.read_bytes())
        assert data["port"] == 9987 and data["enable_quick_swap"] and not data["enable_auto_accept"]
        fake.phase = "ChampSelect"
        pilot.receive_lcu(await fake.client.poll())
        ticket = pilot.snapshot["state"]["draft"]["ticket"]
        body = {"champion_id": 157, "ticket": ticket}
        path = "/api/bench/swap"
        assert (
            await http.post(path, headers={"origin": "https://example.invalid"}, json=body)
        ).status_code == 403
        assert (await http.post(path, json={**body, "url": "anything"})).status_code == 422
        assert (await http.post(path, json={**body, "champion_id": 103})).status_code == 409
        assert not fake.posts
        result = await http.post(path, json=body)
        assert result.json()["state"]["champion"]["id"] == "157" and "mock-only" not in result.text
        assert (await http.post(path, json=body)).status_code == 409 and len(fake.posts) == 1
    await pilot.close()


async def test_demo_cannot_arm_real_client(tmp_path, db):
    settings = load_settings()
    pilot = Runtime(deepcopy(settings), True, Services(db, settings))
    pilot.preferences = Preferences(tmp_path)
    pilot.mock_phase(State.CHAMP_SELECT)
    await pilot.configure_client(ClientOptions(auto_accept=True, quick_swap=True))
    from backend.models.schemas import BenchSwap

    await pilot.swap_bench(BenchSwap(champion_id=157, ticket=pilot.lcu.ticket))
    assert pilot.snapshot["state"]["champion"]["id"] == "157"
    assert not pilot.preferences.settings.exists() and pilot.client is None
    await pilot.close()

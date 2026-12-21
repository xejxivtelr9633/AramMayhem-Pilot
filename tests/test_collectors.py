import asyncio
import base64
import json
import socket
import time

import httpx
import psutil
import pytest
import uvicorn
import websockets

from backend.collectors import lcu_client
from backend.collectors.lcu_client import (
    Credentials,
    GameFlow,
    LCUClient,
    LCUSample,
    State,
    discover,
    from_args,
    from_lockfile,
)
from backend.collectors.live_client import URL, LiveClient
from backend.main import bind_loopback, create_app, is_closed_windows_socket, load_settings
from backend.runtime import Runtime, Services


@pytest.fixture(scope="module")
def services(db):
    return Services(db, load_settings())


def test_readonly_discovery(monkeypatch, tmp_path):
    credentials = from_args(["--app-port=13001", '--remoting-auth-token="sensitive"'])
    assert credentials == Credentials(13001, "sensitive")
    assert "sensitive" not in repr(credentials)
    assert from_args(["--app-port=0", "--remoting-auth-token=x"]) is None
    lock = tmp_path / "lockfile"
    lock.write_text("LeagueClient:3:13001:sensitive:https", encoding="utf-8")
    assert from_lockfile(lock) == credentials

    class Elevated:
        def __init__(self):
            self.info = {"name": "LeagueClientUx.exe"}

        def cmdline(self):
            raise psutil.AccessDenied(1)

        def exe(self):
            raise psutil.AccessDenied(1)

    monkeypatch.setattr(psutil, "process_iter", lambda _: [Elevated()])
    assert discover() == (None, True)
    assert discover(str(lock)) == (credentials, False)
    assert lock.read_text() == "LeagueClient:3:13001:sensitive:https"


async def test_lcu_local_get_only_and_live_no_auth(fixture_json):
    seen = []

    def request(req):
        assert req.method == "GET" and req.url.host == "127.0.0.1"
        seen.append(str(req.url))
        if req.url.port == 2999:
            assert str(req.url) == URL and "authorization" not in req.headers
            assert req.extensions["timeout"]["read"] == 1
            return httpx.Response(200, json=fixture_json("mock_live_allgamedata.json"))
        assert req.headers["Authorization"] == "Basic " + base64.b64encode(b"riot:abc").decode()
        if req.url.path.endswith("/gameflow-phase"):
            return httpx.Response(200, json="ChampSelect")
        return httpx.Response(200, json=fixture_json("mock_champ_select.json"))

    transport = httpx.MockTransport(request)
    lcu = LCUClient(transport=transport)
    lcu.credentials = Credentials(12345, "abc")
    live = LiveClient(transport=transport)
    try:
        assert (await lcu.poll()).session["localPlayerCellId"] == 2
        assert (await live.poll())["allPlayers"][0]["championName"] == "金克丝"
        assert seen == [
            "https://127.0.0.1:12345/lol-gameflow/v1/gameflow-phase",
            "https://127.0.0.1:12345/lol-champ-select/v1/session",
            URL,
        ]
    finally:
        await lcu.close()
        await live.close()


async def test_timeout_redirect_and_permission_error(monkeypatch):
    def denied(*args):
        raise psutil.AccessDenied(1)

    monkeypatch.setattr(lcu_client, "discover", denied)
    lcu = LCUClient()
    assert (await lcu.poll()).denied
    await lcu.close()
    for response in [
        httpx.Response(302, headers={"Location": "https://invalid.invalid"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(404),
    ]:

        def respond(request, response=response):
            assert request.url.host == "127.0.0.1"
            return response

        live = LiveClient(transport=httpx.MockTransport(respond))
        assert await live.poll() is None
        await live.close()


async def test_partial_live_payload_never_replaces_valid_game(services, fixture_json):
    valid = fixture_json("mock_live_allgamedata.json")
    broken = fixture_json("mock_live_allgamedata.json")
    broken["allPlayers"][0]["items"] = [None]
    bad_score = fixture_json("mock_live_allgamedata.json")
    bad_score["allPlayers"][1]["scores"]["kills"] = "<img src=x>"
    payloads = iter((valid, broken, valid, bad_score, valid))
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=next(payloads)))
    live = LiveClient(transport=transport)
    pilot = Runtime(load_settings(), services=services)
    try:
        first = await live.poll()
        assert "events" not in first
        pilot.receive_live(first)
        pilot.change_card(1048)
        for expected in (False, True, False, True):
            sample = await live.poll()
            assert bool(sample) is expected
            pilot.receive_live(sample)
            assert pilot.snapshot["state"]["phase"] == State.IN_GAME
            assert pilot.snapshot["state"]["build"]["next_item"]["id"] == "3031"
            assert pilot.selection.ids == ["1048"]
    finally:
        await live.close()


def test_flow_and_denied_independent(services, fixture_json):
    flow = GameFlow()
    assert flow.update(None, False) == State.IDLE
    assert flow.update("ChampSelect", False) == State.CHAMP_SELECT
    assert flow.update("InProgress", True) == State.IN_GAME
    assert flow.update("EndOfGame", False) == State.POST_GAME
    assert flow.update(None, False) == State.IDLE
    pilot = Runtime(load_settings(), services=services)
    pilot.receive_lcu(LCUSample(denied=True))
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    state = pilot.snapshot["state"]
    assert state["banner"] and state["live"] and not state["lcu"] and state["build"]["slots"]
    pilot.change_card(1048)
    pilot.receive_live(None)
    assert pilot.selection.ids == ["1048"] and pilot.flow.state == State.IN_GAME
    pilot.receive_live(None)
    assert pilot.flow.state == State.POST_GAME
    pilot.receive_lcu(LCUSample())
    assert pilot.flow.state == State.IDLE
    assert not pilot.selection.ids


def test_window_match_counter_survives_loading_live_gaps_and_new_socket(services, fixture_json):
    pilot = Runtime(load_settings(), services=services)
    live = fixture_json("mock_live_allgamedata.json")

    def match():
        return pilot.snapshot["state"]["match_number"]

    pilot.receive_lcu(LCUSample("ChampSelect"))
    assert match() == 0
    pilot.receive_lcu(LCUSample("GameStart"))
    assert match() == 1 and pilot.snapshot["state"]["build"] is None
    pilot.receive_live(live)
    pilot.receive_lcu(LCUSample("Reconnect"))
    pilot.receive_live(None)
    pilot.receive_live(None)
    assert match() == 1 and not pilot.snapshot["state"]["live"]
    pilot.receive_live(live)
    pilot.change_card(1048)
    assert match() == 1 and len(pilot.snapshot["state"]["build"]["slots"]) == 6
    pilot.receive_lcu(LCUSample("EndOfGame"))
    pilot.receive_live(None)
    pilot.receive_live(None)
    assert match() == 0
    pilot.receive_lcu(LCUSample(denied=True))
    pilot.receive_live(live)
    assert match() == 2
    # A second game can begin during a reconnect without an intervening idle frame.
    pilot.receive_live({**live, "gameData": {"gameTime": 0}})
    assert match() == 3


def test_mock_rank_and_game_scoped_selection(services):
    pilot = Runtime(load_settings(), True, services)
    pilot.mock_phase(State.CHAMP_SELECT)
    state = pilot.snapshot["state"]
    for group in ("team", "bench"):
        rates = [r["win_rate"] for r in state["draft"][group]]
        assert rates and rates == sorted(rates, reverse=True)
    assert state["champion"]["alias"] == "Jinx"
    comparison = state["draft"]["comparison"]
    assert comparison["best"]["id"] == state["draft"]["bench"][0]["id"]
    assert comparison["other"]["me"] and comparison["difference"] > 0
    assert comparison["cards"] == services.advisor.top("Yasuo", "high", limit=3)
    assert not any(state["selected"])
    pilot.mock_phase(State.IN_GAME)
    pilot.change_card(1048)
    pilot.set_tier("top")
    assert pilot.snapshot["state"]["selected"] == ["1048", None, None, None]
    pilot.mock_phase(State.POST_GAME)
    pilot.mock_phase(State.CHAMP_SELECT)
    assert not pilot.selection.ids


async def test_real_http_and_multitab_websocket(services):
    pilot = Runtime(load_settings(), True, services)
    app = create_app(runtime=pilot)
    with bind_loopback(0, False) as sock:
        host = "127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="websockets-sansio"))
        server_task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(12):
                while not server.started:
                    await asyncio.sleep(0.01)
                async with (
                    httpx.AsyncClient(base_url="http://" + host, trust_env=False) as http,
                    websockets.connect("ws://" + host + "/ws", origin="http://" + host) as one,
                    websockets.connect("ws://" + host + "/ws", origin="http://" + host) as two,
                ):
                    assert (await http.get("/")).status_code == 200
                    assert (await http.get("/api/search", params={"q": "zghs"})).json()[0][
                        "name"
                    ] == "珠光护手"
                    assert (
                        await http.post(
                            "/api/tier",
                            json={"tier": "mid"},
                            headers={"origin": "https://elsewhere.invalid"},
                        )
                    ).status_code == 403
                    assert (
                        await http.get("/api/state", headers={"Host": "other.invalid"})
                    ).status_code == 400
                    for ws in (one, two):
                        initial = json.loads(await ws.recv())["state"]
                        assert len(initial["top"]) == 12 and initial["tier"] == "high"
                    for path, body in (
                        ("/api/augments", {"id": 1048}),
                        ("/api/tier", {"tier": "all"}),
                    ):
                        r = await http.post(path, json=body)
                        for ws in (one, two):
                            packet = json.loads(await ws.recv())
                            assert packet["revision"] == r.json()["revision"]
                            assert packet["state"]["selected"][0] == "1048"
                            assert packet["state"]["build"]["next_item"]["id"] == "3031"
                    assert packet["state"]["tier"] == "all"
                    assert (await http.delete("/api/augments/1048")).status_code == 200
                    assert json.loads(await one.recv())["state"]["selected"][0] is None
                    assert (await http.post("/api/augments", json={"id": 3176})).status_code == 409
                    assert (await http.post("/api/tier", json={"tier": "x"})).status_code == 422
        finally:
            server.should_exit = True
            await server_task


async def test_sync_is_nonblocking_and_failure_keeps_state(monkeypatch, services, fixture_json):
    pilot = Runtime(load_settings(), True, services)
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))

    async def offline(_, progress, *, api_first):
        assert not api_first
        await asyncio.sleep(0.05)
        raise httpx.ConnectError("offline")

    monkeypatch.setattr("backend.runtime.refresh", offline)
    pilot.request_sync()
    pilot.request_sync()
    assert len(pilot.tasks) == 1
    pilot.change_card(1048)
    assert pilot.sync_status["running"]
    await asyncio.gather(*list(pilot.tasks))
    assert not pilot.sync_status["running"] and "本地" in pilot.sync_status["message"]
    assert pilot.svc is services and pilot.selection.ids == ["1048"]
    await pilot.close()


def test_default_and_busy_port():
    assert load_settings().port == 8765
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        used = other.getsockname()[1]
        with bind_loopback(used) as selected:
            assert selected.getsockname()[0] == "127.0.0.1"
            assert selected.getsockname()[1] > used
        with pytest.raises(SystemExit):
            bind_loopback(used, False)


def test_only_windows_transport_cleanup_reset_is_ignored():
    exc = ConnectionResetError()
    exc.winerror = 10054
    text = "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)"
    assert is_closed_windows_socket({"exception": exc, "message": text})
    assert not is_closed_windows_socket({"exception": exc, "message": "poll"})
    assert not is_closed_windows_socket({"exception": ValueError(), "message": text})
    exc.winerror = 10053
    assert not is_closed_windows_socket({"exception": exc, "message": text})


def test_complete_recommendation_budget(services):
    pilot = Runtime(load_settings(), True, services)
    pilot.begin()
    measurements = []
    for _ in range(250):
        t = time.perf_counter_ns()
        pilot.change_card(1048)
        pilot.svc.advisor.search("zghs", "Jinx")
        measurements.append((time.perf_counter_ns() - t) / 1e6)
        pilot.change_card(1048, True)
    print(f"整套推荐 P95 {sorted(measurements)[237]:.3f} ms，最慢 {max(measurements):.3f} ms")
    assert sorted(measurements)[247] < 15

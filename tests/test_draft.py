"""Ready checks and bench comparisons through in-memory fixtures only."""

import httpx
import pytest

from backend.collectors.lcu_client import (
    Credentials,
    LCUClient,
    LCUSample,
    bench_rows,
    ready_status,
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

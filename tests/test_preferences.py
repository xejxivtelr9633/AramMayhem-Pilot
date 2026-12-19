"""In-memory HTTP and component tests. No app startup, listener, game or live credentials."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values

from backend import preferences
from backend.ai_coach.llm_client import LLMClient, LLMConfig, normalize_base_url
from backend.main import create_app, load_settings
from backend.models.schemas import CoachInput
from backend.preferences import Preferences, SettingsError
from backend.runtime import Runtime, Services

ORIGIN = "http://127.0.0.1:8765"
URL = "https://example.invalid/service/v1"
KEY = "sample'only\\test#123$"
DRAFT = {"enabled": True, "base_url": URL, "model": "mock", "api_key": KEY}


@pytest.fixture
def profile(tmp_path):
    store = Preferences(tmp_path / "临时 目录")
    store.settings.parent.mkdir(parents=True)
    store.settings.write_text('{"default_tier":"casual","lcu_interval":1}', "utf-8")
    return store


@pytest.fixture(scope="module")
def services(db):
    return Services(db, load_settings())


@pytest.fixture
async def panel(profile, services):
    pilot = Runtime(load_settings(), True, services)
    pilot.preferences = profile
    app = create_app(runtime=pilot)
    app.state.pilot = pilot  # No ASGI lifespan, collectors, server or listening socket.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url=ORIGIN, headers={"Origin": ORIGIN}
    ) as client:
        assert (await client.get("/api/panel")).status_code == 403
        session = await client.get("/api/panel", headers={"X-Pilot-Panel": "1"})
        client.headers["X-Pilot-Token"] = session.json()["token"]
        yield pilot, client
    await pilot.close()


def test_full_url_normalization():
    assert normalize_base_url(f" {URL}/chat/completions/ ") == URL
    assert normalize_base_url("http://localhost:4000/") == "http://localhost:4000"
    assert normalize_base_url("http://[::1]:4200/v1") == "http://[::1]:4200/v1"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.invalid",
        "file:///local",
        "https://x:y@example.invalid",
        "http://127.0.0.1@other.invalid",
        URL + "?key=bad",
        URL + "#else",
        "https://example.invalid:99999",
        "http://127.0.0.1\\@bad.invalid",
        "https://invalid host/",
        "https://exa\nmple.invalid",
    ],
)
def test_unsafe_url_rejected(profile, bad_url):
    with pytest.raises(SettingsError):
        profile.save_coach(CoachInput(**{**DRAFT, "base_url": bad_url}))
    assert not profile.env.exists()


def test_roundtrip_blank_keep_explicit_clear_and_safe_serialization(profile):
    profile.env.write_text(
        "# unrelated\nFOO='hello'\nOPENAI_MODEL=abc\nOPENAI_MODEL=def\n", "utf-8"
    )
    draft = CoachInput(**DRAFT)
    assert KEY not in repr(draft) + draft.model_dump_json()
    assert profile.save_coach(draft).api_key == KEY
    assert LLMConfig.from_env(profile.env).api_key == KEY
    assert "api_key" not in profile.public(True)
    assert profile.env.read_text("utf-8").count("OPENAI_MODEL=") == 1
    assert dotenv_values(profile.env)["FOO"] == "hello"
    assert json.loads(profile.settings.read_bytes()) == {
        "default_tier": "casual",
        "lcu_interval": 1,
        "enable_ai": True,
    }
    changed = CoachInput(enabled=True, base_url=URL + "/chat/completions", model="other")
    assert profile.save_coach(changed).api_key == KEY
    assert LLMConfig.from_env(profile.env).model == "other"
    disabled = CoachInput(enabled=False, base_url=URL, model="other")
    assert profile.save_coach(disabled) is None
    assert profile.public(False)["has_key"]
    assert profile.save_coach(CoachInput(enabled=False, clear_key=True)) is None
    assert not profile.public(False)["has_key"] and LLMConfig.from_env(profile.env) is None
    assert not list(profile.env.parent.glob(".pilot-*"))


def test_env_rollback_on_unwritable_settings(profile, monkeypatch):
    old = b"FOO=unrelated\n"
    profile.env.write_bytes(old)
    replace = preferences._replace

    def fail_config(path: Path, data):
        if path == profile.settings:
            raise PermissionError("blocked")
        replace(path, data)

    monkeypatch.setattr(preferences, "_replace", fail_config)
    with pytest.raises(PermissionError):
        profile.save_coach(CoachInput(**DRAFT))
    assert profile.env.read_bytes() == old


async def test_config_rejects_foreign_stale_missing_tokens_and_error_echo(panel, profile):
    pilot, client = panel
    for headers in [
        {"origin": "https://untrusted.invalid"},
        {"origin": "null"},
        {"X-Pilot-Token": "wrong"},
        {"content-type": "text/plain"},
    ]:
        for path in ("settings", "test"):
            r = await client.post("/api/coach/" + path, json=DRAFT, headers=headers)
            assert r.status_code == 403 and KEY not in r.text
    r = await client.post("/api/coach/settings", json={**DRAFT, "unexpected": "secret-string"})
    assert r.status_code == 422 and "secret-string" not in r.text
    assert pilot.coach is None and not profile.env.exists()


async def test_only_explicit_panel_request_gets_session_token(panel, profile):
    _, client = panel
    profile.save_coach(CoachInput(**DRAFT))
    url = "/api/coach/settings"
    for path in (url, "/api/state"):
        assert "panel_token" not in (await client.get(path)).text
    header = {"X-Pilot-Panel": "1"}
    foreign = await client.get(url, headers={**header, "Origin": "https://example.invalid"})
    assert foreign.status_code == 403 and "panel_token" not in foreign.text
    response = await client.get(url, headers=header)
    data = response.json()
    assert data["panel_token"] == client.headers["X-Pilot-Token"]
    assert data["has_key"] and "api_key" not in data and KEY not in response.text
    assert response.headers["cache-control"] == "no-store"


async def test_stalled_read_releases_atomic_save_and_retry_succeeds(panel, profile, monkeypatch):
    import threading

    pilot, client = panel
    resume = threading.Event()
    public = profile.public

    def delay(enabled):
        resume.wait(2.0)
        return public(enabled)

    monkeypatch.setattr("backend.runtime.PROFILE_READ_TIMEOUT", 0.1)
    monkeypatch.setattr(profile, "public", delay)
    try:
        response = await asyncio.wait_for(client.get("/api/coach/settings"), 1.5)
        assert response.status_code == 422 and "超时" in response.json()["detail"]
        assert not pilot.preference_lock.locked()
        response = await client.post("/api/coach/settings", json=DRAFT)
        assert response.status_code == 200 and pilot.coach
    finally:
        resume.set()
    assert (await client.get("/api/coach/settings")).json()["has_key"]


async def test_expired_save_wait_never_writes_late(panel, profile, monkeypatch):
    pilot, client = panel
    monkeypatch.setattr("backend.runtime.PREFERENCE_WAIT", 0.06)
    async with pilot.preference_lock:
        r = await client.post("/api/coach/settings", json=DRAFT)
        assert r.status_code == 422 and "未提交" in r.json()["detail"]
    await asyncio.sleep(0)
    assert not profile.env.exists()
    assert (await client.post("/api/coach/settings", json=DRAFT)).is_success
    assert profile.public(True)["has_key"]


async def test_save_update_and_disable_without_restart(panel, profile):
    pilot, client = panel
    settings = "/api/coach/settings"
    request = {**DRAFT, "api_key": "fake-test-password"}
    result = await client.post(settings, json=request)
    assert result.status_code == 200 and result.json()["state"]["coach"]["enabled"]
    assert pilot.coach and pilot.coach.client.config.api_key == request["api_key"]
    cached = pilot.coach
    request["api_key"] = ""
    assert (await client.post(settings, json=request)).is_success
    assert pilot.coach is cached
    assert (await client.get(settings)).json()["has_key"]
    for path in (settings, "/api/state"):
        assert "fake-test-password" not in (await client.get(path)).text
    assert "fake-test-password" not in result.text + profile.settings.read_text("utf-8")
    for url in ("https://another.invalid/v1", URL + "/new"):
        for path in (settings, "/api/coach/test"):
            r = await client.post(path, json={**request, "base_url": url})
            assert r.status_code == 422 and "重新输入" in r.json()["detail"]
    assert pilot.coach is cached and LLMConfig.from_env(profile.env).base_url == URL
    assert (await client.post(settings, json={**request, "enabled": False})).is_success
    assert pilot.coach is None and not pilot.snapshot["state"]["coach"]["enabled"]
    assert profile.public(False)["has_key"]
    assert not json.loads(profile.settings.read_bytes())["enable_ai"]


async def test_real_sse_parser_draft_request_never_persists_or_sends_match(
    panel, profile, monkeypatch
):
    _, client = panel
    requests = []

    def record(req):
        requests.append(req)
        content = 'data: {"choices":[{"delta":{"content":"好"}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(
            200, content=content.encode(), headers={"content-type": "text/event-stream"}
        )

    async def stub(self, timeout):
        return httpx.AsyncClient(transport=httpx.MockTransport(record), timeout=timeout)

    monkeypatch.setattr(LLMClient, "_http", stub)
    body = {**DRAFT, "base_url": URL + "/chat/completions", "enabled": False}
    response = await client.post("/api/coach/test", json=body)
    assert response.json()["ok"] and response.json()["latency_ms"] >= 0
    assert len(requests) == 1 and str(requests[0].url) == URL + "/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer " + KEY
    assert json.loads(requests[0].content)["messages"] == [
        {"role": "user", "content": "只回复一个字：好"}
    ]
    assert not profile.env.exists() and "enable_ai" not in json.loads(profile.settings.read_bytes())


async def test_edit_while_in_game_cancels_old_stream_and_keeps_build(
    panel, monkeypatch, fixture_json
):
    pilot, client = panel
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    pilot.change_card(1048)
    before = pilot.snapshot["state"]["build"]
    started = asyncio.Event()
    stopped = asyncio.Event()
    calls = []

    async def stream(self, prompt):
        calls.append(self.config.model)
        try:
            started.set()
            await asyncio.Event().wait()
            yield "unreachable"
        finally:
            stopped.set()

    monkeypatch.setattr(LLMClient, "stream", stream)
    path = "/api/coach/settings"
    assert (await client.post(path, json=DRAFT)).is_success
    await asyncio.wait_for(started.wait(), 1)
    assert (await client.post(path, json=DRAFT)).is_success
    assert not stopped.is_set() and calls == ["mock"]
    for _ in range(20):
        pilot.recompute()
    assert (await client.post(path, json={**DRAFT, "enabled": False})).is_success
    assert calls == ["mock"] and stopped.is_set()
    state = pilot.snapshot["state"]
    assert state["coach"]["status"] == "idle" and not state["coach"]["enabled"]
    assert state["build"] == before and state["selected"][0] == "1048"


async def test_invalid_config_does_not_leak_unknown_fields(panel, profile):
    _, client = panel
    profile.settings.write_text('{"enable_ai":false,"other":"local-file-value"}', "utf-8")
    result = await client.post("/api/coach/settings", json=DRAFT)
    assert result.status_code == 409 and "local-file-value" not in result.text
    assert not profile.env.exists()


@pytest.mark.parametrize("code,hint", [(401, "密钥"), (404, "地址"), (429, "额度"), (500, "服务")])
async def test_connection_failure_does_not_echo_remote_message(panel, monkeypatch, code, hint):
    _, client = panel

    async def stub(self, timeout):
        def unauthorized(_):
            return httpx.Response(code, text="remote-body-must-not-leak")

        return httpx.AsyncClient(transport=httpx.MockTransport(unauthorized), timeout=timeout)

    monkeypatch.setattr(LLMClient, "_http", stub)
    result = await client.post("/api/coach/test", json=DRAFT)
    assert not result.json()["ok"] and "remote-body" not in result.text
    assert hint in result.json()["message"]

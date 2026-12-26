import asyncio
import json
import time

import pytest

from backend.ai_coach.coach_service import CoachService
from backend.ai_coach.llm_client import LLMClient, LLMConfig
from backend.ai_coach.prompt_builder import build_prompt
from backend.ai_coach.trigger_guard import Scene, TriggerGuard, state_hash
from backend.engine.build_engine import BuildEngine
from backend.main import load_settings
from backend.runtime import Runtime, Services
from tests.mock_sse import MockSSE


@pytest.fixture(scope="module")
def engine(db):
    return BuildEngine(db)


@pytest.fixture
def live(fixture_json):
    return fixture_json("mock_live_allgamedata.json")


def make_client(server):
    return LLMClient(LLMConfig(server.url, "mock-model", "local-test-only"))


async def test_certificate_loading_is_off_the_event_loop(monkeypatch, engine, live):
    import ssl
    import threading

    original = ssl.create_default_context
    started, release = threading.Event(), threading.Event()
    off_loop = []
    loop_thread = threading.get_ident()

    def slow_context(*args, **kwargs):
        off_loop.append(threading.get_ident() != loop_thread)
        started.set()
        release.wait(2)
        return original(*args, **kwargs)

    monkeypatch.setattr(ssl, "create_default_context", slow_context)
    async with MockSSE(["好"]) as server:
        client = make_client(server)
        task = asyncio.create_task(client.test())
        try:
            assert await asyncio.to_thread(started.wait, 1)
            assert not task.done() and engine.evaluate(live)["slots"]
            assert off_loop == [True]
        finally:
            release.set()
        assert (await task)["ok"]
        assert (await client.test())["ok"]
        assert off_loop == [True]


def test_env_only_and_safe_settings(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setenv("OPENAI_API_KEY", "wrong")
    assert LLMConfig.from_env(path) is None
    path.write_text(
        "OPENAI_BASE_URL=https://example.invalid/v1/\nOPENAI_MODEL=model\n", encoding="utf-8"
    )
    assert LLMConfig.from_env(path) is None
    with path.open("a", encoding="utf-8") as f:
        f.write("OPENAI_API_KEY=local-test-only\n")
    cfg = LLMConfig.from_env(path)
    assert cfg.api_key == "local-test-only" and cfg.base_url == "https://example.invalid/v1"
    assert "local-test-only" not in repr(cfg) + str(cfg.public())
    assert cfg.read_timeout == 8 and cfg.connect_timeout == 3
    with pytest.raises(ValueError):
        LLMConfig("http://test.invalid/v1", "m", "x")
    assert not load_settings().enable_ai


async def test_stream_is_incremental_and_consensus(engine, live):
    plan = engine.evaluate(live)
    name = plan["next_item"]["name"]
    async with MockSSE(
        ["装备|", name + "\n", "战术|远离拉克丝的禁锢范围。\n", "战术|等对方突进交完再向前输出。"],
        delay=0.04,
    ) as server:
        changes = asyncio.Queue()
        coach = CoachService(engine, make_client(server), changes.put_nowait)
        coach.submit(Scene.GAME_START, live, [], plan, "high")
        assert (await changes.get())["status"] == "streaming"
        first = await asyncio.wait_for(changes.get(), 2)
        assert first["item"] == name and first["consensus"]
        assert not coach.task.done()
        second = await asyncio.wait_for(changes.get(), 2)
        assert second["advice"] == ["远离拉克丝的禁锢范围。"]
        await coach.task
        final = changes.get_nowait()
        assert final["status"] == "done" and len(final["advice"]) == 2
        headers, payload = server.requests[0]
        assert "POST /v1/chat/completions" in headers and "Bearer local-test-only" in headers
        assert payload["stream"] is True and payload["model"] == "mock-model"
        assert isinstance(payload["messages"][0]["content"], str)
        assert len(payload["messages"][0]["content"]) <= 1200
        assert len(json.dumps(payload, ensure_ascii=False)) <= 1200
        assert (await coach.client.test())["ok"]
        await coach.close()


async def test_real_eight_second_read_timeout(engine, live):
    plan = engine.evaluate(live)
    replies = []
    async with MockSSE(["装备|无尽之刃\n"], delay=8.7) as server:
        coach = CoachService(engine, make_client(server), replies.append)
        start = time.perf_counter()
        coach.submit(Scene.SHOP_UPDATE, live, [], plan, "high")
        await asyncio.sleep(0.05)
        assert not coach.task.done()
        assert engine.evaluate(live, [1048])["next_item"]["name"] == "无尽之刃"
        await asyncio.wait_for(coach.task, 11)
        elapsed = time.perf_counter() - start
        print(f"读取超时后降级 {elapsed:.2f} 秒")
        assert 7.95 <= elapsed < 10.8
        assert replies[-1]["status"] == "fallback" and not replies[-1]["consensus"]
        assert replies[-1]["item"] == plan["next_item"]["name"]


@pytest.mark.parametrize("status", [401, 500])
async def test_http_errors_and_no_secret_leak(status, engine, live):
    async with MockSSE(status=status) as server:
        replies = []
        plan = engine.evaluate(live)
        coach = CoachService(engine, make_client(server), replies.append)
        coach.submit(Scene.GAME_START, live, [], plan, "high")
        await coach.task
        assert (
            replies[-1]["status"] == "fallback" and replies[-1]["item"] == plan["next_item"]["name"]
        )
        assert not (await coach.client.test())["ok"]
        assert "private_error_response" not in str(replies) and "local-test-only" not in str(
            replies
        )


@pytest.mark.parametrize(
    "item", ["狂风之力", "月光粒子炮", "无尽之刃、狂风之力", "灭世者的死亡之帽"]
)
async def test_output_guard_removed_unknown_or_incompatible(item, engine, live):
    replies = []
    plan = engine.evaluate(live)
    async with MockSSE(
        [
            "装备|" + item[:2],
            item[2:] + "\n",
            "战术|优先购买狂风之力。\n",
            "符文|不存在的符文\n",
            "战术|躲开拉克丝的控制。\n",
        ]
    ) as server:
        coach = CoachService(engine, make_client(server), replies.append)
        coach.submit(Scene.AUGMENT_TIEBREAK, live, [], plan, "high", [1048, 3081])
        await coach.task
        assert replies[-1]["fallback"] and replies[-1]["item"] == plan["next_item"]["name"]
        assert replies[-1]["augment"] is None and replies[-1]["advice"] == ["躲开拉克丝的控制。"]
        assert not replies[-1]["consensus"]
        assert item not in str(replies) and "狂风之力" not in str(replies)


async def test_duplicate_twenty_polls_one_call_and_independent_manual(engine, live):
    plan = engine.evaluate(live)
    replies = []
    async with MockSSE(["装备|巨蛇之牙\n", "符文|珠光护手\n", "战术|避开正面开团。"]) as server:
        coach = CoachService(engine, make_client(server), replies.append)
        for _ in range(20):
            coach.poll(live, [], plan, "high")
            await coach.task
        assert len(server.requests) == 1
        coach.submit(Scene.AUGMENT_TIEBREAK, live, [], plan, "high", [1048, 3081])
        await coach.task
        assert len(server.requests) == 2 and replies[-1]["augment"] == "珠光护手"
        assert "候选：" in server.requests[1][1]["messages"][0]["content"]
        assert replies[-1]["scene"] == Scene.AUGMENT_TIEBREAK


def test_death_edge_gold_cooldown_hash_and_lock_bypass(engine, live):
    guard = TriggerGuard()
    plan = engine.evaluate(live)
    me = live["allPlayers"][0]

    def poll(now, dead, gold=1200, selection=()):
        me["isDead"] = dead
        live["activePlayer"]["currentGold"] = gold
        return guard.poll(live, selection, plan, engine, now)

    assert poll(0, False) == Scene.GAME_START
    assert poll(1, True, 1199) is None
    assert poll(2, True, 1800) is None  # gaining gold while already dead does not fire
    assert poll(3, False) is None
    assert poll(4, True) == Scene.SHOP_UPDATE
    assert poll(5, False) is None
    live["allPlayers"][-1]["items"].append({"itemID": 3107})
    assert poll(10, True) is None  # new enemy item but cooldown active
    assert poll(11, False, selection=[1048]) is None
    assert poll(13, True, selection=[1048]) == Scene.SHOP_UPDATE
    assert poll(14, True, selection=[1048, 3081]) is None  # still dead
    assert poll(60, False, selection=[1048]) is None
    assert poll(61, True, selection=[1048]) is None  # identical decision hash
    assert poll(62, False, selection=[1048]) is None
    me["items"].append({"itemID": 3031})
    assert poll(63, True, selection=[1048]) == Scene.SHOP_UPDATE
    assert state_hash([1, 2], [3, 4], [("a", [5, 6])], 7) == state_hash(
        [2, 1], [4, 3], [("a", [6, 5])], 7
    )
    assert state_hash([], [], [], 7) != state_hash([], [], [], 8)


def test_prompt_complete_bounded_and_account_free(engine, live, db):
    selected = ["3081", "1048", "1077", "1047"]
    plan = engine.evaluate(live, selected)
    for scene in Scene:
        prompt = build_prompt(
            scene,
            live,
            selected,
            plan,
            engine,
            [1097, 1152] if scene == Scene.AUGMENT_TIEBREAK else (),
        )
        assert len(prompt.text) <= 1200
        for text in (
            "12:46",
            "金币1835",
            db["patch"],
            "拉克丝↑",
            "8/3/12",
            "蕾欧娜",
            "有效装备白名单",
            "本地顺序",
            "物理",
            plan["next_item"]["name"],
        ):
            assert text in prompt.text
        for key in selected:
            assert db["augments"][key]["description"] in prompt.text
        assert "召唤师1" not in prompt.text and "#演示" not in prompt.text
        assert "狂风之力" not in prompt.valid_items
        assert prompt.next_item in prompt.valid_items
        assert "image_url" not in prompt.text
    # Extreme full inventories, six equipped augments and four possible choices.
    for player in live["allPlayers"][1:]:
        player["items"] = [{"itemID": k} for k in [3036, 3156, 3032, 3107, 3073, 6694]]
    longest = sorted(db["augments"], key=lambda key: -len(db["augments"][key]["description"]))
    max_prompt = build_prompt(
        Scene.AUGMENT_TIEBREAK, live, longest[:6], plan, engine, longest[6:10]
    )
    print(f"高负载提示词 {len(max_prompt.text)} 字符")
    assert len(max_prompt.text) <= 1200
    assert all(db["augments"][key]["name"] in max_prompt.text for key in longest[:10])
    assert all(item in max_prompt.text for item in max_prompt.valid_items)


async def test_truncated_stream_and_cancel_on_match_reset(live, engine):
    events = []
    async with MockSSE(["装备|狂风之"], finish=False) as server:
        coach = CoachService(engine, make_client(server), events.append)
        coach.submit(Scene.GAME_START, live, [], engine.evaluate(live), "high")
        await coach.task
        assert events[-1]["status"] == "fallback" and "狂风" not in str(events)
        server.delay = 0.2
        coach.submit(Scene.GAME_START, live, [], engine.evaluate(live), "high")
        await asyncio.sleep(0.03)
        await coach.close()
        assert coach.task.cancelled()


async def test_optional_runtime_off_by_default_then_mock_enabled(db, monkeypatch):
    async with MockSSE(["装备|巨蛇之牙\n战术|留意亚索的风墙。"]) as server:
        monkeypatch.setattr(LLMConfig, "from_env", lambda: make_client(server).config)
        off = load_settings()
        pilot = Runtime(off, True, Services(db, off))
        pilot.begin()
        assert pilot.coach is None and not server.requests
        with pytest.raises(ValueError):
            pilot.tiebreak([1048, 3081])
        await pilot.close()
        on = off.model_copy(update={"enable_ai": True})
        pilot = Runtime(on, True, Services(db, on))
        pilot.begin()
        await pilot.coach.task
        state = pilot.snapshot["state"]["coach"]
        assert state["consensus"] and state["enabled"] and state["configured"]
        assert "local-test-only" not in json.dumps(pilot.snapshot)
        pilot.change_card(1048)
        assert not pilot.snapshot["state"]["coach"]["consensus"]
        with pytest.raises(ValueError):
            pilot.tiebreak([1048, 3081])
        pilot.tiebreak([3081, 1152])
        await pilot.coach.task
        pilot.live["allPlayers"][0]["items"].append({"itemID": 6695})
        pilot.receive_live(pilot.live)
        updated = pilot.snapshot["state"]
        assert updated["coach"]["outdated"] and not updated["coach"]["consensus"]
        assert updated["coach"]["item"] == updated["build"]["next_item"]["name"] != "巨蛇之牙"
        assert len(server.requests) == 2
        await pilot.close()

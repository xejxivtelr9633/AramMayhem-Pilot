"""Optional Edge regression. Isolated mock app, direct JS commands, no OS input."""

import asyncio
import os
from pathlib import Path

import pytest
import uvicorn

from backend.ai_coach.llm_client import LLMConfig
from backend.main import bind_loopback, create_app, load_settings
from backend.preferences import Preferences
from backend.runtime import Runtime, Services
from tests.mock_sse import MockSSE

playwright = pytest.importorskip("playwright.async_api")


async def test_edge_dashboard(db, monkeypatch, tmp_path):
    edge = Path(os.environ.get("PROGRAMFILES(X86)", ".")) / "Microsoft/Edge/Application/msedge.exe"
    if not edge.is_file():
        pytest.skip("本机未安装桌面版浏览器")
    errors = []
    async with MockSSE(["装备|巨蛇之牙\n", "战术|提防拉克丝，从侧面输出。\n"], delay=0.04) as model:
        monkeypatch.setattr(
            LLMConfig, "from_env", lambda: LLMConfig(model.url, "测试模型", "test-only")
        )
        settings = load_settings().model_copy(update={"enable_ai": True})
        pilot = Runtime(settings, mock=True, services=Services(db, settings))
        pilot.preferences = Preferences(tmp_path)
        pilot.preferences.env.write_text(
            f"OPENAI_BASE_URL={model.url}\nOPENAI_MODEL=测试模型\nOPENAI_API_KEY=test-only\n",
            encoding="utf-8",
        )
        with bind_loopback(0, False) as sock:
            url = "http://127.0.0.1:" + str(sock.getsockname()[1])
            app = create_app(runtime=pilot)
            server = uvicorn.Server(
                uvicorn.Config(
                    app, log_level="error", ws="websockets-sansio", timeout_graceful_shutdown=2
                )
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(20), playwright.async_playwright() as pw:
                    while not server.started:
                        await asyncio.sleep(0.02)
                    browser = await pw.chromium.launch(channel="msedge", headless=True)
                    page = await browser.new_page(
                        viewport={"width": 1366, "height": 768}, locale="zh-CN"
                    )
                    page.set_default_timeout(4000)
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on(
                        "console", lambda m: errors.append(m.text) if m.type == "error" else None
                    )
                    page.on("response", lambda r: errors.append(r.url) if r.status >= 400 else None)
                    await page.goto(url)
                    await playwright.expect(page.locator(".card img")).to_have_count(12)
                    await page.wait_for_selector("#agreement")
                    assert await page.locator("#build li").count() == 6
                    await page.evaluate("() => { $('search').value='zghs'; renderResults() }")
                    assert await page.locator(".card").count() == 1
                    assert (await page.locator(".card").bounding_box())["height"] < 140
                    assert "暴击" in await page.locator(".card .search-copy").inner_text()
                    await playwright.expect(page.locator("#preview")).to_contain_text(
                        "下一件 · 无尽之刃"
                    )
                    assert pilot.selection.ids == [] and len(model.requests) == 1
                    assert await page.locator(".card").get_attribute("data-lock") == "1048"
                    await page.evaluate("chooseAction(document.querySelector('.card'))")
                    assert "无尽之刃" in await page.locator("#build .next").inner_text()
                    assert await page.locator("#agreement").is_hidden()
                    await page.evaluate("chooseAction(document.querySelector('[data-remove]'))")
                    # Simulate a late response after selecting a tier and immediately going back.
                    assert await page.evaluate("""async () => {
                        const previous = jsonAPI, original = state.tier;
                        let release;
                        const slow = new Promise(resolve => {release = resolve});
                        try {
                            jsonAPI = (url, opts) => url.includes('/api/catalog') ? slow : previous(url, opts);
                            await action('tier', {tier:'mid'});
                            await action('tier', {tier:original});
                            release([]);
                            await slow;
                            return catalog.length > 200 && catalogKey.endsWith('-' + original);
                        } finally { jsonAPI = previous; }
                    }""")
                    await page.evaluate("chooseAction(document.querySelector('[data-tier=mid]'))")
                    await playwright.expect(page.locator("#list-caption")).to_contain_text("中分")
                    await page.evaluate(
                        "chooseAction(document.querySelector('[data-rarity=Gold]'))"
                    )
                    assert await page.locator(".card.Gold").count() == 12
                    pilot.receive_cards([["1048"], ["1022", "1007"], ["3081"]])
                    await page.wait_for_selector("#quick-mount [data-lock='1048']")
                    assert await page.locator("#quick-mount button").count() == 4
                    assert await page.locator("#slots .blank").count() == 4
                    await page.evaluate(
                        "() => { $('coach').open=true; return $('open-settings').onclick() }"
                    )
                    await page.evaluate("$('test-coach').onclick()")
                    assert "连接成功" in await page.locator("#test-result").inner_text()
                    assert "test-only" not in await page.content()
                    await page.evaluate("$('coach-settings').close()")
                    model.pieces = [
                        "装备|狂风",
                        "之力\n",
                        "符文|珠光护手\n",
                        "战术|留意对方先手。\n",
                    ]
                    await page.evaluate("$('ask').onclick()")
                    await page.evaluate("$('tiebreak').onclick()")
                    await playwright.expect(page.locator("#advice")).to_contain_text("留意对方先手")
                    assert "珠光护手" in await page.locator("#advice").inner_text()
                    assert "狂风之力" not in await page.locator("body").inner_text()
                    assert await page.locator("#agreement").is_hidden()
                    assert len(model.requests) == 3
                    await page.evaluate("action('mock/phase',{phase:'CHAMP_SELECT'})")
                    assert await page.locator("#bench-list .draft-row").count() == 8
                    assert await page.locator("#team-list .mine").count() == 1
                    assert await page.locator("#bench-compare .scout-card").count() == 3
                    assert "亚索" in await page.locator("#bench-compare").inner_text()
                    rates = db["tiers"]["mid"]["heroes"]
                    gap = 100 * (rates["157"]["win_rate"] - rates["222"]["win_rate"])
                    assert (
                        f"{gap:.1f} 个百分点" in await page.locator("#bench-compare").inner_text()
                    )
                    await page.evaluate("action('mock/phase',{phase:'IN_GAME'})")
                    await page.wait_for_selector("#results .card")
                    for w in (1440, 1366, 1024, 768, 390, 340):
                        await page.set_viewport_size({"width": w, "height": 850})
                        assert await page.evaluate(
                            "document.documentElement.scrollWidth<=innerWidth"
                        ), w
                    await page.evaluate("""() => new Promise(resolve => {
                        currentSocket.addEventListener('close', () => resolve(true), {once:true});
                        disconnect();
                    })""")
                    async with asyncio.timeout(1):
                        while pilot.listeners:
                            await asyncio.sleep(0.01)
                    assert not errors
                    await browser.close()
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, 5)

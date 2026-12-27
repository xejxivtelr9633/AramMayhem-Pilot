"""Offline render tests of isolated HTML components. No server or app entry point."""

import base64
import os
from pathlib import Path

import pytest

from backend.paths import ROOT, WEB

playwright = pytest.importorskip("playwright.async_api")


def part(text, start, end):
    return text[text.index(start) : text.index(end, text.index(start))]


@pytest.fixture
async def component():
    edge = Path(os.environ.get("PROGRAMFILES(X86)", ".")) / "Microsoft/Edge/Application/msedge.exe"
    if not edge.is_file():
        pytest.skip("需要本地 Edge 渲染组件")
    index = (WEB / "index.html").read_text("utf-8")
    source = (WEB / "app.js").read_text("utf-8")
    styles = "\n".join((WEB / f).read_text("utf-8") for f in ("tailwind.css", "dashboard.css"))
    header = part(index, '<header class="topbar">', "</header>").replace('src="/web/mark.svg"', "")
    settings = part(index, '<dialog class="panel modal settings-modal"', "</dialog>")
    release = part(index, '<aside id="update-note"', "</aside>")
    syncing = part(index, '<div id="sync-note"', "</div>")
    calibration = part(index, '<dialog class="panel modal" id="calibration"', "</dialog>")
    augments = part(index, '<section class="panel augments">', '<div class="search-bar')
    draft = part(index, '<section id="draft"', '<div id="ingame"')
    mini = part(index, '<aside id="mini-strip"', "</aside>")
    async with playwright.async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        page = await browser.new_page(viewport={"width": 1024, "height": 768}, locale="zh-CN")
        page.set_default_timeout(2500)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.route("**/*", lambda route: route.abort())
        await page.set_content(
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            f"<style>{styles}</style><body>{header}</header>{settings}</dialog>"
            f"{calibration}</dialog>{mini}</aside>"
            '<footer><button id="open-settings"></button><button id="profile-folder" hidden></button></footer>'
            f'<main class="shell">{syncing}</div>{release}</aside>{draft}<div id="sample-cards" hidden>{augments}</section></div></main></body></html>'
        )
        await page.add_script_tag(content=part(source, "const $ =", "function toast("))
        await page.add_script_tag(content=part(source, "function art(", "async function jsonAPI("))
        await page.add_script_tag(
            content=part(source, "function paintSync(", "function paintContext(")
        )
        await page.add_script_tag(
            content=part(source, "let benchPreview", "function paintThreats()")
        )
        await page.add_script_tag(
            content=part(source, "function paintAugments()", "function showTip(")
        )
        await page.add_script_tag(
            content="""
            const sent = [], historyLog = [];
            state = {tier:"high",mock:false,client_options:{auto_accept:false,quick_swap:false}};
            function renderResults(){}
            function toast(message){ historyLog.push(message); }
            function accept(packet){ state = packet.state; }
            async function jsonAPI(url, options={}) {
              if (url === "/api/panel") return {token:"session-test"};
              if (url === "/api/coach/settings" && !options.method) {
                return {base_url:"https://example.invalid/v1",model:"test-model",has_key:true,enabled:false};
              }
              if (url === "/api/vision/settings" && !options.method)
                return {enabled:false,auto_record:false,monitor:1,cards_calibrated:false,hud_calibrated:false};
              if (url === "/api/vision/history") return [{date:"2026-12-18 11:20",hero:"金克丝",cards:["关键暴击"]}];
              if (url.startsWith("/api/bench/") && !options.method) return {...state.draft.comparison, tier:"high"};
              if (options.headers["X-Pilot-Token"] !== "session-test") throw Error("token");
              sent.push([url,JSON.parse(options.body)]);
              if (url.endsWith("/test")) return {ok:true,latency_ms:35};
              if (url==="/api/client/settings") return {state:{...state,client_options:sent.at(-1)[1]}};
              if (url==="/api/update/settings") return {state:{...state,update:{...state.update,...sent.at(-1)[1]}}};
              if (url==="/api/update/check") return {state:{...state,update:{...state.update,checking:true}}};
              if (url==="/api/bench/swap") return {state:{...state,champion:{id:"157"}}};
              if (url==="/api/vision/settings") return {state:{...state,vision:sent.at(-1)[1]}};
              return {state:{...state, coach:{enabled:sent.at(-1)[1].enabled}}};
            }
            window.chrome = window.chrome || {};
            const windowMessages = [];
            let autoMiniEnabled = true;
            window.chrome.webview = {
              addEventListener(_,handler){this.listener=handler;},
              postMessage(data){
                windowMessages.push(data);
                if (data.startsWith("upgrade-")) return;
                if (data.startsWith("opacity-preview-")) return;
                if (data === "opacity-status") return this.listener({data:"opacity-100"});
                if (data === "mini-size-status") return this.listener({data:"mini-size-100"});
                if (data === "mini-layout-status" || data === "mini-layout-reset")
                  return this.listener({data:"mini-layout-closed-default"});
                if (data === "mini-layout-edit") return this.listener({data:"mini-layout-open-default"});
                if (data === "mini-layout-done") return this.listener({data:"mini-layout-closed-custom"});
                if (data === "avoid-four-status") return this.listener({data:"avoid-four-on"});
                if (data === "auto-mini-status") return this.listener({data:"auto-mini-on"});
                if (data === "auto-mini-on" || data === "auto-mini-off")
                  autoMiniEnabled = data === "auto-mini-on";
                if (data === "game-start") {
                  if (autoMiniEnabled) this.listener({data:"mini-on"});
                  return;
                }
                if (data === "game-end") return this.listener({data:"mini-off"});
                if (data.startsWith("mini-size-save-"))
                  return this.listener({data:data.replace("mini-size-save-", "mini-size-")});
                this.listener({data:data.replace("-status","-off").replace("opacity-save-","opacity-")});
              }
            };
        """
        )
        await page.add_script_tag(
            content=part(source, "if (window.chrome?.webview", "\nconnect();")
        )
        await page.add_script_tag(content=(WEB / "settings.js").read_text("utf-8"))
        await page.add_script_tag(content=(WEB / "updates.js").read_text("utf-8"))
        await page.add_script_tag(content=(WEB / "vision.js").read_text("utf-8"))
        try:
            yield page
            assert not errors
        finally:
            await browser.close()


async def test_opacity_preview_save_restore_and_compact(component):
    page = component
    await page.evaluate("$('settings').onclick()")
    assert await page.is_visible("#window-opacity")
    assert await page.input_value("#opacity-range") == "100"
    await page.evaluate("""() => {
        const range=$('opacity-range');
        range.value=65;
        range.oninput();
    }""")
    assert await page.evaluate("windowMessages.at(-1)") == "opacity-preview-65"
    assert await page.inner_text("#opacity-value") == "65%"
    await page.evaluate("$('opacity-range').onchange()")
    assert await page.evaluate("windowMessages.at(-1)") == "opacity-save-65"
    assert await page.input_value("#quick-opacity-range") == "65"
    if os.getenv("PILOT_COMPONENT_SHOTS"):
        await page.locator("#coach-settings").screenshot(path=ROOT / ".build" / "opacity-main.png")
    await page.evaluate("""() => {
        $('coach-settings').close();
        state.champion={name:"金克丝",id:"222"};
        state.phase="IN_GAME";
        state.build={champion:state.champion,threat:{ratio_ad:0.5}};
        state.selected=[null,null,null,null];
        $('mini').onclick();
        $('mini-opacity').onclick();
    }""")
    assert await page.is_visible("#quick-opacity")
    for w, h in ((380, 216), (310, 164)):
        await page.set_viewport_size({"width": w, "height": h})
        assert await page.evaluate("""$('quick-opacity').getBoundingClientRect().right <= innerWidth &&
            $('quick-opacity').scrollWidth <= $('quick-opacity').clientWidth""")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.screenshot(path=ROOT / ".build" / f"opacity-{w}.png")
    await page.evaluate("$('quick-opacity-reset').onclick()")
    assert await page.evaluate("windowMessages.at(-1)") == "opacity-save-100"
    assert await page.input_value("#opacity-range") == "100"
    await page.evaluate("$('mini').onclick()")
    assert not await page.is_visible("#quick-opacity")
    await page.evaluate("chrome.webview.listener({data:'opacity-47-temporary'})")
    assert await page.input_value("#opacity-range") == "47"
    assert "仅本次生效" in await page.evaluate("historyLog.at(-1)")
    assert await page.evaluate("sent.length") == 0


async def test_compact_scale_only_commits_on_release_and_stays_separate(component):
    page = component
    await page.set_viewport_size({"width": 568, "height": 860})
    await page.evaluate("$('settings').onclick()")
    assert await page.is_visible("#window-mini-size")
    assert await page.input_value("#mini-size-range") == "100"
    await page.evaluate("""() => {
        windowMessages.length = 0;
        const slider = $('mini-size-range');
        slider.value = 130;
        slider.oninput();
    }""")
    assert await page.inner_text("#mini-size-value") == "130%"
    assert await page.evaluate("windowMessages.length") == 0
    await page.evaluate("$('mini-size-range').onchange()")
    assert await page.evaluate("windowMessages") == ["mini-size-save-130"]
    assert await page.input_value("#quick-mini-size-range") == "130"
    assert await page.input_value("#opacity-range") == "100"
    await page.evaluate("""() => {
        $('coach-settings').close();
        state.champion={name:"卢锡安",id:"236"};
        state.phase="IN_GAME";
        state.build={champion:state.champion,threat:{ratio_ad:0.5}};
        state.selected=[null,null,null,null];
        state.vision={enabled:true,auto_record:true,status:"panel"};
        $('mini').onclick();
        $('mini-opacity').onclick();
    }""")
    await page.set_viewport_size({"width": 390, "height": 166})
    assert await page.is_visible("#quick-mini-size-range")
    assert await page.evaluate("""$('quick-opacity').getBoundingClientRect().bottom <= innerHeight &&
        $('quick-opacity').scrollWidth <= $('quick-opacity').clientWidth""")
    assert "切回游戏" in await page.inner_text("#mini-offers")
    await page.evaluate("$('quick-mini-size-reset').onclick()")
    assert await page.evaluate("windowMessages.at(-1)") == "mini-size-save-100"
    assert await page.input_value("#mini-size-range") == "100"
    await page.evaluate("chrome.webview.listener({data:'mini-size-150-temporary'})")
    assert await page.input_value("#quick-mini-size-range") == "150"
    assert "仅本次生效" in await page.evaluate("historyLog.at(-1)")
    await page.evaluate("chrome.webview.listener({data:'mini-size-151'})")
    assert await page.input_value("#mini-size-range") == "150"
    assert await page.evaluate("sent.length") == 0


async def test_mini_layout_preview_stays_in_main_and_defers_game_entry(component):
    page = component
    await page.evaluate("""() => {
        window.hostEvent=data=>chrome.webview.listener({data});
        hostEvent('mini-pass-on');
        $('version').textContent='数据 16.24';
        windowMessages.length=0;
    }""")
    assert await page.is_visible("#adjust-mini") and await page.is_hidden("#mini-strip")
    for width in [320, 390, 416, 568, 960, 1366]:
        await page.set_viewport_size({"width": width, "height": 832})
        assert await page.evaluate("""() => {
            const b=$('adjust-mini').getBoundingClientRect();
            return b.right<=innerWidth && b.left>=0 && b.width>60 &&
              document.querySelector('.topbar').scrollWidth<=innerWidth;
        }""")
        if os.getenv("PILOT_COMPONENT_SHOTS") and width in (390, 568, 1366):
            await page.locator(".topbar").screenshot(path=ROOT / ".build" / f"layout-{width}.png")
    await page.evaluate("$('adjust-mini').onclick()")
    assert await page.evaluate("windowMessages.at(-1)") == "mini-layout-edit"
    assert await page.get_attribute("#adjust-mini", "aria-pressed") == "true"
    assert await page.inner_text("#adjust-mini") == "完成调整"
    await page.evaluate("""() => {
        state.phase='IN_GAME'; state.match_number=17;
        state.champion={id:"157",name:"亚索"};
        state.build={champion:state.champion,slots:[],threat:{ratio_ad:.6}};
        state.selected=[null,null,null,null];
        state.vision={enabled:true,status:"active",four_cards:"blocked"};
        document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}));
        hostEvent("mini-layout-open-custom");
    }""")
    assert await page.is_hidden("#mini-strip")
    assert await page.evaluate("!windowMessages.some(m=>m==='game-start'||m==='four-blocked')")
    await page.evaluate("$('adjust-mini').onclick()")
    assert await page.is_visible("#mini-strip") and await page.is_hidden("#adjust-mini")
    assert await page.evaluate("windowMessages.filter(m=>m==='game-start').length===1")
    assert await page.evaluate("windowMessages.includes('mini-layout-done')")
    assert await page.evaluate("windowMessages.includes('four-blocked')")
    await page.evaluate("""() => {
        state.vision.four_cards='none';
        hostEvent("mini-off");
        $('settings').onclick();
    }""")
    assert await page.is_visible("#mini-layout-edit")
    assert "手动调整" in await page.inner_text("#mini-size-hint")
    assert await page.is_checked("#mini-pass")
    await page.evaluate("$('mini-layout-reset').onclick()")
    assert await page.evaluate("windowMessages.at(-1)") == "mini-layout-reset"
    assert "自动适配" in await page.inner_text("#mini-size-hint")
    await page.evaluate("$('mini-layout-edit').onclick()")
    assert "松手自动保存" in await page.inner_text("#mini-layout-note")
    await page.evaluate("hostEvent('mini-layout-open-custom-temporary')")
    assert "仅本次生效" in await page.inner_text("#mini-layout-note")
    await page.evaluate("hostEvent('mini-layout-closed-custom-temporary')")
    assert "仅本次生效" in await page.evaluate("historyLog.at(-1)")
    assert await page.evaluate("sent.length===0 && $('coach-settings').open")


async def test_mouse_pass_follows_native_state_including_temporary_mini(component):
    page = component
    await page.evaluate("""() => {
        window.emitMini = data => chrome.webview.listener({data});
        emitMini('mini-pass-on');
        Object.assign(state,{phase:'IN_GAME',champion:{name:'卡蜜尔',id:'164'},
            build:{champion:{id:'164'},slots:[],threat:{ratio_ad:.5}},
            selected:[null,null,null,null],vision:{enabled:true,auto_record:true,status:'active'}});
    }""")
    assert await page.is_checked("#mini-pass")
    assert await page.is_hidden("#mini-pass-note")
    await page.set_viewport_size({"width": 300, "height": 230})
    for mode in ("mini-auto", "mini-on"):
        await page.evaluate("mode => { emitMini('mouse-pass-active'); emitMini(mode) }", mode)
        assert await page.is_visible("#mini-pass-note")
        assert await page.evaluate(
            "$('mini-strip').inert && document.body.scrollWidth <= innerWidth"
        )
        assert not await page.locator("#pin:visible,#mini-opacity:visible").count()
        assert await page.is_visible("#mini") and await page.inner_text("#mini-label") == "展开"
        await page.wait_for_function("windowMessages.some(s=>s.startsWith('mini-expand:'))")
        await page.evaluate("emitMini('expand-mounted')")
        assert await page.is_hidden("#mini") and await page.evaluate(
            "$('mini').getBoundingClientRect().width>40"
        )
        assert "悬停" in await page.inner_text("#mini-offers")
        await page.evaluate("emitMini('mouse-pass-idle');emitMini('mini-off')")
        assert await page.is_hidden("#mini-pass-note")
        assert await page.evaluate(
            "!$('mini-strip').inert && !document.body.classList.contains('expand-mounted')"
        )
        await page.evaluate("windowMessages.length=0")
    await page.evaluate("emitMini('mini-on');emitMini('mouse-pass-unavailable')")
    assert await page.is_visible("#mini")
    assert await page.is_hidden("#mini-pass-note")
    await page.evaluate("emitMini('mini-off');$('mini-pass').click()")
    assert await page.evaluate("windowMessages.at(-1)") == "mini-pass-off"
    assert await page.evaluate("sent.length") == 0


async def test_expand_anchor_tracks_rounded_edges_and_ignores_late_reply(component):
    page = component
    await page.evaluate("""() => {
        const emit = data => chrome.webview.listener({data});
        Object.assign(state, {phase:'IN_GAME',champion:{id:'164', name:'卡蜜尔'},
            build:{champion:{id:'164'},slots:[],threat:{ratio_ad:.5}},
            selected:[null,null,null,null],vision:{enabled:true,status:'active'}});
        window.lastExpand = ()=>windowMessages.filter(x=>x.startsWith('mini-expand:')).at(-1);
        emit("mini-on");emit("mouse-pass-active");
    }""")
    for width, height in ((390, 196), (390, 100), (310, 164), (300, 100), (586, 295)):
        await page.set_viewport_size({"width": width, "height": height})
        await page.wait_for_function(
            "lastExpand()?.startsWith('mini-expand:'+innerWidth+','+innerHeight+',')"
        )
        coords = await page.evaluate("""() => {
            const b = $('mini').getBoundingClientRect();
            const geometry = [innerWidth,innerHeight,b.left,b.top,b.right,b.bottom].map(Math.round);
            if (lastExpand() !== "mini-expand:"+geometry.join(",")) throw Error(lastExpand());
            return geometry;
        }""")
        _, _, left, top, right, bottom = coords
        assert 0 < width - right <= 0.04 * width and 0 <= top <= 10
        assert right - left == 58 and 18 <= bottom - top <= 32
        await page.evaluate("chrome.webview.listener({data:'expand-mounted'})")
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    await page.evaluate("chrome.webview.listener({data:'expand-fallback'})")
    assert "托盘" in await page.inner_text("#mini-pass-note")
    await page.evaluate("""() => {
        for (const data of ["mouse-pass-idle","mini-off","expand-mounted"])
            chrome.webview.listener({data});
        windowMessages.length=0;
    }""")
    await page.set_viewport_size({"width": 960, "height": 720})
    await page.evaluate("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))")
    assert await page.is_visible("#mini") and await page.inner_text("#mini-label") == "小窗"
    assert await page.evaluate("!lastExpand() && !$('mini-strip').inert")


async def test_auto_game_entry_once_and_manual_expansion(component):
    page = component
    await page.evaluate("""() => {
        windowMessages.length=0;
        window.phase=(phase,match_number=0)=>{
          Object.assign(state,{phase,match_number});
          document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}));
        };
        phase("CHAMP_SELECT");
    }""")
    assert await page.is_hidden("#mini-strip")
    await page.evaluate("phase('IN_GAME',1)")
    assert await page.is_visible("#mini-waiting")
    assert await page.is_hidden("#mini-item")
    assert await page.get_attribute("#pin", "aria-pressed") == "false"
    await page.evaluate("""() => {
        state.champion={id:"157",name:"亚索"};
        state.build={champion:state.champion, slots:[], threat:{ratio_ad:.6}};
        state.selected=[null,null,null,null];
        for(let i=0; i<10; i++) phase('IN_GAME',1);
    }""")
    assert await page.is_hidden("#mini-waiting")
    assert await page.is_visible("#mini-item")
    assert "等待出装数据" in await page.inner_text("#mini-summary")
    await page.evaluate("""() => {
        const backup=state.build;
        state.build=null;
        phase('IN_GAME',1);
        state.build=backup;
        phase('IN_GAME',1);
    }""")
    assert await page.is_visible("#mini-strip")
    await page.evaluate("""() => {
        state.vision={enabled:true,status:"active",four_cards:"blocked"};
        phase("IN_GAME",1);
        state.vision.four_cards="visible";
        phase("IN_GAME",1);
        state.vision.four_cards="none";
        phase("IN_GAME",1);
    }""")
    assert await page.is_visible("#mini-strip")
    assert await page.evaluate("windowMessages.includes('four-blocked')")
    assert await page.evaluate("windowMessages.at(-1)==='four-end'")
    await page.click("#mini")
    await page.evaluate("for(let i=0;i<5;i++) phase('IN_GAME',1)")
    assert await page.is_hidden("#mini-strip")
    assert await page.evaluate("windowMessages.filter(m=>m==='game-start').length") == 1
    # An actual new game, even without an intervening idle snapshot.
    await page.evaluate("phase('IN_GAME',2)")
    assert await page.is_visible("#mini-strip")
    await page.evaluate("phase('POST_GAME')")
    assert await page.is_hidden("#mini-strip")
    assert await page.is_hidden("#mini")
    await page.evaluate("phase('IN_GAME',3)")
    assert await page.is_visible("#mini-strip")
    assert await page.evaluate("sent.length") == 0


async def test_auto_game_setting_respects_dialog_and_demo(component):
    page = component
    await page.evaluate("""() => {
        $('settings').onclick();
        windowMessages.length=0;
        window.startGame=n=>{
            Object.assign(state,{phase:'IN_GAME',match_number:n});
            document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}));
        };
        startGame(1);
    }""")
    assert await page.is_visible("#auto-mini-setting")
    assert await page.is_checked("#auto-mini")
    assert "game-start" not in await page.evaluate("windowMessages")
    await page.evaluate("$('auto-mini').click()")
    assert not await page.is_checked("#auto-mini")
    assert await page.is_checked("#avoid-four")
    await page.evaluate("$('coach-settings').close()")
    await page.wait_for_function("windowMessages.includes('game-start')")
    assert await page.is_hidden("#mini-strip")
    await page.evaluate("""() => {
        $('settings').onclick();
        $('auto-mini').click();
        startGame(2);
    }""")
    assert await page.is_hidden("#mini-strip")
    await page.evaluate("$('coach-settings').close()")
    await page.wait_for_selector("#mini-waiting")
    await page.evaluate("""() => {
        $('mini').click();
        windowMessages.length=0;
        state.mock=true;
        startGame(3);
        chrome.webview.listener({data:"auto-mini-off-temporary"});
    }""")
    assert "仅本次生效" in await page.evaluate("historyLog.at(-1)")
    assert await page.is_hidden("#mini-strip")
    assert "game-start" not in await page.evaluate("windowMessages")
    assert await page.evaluate("sent.length") == 0


async def test_four_card_window_bridge_reacts_to_geometry_not_scores(component):
    page = component
    await page.evaluate("""() => {
        state.champion={name:"亚索",id:"157"};
        state.phase="IN_GAME";
        state.build={champion:state.champion,threat:{ratio_ad:0.4}};
        state.selected=[null,null,null,null];
        state.vision={status:"panel",enabled:true,four_cards:"none"};
        state.offers=[[],[],[],[]];
        window.reportRow=(kind,status="panel")=>{
            state.vision.four_cards=kind;
            state.vision.status=status;
            document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
        };
        document.body.style.minHeight="2300px";
        window.scrollTo(0,362);
        windowMessages.length=0;
        reportRow("none");
        reportRow("visible");
        reportRow("blocked","paused");
    }""")
    assert "four-blocked" not in await page.evaluate("windowMessages")
    await page.evaluate("""() => {
        reportRow("blocked");
        for (let i=0;i<5;i++) reportRow("blocked","active");
    }""")
    assert await page.evaluate("windowMessages.filter(m=>m==='four-blocked').length") == 1
    await page.evaluate("""() => {
        chrome.webview.listener({data:"mini-auto"});
        reportRow("visible");
        reportRow("visible","active");
    }""")
    assert await page.is_visible("#mini-strip")
    assert "自动避让" in await page.inner_text("#mini-title")
    assert "本轮" in await page.get_attribute("#mini", "title")
    assert await page.evaluate("windowMessages.at(-1)") == "four-visible"
    assert await page.evaluate("scrollY") == 0
    await page.evaluate("""() => {
        state.reviewing=true;
        reportRow("none","active");
        chrome.webview.listener({data:"mini-off"});
    }""")
    assert await page.evaluate("windowMessages.at(-1)") == "four-end"
    assert not await page.is_visible("#mini-strip")
    assert await page.evaluate("scrollY") == 362
    assert not await page.evaluate("sent.length")


async def test_four_card_setting_and_open_dialog_protect_manual_work(component):
    page = component
    await page.evaluate("""() => {
        state.champion={name:"亚索",id:"157"};
        state.phase="IN_GAME";
        state.build={champion:state.champion,threat:{ratio_ad:0.4}};
        state.selected=[null,null,null,null];
        state.vision={status:"panel",enabled:true,four_cards:"blocked"};
        $('settings').onclick();
        windowMessages.length=0;
        document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
    }""")
    assert await page.is_visible("#avoid-four-setting")
    assert await page.is_checked("#avoid-four")
    assert "four-blocked" not in await page.evaluate("windowMessages")
    await page.evaluate("$('avoid-four').click()")
    assert "avoid-four-off" in await page.evaluate("windowMessages")
    assert not await page.is_checked("#avoid-four")
    await page.evaluate("$('coach-settings').close()")
    await page.evaluate("document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}))")
    assert "four-blocked" not in await page.evaluate("windowMessages")
    await page.evaluate("""() => {
        $('settings').onclick();
        $('avoid-four').click();
    }""")
    assert await page.is_checked("#avoid-four")
    assert "four-blocked" not in await page.evaluate("windowMessages")
    await page.evaluate("$('coach-settings').close()")
    await page.wait_for_function("windowMessages.includes('four-blocked')")
    await page.evaluate("chrome.webview.listener({data:'avoid-four-off-temporary'})")
    assert "仅本次生效" in await page.evaluate("historyLog.at(-1)")
    assert not await page.evaluate("sent.length")


async def test_four_card_reroll_placeholders_in_full_and_temporary_panel(component, db):
    page = component
    labels = [db["augments"][key]["name"] for key in ("3086", "1373", "1038", "2140", "1048")]
    await page.evaluate(
        """labels => {
        byID=Object.fromEntries(labels.map((name,i)=>[String(i+1),{name,id:String(i+1),rarity:'Gold'}]));
        const cards=labels.map((name,i)=>({id:String(i+1),value:60-i*5,best:!i,reason:'本局推荐',
          games:480,win_rate:.529,tier:'high'}));
        state.champion={name:'亚索',id:'157'};
        state.phase='IN_GAME';
        state.selected=[null,null,null,null];
        state.build={champion:state.champion,threat:{ratio_ad:0.4},slots:[]};
        state.vision={status:'active',enabled:true,four_cards:'visible'};
        $('sample-cards').hidden=false;
        window.reroll = (slot,ready) => {
            state.offers=cards.slice(0,4).map((c,i)=>i===slot ? (ready ? [cards[4]] : []) : [c]);
            paintAugments();
            document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}));
        };
        reroll(0,false);
        chrome.webview.listener({data:'mini-auto'});
    }""",
        labels,
    )
    for slot in range(4):
        await page.evaluate("slot=>reroll(slot,false)", slot)
        assert await page.locator("#quick-mount .quick-list").count() == 4
        assert await page.locator("#mini-offers.four-offers button").count() == 4
        assert (
            await page.locator("#quick-mount .quick-list").nth(slot).locator(".waiting").count()
            == 1
        )
        assert (
            await page.locator("#mini-offers button").nth(slot).get_attribute("data-lock") is None
        )
        await page.evaluate("slot=>reroll(slot,true)", slot)
        expected = [str(i + 1) if i != slot else "5" for i in range(4)]
        for group in ("#mini-offers", "#quick-mount"):
            assert (
                await page.locator(group + " [data-lock]").evaluate_all(
                    "nodes=>nodes.map(x=>x.dataset.lock)"
                )
                == expected
            )
    assert "mini-off" not in await page.evaluate("windowMessages")


async def test_sync_progress_shows_counts_and_recovers_after_error(component):
    page = component
    await page.evaluate("""() => {
        state.sync={running:true,percent:42,message:"下载并校验数据文件 · 16/20"};
        paintSync();
    }""")
    assert await page.is_visible("#sync-note") and await page.is_disabled("#sync")
    assert "16/20" in await page.inner_text("#sync-note")
    assert await page.get_attribute("#sync-progress", "value") == "42"
    assert await page.inner_text("#sync-text") == "同步 42%"
    for width in (1024, 320):
        await page.set_viewport_size({"width": width, "height": 720})
        assert await page.evaluate("$('sync-note').scrollWidth<=$('sync-note').clientWidth")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.locator("#sync-note").screenshot(path=ROOT / ".build" / f"sync-{width}.png")
    await page.evaluate("state.sync.running=false;paintSync()")
    assert not await page.is_visible("#sync-note")
    assert await page.is_enabled("#sync") and await page.inner_text("#sync-text") == "同步数据"


async def test_sync_check_shows_route_and_recovers_on_narrow_panel(component):
    page = component
    await page.evaluate("""() => {
        window.actions = [];
        window.action = name => actions.push(name);
        state.sync = {stage:"meta", done:0, total:2, running:true, percent:0,
          message:"获取版本清单 · 0/2 · GitHub 原站"};
        paintSync();
    }""")
    assert await page.inner_text("#sync-text") == "检查中"
    assert not await page.is_visible("#sync-progress")
    await page.wait_for_function("$('sync-elapsed').textContent !== '已等 0 秒'")
    for source in ("GH-Proxy", "GitHub 官方接口"):
        await page.evaluate(
            """source => {
                state.sync.message = "获取版本清单 · 0/2 · " + source;
                paintSync();
            }""",
            source,
        )
        assert source in await page.inner_text("#sync-note")
    assert await page.inner_text("#sync-elapsed") != "已等 0 秒"
    for width in (1024, 446, 320):
        await page.set_viewport_size({"width": width, "height": 640})
        assert await page.evaluate("$('sync-note').scrollWidth <= $('sync-note').clientWidth")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.locator("#sync-note").screenshot(path=ROOT / ".build" / f"check-{width}.png")
    await page.click("#sync-cancel")
    assert await page.evaluate("actions") == ["sync/cancel"]
    await page.evaluate("""() => {
        state.sync = {running:false, failed:true, percent:0,
          message:"版本检查超时，请检查网络或代理。继续使用本地数据"};
        paintSync();
    }""")
    assert await page.evaluate("syncClock === null")
    assert await page.is_enabled("#sync")
    assert not await page.is_visible("#sync-cancel")
    for width in (1024, 446, 320):
        await page.set_viewport_size({"width": width, "height": 640})
        assert await page.evaluate("$('sync-note').scrollWidth <= $('sync-note').clientWidth")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.locator("#sync-note").screenshot(path=ROOT / ".build" / f"error-{width}.png")
    await page.click("#sync-dismiss")
    await page.evaluate("paintSync()")
    assert not await page.is_visible("#sync-note")
    await page.evaluate("""() => {
        state.sync.running = true;
        state.sync.failed = false;
        paintSync();
        state.sync.running = false;
        state.sync.failed = true;
        paintSync();
    }""")
    await page.click("#sync-retry")
    assert await page.evaluate("actions.at(-1)") == "sync"


async def test_release_notice_is_deferred_and_link_is_pinned(component):
    page = component
    await page.evaluate(
        """() => {
          state.update = {enabled:true,current:"1.9.0",latest:"1.10.0",
            available:true,checked_at:1800000000,url:"https://example.invalid"};
          window.push = phase => {
            state.phase = phase;
            document.dispatchEvent(new Event("pilot-state"));
          };
          push("IN_GAME");
        }"""
    )
    assert not await page.is_visible("#update-note")
    await page.evaluate('push("CHAMP_SELECT")')
    assert not await page.is_visible("#update-note")
    await page.evaluate('push("POST_GAME")')
    assert await page.is_visible("#update-note")
    await page.evaluate("$('dismiss-update').onclick()")
    await page.evaluate('push("IDLE")')
    assert not await page.is_visible("#update-note")
    await page.evaluate("state.update.latest='1.11.0'; push('IDLE')")
    assert await page.is_visible("#update-note")
    await page.evaluate("$('show-update').onclick()")
    assert await page.is_visible("#update-section")
    assert await page.inner_text("#update-current") == "v1.9.0"
    assert await page.inner_text("#update-latest") == "v1.11.0"
    assert await page.get_attribute("#release-link", "href") == (
        "https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/tag/v1.11.0"
    )
    assert await page.get_attribute("#release-link", "rel") == "noopener noreferrer"
    assert await page.evaluate("sent.length") == 0
    for width in (1024, 480, 375, 320):
        await page.set_viewport_size({"width": width, "height": 610})
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.locator("#coach-settings").screenshot(
                path=ROOT / ".build" / f"update-{width}.png"
            )
        assert await page.evaluate(
            "['coach-settings','update-section'].every(id => $(id).scrollWidth <= $(id).clientWidth)"
        )


async def test_manual_update_check_offline_and_toggle(component):
    page = component
    await page.evaluate(
        """() => {
          state.update={current:"1.2.3",enabled:true};
          $('settings').onclick();
          document.querySelector('[data-page=update]').onclick();
        }"""
    )
    await page.evaluate("$('auto-update').checked=false; $('auto-update').onchange()")
    assert not await page.is_checked("#auto-update")
    assert await page.is_enabled("#check-update")
    await page.evaluate("$('check-update').onclick()")
    assert await page.is_disabled("#check-update")
    assert await page.evaluate("sent") == [
        ["/api/update/settings", {"enabled": False}],
        ["/api/update/check", {}],
    ]
    await page.evaluate(
        """Object.assign(state.update,{checking:false,failed:true});
        document.dispatchEvent(new Event("pilot-state"))"""
    )
    assert await page.is_enabled("#check-update")
    assert "稍后重试" in await page.inner_text("#update-status")
    assert (await page.get_attribute("#release-link", "href")).endswith("/releases/latest")
    await page.evaluate(
        """Object.assign(state.update,{latest:"1.2.3",failed:false});
        document.dispatchEvent(new Event("pilot-state"))"""
    )
    assert "已是最新正式版" in await page.inner_text("#update-status")
    assert not await page.is_visible("#release-link")
    await page.evaluate("state.mock=true; document.dispatchEvent(new Event('pilot-state'))")
    assert await page.is_disabled("#check-update")
    assert await page.is_disabled("#auto-update")


async def test_desktop_upgrade_download_ready_and_game_guard(component):
    page = component
    await page.evaluate("""() => {
      state.update = {current:"0.11.4", latest:"0.12.0", checked_at:1800000000, enabled:true,
        available:true, url:"https://ignored.invalid"};
      state.phase = "IDLE";
      state.sync = {running:false};
      window.emit = data => chrome.webview.listener({data:"upgrade:" + data});
      window.frame = data => emit("0.12.0:github:" + data);
      window.repaint = () => document.dispatchEvent(new Event("pilot-state"));
      repaint();
      $("show-update").click();
    }""")
    assert not await page.is_visible("#download-update")
    await page.evaluate("emit('idle')")
    assert await page.is_visible("#download-update")
    assert not await page.is_checked("#update-proxy")
    assert await page.evaluate("windowMessages.filter(x=>x.startsWith('upgrade-'))") == [
        "upgrade-status"
    ]
    await page.click("#download-update")
    assert await page.evaluate("windowMessages.at(-1)") == "upgrade-github:0.12.0"
    await page.evaluate("frame('checking');frame('progress:41943040:83886080')")
    assert await page.inner_text("#update-percent") == "50%"
    assert "40.0 / 80.0 MB" in await page.inner_text("#update-status")
    assert await page.is_visible("#cancel-update")
    assert not await page.is_visible("#download-update")
    assert not await page.is_visible("#install-update")
    for width in (640, 446, 320):
        await page.set_viewport_size({"width": width, "height": 620})
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.locator("#coach-settings").screenshot(
                path=ROOT / ".build" / f"transfer-{width}.png"
            )
        assert await page.evaluate(
            "['coach-settings','update-section'].every(id => $(id).scrollWidth <= $(id).clientWidth)"
        )
    await page.evaluate("frame('verifying');frame('ready');$('coach-settings').close()")
    assert "已就绪" in await page.inner_text("#update-summary")
    await page.click("#show-update")
    assert "SHA-256" in await page.inner_text("#update-status")
    assert await page.is_enabled("#install-update")
    if os.getenv("PILOT_COMPONENT_SHOTS"):
        await page.locator("#coach-settings").screenshot(path=ROOT / ".build" / "ready-320.png")
    for change in (
        {"phase": "CHAMP_SELECT"},
        {"phase": "IN_GAME"},
        {"phase": "IDLE", "ready": "pending"},
        {"ready": "", "live": True},
        {"live": False, "sync": {"running": True}},
    ):
        await page.evaluate("change=>{Object.assign(state,change);repaint()}", change)
        assert await page.is_disabled("#install-update")
        await page.evaluate("$('install-update').onclick()")
    assert not await page.evaluate("windowMessages.includes('upgrade-install')")
    await page.evaluate("state.phase='POST_GAME';state.sync.running=false;repaint()")
    await page.click("#install-update")
    assert await page.evaluate("windowMessages.at(-1)") == "upgrade-install"
    await page.evaluate("frame('preparing')")
    assert await page.is_disabled("#install-update")
    await page.evaluate("frame('blocked')")
    assert await page.is_enabled("#install-update")
    await page.click("#cancel-update")
    assert await page.evaluate("windowMessages.at(-1)") == "upgrade-cancel"
    await page.evaluate("frame('cancelled')")
    assert "已取消" in await page.inner_text("#update-status")
    assert await page.is_visible("#download-update")
    assert not await page.evaluate("sent.length")


async def test_desktop_upgrade_failure_retry_and_manual_proxy(component):
    page = component
    await page.set_viewport_size({"width": 446, "height": 610})
    await page.evaluate("""() => {
      state.update = {current:"0.11.4", latest:"0.12.0", enabled:false, available:true};
      state.phase = "IDLE";
      window.emit = data => chrome.webview.listener({data:"upgrade:" + data});
      emit("idle");
      $("settings").click();
      document.querySelector("[data-page=update]").click();
    }""")
    assert await page.is_visible("#download-update")
    assert not await page.is_visible("#update-note")
    if os.getenv("PILOT_COMPONENT_SHOTS"):
        await page.locator("#coach-settings").screenshot(path=ROOT / ".build" / "download-446.png")
    await page.click("#download-update")
    await page.evaluate("emit('0.12.0:github:error:network')")
    assert "下载中断" in await page.inner_text("#update-status")
    assert await page.is_visible("#release-link")
    await page.check("#update-proxy")
    await page.click("#download-update")
    assert await page.evaluate("windowMessages.at(-1)") == "upgrade-proxy:0.12.0"
    await page.evaluate("emit('0.12.0:proxy:progress:123:1000')")
    assert "GH-Proxy" in await page.inner_text("#update-status")
    await page.evaluate("emit('0.12.0:proxy:error:integrity')")
    assert "SHA-256" in await page.inner_text("#update-status")
    assert not await page.is_visible("#install-update")
    await page.evaluate("state.mock=true;document.dispatchEvent(new Event('pilot-state'))")
    assert not await page.is_visible("#download-update")
    assert not await page.is_visible("#install-update")


async def test_isolated_pin_and_api(component):
    page = component
    assert await page.is_visible("#pin")
    await page.evaluate("$('pin').onclick()")
    assert await page.get_attribute("#pin", "aria-pressed") == "true"
    assert await page.inner_text("#pin-label") == "已置顶"
    await page.evaluate("$('pin').onclick()")
    assert await page.get_attribute("#pin", "aria-pressed") == "false"
    await page.evaluate("$('open-settings').onclick()")
    assert await page.is_visible("#api-url") and await page.input_value("#api-key") == ""
    assert "留空" in await page.get_attribute("#api-key", "placeholder")
    await page.evaluate("$('test-coach').onclick()")
    assert "35 毫秒" in await page.inner_text("#test-result")
    assert await page.evaluate("sent[0][1].api_key === ''")
    for width, height in [(1366, 768), (960, 640), (440, 520), (340, 440)]:
        await page.set_viewport_size({"width": width, "height": height})
        assert await page.evaluate("""() => {
          const el = $('coach-settings');
          const button = $('save-coach').getBoundingClientRect();
          return button.bottom<=innerHeight && el.scrollWidth <= el.clientWidth && el.clientHeight <= innerHeight &&
            document.documentElement.scrollWidth <= innerWidth;
        }""")
        if os.getenv("PILOT_COMPONENT_SHOTS") and width in (1366, 440):
            await page.screenshot(path=ROOT / ".build" / f"api-{width}.png")
        await page.evaluate("() => { $('api-key').scrollIntoView({block:'nearest'}); }")
        assert await page.evaluate("""() => $('api-key').getBoundingClientRect().bottom <=
          $('save-coach').parentNode.getBoundingClientRect().top""")
        await page.evaluate("$('coach-settings').scrollTop=0")
    await page.evaluate("document.documentElement.style.fontSize = '18px'")
    await page.evaluate("$('test-coach').onclick()")
    assert await page.evaluate("""() => {
      const status = $('test-result').getBoundingClientRect();
      return status.top > 0 && status.bottom <= $('save-coach').parentNode.getBoundingClientRect().top;
    }""")
    await page.evaluate("() => { $('clear-key').checked=true; $('clear-key').onchange() }")
    assert await page.is_disabled("#ai-enabled") and await page.is_disabled("#test-coach")
    await page.evaluate("""() => {
      $('clear-key').checked=false; $('clear-key').onchange();
      $('ai-enabled').checked=true; $('api-key').value="test-only-key";
      return $('coach-config').onsubmit({preventDefault(){}});
    }""")
    assert await page.evaluate("sent.length===3 && sent[2][1].api_key==='test-only-key'")
    assert await page.input_value("#api-key") == "" and not await page.is_visible("#coach-settings")


async def test_api_reopen_before_previous_close_event(component):
    """A close event is queued. It may arrive after the next showModal()."""
    p = component
    await p.evaluate("""async () => {
        await $('settings').onclick();
        const modal = $('coach-settings');
        const closed = new Promise(resolve=>modal.addEventListener('close',resolve,{once:true}));
        const original = jsonAPI;
        jsonAPI = async (path, opts) => {
          if (path==='/api/coach/settings') await closed;
          return original(path,opts);
        };
        modal.close();
        const opening=$('open-settings').onclick();
        await closed;
        await opening;
    }""")
    assert await p.is_visible("#coach-settings")
    assert await p.is_enabled("#save-coach"), await p.inner_text("#test-result")
    assert await p.input_value("#api-model") == "test-model"
    assert await p.is_enabled("#api-url")


async def test_api_read_is_not_a_barrier_to_local_save(component):
    p = component
    await p.evaluate("""() => {
      const original=jsonAPI;
      jsonAPI=(path,opts={})=>path==='/api/coach/settings' && !opts.method ?
        new Promise(()=>{}) : original(path,opts);
      $('settings').onclick();
      document.querySelector('[data-page=api]').onclick();
    }""")
    assert await p.is_enabled("#api-url"), await p.inner_text("#test-result")
    assert await p.is_enabled("#save-coach")
    await p.evaluate("""async () => {
      $('api-url').value='https://example.invalid/v1';
      $('api-model').value='manual';
      $('api-key').value='temp-only';
      await $('coach-config').onsubmit({preventDefault(){}});
    }""")
    assert await p.evaluate(
        "sent.length===1 && sent[0][0]==='/api/coach/settings' && sent[0][1].model==='manual'"
    )
    assert not await p.is_visible("#coach-settings")
    assert await p.input_value("#api-key") == ""


async def test_api_late_read_never_replaces_manual_provider_or_key(component):
    page = component
    await page.evaluate("""() => {
      const original = jsonAPI;
      window.requests=[];
      jsonAPI = async (path,opts={})=>{
        requests.push(path);
        if (path==='/api/coach/settings' && !opts.method)
          await new Promise(res=>window.releaseOld=res);
        return original(path,opts);
      };
      $('settings').onclick();
      document.querySelector('[data-page=api]').onclick();
      for (const [name,value] of [['api-url','https://manual.invalid/v1'],['api-model','mine'],['api-key','new-test']]) {
        $(name).value=value;
        $(name).dispatchEvent(new Event('input',{bubbles:true}));
      }
      document.querySelector('[data-page=client]').onclick();
      document.querySelector('[data-page=api]').onclick();
      releaseOld();
    }""")
    await page.wait_for_function("!$('clear-key-label').hidden")
    assert await page.evaluate("requests") == ["/api/coach/settings"]
    assert await page.input_value("#api-url") == "https://manual.invalid/v1"
    assert await page.input_value("#api-model") == "mine"
    assert await page.input_value("#api-key") == "new-test"
    assert await page.is_enabled("#save-coach")


async def test_api_timeout_retry_and_no_auto_resubmit(component):
    page = component
    await page.clock.install()
    await page.evaluate("""() => {
        window.reads = 0; window.writes=0;
        const original=jsonAPI;
        jsonAPI=(path,opts={})=>{
            if (path==='/api/coach/settings') {
              if ((!opts.method && ++reads===1) || (opts.method && ++writes===1))
                return new Promise(()=>{});
            }
            return original(path,opts);
        };
        $('open-settings').onclick();
    }""")
    await page.clock.fast_forward(3200)
    assert "超时" in await page.inner_text("#test-result")
    assert await page.is_enabled("#retry-coach") and await page.is_enabled("#save-coach")
    await page.evaluate("$('coach-config').onsubmit({preventDefault(){}})")
    assert await page.evaluate("writes") == 0
    await page.evaluate("$('retry-coach').onclick()")
    assert await page.input_value("#api-model") == "test-model"
    await page.evaluate("""() => {
       $('api-key').value='safe-placeholder';
       $('coach-config').requestSubmit();
       $('coach-config').requestSubmit();
    }""")
    assert await page.is_disabled("#save-coach")
    await page.clock.fast_forward(7000)
    assert "未确认" in await page.inner_text("#test-result")
    assert await page.evaluate("writes") == 1
    assert await page.is_enabled("#save-coach")
    assert await page.input_value("#api-key") == "safe-placeholder"
    assert "safe-placeholder" not in await page.inner_text("#test-result")
    await page.evaluate("$('coach-config').requestSubmit()")
    assert await page.evaluate("writes") == 2
    assert await page.is_hidden("#coach-settings")


async def test_cancel_provider_test_and_save_immediately(component):
    page = component
    await page.evaluate("""async () => {
       const original=jsonAPI;
       window.canceled=0;
       jsonAPI=(path,opts={})=>{
         if (path==='/api/coach/test') {
           opts.signal.addEventListener("abort",()=>canceled++);
           return new Promise(()=>{});
         }
         return original(path,opts);
       };
       await $('open-settings').onclick();
       $('test-coach').onclick();
    }""")
    await page.wait_for_function("$('test-coach').textContent==='取消测试'")
    assert await page.is_enabled("#save-coach")
    await page.evaluate("$('coach-config').onsubmit({preventDefault(){}})")
    assert await page.evaluate(
        "canceled === 1 && sent.length === 1 && sent[0][0]==='/api/coach/settings'"
    )
    assert await page.is_hidden("#coach-settings")


async def test_vision_pause_reasons_and_panel_focus_in_both_views(component):
    page = component
    await page.evaluate("""() => {
        state.champion={name:"卡蜜尔",id:"164"};
        state.phase="IN_GAME";
        state.build={champion:state.champion,threat:{ratio_ad:0.5}};
        state.selected=[null,null,null,null];
        $('mini').onclick();
    }""")
    for status, label, help_text in (
        ("display", "检查显示器", "显示器"),
        ("permission", "无法核对游戏窗口", "运行权限"),
        ("paused", "识别暂停", "切回游戏"),
        ("covered", "请移开助手", "小窗"),
        ("panel", "识别中", ""),
        ("active", "识别中", ""),
    ):
        await page.evaluate(
            """status => {
            state.vision={enabled:true,status};
            document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
        }""",
            status,
        )
        assert label in await page.text_content("#vision-status")
        assert label in await page.text_content("#mini-title")
        assert help_text in await page.text_content("#mini-offers")
        assert help_text in await page.text_content("#vision-issue")
        assert await page.evaluate("$('vision-issue').hidden") is (not help_text)


async def test_vision_stuck_history_does_not_block_saving_or_reopening(component):
    page = component
    await page.evaluate("""() => {
        const original=jsonAPI;
        jsonAPI=(path,opts) => path==='/api/vision/history' ? new Promise(()=>{}) : original(path,opts);
        $('vision-status').onclick();
    }""")
    await page.wait_for_function("!$('vision-fields').disabled")
    await page.evaluate("""async () => {
        const dialog=$('coach-settings');
        const closed=new Promise(done=>dialog.addEventListener('close',done,{once:true}));
        dialog.close();
        $('vision-status').onclick();
        await closed;
    }""")
    assert await page.is_enabled("#save-vision")
    await page.evaluate("$('save-vision').onclick()")
    assert await page.evaluate("sent.length === 1 && sent[0][0]==='/api/vision/settings'")
    assert await page.is_hidden("#coach-settings")


async def test_form_save_reopen_round_trip_in_memory(component, db, tmp_path):
    """Real JSON reader and profile writes without starting the client or HTTP service."""
    import httpx

    from backend.main import create_app, load_settings
    from backend.preferences import Preferences
    from backend.runtime import Runtime, Services

    page = component
    origin = "http://127.0.0.1:8765"
    settings = load_settings()
    pilot = Runtime(settings, False, Services(db, settings))
    profile = pilot.preferences = Preferences(tmp_path / "配置目录")
    profile.settings.parent.mkdir(parents=True)
    profile.settings.write_text('{"enable_auto_accept": true, "enable_quick_swap": true}', "utf8")
    app = create_app(runtime=pilot)
    app.state.pilot = pilot
    calls = []
    secret = "dummy-test-credential"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=origin) as local:

        async def send_local(path, method, headers, body):
            # The component uses normal fetch headers and serializes the real form.
            assert path == "/api/coach/settings"
            calls.append(method)
            if method == "POST":
                headers["Origin"] = origin
            response = await local.request(method, path, headers=headers, content=body)
            assert secret not in response.text
            assert response.status_code == 200
            return [response.status_code, response.text]

        await page.expose_function("sendLocal", send_local)
        source = (WEB / "app.js").read_text("utf8")
        await page.add_script_tag(
            content=part(source, "async function jsonAPI(", "async function action(")
        )
        await page.evaluate("""() => {
          window.fetch=async (path,opts)=>{
            const [status,text]=await sendLocal(path,opts.method || "GET",opts.headers,opts.body || null);
            return new Response(text,{status,headers:{"content-type":"application/json"}});
          };
          $('settings').onclick();
          document.querySelector('[data-page=api]').onclick();
        }""")
        await page.wait_for_function("!!panelToken")
        assert await page.is_enabled("#api-key") and await page.is_hidden("#clear-key-label")
        await page.evaluate(
            """password=>{
           $('api-url').value='https://example.invalid/v1/chat/completions';
           $('api-model').value='model-fixture';
           $('api-key').value=password;
           $('ai-enabled').checked=true;
           $('coach-config').requestSubmit();
        }""",
            secret,
        )
        await page.wait_for_function("!$('coach-settings').open")
        assert pilot.coach and pilot.coach.client.config.api_key == secret
        assert await page.input_value("#api-key") == ""
        assert profile.public(True)["has_key"]
        await page.evaluate("$('open-settings').onclick()")
        assert await page.input_value("#api-key") == ""
        assert "留空" in await page.get_attribute("#api-key", "placeholder")
        assert await page.input_value("#api-url") == "https://example.invalid/v1"
        assert await page.input_value("#api-model") == "model-fixture"
        assert await page.is_checked("#ai-enabled")
        await page.evaluate("""() => {
            $('api-model').value='updated';
            $('coach-config').requestSubmit();
        }""")
        await page.wait_for_function("!$('coach-settings').open")
        assert pilot.coach.client.config.model == "updated"
        assert pilot.coach.client.config.api_key == secret
        import json

        written = json.loads(profile.settings.read_bytes())
        assert (
            written["enable_auto_accept"] and written["enable_quick_swap"] and written["enable_ai"]
        )
        assert calls == ["GET", "POST", "GET", "POST"]
        assert not pilot.client and not pilot.screen
    await pilot.close()


async def test_isolated_bench_preview(component):
    page = component
    await page.evaluate("""() => {
        let me={id:'222',name:'金克丝',title:'暴走萝莉',win_rate:.52,games:31000,me:true};
        let other={id:'157',name:'亚索',title:'疾风剑豪',win_rate:.48,games:22000};
        state.draft={team:[me],bench:[other],champion_id:me.id,
          comparison:{best:other,other:me,lower:true,difference:.04,cards:[]}};
        $('draft').hidden=false;
        paintDraft();
    }""")
    assert await page.locator("#team-list button").count() == 0
    assert await page.locator("#bench-list [data-bench='157']").count() == 1
    await page.evaluate("previewHero('157')")
    assert "比当前金克丝低 4.0" in await page.inner_text("#bench-compare")
    assert await page.evaluate("state.draft.champion_id==='222' && sent.length===0")
    await page.evaluate("() => {state.draft.bench=[];state.draft.comparison=null;paintDraft()}")
    assert await page.is_hidden("#bench-compare") and await page.evaluate("benchPreview === null")


async def test_three_opening_cards_preserve_order_until_local_pick(component):
    page = component
    await page.evaluate("""() => {
        const hand=["拉克丝","金克丝","亚索"].map((name,i)=>({
          id:["99","222","157"][i], name, title:["光辉女郎","暴走萝莉","疾风剑豪"][i],
          win_rate:[.487,.524,.543][i], games:12015, best:i===2,augments:["珠光护手","灵魂虹吸"]
        }));
        $('draft').hidden=false;
        state.client_options.quick_swap=true;
        state.draft={opening:hand,team:[],bench:[{...hand[0],id:"81",name:"伊泽瑞尔"}],
          champion_id:null,ticket:"inactive-during-choice",comparison:null};
        paintDraft();
    }""")
    assert await page.locator(".opening-main b").all_inner_texts() == ["拉克丝", "金克丝", "亚索"]
    assert "54.3%" in await page.inner_text(".opening-card.best")
    assert not await page.locator("#opening button,[data-swap]").count()
    for w in (1024, 765, 460, 320):
        await page.set_viewport_size({"width": w, "height": 820})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.locator("#opening").screenshot(path=ROOT / ".build" / f"opening-{w}.png")
    await page.evaluate("state.draft.opening.pop();paintDraft()")
    assert await page.inner_text("#opening-count") == "二选一"
    await page.evaluate("state.draft.opening=null;state.draft.champion_id='222';paintDraft()")
    assert not await page.is_visible("#opening")
    assert await page.locator("#bench-list [data-swap]").count() == 1
    assert await page.evaluate("sent.length") == 0


async def test_isolated_client_switches_and_quick_action(component):
    page = component
    await page.evaluate("$('settings').onclick()")
    assert await page.is_visible("#client-section")
    assert not await page.is_checked("#auto-accept") and not await page.is_checked("#quick-swap")
    await page.evaluate(
        """() => { $('quick-swap').checked=true; return $('quick-swap').onchange(); }"""
    )
    assert await page.evaluate("sent[0][1].quick_swap && !sent[0][1].auto_accept")
    assert "快速换人" in await page.inner_text("#client-badge")
    await page.evaluate(
        """() => { $('auto-accept').checked=true; return $('auto-accept').onchange(); }"""
    )
    assert "自动接受" in await page.inner_text("#client-badge")
    if os.getenv("PILOT_COMPONENT_SHOTS"):
        await page.screenshot(path=ROOT / ".build" / "client.png", animations="disabled")
    await page.evaluate("""() => {
        $('coach-settings').close();
        state.draft={team:[],bench:[{id:'157',name:'亚索',title:'疾风剑豪',win_rate:.54,games:22000}],
          champion_id:'222',ticket:'test-ticket-12345',comparison:null};
        $('draft').hidden=false;
        paintDraft();
        return swapHero($('bench-list').querySelector('[data-swap]'));
    }""")
    assert await page.evaluate("sent[2][0]==='/api/bench/swap' && sent[2][1].champion_id===157")
    assert await page.evaluate("historyLog.at(-1)==='已换为亚索'")


async def test_isolated_vision_form_and_coordinates_never_send_pixels(component):
    page = component
    await page.evaluate("$('vision-status').onclick()")
    await page.wait_for_function("!$('vision-fields').disabled")
    assert await page.is_disabled("#record-on")
    assert await page.is_disabled("#card-scores-on")
    assert await page.is_checked("#card-scores-on")
    assert await page.is_disabled("#ocr-on")
    assert await page.get_attribute("[data-page=vision]", "aria-pressed") == "true"
    await page.evaluate("""() => {
      $('vision-on').checked=true;
      $('vision-on').onchange();
      $('record-on').checked=true;
    }""")
    assert await page.is_enabled("#record-on")
    assert await page.is_enabled("#card-scores-on")
    assert await page.is_enabled("#ocr-on")
    assert await page.is_checked("#ocr-on")
    if os.getenv("PILOT_COMPONENT_SHOTS"):
        await page.screenshot(path=ROOT / ".build" / "vision.png", animations="disabled")
    # In-memory blank bitmap instead of any desktop screenshot or an OS file dialog.
    await page.evaluate("""async () => {
      const input = $('cal-file');
      input.click=()=>{};
      document.querySelector('[data-calibrate=cards]').onclick();
      const sample=document.createElement('canvas');
      sample.width=1920; sample.height=1080;
      const blob = await new Promise(resolve=>sample.toBlob(resolve));
      await input.onchange({target:{files:[blob]}});
      const region=$('cal-image').getBoundingClientRect();
      for(const x of [632,960,1288,1004]){
        $('cal-image').onclick({clientX:region.left+region.width*x/1920,
          clientY:region.top+region.height*436/1080});
      }
    }""")
    assert await page.is_visible("#calibration") and await page.is_enabled("#cal-use")
    await page.evaluate("$('cal-use').onclick()")
    await page.wait_for_function("!$('calibration').open")
    for w in (1200, 460, 340):
        await page.set_viewport_size({"width": w, "height": 600})
        assert await page.evaluate("""() => {
          const el=$('coach-settings');
          return el.scrollWidth<=el.clientWidth && $('save-vision').getBoundingClientRect().bottom<innerHeight;
        }""")
    await page.evaluate("$('card-scores-on').checked=false; $('save-vision').onclick()")
    sent = await page.evaluate("sent[0]")
    assert sent == [
        "/api/vision/settings",
        {
            "enabled": True,
            "auto_record": True,
            "windows_ocr": True,
            "show_card_scores": False,
            "death_recap": False,
            "monitor": 1,
            "cards": {
                "width": 1920,
                "height": 1080,
                "points": [[632, 436], [960, 436], [1288, 436], [1004, 436]],
            },
        },
    ]


async def test_playstyle_controls_live_results_and_score_tooltip(component, db, fixture_json):
    from backend.collectors.lcu_client import LCUSample
    from backend.main import load_settings
    from backend.paths import DATA
    from backend.runtime import Runtime, Services
    from tests.test_playstyles import lock, state

    page = component
    settings = load_settings()
    pilot = Runtime(settings, True, Services(db, settings))
    pilot.receive_lcu(LCUSample("ChampSelect", fixture_json("mock_champ_select.json")))
    draft = state(pilot)
    live = fixture_json("mock_live_allgamedata.json")
    pilot.receive_live(live)
    pilot.receive_cards([["1077"], ["1225"], ["1195"]])
    auto = state(pilot)
    lock(pilot, "on_hit")
    locked = state(pilot)
    preview = pilot.preview(1048)
    lock(pilot, "crit")
    crit = state(pilot)
    cards = list(pilot.svc.advisor.catalog("Jinx"))
    index = (WEB / "index.html").read_text("utf-8")
    script = (WEB / "app.js").read_text("utf-8")
    blocks = part(index, '<section id="style-panel"', '<section id="idle"') + part(
        index, '<div id="ingame"', '<div id="coach-mount"'
    )
    await page.evaluate(
        """markup=>{
      $('sample-cards').innerHTML=markup;
      $('sample-cards').hidden=false;
      $('sample-cards').style.marginTop="18px";
    }""",
        blocks,
    )
    await page.add_script_tag(
        content=part(script, "function paintThreats()", "function paintAugments()")
    )
    await page.add_script_tag(content=part(script, "function showTip(", "function paint()"))
    await page.add_script_tag(content=(WEB / "playstyles.js").read_text("utf-8"))

    def icons(table, keys):
        return {
            key: "data:image/png;base64,"
            + base64.b64encode(
                (DATA / pilot.svc.assets[table][key].lstrip("/")).read_bytes()
            ).decode("ascii")
            for key in keys
            if key in pilot.svc.assets[table]
        }

    images = {
        "items": icons(
            "items", {r["id"] for snap in (auto, locked, crit) for r in snap["build"]["slots"]}
        ),
        "augments": icons(
            "augments",
            {"1077", "1225", "1195", "1048"}
            | {r["id"] for snap in (auto, locked, crit) for r in snap["recommendations"]},
        ),
    }
    await page.evaluate(
        """([draft, snapshots, cards, images, preview])=>{
      assets=images; catalog=cards; byID=Object.fromEntries(cards.map(c=>[c.id,c]));
      document.querySelectorAll('#sample-cards [data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));
      window.display=next=>{
        state=next; $('ingame').hidden=!state.build;
        if (state.build) {paintThreats();paintBuild();paintAugments();}
        document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
      };
      accept=packet=>display(packet.state);
      const fake=jsonAPI;
      jsonAPI=async(url, options)=>{
        if(url.startsWith('/api/preview/'))return preview;
        const result=await fake(url, options);
        if(url==='/api/playstyle')return {state:snapshots[JSON.parse(options.body).style]};
        return result;
      };
      window.snapshots=snapshots;
      display(draft);
    }""",
        [draft, {"auto": auto, "on_hit": locked, "crit": crit}, cards, images, preview],
    )
    assert (
        await page.is_visible("#style-panel") and await page.locator("#style-picks b").count() == 3
    )
    assert "金克丝" in await page.inner_text("#style-picks")
    await page.evaluate("display(snapshots.auto)")
    assert await page.is_hidden("#style-picks")
    assert await page.locator("#results .card").count() == 12
    await page.locator('button[data-style="on_hit"]').click()
    assert await page.get_attribute('[data-style="on_hit"]', "aria-pressed") == "true"
    assert "破败王者之刃" in await page.inner_text("#style-status")
    assert "破败王者之刃" in await page.inner_text("#build .next")
    assert "解除锁定" in await page.inner_text("#style-options")
    assert await page.evaluate("sent[0]") == [
        "/api/playstyle",
        {"champion_id": 222, "style": "on_hit", "ticket": locked["style"]["ticket"]},
    ]
    assert (
        await page.locator("#results button").evaluate_all("rows=>rows.map(b=>b.dataset.lock)")
        == locked["top"]
    )
    for w in (1366, 1024, 850, 480, 340):
        await page.set_viewport_size({"width": w, "height": 940})
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.screenshot(path=ROOT / ".build" / f"playstyles-{w}.png", full_page=True)
        assert await page.evaluate("""document.documentElement.scrollWidth<=innerWidth &&
          Array.from(document.querySelectorAll('#style-panel, .card, .quick-list, .build-row')).every(
            x=>x.scrollWidth<=x.clientWidth+1 && x.scrollHeight<=x.clientHeight+1)"""), w
    await page.set_viewport_size({"width": 1366, "height": 768})
    card = page.locator('#results [data-lock="1225"]')
    assert str(locked["values"]["1225"]) in await card.locator(".rate strong").inner_text()
    assert (
        int(await page.locator('#quick-mount [data-lock="1225"] strong').inner_text())
        == locked["values"]["1225"]
    )
    await page.evaluate("""showTip(document.querySelector('#results [data-lock="1225"]'))""")
    assert "特效流" in await page.inner_text("#card-info")
    assert await page.evaluate("$('card-info').getBoundingClientRect().bottom <= innerHeight")
    await page.evaluate("rarity='Gold';renderResults()")
    assert await page.locator("#results .card.Gold").count() == 12
    await page.evaluate("rarity='';$('search').value='zghs';renderResults()")
    assert await page.locator("#results .card").count() == 1
    assert "珠光护手" in await page.inner_text("#results")
    assert "特效流" in await page.inner_text("#preview")
    await page.locator('[data-style="auto"]').click()
    assert await page.input_value("#search") == "zghs" and await page.evaluate(
        "!state.style.locked"
    )
    await page.evaluate("""() => {
      $('search').value="";renderResults();display({...snapshots.crit,offers:[]});
      window.beforeList=$('results').innerText;
      const rows=snapshots.crit.recommendations.map(r=>({...r,value:r.value-1}));
      display({...snapshots.crit,recommendations:rows,offers:[]});
    }""")
    assert await page.evaluate("beforeList!==$('results').innerText")
    await page.evaluate("display({...state,phase:'POST_GAME',style:null,build:null})")
    assert await page.is_hidden("#style-panel")
    await pilot.close()


async def test_offer_cards_show_scores_and_preserve_left_to_right(component):
    page = component
    await page.evaluate("""() => {
      const sample=$('sample-cards');sample.hidden=false;
      sample.style.cssText='max-width:750px;margin:25px auto';
      const labels=['珠光护手','巨人杀手','秘术冲拳','灵巧','大力'];
      byID=Object.fromEntries(labels.map((name,i)=>[String(i+1),{name,id:String(i+1),rarity:'Prismatic'}]));
      const cards=labels.map((name,i)=>({id:String(i+1),value:75-i*5,best:!i,reason:'已选暴击联动 · 契合射手路线',
        games:15670,win_rate:.529,tier:"high"}));
      state.vision={auto_record:true};
      state.selected=['5',null,null,null];
      state.auto_ids=['5'];state.build={slots:[]};state.offers=[[cards[0]],[cards[1]],[cards[2],cards[3]]];
      paintAugments();
    }""")
    assert await page.locator("#quick-mount button").count() == 4
    assert await page.locator("#quick-mount .best strong").inner_text() == "75"
    assert "优先推荐" in await page.locator("#quick-mount .best").inner_text()
    assert "相似候选" in await page.locator("#quick-mount .collided").inner_text()
    assert await page.locator("#slots .auto-tag").inner_text() == "自动"
    for w in (1100, 480, 340):
        await page.set_viewport_size({"width": w, "height": 768})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.screenshot(path=ROOT / ".build" / f"offers-{w}.png")
    await page.evaluate("""() => {
        state.offers.push([state.offers[2].pop()]);
        paintAugments();
    }""")
    assert await page.locator(".four-offers .quick-order small").all_text_contents() == [
        "第 1 张",
        "第 2 张",
        "第 3 张",
        "第 4 张",
    ]
    for w in (1280, 930, 480, 340):
        await page.set_viewport_size({"width": w, "height": 740})
        assert await page.evaluate("""document.documentElement.scrollWidth<=innerWidth &&
           Array.from(document.querySelectorAll('.quick-list')).every(x=>x.scrollWidth<=x.clientWidth+1)""")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.screenshot(path=ROOT / ".build" / f"four-offers-{w}.png")


async def test_hud_calibration_six_or_four_centres_plus_edge(component):
    page = component
    await page.evaluate("$('vision-status').onclick()")
    await page.wait_for_function("!$('vision-fields').disabled")
    expected = [[600, 930], [640, 930], [680, 930], [600, 970], [640, 970], [680, 970], [616, 930]]
    await page.evaluate(
        """async pts => {
      const input=$('cal-file');
      input.click=()=>{};
      document.querySelector('[data-calibrate=hud]').onclick();
      const sample=document.createElement('canvas');
      sample.width=1920; sample.height=1080;
      const blob=await new Promise(resolve=>sample.toBlob(resolve));
      await input.onchange({target:{files:[blob]}});
      window.mark=([x,y])=>{
        const region=$('cal-image').getBoundingClientRect();
        $('cal-image').onclick({clientX:region.left+region.width*x/1920,
          clientY:region.top+region.height*y/1080});
      };
      pts.slice(0,4).forEach(mark);
    }""",
        expected,
    )
    assert await page.input_value("#cal-count") == "6"
    assert "下排从左数第 2 格" in await page.inner_text("#cal-step")
    await page.evaluate(
        """edge=>{
      $('cal-count').value="4"; $('cal-count').onchange(); mark(edge);
    }""",
        expected[-1],
    )
    assert await page.is_enabled("#cal-use")
    await page.evaluate(
        """pts=>{
      $('cal-count').value="6"; $('cal-count').onchange(); pts.slice(4).forEach(mark);
    }""",
        expected,
    )
    assert await page.is_enabled("#cal-use")
    await page.evaluate("$('cal-use').onclick()")
    await page.wait_for_function("!$('calibration').open")
    await page.evaluate("$('save-vision').onclick()")
    await page.wait_for_function("sent.length>0")
    assert await page.evaluate("sent[0][1].hud.points") == expected


async def test_six_equipped_visible_in_main_and_pass_through_mini(component, db, fixture_json):
    from backend.main import load_settings
    from backend.paths import DATA
    from backend.runtime import Runtime, Services

    page = component
    settings = load_settings()
    settings.enable_icon_matcher = settings.enable_auto_record = True
    services = Services(db, settings)
    pilot = Runtime(settings, True, services)
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    ids = ["1243", "1080", "1195", "1058", "1048", "3081"]
    pilot.receive_equipped(ids)
    pilot.receive_cards([["1105"], ["1205"], ["1206"], ["1077"]])
    snap = pilot.snapshot["state"]
    cards = {k: db["augments"][k] for k in [*ids, "1105", "1205", "1206", "1077"]}
    icons = {}
    for table, keys in (
        ("augments", cards),
        ("items", [row["id"] for row in snap["build"]["slots"]]),
    ):
        icons[table] = {}
        for key in keys:
            path = DATA / services.assets[table][key].lstrip("/")
            icons[table][key] = (
                "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
            )
    await page.evaluate(
        """([snap,cards,icons])=>{
        state=snap; byID=cards; assets=icons;
        $('sample-cards').hidden=false;
        paintAugments();
    }""",
        [snap, cards, icons],
    )
    assert await page.inner_text("#picked") == "6 / 6"
    assert await page.locator("#slots.extended [data-remove]").count() == 6
    for w in [340, 440, 850, 1280]:
        await page.set_viewport_size({"width": w, "height": 760})
        assert await page.evaluate("""Array.from($('slots').children).every(e=>
            e.getBoundingClientRect().right<=innerWidth && e.clientWidth>=42)"""), w
    await page.evaluate("""()=>{
        document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
        $('mini').onclick();
        window.chrome.webview.listener({data:'mouse-pass-active'});
    }""")
    assert await page.is_visible("#mini-pass-note")
    assert await page.locator("#mini-picks.extended > span").count() == 6
    assert await page.locator("#mini-offers .mini-card").count() == 4
    assert await page.locator("#mini-route li").count() == 6
    await page.wait_for_function("""() => [...document.querySelectorAll('#mini-picks img')].length===6 &&
        [...document.querySelectorAll('#mini-picks img')].every(i=>i.naturalWidth)""")
    for offers in [True, False]:
        if not offers:
            await page.evaluate("""()=>{
                state.offers=[];
                document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
            }""")
        for w, h in [
            (300, 100),
            (310, 164),
            (390, 139),
            (390, 159),
            (390, 174),
            (390, 189),
            (310, 190),
            (390, 193),
            (390, 196),
            (505, 245),
            (560, 264),
        ]:
            await page.set_viewport_size({"width": w, "height": h})
            assert await page.evaluate("""() => {
                const images=[...document.querySelectorAll('#mini-picks img,#mini-route img')];
                return images.length===12 && images.every(i=>{
                    const r=i.getBoundingClientRect();
                    return r.width>=12 && r.top>=0 && r.bottom<=innerHeight && r.left>=0 && r.right<=innerWidth;
                }) && document.documentElement.scrollWidth<=innerWidth;
            }"""), (offers, w, h)
            if os.getenv("PILOT_COMPONENT_SHOTS"):
                await page.screenshot(
                    path=ROOT / ".build" / f"six-{offers}-{w}-{h}.png", animations="disabled"
                )
    await pilot.close()


async def test_mini_route_tracks_all_six_items_even_when_next_unchanged(
    component, db, fixture_json
):
    from backend.main import load_settings
    from backend.paths import DATA
    from backend.runtime import Runtime, Services

    page = component
    settings = load_settings()
    services = Services(db, settings)
    pilot = Runtime(settings, services=services)
    live = fixture_json("mock_live_allgamedata.json")
    pilot.receive_live(live)
    initial = pilot.snapshot["state"]
    for enemy in live["allPlayers"]:
        if enemy["team"] != live["allPlayers"][0]["team"]:
            enemy.update(rawChampionName="game_character_displayname_Lux", items=[])
    pilot.receive_live(live)
    revised = pilot.snapshot["state"]
    assert initial["build"]["next_item"]["id"] == revised["build"]["next_item"]["id"]
    assert initial["build"]["slots"][-1]["id"] != revised["build"]["slots"][-1]["id"]
    live["allPlayers"][0]["items"] = [
        {"itemID": int(item["id"]), "slot": i, "count": 1}
        for i, item in enumerate(revised["build"]["slots"])
    ]
    pilot.receive_live(live)
    complete = pilot.snapshot["state"]
    assert complete["build"]["next_item"] is None
    pictures = {}
    for snapshot in (initial, revised, complete):
        for row in snapshot["build"]["slots"]:
            key = row["id"]
            path = DATA / services.assets["items"][key].lstrip("/")
            pictures[key] = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()

    await page.evaluate(
        """images => {
        assets={items:images};
        window.showRoute=snap=>{
            state=snap;
            document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
        };
    }""",
        pictures,
    )
    for n, snap in enumerate((initial, revised, complete)):
        await page.evaluate("snap=>showRoute(snap)", snap)
        rows = snap["build"]["slots"]
        assert await page.is_visible("#mini-route")
        assert await page.locator("#mini-route li").evaluate_all(
            "nodes=>nodes.map(x=>x.dataset.item)"
        ) == [r["id"] for r in rows]
        await page.wait_for_function("""() => {
            const icons=[...document.querySelectorAll('#mini-route img')];
            return icons.length===6 && icons.every(i=>i.naturalWidth && i.naturalHeight);
        }""")
        assert await page.locator("#mini-route .owned i").count() == sum(r["owned"] for r in rows)
        if n < 2:
            assert (
                await page.locator("#mini-route [aria-current=step]").get_attribute("data-item")
                == snap["build"]["next_item"]["id"]
            )
        else:
            assert await page.locator("#mini-route .next").count() == 0
            assert "六件已购齐" in await page.inner_text("#mini-summary")
        for i, row in enumerate(rows):
            name = await page.locator("#mini-route li").nth(i).get_attribute("title")
            assert row["name"] in name and row["reason"] in name
        for w, h in [
            (390, 196),
            (390, 174),
            (310, 164),
            (390, 159),
            (390, 139),
            (390, 100),
            (300, 100),
        ]:
            await page.set_viewport_size({"width": w, "height": h})
            assert await page.evaluate("""document.documentElement.scrollWidth<=innerWidth &&
                document.documentElement.scrollHeight<=innerHeight &&
                $('mini-item').getBoundingClientRect().bottom<=innerHeight &&
                Array.from($('mini-route').querySelectorAll('img')).every(img=>{
                    const r=img.getBoundingClientRect();
                    return r.width>=18 && r.left>=0 && r.right<=innerWidth && r.bottom<=innerHeight;
                })"""), (w, h)
            if os.getenv("PILOT_COMPONENT_SHOTS") and (n == 0 or (w, h) == (390, 196)):
                await page.screenshot(path=ROOT / ".build" / f"route-{n}-{w}-{h}.png")
    assert await page.evaluate("""() => {
       const first=$('mini-route').querySelector('img');
       state.build.threat.ratio_ad=.93;
       showRoute(state);
       return first===$('mini-route').querySelector('img') && $('mini-summary').textContent.includes('93%');
    }""")
    # A missing image cannot erase the identity, order or ownership of its slot.
    await page.evaluate("""() => {
       $('mini-route').querySelector('img').dispatchEvent(new Event("error"));
       windowMessages.length=0;
       showRoute(state);
    }""")
    assert await page.locator("#mini-route li").count() == 6
    assert await page.locator("#mini-route li").first.locator(".gear-fallback").is_visible()
    assert await page.evaluate("sent.length===0 && windowMessages.length===0")
    await pilot.close()


async def test_compact_preserves_pin_order_and_never_guesses_collision(component, db, fixture_json):
    from backend.main import load_settings
    from backend.paths import DATA
    from backend.runtime import Runtime, Services

    settings = load_settings()
    settings.enable_icon_matcher = settings.enable_auto_record = True
    services = Services(db, settings)
    pilot = Runtime(settings, True, services)
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    pilot.receive_equipped(["3081"])
    pilot.receive_cards([["1048"], ["1195"], ["1058"]])
    snap = pilot.snapshot["state"]
    page = component
    ids = ["1048", "1195", "1058", "3081", "1071"]
    cards = {k: db["augments"][k] for k in ids}

    def png(table, key):
        file = DATA / services.assets[table][key].lstrip("/")
        return "data:image/png;base64," + base64.b64encode(file.read_bytes()).decode("ascii")

    items = [r["id"] for r in snap["build"]["slots"]]
    icons = {
        "augments": {k: png("augments", k) for k in ids},
        "items": {k: png("items", k) for k in items},
    }
    await page.evaluate(
        """([snap,dict,images]) => {
      state=snap; byID=dict; assets=images;
      document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
      $('pin').onclick();
      $('mini').onclick();
    }""",
        [snap, cards, icons],
    )
    assert await page.get_attribute("#mini", "aria-pressed") == "true"
    assert await page.inner_text("#mini-label") == "展开"
    assert await page.inner_text("#pin-label") == "已置顶"
    assert await page.locator("#mini-offers [data-lock]").count() == 3
    assert await page.locator("#mini-offers b").all_text_contents() == [
        cards[k]["name"] for k in ids[:3]
    ]
    assert await page.locator("#mini-picks b").inner_text() == cards["3081"]["name"]
    assert snap["build"]["next_item"]["name"] in await page.locator("#mini-item").inner_text()
    assert await page.locator("#mini-route img").count() == 6
    await page.wait_for_function(
        "Array.from(document.querySelectorAll('#mini-strip img')).every(i=>i.naturalWidth)"
    )
    for w, h in [
        (390, 196),
        (390, 166),
        (380, 216),
        (379, 190),
        (310, 164),
        (390, 139),
        (390, 100),
    ]:
        await page.set_viewport_size({"width": w, "height": h})
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.screenshot(path=ROOT / ".build" / f"compact-{w}.png", animations="disabled")
        assert await page.evaluate("""document.documentElement.scrollWidth<=innerWidth &&
          document.documentElement.scrollHeight<=innerHeight &&
          $('mini-item').getBoundingClientRect().bottom<=innerHeight"""), (w, h)
    await page.evaluate("""() => {
      state.offers.push([{...state.offers[1][0],id:"1071"}]);
      document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
    }""")
    assert await page.locator("#mini-offers.four-offers [data-lock]").count() == 4
    assert await page.locator("#mini-offers b").last.inner_text() == cards["1071"]["name"]
    for w, h in [
        (390, 196),
        (390, 166),
        (380, 216),
        (368, 164),
        (310, 164),
        (390, 139),
        (390, 100),
    ]:
        await page.set_viewport_size({"width": w, "height": h})
        assert await page.evaluate("""document.documentElement.scrollWidth<=innerWidth &&
          document.documentElement.scrollHeight<=innerHeight &&
          $('mini-item').getBoundingClientRect().bottom<=innerHeight &&
          Array.from($('mini-offers').children).every(x=>x.getBoundingClientRect().right<=innerWidth)""")
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.screenshot(
                path=ROOT / ".build" / f"four-mini-{w}.png", animations="disabled"
            )
    await page.evaluate("""() => {
      state.offers.pop();
      state.offers[1].push({...state.offers[1][0],id:"1007"});
      document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
    }""")
    assert await page.locator("#mini-offers [data-lock]").count() == 2
    assert await page.locator("#mini-offers [data-expand]").count() == 1
    await page.evaluate(
        """$('mini-offers').onclick({target:document.querySelector('[data-expand]')})"""
    )
    assert not await page.is_visible("#mini-strip")
    assert await page.get_attribute("#pin", "aria-pressed") == "true"
    await page.evaluate("""() => {
      $('mini').onclick();
      state.phase="POST_GAME";
      document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
    }""")
    assert await page.get_attribute("#mini", "aria-pressed") == "false"
    assert await page.is_hidden("#mini")
    assert await page.evaluate("sent.length") == 0
    await pilot.close()


async def test_small_window_displays_all_three_scores_for_colliding_icons(
    component, db, fixture_json
):
    from backend.main import load_settings
    from backend.paths import DATA
    from backend.runtime import Runtime, Services

    settings = load_settings()
    settings.enable_icon_matcher = settings.enable_auto_record = True
    svc = Services(db, settings)
    pilot = Runtime(settings, True, svc)
    live = fixture_json("mock_live_allgamedata.json")
    live["allPlayers"][0].update(
        championName="亚索", rawChampionName="game_character_displayname_Yasuo", items=[], level=7
    )
    pilot.receive_live(live)
    pilot.receive_vision_status("active")
    pilot.receive_equipped(["1077"])
    pilot.receive_cards([["1116"], ["1071", "2103"], ["1063"]])
    state = pilot.snapshot["state"]
    rows = {k: db["augments"][k] for k in ("1116", "1071", "2103", "1063", "1077")}
    item = state["build"]["next_item"]["id"]

    def png(table, key):
        file = DATA / svc.assets[table][key].lstrip("/")
        return "data:image/png;base64," + base64.b64encode(file.read_bytes()).decode("ascii")

    art = {"augments": {k: png("augments", k) for k in rows}, "items": {item: png("items", item)}}
    page = component
    await page.evaluate(
        """([snapshot,dict,images])=>{
        state=snapshot;byID=dict;assets=images;
        document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
        $('pin').onclick();$('mini').onclick();
    }""",
        [state, rows, art],
    )
    assert await page.locator("#mini-offers [data-lock]").count() == 2
    assert await page.locator("#mini-offers [data-expand]").count() == 1
    for i, k in enumerate(["1116", "1071", "1063"]):
        text = await page.locator("#mini-offers button").nth(i).inner_text()
        assert rows[k]["name"] in text and str(state["offers"][i][0]["value"]) in text
    assert "狙神飞星" in await page.locator("#mini-offers [data-expand]").inner_text()
    assert await page.evaluate("sent.length") == 0
    for w, h in [(380, 216), (368, 216), (310, 164)]:
        await page.set_viewport_size({"width": w, "height": h})
        assert await page.evaluate("""document.documentElement.scrollWidth<=innerWidth &&
          $('mini-item').getBoundingClientRect().bottom<=innerHeight"""), (w, h)
        if os.getenv("PILOT_COMPONENT_SHOTS"):
            await page.screenshot(path=ROOT / ".build" / f"replay-{w}.png", animations="disabled")
    await pilot.close()


async def test_death_recap_independent_switch_and_in_game_history(component):
    page = component
    await page.evaluate("$('vision-status').onclick()")
    await page.wait_for_function("!$('vision-fields').disabled")
    assert not await page.is_checked("#vision-on")
    assert not await page.is_checked("#death-recap-on")
    assert await page.is_enabled("#death-recap-on")
    await page.check("#death-recap-on")
    await page.evaluate("$('save-vision').onclick()")
    data = await page.evaluate("sent.at(-1)[1]")
    assert data["death_recap"] and not data["enabled"] and not data["auto_record"]
    await page.evaluate("""() => {
        $('sample-cards').hidden=false;
        state.phase='IN_GAME';
        state.damage={status:'read',deaths:3,current:0,total:6765,best:6765,
            records:[{death:3,seconds:427,damage:0},{death:1,seconds:206,damage:6765}]};
        window.reportState = () => document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}));
        reportState();
    }""")
    assert await page.inner_text("#damage-current") == "0"
    assert await page.inner_text("#damage-total") == "6,765"
    assert await page.inner_text("#damage-count") == "已记 2/3"
    await page.click("#damage-panel summary")
    assert "单次最高 6,765" in await page.inner_text("#damage-status")
    assert "7:07" in await page.inner_text("#damage-history")
    await page.evaluate("state.damage=null;reportState()")
    assert await page.is_hidden("#damage-panel")
    assert not await page.locator("#damage-history li").count()


async def test_mini_death_recap_does_not_replace_cards_route_or_expand(component, db, fixture_json):
    from backend.main import load_settings
    from backend.runtime import Runtime, Services

    page = component
    settings = load_settings()
    settings.enable_icon_matcher = settings.enable_auto_record = True
    pilot = Runtime(settings, True, Services(db, settings))
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    ids = ["1243", "1080", "1195", "1058", "1048", "3081"]
    pilot.receive_equipped(ids)
    cards = ["1105", "1205", "1206", "1077"]
    pilot.receive_cards([[key] for key in cards])
    snap = pilot.snapshot["state"]
    await page.evaluate(
        """([snapshot,augments]) => {
        state=snapshot; byID=augments; assets={};
        state.damage={status:'read',deaths:4,current:6765,total:25362,best:18597,
          records:[{death:4,seconds:317,damage:6765},{death:1,seconds:128,damage:18597}]};
        window.reportState=()=>document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}));
        reportState();
        $('mini').onclick();
        chrome.webview.listener({data:'mouse-pass-active'});
    }""",
        [snap, {key: db["augments"][key] for key in [*ids, *cards]}],
    )
    for offers in [True, False]:
        if offers:
            assert await page.locator("#mini-offers .mini-card").count() == 4
            assert "6,765" in await page.inner_text("#mini-title")
            assert "25,362" in await page.inner_text("#mini-title")
        else:
            await page.evaluate("state.offers=[];reportState()")
            assert await page.is_visible("#mini-damage")
            assert await page.inner_text("#mini-current") == "6,765"
            assert await page.inner_text("#mini-total") == "25,362"
            assert await page.inner_text("#mini-count") == "已记 2/4"
        for w, h in [
            (300, 100),
            (310, 164),
            (390, 139),
            (390, 174),
            (390, 196),
            (505, 245),
            (560, 264),
        ]:
            await page.set_viewport_size({"width": w, "height": h})
            assert await page.is_visible("#mini")
            assert await page.locator("#mini-picks span.free, #mini-picks > span").count() == 6
            assert await page.locator("#mini-route li").count() == 6
            assert await page.evaluate("""() => {
                const bar=$('mini-damage').hidden?$('mini-title'):$('mini-damage');
                return bar.scrollWidth <= bar.clientWidth &&
                    document.documentElement.scrollWidth<=innerWidth &&
                    $('mini-item').getBoundingClientRect().bottom<=innerHeight &&
                    $('mini-strip').inert;
            }"""), (offers, w, h)
            if os.getenv("PILOT_COMPONENT_SHOTS") and w in (505, 300):
                await page.screenshot(path=ROOT / ".build" / f"damage-{offers}-{w}.png")
    # Updates do not depend on the card cache changing.
    await page.evaluate("state.damage.current=null;state.damage.status='missed';reportState()")
    assert await page.inner_text("#mini-current") == "未读到"
    assert await page.inner_text("#mini-total") == "25,362"
    await page.evaluate("state.damage=null;reportState()")
    assert await page.is_hidden("#mini-damage")
    assert await page.is_visible("#mini-offers")
    await pilot.close()


async def test_system_ocr_is_subordinate_and_reports_missing_language(component):
    page = component
    await page.evaluate("$('vision-status').onclick()")
    await page.wait_for_function("!$('vision-fields').disabled")
    await page.evaluate("""() => {
        $('vision-on').checked=true;
        $('vision-on').onchange();
        state.vision={status:"active",ocr_status:"missing"};
        document.dispatchEvent(new CustomEvent("pilot-state",{detail:state}));
    }""")
    assert "简体中文" in await page.inner_text("#ocr-status")
    assert "仅图标" in await page.inner_text("#vision-status")
    await page.evaluate("""() => {
        $('ocr-on').checked=false;
        $('ocr-on').onchange();
    }""")
    assert await page.inner_text("#ocr-status") == "仅匹配图标"
    await page.evaluate("$('save-vision').onclick()")
    sent = await page.evaluate("sent.at(-1)")
    assert sent[1]["enabled"] and not sent[1]["windows_ocr"]

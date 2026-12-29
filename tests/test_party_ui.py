"""Exercise just the room component in isolated headless documents, with real WebRTC.

No app process, HTTP listener, game, desktop input or external rendezvous is used.
"""

import asyncio
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.party_hub import PairError, PairHub

playwright = pytest.importorskip("playwright.async_api")
WEB = Path(__file__).resolve().parents[1] / "web"
ADDRESS = "192.168.44.20"


def read(name):
    return (WEB / name).read_text("utf-8")


def fragment(start, end):
    page = read("index.html")
    pos = page.index(start)
    return page[pos : page.index(end, pos) + len(end)]


def shell():
    styles = "\n".join(read(name) for name in ("tailwind.css", "dashboard.css", "party.css"))
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>'
        + styles
        + "</style><body>"
        + fragment('<header class="topbar">', "</header>")
        + fragment('<aside id="mini-strip"', "</aside>")
        + '<main class="shell">'
        + fragment('<section id="party-board"', "</section>")
        + "</main>"
        + fragment('<dialog class="panel modal" id="party-dialog"', "</dialog>")
        + "</body></html>"
    )


INIT = """
let state={phase:"IDLE",vision:{death_recap:false}};
const $ = id => document.getElementById(id);
const toast = value => window.lastToast = value;
function accept(packet) {
  state = packet.state;
  document.dispatchEvent(new CustomEvent('pilot-state',{detail:state}));
}
const panelRequest = async () => ({enabled:false,auto_record:false,windows_ocr:true,
  show_card_scores:true,monitor:1});
const panelPost = async (path,body) => {
  if(path==="party/interfaces") return {addresses:["192.168.44.20"]};
  if(path==="vision/settings") return {state:{...state,vision:body}};
  if(path==="party/signal") return window.pair(body);
  throw Error("unexpected request");
};
window.testFrame = (damage,active=true) => accept({state:{
  phase:active?"IN_GAME":"POST_GAME",live:active,vision:{death_recap:true},build:{champion:{}},
  player:{name:"NEVER_SHARE_GAME_ACCOUNT"},damage:active?damage:null,
  api_key:"NEVER_SHARE_KEYS",selected:[3012],match_number:3
}});
"""


async def make_page(context, route, errors):
    page = await context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.set_default_timeout(18000)
    await page.expose_function("pair", route)
    await page.set_content(shell())
    await page.add_script_tag(content=INIT)
    for script in ("party-data.js", "party-direct.js", "party-link.js", "party.js"):
        await page.add_script_tag(content=read(script))
    return page


async def host_room(page, n, *, internet=False):
    await page.evaluate("() => $('party-open').click()")
    if not internet:
        await page.evaluate("() => $('party-lan').click()")
        await page.wait_for_function("() => !!$('party-address').value")
    await page.evaluate(
        """n => {
        $('party-name').value='房主甲'; $('party-capacity').value=n;
        $('party-rate').value='1.1'; $('party-form').requestSubmit();
    }""",
        n,
    )
    await page.wait_for_function("() => !$('party-room').hidden")
    return await page.locator("#party-invite").input_value()


async def join(page, code, n, *, internet=False):
    if not internet:
        await page.evaluate("() => $('party-lan').click()")
    await page.evaluate(
        """([code,n])=>{
        $('party-open').click(); $('party-join').click();
        $('party-name').value = '玩家'+n; $('party-rate').value = '1.2';
        $('party-code').value=code; $('party-form').requestSubmit();
    }""",
        [code, n],
    )


async def wait_size(page, n):
    await page.wait_for_function("n=>$('party-rows').children.length===n", arg=n)


def recap(amount):
    return {
        "status": "read",
        "current": amount,
        "total": amount,
        "deaths": 1,
        "records": [{"damage": amount, "death": 1, "seconds": 123}],
    }


def pair_stub(hub, trace):
    def request(message):
        trace.append(message["op"])
        assert "NEVER_SHARE" not in str(message)
        address = message.pop("address", None)
        if address:
            assert address == ADDRESS
        try:
            return hub.handle(message)
        except PairError as error:
            return {"error": str(error)}

    return request


async def test_six_digit_internet_room_with_in_memory_signaling():
    edge = Path(os.environ.get("PROGRAMFILES(X86)", ".")) / "Microsoft/Edge/Application/msedge.exe"
    if not edge.is_file():
        pytest.skip("optional headless Edge component checks")
    sockets, registrations, messages, errors, lan = {}, [], [], [], []

    def broker(ws):
        uri = urlsplit(ws.url)
        assert uri.hostname == "0.peerjs.com" and uri.path == "/peerjs"
        pid = parse_qs(uri.query)["id"][0]
        registrations.append(pid)
        if len(registrations) == 1:
            ws.send('{"type":"ID-TAKEN"}')
            return
        sockets[pid] = ws

        def message(raw):
            data = json.loads(raw)
            messages.append(data)
            if data["type"] == "HEARTBEAT":
                return
            sockets[data["dst"]].send(json.dumps({**data, "src": pid}))

        ws.on_message(message)
        ws.send('{"type":"OPEN"}')

    async with playwright.async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": 360, "height": 680}, locale="zh-CN"
            )
            await context.route("**/*", lambda route: route.abort())
            await context.route_web_socket("**/*", broker)
            host, guest, overflow = await asyncio.gather(
                *(make_page(context, pair_stub(PairHub(), lan), errors) for _ in range(3))
            )
            for page in (host, guest, overflow):
                await page.evaluate("""()=>{
                  const rtc=window.RTCPeerConnection, rng=crypto.getRandomValues.bind(crypto);
                  let digit=5;
                  crypto.getRandomValues=x=>x.length===1?x.fill(++digit):rng(x);
                  window.RTCPeerConnection=class extends rtc {
                    constructor(config) {
                      if(!config.iceServers[0].urls.every(url=>url.startsWith("stun:"))) throw Error("relay");
                      super({iceServers:[]});
                    }
                  };
                }""")
            await guest.evaluate("""()=>{$('party-open').click();$('party-join').click();
              $('party-code').value='12345'; $('party-form').requestSubmit()}""")
            assert "6 位" in await guest.locator("#party-result").text_content()
            assert await guest.evaluate("""()=>{
              const clip=new DataTransfer();clip.setData('text/plain','12345678901234567890');
              $('party-code').dispatchEvent(new ClipboardEvent('paste',{clipboardData:clip,cancelable:true}));
              return !$('party-code').value;
            }""")
            assert not registrations and not lan
            code = await host_room(host, 2, internet=True)
            assert code == "000007"
            assert registrations == ["amp2-room-000006", "amp2-room-000007"]
            assert await host.locator("#party-address").is_hidden()
            await join(guest, code, 1, internet=True)
            await wait_size(host, 2)
            await wait_size(guest, 2)
            await guest.evaluate("v=>testFrame(v)", recap(10000))
            await host.wait_for_function("()=>$('party-rows').innerText.includes('12,000')")
            await join(overflow, code, 2, internet=True)
            await overflow.wait_for_function("()=>$('party-result').textContent.includes('已满')")
            assert await host.locator("#party-rows tr").count() == 2
            wire = json.dumps(messages, ensure_ascii=False)
            assert all(m["type"] in {"HEARTBEAT", "OFFER", "ANSWER"} for m in messages)
            assert not any(
                v in wire
                for v in ("NEVER_SHARE", "房主甲", "玩家1", "records", '"rate"', '"total"')
            )
            await host.evaluate("()=>{$('party-leave').click();$('party-leave').click()}")
            await wait_size(guest, 0)
            assert not errors and not lan
        finally:
            await browser.close()


async def test_full_party_consistency_and_defensive_inputs():
    edge = Path(os.environ.get("PROGRAMFILES(X86)", ".")) / "Microsoft/Edge/Application/msedge.exe"
    if not edge.is_file():
        pytest.skip("optional headless Edge component checks")
    hub, errors, trace = PairHub(), [], []
    stub = pair_stub(hub, trace)
    async with playwright.async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": 380, "height": 760}, locale="zh-CN"
            )
            await context.route("**/*", lambda route: route.abort())
            pages = await asyncio.gather(*(make_page(context, stub, errors) for _ in range(11)))
            host = pages[0]
            assert await host.evaluate("""() => {
                const d = PartyData;
                const row = d.snapshot({phase:"IN_GAME",live:true,vision:{death_recap:true},
                  damage:{current:null,total:0,records:[],deaths:2,status:"missed"}},"本人",110);
                const injected = {...row,id:"host",private:"hidden"};
                return d.factor("\uff11.\uff12")===120 && d.factor(1.1)===110 && d.factor("0.01")===1 &&
                   d.factor("10.00")===1000 && d.scale(5,110)===6 && d.scale(null,100)===null &&
                   ["0","0.001","-1","10.01","NaN","1e1","",null].every(v=>d.factor(v)===null) &&
                   d.report(row).total===null && d.report(row).status==="missed" &&
                   !("id" in d.report(injected)) && !("private" in d.report(injected)) &&
                   !d.report({...row,total:0}) && !d.report({...row,current:10}) &&
                   !d.report({...row,rate:110.5}) && !d.report({...row,name:"<img src=x>"}) &&
                   !d.board({capacity:2,members:[injected,injected]},"host") &&
                   !d.board({capacity:2,members:[injected]},"eeeeeeeeeeeeeeee");
            }""")
            code = await host_room(host, 10)
            await asyncio.gather(*(join(p, code, i) for i, p in enumerate(pages[1:10], 1)))
            await asyncio.gather(*(wait_size(p, 10) for p in pages[:10]))
            await join(pages[10], code, 10)
            await pages[10].wait_for_function("()=>$('party-result').textContent.includes('已满')")
            assert trace.count("answer") == 9
            await asyncio.gather(
                *(
                    p.evaluate("v=>testFrame(v)", recap((10 - i) * 2345))
                    for i, p in enumerate(pages[:10])
                )
            )
            for p in pages[:10]:
                await p.wait_for_function("""()=>[...$('party-rows').rows].every(
                      r=>r.cells[2].textContent!=='—')""")
            board = await asyncio.gather(
                *(
                    p.evaluate("""Array.from($('party-rows').rows,r=>
                      [r.cells[1].textContent,r.cells[3].textContent])""")
                    for p in pages[:10]
                )
            )
            assert board[0][0] == ["\u00d71.1", "25,795"] and board[0][-1] == ["\u00d71.2", "2,814"]
            assert all(view == board[0] for view in board)
            await host.evaluate(
                """()=>{ $('party-capacity').value=9;$('party-form').requestSubmit(); }"""
            )
            await host.wait_for_function("()=>$('party-result').textContent.includes('不能小于')")
            await host.evaluate("""()=>{ $('party-close').click();document.body.classList.add('compact');
                $('mini-strip').classList.add('no-offers');$('mini-damage').hidden=false;
                $('mini-damage').textContent="原始伤害"; }""")
            await host.set_viewport_size({"width": 372, "height": 172})
            await host.wait_for_function("()=>!$('mini-party').hidden")
            assert await host.locator("#mini-party").is_visible()
            assert await host.locator("#mini-damage").is_hidden()
            assert await host.evaluate("$('mini-party').scrollWidth<=$('mini-party').clientWidth")
            await host.evaluate("()=>accept({state:{...state,offers:[[{id:1}]]}})")
            assert await host.locator("#mini-party").is_hidden()
            await host.evaluate("""()=>{$('party-leave').click();$('party-leave').click()}""")
            await asyncio.gather(*(wait_size(q, 0) for q in pages[:10]))
            assert not errors
        finally:
            await browser.close()


async def test_real_data_channels_and_own_multiplier_only():
    edge = Path(os.environ.get("PROGRAMFILES(X86)", ".")) / "Microsoft/Edge/Application/msedge.exe"
    if not edge.is_file():
        pytest.skip("optional headless Edge component checks")
    hub, errors, trace = PairHub(), [], []
    stub = pair_stub(hub, trace)
    async with playwright.async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": 456, "height": 720}, locale="zh-CN"
            )
            await context.route("**/*", lambda route: route.abort())
            host, guest, other = [await make_page(context, stub, errors) for _ in range(3)]
            assert not trace
            code = await host_room(host, 2)
            assert len(code) == 6 and code.isascii() and code.isdigit()
            assert not await host.evaluate("state.vision.death_recap")
            await host.evaluate("()=>$('party-record-switch').click()")
            await host.wait_for_function("()=>state.vision.death_recap")
            await join(guest, code, 1)
            await asyncio.gather(wait_size(host, 2), wait_size(guest, 2))
            await join(other, code, 2)
            await other.wait_for_function("()=>$('party-result').textContent.includes('已满')")
            await host.evaluate(
                """()=>{$('party-capacity').value=3;$('party-form').requestSubmit()}"""
            )
            await guest.wait_for_function("()=>$('party-count').textContent==='2 / 3 人'")
            await other.evaluate("()=>$('party-form').requestSubmit()")
            await asyncio.gather(*(wait_size(p, 3) for p in (host, guest, other)))
            await host.evaluate("v=>testFrame(v)", recap(10000))
            await guest.evaluate("v=>testFrame(v)", recap(10000))
            await other.evaluate("v=>testFrame(v)", recap(0))
            for p in (host, guest, other):
                await p.wait_for_function("""()=> {
                  const cells = Array.from($('party-rows').rows,r=>r.cells[3].textContent);
                  return cells.join('/')==='12,000/11,000/0'
                }""")
                assert not await p.evaluate("$('party-rows').innerHTML.includes('NEVER_SHARE')")
            await guest.evaluate("""()=>{
                $('party-rate').value='1.25'; $('party-form').requestSubmit()
            }""")
            await host.wait_for_function("()=>$('party-rows').innerText.includes('12,500')")
            assert await guest.evaluate("state.damage.total") == 10000
            # Same-death correction replaces, rather than adds, the old total.
            await guest.evaluate("v=>testFrame(v)", recap(10002))
            await other.wait_for_function("()=>$('party-rows').innerText.includes('12,503')")
            await guest.evaluate("()=>testFrame(null,false)")
            await host.wait_for_function("()=>$('party-rows').innerText.includes('对局结束')")
            assert "12,503" not in await host.locator("#party-rows").text_content()
            await guest.evaluate("v=>testFrame(v)", recap(1))
            await host.wait_for_function("()=>$('party-rows').rows[1].cells[3].textContent==='1'")
            await other.evaluate("()=>$('party-leave').click()")
            await wait_size(host, 2)
            await host.evaluate("()=>{$('party-leave').click();$('party-leave').click()}")
            await wait_size(guest, 0)
            assert not hub.sweep()
            assert trace.count("answer") == 2
            assert not errors
        finally:
            await browser.close()

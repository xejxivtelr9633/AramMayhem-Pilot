"""Opt-in counterpart for an independent machine's synthetic WebRTC test.

Only exchange the constants below with your own test peer. No game, local
service, dashboard, screenshots, account or machine identifiers are loaded.
"""

import asyncio
import json
import os
import re
from pathlib import Path

from playwright.async_api import async_playwright

WEB = Path(__file__).resolve().parents[1] / "web"
SCRIPTS = ("party-data.js", "party-direct.js", "party-link.js")


async def document(page):
    """Use the desktop origin and CSP, but serve the unit fixture from memory."""
    csp = (
        "default-src 'self'; script-src 'self'; connect-src 'self' ws://127.0.0.1:* "
        "ws://localhost:* wss://0.peerjs.com/peerjs; frame-ancestors 'none'; object-src 'none'"
    )

    async def fixture(route):
        resource = route.request.url.removeprefix("http://127.0.0.1:8765/")
        if resource == "room-test":
            html = "<!doctype html>" + "".join(f'<script src="/{s}"></script>' for s in SCRIPTS)
            await route.fulfill(
                content_type="text/html", body=html, headers={"Content-Security-Policy": csp}
            )
        elif resource in SCRIPTS:
            await route.fulfill(
                content_type="text/javascript", body=(WEB / resource).read_text("utf8")
            )
        else:
            await route.abort()

    await page.route("**/*", fixture)
    await page.goto("http://127.0.0.1:8765/room-test")
    await page.evaluate("""()=>{
      window.flags={};
      window.rtc = [];
      const original = window.RTCPeerConnection;
      window.RTCPeerConnection = class extends original {
        constructor(options) { super(options); window.rtc.push(this); }
      };
      window.report = (host,raw) => PartyData.snapshot({
        phase:"IN_GAME", live:true, vision:{death_recap:true},
        damage:{deaths:1,current:raw,total:raw,status:"read",records:[{damage:raw}]}
      },host?"测试房主":"测试成员",host?110:120);
      window.createLink = async (code) => {
        const host=!code;
        window.session = new PartyLink.Link(window.report(host,10000),()=>{},
            error=>{ window.flags.error=error.code; });
        await window.session.start({op:host?"create":"join",code,capacity:2,internet:true});
        return window.session.auth.code;
      }
    }""")


async def summary(page):
    return await page.evaluate("""async()=>Promise.all(window.rtc.map(async pc=>{
      const stats=await pc.getStats();
      const pair=[...stats.values()].find(x=>x.type==='candidate-pair' && x.nominated);
      const kinds=desc=>[...(desc?.sdp||'').matchAll(/ typ ([a-z]+)/g)].map(x=>x[1]);
      return {state:pc.connectionState,local:kinds(pc.localDescription),remote:kinds(pc.remoteDescription),
        path:pair?[stats.get(pair.localCandidateId)?.candidateType,stats.get(pair.remoteCandidateId)?.candidateType]:[]};
    }))""")


async def expect(page, total, timeout=30000):
    await page.wait_for_function(
        "v=>window.flags.error||session.members.some(x=>x.id!==session.auth.id&&x.total===v)",
        arg=total,
        timeout=timeout,
    )
    if await page.evaluate("!!window.flags.error"):
        raise RuntimeError("Peer session did not complete")


async def guest(code):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        try:
            page = await browser.new_page()
            await document(page)
            await page.evaluate("code=>window.createLink(code)", code)
            await expect(page, 11000)
            await page.evaluate("()=>session.update(report(false,10400))")
            await expect(page, 11055)
            result = await summary(page)
            assert len(result) == 1 and result[0]["path"] and "relay" not in result[0]["path"]
            print("Bidirectional WebRTC scoreboard check passed.")
        finally:
            # No SDP, invitation, peer IDs, IP addresses or tokens in the CI output.
            print("ICE types only:", await summary(page))
            await page.evaluate("()=>window.session?.close()")
            await browser.close()


if __name__ == "__main__":
    value = os.environ.get("PILOT_TEST_INVITE", "")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
        value = event.get("inputs", {}).get("test_room", "")
    if not re.fullmatch("[0-9]{6}", value):
        raise SystemExit("Provide an explicit six-digit invitation for your test room.")
    asyncio.run(guest(value))

"""Local desktop service. Run with python -m backend.main [--mock]."""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import socket
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlsplit

import uvicorn
from fastapi import (
    FastAPI,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.assets import ASSETS
from backend.models.schemas import (
    AugmentLock,
    BenchSwap,
    ClientOptions,
    CoachInput,
    MockPhase,
    PlaystyleChoice,
    Rarity,
    Settings,
    TieBreak,
    Tier,
    TierChange,
    UpdateOptions,
    VisionOptions,
)
from backend.party import PartyRendezvous, interfaces
from backend.paths import CONFIG, DATABASE, WEB
from backend.preferences import SettingsError
from backend.runtime import Runtime


def load_settings():
    return Settings.model_validate_json((CONFIG / "settings.json").read_bytes())


def is_closed_windows_socket(context: dict) -> bool:
    # Windows Proactor can call shutdown() after the browser has reset the
    # socket. Only this already-closed transport cleanup is safe to ignore.
    exc = context.get("exception")
    return (
        isinstance(exc, ConnectionResetError)
        and getattr(exc, "winerror", None) == 10054
        and "_ProactorBasePipeTransport._call_connection_lost" in context.get("message", "")
    )


def local_origin(headers) -> bool:
    origin = headers.get("origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "localhost"}
            and parsed.netloc == headers.get("host")
        )
    except ValueError:
        return False


def create_app(
    mock: bool = False,
    settings: Settings | None = None,
    runtime: Runtime | None = None,
    *,
    desktop: bool = False,
):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pilot = runtime or Runtime(settings or load_settings(), mock)
        if desktop and not mock:
            from backend.vision_matcher.score_overlay import ScorePipe

            pilot.score_pipe = ScorePipe()
        app.state.pilot = pilot
        app.state.party = PartyRendezvous()
        loop = asyncio.get_running_loop()
        previous = loop.get_exception_handler()

        def handle_error(active_loop, context):
            if is_closed_windows_socket(context):
                return
            if previous:
                previous(active_loop, context)
            else:
                active_loop.default_exception_handler(context)

        if sys.platform == "win32":
            loop.set_exception_handler(handle_error)
        try:
            pilot.begin()
            yield
        finally:
            await app.state.party.close()
            await pilot.close()
            if sys.platform == "win32":
                loop.set_exception_handler(previous)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    panel_token = secrets.token_urlsafe(32)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        # Pydantic errors can echo the request body, including a user's draft key.
        return JSONResponse({"detail": "提交内容有误，请检查字段和长度。"}, status_code=422)

    @app.exception_handler(SettingsError)
    async def invalid_settings(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not local_origin(request.headers):
            return JSONResponse({"detail": "仅允许本地面板访问"}, status_code=403)
        sensitive = request.url.path in {
            "/api/coach/settings",
            "/api/coach/test",
            "/api/client/settings",
            "/api/update/settings",
            "/api/update/check",
            "/api/bench/swap",
            "/api/playstyle",
            "/api/party/interfaces",
            "/api/party/signal",
            "/api/vision/settings",
            "/api/vision/history/clear",
        }
        if sensitive and request.method == "POST":
            token = request.headers.get("x-pilot-token", "")
            if (
                not request.headers.get("origin")
                or not secrets.compare_digest(token.encode(), panel_token.encode())
                or request.headers.get("content-type", "").split(";")[0] != "application/json"
            ):
                return JSONResponse({"detail": "面板已失效，请刷新后重试。"}, status_code=403)
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 6 or int(size) > 24576:
                return JSONResponse({"detail": "提交内容过长。"}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' ws://127.0.0.1:* ws://localhost:* wss://0.peerjs.com/peerjs; "
            "img-src 'self' data:; "
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
        )
        response.headers["Cache-Control"] = (
            "public,max-age=86400" if request.url.path.startswith("/assets/") else "no-store"
        )
        return response

    @app.get("/")
    async def home():
        return FileResponse(WEB / "index.html")

    @app.get("/api/state")
    async def state():
        return app.state.pilot.snapshot

    @app.get("/api/assets")
    async def assets():
        return app.state.pilot.svc.assets

    @app.get("/api/search")
    async def search(
        q: str = Query("", max_length=80),
        rarity: Rarity | None = None,
        limit: int = Query(12, ge=1, le=250),
    ):
        pilot = app.state.pilot
        return pilot.search(q, rarity, limit)

    @app.get("/api/catalog")
    async def catalog(champion: int, tier: Tier):
        cards = app.state.pilot.svc.advisor.catalog(champion, tier)
        return JSONResponse(
            [
                {
                    k: row[k]
                    for k in (
                        "id",
                        "name",
                        "rarity",
                        "pinyin",
                        "initials",
                        "description",
                        "win_rate",
                        "games",
                        "low_sample",
                    )
                }
                for row in cards
            ]
        )

    @app.get("/api/preview/{key}")
    async def preview(key: int):
        return app.state.pilot.preview(key)

    @app.get("/api/bench/{hero_id}/preview")
    async def preview_bench(hero_id: int):
        return app.state.pilot.preview_bench(hero_id)

    @app.post("/api/tier")
    async def change_tier(body: TierChange):
        app.state.pilot.set_tier(body.tier)
        return app.state.pilot.snapshot

    @app.post("/api/playstyle")
    async def playstyle(body: PlaystyleChoice):
        try:
            app.state.pilot.set_style(body)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return app.state.pilot.snapshot

    def change_card(key, remove):
        try:
            app.state.pilot.change_card(key, remove)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return app.state.pilot.snapshot

    @app.post("/api/augments")
    async def lock(body: AugmentLock):
        return change_card(body.id, False)

    @app.delete("/api/augments/{key}")
    async def remove(key: int):
        return change_card(key, True)

    @app.post("/api/sync", status_code=202)
    async def sync():
        app.state.pilot.request_sync()
        return app.state.pilot.snapshot

    @app.post("/api/sync/cancel")
    async def cancel_check():
        await app.state.pilot.cancel_check()
        return app.state.pilot.snapshot

    @app.post("/api/mock/phase")
    async def mock_phase(body: MockPhase):
        if not app.state.pilot.mock:
            raise HTTPException(status_code=404, detail="未开启模拟模式")
        app.state.pilot.mock_phase(body.phase, opening=body.opening)
        return app.state.pilot.snapshot

    @app.get("/api/panel")
    async def panel(request: Request):
        if request.headers.get("x-pilot-panel") != "1":
            raise HTTPException(status_code=403, detail="请使用本地面板。")
        return {"token": panel_token}

    @app.post("/api/party/interfaces")
    async def party_interfaces():
        return {"addresses": await asyncio.to_thread(interfaces)}

    @app.post("/api/party/signal")
    async def party_signal(body: dict):
        return await app.state.party.respond(body)

    async def profile_call(operation):
        try:
            return await operation
        except SettingsError:
            raise
        except (OSError, UnicodeError, ValueError, TypeError):
            raise HTTPException(
                status_code=409, detail="无法读取或保存本地配置，请检查格式及目录权限。"
            ) from None

    @app.get("/api/coach/settings")
    async def coach_settings(request: Request):
        public = await profile_call(app.state.pilot.read_coach())
        # Same custom-header check as /api/panel. Opening this tab takes a
        # single local request, even on a completely new installation.
        if request.headers.get("x-pilot-panel") == "1":
            return {**public, "panel_token": panel_token}
        return public

    @app.post("/api/client/settings")
    async def edit_client(body: ClientOptions):
        await profile_call(app.state.pilot.configure_client(body))
        return app.state.pilot.snapshot

    @app.post("/api/update/settings")
    async def edit_updates(body: UpdateOptions):
        await profile_call(app.state.pilot.configure_updates(body))
        return app.state.pilot.snapshot

    @app.post("/api/update/check", status_code=202)
    async def check_update():
        pilot = app.state.pilot
        if pilot.mock:
            raise HTTPException(status_code=409, detail="演示模式不检查程序更新。")
        pilot.updater.check()
        return pilot.snapshot

    @app.get("/api/vision/settings")
    async def vision_settings():
        return await profile_call(app.state.pilot.vision_options())

    @app.post("/api/vision/settings")
    async def edit_vision(body: VisionOptions):
        await profile_call(app.state.pilot.configure_vision(body))
        return app.state.pilot.snapshot

    @app.get("/api/vision/history")
    async def recent_history():
        return await profile_call(app.state.pilot.read_history())

    @app.post("/api/vision/history/clear")
    async def clear_history():
        return await profile_call(app.state.pilot.read_history(clear=True))

    @app.post("/api/bench/swap")
    async def swap_bench(body: BenchSwap):
        try:
            await app.state.pilot.swap_bench(body)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return app.state.pilot.snapshot

    @app.post("/api/coach/settings")
    async def save_coach_settings(body: CoachInput):
        await profile_call(app.state.pilot.save_coach(body))
        return app.state.pilot.snapshot

    @app.post("/api/coach/test")
    async def coach_test(body: CoachInput | None = None):
        if body is None:
            coach = app.state.pilot.coach
            if not coach:
                return {"ok": False, "message": "参谋未开启或连接信息不完整"}
            return await coach.client.test()
        return await profile_call(app.state.pilot.test_coach(body))

    @app.post("/api/coach/tiebreak", status_code=202)
    async def tiebreak(body: TieBreak):
        try:
            app.state.pilot.tiebreak(body.ids)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return app.state.pilot.snapshot

    @app.websocket("/ws")
    async def updates(ws: WebSocket):
        if not local_origin(ws.headers):
            await ws.close(code=1008)
            return
        await ws.accept()
        pilot = app.state.pilot
        queue = asyncio.Queue(maxsize=1)
        pilot.listeners.add(queue)
        queue.put_nowait(pilot.snapshot)

        async def send():
            while True:
                await ws.send_json(await queue.get())

        async def watch_disconnect():
            while True:
                if (await ws.receive())["type"] == "websocket.disconnect":
                    return

        tasks = [asyncio.create_task(send()), asyncio.create_task(watch_disconnect())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, OSError):
            pass
        finally:
            pilot.listeners.discard(queue)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app.mount("/web", StaticFiles(directory=WEB), name="web")
    app.mount("/assets", StaticFiles(directory=ASSETS, check_dir=False), name="assets")
    return app


def bind_loopback(preferred: int, fallback: bool = True) -> socket.socket:
    for port in range(preferred, min(65536, preferred + (20 if fallback else 1))):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
            sock.listen()
            return sock
        except OSError:
            sock.close()
    raise SystemExit("本地端口已占用，请用 --port 指定空闲端口。")


app = create_app()


class DesktopServer(uvicorn.Server):
    """Parent-owned pipe contract. There is no HTTP shutdown endpoint."""

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if not self.started or not sockets:
            return

        def watch_window():
            # Closing the window or losing the desktop host closes its pipe.
            with suppress(OSError):
                os.read(0, 1)
            self.should_exit = True

        threading.Thread(target=watch_window, name="desktop-window", daemon=True).start()
        print(f"PILOT_READY {sockets[0].getsockname()[1]}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="海克斯大乱斗本地战术助手")
    parser.add_argument("--mock", action="store_true", help="离线模拟对局")
    parser.add_argument("--port", type=int, help="指定本地端口")
    parser.add_argument("--open", action="store_true", help="打开浏览器")
    parser.add_argument("--desktop", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not DATABASE.is_file():
        parser.error(
            "未找到本地数据。请先阅读 THIRD_PARTY.md，确认使用条件后执行 "
            "python -m backend.prepare_data --accept-data-terms。"
        )
    settings = load_settings()
    preferred = settings.port if args.port is None else args.port
    if not 1024 <= preferred <= 65535:
        parser.error("端口应在 1024 到 65535 之间")
    with bind_loopback(preferred, args.port is None) as sock:
        port = sock.getsockname()[1]
        if port != preferred:
            print(f"端口 {preferred} 已被占用，改用 {port}。", flush=True)
        url = f"http://127.0.0.1:{port}/"
        print(f"本地面板 {url}", flush=True)
        server_type = DesktopServer if args.desktop else uvicorn.Server
        server = server_type(
            uvicorn.Config(
                create_app(args.mock, settings, desktop=args.desktop),
                host=settings.host,
                port=port,
                access_log=False,
                log_level="warning",
                ws="websockets-sansio",
                timeout_graceful_shutdown=4,
            )
        )
        if args.open:
            webbrowser.open(url)
        server.run(sockets=[sock])


if __name__ == "__main__":
    main()

"""One event-loop owner for state. Collectors, downloads and optional workers are independent."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime

import httpx

from backend import CHAOS_AUGMENT, MAX_PICKS, data_sync
from backend.assets import cache_assets, manifest
from backend.collectors.lcu_client import (
    GameFlow,
    LCUClient,
    LCUSample,
    State,
    bench_rows,
    rank_select,
    seat,
)
from backend.collectors.live_client import LiveClient
from backend.death_recap import DeathRecap
from backend.engine.augment_advisor import AugmentAdvisor, Selection, tier_key
from backend.engine.build_engine import BuildEngine
from backend.engine.offer_advisor import OfferAdvisor
from backend.engine.threats import player_and_teams
from backend.models.schemas import (
    BenchSwap,
    ClientOptions,
    CoachInput,
    PlaystyleChoice,
    Settings,
    UpdateOptions,
    VisionOptions,
)
from backend.paths import PROFILE, ROOT
from backend.preferences import Preferences, SettingsError
from backend.progress import Progress, SyncError
from backend.refresh import refresh
from backend.selection_history import SelectionHistory
from backend.sources import ROUTES
from backend.updates import UpdateChecker

LOG = logging.getLogger("pilot")
FIXTURES = ROOT / "tests" / "fixtures"
PREFERENCE_WAIT = 1.5
PROFILE_READ_TIMEOUT = 2.25


class Services:
    def __init__(self, db: dict, settings: Settings):
        self.db = db
        self.advisor = AugmentAdvisor(db)
        self.engine = BuildEngine(db, thresholds=settings.thresholds.model_dump())
        self.offers = OfferAdvisor(self.engine)
        self.assets = manifest(db)


class Runtime:
    def __init__(self, settings: Settings, mock: bool = False, services: Services | None = None):
        self.settings, self.mock = settings, mock
        self.svc = services or Services(data_sync.load_db(), settings)
        self.tier = tier_key(settings.default_tier)
        self.selection = Selection(self.svc.advisor.cards)
        self.style_id = "auto"
        self.style_hero = self.style_ticket = ""
        self.board = None
        self.flow = GameFlow()
        self.lcu = LCUSample()
        self.client: LCUClient | None = None
        self.swapping = False
        self.live: dict | None = None
        self.live_until = 0.0
        self.recap = DeathRecap(self._publish_recap)
        self.misses = 0
        self.match_number = 0
        self.match_start = 0.0
        self.sync_status = {"running": False, "message": "", "percent": 0}
        self._sync_task: asyncio.Task | None = None
        self._retry_source = "raw"
        self.listeners: set[asyncio.Queue] = set()
        self.tasks = set()
        self.screen = None
        self.score_pipe = None
        self.screen_lock = asyncio.Lock()
        self.vision_status = "waiting" if settings.enable_icon_matcher else "off"
        self.four_cards = "none"
        self.ocr_status = "off"
        self.detected: list[list[str]] = []
        self.review: list[list[str]] = []
        self.review_until = 0.0
        self.auto_ids: set[str] = set()
        self.removed_ids: set[str] = set()
        self.manual_offer = False
        self.history = SelectionHistory(PROFILE)
        self.history_key = ""
        self.history_lock = asyncio.Lock()
        self.history_jobs = set()
        self.record_warning = False
        self.coach = None
        self.preferences = Preferences(PROFILE)
        self.updater = UpdateChecker(
            PROFILE, not mock and self.preferences.read_updates(), self._publish_update
        )
        self.preference_lock = asyncio.Lock()
        self.coach_state: dict = {"status": "idle"}
        self.coach_settings = {"enabled": settings.enable_ai, "configured": False}
        self.snapshot = {}
        self.revision = 0
        self.recompute()

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def begin(self):
        if self.settings.enable_ai:
            self._configure_coach()
        if self.mock:
            self.mock_phase(State.IN_GAME)
        else:
            self.client = LCUClient(self.settings.lcu_lockfile)
            self.client.configure(self.settings.enable_auto_accept, self.settings.enable_quick_swap)
            self.spawn(
                self._collect(
                    self.client,
                    self.settings.lcu_interval,
                    self.receive_lcu,
                )
            )
            self.spawn(
                self._collect(
                    LiveClient(self.settings.live_timeout),
                    self.settings.live_interval,
                    self.receive_live,
                )
            )
            if self.settings.enable_icon_matcher:
                self.spawn(self._start_screen())
            self.updater.start()

    def _publish_update(self):
        # A release check must not trigger a build calculation or a coach poll.
        self.publish({**self.snapshot["state"], "update": self.updater.view()})

    def _publish_recap(self):
        # OCR status updates do not run the recommender or trigger a coach call.
        self.publish({**self.snapshot["state"], "damage": self.recap.view()})

    async def configure_updates(self, options: UpdateOptions):
        if self.mock:
            raise SettingsError("演示模式不检查程序更新。")
        async with self._profile_access():
            await asyncio.to_thread(self.preferences.save_updates, options)
            self.updater.configure(options.enabled)

    def _configure_coach(self):
        try:
            from backend.ai_coach.llm_client import LLMConfig

            config = LLMConfig.from_env()
            if config:
                self._set_coach(config)
        except (ImportError, OSError, ValueError, RuntimeError):
            self.coach = None

    def _set_coach(self, config):
        from backend.ai_coach.coach_service import CoachService
        from backend.ai_coach.llm_client import LLMClient

        self.coach = None
        self.coach_state = {"status": "idle"}
        self.coach_settings = {"enabled": self.settings.enable_ai, "configured": bool(config)}
        if config:
            self.coach = CoachService(self.svc.engine, LLMClient(config), self.receive_advice)
            self.coach_settings.update(config.public())
        self.recompute()

    @asynccontextmanager
    async def _profile_access(self):
        # An abandoned read or a slow save must not queue an old form forever.
        # Only bound the wait. Never cancel an in-flight atomic file replacement.
        try:
            async with asyncio.timeout(PREFERENCE_WAIT):
                await self.preference_lock.acquire()
        except TimeoutError:
            raise SettingsError("本机设置正在使用中，未提交更改，请稍后重试。") from None
        try:
            yield
        finally:
            self.preference_lock.release()

    async def _read_profile(self, read, *args):
        try:
            async with asyncio.timeout(PROFILE_READ_TIMEOUT):
                async with self._profile_access():
                    return await asyncio.to_thread(read, *args)
        except TimeoutError:
            raise SettingsError("读取本机设置超时。") from None

    async def read_coach(self):
        view = await self._read_profile(self.preferences.public, self.settings.enable_ai)
        return {**self.coach_settings, **view, "enabled": self.settings.enable_ai}

    async def save_coach(self, draft: CoachInput):
        async with self._profile_access():
            config = await asyncio.to_thread(self.preferences.save_coach, draft)
            # A preference-only change must not cause a second GAME_START query.
            if (
                self.settings.enable_ai == draft.enabled
                and (self.coach.client.config if self.coach else None) == config
            ):
                return
            previous, self.coach = self.coach, None
            if previous:
                await previous.close()
            self.settings.enable_ai = draft.enabled
            self._set_coach(config)

    async def test_coach(self, draft: CoachInput):
        from backend.ai_coach.llm_client import LLMClient

        config = await self._read_profile(self.preferences.for_test, draft)
        return await LLMClient(config).test()

    def receive_advice(self, reply):
        if self.flow.state == State.IN_GAME and self.live:
            self.coach_state = reply
            self.publish(
                {
                    **self.snapshot["state"],
                    "coach": self.coach_view(self.snapshot["state"]["build"]),
                }
            )

    def coach_view(self, plan):
        response = {**self.coach_settings, **self.coach_state}
        if plan and "item" in response:
            next_item = (plan.get("next_item") or {}).get("name")
            if self.live and response["item"] and not response.get("fallback"):
                # Inventory can change between the request and an SSE reply.
                from backend.ai_coach.prompt_builder import valid_items

                me, _, _ = player_and_teams(self.live)
                if response["item"] not in valid_items(self.svc.engine, plan, me, self.tier):
                    response.update(fallback=True, outdated=True)
            if response.get("fallback"):
                response["item"] = next_item
            response["consensus"] = bool(
                not response.get("fallback") and next_item and response.get("item") == next_item
            )
        return response

    def tiebreak(self, ids: list[int]):
        if not self.coach or not self.live or not self.snapshot["state"]["champion"]:
            raise ValueError("请先连接参谋并进入对局")
        from backend.ai_coach.trigger_guard import Scene

        keys = list(dict.fromkeys(str(k) for k in ids))
        if len(keys) != len(ids) or any(
            k not in self.svc.advisor.cards or k in self.selection.ids for k in keys
        ):
            raise ValueError("请选择不同的未锁定符文")
        self.coach.submit(
            Scene.AUGMENT_TIEBREAK,
            self.live,
            self.selection.ids,
            self.snapshot["state"]["build"],
            self.tier,
            keys,
        )

    async def vision_options(self):
        profile = await self._read_profile(self.preferences.read_vision)
        return {
            "enabled": self.settings.enable_icon_matcher,
            "show_card_scores": self.settings.show_card_scores,
            "windows_ocr": self.settings.windows_ocr_fallback,
            "ocr_status": self.ocr_status,
            "auto_record": self.settings.enable_auto_record,
            "death_recap": self.settings.enable_death_recap,
            "monitor": profile.monitor,
            "cards_calibrated": profile.calibrated,
            "hud_calibrated": bool(profile.hud_centers),
        }

    async def configure_vision(self, options: VisionOptions):
        async with self._profile_access():
            if not self.mock:
                await asyncio.to_thread(self.preferences.save_vision, options)
            self.settings.enable_icon_matcher = options.enabled
            self.settings.show_card_scores = options.show_card_scores
            self.settings.windows_ocr_fallback = options.windows_ocr
            self.settings.enable_auto_record = options.enabled and options.auto_record
            self.settings.enable_death_recap = options.death_recap
            self.recap.stop()  # Also invalidate callbacks from the previous display.
            if not options.death_recap:
                self.recap.reset()
            self.review = []
            self.detected = []
        # Driver import and worker shutdown have their own lock.
        await self._start_screen()

    async def _start_screen(self):
        from importlib import import_module

        async with self.screen_lock:
            if self.score_pipe:
                self.score_pipe.clear()
            if self.screen:
                await self.screen.close()
                self.screen = None
            self.vision_status = "off"
            self.four_cards = "none"
            self.ocr_status = "off"
            if self.settings.enable_icon_matcher:
                if self.mock:
                    self.vision_status = "mock"
                    if self.flow.state == State.IN_GAME:
                        self._mock_offers()
                else:
                    try:
                        module = await asyncio.to_thread(
                            import_module, "backend.vision_matcher.card_watcher"
                        )
                        self.vision_status = "loading"
                        if self.settings.windows_ocr_fallback:
                            self.ocr_status = "standby"
                        self.screen = module.ScreenWorker(
                            self.svc.db,
                            self.receive_cards,
                            self.receive_equipped if self.settings.enable_auto_record else None,
                            self.receive_vision_status,
                            windows_ocr=self.settings.windows_ocr_fallback,
                            on_ocr_status=self.receive_ocr_status,
                            on_four_cards=self.receive_four_cards,
                            on_score_row=self.receive_score_row
                            if self.score_pipe and self.settings.show_card_scores
                            else None,
                            on_hover=self.receive_hover
                            if self.settings.enable_auto_record
                            else None,
                        )
                        self.screen.start()
                    except (ImportError, OSError, ValueError, RuntimeError):
                        self.screen = None
                        self.vision_status = "unavailable"
            self.recompute()

    def receive_score_row(self, row):
        if self.score_pipe:
            self.score_pipe.observe(row, self.snapshot.get("state", {}))

    def receive_vision_status(self, status):
        self.vision_status = status
        if status in ("off", "waiting", "unavailable", "display"):
            self.four_cards = "none"
        self.recompute()

    def receive_four_cards(self, state):
        if self.flow.state == State.IN_GAME and self.live and self.settings.enable_icon_matcher:
            self.four_cards = state
            self.recompute()

    def receive_ocr_status(self, status):
        self.ocr_status = status
        self.recompute()

    def _mock_offers(self):
        if self.mock and self.settings.enable_icon_matcher and self.live:
            self.vision_status = "mock"
            self.receive_cards([["1048"], ["1195"], ["1058"]])

    def receive_cards(self, groups):
        if self.flow.state != State.IN_GAME or not self.live:
            return
        current = [[key for key in group if key in self.svc.advisor.cards] for group in groups]
        if current:
            if not self.detected:
                self.manual_offer = False
            self.review = []
        elif self.detected and self.settings.enable_auto_record:
            if not self.manual_offer:
                self.review = self.detected
            self.review_until = time.monotonic() + 24
        self.detected = current
        self.recompute()

    def _expire_review(self):
        # A manual choice protects this offer, not all subsequent missed offers.
        if not self.detected and time.monotonic() >= self.review_until:
            self.review = []
            self.manual_offer = False

    def _can_record(self):
        self._expire_review()
        return bool(
            self.settings.enable_icon_matcher
            and self.settings.enable_auto_record
            and self.flow.state == State.IN_GAME
            and self.live
            and not self.detected
            and not self.manual_offer
            and self.snapshot["state"]["champion"]
        )

    def receive_hover(self, observation):
        """Apply a fresh, position-specific observation only to an empty or automatic slot."""
        pos, key, expected = observation
        if (
            not self._can_record()
            or self.vision_status != "active"
            or self.four_cards != "none"
            or tuple(self.selection.slots) != expected
            or not 0 <= pos < MAX_PICKS
            or key not in self.svc.advisor.cards
            or key in self.removed_ids
        ):
            return
        old = expected[pos] if pos < len(expected) else None
        if old == key or (old and old not in self.auto_ids):
            return
        if key in expected:
            # Repair a gap after a missed offer without cloning a pick, moving
            # a manual entry or deleting another occupied slot on a conflict.
            if old or key not in self.auto_ids:
                return
            self.selection.remove(key)
        self.selection.set_slot(pos, key)
        if old:
            self.auto_ids.discard(old)
        self.auto_ids.add(key)
        if any(key in group for group in self.review):
            self.review = []
        self.recompute()
        self._record_choices()

    def receive_equipped(self, observations: list[str] | dict[int, str]):
        if not self._can_record():
            return
        # Only calibrated or geometrically anchored reads contain slot indices.
        located = isinstance(observations, dict)
        keys = list(observations.values()) if located else observations
        changed = False
        offered = {k for group in self.review for k in group}
        if offered and (len(keys) != 1 or keys[0] not in offered):
            # An unambiguous Chaos offer may produce a verified pair of random
            # rewards. Only an anchored pair in the next two empty slots qualifies.
            start = len(self.selection.ids)
            if not (
                located
                and [CHAOS_AUGMENT] in self.review
                and start + 2 <= MAX_PICKS
                and set(observations) == {start, start + 1}
                and all(self.selection.slots[:start])
                and len(set(keys)) == 2
                and all(
                    k in self.svc.advisor.cards
                    and k not in self.selection.ids
                    and k not in self.removed_ids
                    and k != CHAOS_AUGMENT
                    for k in keys
                )
            ):
                return
        for pos, key in observations.items() if located else enumerate(keys):
            if (
                key not in self.svc.advisor.cards
                or key in self.removed_ids
                or key in self.selection.ids
                or self.selection.full
            ):
                continue
            if located:
                slots = self.selection.slots
                if not 0 <= pos < MAX_PICKS or (pos < len(slots) and slots[pos]):
                    continue
                self.selection.set_slot(pos, key)
            else:
                self.selection.lock(key)
            self.auto_ids.add(key)
            changed = True
        if changed:
            self.review = []
            self.recompute()
            self._record_choices()

    def _record_choices(self):
        hero = self.snapshot["state"]["champion"]
        if self.mock or not self.settings.enable_auto_record or not self.history_key or not hero:
            return
        entry = {
            "key": self.history_key,
            "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "hero": hero["id"],
            "cards": self.selection.ids,
        }

        async def save():
            async with self.history_lock:
                try:
                    await asyncio.to_thread(self.history.update, entry)
                    warning = False
                except (OSError, ValueError, TypeError):
                    warning = True
                if warning != self.record_warning:
                    self.record_warning = warning
                    self.recompute()

        job = asyncio.create_task(save())
        self.history_jobs.add(job)
        job.add_done_callback(self.history_jobs.discard)

    async def read_history(self, clear=False):
        if self.mock:
            return []
        if self.history_jobs:
            await asyncio.gather(*list(self.history_jobs), return_exceptions=True)
        async with self.history_lock:
            if clear:
                await asyncio.to_thread(self.history.clear)
                return []
            return await asyncio.to_thread(self.history.view, self.svc.db)

    async def close(self):
        self.recap.reset()
        await self.updater.close()
        jobs = list(self.tasks)
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        if self.screen:
            await self.screen.close()
        if self.score_pipe:
            await self.score_pipe.close()
        if self.history_jobs:
            await asyncio.gather(*list(self.history_jobs), return_exceptions=True)
        if self.coach:
            await self.coach.close()

    async def _collect(self, client, interval: float, receive):
        try:
            while True:
                start = time.monotonic()
                try:
                    receive(await client.poll())
                except (
                    KeyError,
                    TypeError,
                    ValueError,
                    AttributeError,
                    OSError,
                    RuntimeError,
                ) as exc:
                    # A partial game payload or a disappearing process cannot end polling.
                    LOG.debug("本地数据暂不可用（%s）", type(exc).__name__)
                wait = interval
                if client is self.client and (
                    self.lcu.phase == "ReadyCheck"
                    or (
                        self.lcu.phase == "ChampSelect"
                        and (not self.lcu.session or self.lcu.first_picks is not None)
                    )
                ):
                    # The personal opening choice lasts only a few seconds.
                    wait = min(interval, 0.4)
                elif client is self.client and (
                    (self.settings.enable_auto_accept and self.lcu.phase == "Matchmaking")
                    or (self.settings.enable_quick_swap and self.lcu.phase == "ChampSelect")
                ):
                    wait = min(interval, 0.7)
                await asyncio.sleep(max(0.05, wait - (time.monotonic() - start)))
        finally:
            await client.close()

    def receive_lcu(self, sample: LCUSample):
        self.lcu = sample
        self.recompute()

    async def configure_client(self, options: ClientOptions):
        async with self._profile_access():
            changes = {
                "enable_auto_accept": options.auto_accept,
                "enable_quick_swap": options.quick_swap,
            }
            # A demo can switch its own fixture, never change how a real session acts.
            if not self.mock:
                await asyncio.to_thread(self.preferences.update_settings, **changes)
            self.settings.enable_auto_accept = options.auto_accept
            self.settings.enable_quick_swap = options.quick_swap
            if self.client:
                self.client.configure(options.auto_accept, options.quick_swap)
            if self.mock and self.lcu.phase == "ChampSelect" and self.lcu.first_picks is None:
                self.lcu.ticket = secrets.token_urlsafe(18) if options.quick_swap else ""
            elif not options.quick_swap:
                self.lcu.ticket = ""
                self.lcu.swap_hint = ""
            self.recompute()

    async def swap_bench(self, body: BenchSwap):
        if not self.settings.enable_quick_swap:
            raise ValueError("请先在设置中开启快速换人")
        if self.swapping:
            raise ValueError("正在换人，请稍候")
        draft = self.snapshot["state"]["draft"]
        if (
            not draft
            or draft.get("opening") is not None
            or not self.lcu.ticket
            or body.ticket != self.lcu.ticket
            or not any(row["id"] == str(body.champion_id) for row in draft["bench"])
        ):
            raise ValueError("备选席或当前英雄已变化，请重新选择")
        self.swapping = True
        try:
            if self.mock:
                session = self.lcu.session
                identity = seat(session or {})
                if not identity:
                    raise ValueError("模拟选人已结束")
                me = next(r for r in session["myTeam"] if r["cellId"] == identity[1])
                hero = next(r for r in bench_rows(session) if r["championId"] == body.champion_id)
                hero["championId"], me["championId"] = me["championId"], hero["championId"]
                self.lcu.ticket = secrets.token_urlsafe(18)
                self.recompute()
            elif self.client:
                self.receive_lcu(await self.client.swap(body.champion_id, body.ticket))
            else:
                raise ValueError("客户端尚未连接")
        finally:
            self.swapping = False

    def receive_live(self, payload: dict | None):
        self.misses = 0 if payload else self.misses + 1
        if payload:
            # Re-rendering an old snapshot must never renew capture permission.
            self.live_until = time.monotonic() + min(
                6, self.settings.live_interval + self.settings.live_timeout + 0.5
            )
        else:
            self.live_until = 0.0
            self.recap.stop()
        if payload or self.misses >= 2 or self.lcu.phase == "ChampSelect":
            previous = self.live or {}
            old_time = previous.get("gameData", {}).get("gameTime", 0)
            new_time = (payload or {}).get("gameData", {}).get("gameTime", 0)
            reset = payload is not None and new_time + 30 < old_time
            if payload and self.flow.state == State.IN_GAME and self.style_hero:
                me, _, _ = player_and_teams(payload)
                cid = self.svc.engine.champions.resolve(me)
                reset = reset or bool(cid and cid != self.style_hero)
            self.live = payload
            self.recompute(reset)

    def mock_phase(self, phase: State, *, opening: bool = False):
        if not self.mock:
            raise ValueError("仅模拟模式可切换场景")
        self.live = None
        if phase == State.CHAMP_SELECT:
            session = json.loads((FIXTURES / "mock_champ_select.json").read_bytes())
            hand = None
            if opening:
                me = next(
                    p for p in session["myTeam"] if p["cellId"] == session["localPlayerCellId"]
                )
                bench = session["benchChampions"]
                hand = (me["championId"], bench[0]["championId"], bench[1]["championId"])
                me["championId"] = 0
                session["benchChampions"] = bench[2:]
                session["allowSubsetChampionPicks"] = True
            self.lcu = LCUSample(
                "ChampSelect",
                session,
                ticket=secrets.token_urlsafe(18)
                if self.settings.enable_quick_swap and not opening
                else "",
                first_picks=hand,
                swap_hint="请先在客户端完成首次选择" if opening else "",
            )
        elif phase == State.IN_GAME:
            self.lcu = LCUSample("InProgress")
            self.live = json.loads((FIXTURES / "mock_live_allgamedata.json").read_bytes())
        elif phase == State.POST_GAME:
            self.lcu = LCUSample("EndOfGame")
        else:
            self.lcu = LCUSample()
            self.flow.state = State.IDLE
        self.recompute(reset=phase == State.IDLE)
        if phase == State.IN_GAME:
            self._mock_offers()

    def recompute(self, reset: bool = False):
        before = self.flow.state
        phase = self.flow.update(self.lcu.phase, bool(self.live))
        if (
            reset
            or phase in (State.IDLE, State.POST_GAME)
            or (phase == State.CHAMP_SELECT and before != phase)
        ):
            self.style_hero = self.style_ticket = ""
            self.style_id = "auto"
        self.board = None
        if reset or (phase != before and phase != State.POST_GAME):
            self.selection = Selection(self.svc.advisor.cards)
            self.auto_ids.clear()
            self.removed_ids.clear()
            self.manual_offer = False
            self.history_key = ""
            if phase == State.IN_GAME:
                self.match_number += 1
                self.match_start = time.monotonic()
                self.history_key = secrets.token_hex(8)
        if reset or phase != State.IN_GAME or not self.live:
            self.detected = []
            self.review = []
            self.four_cards = "none"
        self._expire_review()
        if reset or (phase != before and phase != State.IN_GAME):
            if self.coach:
                self.coach.reset()
            self.coach_state = {"status": "idle"}
        db = self.svc.db
        snap = {
            "phase": phase,
            # Session-local counter only. A WebSocket reconnect or live data
            # gap must not be mistaken for the start of a new game.
            "match_number": self.match_number if phase == State.IN_GAME else 0,
            "mock": self.mock,
            "lcu": self.lcu.connected,
            "ready": self.lcu.ready if phase == State.IDLE else "",
            "client_options": {
                "auto_accept": self.settings.enable_auto_accept,
                "quick_swap": self.settings.enable_quick_swap,
            },
            "live": self.live is not None,
            "tier": self.tier,
            "patch": db["patch"],
            "seq": db["seq"],
            "sync": dict(self.sync_status),
            "update": self.updater.view(),
            "snapshot_at": db["snapshot_at"],
            "banner": (
                "客户端读取权限不足，可检查游戏平台与助手的启动权限是否一致。对局数据仍会独立连接。"
                if self.lcu.denied
                else ""
            ),
            "champion": None,
            "draft": None,
            "build": None,
            "player": None,
            "selected": list(self.selection.slots),
            "pick_limit": MAX_PICKS,
            "top": [],
            "style": None,
            "recommendations": [],
            "values": {},
            "detected": self.detected,
            "offers": [],
            "reviewing": bool(self.review and not self.detected),
            "auto_ids": sorted(self.auto_ids),
            "vision": {
                "status": self.vision_status,
                "four_cards": self.four_cards,
                "ocr_status": self.ocr_status,
                "enabled": self.settings.enable_icon_matcher,
                "show_card_scores": self.settings.show_card_scores,
                "auto_record": self.settings.enable_auto_record,
                "death_recap": self.settings.enable_death_recap,
                "record_warning": self.record_warning,
            },
            "thresholds": self.settings.thresholds.model_dump(),
        }
        if phase == State.CHAMP_SELECT:
            draft = rank_select(
                self.lcu.session or {}, self.svc.advisor, self.tier, self.lcu.first_picks
            )
            draft["ticket"] = (
                self.lcu.ticket
                if self.settings.enable_quick_swap and self.lcu.first_picks is None
                else ""
            )
            draft["swap_hint"] = self.lcu.swap_hint if self.settings.enable_quick_swap else ""
            snap.update(draft=draft, champion=db["champions"].get(draft["champion_id"]))
            if snap["champion"]:
                cid = snap["champion"]["id"]
                self._track_style(cid)
                current = self.svc.engine.styles.resolve(cid, locked=self.style_id)
                self.board = self.svc.offers.rank(snap["champion"], self.tier, current)
                snap["style"] = self._style_panel(cid, current)
                snap["style"]["suggestions"] = [
                    {"name": self.svc.advisor.cards[row["id"]]["name"], "value": row["value"]}
                    for row in self.board.ranked[:3]
                ]
            elif self.lcu.first_picks is not None:
                self.style_hero = self.style_ticket = ""
                self.style_id = "auto"
        elif phase == State.IN_GAME and self.live:
            live = self.live
            player, _, _ = player_and_teams(live)
            if cid := self.svc.engine.champions.resolve(player):
                self._track_style(cid)
            plan = self.svc.engine.evaluate(live, self.selection.ids, self.tier, self.style_id)
            champion = plan["champion"]
            snap.update(
                champion=champion,
                build=plan,
                player={
                    "level": player.get("level", 1),
                    "is_dead": bool(player.get("isDead")),
                    "gold": int(live["activePlayer"].get("currentGold", 0)),
                    "seconds": int(live.get("gameData", {}).get("gameTime", 0)),
                    "kda": [
                        player.get("scores", {}).get(k, 0) for k in ("kills", "deaths", "assists")
                    ],
                },
            )
            if champion:
                snap["style"] = self._style_panel(champion["id"], plan["style"])
                self.board = self.svc.offers.rank(
                    champion,
                    self.tier,
                    plan["style"],
                    self.selection.ids,
                    plan["purchases"],
                    plan["threat"],
                )
                snap["offers"] = self.board.offers(self.detected or self.review)
                snap["top"] = self.board.top
                snap["recommendations"] = self.board.home
                snap["values"] = self.board.values
        if self.settings.enable_death_recap:
            self.recap.observe(
                snap["match_number"], snap["player"], self.live_until, mock=self.mock
            )
            snap["damage"] = self.recap.view()
        if self.screen:
            self.screen.match = self.match_number
            self.screen.slots = tuple(self.selection.slots)
            self.screen.level = (snap["player"] or {}).get("level", 0) if snap["champion"] else 0
        snap["coach"] = self.coach_view(snap["build"])
        if self.score_pipe:
            self.score_pipe.refresh(snap)
        self.publish(snap)
        if self.coach and snap["build"] and snap["champion"]:
            try:
                self.coach.poll(self.live, self.selection.ids, snap["build"], self.tier)
            except (KeyError, TypeError, ValueError, AttributeError, RuntimeError):
                LOG.debug("战术参谋暂不可用")

    def publish(self, snap: dict, *, progress_only: bool = False):
        if self.snapshot.get("state") == snap:
            return
        self.revision += 1
        self.snapshot = {"revision": self.revision, "state": snap}
        if progress_only:
            self.snapshot["progress_only"] = True
        # A slow browser can miss intermediate states, never the latest full snapshot.
        for queue in self.listeners:
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(self.snapshot)

    def set_tier(self, tier: str):
        self.tier = tier_key(tier)
        self.recompute()

    def _track_style(self, cid: str):
        # Keep the same hero through LCU -> loading -> Live. An old window
        # must not be able to lock the previous hero (or the previous match).
        if cid != self.style_hero or (
            self.style_id != "auto" and self.style_id not in self.svc.engine.styles.choices[cid]
        ):
            self.style_hero = cid
            self.style_id = "auto"
            self.style_ticket = secrets.token_urlsafe(12)

    def _style_panel(self, cid: str, current: dict):
        return {
            **self.svc.engine.styles.panel(cid, self.tier, current),
            "ticket": self.style_ticket,
        }

    def set_style(self, choice: PlaystyleChoice):
        panel = self.snapshot["state"]["style"]
        cid = str(choice.champion_id)
        if not panel or cid != self.style_hero or choice.ticket != self.style_ticket:
            raise ValueError("本局英雄已变化，请重新选择流派")
        if choice.style != "auto" and choice.style not in self.svc.engine.styles.choices[cid]:
            raise ValueError("该英雄暂不支持此流派")
        self.style_id = choice.style
        self.recompute()

    def search(self, query, rarity, limit):
        hero = self.snapshot["state"]["champion"] or {}
        advisor = self.svc.advisor
        if self.board and not query.strip():
            return [
                {**advisor.cards[row["id"]], **row}
                for row in self.board.ranked
                if not rarity or advisor.cards[row["id"]]["rarity"] == rarity
            ][:limit]
        rows = advisor.search(
            query, hero.get("id", ""), self.tier, rarity, limit, self.selection.ids
        )
        return [{**row, **self.board.rows[row["id"]]} for row in rows] if self.board else rows

    def preview_bench(self, hero_id: int) -> dict:
        """Compare the requested hero with the current pick without modifying either."""
        draft = self.snapshot["state"]["draft"]
        if not draft:
            return {}
        hero = next((r for r in draft["bench"] if r["id"] == str(hero_id)), None)
        if not hero:
            return {}
        me = next((r for r in draft["team"] if r["me"]), None)
        delta = None
        if me and me["win_rate"] is not None and hero["win_rate"] is not None:
            delta = hero["win_rate"] - me["win_rate"]
        return {
            "best": hero,
            "other": me,
            "difference": abs(delta) if delta is not None else None,
            "lower": delta is not None and delta < 0,
            "cards": self.svc.advisor.top(hero_id, self.tier, limit=3),
            "tier": self.tier,
        }

    def preview(self, key: int) -> dict:
        """Counterfactual purchase order. No state write, capture or coach request."""
        aid = str(key)
        now = self.snapshot["state"]["build"]
        if (
            not self.live
            or not now
            or not now["champion"]
            or aid not in self.svc.advisor.cards
            or aid in self.selection.ids
            or self.selection.full
        ):
            return {}
        cid = now["champion"]["id"]
        plan = self.svc.engine.evaluate(
            self.live, [*self.selection.ids, aid], self.tier, self.style_id
        )
        table = self.svc.db["tiers"][self.tier]
        return {
            "id": aid,
            "champion": cid,
            "tier": self.tier,
            "style": plan["style"],
            "recommendation": self.board.rows[aid],
            "synergies": plan["synergies"],
            "slots": plan["slots"],
            "next_item": plan["next_item"],
            "hero_rate": table["heroes"].get(cid, {}).get("win_rate"),
            "changed": [r["id"] for r in now["slots"]] != [r["id"] for r in plan["slots"]],
        }

    def change_card(self, key: int, remove: bool = False):
        if self.flow.state != State.IN_GAME or not self.live:
            raise ValueError("请在对局中选择强化符文")
        if remove:
            self.selection.remove(key)
            self.auto_ids.discard(str(key))
            self.removed_ids.add(str(key))
        else:
            self.selection.lock(key)
            self.auto_ids.discard(str(key))
            self.removed_ids.discard(str(key))
            if self.detected or self.review:
                self.manual_offer = True
                self.review = []
        self.recompute()
        self._record_choices()

    def request_sync(self):
        if self.sync_status["running"]:
            return
        self.sync_status = Progress("meta", 0, 2).status()
        self.recompute()
        self._sync_task = self.spawn(self._sync())
        self._sync_task.add_done_callback(self._sync_ended)

    async def cancel_check(self):
        # Once the worker starts downloading data it may publish a new database.
        # Only the initial, read-only check can be interrupted from the panel.
        task = self._sync_task
        if (
            task is not None
            and self.sync_status.get("stage") == "meta"
            and self.sync_status["done"] < self.sync_status["total"]
        ):
            if not task.cancelling():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _sync_ended(self, task: asyncio.Task):
        # Includes cancellation before the coroutine's first instruction, and
        # unexpected worker errors. Neither should leave the sync button locked.
        cancelled = task.cancelled()
        if not cancelled and (exc := task.exception()) is not None:
            LOG.debug("同步任务异常（%s）", type(exc).__name__)
        if task is not self._sync_task:
            return
        self._sync_task = None
        if self.sync_status["running"]:
            self.sync_status = {
                "running": False,
                "failed": not cancelled,
                "message": "已取消检查，继续使用本地数据"
                if cancelled
                else "同步中断，继续使用本地数据",
                "percent": self.sync_status["percent"],
            }
            self.recompute()

    def _sync_progress(self, step: Progress):
        if not self.sync_status["running"] or step.percent < self.sync_status["percent"]:
            return
        self.sync_status = step.status()
        self.publish({**self.snapshot["state"], "sync": dict(self.sync_status)}, progress_only=True)

    async def _sync(self):
        loop = asyncio.get_running_loop()

        def icons_progress(step: Progress):
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(self._sync_progress, step)

        applied = False
        failed = False
        first, self._retry_source = self._retry_source, "raw"
        try:
            fresh = await refresh(self.svc.db, self._sync_progress, first=first)
            changed = fresh is not self.svc.db
            replacement = (
                await asyncio.to_thread(Services, fresh, self.settings) if changed else self.svc
            )
            self.svc = replacement
            if self.coach:
                self.coach.engine = replacement.engine
            self.selection = Selection(replacement.advisor.cards, self.selection.slots)
            applied = True
            self.sync_status = Progress("load", 1, 1).status()
            self.recompute()
            found, count = await asyncio.to_thread(cache_assets, fresh, progress=icons_progress)
            self._sync_progress(Progress("index", 0, 1))
            self.svc.assets = await asyncio.to_thread(manifest, fresh)
            if self.settings.enable_icon_matcher and not self.mock and changed:
                self.detected = []
                await self._start_screen()
            self._sync_progress(Progress("index", 1, 1))
            result = "同步完成 100%" if changed else "数据已是最新"
            message = f"{result} · 图标就绪 {found}/{count}"
            if found < count:
                message = f"数据已同步 · 图标就绪 {found}/{count}，稍后可再次同步补齐"
            percent = 100
        except (httpx.HTTPError, OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            LOG.debug("同步失败（%s）", type(exc).__name__)
            failed = True
            if applied:
                message = "数据已同步，图标更新未完成"
            else:
                # A stuck resolver may use up the whole deadline on any route.
                if isinstance(exc, SyncError) and exc.code == "check_timeout":
                    last = self.sync_status.get("source") or first
                    self._retry_source = ROUTES[last][1]
                reason = str(exc) if isinstance(exc, SyncError) else "同步未完成"
                message = f"{reason}。继续使用本地数据"
            percent = self.sync_status["percent"]
        self.sync_status = {
            "running": False,
            "message": message,
            "percent": percent,
            "failed": failed,
        }
        self.recompute()

"""Loopback LCU reads and two narrowly scoped opt-in actions. No input hooks."""

from __future__ import annotations

import asyncio
import re
import secrets
import time
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import httpx
import psutil

PHASE = "/lol-gameflow/v1/gameflow-phase"
GAMEFLOW = "/lol-gameflow/v1/session"
READY = "/lol-matchmaking/v1/ready-check"
SELECT = "/lol-champ-select/v1/session"
SUBSET = "/lol-lobby-team-builder/champ-select/v1/subset-champion-list"
PICKABLE = "/lol-champ-select/v1/pickable-champion-ids"
MAYHEM_QUEUE = 2400


class State(StrEnum):
    IDLE = "IDLE"
    CHAMP_SELECT = "CHAMP_SELECT"
    IN_GAME = "IN_GAME"
    POST_GAME = "POST_GAME"


class GameFlow:
    def __init__(self):
        self.state = State.IDLE

    def update(self, phase: str | None, live: bool) -> State:
        if live:
            self.state = State.IN_GAME
        elif phase == "ChampSelect":
            self.state = State.CHAMP_SELECT
        elif phase in ("InProgress", "Reconnect", "GameStart"):
            self.state = State.IN_GAME
        elif (
            phase in ("WaitingForStats", "PreEndOfGame", "EndOfGame") or self.state == State.IN_GAME
        ):
            self.state = State.POST_GAME
        else:
            self.state = State.IDLE
        return self.state


@dataclass(frozen=True)
class Credentials:
    port: int
    token: str = field(repr=False)

    def __post_init__(self):
        if not 1 <= self.port <= 65535 or not self.token:
            raise ValueError("无效的本地连接信息")


@dataclass
class LCUSample:
    phase: str | None = None
    session: dict | None = None
    denied: bool = False
    ready: str = ""
    ticket: str = ""
    swap_hint: str = ""
    # None outside the opening pick, () while the client is dealing the cards.
    first_picks: tuple[int, ...] | None = None

    @property
    def connected(self):
        return self.phase is not None


def from_args(args: list[str]) -> Credentials | None:
    values = {}
    for arg in args:
        match = re.fullmatch(r"--(app-port|remoting-auth-token)=(.+)", arg.strip('"'))
        if match:
            values[match[1]] = match[2].strip('"')
    try:
        return Credentials(int(values["app-port"]), values["remoting-auth-token"])
    except (ValueError, KeyError):
        return None


def from_lockfile(path: Path) -> Credentials | None:
    try:
        name, _, port, password, scheme = path.read_text(encoding="utf-8-sig").strip().split(":")
        if scheme == "https" and name.casefold() in {"leagueclient", "leagueclientux"}:
            return Credentials(int(port), password)
    except PermissionError:
        raise
    except (ValueError, OSError):
        pass
    return None


def discover(lockfile: str = "") -> tuple[Credentials | None, bool]:
    denied = False
    paths = [Path(lockfile)] if lockfile else []
    for proc in psutil.process_iter(["name"]):
        name = (proc.info.get("name") or "").casefold()
        if name not in {"leagueclientux.exe", "leagueclient.exe"}:
            continue
        try:
            if name == "leagueclientux.exe" and (creds := from_args(proc.cmdline())):
                return creds, False
        except (psutil.AccessDenied, PermissionError):
            denied = True
        except (psutil.Error, OSError):
            continue
        try:
            paths.append(Path(proc.exe()).parent / "lockfile")
        except (psutil.AccessDenied, PermissionError):
            denied = True
        except (psutil.Error, OSError):
            pass
    for path in dict.fromkeys(paths):
        try:
            if creds := from_lockfile(path):
                return creds, False
        except PermissionError:
            denied = True
    return None, denied


def ready_status(data: object) -> str:
    if not isinstance(data, dict):
        return "unknown"
    if data.get("playerResponse") == "Accepted" or data.get("state") == "EveryoneReady":
        return "accepted"
    if data.get("playerResponse") == "Declined":
        return "declined"
    if data.get("state") == "InProgress" and data.get("playerResponse") == "None":
        return "pending"
    return "unknown"


def bench_rows(session: dict) -> list[dict]:
    """LCU releases use either benchChampions objects or a benchChampionIds array."""
    rows = session.get("benchChampions")
    if rows is None:
        rows = session.get("benchChampionIds")
    if not isinstance(rows, list):
        return []
    seen = set()
    result = []
    for raw in rows:
        row = raw if isinstance(raw, dict) else {"championId": raw}
        value = str(row.get("championId"))
        if not re.fullmatch(r"[1-9][0-9]{0,5}", value) or value in seen:
            continue
        result.append(row)
        seen.add(value)
    return result


def choosing_first(session: dict, *, mayhem: bool = False) -> bool:
    """Opening ARAM champion cards are private to the local player, unlike the bench."""
    subset = session.get("allowSubsetChampionPicks") is True
    if not (subset or session.get("benchEnabled") is True or mayhem):
        return False
    if session.get("isSpectating") or session.get("skipChampionSelect"):
        return False
    timer = session.get("timer")
    if isinstance(timer, dict) and timer.get("phase") in {
        "FINALIZATION",
        "GAME_STARTING",
        "INACTIVE",
    }:
        return False
    cell = session.get("localPlayerCellId")
    if type(cell) is not int or cell < 0:
        # The personal endpoint can already be ready before myTeam is populated.
        return cell is None and (subset or mayhem)
    active = False
    actions = session.get("actions")
    for group in actions if isinstance(actions, list) else ():
        for action in group if isinstance(group, list) else ():
            if (
                not isinstance(action, dict)
                or action.get("actorCellId") != cell
                or action.get("type") != "pick"
            ):
                continue
            if action.get("completed") is True:
                return False
            if action.get("isInProgress") is True and action.get("completed") is False:
                active = True
    team = session.get("myTeam")
    for row in team if isinstance(team, list) else ():
        if isinstance(row, dict) and row.get("cellId") == cell:
            # A hover can populate championId while the local pick is still open.
            return active or row.get("championId") in (None, 0, "0", -1)
    return active or subset or mayhem


def champion_cards(raw: object) -> tuple[int, ...]:
    # Never treat a general roster, malformed response or duplicate as a hand.
    if (
        isinstance(raw, list)
        and len(raw) in (2, 3)
        and all(type(cid) is int and 0 < cid <= 99999 for cid in raw)
        and len(set(raw)) == len(raw)
    ):
        return tuple(raw)
    return ()


def seat(session: dict) -> tuple[str, int, int] | None:
    """Identify the local pick, excluding spectators, custom and closed benches."""
    cell = session.get("localPlayerCellId")
    timer = session.get("timer") or {}
    if (
        type(cell) is not int
        or cell < 0
        or session.get("benchEnabled") is not True
        or session.get("isSpectating")
        or session.get("isCustomGame")
        or session.get("skipChampionSelect")
        or choosing_first(session)
        or not isinstance(timer, dict)
        or timer.get("phase") in {"GAME_STARTING", "INACTIVE"}
        or (timer.get("isInfinite") is False and timer.get("adjustedTimeLeftInPhase") == 0)
    ):
        return None
    team = session.get("myTeam")
    if not isinstance(team, list):
        return None
    for row in team:
        if isinstance(row, dict) and row.get("cellId") == cell:
            hero = row.get("championId")
            if type(hero) is int and hero > 0:
                return str(session.get("gameId") or 0), cell, hero
    return None


class LCUClient:
    def __init__(self, lockfile: str = "", transport=None):
        self.lockfile = lockfile
        self.credentials: Credentials | None = None
        self.auto_accept = self.quick_swap = False
        self._attempt = ""
        self._gate = asyncio.Lock()
        self._seat = None
        self._ticket = ""
        self._last_swap = float("-inf")
        self.http = httpx.AsyncClient(
            verify=False, timeout=1, trust_env=False, follow_redirects=False, transport=transport
        )

    def configure(self, auto_accept: bool, quick_swap: bool):
        self.auto_accept, self.quick_swap = auto_accept, quick_swap
        if not quick_swap:
            self._revoke()

    def _revoke(self):
        self._ticket, self._seat = "", None

    async def _read(self, creds: Credentials, path: str):
        response = await self.http.get(
            f"https://127.0.0.1:{creds.port}" + path, auth=httpx.BasicAuth("riot", creds.token)
        )
        response.raise_for_status()
        try:
            return response.json()
        except ValueError:
            raise httpx.DecodingError("客户端返回的数据不完整") from None

    async def _mayhem(self, creds: Credentials, phase: str) -> bool:
        """A missing or conflicting queue is never permission to modify another mode."""
        try:
            try:
                flow = await self._read(creds, GAMEFLOW)
            except httpx.HTTPStatusError as exc:
                # Before a game session is allocated a pending ready check may
                # only have a lobby. A broken/auth-failed session never qualifies.
                if exc.response.status_code != 404 or phase != "ReadyCheck":
                    return False
                flow = {}
            if not isinstance(flow, dict) or flow.get("phase", phase) != phase:
                return False
            game = flow.get("gameData") or {}
            queue = game.get("queue") or {}
            if game.get("isCustomGame") or queue.get("isRanked"):
                return False
            queue_id = queue.get("id")
            if queue_id in (None, 0, "0"):
                lobby = await self._read(creds, "/lol-lobby/v2/lobby")
                config = lobby.get("gameConfig") or {}
                if config.get("isCustom") or lobby.get("isCustom") or config.get("isRanked"):
                    return False
                queue_id = config.get("queueId")
                if await self._read(creds, PHASE) != phase:
                    return False
            return str(queue_id) == str(MAYHEM_QUEUE)
        except (httpx.HTTPError, ValueError, AttributeError, TypeError, OSError):
            return False

    async def _ready(self, creds: Credentials) -> LCUSample:
        try:
            check = await self._read(creds, READY)
            status = ready_status(check)
            if status in {"accepted", "declined"}:
                self._attempt = status
            if status != "pending" or not self.auto_accept or check.get("suppressUx"):
                return LCUSample("ReadyCheck", ready=status)
            if self._attempt:
                return LCUSample("ReadyCheck", ready=self._attempt)
            if not await self._mayhem(creds, "ReadyCheck"):
                return LCUSample("ReadyCheck", ready="manual")
            # Recheck after queue discovery in case the user already responded.
            check = await self._read(creds, READY)
            status = ready_status(check)
            if (
                not self.auto_accept
                or status != "pending"
                or check.get("suppressUx")
                or self.credentials != creds
            ):
                return LCUSample("ReadyCheck", ready=status)
            self._attempt = "failed"  # Never repeat even a timed-out POST.
            reply = await self.http.post(
                f"https://127.0.0.1:{creds.port}/lol-matchmaking/v1/ready-check/accept",
                auth=httpx.BasicAuth("riot", creds.token),
            )
            if reply.is_success:
                self._attempt = "submitted"
            return LCUSample("ReadyCheck", ready=self._attempt)
        except (httpx.HTTPError, OSError, ValueError):
            return LCUSample("ReadyCheck", ready=self._attempt or "unknown")

    async def _champion_cards(self, creds: Credentials, session: dict) -> tuple[int, ...]:
        for path in (SUBSET, PICKABLE):
            try:
                async with asyncio.timeout(0.35):
                    cards = champion_cards(await self._read(creds, path))
                if cards and path == PICKABLE:
                    public = {int(row["championId"]) for row in bench_rows(session)}
                    if public.intersection(cards):
                        continue
                if cards:
                    return cards
            except (httpx.HTTPError, OSError, ValueError):
                # Older clients can lack the subset endpoint. Keep the draft and bench live.
                continue
        return ()

    async def _draft(self, creds: Credentials) -> LCUSample:
        try:
            session = await self._read(creds, SELECT)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            session = None
        sample = LCUSample("ChampSelect", session if isinstance(session, dict) else None)
        session = sample.session or {}
        opening = choosing_first(session)
        if session and not opening and choosing_first(session, mayhem=True):
            # Some clients enable the bench only after the opening hand.
            opening = await self._mayhem(creds, "ChampSelect")
        if opening:
            self._revoke()
            sample.first_picks = await self._champion_cards(creds, session)
            sample.swap_hint = "请先在客户端完成首次选择"
            return sample
        key = seat(sample.session or {})
        if not self.quick_swap or not key:
            self._revoke()
            if self.quick_swap:
                sample.swap_hint = "当前备选席不可换人"
        elif not await self._mayhem(creds, "ChampSelect"):
            self._revoke()
            sample.swap_hint = "仅限已确认的海克斯大乱斗队列"
        elif self.quick_swap:
            if self._seat != (creds, key):
                self._ticket = secrets.token_urlsafe(18)
                self._seat = (creds, key)
            sample.ticket = self._ticket
        return sample

    async def swap(self, champion_id: int, ticket: str) -> LCUSample:
        async with self._gate:
            creds = self.credentials
            if not self.quick_swap or not creds:
                raise ValueError("快速换人未开启或客户端已断开")
            if type(champion_id) is not int or not 0 < champion_id <= 99999:
                raise ValueError("无效的备选英雄")
            if not ticket or ticket != self._ticket or not self._seat:
                raise ValueError("当前英雄已变更，请刷新备选席")
            if time.monotonic() - self._last_swap < 1.0:
                raise ValueError("正在更新备选席，请稍候")
            try:
                if await self._read(creds, PHASE) != "ChampSelect" or not await self._mayhem(
                    creds, "ChampSelect"
                ):
                    self._revoke()
                    raise ValueError("当前不在海克斯大乱斗选人阶段")
                session = await self._read(creds, SELECT)
                if (
                    not isinstance(session, dict)
                    or not self.quick_swap
                    or not self._seat
                    or self._seat != (creds, seat(session))
                    or ticket != self._ticket
                    or self.credentials != creds
                ):
                    self._revoke()
                    raise ValueError("选人状态已变更，请重新选择")
                if self._seat[1][2] == champion_id or not any(
                    str(row["championId"]) == str(champion_id)
                    and row.get("isAvailable") is not False
                    for row in bench_rows(session)
                ):
                    raise ValueError("该英雄已离开备选席或暂不可选")
                self._revoke()
                self._last_swap = time.monotonic()
                reply = await self.http.post(
                    f"https://127.0.0.1:{creds.port}/lol-champ-select/v1/session/bench/swap/{champion_id}",
                    auth=httpx.BasicAuth("riot", creds.token),
                )
                if not reply.is_success:
                    raise ValueError("客户端未接受换人，请检查英雄可用状态和冷却")
                return await self._draft(creds)
            except (httpx.HTTPError, OSError):
                self._revoke()
                raise ValueError("未能确认换人结果，请查看客户端。不会重复发送。") from None

    async def poll(self) -> LCUSample:
        async with self._gate:
            return await self._sample()

    async def _sample(self) -> LCUSample:
        try:
            if not self.credentials:
                self.credentials, denied = await asyncio.to_thread(discover, self.lockfile)
                if not self.credentials:
                    return LCUSample(denied=denied)
            creds = self.credentials
            phase = await self._read(creds, PHASE)
            if not isinstance(phase, str):
                self._revoke()
                return LCUSample()
            if phase != "ChampSelect":
                self._revoke()
            if phase == "ReadyCheck":
                return await self._ready(creds)
            self._attempt = ""
            if phase == "ChampSelect":
                return await self._draft(creds)
            return LCUSample(phase)
        except (psutil.AccessDenied, PermissionError):
            self._revoke()
            return LCUSample(denied=True)
        except (httpx.HTTPError, OSError, psutil.Error, ValueError):
            self._revoke()
            self.credentials = None
            return LCUSample()

    async def close(self):
        await self.http.aclose()


def rank_select(
    session: dict, advisor, tier: str, first_picks: tuple[int, ...] | None = None
) -> dict:
    heroes = advisor.db["tiers"][tier]["heroes"]
    local = session.get("localPlayerCellId")
    champion_id = None

    def entry(key: str, me: bool = False) -> dict:
        champion = advisor.champions.get(key)
        record = heroes.get(key, {})
        return {
            "id": key,
            "name": champion["name"] if champion else "英雄 " + key,
            "title": champion["title"] if champion else "暂无资料",
            "win_rate": record.get("win_rate"),
            "games": record.get("games", 0),
            "low_sample": record.get("low_sample", True),
            "me": me,
        }

    def rank(rows: list[dict], team: bool) -> list[dict]:
        nonlocal champion_id
        result = []
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            key = str(row.get("championId") or row.get("championPickIntent") or 0)
            champion = advisor.champions.get(key)
            if not champion:
                continue
            me = team and local is not None and local == row.get("cellId")
            if me:
                if first_picks is not None:
                    continue
                champion_id = key
            result.append(entry(key, me))
        return sorted(result, key=lambda r: (r["win_rate"] or 0, r["games"]), reverse=True)

    team = rank(session.get("myTeam") or [], True)
    bench = rank(bench_rows(session), False)
    opening = None
    if first_picks is not None:
        # Preserve client order. Highlight reliable leaders without moving their cards.
        opening = [entry(str(cid)) for cid in first_picks]
        rates = [
            r["win_rate"]
            for r in opening
            if not r["low_sample"] and r["games"] and r["win_rate"] is not None
        ]
        for row in opening:
            row["best"] = bool(
                rates and not row["low_sample"] and row["games"] and row["win_rate"] == max(rates)
            )
            row["augments"] = [c["name"] for c in advisor.top(row["id"], tier, limit=2)]
    candidate = next((r for r in bench if not r["low_sample"] and r["games"]), None)
    comparison = None
    if candidate and opening is None:
        me = next((row for row in team if row["me"] and not row["low_sample"]), None)
        delta = candidate["win_rate"] - me["win_rate"] if me else None
        best = me if delta is not None and delta <= 0 else candidate
        comparison = {
            "best": best,
            "other": candidate if best is me else me,
            "difference": abs(delta) if delta is not None else None,
            "cards": advisor.top(best["id"], tier, limit=3),
        }
    return {
        "team": team,
        "bench": bench,
        "opening": opening,
        "champion_id": champion_id,
        "comparison": comparison,
    }

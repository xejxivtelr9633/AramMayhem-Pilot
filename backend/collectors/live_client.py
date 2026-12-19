"""Only the documented allgamedata resource on numeric loopback."""

import httpx
from pydantic import BaseModel, ConfigDict, Field

URL = "https://127.0.0.1:2999/liveclientdata/allgamedata"


class _Sample(BaseModel):
    # Only project the fields used by the planner. A loading screen can yield
    # partial data and must not poison the last good dashboard snapshot.
    model_config = ConfigDict(allow_inf_nan=False, extra="ignore")


class _Identity(_Sample):
    riotId: str | None = None
    riotIdGameName: str | None = None
    summonerName: str | None = None


class _Active(_Identity):
    currentGold: float = 0
    level: int | None = None


class _Scores(_Sample):
    kills: int = 0
    deaths: int = 0
    assists: int = 0


class _Item(_Sample):
    itemID: int
    price: float = 0
    slot: int | None = None


class _Player(_Identity):
    team: str
    rawChampionName: str | None = None
    championId: int | None = None
    championName: str | None = None
    isDead: bool | None = None
    level: int = 1
    scores: _Scores = Field(default_factory=_Scores)
    items: list[_Item] = Field(default_factory=list)


class _Clock(_Sample):
    gameTime: float = 0
    gameMode: str | None = None


class _Game(_Sample):
    activePlayer: _Active
    allPlayers: list[_Player] = Field(min_length=1)
    gameData: _Clock = Field(default_factory=_Clock)


class LiveClient:
    def __init__(self, timeout: float = 1.0, transport=None):
        self.http = httpx.AsyncClient(
            verify=False,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    async def poll(self) -> dict | None:
        try:
            response = await self.http.get(URL)
            response.raise_for_status()
            return _Game.model_validate_json(response.content).model_dump(exclude_none=True)
        except (httpx.HTTPError, ValueError, OSError):
            pass
        return None

    async def close(self):
        await self.http.aclose()

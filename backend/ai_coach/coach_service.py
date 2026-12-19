"""A single in-flight request and a fail-closed, line-buffered streaming guard."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

from backend.ai_coach.llm_client import CoachUnavailable, LLMClient
from backend.ai_coach.prompt_builder import Prompt, build_prompt
from backend.ai_coach.trigger_guard import Scene, TriggerGuard

# Gear is only accepted as a single exact catalog name on a dedicated line.
GEAR_LANGUAGE = re.compile(
    r"装备|购买|买|合成|回购|出装|出一|先出|优先出|换成|升级|穿戴|入手|卖掉|推荐出|"
    r"下一件|第一件|大件|小件|神装|鞋子|【|】|《|》|[<>|]|https?://|[A-Za-z]{3,}",
    re.IGNORECASE,
)


class OutputGuard:
    def __init__(self, prompt: Prompt, items: dict):
        self.prompt = prompt
        self.known = {r["name"] for r in items.values() if len(r["name"]) >= 2}
        purchasable = {r["name"] for r in items.values() if r["available"] and r["in_store"]}
        self.allowed = purchasable.intersection(prompt.valid_items)
        self.item = None
        self.augment = None
        self.tactics = []
        self.rejected = False
        self.seen_item = False

    def process(self, line: str) -> bool:
        kind, sep, raw = line.strip().partition("|")
        value = raw.strip()
        if not sep or not value:
            return False
        if kind == "装备":
            if self.seen_item:
                return False
            self.seen_item = True
            if value in self.allowed:
                self.item = value
            elif value != "无" or self.prompt.next_item is not None:
                self.rejected = True
                self.item = self.prompt.next_item
            return True
        if kind == "符文" and value in self.prompt.candidates and not self.augment:
            self.augment = value
            return True
        if (
            kind == "战术"
            and self.seen_item
            and len(self.tactics) < 3
            and len(value) <= 110
            and re.search(r"[\u4e00-\u9fff]", value)
            and not GEAR_LANGUAGE.search(value)
            and not any(name in value for name in self.known)
            and value not in self.tactics
        ):
            self.tactics.append(value)
            return True
        return False

    def snapshot(self, status: str) -> dict:
        fallback = self.rejected or not self.seen_item or status == "fallback"
        return {
            "status": status,
            "item": self.prompt.next_item if fallback else self.item,
            "augment": self.augment,
            "advice": self.tactics.copy(),
            "fallback": fallback,
            "consensus": bool(not fallback and self.item and self.item == self.prompt.next_item),
        }


class CoachService:
    def __init__(self, engine, client: LLMClient, publish: Callable):
        self.engine = engine
        self.client = client
        self.publish = publish
        self.guard = TriggerGuard()
        self.task: asyncio.Task | None = None
        self.generation = 0

    def reset(self):
        self.generation += 1
        if self.task and not self.task.done():
            self.task.cancel()
        self.guard = TriggerGuard()

    async def close(self):
        self.reset()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)

    def poll(self, live: dict, selected, plan: dict, tier: str):
        scene = self.guard.poll(live, selected, plan, self.engine)
        if scene:
            self.submit(scene, live, selected, plan, tier)

    def submit(self, scene: Scene, live: dict, selected, plan: dict, tier: str, candidates=()):
        if self.task and not self.task.done():
            self.task.cancel()
        self.generation += 1
        self.task = asyncio.create_task(
            self._run(self.generation, scene, live, list(selected), plan, tier, tuple(candidates))
        )

    async def _run(self, generation, scene, live, selected, plan, tier, candidates):
        def send(data):
            if self.generation == generation:
                self.publish({**data, "scene": scene})

        send(
            {
                "status": "streaming",
                "item": None,
                "augment": None,
                "advice": [],
                "fallback": False,
                "consensus": False,
            }
        )
        try:
            prompt = build_prompt(scene, live, selected, plan, self.engine, candidates, tier)
            guard = OutputGuard(prompt, self.engine.items)
            buffer = ""
            async for token in self.client.stream(prompt.text):
                buffer += token
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    if guard.process(line):
                        send(guard.snapshot("streaming"))
            if buffer:
                guard.process(buffer)
            if not guard.seen_item:
                raise ValueError("输出格式无效")
            send(guard.snapshot("done"))
        except (
            CoachUnavailable,
            OSError,
            ValueError,
            RuntimeError,
            KeyError,
            TypeError,
            IndexError,
        ):
            # Do not expose exception text, partial lines, provider output or credentials.
            send(
                {
                    "status": "fallback",
                    "item": (plan.get("next_item") or {}).get("name"),
                    "augment": None,
                    "advice": [],
                    "fallback": True,
                    "consensus": False,
                }
            )

"""Compress only game data. Never include account names, images, paths or tokens."""

from __future__ import annotations

from dataclasses import dataclass

from backend import MAX_PICKS
from backend.ai_coach.trigger_guard import Scene
from backend.engine.threats import item_ids, player_and_teams

# Reserve room for the model, message wrapper and escaped line breaks.
LIMIT = 1040
GOALS = {
    Scene.GAME_START: "开局：建议站位、技能使用和第一波团战。",
    Scene.SHOP_UPDATE: "阵亡回购：考虑现有金币、敌方发育与下次团战。",
    Scene.AUGMENT_TIEBREAK: "符文抉择：仅在候选中选一个，结合已选符文与阵容。",
}
INSTRUCTIONS = (
    "海克斯大乱斗，仅用简体中文纯文本，每行一条。首行“装备|白名单中的一个完整装备名”"
    "（满装填无）。仅有候选时再写“符文|候选符文全名”。最后写一至三行“战术|一句具体建议”，"
    "战术行只谈走位、技能、目标，不谈装备与购买。不用标题或标记。"
)


@dataclass(frozen=True)
class Prompt:
    text: str
    valid_items: tuple[str, ...]
    next_item: str | None
    candidates: tuple[str, ...]


def valid_items(engine, plan: dict, me: dict, tier: str) -> tuple[str, ...]:
    if not plan["next_item"]:
        return ()
    owned = set(engine.completed(me))
    allowed = engine.compatible(
        plan["champion"]["id"], tier, plan.get("style", {}).get("id", "auto")
    )
    choices = [row["id"] for row in plan["slots"]]
    for pool in engine.rules["counter_pools"].values():
        choices.extend(pool.get(plan["role"], ()))
    choices.extend(engine.rules["role_items"][plan["role"]])
    names = []
    for key in dict.fromkeys(choices):
        if (
            key in owned
            or key not in allowed
            or not engine.items[key]["available"]
            or engine.conflicts.get(key, set()) & owned
            or (key in engine.boots and engine.boots & owned)
        ):
            continue
        names.append(engine.items[key]["name"])
        if len(names) >= 12:
            break
    return tuple(names)


def build_prompt(
    scene: Scene, live: dict, selected, plan: dict, engine, candidates=(), tier: str = "high"
) -> Prompt:
    me, allies, enemies = player_and_teams(live)
    db = engine.db
    valid = valid_items(engine, plan, me, tier)
    next_item = plan["next_item"]["name"] if plan["next_item"] else None
    cards = db["augments"]
    locks = [cards[str(k)] for k in selected if str(k) in cards][:MAX_PICKS]
    choices = [cards[str(k)] for k in candidates if str(k) in cards][:4]
    seconds = int(live.get("gameData", {}).get("gameTime", 0))
    threat = plan["threat"]
    own_fed = engine.threats.evaluate([me, *allies])["enemies"]
    gold = int(live["activePlayer"].get("currentGold", 0))

    def player(p: dict, fed: bool, compact: bool) -> str:
        hero = engine.champions.get(p) or {}
        kda = "/".join(str(p.get("scores", {}).get(k, 0)) for k in ("kills", "deaths", "assists"))
        inventory = [engine.items[k] for k in item_ids(p) if k in engine.items][:6]
        items = ",".join((r["id"] if compact else r["name"][:14]) for r in inventory)
        return f"{hero.get('name', '未知')}{'↑' if fed else ''}{p.get('level', 1)}级{kda}[{items or '无'}]"

    ratio = round(threat["ratio_ad"] * 100)
    scores = threat["scores"]
    summary = (
        f"物理{ratio}%魔法{100 - ratio}%，暴击{scores['crit']}回复{scores['heal']}"
        f"护盾{scores['shield']}坦度{scores['tank']}。{plan['style']['name']}本地顺序："
        + "、".join(s["name"] for s in plan["slots"] if not s["owned"])
    )
    header = [
        INSTRUCTIONS,
        f"版本{db['patch']} {seconds // 60}:{seconds % 60:02} {GOALS[scene]} ↑为发育领先。",
    ]
    footer = [summary, "有效装备白名单：" + ("、".join(valid) or "无")]

    for compact in (False, True):
        lines = [
            *header,
            f"我方玩家：{player(me, own_fed[0]['fed'], False)}，金币{gold}",
            "友军："
            + "；".join(
                player(p, f["fed"], compact) for p, f in zip(allies, own_fed[1:], strict=True)
            ),
            "敌军："
            + "；".join(
                player(p, f["fed"], compact)
                for p, f in zip(enemies, threat["enemies"], strict=True)
            ),
        ]
        if compact:
            lines.append("队友和敌方方括号内为装备编号。")

        def compose(length: int, context=lines) -> str:
            def names(rows):
                return (
                    "；".join(
                        row["name"]
                        + "（"
                        + row["description"][:length]
                        + ("…" if len(row["description"]) > length else "")
                        + "）"
                        for row in rows
                    )
                    or "无"
                )

            detail = ["已锁定：" + names(locks)]
            if choices:
                detail.append("候选：" + names(choices))
            return "\n".join([*context, *detail, *footer])

        text = compose(120)
        if len(text) > LIMIT and not compact:
            continue
        if len(text) > LIMIT:
            for limit in range(95, 0, -4):
                text = compose(limit)
                if len(text) <= LIMIT:
                    break
        if len(text) <= LIMIT:
            return Prompt(text, valid, next_item, tuple(row["name"] for row in choices))
    raise ValueError("对局信息过长")

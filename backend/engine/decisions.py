"""Reference implementation of the local recommendation contract.

The only inputs here are normalized data. Network, mutable game state, champion
lookup, stat indexes and display formatting belong to the callers. Keep this
module dependency-free for offline replay and for machines without the extension.
"""

from __future__ import annotations


def _weight(level, kills, deaths, assists, average):
    points = 100 + 8 * (kills - deaths) + 3 * assists + 5 * (level - average)
    return min(180, max(60, points)) / 100


def assess(enemies: list[dict]) -> dict:
    """Inventory entries pair their observed price with preclassified tags."""
    if not isinstance(enemies, list) or not all(
        isinstance(row, dict) and "kda" in row for row in enemies
    ):
        raise ValueError("敌方数据格式无效")
    avg = sum(p["level"] for p in enemies) / max(1, len(enemies))
    ad, ap = 0.0, 0.0
    exposure = {key: [] for key in ("crit", "heal", "shield", "tank")}
    details = []
    for other in enemies:
        prior = other["prior"]
        weight = _weight(other["level"], *other["kda"], avg)
        innate = 600 + other["level"] * 110
        physical = innate * prior
        spent = 0
        counts = dict.fromkeys(exposure, 0)
        for price, tags in other["items"]:
            spent += price
            pure_ad, pure_ap = "ad" in tags, "ap" in tags
            share = (0.86 * int(pure_ad) + 0.14 * prior) if pure_ad != pure_ap else prior
            physical += price * share
            for key in counts:
                if key in tags:
                    counts[key] += 1
        power = (innate + spent) * weight
        ad += physical * weight
        ap += power - physical * weight
        strengths = {
            "crit": min(1, 0.77 * counts["crit"]),
            "heal": min(1, int(other["heal"]) + 0.48 * counts["heal"]),
            "shield": min(1, int(other["shield"]) + 0.5 * counts["shield"]),
            "tank": min(1, int(other["tank"]) + 0.46 * counts["tank"]),
        }
        for key, value in strengths.items():
            exposure[key].append((power, value))
        details.append(
            {
                "id": other["id"],
                "name": other["name"],
                "kda": other["kda"],
                "fed_weight": round(weight, 4),
                "fed": weight >= 1.35,
                "level": other["level"],
                "inventory_gold": spent,
                "power": round(power, 2),
            }
        )
    total = ad + ap
    scores = {}
    for key, pairs in exposure.items():
        raw = sum((18 + 90 * power / total) * value for power, value in pairs) if total else 0
        scores[key] = min(100, round(raw))
    alerts = sorted((r for r in details if r["fed"]), key=lambda x: -x["power"])
    return {
        "threat_ad": round(ad, 2),
        "threat_ap": round(ap, 2),
        "ratio_ad": round(ad / total, 5) if total else 0.5,
        "scores": scores,
        "fed_alerts": alerts,
        "enemies": details,
    }


def choose(routes: list[dict], owned: list[str], selected: list[str], locked: str) -> list[str]:
    """Return [style, evidence kind, evidence ID]. Ties preserve the hero prior."""
    if not isinstance(routes, list) or not all(
        isinstance(row, dict) and "anchors" in row for row in routes
    ):
        raise ValueError("流派数据格式无效")
    hits = []
    for route in routes:
        if route["id"] == locked:
            return [locked, "manual", ""]
        gear = [key for key in owned if key in route["anchors"]]
        cards = [key for key in selected if key in route["signals"]]
        points = 4 * len(gear) + 3 * len(cards)
        if points:
            hits.append((points, route["id"], "gear" if gear else "card", (gear or cards)[0]))
    hits.sort(reverse=True)
    if hits and (len(hits) == 1 or hits[0][0] > hits[1][0]):
        return list(hits[0][1:])
    return ["auto", "tie" if hits else "base", ""]


def plan(
    rules: dict,
    route: dict,
    owned: list[str],
    selected: list[str],
    counters: list[str],
) -> dict:
    """Resolve six equipment slots. Preserve inventory even off the chosen route."""
    if (
        not isinstance(rules, dict)
        or "bias" not in rules
        or not isinstance(route, dict)
        or "core" not in route
    ):
        raise ValueError("出装数据格式无效")
    allowed = set(route["allowed"])
    core = route["core"]
    path = route["style"]
    planned = {}

    def add(key, kind, source="", tag=""):
        if key in planned or len(planned) >= 6:
            return False
        if key not in owned:
            if key not in allowed or len(set(planned).union(owned)) >= 6:
                return False
            if set(rules["conflicts"].get(key, ())).intersection([*planned, *owned]):
                return False
        planned[key] = [key, kind, source, tag]
        return True

    if any(aid in selected for aid in rules["destiny"]):
        first_owned = next((key for key in owned if key not in rules["boots"]), None)
        if first_owned:
            add(first_owned, "destiny", "owned")
        else:
            for key in route["destiny"]:
                if path and key not in core[:3]:
                    continue
                if add(key, "destiny", "sample"):
                    break
            if path and not planned:
                add(core[0], "destiny", "style")

    for aid in selected:
        for key in rules["requirements"].get(aid, []):
            if len(planned) < 2 and (not path or key in core):
                add(key, "override", aid)
    active = set().union(*(rules["cards"].get(aid, ()) for aid in selected))
    tags = [tag for tag, _ in rules["bias"] if tag in active]
    bias = [
        (key, tag)
        for tag, keys in rules["bias"]
        if tag in active
        for key in keys
        if key in allowed and (not path or key in core)
    ]
    for key, tag in bias:
        if (
            len(planned) < 2
            and tag in rules["strong"]
            and (not path or (tag == path and key in core[:3]))
            and add(key, "override", "", tag)
        ):
            break
    if path:
        for key in owned:
            if len(planned) < 2 and (
                key in core[:2] or (key in route["anchors"] and key in core[:3])
            ):
                add(key, "core", "owned")
    for key in core + route["role_items"]:
        if len(planned) >= 2:
            break
        add(key, "core", "baseline" if key in core else "role")
    for key in owned:
        add(key, "owned")

    for kind in counters:
        candidates = route["counters"][kind]
        if any(key in planned for key in candidates):
            continue
        for key in candidates:
            if add(key, "counter", kind):
                break
    if not set(rules["boots"]).intersection(planned):
        add(route["boots"], "boots")
    for key, tag in bias:
        if key in planned:
            continue
        source = next(aid for aid in selected if tag in rules["cards"].get(aid, ()))
        if add(key, "synergy", source, tag):
            break
    for key in core:
        add(key, "baseline")
    for kind, keys in (("sample", route["popular"]), ("role", route["role_items"])):
        for key in keys:
            if len(planned) == 6:
                break
            add(key, "flex", kind)
    return {"tags": tags, "slots": list(planned.values())}


def _bonuses(pressures):
    result = {}
    for label, level, effects in pressures:
        for tag, weight in effects.items():
            points = max(1, round(weight * (50 + level) / 150))
            previous, reason = result.get(tag, (0, ""))
            if points == previous:
                result[tag] = (points, reason + "、" + label)
            elif points > previous:
                result[tag] = (points, label)
    return result


def rank(catalog: dict, stats: list[dict], state: dict) -> dict:
    """Score all visible cards together and return ordered indexes for the same board."""
    if (
        not isinstance(catalog, dict)
        or "cards" not in catalog
        or not isinstance(stats, list)
        or not isinstance(state, dict)
        or "role" not in state
    ):
        raise ValueError("强化数据格式无效")
    cards = catalog["cards"]
    gear = state["gear"]
    selected = state["selected"]
    allowed = set(state["allowed"])
    active = [key for key in selected if key in cards]
    first = next((row["id"] for row in gear if row["full"]), None)
    first_matches = first and first in state["destiny"]
    enemy = _bonuses(state["pressure"])
    manual = state["locked"]
    style = state["style"]
    purchases = {row["id"]: row["name"] for row in gear}
    by_tag = {}
    for row in gear:
        for tag in row["tags"]:
            by_tag.setdefault(tag, []).append((row["full"], row["id"]))
    item_support = {}
    for tag, hits in by_tag.items():
        weight = 5 if tag in {"power", "attack", "tank_hp", "ability_haste", "speed"} else 8
        amount = min(12, sum(weight if full else 2 for full, _ in hits))
        _, key = max(hits)
        item_support[tag] = (amount, key, tag, len(hits))

    rows = []
    order = []
    for index, sample in enumerate(stats):
        aid = sample["id"]
        card = cards[aid]
        tags = set(card["tags"])
        games = sample["games"]
        diff = (
            (sample["wins"] - games * sample["baseline"]) / (games + sample["prior_games"])
            if games
            else 0
        )
        base = 50 + round(min(28, max(-28, 330 * diff)))
        if style:
            base = 50 + round((base - 50) * (0.55 if manual else 0.8))
        parts = []
        if games and sample["low_sample"]:
            parts.append((-4, "小样本"))
        required = card["required"]
        supported = next((key for key in required if key in purchases), None)
        gear_fit = max((item_support[t] for t in tags if t in item_support), default=None)
        if aid == "3081" and first_matches:
            parts.append((6, "首件样本·" + purchases[first]))
        elif aid == "1004" and "ult" in item_support:
            parts.append((-12, "禁用大招影响已购装备"))
        elif aid == "1319" and "6664" in purchases:
            parts.append((14, "已购" + purchases["6664"]))
        elif supported:
            parts.append((14, "已购" + purchases[supported]))
        elif required and not allowed.intersection(required):
            parts.append((-18, "所需装备不合路线"))
        elif gear_fit:
            amount, key, tag, count = gear_fit
            source = purchases[key] if count == 1 else f"{count}件装备"
            parts.append((amount, "已购" + source + "·" + catalog["names"][tag]))

        linked = max(
            (
                (11 if key in card["pairs"] else 7, key)
                for key in active
                if key != aid and (key in card["pairs"] or tags.intersection(cards[key]["tags"]))
            ),
            default=None,
        )
        conflict = next((key for key in active if key in card["conflicts"]), None)
        if conflict:
            parts.append((-22, "冲突·" + cards[conflict]["name"]))
        elif linked:
            parts.append((linked[0], "联动·" + cards[linked[1]]["name"]))

        defensive = {"3264": "mr", "3265": "armor"}.get(aid)
        matchup = (
            enemy.get(defensive)
            if defensive
            else max((enemy[tag] for tag in tags if tag in enemy), default=None)
        )
        if matchup:
            parts.append(matchup)
        if style:
            if aid in {"1361", "1319"} and not {"3068", "6664"}.intersection(allowed):
                if not required:
                    parts.append((-18, "本流派不出献祭装"))
            elif aid == "1134" and state["role"] != "fighter":
                parts.append((-9, "需放弃远程优势"))
            elif tags.intersection(state["style_tags"][:2]):
                parts.append((15 if manual else 6, style))
            elif tags.intersection(state["style_tags"][2:]):
                parts.append((8 if manual else 3, style))
        elif tags.intersection(state["role_fit"]):
            parts.append((3, "契合英雄定位"))

        score = max(0, min(100, base + sum(n for n, _ in parts)))
        summary = "英雄样本" if games else "无样本起分"
        detail = [f"{summary} {base}", *(f"{why} {n:+d}" for n, why in parts)]
        reason = " · ".join(
            f"{why} {n:+d}" for n, why in sorted(parts, key=lambda p: -abs(p[0]))[:2]
        ) or (f"英雄样本基准 {base} 分" if games else "暂无该英雄样本")
        rows.append([score, reason, detail])
        if games and aid not in selected:
            order.append(index)
    order.sort(
        key=lambda i: (-rows[i][0], stats[i]["low_sample"], -stats[i]["games"], stats[i]["id"])
    )
    return {"rows": rows, "order": order}

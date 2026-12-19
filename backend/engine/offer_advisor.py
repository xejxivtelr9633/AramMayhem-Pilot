"""Scores for a visible offer. Scores are not observed win probabilities."""

from __future__ import annotations

from backend.engine.build_engine import BIAS_NAMES

ROLE_FIT = {
    "marksman": {"crit", "on_hit"},
    "fighter": {"on_hit", "tank_hp", "ability_haste"},
    "mage": {"ability_haste", "ap_burst"},
    "assassin_ad": {"ability_haste"},
    "tank": {"tank_hp", "ability_haste"},
    "enchanter": {"ability_haste", "heal_shield"},
}


def assess_offers(engine, groups, selected, build, tier):
    """Retain the physical left-to-right order and every colliding candidate."""
    if not groups or not build or not build.get("champion"):
        return []
    db, rules = engine.db, engine.rules
    cid, role = build["champion"]["id"], build["role"]
    bias = rules["synergy_tags"]
    locked = set(selected)
    active_tags = {tag for tag, ids in bias.items() if locked.intersection(ids)}
    equipment = {r["id"] for r in build["slots"] if r["owned"] or r["locked"]}

    def grade(aid):
        current = db["tiers"][tier]
        chosen = tier
        stat = current["hero_augments"][cid].get(aid)
        if not stat or not stat["games"]:
            current = db["tiers"]["all"]
            stat, chosen = current["hero_augments"][cid].get(aid), "all"
        games = (stat or {}).get("games", 0)
        rate = stat["win_rate"] if games else None
        base = current["heroes"][cid]["win_rate"]
        # A 300-game hero prior suppresses spurious spikes. Cap the empirical part
        # to leave room for visible build and already chosen augment interactions.
        diff = (stat["wins"] - games * base) / (games + 300) if games else 0.0
        score = 50 + min(35, max(-35, 350 * diff))
        reasons = []
        tags = [k for k, ids in bias.items() if aid in ids and k in BIAS_NAMES]
        shared = next((k for k in tags if k in active_tags), None)
        if shared:
            score += 8
            reasons.append(f"已选{BIAS_NAMES[shared]}联动")
        if any(t in ROLE_FIT.get(role, ()) for t in tags):
            score += 4
            reasons.append(f"契合{build['role_name']}路线")
        if equipment.intersection(rules["augment_core"].get(aid, [])):
            score += 3
            reasons.append("已有核心装备支持")
        if games:
            delta = (rate - base) * 100
            if abs(delta) < 0.05:
                reasons.append("持有胜率接近英雄基准")
            else:
                reasons.append(f"较英雄基准{'高' if delta > 0 else '低'} {abs(delta):.1f} 个百分点")
        else:
            reasons.append("暂无该英雄样本，仅看联动")
        return {
            "id": aid,
            "value": max(0, min(100, round(score))),
            "reason": " · ".join(reasons[:2]),
            "games": games,
            "win_rate": rate,
            "low_sample": bool(not games or stat["low_sample"]),
            "tier": chosen,
            "selected": aid in locked,
            "best": False,
        }

    cards = [[grade(aid) for aid in group if aid in db["augments"]] for group in groups]
    # An arbitrary interpretation of a shared icon must never become "best".
    unique = [g[0] for g in cards if len(g) == 1 and not g[0]["selected"] and g[0]["games"]]
    if len(unique) >= 2:
        highest = max(r["value"] for r in unique)
        for row in unique:
            row["best"] = row["value"] == highest
    return cards

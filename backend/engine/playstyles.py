"""Champion-scoped playstyles. No install-time profile migration is needed."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Style:
    name: str
    role: str
    tags: tuple[str, ...]
    anchors: frozenset[str]
    gear: tuple[str, ...]
    boots: str


def style(name, role, tags, anchors, gear, boots=""):
    return Style(
        name, role, tuple(tags.split()), frozenset(anchors.split()), tuple(gear.split()), boots
    )


# First tags are defining mechanics, followed by complementary effects.
# Anchors are evidence of a build, not a mandatory shopping list.
STYLES = {
    "crit": style(
        "暴击流",
        "marksman",
        "crit attack speed range",
        "3031 3032 3508 3046 3094",
        "3032 3031 3085 3036 3072 6676 3046 3094 3508 6675 3095 2512 6673",
    ),
    "on_hit": style(
        "特效流",
        "marksman",
        "on_hit speed range sustain",
        "3153 3124 3302 6672 3091",
        "3153 3124 3302 6672 3085 3091 3087 3046 3072",
    ),
    "lethality": style(
        "穿甲流",
        "assassin_ad",
        "pierce finisher attack spell ult",
        "126697 6696 6699 3142 6698 3814 6694",
        "126697 6696 6694 6676 6699 3142 3814 3004 2517 6698 6333 6692",
    ),
    "roam": style(
        "游走收割流",
        "assassin_ad",
        "mobility ult finisher dash pierce",
        "3179 4004",
        "3179 3142 6696 3814 6695 6699 6694 6333",
        "3009",
    ),
    "caster": style(
        "技能射手流",
        "marksman",
        "spellblade spell ability_haste attack ult",
        "3078 3004 6675",
        "3078 3004 2517 6694 3508 6675 3072 3031 3153 3814 6333",
        "3158",
    ),
    "ap_burst": style(
        "法强爆发流",
        "mage",
        "ap_burst power spell ult",
        "6655 4645 4646 3089 3100",
        "6655 4645 3089 3135 3157 4646 3118 3100 3152 4628 2523 123430 2510",
    ),
    "burn": style(
        "持续灼烧流",
        "mage",
        "burn spell ability_haste item shred",
        "2503 6653 3116",
        "2503 6653 3116 3089 3135 3118 4645 3157 4629 4633 3003 6657",
    ),
    "ap_hit": style(
        "法强特效流",
        "mage",
        "on_hit power speed spellblade",
        "3115 2510 3146",
        "3115 2510 3089 4645 3135 3157 3146 4633 3100 123430 3152",
    ),
    "battle_mage": style(
        "法坦流",
        "mage",
        "power tank_hp sustain resist burn",
        "4633 6657 4629",
        "4633 3116 6653 3157 3089 4629 6657 3003 3065 2502 2510 3146",
    ),
    "haste": style(
        "技能急速流",
        "mage",
        "ability_haste spell ult power mana",
        "4629 3003 3118",
        "6655 4629 3089 3137 3157 3003 3118 2503 4628 2523 6657",
        "3158",
    ),
    "fighter": style(
        "战士续航流",
        "fighter",
        "sustain attack tank_hp ability_haste",
        "6610 6333 2517 3074 3053 6631 6692",
        "6610 6333 2517 3053 3071 6692 3161 3078 3074 3065 6631 3073 3748",
    ),
    "duelist": style(
        "近战特效流",
        "fighter",
        "on_hit speed sustain spellblade",
        "3153 3124 3302 6672 3091",
        "3153 3124 6333 3091 2517 3078 6672 3302 3748 6610 3053 3074",
    ),
    "blade": style(
        "暴击剑士流",
        "fighter",
        "crit speed attack sustain",
        "3031 3032 3046 123430 3508 2512",
        "3032 3031 6333 3072 6676 3046 3508 2512 2517 3036 6673 6631",
        "3006",
    ),
    "heartsteel": style(
        "心之钢流",
        "tank",
        "tank_hp sustain resist shield",
        "3084 3083 2501",
        "3084 2502 3083 3065 6665 2501 3068 6664 3119 3075 3039 3742",
    ),
    "resist": style(
        "双抗坦克流",
        "tank",
        "resist armor mr control shield",
        "6665 3068 6664 6662",
        "2502 6665 3065 3068 6664 3143 4401 3075 6662 3119 3083 3742",
    ),
    "peel": style(
        "前排保护流",
        "tank",
        "control shield resist heal_shield",
        "3190 3109 3050",
        "3190 3109 3050 3119 6665 2502 3065 3143 3075 8020 3110",
        "3158",
    ),
    "support": style(
        "治疗护盾流",
        "enchanter",
        "heal_shield shield ability_haste sustain",
        "6617 2526 6621 6616 3504 124011",
        "6617 2526 6616 6621 3504 3107 3222 3190 6620 124011 2065",
    ),
    "utility": style(
        "辅助增益流",
        "enchanter",
        "ability_haste heal_shield mobility control",
        "2065 4005 6620 3107",
        "2065 3107 6620 3504 6616 3222 3190 4005 2526 6617 3116",
    ),
}

DEFAULTS = {
    "marksman": "crit on_hit",
    "mage": "ap_burst burn haste",
    "assassin_ad": "lethality fighter",
    "fighter": "fighter lethality",
    "tank": "heartsteel resist peel",
    "enchanter": "support utility",
}

# The base role comes from the champion roster, before a patch-specific default
# route (e.g. AP Ashe). Cross-role options are explicit per champion.
CHAMPIONS = {
    "crit lethality": "Caitlyn Corki Draven Graves Jhin Quinn Samira Nilah",
    "crit caster lethality": "Smolder Lucian Sivir Xayah",
    "crit on_hit lethality": "Jinx Akshan Aphelios",
    "caster lethality ap_burst crit": "Ezreal",
    "crit lethality burn ap_burst": "MissFortune",
    "crit on_hit caster burn lethality": "Ashe",
    "lethality on_hit ap_burst ap_hit crit": "Varus",
    "on_hit ap_burst ap_hit crit": "Kaisa KogMaw",
    "on_hit crit ap_hit": "Twitch",
    "blade duelist fighter": "Yasuo Yone MasterYi Viego Tryndamere Belveth",
    "blade lethality fighter": "Gangplank",
    "blade fighter heartsteel": "Garen",
    "duelist fighter": "Irelia Fiora Trundle Olaf",
    "duelist fighter ap_hit": "Jax XinZhao",
    "duelist ap_burst ap_hit": "Katarina",
    "fighter duelist battle_mage ap_hit heartsteel": "Volibear Warwick",
    "fighter duelist battle_mage burn heartsteel": "Udyr",
    "fighter heartsteel resist": "Darius Gnar Illaoi Kled Nasus RekSai Sett Urgot Yorick",
    "fighter lethality heartsteel": "Vi JarvanIV Hecarim MonkeyKing",
    "fighter lethality blade": "Briar Rengar",
    "lethality caster fighter": "Jayce",
    "lethality fighter duelist": "Nocturne",
    "lethality fighter resist": "Kayn",
    "lethality roam": "Pyke",
    "ap_burst ap_hit battle_mage": "Akali Ekko Elise Fizz Kennen Sylas",
    "ap_burst ap_hit": "Evelynn Locke",
    "ap_burst ap_hit haste": "Azir Neeko",
    "ap_burst haste support": "Lux Orianna Zilean",
    "ap_burst burn support": "Seraphine Morgana",
    "ap_burst ap_hit support": "Bard",
    "ap_burst burn lethality": "Shaco",
    "ap_burst ap_hit on_hit": "TwistedFate Kayle",
    "burn ap_hit ap_burst": "Teemo",
    "ap_burst battle_mage haste": "Gragas Kassadin Ryze Vladimir",
    "burn battle_mage haste": "Anivia AurelionSol Cassiopeia Lillia",
    "burn battle_mage heartsteel": "Singed Mordekaiser Swain",
    "battle_mage ap_hit burn": "Gwen Rumble",
    "ap_burst ap_hit fighter burn": "Shyvana",
    "ap_burst ap_hit heartsteel": "Diana",
    "ap_burst haste": "Leblanc Zoe Nidalee",
    "support utility ap_burst": "Karma Sona Nami Ivern Lulu Janna Yuumi",
    "support crit lethality on_hit": "Senna",
    "heartsteel resist ap_burst": "Chogath Malphite Galio Nunu Blitzcrank Zac",
    "heartsteel resist burn": "Amumu Maokai Skarner",
    "heartsteel resist fighter": "Sion Shen Poppy DrMundo TahmKench KSante",
    "heartsteel resist peel ap_burst": "Alistar Rakan Nautilus",
}

BY_HERO = {hero: tuple(keys.split()) for keys, names in CHAMPIONS.items() for hero in names.split()}

# Keep route-defining purchases even when this playstyle isn't one of the
# champion's three most frequent builds in a particular patch.
PREFER = {
    ("lethality", "Varus Jayce Ezreal"): "126697 3004 6694",
    ("lethality", "Jinx MissFortune Ashe"): "126697 6696 6676",
    ("lethality", "Jhin Caitlyn Graves Draven Senna"): "6676 126697 6694",
    ("lethality", "Pyke"): "126697 6699 6696 3814 3142 6695",
    ("crit", "Jhin Caitlyn Graves Draven MissFortune Samira Nilah Aphelios"): "6676 3031 3036",
    ("crit", "Smolder Lucian Sivir Xayah"): "3508 3031 3036",
    ("on_hit", "Kaisa Kalista"): "6672 3124 3302",
    ("on_hit", "Jinx Varus Ashe KogMaw Twitch"): "3153 3124 3085",
    ("blade", "Gangplank"): "3508 6676 3031",
    ("blade", "Garen"): "6631 3046 3031",
    ("blade", "MasterYi Viego Rengar Briar"): "6676 3031 3036",
    ("duelist", "Katarina"): "6672 3153 3302",
    ("duelist", "Warwick Jax Trundle Irelia XinZhao"): "3153 3078 6333",
    ("fighter", "Camille Nasus Fiora Jax Trundle"): "3078 6333 2517",
    ("fighter", "Darius Garen Olaf Sett"): "6631 3053 6333",
    ("fighter", "Aatrox Riven Ambessa Kayn"): "6692 2517 6333",
    ("ap_burst", "Malphite Diana FiddleSticks Annie"): "3118 4645 3089 3157 3135",
    ("ap_burst", "Kennen"): "4646 4645 3089",
    ("ap_burst", "Akali Ekko Fizz Shyvana Evelynn Elise Katarina"): "3100 4645 3089",
    ("ap_burst", "Nunu Zac"): "4646 4645 3089",
    ("ap_burst", "KogMaw"): "6655 4645 3089",
    ("ap_burst", "Vladimir"): "3152 4645 3089",
    ("ap_hit", "Katarina Akali Jax"): "3115 3146 3089",
    ("ap_hit", "KogMaw Gwen"): "3115 2510 3089",
    ("haste", "Ryze Anivia Kassadin Cassiopeia"): "3003 4629 3089",
    ("burn", "Teemo Ashe"): "3118 6653 3089",
    ("burn", "Rumble Singed Mordekaiser Shyvana Udyr"): "6653 3116 4633",
    ("battle_mage", "Ryze Anivia Kassadin Cassiopeia"): "6657 3003 3089",
    ("battle_mage", "Vladimir Swain"): "4629 4633 3089",
    ("battle_mage", "Gwen Volibear Warwick"): "2510 4633 3065",
    ("heartsteel", "Sett Urgot Darius Illaoi Yorick Garen Kled"): "3084 2501 3083",
    ("heartsteel", "DrMundo Zac"): "3084 3065 3083",
    ("heartsteel", "Rammus"): "3084 3075 2502",
    ("resist", "Malphite Rammus"): "3068 6665 3075",
    ("support", "Senna"): "124011 6617 3504",
}
OPENERS = {
    (hero, key): tuple(items.split())
    for (key, names), items in PREFER.items()
    for hero in names.split()
}

# Only strong, unambiguous effects may redirect the build without real gear.
SIGNALS = {
    "crit": "1047 1077 1328 1336 3018",
    "blade": "1047 1077 1328 1336 3018",
    "on_hit": "1029 1051 1225 3058",
    "duelist": "1029 1051 1225 3058",
    "ap_hit": "1129 2009",
    "ap_burst": "1156 1205 3150",
    "lethality": "3063",
    "burn": "1045",
    "heartsteel": "1152 1181 1353",
    "support": "1037 1076 1095 1141 1379 2004 3149",
    "fighter": "2140 2143 2157",
    "haste": "2018 3060",
}

NO_MANA = frozenset(
    [
        "Aatrox",
        "Akali",
        "Ambessa",
        "Belveth",
        "Briar",
        "DrMundo",
        "Garen",
        "Gnar",
        "Katarina",
        "Kennen",
        "Kled",
        "LeeSin",
        "Mordekaiser",
        "RekSai",
        "Renekton",
        "Rengar",
        "Riven",
        "Rumble",
        "Sett",
        "Shen",
        "Shyvana",
        "Tryndamere",
        "Viego",
        "Vladimir",
        "Yasuo",
        "Yone",
        "Zac",
        "Zed",
    ]
)


class Playstyles:
    def __init__(self, db, rules, roles):
        self.items = db["items"]
        self.db, self.rules = db, rules
        self.available = {key for key, item in self.items.items() if item["available"]}
        self.choices = {}
        for cid, hero in db["champions"].items():
            alias = hero["alias"]
            base = DEFAULTS.get(roles.get(alias), "fighter").split()
            keys = BY_HERO.get(alias, base)
            self.choices[cid] = tuple(
                key
                for key in keys
                if STYLES[key].anchors & self.available
                and len(self.available.intersection(STYLES[key].gear)) >= 6
                and (key != "heartsteel" or "3084" in self.available)
            )
        self.gear = lru_cache(maxsize=768)(self._gear)

    def _gear(self, cid, tier, key):
        spec = STYLES[key]
        alias = self.db["champions"][cid]["alias"]
        explicit = OPENERS.get((alias, key), ())
        builds = self.db["high_core_builds"].get(cid) if tier == "high" else None
        samples = builds or self.db["core_builds"].get(cid, ())
        # Reuse a published hero opener only when both early items are
        # compatible and it has a signature of this exact build path.
        observed = ()
        for row in samples:
            items = tuple(str(i) for i in row["items"])
            if (
                len(items) >= 2
                and spec.anchors.intersection(items[:2])
                and set(items[:2]).issubset(spec.gear)
                and (key != "heartsteel" or items[0] == "3084")
            ):
                observed = tuple(i for i in items if i in spec.gear)
                break
        return tuple(
            i
            for i in dict.fromkeys((*explicit, *observed, *spec.gear))
            if i in self.available
            and not (alias in NO_MANA and "Mana" in self.items[i]["categories"])
        )

    def resolve(self, cid, owned=(), selected=(), locked="auto"):
        options = self.choices.get(cid, ())
        if locked in options:
            return {
                "id": locked,
                "name": STYLES[locked].name,
                "locked": True,
                "reason": "本局手动锁定",
            }
        hits = []
        for key in options:
            spec = STYLES[key]
            gear = [k for k in owned if k in spec.anchors]
            cards = [k for k in selected if k in SIGNALS.get(key, "").split()]
            # One completed signature item outweighs one card. Generic parts,
            # boots and ambiguous equally strong signals keep the hero prior.
            points = 4 * len(gear) + 3 * len(cards)
            if points:
                reason = (
                    "已购" + self.items[gear[0]]["name"]
                    if gear
                    else "已选" + self.db["augments"][cards[0]]["name"]
                )
                hits.append((points, key, reason))
        hits.sort(reverse=True)
        if hits and (len(hits) == 1 or hits[0][0] > hits[1][0]):
            _, key, reason = hits[0]
            return {"id": key, "name": STYLES[key].name, "locked": False, "reason": reason}
        return {
            "id": "auto",
            "name": "英雄常规",
            "locked": False,
            "reason": "多条路线接近" if hits else "参考英雄常用出装",
        }

    def panel(self, cid, tier, current):
        return {
            **current,
            "champion_id": cid,
            "choices": [
                {
                    "id": key,
                    "name": STYLES[key].name,
                    "core": [self.items[k]["name"] for k in self.gear(cid, tier, key)[:2]],
                }
                for key in self.choices.get(cid, ())
            ],
        }

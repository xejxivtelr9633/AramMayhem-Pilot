import hashlib
import json

import httpx
import pytest

from backend.data_sync import (
    RARITIES,
    description,
    load_db,
    mayhem_pool,
    normalize_augments,
    save_db,
)
from backend.sources import TIERS, download, fetch_sources


def test_complete_snapshot(db):
    assert db["patch"] and db["seq"] > 0
    assert len(db["champions"]) >= 170
    assert len(db["augments"]) >= 220
    assert set(db["tiers"]) == set(TIERS)
    assert {r["rarity"] for r in db["augments"].values()} == set(RARITIES)
    for table in db["tiers"].values():
        assert table["hero_augments"].keys() == table["heroes"].keys() == db["champions"].keys()
        for rows in table["hero_augments"].values():
            assert not rows.keys() & db["excluded_augments"].keys()
    assert not db["excluded_augments"].keys() & db["augments"].keys()
    assert db["items"]["3031"]["name"] == "无尽之刃"
    assert db["items"]["3031"]["available"]
    assert not db["items"].get("6671", {}).get("available")
    assert db["hero_augment_items"]["157"]["3081"]["items"][0]["item"] in db["items"]
    assert len(db["core_builds"]["157"][0]["items"]) == 3


def test_refresh_records_preserve_full_snapshot_without_large_decodes(db):
    from backend.refresh import insert, records

    rebuilt = {}
    for path, data in records(db):
        line = json.dumps((path, data), ensure_ascii=False).encode()
        assert len(line) < 128 * 1024
        insert(rebuilt, *json.loads(line))
    assert rebuilt == db


def test_kiwi_join_excludes_other_modes_and_misleading_names():
    lists = [
        {"modeName": "CHERRY", "augmentList": ["a/False"]},
        {"modeName": "KIWI_JADE", "augmentList": ["a/Other"]},
        {"modeName": "KIWI", "augmentList": ["a/ARAM_Card", "a/Excluded"]},
    ]
    assert mayhem_pool(lists) == {"ARAM_Card", "Excluded"}
    rows = [
        {
            "id": i,
            "augmentNameId": n,
            "nameTRA": "珠光护手",
            "summaryDescription": "",
            "rarity": "kPrismatic",
            "augmentDisplayTags": [],
            "augmentLargeIconPath": "/i.png",
        }
        for i, n in enumerate(["False", "Other", "ARAM_Card", "Excluded"])
    ]
    src = {
        "augment-lists": lists,
        "cherry-augments": rows,
        "kiwi": {
            "x": {
                "__type": "AugmentData",
                "AugmentNameId": "ARAM_Card",
                "DescriptionTra": "Spell_Summary",
                "AugmentPlatformId": 2,
            }
        },
        "strings": {"entries": {"spell_summary": "你的<crit>技能</crit>可以暴击。"}},
        "augments.json": {"2": {"rarity": "prismatic"}},
    }
    cards = normalize_augments(src, {"3": "统计偏差"})
    assert list(cards) == ["2"]
    assert cards["2"]["description"] == "你的技能可以暴击。"
    assert cards["2"]["initials"] == "zghs"
    src["kiwi"]["x"]["AugmentPlatformId"] = 3
    with pytest.raises(ValueError):
        normalize_augments(src, {})


def test_zh_cn_descriptions_preserve_static_but_not_fake_dynamic_values(db):
    assert "暴击" in db["augments"]["1048"]["description"]
    assert "传说" in db["augments"]["3081"]["description"]
    assert all(
        r["description"] and "@" not in r["description"] and "<br" not in r["description"]
        for r in db["augments"].values()
    )
    data = {"s": {"mSpell": {"DataValues": [{"name": "pct", "values": [0.3] * 7}]}}}
    assert (
        description(
            {"DescriptionTra": "D", "RootSpell": "s"},
            data,
            {"d": "返还@pct*100@%，获得@scaling@护盾。"},
        )
        == "返还30%，获得（动态）护盾。"
    )


def test_mode_formulas_handle_unknown_names_levels_and_stat_scaling():
    from backend.tooltip import TooltipValues, field_id

    # KIWI publishes this formula under a hashed field in the 16.24 snapshot.
    assert field_id("SpinDamageAmp_Ult") == "{90a024ae}"
    amount = {"__type": "NumberCalculationPart", "mNumber": 0.5}
    base = {"__type": "NamedDataValueCalculationPart", "mDataValue": "base"}
    scaled = {"__type": "StatByNamedDataValueCalculationPart", "mDataValue": "scale"}
    levels = {
        "__type": "ByCharLevelInterpolationCalculationPart",
        "mStartValue": 40,
        "mEndValue": 100,
    }
    values = TooltipValues(
        {
            "DataValues": [{"name": "base", "values": [0.25] * 7}],
            "mSpellCalculations": {
                "{90a024ae}": {"mFormulaParts": [amount], "mDisplayAsPercent": True},
                "Crit": {"mFormulaParts": [base, scaled], "mDisplayAsPercent": True},
                "Scaled": {"mFormulaParts": [scaled]},
                "Shield": {"mFormulaParts": [levels]},
                "Threshold": {"mFormulaParts": [base], "mMultiplier": {**amount, "mNumber": 100}},
                "Unknown": {"mFormulaParts": [amount, {"__type": "Other"}]},
            },
        }
    )
    assert values.expand("@SpinDamageAmp_Ult@") == "50%"
    assert values.expand("@Crit@%") == "25%（另计属性加成）"
    assert values.expand("@Shield@") == "40–100（随等级）"
    assert values.expand("@Threshold@%") == "25%"
    assert values.expand("@Scaled@% @Unknown@") == "（动态） （动态）"


def test_atomic_save_preserves_previous_on_bad_data(tmp_path, db):
    path = tmp_path / "normalized_db.json"
    save_db(db, path)
    assert load_db(path)["seq"] == db["seq"]
    before = path.read_bytes()
    with pytest.raises(ValueError):
        save_db({**db, "augments": {}}, path)
    for bad in ({"heroes": {}}, {"hero_augments": {}}):
        tiers = {**db["tiers"], "high": {**db["tiers"]["high"], **bad}}
        with pytest.raises(ValueError, match="分段"):
            save_db({**db, "tiers": tiers}, path)
    broken_route = {"222": [{"items": ["3032", "3031", "6671"]}]}
    with pytest.raises(ValueError, match="商店"):
        save_db({**db, "core_builds": broken_route}, path)
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


def test_download_checks_manifest(monkeypatch):
    monkeypatch.setattr("backend.sources.time.sleep", lambda *_: None)

    def reply(request):
        if request.url.path.endswith("latest.json"):
            return httpx.Response(
                200,
                json={
                    "path": "patches/16.24/normal",
                    "mode": "normal",
                    "seq": 28,
                    "files": {"meta.json": {"sha256": "bad"}},
                },
            )
        assert request.url.path.endswith("/data-v28/patches/16.24/normal/meta.json")
        return httpx.Response(200, content=b"{}")

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(ValueError, match="校验失败"):
            fetch_sources(client)
        good = hashlib.sha256(b"{}").hexdigest()
        assert (
            json.loads(
                download(client, "https://test/data-v28/patches/16.24/normal/meta.json", good)
            )
            == {}
        )

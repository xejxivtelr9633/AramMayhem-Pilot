"""Pure recommendation checks. This suite never starts the app or a client."""

import copy
import importlib.util
from types import SimpleNamespace

import pytest

from backend.engine import decisions, execution
from backend.engine.build_engine import BuildEngine
from backend.engine.offer_advisor import OfferAdvisor
from tests.test_build_engine import match
from tools.decision_cases import games

requires_rust = pytest.mark.skipif(
    importlib.util.find_spec("backend.engine._pilot") is None,
    reason="先运行 python -m tools.build_native 安装本地扩展",
)


def compute(engine, advisor, live, selected, tier, style):
    plan = engine.evaluate(live, selected, tier, style)
    board = advisor.rank(
        plan["champion"], tier, plan["style"], selected, plan["purchases"], plan["threat"]
    )
    groups = [["3081"], ["1048"], ["1004", "1037"]]
    return plan, board.rows, board.top, board.home, board.values, board.offers(groups)


@requires_rust
def test_reference_and_desktop_extension_across_tiers_and_heroes(db):
    reference = BuildEngine(db, use_rust=False)
    native = BuildEngine(db, use_rust=True)
    old, new = OfferAdvisor(reference), OfferAdvisor(native)
    for case in games(reference):
        original = copy.deepcopy(case)
        assert compute(native, new, *case) == compute(reference, old, *case)
        assert case == original
    assert native.backend == "rust"


@requires_rust
@pytest.mark.parametrize("extra", [["1048"], ["1105", "3081"]])
def test_late_equipped_slots_affect_rust_and_python_equally(db, extra):
    reference = BuildEngine(db, use_rust=False)
    native = BuildEngine(db, use_rust=True)
    live = match({"champion": "Jinx", "enemies": []})
    selected = ["1195", "1080", "1058", "1243", *extra]
    args = (live, selected, "high", "auto")
    result = compute(native, OfferAdvisor(native), *args)
    assert result == compute(reference, OfferAdvisor(reference), *args)
    assert result[1][extra[-1]]["selected"]
    first = result[0]["slots"][0]
    if len(extra) == 2:
        assert "命运之武器" in first["reason"]
    else:
        assert first["id"] == "3031"
    assert native.backend == "rust"


@requires_rust
def test_real_native_contract():
    import unittest

    from tests.native_contract import NativeContract

    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(NativeContract).run(result)
    assert result.wasSuccessful(), (result.errors, result.failures)


@pytest.mark.parametrize("failure", ["missing", "incompatible", "opt_out"])
def test_module_unavailable_or_disabled(monkeypatch, failure):
    calls = []

    def load(name):
        calls.append(name)
        if failure == "incompatible":
            return SimpleNamespace(ABI=0)
        raise ImportError(name)

    monkeypatch.setattr(execution.importlib, "import_module", load)
    monkeypatch.setenv("ARAM_MAYHEM_ENGINE", "python" if failure == "opt_out" else "")
    runner = execution.Execution()
    assert runner.name == "python"
    assert calls == ([] if failure == "opt_out" else ["backend.engine._pilot"])
    assert runner.call(decisions.assess, []) == decisions.assess([])


@pytest.mark.parametrize("failing", ["prepare", "assess", "choose", "plan", "rank"])
def test_same_call_retries_in_python_without_changing_locked_build(
    db, fixture_json, monkeypatch, failing
):
    reference = BuildEngine(db, use_rust=False)
    case = (
        match(fixture_json("build_cases.json")["destiny"], [3031]),
        ["1048", "3081"],
        "high",
        "crit",
    )
    expected = compute(reference, OfferAdvisor(reference), *case)
    failures = []

    def broken(*args):
        failures.append(failing)
        raise RuntimeError("模拟扩展错误")

    import json

    stand_in = SimpleNamespace(
        ABI=1,
        prepare=lambda kind, value: json.loads(value),
        assess=lambda rows, compensated: decisions.assess(rows),
        choose=decisions.choose,
        plan=decisions.plan,
        rank=lambda catalog, samples, state: decisions.rank(catalog, samples, json.loads(state)),
    )
    setattr(stand_in, failing, broken)
    monkeypatch.delenv("ARAM_MAYHEM_ENGINE", raising=False)
    monkeypatch.setattr(execution.importlib, "import_module", lambda name: stand_in)
    engine = BuildEngine(db)
    advisor = OfferAdvisor(engine)
    for _ in range(2):
        assert compute(engine, advisor, *case) == expected
    assert failures == [failing]
    assert engine.backend == "python"
    assert expected[0]["style"]["locked"]


@pytest.mark.parametrize("mode", ["disabled", "no_data", "bad_row"])
def test_optional_weapon_data_does_not_block_regular_builds(db, fixture_json, mode):
    rules = copy.deepcopy(BuildEngine(db, use_rust=False).rules)
    data = dict(db)
    if mode == "disabled":
        rules["synergy_tags"]["destiny"] = []
    elif mode == "no_data":
        data["hero_augment_items"] = {}
    else:
        data["hero_augment_items"] = {"222": {"3081": {"items": [{}, {"item": 3031}, None]}}}
    engine = BuildEngine(data, rules)
    live = match(fixture_json("build_cases.json")["destiny"])
    result = compute(engine, OfferAdvisor(engine), live, [], "high", "auto")
    assert len(result[0]["slots"]) == 6 and len(result[2]) == 12
    if mode == "bad_row":
        assert engine.evaluate(live, ["3081"])["slots"][0]["id"] == "3031"

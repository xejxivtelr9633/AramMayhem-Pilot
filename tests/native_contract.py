"""Isolated extension contract for the release interpreter. No game data or server."""

from __future__ import annotations

import copy
import os
import sys
import unittest
from unittest.mock import patch

from backend.engine import decisions
from backend.engine.execution import Execution


def opponent(idx=0, gold=0, kills=0):
    return {
        "id": str(idx),
        "name": "测试",
        "level": 10,
        "kda": [kills, 0, 0],
        "prior": 0.5,
        "heal": idx < 3,
        "shield": False,
        "tank": False,
        "items": [(gold, [])],
    }


class NativeContract(unittest.TestCase):
    def setUp(self):
        self.engine = Execution(True)
        self.assertEqual(self.engine.name, "rust")

    def test_threats(self):
        for amounts in ([6900, 6700, 2000, 14950, 14950], [2700, 3100, 350, 6200, 6150]):
            enemies = [opponent(i, n) for i, n in enumerate(amounts)]
            got = self.engine.call(decisions.assess, enemies)
            self.assertEqual(got, decisions.assess(enemies))
            self.assertEqual(list(got), list(decisions.assess(enemies)))
        self.assertEqual(got["scores"]["heal"], 92 if sys.version_info >= (3, 12) else 91)
        enemies = [opponent(0, 500.0, 5), opponent(1, 600, 5)]
        enemies[1]["level"] = 12
        got = self.engine.call(decisions.assess, enemies)
        self.assertEqual(got, decisions.assess(enemies))
        self.assertEqual(got["enemies"][0]["fed_weight"], 1.35)
        self.assertIs(got["fed_alerts"][0], got["enemies"][1])
        self.assertIsInstance(got["enemies"][0]["inventory_gold"], float)
        self.assertIsInstance(got["enemies"][1]["inventory_gold"], int)
        self.assertEqual(self.engine.call(decisions.assess, []), decisions.assess([]))

    def test_choice_and_table_snapshot(self):
        styles = [{"id": "a", "anchors": ["1"], "signals": ["x"]}]
        frozen = self.engine.prepare("styles", styles)
        styles[0]["signals"].clear()
        self.assertEqual(
            self.engine.call(decisions.choose, frozen, [], ["x"], "auto"), ["a", "card", "x"]
        )
        self.assertEqual(frozen.source[0]["signals"], ["x"])
        other = self.engine.prepare("styles", styles)
        self.assertEqual(
            self.engine.call(decisions.choose, other, [], ["x"], "auto"), ["auto", "base", ""]
        )
        self.assertEqual(
            self.engine.call(decisions.choose, frozen, [], [], "a"), ["a", "manual", ""]
        )

    def test_default_engine_retries_the_same_call(self):
        with patch.dict(os.environ, {"ARAM_MAYHEM_ENGINE": ""}):
            runner = Execution()
        self.assertEqual(runner.name, "rust")
        paths = [{"id": "a", "anchors": ["1"], "signals": ["x"]}]
        frozen = runner.prepare("styles", paths)
        paths[0]["signals"].clear()
        with patch.object(
            runner._module, "choose", side_effect=RuntimeError("模拟扩展错误")
        ) as broken:
            for _ in range(2):
                self.assertEqual(
                    runner.call(decisions.choose, frozen, [], ["x"], "auto"), ["a", "card", "x"]
                )
            self.assertEqual(broken.call_count, 1)
        self.assertEqual(runner.name, "python")

    def test_plan(self):
        rules = {
            "boots": ["6"],
            "conflicts": {"7": ["3"]},
            "destiny": ["d"],
            "strong": ["crit"],
            "requirements": {},
            "cards": {"c": ["crit"]},
            "bias": [["crit", ["2"]]],
        }
        route = {
            "allowed": ["1", "2", "3", "4", "5", "6", "7"],
            "core": ["1", "2"],
            "style": "crit",
            "anchors": ["2"],
            "destiny": ["2"],
            "role_items": ["5", "4"],
            "counters": {"heal": ["7", "4"]},
            "boots": "6",
            "popular": [],
        }
        a, b = self.engine.prepare("rules", rules), self.engine.prepare("route", route)
        for selected in ([], ["c"], ["d"], ["d", "c"]):
            rest = (["3"], selected, ["heal"])
            got = self.engine.call(decisions.plan, a, b, *rest)
            self.assertEqual(got, decisions.plan(rules, route, *rest))
            self.assertEqual(len(got["slots"]), 6)
        with self.assertRaises(KeyError) as exc:
            self.engine.call(decisions.plan, a, b, [], [], ["missing"])
        self.assertEqual(exc.exception.args, ("missing",))
        empty = self.engine.prepare("route", {**route, "destiny": [], "core": []})
        with self.assertRaises(IndexError):
            self.engine.call(decisions.plan, a, empty, [], ["d"], [])

    def test_rank(self):
        ids = ["x", "a", "b", "c"]
        catalog = {
            "names": {"crit": "暴击"},
            "cards": {
                k: {
                    "name": "强化" + k,
                    "tags": ["crit"],
                    "required": [],
                    "pairs": [],
                    "conflicts": [],
                }
                for k in ids
            },
        }
        stats = [
            {
                "id": k,
                "games": 100,
                "wins": 50,
                "baseline": 0.5,
                "prior_games": 300,
                "low_sample": False,
            }
            for k in ids
        ]
        state = {
            "role": "fighter",
            "locked": True,
            "style": "测试流派",
            "style_tags": ["crit"],
            "role_fit": [],
            "selected": ["x"],
            "allowed": ["1"],
            "destiny": [],
            "gear": [{"id": "1", "name": "测试装备", "tags": ["crit"], "full": True}],
            "pressure": [["敌方前排厚", 60, {"crit": 8}], ["敌方回复强", 60, {"crit": 8}]],
        }
        before = copy.deepcopy(state)
        a, b = self.engine.prepare("catalog", catalog), self.engine.prepare("samples", stats)
        got = self.engine.call(decisions.rank, a, b, state)
        self.assertEqual(got, decisions.rank(catalog, stats, state))
        self.assertEqual(state, before)
        self.assertEqual(got["order"], [1, 2, 3])
        self.assertIn("已购测试装备·暴击 +8", got["rows"][1][2])
        self.assertIn("敌方前排厚、敌方回复强 +6", got["rows"][1][2])
        self.assertEqual(self.engine.name, "rust")

"""Compare the two production paths using a local cache. No game or network."""

from __future__ import annotations

import time

from backend.data_sync import load_db
from backend.engine.build_engine import BuildEngine
from backend.engine.offer_advisor import OfferAdvisor
from tools.decision_cases import games


def evaluate(engine, advisor, case):
    live, selected, tier, style = case
    start = time.perf_counter_ns()
    plan = engine.evaluate(live, selected, tier, style)
    after_build = time.perf_counter_ns()
    board = advisor.rank(
        plan["champion"], tier, plan["style"], selected, plan["purchases"], plan["threat"]
    )
    offers = board.offers([["1048"], ["3081"], ["1029"]])
    end = time.perf_counter_ns()
    return (after_build - start, end - start), (
        plan,
        board.rows,
        board.home,
        board.top,
        board.values,
        offers,
    )


def main():
    data = load_db()
    py = BuildEngine(data, use_rust=False)
    rust = BuildEngine(data, use_rust=True)
    engines = [(py, OfferAdvisor(py)), (rust, OfferAdvisor(rust))]
    # 16 independent states exceed the board's 8 entries but fit the static
    # sample cache. Simulate a new decision, not a repeated idle poll.
    cases = list(games(py, count=16))
    times = {"python": [], "rust": []}
    for case in cases:
        if evaluate(*engines[0], case)[1] != evaluate(*engines[1], case)[1]:
            raise RuntimeError("两个内核的输出不同")
    for turn in range(60):
        for case in cases:
            for engine, advisor in engines if turn % 2 == 0 else reversed(engines):
                duration, _ = evaluate(engine, advisor, case)
                times[engine.backend].append(duration)
    for engine, advisor in engines:
        elapsed = times[engine.backend]
        print(
            f"{engine.backend}  共 {len(elapsed)} 次，评分缓存命中 {advisor.cached.cache_info().hits} 次"
        )
        for i, label in enumerate(("含威胁评估的六格出装", "含全卡评分、首页和三卡的总耗时")):
            values = sorted(row[i] / 1e6 for row in elapsed)
            print(
                label,
                "毫秒",
                "  ".join(
                    f"{title} {values[int((len(values) - 1) * p)]:.4f}"
                    for title, p in (("中位数", 0.5), ("P95", 0.95), ("P99", 0.99), ("最大值", 1))
                ),
            )


if __name__ == "__main__":
    main()

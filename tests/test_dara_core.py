"""DARA 決策邏輯的單元測試（不需要 AWS）：python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dara import dara_core  # noqa: E402
from dara.simulate import run  # noqa: E402

MODEL = dict(dara_core.DEFAULT_MODEL, price_per_worker_hour=0.2, sec_per_frame=20,
             chunk_overhead_sec=0, boot_sec=300)


def policy(mode="deadline", deadline_min=None, budget=None, lo=1, hi=8, fixed=None):
    return {"mode": mode, "deadline_ts": deadline_min * 60 if deadline_min else None,
            "budget_usd": budget, "min_workers": lo, "max_workers": hi, "fixed_workers": fixed}


class TestSimulateFunction(unittest.TestCase):
    def test_more_workers_finish_sooner(self):
        t1, _ = dara_core.simulate(1, 120, [], 0, 20, 300, 0)
        t4, _ = dara_core.simulate(4, 120, [], 0, 20, 300, 0)
        self.assertAlmostEqual(t1, 300 + 120 * 20)
        self.assertAlmostEqual(t4, 300 + 30 * 20)

    def test_no_remaining_work(self):
        t, ws = dara_core.simulate(4, 0, [10, 20], 0, 20, 300, 0)
        self.assertEqual(t, 20)
        self.assertEqual(ws, 30)

    def test_scale_down_keeps_running_tasks(self):
        # 3 個 task 在跑，上限降到 1：在跑的會做完，剩下 2 個 task 由最晚空的那台做
        t, _ = dara_core.simulate(1, 2, [5, 10, 15], 0, 20, 300, 0)
        self.assertEqual(t, 15 + 2 * 20)


class TestDecide(unittest.TestCase):
    def fresh(self):
        return dara_core.fresh_snapshot(120, 1, 0.0)

    def test_loose_deadline_uses_fewer_workers_than_tight(self):
        loose = dara_core.decide(self.fresh(), policy(deadline_min=60), MODEL)
        tight = dara_core.decide(self.fresh(), policy(deadline_min=15), MODEL)
        self.assertLess(loose["n"], tight["n"])
        self.assertIsNone(loose["risk"])

    def test_impossible_deadline_flags_risk_and_uses_max(self):
        d = dara_core.decide(self.fresh(), policy(deadline_min=3), MODEL)
        self.assertEqual(d["risk"], "DEADLINE_AT_RISK")
        self.assertEqual(d["n"], 8)

    def test_budget_mode_picks_fastest_within_budget(self):
        d = dara_core.decide(self.fresh(), policy(mode="budget", budget=10), MODEL)
        self.assertEqual(d["n"], 8)
        d2 = dara_core.decide(self.fresh(), policy(mode="budget", budget=0.01), MODEL)
        self.assertEqual(d2["risk"], "BUDGET_AT_RISK")

    def test_cost_priority_uses_few_workers(self):
        d = dara_core.decide(self.fresh(), policy(mode="cost"), MODEL)
        self.assertEqual(d["n"], 1)
        self.assertIsNone(d["risk"])

    def test_time_priority_uses_many_workers(self):
        d = dara_core.decide(self.fresh(), policy(mode="time"), MODEL)
        self.assertEqual(d["n"], 8)
        cost = dara_core.decide(self.fresh(), policy(mode="cost"), MODEL)
        self.assertLess(d["predicted_remaining_sec"], cost["predicted_remaining_sec"])
        self.assertGreater(d["predicted_cost"], cost["predicted_cost"])

    def test_time_priority_skips_workers_that_do_not_help(self):
        # 只剩 3 個 task：開 8 台不會更快，省時優先應該只用 3 台
        snap = dara_core.fresh_snapshot(3, 1, 0.0)
        d = dara_core.decide(snap, policy(mode="time"), MODEL)
        self.assertEqual(d["n"], 3)

    def test_cost_priority_works_without_price(self):
        no_price = dict(MODEL, price_per_worker_hour=0)
        d = dara_core.decide(self.fresh(), policy(mode="cost"), no_price)
        self.assertEqual(d["n"], 1)

    def test_fixed_mode(self):
        d = dara_core.decide(self.fresh(), policy(mode="fixed", lo=4, hi=4, fixed=4), MODEL)
        self.assertEqual(d["n"], 4)

    def test_cooldown_blocks_scale_down(self):
        snap = dara_core.fresh_snapshot(120, 1, 1000.0)
        snap["max_workers"] = 8
        p = policy(deadline_min=1000 / 60 + 60)
        p["deadline_ts"] = 1000 + 3600
        p["last_change_ts"] = 950  # 50 秒前才改過
        d = dara_core.decide(snap, p, MODEL)
        self.assertEqual(d["n"], 8)
        self.assertIn("冷卻", d["reason"])


class TestClosedLoop(unittest.TestCase):
    """用模擬器跑完整 job：DARA 要準時，且鬆的 deadline 要比較省。"""

    def test_dara_meets_deadlines(self):
        for dmin in (25, 40, 70):
            r = run(policy(deadline_min=dmin), MODEL, verbose=False)
            self.assertTrue(r["met_deadline"], f"deadline {dmin} 分鐘沒有達成：{r}")

    def test_looser_deadline_is_cheaper(self):
        tight = run(policy(deadline_min=25), MODEL, verbose=False)
        loose = run(policy(deadline_min=70), MODEL, verbose=False)
        self.assertLess(loose["worker_hours"], tight["worker_hours"])

    def test_dara_cheaper_than_fixed4_on_loose_deadline(self):
        fixed = run(policy(mode="fixed", lo=4, hi=4, fixed=4, deadline_min=60), MODEL, verbose=False)
        dara = run(policy(deadline_min=60), MODEL, verbose=False)
        self.assertTrue(dara["met_deadline"])
        self.assertLess(dara["worker_hours"], fixed["worker_hours"])


if __name__ == "__main__":
    unittest.main()

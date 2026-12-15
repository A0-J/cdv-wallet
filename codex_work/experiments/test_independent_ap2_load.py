from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase

from experiments.independent_ap2_load import Stock, summarize
from experiments.independent_ap2_table import render


class LoadExperimentTests(TestCase):
    def test_contended_reservations_never_allocate_more_than_stock(self):
        stock = Stock(3)
        checkouts = [f"checkout-{index}" for index in range(16)]
        with ThreadPoolExecutor(max_workers=16) as pool:
            approved = list(pool.map(lambda checkout: stock.check(checkout, "reserve"), checkouts))
        results = [stock.finish(checkout, allowed) for checkout, allowed in zip(checkouts, approved)]
        self.assertEqual(sum(approved), 3)
        self.assertEqual(sum(row["fulfilled"] for row in results), 3)
        self.assertEqual(sum(row["eligible"] for row in results), 3)
        self.assertFalse(stock.holds)

    def test_report_uses_eligible_denominators_and_approved_latencies(self):
        rows = [{"approved": True, "eligible": True, "decision_ms": 31.0},
                {"approved": True, "eligible": False, "decision_ms": 40.0},
                {"approved": False, "eligible": True, "decision_ms": 100.0}]
        result = summarize(rows)
        self.assertEqual((result["false_approval_rate"], result["false_hold_rate"]), (1.0, 0.5))
        self.assertEqual(result["p95_approval_ms"], 40.0)
        self.assertEqual(result["p95_all_decisions_ms"], 100.0)
        table = {"repetitions": 1, "summary": [{"concurrency": 1, "mode": "refresh", **result}]}
        self.assertIn(r"1/1 (100.0\%)", render(table, tex=True))
        self.assertIn("1/2 (50.0%)", render(table, tex=False))

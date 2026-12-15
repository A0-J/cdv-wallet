import json
from math import exp, log
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from experiments.independent_ap2_intervals import analyze, expected_eligible, interval, paired_false_approval_interval, rate_interval
from experiments.independent_ap2_load import CONDITIONS, MODES


class ConfidenceIntervalTests(TestCase):
    def test_no_observed_errors_has_a_nonzero_upper_bound(self):
        rate = rate_interval([(0, 10)] * 12)
        self.assertEqual(rate["events"], 0)
        self.assertEqual(rate["denominator"], 120)
        self.assertEqual(rate["ci95"][0], 0)
        self.assertAlmostEqual(rate["ci95"][1], 1 - exp(log(0.025) / 12))

    def test_complete_failure_has_a_nonunit_lower_bound(self):
        rate = rate_interval([(2, 2)] * 12)
        self.assertAlmostEqual(rate["ci95"][0], exp(log(0.025) / 12))
        self.assertEqual(rate["ci95"][1], 1)

    def test_unequal_denominators_pool_counts_and_exclude_empty_bursts(self):
        rate = rate_interval([(1, 2), (0, 0), (5, 6)] * 16)
        self.assertEqual(rate["bursts"], 32)
        self.assertEqual(rate["value"], 0.75)
        self.assertLess(rate["ci95"][0], rate["value"])
        self.assertGreater(rate["ci95"][1], rate["value"])
        self.assertEqual(rate_interval([(0, 0)])["ci95"], [None, None])

    def test_bootstrap_endpoint_interpolation(self):
        self.assertEqual(interval([]), [None, None])
        self.assertEqual(interval([10, 0]), [0.25, 9.75])

    def test_paired_difference_keeps_all_ineligible_orders_in_the_denominator(self):
        limited = {
            "refresh": [{"condition": "limited", "eligible": False, "approved": True}],
            "reserve": [{"condition": "limited", "eligible": False, "approved": False}],
        }
        empty = {mode: [{"condition": "empty", "eligible": False, "approved": False}] * 2
                 for mode in ("refresh", "reserve")}
        result = paired_false_approval_interval([limited, empty] * 28)
        self.assertEqual(result["denominator"], 84)
        self.assertEqual(result["events_difference"], -28)
        self.assertAlmostEqual(result["value"], -1 / 3)
        self.assertAlmostEqual(result["ci95"][0], -1 / 3)
        self.assertAlmostEqual(result["ci95"][1], (1 - 2 * exp(log(0.025) / 28)) / 3)

    def test_paired_difference_distinguishes_a_fixed_zero_from_an_undefined_rate(self):
        empty = {mode: [{"condition": "empty", "eligible": False, "approved": False}]
                 for mode in ("refresh", "reserve")}
        self.assertEqual(paired_false_approval_interval([empty])["ci95"], [0.0, 0.0])
        self.assertEqual(paired_false_approval_interval([])["ci95"], [None, None])

    def test_paired_difference_rejects_errors_in_conditions_with_zero_error_support(self):
        empty = {mode: [{"condition": "empty", "eligible": False, "approved": True}]
                 for mode in ("refresh", "reserve")}
        with self.assertRaisesRegex(ValueError, "outside the limited-stock"):
            paired_false_approval_interval([empty])

    def test_forty_nine_balanced_pairs_are_the_minimum_for_a_five_percent_upper_limit(self):
        self.assertGreater(rate_interval([(0, 4), (0, 2)] * 48)["ci95"][1], 0.05)
        self.assertLessEqual(rate_interval([(0, 4), (0, 2)] * 49)["ci95"][1], 0.05)

    def test_targeted_follow_up_keeps_loads_and_repetitions_separate(self):
        def write_run(directory, seed, levels, repetitions):
            rows = []
            pair = 0
            for load in levels:
                for condition in CONDITIONS:
                    for repeat in range(repetitions):
                        pair += 1
                        for mode in MODES:
                            for order in range(load):
                                checkout = f"{seed}-{pair}-{mode}-{order}"
                                eligible = order < expected_eligible(condition, load)
                                approved = eligible and condition != "inventory-outage"
                                rows.append({"concurrency": load, "condition": condition, "repeat": repeat,
                                             "pair": pair, "mode": mode, "checkout_id": checkout, "event": order + 1,
                                             "eligible": eligible, "fulfilled": approved, "approved": approved,
                                             "reservation": False, "free_before": int(eligible), "decision_ms": 1.0,
                                             "psp_transaction_id": checkout if approved else None})
            path = Path(directory) / f"{seed}.json"
            path.write_text(json.dumps({"schema_version": 1, "seed": seed, "revision": "test",
                                        "platform": "test", "node": "test", "python": "test",
                                        "inventory_response_ms": 15, "summary": [{"concurrency": n} for n in levels],
                                        "repetitions": repetitions, "trials": rows}), encoding="utf-8")
            return path

        with TemporaryDirectory() as directory:
            baseline = write_run(directory, 1, [1, 4], 2)
            follow_up = write_run(directory, 2, [4], 3)
            result = analyze([baseline, follow_up], bootstrap_draws=5, bootstrap_seed=7)
        self.assertEqual([row["bursts"] for row in result["summary"]], [8, 8, 20, 20])
        self.assertEqual(result["source_runs"][1]["levels"], [4])
        self.assertEqual(result["source_runs"][1]["repetitions"], 3)

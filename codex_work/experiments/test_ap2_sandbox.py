from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from jwcrypto.jwk import JWK

from experiments.ap2_sandbox import HOLD_MS, Inventory, benchmark
from wallet.ap2_checkout import issue_quote, sign_mandates, verify_mandates


class InventoryTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.inventory = Inventory(Path(directory) / "stock.sqlite")
        self.inventory.initialize("one-unit")

    def test_only_one_concurrent_request_can_reserve_the_last_unit(self):
        def reserve(owner):
            available, _ = self.inventory.evidence("one-unit", owner, reserve=True)
            return available

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(reserve, (f"owner-{i}" for i in range(8)))), 1)
        self.assertFalse(self.inventory.compete("one-unit"))

    def test_retry_preserves_hold_and_expiry_returns_stock(self):
        with patch("experiments.ap2_sandbox.epoch_ms", return_value=1000):
            first = self.inventory.evidence("one-unit", "first", reserve=True)
            self.assertEqual(first, (True, 1000 + HOLD_MS))
            self.assertEqual(self.inventory.evidence("one-unit", "first", reserve=True), first)
        with patch("experiments.ap2_sandbox.epoch_ms", return_value=1000 + HOLD_MS):
            self.assertTrue(self.inventory.compete("one-unit"))

    def test_closing_a_checkout_is_idempotent(self):
        self.inventory.evidence("one-unit", "same", reserve=True)
        first = self.inventory.finish("one-unit", "same", approved=True, mode="reserve")
        self.assertTrue(first["fulfilled"])
        self.assertEqual(self.inventory.finish("one-unit", "same", approved=True, mode="reserve"), first)
        self.assertFalse(self.inventory.evidence("one-unit", "same", reserve=True)[0])


class SandboxTests(TestCase):
    def test_ap2_mandates_are_bound_to_the_merchant_quote(self):
        merchant = JWK.generate(kty="EC", crv="P-256")
        user = JWK.generate(kty="EC", crv="P-256")
        user_public = JWK.from_json(user.export_public())
        quote = issue_quote("quoted-cart", merchant)
        tokens = sign_mandates(quote, user)
        verify_mandates(tokens, quote, user_public)
        with self.assertRaises(ValueError):
            verify_mandates(tokens, issue_quote("another-cart", merchant), user_public)

    def test_loopback_workload_reports_both_error_types(self):
        result = benchmark(trials_per_cell=1, seed=1)
        self.assertEqual(result["summary"]["refresh"]["false_approvals"], 2)
        self.assertEqual(result["summary"]["reserve"]["false_approvals"], 0)
        self.assertTrue(all(row["false_holds"] == 2 for row in result["summary"].values()))
        self.assertTrue(all(row["p95_approval_ms"] > 0 for row in result["summary"].values()))

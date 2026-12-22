"""Regression tests for AUDIT-2026-12-22 findings.

Importing telegram_bot must not need a real token or network: token
loading falls back to empty, and price lookups are stubbed here.
"""
import math, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("BX_STATE_FILE", "/tmp/bx-trader-test-state.json")
import telegram_bot as bot


class TestFiniteMoney(unittest.TestCase):
    def test_parse_money_rejects_non_finite(self):
        for bad in ("nan", "inf", "-inf", "NaN", "Infinity"):
            with self.assertRaises(ValueError, msg=bad):
                bot.parse_money(bad)
        self.assertEqual(bot.parse_money("$1,250.50"), 1250.50)

    def test_setamount_rejects_nan_and_negative(self):
        state = {}
        for bad in ("nan", "inf", "-5", "0", "999999999"):
            text, _ = bot.handle(state, 42, f"/setamount {bad}")
            self.assertIn("Usage", text, bad)
        self.assertEqual(bot.user(state, 42)["amount"], 5.0)
        text, _ = bot.handle(state, 42, "/setamount 7.5")
        self.assertIn("7.50", text)

    def test_buy_nan_amount_cannot_corrupt_cash(self):
        state = {}
        u = bot.user(state, 7)
        pair = {"chainId": "solana", "priceUsd": "2.0",
                "liquidity": {"usd": 100000},
                "baseToken": {"address": "A" * 40, "symbol": "TEST"}}
        orig = bot.best_pair
        bot.best_pair = lambda ca, chain=None: pair
        try:
            text, _ = bot.do_buy(u, "A" * 40, float("nan"), chain="solana")
        finally:
            bot.best_pair = orig
        self.assertIn("finite", text)
        self.assertTrue(math.isfinite(u["cash"]))
        self.assertEqual(u["positions"], {})

    def test_sell_pct_bounds(self):
        state = {}
        u = bot.user(state, 9)
        u["positions"]["solana:X"] = {"sym": "X", "chain": "solana",
                                      "ca": "X", "qty": 10.0, "avg": 1.0}
        for bad in (float("nan"), float("inf"), -50, 0, 150):
            text, _ = bot.do_sell_cmd(u, "X", bad)
            self.assertIn("between 0 and 100", text, bad)
        self.assertIn("solana:X", u["positions"])

    def test_callback_amounts_validated(self):
        state = {}
        text, _ = bot.handle_callback(state, 11, "balset:nan")
        self.assertIn("Invalid", text)
        self.assertTrue(math.isfinite(bot.user(state, 11)["cash"]))
        text, _ = bot.handle_callback(state, 11, "amt:inf")
        self.assertIn("Invalid", text)


class TestAdminFailClosed(unittest.TestCase):
    def test_no_admin_configured_means_no_admin(self):
        orig = bot.ADMIN_ID
        bot.ADMIN_ID = None
        try:
            self.assertFalse(bot.is_admin(12345))
            self.assertFalse(bot.is_admin(None))
            text, _ = bot.handle_admin({}, 12345, ["overview"])
            self.assertIn("Admin only", text)
        finally:
            bot.ADMIN_ID = orig


if __name__ == "__main__":
    unittest.main()

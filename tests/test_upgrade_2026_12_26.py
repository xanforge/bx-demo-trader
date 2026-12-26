"""Upgrade 2026-12-26: demo-book labelling, /start onboarding,
duplicate-tap guard, positions summary. No network: price lookups
stubbed where a view refreshes prices."""
import os, sys, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("BX_STATE_FILE", "/tmp/bx-trader-test-state.json")
import telegram_bot as bot


class TestBookLabelling(unittest.TestCase):
    def test_live_balance_never_reads_as_live_money(self):
        u = bot.fresh_user(); u["mode"] = "live"
        t = bot.balance_text(u)
        self.assertIn("DEMO book (paper)", t)
        self.assertIn("live funds", t)
        self.assertIn("Demo equity", t)
        self.assertFalse(t.startswith("🔴 LIVE"))

    def test_demo_balance_label(self):
        t = bot.balance_text(bot.fresh_user())
        self.assertIn("🟢 DEMO (paper)", t)

    def test_live_positions_warn_sell_buttons_are_live(self):
        u = bot.fresh_user(); u["mode"] = "live"
        u["positions"]["solana:X"] = {
            "sym": "X", "chain": "solana", "ca": "X" * 40,
            "qty": 10.0, "avg": 1.0, "price": 2.0, "orig": 10.0}
        orig = bot.best_pair
        bot.best_pair = lambda ca, chain=None: None
        try:
            t, k = bot.positions_view(u)
        finally:
            bot.best_pair = orig
        self.assertIn("1 open", t)
        self.assertIn("unrealized $+10.00", t)
        self.assertIn("LIVE sells of your", t)
        self.assertIn("last-known", t)  # stale price disclosed

    def test_empty_positions_actionable(self):
        t, k = bot.positions_view(bot.fresh_user())
        self.assertIn("No open demo positions", t)
        cbs = [b.get("callback_data") for r in k["inline_keyboard"]
               for b in r]
        self.assertIn("scan:trending", cbs)


class TestStartOnboarding(unittest.TestCase):
    def test_fresh_start_is_onboarding_not_help_wall(self):
        state = {}
        t, _ = bot.handle(state, 101, "/start")
        self.assertIn("Three steps", t)
        self.assertIn("/app", t)
        self.assertLess(len(t), len(bot.HELP) // 2)

    def test_help_still_full(self):
        state = {}
        t, _ = bot.handle(state, 102, "/help")
        self.assertIn("/exits arm", t)

    def test_returning_start_shows_status(self):
        state = {}
        u = bot.user(state, 103)
        u["history"].append({"side": "BUY"})
        t, _ = bot.handle(state, 103, "/start")
        self.assertIn("demo equity", t)
        self.assertNotIn("Three steps", t)


class TestDuplicateTapGuard(unittest.TestCase):
    def test_double_baladd_counts_once(self):
        state = {}
        bot.handle_callback(state, 201, "baladd:25")
        cash = bot.user(state, 201)["cash"]
        t, _ = bot.handle_callback(state, 201, "baladd:25")
        self.assertIn("Duplicate tap ignored", t)
        self.assertEqual(bot.user(state, 201)["cash"], cash)

    def test_guard_expires(self):
        state = {}
        bot.handle_callback(state, 202, "baladd:25")
        bot.user(state, 202)["_last_money_tap"]["t"] = time.time() - 10
        bot.handle_callback(state, 202, "baladd:25")
        self.assertEqual(bot.user(state, 202)["cash"], 150.0)

    def test_different_button_not_blocked(self):
        state = {}
        bot.handle_callback(state, 203, "baladd:25")
        t, _ = bot.handle_callback(state, 203, "baladd:50")
        self.assertNotIn("Duplicate", t)
        self.assertEqual(bot.user(state, 203)["cash"], 175.0)


if __name__ == "__main__":
    unittest.main()

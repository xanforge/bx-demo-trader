"""Upgrade 2026-12-26 round 2: restore hardening, CSV safety,
alert/watchlist caps + live watchlist, demo-book labels.
No network: price lookups stubbed where a view refreshes prices."""
import csv, io, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("BX_STATE_FILE", "/tmp/bx-trader-test-state.json")
import telegram_bot as bot


def pair(price="2.0", sym="TEST", ca="C" * 40, chain="solana"):
    return {"chainId": chain, "priceUsd": price,
            "baseToken": {"address": ca, "symbol": sym}}


class TestRestoreHardening(unittest.TestCase):
    def test_malformed_core_rejected_book_untouched(self):
        u = bot.fresh_user(); u["cash"] = 77.0
        for bad in ({"bx_backup": 1, "user": {"cash": "x",
                                             "start": 100, "amount": 5}},
                    {"bx_backup": 1, "user": {"cash": -5,
                                              "start": 100, "amount": 5}},
                    {"bx_backup": 1, "user": {"cash": 1e12,
                                              "start": 100, "amount": 5}},
                    {"bx_backup": 1, "user": "nope"},
                    {"bx_backup": 2, "user": {}},
                    "not-a-dict"):
            self.assertFalse(bot.restore_payload(u, bad))
            self.assertEqual(u["cash"], 77.0)

    def test_valid_restore_sanitizes_nested(self):
        u = bot.fresh_user()
        data = {"bx_backup": 1, "user": {
            "cash": 250, "start": 300, "amount": 10,
            "positions": {"solana:X": {"sym": "X", "chain": "solana",
                                       "ca": "X" * 40, "qty": 2,
                                       "avg": 1.5, "price": "bad"},
                          "junk": "nope",
                          "solana:Y": {"qty": 0, "avg": 1}},
            "watchlist": {"k": {"sym": "W", "chain": "solana",
                                "ca": "W" * 40, "price": 1}},
            "price_alerts": [{"ca": "A" * 40, "chain": "solana",
                              "sym": "A", "target": 3, "dir": "up"},
                             {"ca": "", "target": 1},
                             {"ca": "B" * 40, "target": -1}],
            "history": [{"side": "BUY"}, "junk", 42],
            "settings": {"sl_mult": 0.5, "evil": 1},
            "wallet": {"seed": "must-not-restore"}}}
        self.assertTrue(bot.restore_payload(u, data))
        self.assertEqual(u["cash"], 250.0)
        self.assertEqual(list(u["positions"]), ["solana:X"])
        self.assertEqual(u["positions"]["solana:X"]["price"], 1.5)
        self.assertEqual(len(u["price_alerts"]), 1)
        self.assertEqual(u["price_alerts"][0]["dir"], "above")
        self.assertEqual(u["history"], [{"side": "BUY"}])
        self.assertNotIn("evil", u["settings"])
        self.assertIsNone(u["wallet"])

    def test_user_self_heals_wrong_types(self):
        state = {"5": {"cash": "x", "positions": [], "watchlist": "y",
                       "settings": None, "history": {}, "stats": []}}
        u = bot.user(state, 5)
        self.assertIsInstance(u["positions"], dict)
        self.assertIsInstance(u["watchlist"], dict)
        self.assertIsInstance(u["settings"], dict)
        self.assertIsInstance(u["history"], list)
        self.assertTrue(bot._finite(u["cash"]))


class TestCsvSafety(unittest.TestCase):
    def test_formula_and_comma_escaping(self):
        u = bot.fresh_user()
        u["history"] = [{"t": 1, "side": "BUY", "sym": '=HYPERLINK("x")',
                         "chain": "solana", "ca": "A,B", "usd": 5,
                         "price": 1, "pnl": 0, "fee": 0}]
        rows = list(csv.reader(io.StringIO(bot.export_csv(u))))
        self.assertEqual(rows[1][2], '\'=HYPERLINK("x")')
        self.assertEqual(rows[1][4], "A,B")
        self.assertEqual(len(rows[1]), 9)
        u["history"][0]["pnl"] = -2.5
        rows = list(csv.reader(io.StringIO(bot.export_csv(u))))
        self.assertEqual(rows[1][7], "-2.5")  # numeric, not quoted text
        rows = list(csv.reader(io.StringIO(bot.tax_csv(u))))
        self.assertTrue(rows[1][1].startswith("'="))


class TestAlerts(unittest.TestCase):
    def test_check_drops_malformed_keeps_valid(self):
        u = bot.fresh_user()
        u["price_alerts"] = ["junk", {"ca": "", "target": 1},
                             {"ca": "A" * 40, "chain": "solana",
                              "sym": "A", "target": 1.0, "dir": "above"},
                             {"ca": "B" * 40, "chain": "solana",
                              "sym": "B", "target": 5.0, "dir": "above"}]
        orig = bot.best_pair
        bot.best_pair = lambda ca, chain=None: pair("2.0", ca=ca)
        try:
            msgs = bot.check_price_alerts(u)
        finally:
            bot.best_pair = orig
        self.assertEqual(len(msgs), 1)          # A hit, B not
        self.assertEqual(len(u["price_alerts"]), 1)
        self.assertEqual(u["price_alerts"][0]["sym"], "B")

    def test_alertprice_validation_cap_dedupe_remove(self):
        state = {}
        orig = bot.best_pair
        bot.best_pair = lambda ca, chain=None: pair("2.0", ca="C" * 40)
        try:
            t, _ = bot.handle(state, 301, "/alertprice " + "C" * 40 + " 0")
            self.assertIn("above $0", t)
            t, _ = bot.handle(state, 301, "/alertprice " + "C" * 40 + " 3")
            self.assertIn("Alert 1/20", t)
            t, _ = bot.handle(state, 301, "/alertprice " + "C" * 40 + " 3")
            self.assertIn("already exists", t)
            u = bot.user(state, 301)
            u["price_alerts"] = [
                {"ca": "D" * 40, "chain": "solana", "sym": "D",
                 "target": float(i + 1), "dir": "above"}
                for i in range(bot.MAX_PRICE_ALERTS)]
            t, _ = bot.handle(state, 301, "/alertprice " + "C" * 40 + " 9")
            self.assertIn("limit reached", t)
            t, _ = bot.handle(state, 301, "/alerts remove 1")
            self.assertIn("Removed alert", t)
            self.assertEqual(len(u["price_alerts"]),
                             bot.MAX_PRICE_ALERTS - 1)
            t, _ = bot.handle(state, 301, "/alerts remove 99")
            self.assertIn("No alert with that number", t)
        finally:
            bot.best_pair = orig


class TestWatchlist(unittest.TestCase):
    def test_live_move_and_stale_disclosure(self):
        u = bot.fresh_user()
        u["watchlist"] = {
            "solana:A": {"sym": "A", "chain": "solana", "ca": "A" * 40,
                         "price": 1.0},
            "solana:B": {"sym": "B", "chain": "solana", "ca": "B" * 40,
                         "price": 1.0}}
        orig = bot.best_pair
        bot.best_pair = lambda ca, chain=None: (
            pair("1.10", ca=ca) if ca.startswith("A") else None)
        try:
            t = bot.watchlist_text(u)
        finally:
            bot.best_pair = orig
        self.assertIn("+10.0% from base", t)
        self.assertIn("10% to alert", t)
        self.assertIn("price unavailable", t)

    def test_cap_and_rewatch_refresh(self):
        u = bot.fresh_user()
        for i in range(bot.MAX_WATCHLIST):
            u["watchlist"][f"solana:{i}"] = {"sym": "X",
                                             "chain": "solana",
                                             "ca": str(i), "price": 1}
        ok, msg = bot._watch_add(u, pair(ca="Z" * 40))
        self.assertFalse(ok)
        self.assertIn("Watchlist full", msg)
        # Re-watching an existing key refreshes, cap does not block.
        u["watchlist"]["solana:" + "Z" * 40] = {
            "sym": "TEST", "chain": "solana", "ca": "Z" * 40, "price": 1}
        ok, msg = bot._watch_add(u, pair(price="3.0", ca="Z" * 40))
        self.assertTrue(ok)
        self.assertEqual(u["watchlist"]["solana:" + "Z" * 40]["price"], 3.0)


class TestBookLabels(unittest.TestCase):
    def test_history_and_review_never_bare_live(self):
        u = bot.fresh_user(); u["mode"] = "live"
        u["history"] = [{"t": 1, "side": "SELL", "sym": "X",
                         "chain": "solana", "usd": 10, "pnl": 2,
                         "total_pnl": 2, "sells": 1}]
        t, _ = bot.history_view(u)
        self.assertIn("DEMO book (paper)", t)
        t, _ = bot.review_view(u)
        self.assertIn("DEMO book (paper)", t)


if __name__ == "__main__":
    unittest.main()

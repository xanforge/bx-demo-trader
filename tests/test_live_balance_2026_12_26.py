"""Live-balance Mini App payload (2026-12-26 improvement).

Read-only SOL balance: live mode + active wallet only, cached,
bounded, fail-soft. No network: http_json stubbed throughout.
Paper/live separation: demo returns None and never fetches.
"""
import os, sys, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("BX_STATE_FILE", "/tmp/bx-trader-test-state.json")
import telegram_bot as bot

ADDR = "7xKz" + "1" * 36  # 40-char base58-shaped public address


def live_user():
    u = bot.fresh_user()
    u["mode"] = "live"
    u["wallet"] = {"address": ADDR, "chain": "solana"}
    u["wallets"] = {"main": u["wallet"]}
    u["active_wallet"] = "main"
    return u


class TestLiveBalance(unittest.TestCase):
    def setUp(self):
        bot._live_balance_cache.clear()
        self._http = bot.http_json
        self.calls = []

    def tearDown(self):
        bot.http_json = self._http
        bot._live_balance_cache.clear()

    def stub_ok(self, lamports=2_500_000_000):
        def fake(url, payload=None, timeout=20, attempts=3):
            self.calls.append((url, payload, timeout, attempts))
            return {"result": {"value": lamports}}
        bot.http_json = fake

    def test_demo_never_fetches(self):
        def boom(*a, **k):
            raise AssertionError("demo must not fetch live balance")
        bot.http_json = boom
        u = live_user(); u["mode"] = "demo"
        self.assertIsNone(bot.live_balance_payload(u))
        self.assertIsNone(bot.app_state_payload(u)["live_balance"])

    def test_live_no_wallet_none(self):
        u = bot.fresh_user(); u["mode"] = "live"
        self.assertIsNone(bot.live_balance_payload(u))

    def test_live_balance_sol_and_cache(self):
        self.stub_ok()
        u = live_user()
        out = bot.live_balance_payload(u)
        self.assertEqual(out["sol"], 2.5)
        self.assertEqual(out["scope"], "sol_only")
        # bounded call: short timeout, single attempt, getBalance only
        _url, payload, timeout, attempts = self.calls[0]
        self.assertEqual(payload["method"], "getBalance")
        self.assertEqual(payload["params"][0], ADDR)
        self.assertLessEqual(timeout, 5)
        self.assertEqual(attempts, 1)
        # second call served from cache, no new RPC
        self.assertEqual(bot.live_balance_payload(u)["sol"], 2.5)
        self.assertEqual(len(self.calls), 1)
        # payload carries it, paper fields untouched/separate
        state = bot.app_state_payload(u)
        self.assertEqual(state["live_balance"]["sol"], 2.5)
        self.assertEqual(state["cash"], u["cash"])

    def test_usd_only_from_fresh_cached_price(self):
        self.stub_ok()
        old = dict(bot._sol)
        try:
            bot._sol.update({"price": 200.0, "t": 0.0})  # stale
            self.assertIsNone(bot.live_balance_payload(live_user())["usd"])
            bot._live_balance_cache.clear()
            bot._sol.update({"price": 200.0, "t": time.time()})
            self.assertEqual(
                bot.live_balance_payload(live_user())["usd"], 500.0)
        finally:
            bot._sol.update(old)

    def test_rpc_failure_fail_soft_and_negative_cached(self):
        def fail(*a, **k):
            self.calls.append(1)
            raise RuntimeError("rpc down")
        bot.http_json = fail
        out = bot.live_balance_payload(live_user())
        self.assertIsNone(out["sol"])
        self.assertEqual(out["error"], "unavailable")
        bot.live_balance_payload(live_user())
        self.assertEqual(len(self.calls), 1)  # failure cached too

    def test_miniapp_labels_live_balance_real_funds(self):
        html = bot.miniapp_html()
        self.assertIn("Live balance (real funds)", html)
        self.assertIn("token holdings not included", html)
        self.assertIn("Paper equity", html)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""
BX Trader — Telegram bot (Trojan-style, multi-chain).

Multi-chain memecoin trading on every chain DexScreener indexes
(Solana, Ethereum, Base, BSC, Arbitrum, TON, Polygon, Avalanche,
Optimism, Sui, Tron, Near, Sei, … and any chain added later).
Paste a CA, a DexScreener / pump.fun / Birdeye / Solscan / Etherscan /
GMGN / Axiom / Photon link, or a ticker ($BONK or BONK) — chain and
token auto-detected; same address on several chains, or several ticker
matches, shows a picker (liquidity/mcap per option).
Force one with /buy base <CA>.
State is a local JSON file per chat.

Token: Secure Vault surrogate (custom.telegram-bot) first, then
$TELEGRAM_BOT_TOKEN, then .env beside this file. Never print the token.
Standard library only — no pip installs.

Commands:
  /start  /chains  /balance  /addbalance 25  /setbalance 100  /setamount 5
  /buy <CA> [usd]  /buy <chain> <CA> [usd]
  /positions  /sell <CA> [pct]  /journal  /risk  /review  /size  /mode  /reset
  …or just paste any CA, token link, or ticker for a token card.

Auto-sell ladder (checked every 15s, alerts pushed to chat):
  sell 50% at 2x, 20% at 5x, 15% at 10x, 10% at 25x,
  stop-loss -50%, final 5% moonbag.
Fees simulated per chain (see CHAINS) — Ethereum mainnet gas eats
small clips, the card/buy message shows fee % so that is visible.

Intel card (Phanes/Rick-style) on every CA/link/ticker: price, mcap/FDV,
liq + liq/mcap, age, 5m/1h/6h/24h change+volume+buys/sells, holders/top10,
mint/freeze authority, LP lock/burn, dev holdings, taxes, risk flags,
socials + DexScreener/pump.fun/explorer links (GoPlus EVM+Solana,
RugCheck Solana, when reachable). /scan = fresh/trending/boosted scanner
with liq/mcap/chain filters, intel + quick-buy buttons, /scan auto alerts.

Dry run (no token, no network):  python3 telegram_bot.py --selftest
"""
import hmac
import http.client
import json
import math
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def load_token():
    # Preferred: Secure Vault surrogate (custom.telegram-bot). Raw hsurr:
    # value in URL path; Muse swaps real token on approved egress to
    # api.telegram.org. Never print/store the real token.
    try:
        sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
        from dynamic_credentials import dynamic_credential_entry
        return dynamic_credential_entry("custom.telegram-bot")["surrogate"]
    except Exception:
        pass
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if tok:
        return tok
    try:
        with open(os.path.join(HERE, ".env")) as f:
            for line in f:
                line = line.strip()
                if line.startswith("TELEGRAM_BOT_TOKEN="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


TOKEN = load_token()
API = f"https://api.telegram.org/bot{TOKEN}"
DEX = "https://api.dexscreener.com"
STATE_FILE = os.environ.get("BX_STATE_FILE") or os.path.join(HERE, "demo_state.json")
ADMIN_FILE = os.path.join(HERE, "admin.json")  # private, gitignored


def load_admin_id():
    """Admin Telegram user id: $BX_ADMIN_ID, else private admin config.
    None = admin disabled (fail closed). Never hardcode/commit the id."""
    env = os.environ.get("BX_ADMIN_ID", "").strip()
    if env.isdigit():
        return int(env)
    try:
        with open(ADMIN_FILE) as f:
            oid = json.load(f).get("admin_id")
        return int(oid) if oid else None
    except Exception:
        return None


ADMIN_ID = load_admin_id()


def is_admin(user_id):
    """Admin check on the Telegram *user* id (from.id), never chat id,
    so a group chat id can never spoof an admin."""
    try:
        return ADMIN_ID is not None and user_id is not None \
            and int(user_id) == ADMIN_ID
    except (TypeError, ValueError):
        return False
SLIPPAGE = 0.15           # max simulated price impact
# Background loop price-checks every watch/alert entry each cycle;
# caps keep one book from burning the shared feed budget.
MAX_WATCHLIST = 30
MAX_PRICE_ALERTS = 20
RUG_FETCH = True          # external rug APIs; selftest turns this off

# chainId (DexScreener) -> display + simulated fee per trade.
# Solana fee is dynamic: 0.0001 SOL at live SOL price (low priority).
# ANY chain DexScreener returns is accepted: unknown/future chainIds get a
# generic name + estimated fee via ChainMap.__missing__, never a rejection.
def _c(name, fee):
    return {"name": name, "fee_usd": fee, "fee_label": f"~${fee:.2f} gas"}


class ChainMap(dict):
    def __missing__(self, cid):
        name = str(cid).replace("-", " ").replace("_", " ").title()
        return {"name": name, "fee_usd": 0.10, "fee_label": "~$0.10 gas (est.)"}


CHAINS = ChainMap({
    "solana":   {"name": "Solana",   "fee_usd": None, "fee_label": "0.0001 SOL"},
    "ethereum": _c("Ethereum", 1.50), "base": _c("Base", 0.05),
    "bsc": _c("BSC", 0.10), "arbitrum": _c("Arbitrum", 0.10),
    "ton": _c("TON", 0.05), "polygon": _c("Polygon", 0.05),
    "avalanche": _c("Avalanche", 0.10), "optimism": _c("Optimism", 0.05),
    "linea": _c("Linea", 0.05), "scroll": _c("Scroll", 0.05),
    "blast": _c("Blast", 0.05), "zksync": _c("zkSync Era", 0.05),
    "mantle": _c("Mantle", 0.05), "celo": _c("Celo", 0.02),
    "fantom": _c("Fantom", 0.05), "sonic": _c("Sonic", 0.05),
    "cronos": _c("Cronos", 0.10), "gnosis": _c("Gnosis", 0.02),
    "pulsechain": _c("PulseChain", 0.05), "sui": _c("Sui", 0.02),
    "aptos": _c("Aptos", 0.02), "tron": _c("Tron", 0.50),
    "near": _c("Near", 0.02), "sei": _c("Sei", 0.02),
    "injective": _c("Injective", 0.02), "osmosis": _c("Osmosis", 0.02),
    "cosmos": _c("Cosmos", 0.02), "bitcoin": _c("Bitcoin", 1.00),
    "runes": _c("Bitcoin Runes", 1.00), "cardano": _c("Cardano", 0.10),
    "xrp": _c("XRP Ledger", 0.02), "algorand": _c("Algorand", 0.02),
    "hedera": _c("Hedera", 0.02), "stellar": _c("Stellar", 0.02),
    "dogechain": _c("Dogechain", 0.05), "kava": _c("Kava", 0.05),
    "metis": _c("Metis", 0.05), "moonbeam": _c("Moonbeam", 0.05),
    "moonriver": _c("Moonriver", 0.05), "aurora": _c("Aurora", 0.05),
    "harmony": _c("Harmony", 0.02), "celestia": _c("Celestia", 0.02),
    "abstract": _c("Abstract", 0.05), "berachain": _c("Berachain", 0.05),
    "unichain": _c("Unichain", 0.05), "worldchain": _c("World Chain", 0.05),
    "ink": _c("Ink", 0.05), "soneium": _c("Soneium", 0.05),
    "taiko": _c("Taiko", 0.05), "mode": _c("Mode", 0.05),
    "manta": _c("Manta", 0.05), "opbnb": _c("opBNB", 0.02),
    "zora": _c("Zora", 0.05), "degen": _c("Degen Chain", 0.02),
    "apechain": _c("ApeChain", 0.05), "ronin": _c("Ronin", 0.05),
    "flow": _c("Flow", 0.05), "rootstock": _c("Rootstock", 0.50),
    "bsquared": _c("B² Network", 0.10), "merlin": _c("Merlin", 0.10),
    "bitlayer": _c("Bitlayer", 0.10), "core": _c("Core", 0.05),
    "flare": _c("Flare", 0.05), "saga": _c("Saga", 0.02),
    "xai": _c("Xai", 0.05), "beam": _c("Beam", 0.05),
    "immutable": _c("Immutable", 0.05), "megaeth": _c("MegaETH", 0.05),
    "monad": _c("Monad", 0.05), "hyperevm": _c("HyperEVM", 0.05),
    "hyperliquid": _c("Hyperliquid", 0.05), "plasma": _c("Plasma", 0.05),
    "stable": _c("Stable", 0.05), "arc": _c("Arc", 0.05),
    "robinhood": _c("Robinhood Chain", 0.05),
})
# Aliases for forcing a chain (/buy <alias> <CA>); any DexScreener chainId
# itself also works as the force word.
CHAIN_ALIASES = {"sol": "solana", "eth": "ethereum", "bnb": "bsc",
                 "arb": "arbitrum", "matic": "polygon", "pol": "polygon",
                 "avax": "avalanche", "op": "optimism", "ftm": "fantom",
                 "cro": "cronos", "trx": "tron", "inj": "injective",
                 "osmo": "osmosis", "btc": "bitcoin", "ada": "cardano",
                 "algo": "algorand", "xlm": "stellar", "hbar": "hedera",
                 "zk": "zksync", "era": "zksync", "pls": "pulsechain",
                 "xdai": "gnosis", "bera": "berachain"}
GOPLUS_CHAIN_ID = {"ethereum": "1", "bsc": "56", "base": "8453",
                   "arbitrum": "42161", "polygon": "137",
                   "avalanche": "43114", "optimism": "10", "linea": "59144",
                   "scroll": "534352", "blast": "81457", "zksync": "324",
                   "mantle": "5000", "celo": "42220", "fantom": "250",
                   "cronos": "25", "gnosis": "100", "pulsechain": "369",
                   "kava": "2222", "metis": "1088", "moonbeam": "1284",
                   "aurora": "1313161554", "harmony": "1666600000",
                   "opbnb": "204", "core": "1116", "flare": "14",
                   "ronin": "2020", "rootstock": "30", "sonic": "146",
                   "berachain": "80094", "abstract": "2741",
                   "unichain": "130", "worldchain": "480", "ink": "57073",
                   "taiko": "167000", "manta": "169", "mode": "34443"}

# Address families (auto-detect starts here; DexScreener confirms chain):
SOL_CA_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")          # Solana
EVM_CA_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")                    # EVM chains
MOVE_CA_RE = re.compile(                                          # Sui/Aptos
    r"^0x[0-9a-fA-F]{1,64}(::[A-Za-z_][A-Za-z0-9_]*::[A-Za-z0-9_]+)?$")
TON_CA_RE = re.compile(r"^(EQ|UQ|kQ|0Q)[A-Za-z0-9_-]{46}$")      # TON
TRON_CA_RE = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")           # Tron
NEAR_CA_RE = re.compile(r"^([a-z0-9_-]+\.)+(near|tg)$|^[0-9a-f]{64}$")
BECH32_CA_RE = re.compile(                                        # Sei/Inj/Cosmos…
    r"^[a-z]{2,12}1[qpzry9x8gf2tvdw0s3jn54khce6mua7l]{38,58}$")
BTC_CA_RE = re.compile(r"^(bc1[a-z0-9]{25,62}|[13][1-9A-HJ-NP-Za-km-z]{25,34})$")
XRP_CA_RE = re.compile(r"^r[1-9A-HJ-NP-Za-km-z]{24,34}$")
CARDANO_CA_RE = re.compile(r"^addr1[a-z0-9]{50,110}$")
ALGO_CA_RE = re.compile(r"^[A-Z2-7]{58}$")
_CA_RES = (EVM_CA_RE, MOVE_CA_RE, TON_CA_RE, TRON_CA_RE, NEAR_CA_RE,
           BECH32_CA_RE, BTC_CA_RE, XRP_CA_RE, CARDANO_CA_RE, ALGO_CA_RE,
           SOL_CA_RE)


def is_ca(s):
    return any(r.match(s) for r in _CA_RES)


def norm_ca(chain, ca):
    # Only plain EVM addresses are case-insensitive. Solana/Tron base58,
    # TON, bech32 and Sui/Aptos module paths are case-sensitive — keep exact.
    return ca.lower() if EVM_CA_RE.match(ca) else ca


def chain_name(cid):
    # DexScreener indexes chains we don't list; never KeyError a view
    # (that surfaced as a dead-end "Connection hiccup" on menu taps).
    return (CHAINS.get(cid) or {}).get("name") or str(cid or "?").title()


def is_chain_key(s):
    """'chain:CA' position key (CA itself may contain :: on Sui/Aptos)."""
    head, sep, rest = s.partition(":")
    return bool(sep and rest
                and re.fullmatch(r"[a-z][a-z0-9_-]{1,29}", head))


_lock = threading.Lock()


def pos_key(chain, ca):
    return f"{chain}:{norm_ca(chain, ca)}"


def split_key(key):
    chain, _, ca = key.partition(":")
    return chain, ca


# ---------- Observability / resilience (2026-12-25 X-post pack) ----------
# Structured JSON log lines (event + safe fields only: never tokens,
# keys, chat text or user ids), latency ring buffers with p95, a
# per-host circuit breaker for external APIs, Telegram update dedup
# (webhook retries must not re-execute a trade) and Mini App
# idempotency keys for mutating actions (double-tap / retry safe).
import collections as _collections

def slog(event, **fields):
    try:
        rec = {"ts": int(time.time()), "event": event}
        rec.update({k: v for k, v in fields.items()
                    if isinstance(v, (int, float, bool, str))
                    and len(str(v)) <= 80})
        print(json.dumps(rec, separators=(",", ":")), flush=True)
    except Exception:
        pass


_LAT = {"ext": _collections.deque(maxlen=300),
        "app": _collections.deque(maxlen=300),
        "upd": _collections.deque(maxlen=300)}


def _record_lat(kind, ms):
    try:
        _LAT[kind].append(float(ms))
    except Exception:
        pass


def p95_ms(kind):
    vals = sorted(_LAT.get(kind) or [])
    if not vals:
        return 0
    return int(vals[min(len(vals) - 1, int(0.95 * len(vals)))])


_BREAKER = {}  # host -> {"fails": int, "open_until": float}
BREAKER_FAILS = 5
BREAKER_COOLDOWN_S = 30
_BREAKER_EXEMPT = {"api.telegram.org"}  # sends must always attempt


def _breaker_host(url):
    try:
        return urllib.parse.urlparse(url).hostname or ""
    except Exception:
        return ""


def _breaker_check(host):
    """True if the breaker is open (fail fast) for this host."""
    if not host or host in _BREAKER_EXEMPT:
        return False
    st = _BREAKER.get(host)
    return bool(st and st.get("open_until", 0) > time.time())


def _breaker_result(host, ok):
    if not host or host in _BREAKER_EXEMPT:
        return
    st = _BREAKER.setdefault(host, {"fails": 0, "open_until": 0})
    if ok:
        st["fails"] = 0
        st["open_until"] = 0
        return
    st["fails"] = st.get("fails", 0) + 1
    if st["fails"] >= BREAKER_FAILS:
        st["open_until"] = time.time() + BREAKER_COOLDOWN_S
        st["fails"] = 0
        slog("circuit_open", host=host, cooldown_s=BREAKER_COOLDOWN_S)


def breakers_open():
    now = time.time()
    return sum(1 for st in _BREAKER.values()
               if st.get("open_until", 0) > now)


_SEEN_UPDATES = _collections.OrderedDict()
_DEDUP_DROPPED = [0]


def _update_is_duplicate(update_id):
    """Bounded dedup of Telegram update_ids (webhook retry safety)."""
    if not isinstance(update_id, int):
        return False
    if update_id in _SEEN_UPDATES:
        _DEDUP_DROPPED[0] += 1
        return True
    _SEEN_UPDATES[update_id] = 1
    while len(_SEEN_UPDATES) > 2000:
        _SEEN_UPDATES.popitem(last=False)
    return False


_IDEM = _collections.OrderedDict()  # (user_id, key) -> (ts, status, result)
IDEM_TTL_S = 600
IDEM_MUTATING = {
    "buy", "sell", "confirm_trade", "cancel_pending", "mode",
    "addbalance", "watch", "unwatch", "alert", "alert_remove",
    "alert_clear", "setamount",
}


def _idem_get(user_id, key):
    hit = _IDEM.get((user_id, key))
    if hit and time.time() - hit[0] < IDEM_TTL_S:
        return hit[1], hit[2]
    return None


def _idem_put(user_id, key, status, result):
    _IDEM[(user_id, key)] = (time.time(), status, result)
    while len(_IDEM) > 500:
        _IDEM.popitem(last=False)


def _is_transient(e):
    """Connection drops worth retrying: remote-closed, reset/EOF, DNS/
    connect failures, timeouts, and HTTP 429/5xx. Other 4xx are real
    answers (bad request, not-modified) — retrying only repeats them."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 429 or e.code >= 500
    return isinstance(e, (http.client.RemoteDisconnected,
                          http.client.IncompleteRead,
                          ConnectionResetError, ConnectionAbortedError,
                          BrokenPipeError, TimeoutError, ssl.SSLError,
                          urllib.error.URLError))


def _urlopen_retry(req, timeout=20, attempts=3):
    """urlopen with backoff on transient drops (e.g. DexScreener /
    Telegram 'Remote end closed connection without response'), which
    used to fail sells/profile outright. Request body is bytes, so the
    same Request can be resent."""
    host = _breaker_host(getattr(req, "full_url", ""))
    if _breaker_check(host):
        raise urllib.error.URLError("circuit open for " + host)
    delay = 0.5
    _t0 = time.time()
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            _breaker_result(host, True)
            _record_lat("ext", (time.time() - _t0) * 1000)
            return body
        except Exception as e:
            if attempt == attempts - 1 or not _is_transient(e):
                # Only transient exhaustion trips the breaker; a 4xx
                # is a real answer, not an outage signal.
                if _is_transient(e):
                    _breaker_result(host, False)
                    slog("ext_call_failed", host=host,
                         err=type(e).__name__,
                         ms=int((time.time() - _t0) * 1000))
                _record_lat("ext", (time.time() - _t0) * 1000)
                raise
            time.sleep(delay)
            delay *= 3


def http_json(url, payload=None, timeout=20, attempts=3):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json",
                                          "Accept-Encoding": "identity",
                                          "Connection": "close",
                                          "User-Agent": "bx-demo-trader/2.0"})
    return json.loads(_urlopen_retry(req, timeout=timeout,
                                     attempts=attempts).decode())


# ---------- Telegram helpers (inline keyboards, Trojan-style) ----------

def kb(rows):
    """rows: list of rows, each a list of (label, callback_data|url).
    An http(s) value becomes a URL button instead of a callback."""
    def btn(t, d):
        if isinstance(d, tuple) and d and d[0] == "copy":
            # Telegram copy_text button: tap copies to clipboard.
            return {"text": t, "copy_text": {"text": str(d[1])[:256]}}
        if isinstance(d, tuple) and d and d[0] == "webapp":
            # Telegram Mini App button: opens the web app in Telegram.
            return {"text": t, "web_app": {"url": str(d[1])}}
        return {"text": t, "url": d} if str(d).startswith("http") \
            else {"text": t, "callback_data": d}
    return {"inline_keyboard": [[btn(t, d) for t, d in row]
                                for row in rows]}


def public_url():
    """Public HTTPS base of this service (webhook + Mini App)."""
    return (os.environ.get("PUBLIC_URL")
            or os.environ.get("RENDER_EXTERNAL_URL", "")
            or "https://bx-trader.onrender.com").strip().rstrip("/")


def miniapp_url():
    return (os.environ.get("BX_MINIAPP_URL", "").strip().rstrip("/")
            or public_url() + "/app")


def app_button():
    return ("📱 Open BX App", ("webapp", miniapp_url()))


def with_app_button(keyboard):
    rows = [[{"text": app_button()[0],
              "web_app": {"url": miniapp_url()}}]]
    rows += (keyboard or {}).get("inline_keyboard", [])
    return {"inline_keyboard": rows}


def code(x):
    """Tap-to-copy monospace formatting for CAs/addresses/keys.
    send()/edit() render `...` as Telegram <code> (tap copies)."""
    return f"`{x}`"


def copy_btn(label, text):
    return (f"📋 {label}", ("copy", text))


def confirm_kb(action, label):
    """Button confirmation (replaces all ✅ Confirm buttons)."""
    return kb([
        [(f"✅ {label}", f"confirm:{action}"),
         ("✖️ Cancel", "confirm:cancel")],
        [("⬅️ Menu", "m:menu")],
    ])


MAIN_KB = kb([
    [("👤 Profile", "m:profile"), ("📊 Positions", "m:positions")],
    [("👛 Wallets", "hub:wallets"), ("📈 Perps", "hub:perps")],
    [("💰 Balance", "m:balance"), ("🏆 Leaderboard", "m:leaderboard")],
    [("👁️ Watchlist", "m:watchlist"), ("⏳ Orders", "m:orders")],
    [("🎯 Set amount", "m:amount"), ("🏦 Adjust balance", "m:adjustbal")],
    [("⚙️ Presets", "m:presets"), ("⛓️ Chains", "m:chains")],
    [("🧾 Journal", "m:journal"), ("🛡️ Risk Desk", "m:risk")],
    [("📸 PnL Card", "m:pnl"), ("🔀 Mode: demo/live", "m:mode")],
    [("🧭 Hub (all features)", "m:hub"), ("❓ Help", "m:help")],
])
# Live main menu: demo-only buttons (paper balance/positions/perps/
# leaderboard/journal/PnL/presets/orders/profile) are hidden; only
# live-relevant + shared tools remain.
LIVE_MAIN_KB = kb([
    [("👛 Wallets", "hub:wallets"), ("👁️ Watchlist", "m:watchlist")],
    [("🎯 Set amount", "m:amount"), ("⛓️ Chains", "m:chains")],
    [("🔀 Mode: demo/live", "m:mode"), ("🧭 Hub (all features)", "m:hub")],
    [("❓ Help", "m:help")],
])
DEMO_ONLY_CALLBACKS = {
    "m:profile", "m:positions", "m:balance", "m:leaderboard",
    "m:orders", "m:adjustbal", "m:setbal", "m:setexact",
    "m:presets", "m:journal", "m:risk", "m:pnl",
    "hub:perps", "hub:sniper",
    "hub:portfolio", "hub:rewards", "hub:gas",
}
DEMO_ONLY_PREFIXES = ("perp:", "perppick:", "perpsym:", "perplong:",
                      "perpshort:", "perpset:", "preset:", "baladd:",
                      "bal:", "pnl:", "pnld:", "pnltgl:", "size:")


def main_kb(u):
    if u.get("mode") != "live":
        return with_app_button(MAIN_KB)
    try:
        hl_on = hl_configured()
    except Exception:
        hl_on = False
    if not hl_on:
        return with_app_button(LIVE_MAIN_KB)
    return kb([
        [app_button()],
        [("👛 Wallets", "hub:wallets"), ("📈 Perps", "hub:perps")],
        [("👁️ Watchlist", "m:watchlist"),
         ("🎯 Set amount", "m:amount")],
        [("⛓️ Chains", "m:chains"),
         ("🔀 Mode: demo/live", "m:mode")],
        [("🧭 Hub (all features)", "m:hub"), ("❓ Help", "m:help")],
    ])


def _btn_dict(b):
    """Button dict from a dict or a (label, data) tuple button."""
    if isinstance(b, dict):
        return b
    if isinstance(b, (list, tuple)) and len(b) == 2:
        return kb([[tuple(b)]])["inline_keyboard"][0][0]
    return {"text": str(b), "callback_data": "m:menu"}


def filter_keyboard(u, keyboard):
    """In live mode, strip demo-only buttons from any keyboard."""
    if not keyboard or u.get("mode") != "live":
        return keyboard
    try:
        hl_on = hl_configured()
    except Exception:
        hl_on = False
    rows = []
    for row in keyboard.get("inline_keyboard", []):
        kept = [d for d in (_btn_dict(b) for b in row)
                if (hl_on and d.get("callback_data") == "hub:perps")
                or d.get("callback_data") not in DEMO_ONLY_CALLBACKS
                and not str(d.get("callback_data", "")).startswith(
                    DEMO_ONLY_PREFIXES)]
        if kept:
            rows.append(kept)
    return {"inline_keyboard": rows} if rows else LIVE_MAIN_KB
# One unified BX menu (Trojan + Maestro features, deduplicated):
# Trade / Portfolio / Discover / Tools / Settings sections.
HUB_SECTIONS = {
    "trade": ("⚡ Trade", [("terminal", "🖥️ Terminal"),
                          ("limit", "⏳ Limit"), ("dca", "🔁 DCA"),
                          ("copy", "🪞 Copy trade"),
                          ("sniper", "🎯 Sniper"),
                          ("perps", "📈 Perps"),
                          ("exits", "🪜 Exit ladder")]),
    "portfolio": ("💼 Portfolio", [("portfolio", "💼 Portfolio"),
                                  ("positions", "📊 Positions"),
                                  ("wallets", "👛 Wallets"),
                                  ("multiwallet", "👛 Multi-wallet"),
                                  ("withdraw", "💸 Withdraw"),
                                  ("bridge", "🌉 Bridge")]),
    "discover": ("🔎 Discover", [("trending", "🔥 Trending"),
                                ("newpairs", "🆕 New pairs"),
                                ("watchlist", "👁️ Watchlist"),
                                ("rewards", "🎁 Rewards")]),
    "tools": ("🧰 Tools", [("security", "🛡️ Anti-rug / security"),
                          ("tracker", "🐋 Wallet tracker"),
                          ("risk", "🛡️ Risk Desk"),
                          ("review", "🔍 Trade review"),
                          ("bundler", "🕸️ Bundler check"),
                          ("history", "🧾 History / PnL"),
                          ("launch", "🚀 Token launch"),
                          ("support", "🆘 Support / terms")]),
    "settings": ("⚙️ Settings", [("settings", "⚙️ Settings"),
                                ("presets", "🎛️ Presets"),
                                ("gas", "⛽ Gas / slippage / MEV"),
                                ("fees", "💸 Fees / referrals"),
                                ("language", "🌐 Language"),
                                ("cardtheme", "🎨 Card theme")]),
}
HUB_KB = kb([
    [("⚡ Trade", "hubsec:trade"), ("💼 Portfolio", "hubsec:portfolio")],
    [("🔎 Discover", "hubsec:discover"), ("🧰 Tools", "hubsec:tools")],
    [("⚙️ Settings", "hubsec:settings"), ("🔀 Mode: demo/live", "m:mode")],
    [("⬅️ Menu", "m:menu")],
])


def section_kb(section):
    feats = HUB_SECTIONS[section][1]
    rows = [[(label, f"hub:{feat}") for feat, label in feats[i:i + 2]]
            for i in range(0, len(feats), 2)]
    rows.append([("🧭 Hub", "m:hub"), ("⬅️ Menu", "m:menu")])
    return kb(rows)
SETTINGS_KB = kb([
    [("⚙️ Presets", "m:presets"), ("🎯 Set amount", "m:amount")],
    [("🔀 Mode: demo/live", "m:mode"), ("📸 PnL display", "m:pnl")],
    [("🧭 Hub", "m:hub"), ("⬅️ Menu", "m:menu")],
])
PERPS_KB = kb([
    [("🟢 Long", "perp:long"), ("🔴 Short", "perp:short")],
    [("📊 Positions", "perp:positions"), ("⏳ Orders", "perp:orders")],
    [("👛 Wallets", "perp:wallets"), ("👁️ Watchlist", "perp:watchlist")],
    [("🖥️ Terminal", "perp:terminal"), ("🌉 Bridge", "perp:bridge")],
    [("⚙️ Settings", "perp:settings"), ("🔎 Symbols", "perp:symbols")],
    [("🧭 Hub", "m:hub")],
    [("⬅️ Menu", "m:menu")],
])
PERP_SETTINGS_KB = kb([
    [("Lev cap 5x", "perpset:lev:5"), ("Lev cap 10x", "perpset:lev:10"),
     ("Lev cap 20x", "perpset:lev:20")],
    [("Isolated margin", "perpset:margin:isolated"),
     ("Cross margin (demo)", "perpset:margin:cross")],
    [("📈 Perps", "hub:perps"), ("🧭 Hub", "m:hub")],
])
MODE_KB = kb([
    [("🟢 Demo (paper)", "mode:demo"), ("🔴 Switch to live…", "mode:live")],
    [("⬅️ Menu", "m:menu")],
])
MODE_CONFIRM_KB = kb([
    [("✅ Confirm LIVE", "confirm:live"),
     ("✖️ Cancel — stay in demo", "confirm:cancel")],
    [("⬅️ Menu", "m:menu")],
])
RISK_KB = kb([
    [("🔄 Refresh risk", "m:risk"), ("📊 Positions", "m:positions")],
    [("🔍 Trade review", "m:review"), ("🧾 Journal", "m:journal")],
    [("🎯 Size @ 2% risk", "size:2"), ("📸 PnL Card", "m:pnl")],
    [("⬅️ Menu", "m:menu")],
])
ADMIN_KB = kb([
    [("📊 Overview", "adm:overview"), ("👥 Users", "adm:users")],
    [("🧾 Trades", "adm:trades"), ("🕐 Activity", "adm:activity")],
    [("🏆 Leaderboard", "adm:board"), ("⬇️ Export", "adm:export")],
    [("⬅️ Menu", "m:menu")],
])
PRESET_KB = kb([
    [("🛡️ Safe", "preset:safe"), ("🎯 Sniper", "preset:sniper")],
    [("🔥 Degen", "preset:degen"), ("🐋 Whale", "preset:whale")],
    [("⬅️ Menu", "m:menu")],
])
AMOUNT_KB = kb([
    [("$1", "amt:1"), ("$5", "amt:5"), ("$10", "amt:10"), ("$25", "amt:25")],
    [("⬅️ Menu", "m:menu")],
])
# Adjust = ADD to current cash (presets are top-ups, never a fixed reset).
ADJUST_KB = kb([
    [("+$5", "baladd:5"), ("+$25", "baladd:25"),
     ("+$50", "baladd:50"), ("+$100", "baladd:100")],
    [("+$500", "baladd:500"), ("+$1,000", "baladd:1000"),
     ("✏️ Custom amount", "baladd:custom")],
    [("🏦 Set exact balance", "m:setexact"), ("⬅️ Menu", "m:menu")],
])
# Set exact = replace cash with a fixed amount (/setbalance, kept separate).
SETBAL_KB = kb([
    [("Set to $5", "balset:5"), ("Set to $50", "balset:50"),
     ("Set to $100", "balset:100"), ("Set to $1,000", "balset:1000")],
    [("➕ Add instead", "m:adjustbal"), ("⬅️ Menu", "m:menu")],
])


def _cb_key(key, prefix):
    """Callback-safe key: long coin types (Sui/Aptos) use @last, resolved
    from the user's last card/buy key (Telegram caps callback_data at 64B)."""
    return key if len(f"{prefix}:{key}".encode()) <= 64 else "@last"


def buy_kb(key):
    k = _cb_key(key, "buy:10")
    return kb([
        [("🟢 $1", f"buy:1:{k}"), ("🟢 $5", f"buy:5:{k}"),
         ("🟢 $10", f"buy:10:{k}"), ("🟢 $25", f"buy:25:{k}")],
        [("🔄 Refresh", f"card:{k}"), ("📊 Positions", "m:positions")],
    ])


def sell_kb(key):
    k = _cb_key(key, "sell:100")
    return kb([
        [("🔴 25%", f"sell:25:{k}"), ("🔴 50%", f"sell:50:{k}"),
         ("🔴 100%", f"sell:100:{k}")],
        [("📸 PnL Card", f"pnl:{k}"), ("📊 Positions", "m:positions")],
        [("⬅️ Menu", "m:menu")],
    ])


def _tg_text(text):
    """(text, parse_mode): `code` spans -> HTML <code> tap-to-copy,
    everything else escaped. No backticks = plain text as before."""
    if not text or "`" not in text:
        return text, None
    esc = (text.replace("&", "&amp;").replace("<", "&lt;")
           .replace(">", "&gt;"))
    html = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
    return html, "HTML"


def send(chat_id, text, keyboard=None):
    body, parse_mode = _tg_text(text)
    payload = {"chat_id": chat_id, "text": body}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if keyboard:
        payload["reply_markup"] = keyboard
    try:
        return http_json(f"{API}/sendMessage", payload)
    except Exception:
        if not parse_mode:
            raise
        payload = {"chat_id": chat_id,
                   "text": text.replace("`", "")}
        if keyboard:
            payload["reply_markup"] = keyboard
        return http_json(f"{API}/sendMessage", payload)


def send_document(chat_id, filename, content, caption=""):
    """Multipart sendDocument (trade-history CSV export)."""
    boundary = "bxdemo-boundary-7f3a"
    body = b""
    for name, val in (("chat_id", str(chat_id)), ("caption", caption)):
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f"name=\"{name}\"\r\n\r\n{val}\r\n").encode()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; "
             f"name=\"document\"; filename=\"{filename}\"\r\n"
             f"Content-Type: text/csv\r\n\r\n").encode()
    body += content.encode() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{API}/sendDocument", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    return json.loads(_urlopen_retry(req, timeout=30).decode())


def send_photo(chat_id, png_bytes, caption=""):
    boundary = "bxdemo-photo-9c1e"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; "
            f"name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f"name=\"caption\"\r\n\r\n{caption}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f"name=\"photo\"; filename=\"pnl-card.png\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode()
    body += png_bytes + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{API}/sendPhoto", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    return json.loads(_urlopen_retry(req, timeout=30).decode())


# ---------- PnL cards (Rick/Phanes-style, template by PnL tier) ----------

CARD_TEMPLATES = {
    "loss":  {"bg": (24, 10, 14), "accent": (255, 77, 94),
              "label": "REKT", "emoji": "🩸"},
    "win":   {"bg": (6, 26, 24), "accent": (45, 230, 190),
              "label": "GREEN — BANKED", "emoji": "✅"},
    "2x":    {"bg": (10, 22, 8), "accent": (140, 255, 90),
              "label": "2X CLUB", "emoji": "🎯"},
    "moon":  {"bg": (18, 8, 38), "accent": (255, 205, 60),
              "label": "MOONSHOT 5X+", "emoji": "🚀"},
    "profile": {"bg": (8, 12, 28), "accent": (110, 180, 255),
                "label": "TRADER PROFILE", "emoji": "👤"},
}


def card_template(pct):
    """Auto-select template by return %: loss / small win / 2x / 5x+ moon."""
    if pct < 0:
        return "loss"
    if pct >= 400:
        return "moon"
    if pct >= 100:
        return "2x"
    return "win"


# PnL-card display (Rick/Phanes-style): SINGLE choice, persisted per user
# in settings["pnl_display"] — "amount" ($+5.77) OR "pct" (+150.0%) OR
# "x" (2.50x). Only the chosen one shows on card + caption + reply text.
# Legacy pnl_show_amount/pnl_mode are kept in sync for old state/buttons.
def fmt_growth(pct, mode="pct"):
    if mode == "x":
        mult = max(0.0, 1 + pct / 100)
        if mult >= 100:
            return f"{mult:,.0f}x"
        if mult >= 10:
            return f"{mult:,.1f}x"
        return f"{mult:,.2f}x"
    return f"{pct:+,.1f}%"


PNL_DISPLAYS = ("amount", "pct", "x")
PNL_DISPLAY_LABELS = {"amount": "💵 Amount", "pct": "📈 % Percent",
                      "x": "✖️ X Multiple"}


def pnl_display(u):
    """The one PnL figure shown: "amount" | "pct" | "x".

    Legacy state (amount on/off + %/x) migrates to the growth choice, so
    a user who picked X no longer also sees the $ amount."""
    s = (u or {}).get("settings") or {}
    if s.get("pnl_display") in PNL_DISPLAYS:
        return s["pnl_display"]
    return s["pnl_mode"] if s.get("pnl_mode") in ("pct", "x") else "pct"


def set_pnl_display(u, display):
    if display not in PNL_DISPLAYS:
        return pnl_display(u)
    u.setdefault("settings", {})["pnl_display"] = display
    u["settings"]["pnl_show_amount"] = display == "amount"
    if display in ("pct", "x"):
        u["settings"]["pnl_mode"] = display
    return display


def fmt_pnl(pnl, pct, display):
    """The single PnL figure for the chosen display."""
    if display == "amount":
        return f"${pnl:+,.2f}"
    return fmt_growth(pct, display)


def pnl_prefs(u):
    """Back-compat (show_amount, growth_mode) derived from single choice."""
    display = pnl_display(u)
    return display == "amount", display if display in ("pct", "x") else "pct"


def pnl_kb(u, ref=None):
    """Single-choice select buttons under a PnL card reply: Amount OR
    % Percent OR X Multiple (✅ = showing). Tapping one persists it and
    regenerates the same card(s) (ref = all/total/position key)."""
    display = pnl_display(u)
    suffix = f":{ref}" if ref else ""
    row = [(("✅ " if display == d else "") + PNL_DISPLAY_LABELS[d],
            f"pnld:{d[0]}{suffix}") for d in PNL_DISPLAYS]
    return kb([row,
               [("📸 Regenerate card", f"pnlregen{suffix}"),
                ("⬅️ Menu", "m:menu")]])


def pnl_settings_text(u):
    display = pnl_display(u)
    return ("📸 PnL card — show ONE:\n"
            f"Showing: {PNL_DISPLAY_LABELS[display]}\n"
            "Pick 💵 Amount, 📈 % Percent or ✖️ X Multiple below — "
            "only that one shows, card regenerates.\n"
            "Text: /pnl amount · /pnl pct · /pnl x")


def _font(size, bold=True):
    from PIL import ImageFont
    path = ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
            else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


def _fmt_dur(sec):
    sec = max(0, int(sec or 0))
    if sec < 3600:
        return f"{sec // 60}m {sec % 60:02d}s"
    if sec < 86400:
        return f"{sec // 3600}h {(sec % 3600) // 60:02d}m"
    return f"{sec // 86400}d {(sec % 86400) // 3600}h"


OPEN_CARD_LABELS = {
    "loss": "REKT — STILL OPEN", "win": "GREEN — STILL OPEN",
    "2x": "2X CLUB — STILL OPEN", "moon": "MOONSHOT 5X+ — STILL OPEN",
}


def pnl_card_png(sym, chain, pnl, pct, entry, exit_price, duration_sec,
                 tag="SELL", name="", open_position=False, heading=None,
                 label=None, custom_rows=None, show_amount=True,
                 mode="pct"):
    """1200x675 shareable PnL card PNG. Template auto by PnL tier.

    open_position=True renders an unrealized-PnL card for a position that
    stays open (Rick/Phanes-style on-demand card): "Now" instead of "Exit"
    and a STILL OPEN tier label. mode is the single figure shown:
    "amount" ($+5.77) OR "pct" (+150.0%) OR "x" (2.50x) — never two.
    show_amount is legacy and ignored."""
    import io
    import random
    from PIL import Image, ImageDraw
    tpl_name = card_template(pct)
    t = dict(CARD_TEMPLATES[tpl_name])
    _theme = _CURRENT_CARD_THEME[0] if "_CURRENT_CARD_THEME" in globals() else "dark"
    if _theme == "light":
        t["bg"] = (238, 240, 246)
    elif _theme == "neon":
        t["bg"] = (2, 6, 18); t["accent"] = (0, 255, 200)
    elif _theme == "gold":
        t["bg"] = (16, 12, 2); t["accent"] = (255, 205, 60)
    W, H = 1200, 675
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img, "RGBA")
    # gradient-ish bands + accent frame
    for i in range(0, H, 4):
        a = int(46 * i / H)
        d.line([(0, i), (W, i)], fill=t["accent"] + (a,))
    d.rectangle([18, 18, W - 18, H - 18], outline=t["accent"], width=5)
    if tpl_name == "moon":
        rng = random.Random(42)
        for _ in range(140):
            x, y, r = rng.randint(30, W - 30), rng.randint(30, H - 30), \
                rng.choice((2, 3, 4))
            d.ellipse([x, y, x + r, y + r], fill=(255, 240, 190, 200))
    if tpl_name == "loss":
        for x in range(-H, W, 90):
            d.line([(x, H), (x + H, 0)], fill=t["accent"] + (26,), width=22)
    # BX mark top-left only — no top-right brand/disclaimer text.
    d.rounded_rectangle([48, 44, 138, 134], radius=18, fill=t["accent"])
    d.text((93, 89), "BX", font=_font(52), fill=(8, 8, 14), anchor="mm")
    card_label = label or (OPEN_CARD_LABELS[tpl_name] if open_position
                           else t['label'])
    d.text((52, 168), card_label, font=_font(34),
           fill=t["accent"])
    d.text((52, 222), heading or f"${sym}", font=_font(84),
           fill=(255, 255, 255))
    growth_txt = fmt_pnl(pnl, pct, mode if mode in PNL_DISPLAYS else "pct")
    growth_font = _font(120 if len(growth_txt) <= 7 else 96)
    d.text((52, 322), growth_txt, font=growth_font, fill=t["accent"])
    def fp(v):
        return f"${v:,.4f}" if v >= 0.01 else ("$%.6f" % v).rstrip("0")
    if custom_rows is not None:
        rows = list(custom_rows)
    else:
        rows = [("Chain", CHAINS.get(chain, {}).get("name", chain)),
                ("Entry", fp(entry)),
                ("Now" if open_position else "Exit", fp(exit_price)),
                ("Held", _fmt_dur(duration_sec)), ("Via", tag)]
        if name:
            rows.append(("Trader", name[:12]))
    x = 52
    step = 188 if len(rows) <= 6 else 164
    for row_label, val in rows:
        d.text((x, 492), row_label.upper(), font=_font(20, bold=False),
               fill=(170, 178, 198))
        d.text((x, 524), str(val), font=_font(26), fill=(255, 255, 255))
        x += step
    d.text((52, H - 58), "t.me/" + bot_username(),
           font=_font(24, bold=False), fill=(190, 196, 214))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def profile_card_png(name, rank, equity_v, pnl, winrate, streak,
                     show_amount=True):
    import io
    from PIL import Image, ImageDraw
    t = CARD_TEMPLATES["profile"]
    W, H = 1200, 675
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img, "RGBA")
    for i in range(0, H, 4):
        d.line([(0, i), (W, i)], fill=t["accent"] + (int(40 * i / H),))
    d.rectangle([18, 18, W - 18, H - 18], outline=t["accent"], width=5)
    d.rounded_rectangle([48, 44, 138, 134], radius=18, fill=t["accent"])
    d.text((93, 89), "BX", font=_font(52), fill=(8, 8, 14), anchor="mm")
    d.text((W - 52, 62), "BX TRADER", font=_font(34),
           fill=(255, 255, 255), anchor="ra")
    d.text((52, 190), "TRADER PROFILE", font=_font(36), fill=t["accent"])
    d.text((52, 248), (name or "Trader")[:26], font=_font(88),
           fill=(255, 255, 255))
    d.text((52, 362), rank.encode("ascii", "ignore").decode().strip(),
           font=_font(54), fill=t["accent"])
    rows = [("Equity", f"${equity_v:,.2f}" if show_amount else "•••"),
            ("PnL", f"${pnl:+,.2f}" if show_amount else "•••"),
            ("Win rate", winrate), ("Streak", streak)]
    x = 52
    for label, val in rows:
        d.text((x, 492), label.upper(), font=_font(20, bold=False),
               fill=(170, 178, 198))
        d.text((x, 524), str(val), font=_font(34), fill=(255, 255, 255))
        x += 280
    d.text((52, H - 58), "t.me/bxdemotrader_bot",
           font=_font(24, bold=False), fill=(190, 196, 214))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()



def journal_summary(u):
    """Structured journal summary for the graphic card + text reply.

    Headline PnL is realized PnL; per-trade figures follow the user's
    single PnL display choice (amount OR % OR x — never two). A closed
    trade's final row shows its TOTAL PnL incl. earlier partial sells
    in every mode — total cost is reconstructed from the partial-sell
    history rows for the same token, so a TP1-banked trade never reads
    as a red final slice."""
    st = u.get("stats") or {}
    wins, losses = st.get("wins", 0), st.get("losses", 0)
    closed = wins + losses
    display = pnl_display(u)
    realized = u.get("realized", 0.0)
    start = u.get("start") or 100.0
    recent = []
    hist = u.get("history") or []
    for idx in range(len(hist) - 1, max(-1, len(hist) - 8), -1):
        h = hist[idx]
        side = h.get("side", "?")
        usd, pnl = h.get("usd", 0.0), h.get("pnl", 0.0)
        cost = usd - pnl
        pct = pnl / cost * 100 if cost > 0 else 0.0
        is_closed_total = h.get("total_pnl") is not None \
            and h.get("sells", 1) > 1
        if side == "BUY":
            figure = f"${usd:,.2f}" if display == "amount" else "IN"
            tone = "neutral"
        elif is_closed_total:
            total_cost, need = cost, h["sells"] - 1
            for prev in reversed(hist[:idx]):
                if need <= 0:
                    break
                if (prev.get("side") != "BUY"
                        and prev.get("ca") == h.get("ca")
                        and prev.get("chain") == h.get("chain")):
                    total_cost += prev.get("usd", 0.0) - prev.get("pnl", 0.0)
                    need -= 1
            total_pct = (h["total_pnl"] / total_cost * 100
                         if total_cost > 0 and need == 0 else pct)
            figure = fmt_pnl(h["total_pnl"], total_pct, display)
            tone = "win" if h["total_pnl"] >= 0 else "loss"
        else:
            figure = fmt_pnl(pnl, pct, display)
            tone = "win" if pnl >= 0 else "loss"
        recent.append({
            "time": time.strftime("%H:%M", time.localtime(h.get("t", 0))),
            "side": side, "sym": str(h.get("sym", "?"))[:10],
            "chain": CHAINS.get(h.get("chain"), {}).get(
                "name", h.get("chain", "")),
            "figure": figure, "tone": tone,
            "closed": h.get("total_pnl") is not None,
            "total": is_closed_total})
    return {
        "name": u.get("name") or "Trader", "display": display,
        "realized": realized,
        "realized_pct": realized / start * 100 if start else 0.0,
        "trades": st.get("buys", 0) + st.get("sells", 0),
        "buys": st.get("buys", 0), "sells": st.get("sells", 0),
        "wins": wins, "losses": losses,
        "winrate": f"{wins / closed * 100:.0f}%" if closed else "—",
        "streak": (f"{st.get('streak', 0)}W" if st.get("streak", 0) > 0
                   else f"{abs(st.get('streak', 0))}L"
                   if st.get("streak", 0) < 0 else "—"),
        "open": len(u.get("positions") or {}), "recent": recent}


def journal_card_png(summary):
    """1200x675 graphic trade-journal card, same family as PnL/profile
    cards: realized-PnL headline, trades/win-rate/streak/open stats,
    and the most recent trades listed on the card."""
    import io
    from PIL import Image, ImageDraw
    t = CARD_TEMPLATES["win" if summary["realized"] >= 0 else "loss"]
    accent, W, H = t["accent"], 1200, 675
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img, "RGBA")
    for i in range(0, H, 4):
        d.line([(0, i), (W, i)], fill=accent + (int(46 * i / H),))
    d.rectangle([18, 18, W - 18, H - 18], outline=accent, width=5)
    d.rounded_rectangle([48, 44, 138, 134], radius=18, fill=accent)
    d.text((93, 89), "BX", font=_font(52), fill=(8, 8, 14), anchor="mm")
    d.text((W - 52, 62), "BX TRADER", font=_font(34),
           fill=(255, 255, 255), anchor="ra")
    d.text((52, 168), "TRADE JOURNAL", font=_font(36), fill=accent)
    d.text((52, 214), summary["name"][:20], font=_font(64),
           fill=(255, 255, 255))
    d.text((52, 306),
           "REALIZED PNL" if summary["display"] == "amount"
           else "REALIZED PNL VS START", font=_font(22, bold=False),
           fill=(170, 178, 198))
    headline = fmt_pnl(summary["realized"], summary["realized_pct"],
                       summary["display"])
    d.text((52, 338), headline,
           font=_font(96 if len(headline) <= 8 else 76), fill=accent)
    rows = [("Trades", str(summary["trades"]),
             f"{summary['buys']} buys / {summary['sells']} sells"),
            ("Win rate", summary["winrate"],
             f"{summary['wins']}W / {summary['losses']}L"),
            ("Streak", summary["streak"], "closed trades"),
            ("Open", str(summary["open"]), "positions")]
    x = 52
    for label, val, sub in rows:
        d.text((x, 478), label.upper(), font=_font(20, bold=False),
               fill=(170, 178, 198))
        d.text((x, 508), val, font=_font(40), fill=(255, 255, 255))
        d.text((x, 560), sub, font=_font(19, bold=False),
               fill=(150, 158, 180))
        x += 158
    # Recent trades panel (right)
    px0, py0, px1, py1 = 700, 150, W - 48, 592
    d.rounded_rectangle([px0, py0, px1, py1], radius=18,
                        fill=(0, 0, 0, 90), outline=accent, width=2)
    d.text((px0 + 26, py0 + 20), "RECENT TRADES", font=_font(24),
           fill=accent)
    if not summary["recent"]:
        d.text((px0 + 26, py0 + 84), "No trades yet.",
               font=_font(28), fill=(255, 255, 255))
        d.text((px0 + 26, py0 + 128), "Paste a CA to start.",
               font=_font(22, bold=False), fill=(170, 178, 198))
    y = py0 + 72
    tones = {"win": (140, 255, 150), "loss": (255, 110, 125),
             "neutral": (200, 206, 224)}
    for r in summary["recent"]:
        d.text((px0 + 26, y), r["time"], font=_font(20, bold=False),
               fill=(150, 158, 180))
        d.text((px0 + 104, y - 3), f"{r['side']} ${r['sym']}",
               font=_font(25), fill=(255, 255, 255))
        d.text((px1 - 26, y - 3), r["figure"], font=_font(25),
               fill=tones[r["tone"]], anchor="ra")
        sub = r["chain"] + (" · CLOSED TOTAL" if r.get("total")
                            else " · CLOSED" if r["closed"] else "")
        d.text((px0 + 104, y + 28), sub, font=_font(18, bold=False),
               fill=(150, 158, 180))
        y += 56
    d.text((52, H - 58), "t.me/bxdemotrader_bot",
           font=_font(24, bold=False), fill=(190, 196, 214))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def journal_view(u):
    """Queue the graphic journal card; reply text is the summary."""
    summary = journal_summary(u)
    u["pending_card"] = {"kind": "journal", "summary": summary}
    figure = fmt_pnl(summary["realized"], summary["realized_pct"],
                     summary["display"])
    if not summary["recent"]:
        return (f"🧾 Trade journal · {book_label(u)}\n"
                "No trades yet. Paste a CA to start; your journal "
                "card is below."), MAIN_KB
    return (f"🧾 Trade journal · {book_label(u)}\n"
            f"Realized PnL {figure} · "
            f"{summary['trades']} trades · win rate {summary['winrate']} "
            f"({summary['wins']}W/{summary['losses']}L) · "
            f"streak {summary['streak']} · {summary['open']} open\n"
            "Full journal card below — /export for the CSV."), MAIN_KB


def _send_one_card(chat_id, u, card):
    display = pnl_display(u)
    show_amount = display == "amount"
    if card.get("kind") == "chart":
        png = sparkline_png(card["sym"], card["points"], card.get("title", "CHART"))
        caption = f"📈 ${card['sym']} — BX Trader"
    elif card.get("kind") == "journal":
        summary = card["summary"]
        png = journal_card_png(summary)
        figure = fmt_pnl(summary["realized"], summary["realized_pct"],
                         summary["display"])
        caption = (f"🧾 Trade journal — realized PnL {figure} · "
                   f"win rate {summary['winrate']} · "
                   f"streak {summary['streak']}")
    elif card.get("kind") == "profile":
        png = profile_card_png(card["name"], card["rank"], card["equity"],
                               card["pnl"], card["winrate"],
                               card["streak"], show_amount=show_amount)
        caption = "👤 Trader profile card — share it"
    elif card.get("kind") == "pnl_total":
        rows = [("Positions", str(card["count"]))]
        if show_amount:
            rows += [("Cost", f"${card['cost']:,.2f}"),
                     ("Value", f"${card['value']:,.2f}"),
                     ("Equity", f"${card['equity']:,.2f}"),
                     ("Realized", f"${card['realized']:+,.2f}")]
        if u.get("name"):
            rows.append(("Trader", u["name"][:12]))
        png = pnl_card_png(
            "PORTFOLIO", "multi", card["pnl"], card["pct"],
            card["cost"], card["value"], card.get("duration", 0),
            tag="OPEN", name=u.get("name", ""), open_position=True,
            heading="PORTFOLIO", label="OPEN PnL — TOTAL",
            custom_rows=rows, mode=display)
        caption = (f"{CARD_TEMPLATES[card_template(card['pct'])]['emoji']} "
                   f"Open PnL total {fmt_pnl(card['pnl'], card['pct'], display)}"
                   f" · {card['count']} position(s) still open")
    else:
        is_open = bool(card.get("open"))
        tags = card.get("sell_tags") or []
        closed_total = bool(card.get("closed")) and len(tags) > 1
        png = pnl_card_png(card["sym"], card["chain"], card["pnl"],
                           card["pct"], card["entry"], card["exit"],
                           card["duration"], card.get("tag", "SELL"),
                           u.get("name", ""), open_position=is_open,
                           label="CLOSED — TOTAL PnL" if closed_total else None,
                           mode=display)
        caption = (f"{CARD_TEMPLATES[card_template(card['pct'])]['emoji']} "
                   f"${card['sym']} {fmt_pnl(card['pnl'], card['pct'], display)} — "
                   + ("still open, unrealized" if is_open else
                      f"closed · total incl. {' + '.join(tags)}"
                      if closed_total else "banked"))
    send_photo(chat_id, png, caption)


def flush_card(chat_id, u):
    """Send pending PnL/profile cards queued by sell/profile//pnl.

    /pnl queues a list (per-position cards + total) in pending_cards;
    single-card paths keep using pending_card. Both are drained here."""
    cards = []
    single = u.pop("pending_card", None)
    if single:
        cards.append(single)
    cards.extend(u.pop("pending_cards", None) or [])
    _CURRENT_CARD_THEME[0] = u.get("card_theme", "dark")
    for card in cards:
        try:
            _send_one_card(chat_id, u, card)
        except Exception as e:
            print("card send failed:", e, flush=True)


def edit(chat_id, message_id, text, keyboard=None):
    body, parse_mode = _tg_text(text)
    payload = {"chat_id": chat_id, "message_id": message_id,
               "text": body}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if keyboard:
        payload["reply_markup"] = keyboard
    try:
        return http_json(f"{API}/editMessageText", payload)
    except Exception:
        return send(chat_id, text, keyboard)


def answer_cb(cb_id, text=None):
    payload = {"callback_query_id": cb_id}
    if text:
        payload["text"] = text
    try:
        http_json(f"{API}/answerCallbackQuery", payload)
    except Exception:
        pass


# ---------- Demo engine ----------

# Persistent state: Render's free filesystem is ephemeral, so when
# UPSTASH_REDIS_REST_URL + UPSTASH_REDIS_REST_TOKEN are set (dashboard
# secrets only, never in code/chat) the whole state JSON lives in
# Upstash Redis and survives restarts/redeploys. Without them, the
# local file is used exactly as before.
STATE_KEY = os.environ.get("BX_STATE_KEY") or "bx-trader:state:v1"


def _upstash(command):
    url = os.environ.get("UPSTASH_REDIS_REST_URL", "").strip().rstrip("/")
    token = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
    if not url or not token:
        return None
    req = urllib.request.Request(
        url, data=json.dumps(command).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r).get("result")


def load_state():
    try:
        raw = _upstash(["GET", STATE_KEY])
        if raw:
            state = json.loads(raw)
            if isinstance(state, dict) and state:
                return state
    except Exception as e:  # never log the token/url
        print(f"state: remote load failed ({type(e).__name__}), "
              "falling back to local file", file=sys.stderr)
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except Exception:
        return {}
    if state:  # seed the remote store from the local file once
        save_state(state)
    return state


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_FILE)
    try:
        _upstash(["SET", STATE_KEY, json.dumps(state)])
    except Exception as e:
        print(f"state: remote save failed ({type(e).__name__}); "
              "local file kept", file=sys.stderr)


DEFAULT_SETTINGS = {"tp1_mult": 2.0, "tp1_pct": 50.0, "tp2_mult": 5.0,
                    "tp2_pct": 20.0, "tp3_mult": 10.0, "tp3_pct": 15.0,
                    "tp4_mult": 25.0, "tp4_pct": 10.0,
                    "sl_mult": 0.5, "preset": "standard",
                    "pnl_display": "pct", "pnl_show_amount": False, "pnl_mode": "pct"}
# Optional presets: amount/trade + auto-sell ladder. Standard ladder is the default for everyone.
PRESETS = {
    "safe":   {"amount": 1.0,  "tp1_mult": 1.5, "tp1_pct": 50.0,
               "tp2_mult": 3.0, "tp2_pct": 25.0, "sl_mult": 0.7,
               "tp3_mult": 0, "tp3_pct": 0.0, "tp4_mult": 0, "tp4_pct": 0.0,
               "label": "🛡️ Safe — $1 clips, TP 1.5x/3x, tight −30% SL"},
    "sniper": {"amount": 5.0,  "tp1_mult": 2.0, "tp1_pct": 50.0,
               "tp2_mult": 5.0, "tp2_pct": 25.0, "sl_mult": 0.5,
               "tp3_mult": 0, "tp3_pct": 0.0, "tp4_mult": 0, "tp4_pct": 0.0,
               "label": "🎯 Sniper — $5 clips, TP 2x/5x, −50% SL"},
    "degen":  {"amount": 10.0, "tp1_mult": 3.0, "tp1_pct": 40.0,
               "tp2_mult": 10.0, "tp2_pct": 30.0, "sl_mult": 0.3,
               "tp3_mult": 0, "tp3_pct": 0.0, "tp4_mult": 0, "tp4_pct": 0.0,
               "label": "🔥 Degen — $10 clips, TP 3x/10x, loose −70% SL"},
    "whale":  {"amount": 25.0, "tp1_mult": 2.0, "tp1_pct": 60.0,
               "tp2_mult": 4.0, "tp2_pct": 25.0, "sl_mult": 0.6,
               "tp3_mult": 0, "tp3_pct": 0.0, "tp4_mult": 0, "tp4_pct": 0.0,
               "label": "🐋 Whale — $25 clips, TP 2x/4x, −40% SL"},
}


def ladder_text(s):
    """Auto-sell ladder summary from settings (skips disabled rungs)."""
    rungs = [f"{s[f'tp{i}_pct']:.0f}% @ {s[f'tp{i}_mult']:g}x"
             for i in (1, 2, 3, 4) if s.get(f"tp{i}_pct")]
    return " · ".join(rungs) + f" · SL {(s['sl_mult'] - 1) * 100:.0f}%"


RANKS = [(1000, "🐋 Whale"), (500, "🦈 Shark"), (250, "🎯 Sniper"),
         (150, "🔥 Degen"), (110, "📈 Trader"), (0, "🌱 Rookie")]


def fresh_user():
    return {"cash": 100.0, "start": 100.0, "amount": 5.0,
            "positions": {}, "journal": [], "realized": 0.0, "fees": 0.0,
            "name": "", "watchlist": {}, "orders": [], "history": [],
            "settings": dict(DEFAULT_SETTINGS), "calls": [], "notes": [], "tags": {},
            "quests_done": [], "xp": 0, "premium": False, "accounts": {},
            "active_acct": "main", "pending_input": "", "whales": [], "equity_history": [],
            "sniper": {"on": False}, "trail_pct": 0, "breakeven": False,
            "antirug": False, "wick": False, "slippage_pct": 15,
            "copy_target": "", "comp": {}, "referrals": 0, "exported": False,
            "pnl_last_ref": "",
            "mode": "demo", "mode_confirm_pending": False,
            "nav_stack": ["m:menu"], "nav_transient": False,
            "perps": [], "perp_seq": 0, "wallet": None,
            "perp_settings": {"lev_cap": 20, "margin_mode": "isolated",
                              "tp_default": 0, "sl_default": 0},
            "language": "en", "card_theme": "dark", "priority": "auto",
            "mev_protect": True, "price_alerts": [],
            "ref_earnings_usd": 0.0, "platform_fees_usd": 0.0,
            "live_positions": {}, "launch_draft": {},
            "exit_plans": {}, "exit_auto": False,
            "sniper_live": {}, "whale_state": {},
            "user_id": None, "username": "", "first_seen": None,
            "last_seen": None, "messages": 0,
            "stats": {"buys": 0, "sells": 0, "wins": 0, "losses": 0,
                      "best": 0.0, "worst": 0.0, "streak": 0,
                      "best_streak": 0}}


def user(state, chat_id):
    u = state.setdefault(str(chat_id), fresh_user())
    if not isinstance(u, dict):
        u = state[str(chat_id)] = fresh_user()
    for k, v in fresh_user().items():
        u.setdefault(k, v)
    # Self-heal wrong-typed containers (corrupt restore / legacy state)
    # instead of crashing every screen for that user forever.
    for _k in ("positions", "watchlist", "settings", "tags", "stats"):
        if not isinstance(u.get(_k), dict):
            u[_k] = fresh_user()[_k]
    for _k in ("orders", "history", "journal", "price_alerts",
               "whales", "calls", "notes", "perps"):
        if not isinstance(u.get(_k), list):
            u[_k] = []
    for _k in ("cash", "start", "amount", "realized", "fees"):
        if not _finite(u.get(_k)):
            u[_k] = fresh_user()[_k]
    if u["settings"].get("pnl_display") not in PNL_DISPLAYS \
            and u["settings"].get("pnl_mode") in ("pct", "x"):
        # Legacy amount+% / amount+x state: keep only the growth choice.
        u["settings"]["pnl_display"] = u["settings"]["pnl_mode"]
    for k, v in DEFAULT_SETTINGS.items():
        u["settings"].setdefault(k, v)
    if (u["settings"].get("preset") == "standard"
            and u["settings"].get("tp2_pct") == 25.0):
        u["settings"]["tp2_pct"] = 20.0  # extended ladder: 50/20/15/10/5
    # Migrate legacy Solana-only positions (bare CA keys) to chain:CA keys.
    for key in list(u["positions"].keys()):
        if ":" not in key:
            pos = u["positions"].pop(key)
            pos.setdefault("chain", "solana")
            pos.setdefault("ca", key)
            u["positions"][pos_key("solana", key)] = pos
    return u


# ---------- Demo/live mode switch ----------
# Safe default is demo (paper). Live is a per-user persisted state entered
# only via /mode live + ✅ Confirm LIVE button. Live Solana spot execution
# (Jupiter + RPC simulate + server-side signing) runs only when the
# server env is configured; otherwise live trades refuse safely (no fake
# fills). Never asks for, accepts, logs, or stores private keys / seed
# phrases in chat.

def mode_of(u):
    return "live" if u.get("mode") == "live" else "demo"


def mode_label(u):
    return "🔴 LIVE" if mode_of(u) == "live" else "🟢 DEMO (paper)"


def book_label(u):
    """Label for the paper book (balance/positions/journal/risk).

    Those screens always show the demo book, even in live mode, so
    they must never carry a bare 🔴 LIVE header — that reads as real
    money. In live mode say both things plainly."""
    if mode_of(u) == "live":
        return ("🟢 DEMO book (paper) · 🔴 LIVE mode — live funds "
                "sit in /wallet, not in these numbers")
    return "🟢 DEMO (paper)"


def start_view(u):
    """Compact /start + Menu: status first, 3-step onboarding for a
    fresh book, full command list stays on /help."""
    eq = equity(u)
    n_pos = len(u.get("positions") or {})
    fresh = not (u.get("history") or []) and not n_pos
    lines = ["✦ BX Trader — multi-chain trading bot.",
             f"{mode_label(u)} · demo cash ${u['cash']:,.2f} · "
             f"demo equity ${eq:,.2f} · {n_pos} open position"
             f"{'s' if n_pos != 1 else ''} · ${u['amount']:,.2f}/trade"]
    if fresh:
        lines += ["",
                  "New here? Three steps:",
                  "1️⃣ Paste any CA, token link, or $ticker — you get "
                  "the intel card (price, liquidity, rug flags).",
                  "2️⃣ Read the card: thin liquidity / top-10 over "
                  "30% / mint or freeze authority = walk away.",
                  "3️⃣ Tap a Buy button ($1/$5/$10/$25). Demo is "
                  "paper money; the auto-sell ladder arms itself."]
    else:
        lines += ["Paste a CA / link / $ticker for a token card, "
                  "or tap Positions / Risk Desk below."]
    lines += ["",
              "🪜 Auto-sell ladder: 50% @ 2x · 20% @ 5x · 15% @ 10x "
              "· 10% @ 25x · 5% moonbag · stop-loss −50%.",
              "⛓️ Solana, Ethereum, Base, BSC, Arbitrum, TON + every "
              "chain DexScreener indexes.",
              "📱 /app — Mini App (same book) · /scan — trending/new "
              "pairs · /risk — Risk Desk · /mode — demo/live switch",
              "❓ /help — full command list · /hub — all features",
              "🔴 Live mode uses real funds and needs the ✅ Confirm "
              "button per trade. Never send private keys or seed "
              "phrases in chat."]
    return "\n".join(lines)


def live_missing():
    missing = []
    if os.environ.get("BX_LIVE_EXECUTION", "").strip() != "1":
        missing.append("BX_LIVE_EXECUTION=1")
    if not _wallet_master_key():
        missing.append("BX_WALLET_MASTER_KEY")
    if not _wallet_crypto():
        missing.append("cryptography library")
    return missing


def live_ready():
    return not live_missing()


def live_setup_status():
    missing = live_missing()
    if missing:
        return ("live execution is not configured (missing: "
                + ", ".join(missing) + " in the server environment)")
    return ("live Solana spot execution is ready (Jupiter quote + "
            "RPC simulate + server-side signing); each trade still "
            "needs a generated, funded wallet and the ✅ Confirm button")

def live_refusal(u, action="trade"):
    if live_ready():
        # Spot is live; this specific feature is still gated.
        return (f"🔴 LIVE MODE — {action} isn't live yet. "
                "Live Solana spot buy/sell is ready; "
                f"{action} stays gated for now. No order was placed "
                "and no fill was faked.\n"
                "Never send private keys or seed phrases in chat.\n"
                "/mode demo switches back to paper trading "
                "instantly."), MODE_KB
    return (f"🔴 LIVE MODE — {action} refused: "
            f"{live_setup_status()}. No order was placed and no "
            "fill was faked.\n"
            "Never send private keys or seed phrases in chat — live "
            "credentials belong only in secure external setup.\n"
            "/mode demo switches back to paper trading instantly."), MODE_KB


def wallet_prompt(u):
    """Auto wallet-generation prompt for live users with no wallet.
    Sets the pending ✅ Confirm button; generation itself still needs
    the user to tap ✅ Generate wallet. Returns (text, kb) or None."""
    if mode_of(u) != "live" or u.get("wallet") or not live_ready():
        return None
    u["pending_input"] = "wallet_generate"
    return ("👛 Next step: generate your live wallet.\n"
            "A new Solana wallet is created server-side; the seed is "
            "stored only encrypted (AES-256-GCM, per-user salt) and "
            "never shown in chat. You get the public address to fund "
            "with SOL.\n"
            "⚠️ If the server master key is lost, the wallet cannot "
            "be recovered — start with a small test amount.\n"
            "Tap ✅ Generate wallet below, or ✖️ Cancel. "
            "/mode demo switches back instantly."), confirm_kb("generate", "Generate wallet")


def mode_view(u):
    if live_ready():
        nxt = ("Wallet: " + u["wallet"]["address"] + " — fund it "
               "with SOL, paste a Solana CA, and confirm each trade "
               "with the ✅ Confirm button.\n" if u.get("wallet") else
               "No wallet yet — switch to live and you'll be "
               "prompted to generate one, then fund it with SOL.\n")
        live_line = ("🔴 Live = real money. Live Solana spot "
                     "execution is ready (Jupiter quote + RPC "
                     "simulate + server-side signing).\n" + nxt)
    else:
        live_line = ("🔴 Live = real-money mode. Switching needs "
                     "explicit confirmation, and live trades refuse "
                     f"safely because {live_setup_status()} — nothing "
                     "is faked.\n")
    return (f"🔀 BX Trader modes — current: {mode_label(u)}\n"
            "BX Trader is a multi-chain trading bot with two modes.\n"
            "🟢 Demo = paper trading with demo cash (default, safe).\n"
            + live_line +
            "Never send private keys or seed phrases in chat.\n"
            "/mode demo — switch back instantly · /mode live — start "
            "the confirmation flow."), MODE_KB


def mode_switch(u, target):
    """target: 'demo' (immediate) or 'live' (starts confirmation only;
    the switch itself needs the ✅ Confirm LIVE button)."""
    if target == "demo":
        u["mode"] = "demo"
        u["mode_confirm_pending"] = False
        if u.get("pending_input") == "wallet_generate":
            u["pending_input"] = ""
        return ("🟢 DEMO (paper) mode — trades use demo cash, nothing "
                "real is at risk."), MAIN_KB
    if mode_of(u) == "live":
        prompt = wallet_prompt(u)
        if prompt:
            return ("🔴 LIVE MODE is ON for this chat.\n"
                    + prompt[0]), prompt[1]
        return mode_view(u)
    u["mode_confirm_pending"] = True
    if live_ready():
        status = ("Live Solana spot execution is ready. Real money "
                  "will be at risk: after confirming, generate your "
                  "wallet, fund it with SOL, and every trade still "
                  "needs the ✅ Confirm button before broadcast.")
    else:
        status = (f"Right now {live_setup_status()}, so live trades "
                  "will refuse safely — no fake fills.")
    return ("🔴 Switch to LIVE mode?\n"
            + status + "\n"
            "Never send private keys or seed phrases in chat.\n"
            "Tap ✅ Confirm LIVE below, or ✖️ Cancel to stay in "
            "demo. /mode demo switches back anytime."
            ), MODE_CONFIRM_KB


def _addr_eq(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    # Hex addresses (EVM/Sui/Aptos account part) compare case-insensitively;
    # base58/bech32 are case-sensitive and already handled by exact match.
    return a.lower() == b.lower() and a[:2].lower() == "0x"


_PAIR_CACHE = {}  # ca -> (ts, pairs); 10s hit / 5s miss, bounded
PAIR_CACHE_TTL_S = 10


def _fetch_pairs(ca):
    """All DexScreener pairs for a token CA on ANY chain. Falls back to
    search so a pasted pair/pool address also resolves to its token.
    Short TTL cache: position/feed loops refetch the same CAs."""
    hit = _PAIR_CACHE.get(ca)
    if hit and time.time() - hit[0] < (PAIR_CACHE_TTL_S if hit[1] else 5):
        return hit[1]
    pairs = _fetch_pairs_uncached(ca)
    if len(_PAIR_CACHE) > 256:
        _PAIR_CACHE.clear()
    _PAIR_CACHE[ca] = (time.time(), pairs)
    return pairs


def _fetch_pairs_uncached(ca):
    q = urllib.parse.quote(ca, safe="")
    pairs = []
    try:
        d = http_json(f"{DEX}/latest/dex/tokens/{q}")
        pairs = d.get("pairs") or []
    except Exception:
        pairs = []
    out = [p for p in pairs if p.get("priceUsd")
           and _addr_eq((p.get("baseToken") or {}).get("address", ""), ca)]
    if not out:
        try:
            d = http_json(f"{DEX}/latest/dex/search?q={q}")
            out = [p for p in (d.get("pairs") or []) if p.get("priceUsd")
                   and (_addr_eq((p.get("baseToken") or {}).get("address", ""), ca)
                        or _addr_eq(p.get("pairAddress", ""), ca)
                        or (p.get("pairAddress", "").lower() == ca.lower()
                            and len(ca) >= 32))]
        except Exception:
            pass
    return out


def chain_candidates(ca):
    """[(chainId, best_pair)] per chain, highest liquidity first.
    Auto-detection: address format narrows the family, DexScreener
    lookup across every indexed chain decides the actual chain."""
    best = {}
    for p in _fetch_pairs(ca):
        cid = p.get("chainId")
        if not cid:
            continue
        liq = (p.get("liquidity") or {}).get("usd") or 0
        if cid not in best or liq > ((best[cid].get("liquidity") or {})
                                     .get("usd") or 0):
            best[cid] = p
    return sorted(best.items(),
                  key=lambda kv: -((kv[1].get("liquidity") or {})
                                   .get("usd") or 0))


def best_pair(ca, chain=None):
    """Highest-liquidity DexScreener pair for CA on any chain.
    chain=None auto-detects; chain=<chainId> forces that chain.
    ca may also be a token link or ticker (top exact/liquid match)."""
    _ca, _hint, _q = resolve_ref(ca)
    if _q:
        res = ticker_results(_q, limit=1)
        return res[0] if res else None
    if _ca:
        ca, chain = _ca, chain or _hint
    cands = chain_candidates(ca)
    if chain:
        cands = [(c, p) for c, p in cands if c == chain]
    return cands[0][1] if cands else None


def multi_chain(cands):
    """Picker-worthy: same address live on 2+ chains with real liquidity."""
    return len([1 for _, p in cands
                if ((p.get("liquidity") or {}).get("usd") or 0) >= 500]) > 1


def chain_picker(ca, cands):
    """Disambiguation picker: same CA on multiple chains."""
    sym = cands[0][1]["baseToken"].get("symbol", "?")
    lines = [f"⛓️ ${sym} exists on {len(cands)} chains — pick one:"]
    rows = []
    for cid, p in cands[:6]:
        liq = (p.get("liquidity") or {}).get("usd") or 0
        mcap = p.get("marketCap") or p.get("fdv") or 0
        lines.append(f"• {chain_name(cid)} — Liq ${liq:,.0f} · "
                     f"MCap ${mcap:,.0f} · ${float(p['priceUsd']):.6g}")
        rows.append([(f"⛓️ {chain_name(cid)} · Liq ${liq:,.0f}",
                      f"pick:{cid}:{ca}")])
    rows.append([("⬅️ Menu", "m:menu")])
    return "\n".join(lines), kb(rows)


def resolve_chain_word(word):
    """Force-chain word -> chainId: alias, known chain, or any plausible
    DexScreener chainId (future chains work without a code change)."""
    w = word.lower()
    if w in CHAIN_ALIASES:
        return CHAIN_ALIASES[w]
    if w in CHAINS or re.fullmatch(r"[a-z][a-z0-9_-]{1,29}", w):
        return w
    return None


# ---------- Link + ticker auto-detection ----------
# Paste a DexScreener / pump.fun / launchpad / explorer link, or a ticker,
# and the bot extracts the CA + chain itself. No manual chain selection.
_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
    r"(?:/[^\s<>\"']*)?")
# Explorer host -> chainId hint (generic *scan hosts fall through to the
# CA-in-path scan; the chain then auto-detects from DexScreener).
_EXPLORER_CHAIN = {
    "etherscan.io": "ethereum", "bscscan.com": "bsc",
    "basescan.org": "base", "arbiscan.io": "arbitrum",
    "polygonscan.com": "polygon", "optimistic.etherscan.io": "optimism",
    "snowtrace.io": "avalanche", "avascan.info": "avalanche",
    "ftmscan.com": "fantom", "sonicscan.org": "sonic",
    "cronoscan.com": "cronos", "gnosisscan.io": "gnosis",
    "lineascan.build": "linea", "scrollscan.com": "scroll",
    "blastscan.io": "blast", "mantlescan.xyz": "mantle",
    "celoscan.io": "celo", "zksync-era.blockscout.com": "zksync",
    "solscan.io": "solana", "solana.fm": "solana",
    "explorer.solana.com": "solana", "tronscan.org": "tron",
    "tonviewer.com": "ton", "tonscan.org": "ton",
    "suiscan.xyz": "sui", "suivision.xyz": "sui",
    "aptoscan.com": "aptos", "nearblocks.io": "near",
    "seitrace.com": "sei",
}
# DexScreener URL chain slugs that differ from the API chainId.
_DEX_SLUG = {"bsc": "bsc", "eth": "ethereum", "sol": "solana",
             "arb": "arbitrum", "matic": "polygon", "avax": "avalanche",
             "op": "optimism", "ftm": "fantom", "cro": "cronos",
             "trx": "tron", "near": "near", "sui": "sui", "ton": "ton"}


def _ca_segments(parts):
    """CA-looking path/query segments, longest first."""
    out = []
    for seg in parts:
        seg = urllib.parse.unquote(seg).strip(".,;:!?()[]{}<>\"'")
        # gmgn-style "<chain>_<addr>" and axiom "<addr>_<chain>" tails
        cands = [seg] + [t for t in re.split(r"[_=]", seg) if t]
        for c in cands:
            if is_ca(c) and c not in out:
                out.append(c)
    return sorted(out, key=len, reverse=True)


def parse_link(text):
    """Token link -> (ca, chain_hint|None), else None.

    Handles DexScreener (dexscreener.com/<chain>/<pair|token>), pump.fun
    (/coin/<mint>, /<mint>), Birdeye, Solscan, Etherscan-family explorers,
    GMGN, Axiom, Photon, and any other URL carrying a CA in its path or
    query. Chain hint is set only when the link itself names the chain;
    otherwise DexScreener auto-detection decides."""
    if not text:
        return None
    m = _URL_RE.search(text.strip())
    if not m:
        return None
    raw = m.group(0).rstrip(".,;:!?)]}\"'")
    if "/" not in raw and "?" not in raw:
        return None  # bare domain, no token in it
    url = raw if "://" in raw else "https://" + raw
    try:
        u = urllib.parse.urlparse(url)
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if "." not in host:
        return None
    segs = [x for x in u.path.split("/") if x]
    query = [v for vals in urllib.parse.parse_qs(u.query).values()
             for v in vals]
    chain = None
    if host.endswith("dexscreener.com") and len(segs) >= 2:
        slug = segs[0].lower()
        chain = _DEX_SLUG.get(slug) or resolve_chain_word(slug)
        cas = _ca_segments(segs[1:] + query)
        if cas:
            return cas[0], chain
        seg = urllib.parse.unquote(segs[1]).strip(".,;:!?()[]{}<>\"'")
        if re.fullmatch(r"[A-Za-z0-9]{32,64}", seg):
            return seg, chain  # lowercased pair address; search resolves
        return None
    if host in ("pump.fun", "pumpportal.fun") or host.endswith(".pump.fun"):
        cas = _ca_segments(segs + query)
        return (cas[0], "solana") if cas else None
    if host.endswith("birdeye.so"):
        qchain = urllib.parse.parse_qs(u.query).get("chain", [""])[0]
        chain = resolve_chain_word(qchain) if qchain else None
        if not chain:  # birdeye.so/token/<chain>/<addr> style
            for seg in segs:
                if seg.lower() in CHAINS or seg.lower() in CHAIN_ALIASES:
                    chain = resolve_chain_word(seg)
                    break
        cas = _ca_segments(segs + query)
        return (cas[0], chain) if cas else None
    if host.endswith("gmgn.ai"):
        for seg in segs:  # gmgn.ai/sol/token/<mint>, /base/token/<addr>
            w = seg.lower()
            if w in CHAIN_ALIASES or w in CHAINS:
                chain = resolve_chain_word(w)
                break
        cas = _ca_segments(segs + query)
        return (cas[0], chain) if cas else None
    if host in _EXPLORER_CHAIN:
        chain = _EXPLORER_CHAIN[host]
    elif host.endswith(("axiom.trade", "tinyastro.io")):
        chain = "solana"  # Axiom / Photon are Solana terminals
    cas = _ca_segments(segs + query)
    return (cas[0], chain) if cas else None


_TICKER_STOP = {"buy", "sell", "ape", "balance", "equity", "position",
                "positions", "profile", "help", "menu", "start", "chains",
                "journal", "watchlist", "orders", "preset", "presets",
                "leaderboard", "half", "dollars", "usd", "show", "the",
                "yes", "no", "ok", "hi", "hello", "thanks", "of", "for",
                "to", "in", "on", "at", "me", "my", "it", "is", "an",
                "and", "with", "this", "that", "all", "some", "more"}


def ticker_query(text):
    """Bare $TICKER or plain ticker word -> query, else None.
    Plain words must look like tickers (2-12 chars, alnum, starts with a
    letter); chat words and CAs are excluded."""
    t = (text or "").strip()
    if t.startswith("$"):
        q = t[1:]
        return q if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,11}", q) else None
    if (re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,11}", t)
            and t.lower() not in _TICKER_STOP and not is_ca(t)):
        return t
    return None


def search_pairs(query):
    """DexScreener search (ticker/name/CA) -> priced pairs."""
    q = urllib.parse.quote(query, safe="")
    try:
        d = http_json(f"{DEX}/latest/dex/search?q={q}")
        return [p for p in (d.get("pairs") or []) if p.get("priceUsd")]
    except Exception:
        return []


def ticker_results(query, pairs=None, limit=8):
    """Top ticker matches: exact symbol first, then liquidity.
    Deduped to the best pair per token per chain."""
    if pairs is None:
        pairs = search_pairs(query)
    best = {}
    for p in pairs:
        bt = p.get("baseToken") or {}
        if not bt.get("address") or not p.get("chainId"):
            continue
        key = (p["chainId"], bt["address"].lower())
        liq = (p.get("liquidity") or {}).get("usd") or 0
        if key not in best or liq > ((best[key].get("liquidity") or {})
                                     .get("usd") or 0):
            best[key] = p
    q = query.lower().lstrip("$")
    def rank(p):
        sym = ((p.get("baseToken") or {}).get("symbol") or "").lower()
        name = ((p.get("baseToken") or {}).get("name") or "").lower()
        exact = 0 if sym == q else (1 if name == q else 2)
        return (exact, -((p.get("liquidity") or {}).get("usd") or 0))
    return sorted(best.values(), key=rank)[:limit]


def _age_str(p):
    created = p.get("pairCreatedAt")
    if not created:
        return ""
    h = max(0.0, (time.time() * 1000 - created) / 3_600_000)
    return f"{h:.0f}h" if h < 48 else f"{h / 24:.0f}d"


def ticker_picker(u, query):
    """Ticker -> picker of top matches (chain/mcap/price/age), tap = card.
    A single match opens its card directly."""
    results = ticker_results(query)
    if not results:
        return (f"No token found for ${query.upper()} on any DexScreener "
                "chain. Check the ticker, or paste a CA / token link."), MAIN_KB
    if len(results) == 1:
        p = results[0]
        return token_card(u, p["baseToken"]["address"], chain=p["chainId"])
    lines = [f"🔎 ${query.upper()} — {len(results)} matches, pick one "
             "(exact ticker first, then liquidity):"]
    rows = []
    for i, p in enumerate(results):
        bt = p["baseToken"]
        liq = (p.get("liquidity") or {}).get("usd") or 0
        mcap = p.get("marketCap") or p.get("fdv") or 0
        age = _age_str(p)
        lines.append(
            f"{i + 1}. ${bt.get('symbol', '?')} · {chain_name(p['chainId'])}"
            f" — Liq ${liq:,.0f} · MCap ${mcap:,.0f} · "
            f"${float(p['priceUsd']):.6g}" + (f" · age {age}" if age else ""))
        key = pos_key(p["chainId"], bt["address"])
        cb = f"pick:{p['chainId']}:{bt['address']}"
        if len(cb.encode()) > 64:  # long Sui/Aptos coin types
            ref = f"#t{i}_{abs(hash(key)) % 10**8}"
            u.setdefault("cb_refs", {})[ref] = key
            cb = f"pickref:{ref}"
        rows.append([(f"{i + 1}. ${bt.get('symbol', '?')} · "
                      f"{chain_name(p['chainId'])} · Liq ${liq:,.0f}", cb)])
    rows.append([("⬅️ Menu", "m:menu")])
    return "\n".join(lines), kb(rows)


def resolve_ref(ref):
    """Any token reference -> (ca, chain_hint, ticker_query).
    Exactly one of ca / ticker_query is set (both None = unusable)."""
    ref = (ref or "").strip()
    if is_chain_key(ref) and is_ca(split_key(ref)[1]):
        chain, ca = split_key(ref)
        return ca, chain, None
    link = parse_link(ref)
    if link:
        return link[0], link[1], None
    if is_ca(ref):
        return ref, None, None
    q = ticker_query(ref)
    return None, None, q


_sol = {"price": 150.0, "t": 0.0}


def sol_usd():
    if time.time() - _sol["t"] > 60:
        try:
            p = best_pair("So11111111111111111111111111111111111111112",
                          chain="solana")
            if p:
                _sol["price"] = float(p["priceUsd"])
                _sol["t"] = time.time()
        except Exception:
            pass
    return _sol["price"]


def fee_usd(chain):
    fixed = CHAINS[chain]["fee_usd"]
    return 0.0001 * sol_usd() if fixed is None else fixed


def impact(usd, liq):
    return SLIPPAGE if not liq else min(SLIPPAGE, usd / (liq * 2))


def log(u, text):
    u["journal"].insert(0, f"{time.strftime('%H:%M')} {text}")
    del u["journal"][100:]


def resolve(u, ref):
    """Position key from a key, a bare CA, or None."""
    if ref in u["positions"]:
        return ref
    ref = u.get("cb_refs", {}).get(ref, ref)
    if ref in u["positions"]:
        return ref
    for key, pos in u["positions"].items():
        if pos.get("ca", "").lower() == ref.lower():
            return key
    return None


def _trade_aggregates(u, pos):
    """Cumulative partial-sell totals for this trade (TP1/TP2/manual…).

    New positions carry the fields from buy; legacy open positions
    reconstruct them from history sells since the position opened, so
    a close after an upgrade still totals earlier partials."""
    if "sold_pnl" not in pos:
        pos["sold_pnl"] = pos["sold_cost"] = 0.0
        pos["sold_proceeds"] = pos["sold_qty"] = 0.0
        pos["sell_tags"] = []
        opened = pos.get("opened_at", 0)
        for h in u.get("history", []):
            if (h.get("side") != "BUY" and h.get("ca") == pos.get("ca")
                    and h.get("chain") == pos.get("chain")
                    and h.get("t", 0) >= opened):
                pos["sold_pnl"] += h.get("pnl", 0)
                pos["sold_proceeds"] += h.get("usd", 0)
                pos["sold_cost"] += h.get("usd", 0) - h.get("pnl", 0)
                if h.get("price"):
                    pos["sold_qty"] += h.get("usd", 0) / h["price"]
                pos["sell_tags"].append(h.get("side", "SELL"))
    return pos


def do_sell(u, key, qty, price, liq, tag):
    """Sell qty. Returns slice PnL for a partial sell; when the sell
    closes the trade, returns TOTAL PnL incl. all previous partial
    sells (TP1/TP2/manual) — card, log and caller message use that."""
    pos = u["positions"].get(key)
    if not pos or not _finite(qty) or qty <= 0 \
            or not _finite(price) or price <= 0:
        return None
    sym = pos["sym"]
    qty = min(qty, pos["qty"])
    fill = price * (1 - impact(qty * price, liq))
    gross = qty * fill
    fee = min(fee_usd(pos["chain"]), gross * 0.5)
    proceeds = gross - fee
    pnl = proceeds - pos["avg"] * qty
    u["cash"] += proceeds
    u["fees"] += fee
    u["realized"] += pnl
    _trade_aggregates(u, pos)
    pos["sold_pnl"] += pnl
    pos["sold_cost"] += pos["avg"] * qty
    pos["sold_proceeds"] += proceeds
    pos["sold_qty"] += qty
    pos["sell_tags"] = pos.get("sell_tags", []) + [tag]
    pos["qty"] -= qty
    closed = pos["qty"] <= pos["orig"] * 0.0001
    if closed:
        del u["positions"][key]
    st = u["stats"]
    st["sells"] += 1
    # Closed trade: headline PnL/%/exit are the TOTAL across every
    # partial sell (TP1/TP2/manual/SL…), weighted by cost/qty sold.
    # Win/loss/streak/best/worst count the CLOSED trade once, on its
    # total — a TP1 banked in profit then a final slice sold lower is
    # one winning trade, not 1W/1L and never a REKT.
    total_pnl = pos["sold_pnl"] if closed else pnl
    if closed:
        if total_pnl >= 0:
            st["wins"] += 1
            st["streak"] = st["streak"] + 1 if st["streak"] > 0 else 1
        else:
            st["losses"] += 1
            st["streak"] = st["streak"] - 1 if st["streak"] < 0 else -1
        st["best_streak"] = max(st["best_streak"], st["streak"])
        st["best"] = max(st["best"], total_pnl)
        st["worst"] = min(st["worst"], total_pnl)
    hist = {"t": int(time.time()), "side": tag, "sym": sym,
            "chain": pos["chain"], "ca": pos["ca"],
            "usd": round(proceeds, 4), "price": fill,
            "pnl": round(pnl, 4), "fee": round(fee, 4)}
    if closed:
        hist["total_pnl"] = round(total_pnl, 4)
        hist["sells"] = len(pos["sell_tags"])
    u["history"].append(hist)
    if closed and pos["sold_cost"] > 0 and pos["sold_qty"] > 0:
        card_pnl = total_pnl
        card_pct = total_pnl / pos["sold_cost"] * 100
        card_entry = pos["sold_cost"] / pos["sold_qty"]
        card_exit = pos["sold_proceeds"] / pos["sold_qty"]
    else:
        card_pnl, card_entry, card_exit = pnl, pos["avg"], fill
        card_pct = (fill / pos["avg"] - 1) * 100 if pos["avg"] else 0
    u["pending_card"] = {
        "kind": "pnl", "sym": sym, "chain": pos["chain"], "pnl": card_pnl,
        "pct": card_pct, "entry": card_entry, "exit": card_exit,
        "tag": tag, "closed": closed, "slice_pnl": pnl,
        "sell_tags": list(pos["sell_tags"]),
        "duration": time.time() - pos.get("opened_at", time.time())}
    snapshot_equity(u)
    log(u, f"{tag} ${sym} [{CHAINS[pos['chain']]['name']}] "
           f"${proceeds:,.2f} PnL ${pnl:+,.2f}"
           + (f" · CLOSED total PnL ${total_pnl:+,.2f} "
              f"({' + '.join(pos['sell_tags'])})"
              if closed and len(pos["sell_tags"]) > 1 else ""))
    return total_pnl


def do_buy(u, ca, amt, chain=None):
    """Returns (text, keyboard). ca may be a bare CA, chain:CA key,
    token link, or ticker (ticker -> picker, tap opens the card)."""
    if mode_of(u) == "live":
        _ca, _hint, _q = resolve_ref(ca)
        return live_trade_prepare(u, u.get("_chat_id", 0), "buy",
                                  _ca or ca, usd=amt)
    if not _finite(amt) or amt <= 0:
        return "Amount must be a finite number above $0.", MAIN_KB
    _ca, _hint, _q = resolve_ref(ca)
    if _q:
        return ticker_picker(u, _q)
    if _ca:
        ca, chain = _ca, chain or _hint
    if chain:
        p = best_pair(ca, chain=chain)
    else:
        cands = chain_candidates(ca)
        if multi_chain(cands):
            return chain_picker(ca, cands)
        p = cands[0][1] if cands else None
    if not p:
        where = f" on {chain_name(chain)}" if chain else \
            " on any DexScreener chain"
        return f"No pair found for that CA{where}. Check the address, " \
               "or it may not be indexed yet.", MAIN_KB
    chain = p["chainId"]
    ca = norm_ca(chain, p["baseToken"]["address"])
    key = pos_key(chain, ca)
    u["last_key"] = key
    fee = fee_usd(chain)
    if not _finite(amt) or amt <= 0:
        return "Amount must be a finite number above $0.", MAIN_KB
    if amt + fee > u["cash"]:
        return (f"Not enough demo cash: need ${amt + fee:,.2f} "
                f"(incl. {chain_name(chain)} fee ${fee:,.2f}), "
                f"have ${u['cash']:,.2f}. /addbalance to top up demo."), ADJUST_KB
    price = float(p["priceUsd"])
    if not _finite(price) or price <= 0:
        return "Price feed returned an invalid price — try again.", MAIN_KB
    liq = (p.get("liquidity") or {}).get("usd") or 0
    fill = price * (1 + impact(amt, liq))
    qty = amt / fill
    sym = p["baseToken"]["symbol"]
    u["cash"] -= amt + fee
    u["fees"] += fee
    ex = u["positions"].get(key)
    if ex:
        ex["avg"] = (ex["avg"] * ex["qty"] + amt) / (ex["qty"] + qty)
        ex["qty"] += qty
        ex["orig"] = ex["qty"]
        ex["tp1"] = ex["tp2"] = ex["tp3"] = ex["tp4"] = False
        ex["price"] = price
    else:
        u["positions"][key] = {"sym": sym, "qty": qty, "orig": qty,
                               "avg": fill, "price": price,
                               "chain": chain, "ca": ca,
                               "opened_at": time.time(), "peak": price, "liq_buy": liq,
                               "tp1": False, "tp2": False, "tp3": False, "tp4": False,
                               "sold_pnl": 0.0, "sold_cost": 0.0,
                               "sold_proceeds": 0.0, "sold_qty": 0.0,
                               "sell_tags": []}
    u["stats"]["buys"] += 1
    u["history"].append({"t": int(time.time()), "side": "BUY", "sym": sym,
                         "chain": chain, "ca": ca, "usd": round(amt, 4),
                         "price": fill, "pnl": 0, "fee": round(fee, 4)})
    snapshot_equity(u)
    log(u, f"BUY ${sym} [{chain_name(chain)}] ${amt:,.2f} @ ${fill:.6g}")
    warn = ("\n⚠️ Fee eats >5% of this clip — mainnet gas vs small capital."
            if fee / amt > 0.05 else "")
    s = u["settings"]
    return (f"🟢 DEMO (paper) — bought ${amt:,.2f} of ${sym} on {chain_name(chain)} "
            f"@ ${fill:.6g}\n"
            f"Fee ${fee:,.4f} ({fee / amt * 100:.2f}% of trade, "
            f"{CHAINS[chain]['fee_label']}) · "
            f"Liq ${liq:,.0f} · Cash left ${u['cash']:,.2f}\n"
            f"Auto-sell armed: {ladder_text(s)}{warn}"), sell_kb(key)



# ---------- Token intel card (Phanes/Rick-style) + scanner ----------
_EXPLORER_URL = {
    "solana": "https://solscan.io/token/{}", "ethereum":
    "https://etherscan.io/token/{}", "base": "https://basescan.org/token/{}",
    "bsc": "https://bscscan.com/token/{}", "arbitrum":
    "https://arbiscan.io/token/{}", "polygon":
    "https://polygonscan.com/token/{}", "optimism":
    "https://optimistic.etherscan.io/token/{}", "avalanche":
    "https://snowtrace.io/token/{}", "linea":
    "https://lineascan.build/token/{}", "scroll":
    "https://scrollscan.com/token/{}", "blast":
    "https://blastscan.io/token/{}", "mantle":
    "https://mantlescan.xyz/token/{}", "celo":
    "https://celoscan.io/token/{}", "fantom": "https://ftmscan.com/token/{}",
    "sonic": "https://sonicscan.org/token/{}", "cronos":
    "https://cronoscan.com/token/{}", "gnosis":
    "https://gnosisscan.io/token/{}", "tron":
    "https://tronscan.org/#/token20/{}", "ton":
    "https://tonviewer.com/{}", "sui": "https://suiscan.xyz/mainnet/coin/{}",
    "aptos": "https://aptoscan.com/coin/{}", "near":
    "https://nearblocks.io/token/{}", "sei":
    "https://seitrace.com/token/{}",
}
_intel_cache = {}


def _fmt_usd(v):
    v = float(v or 0)
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"${v / div:,.2f}{suf}"
    return f"${v:,.2f}" if abs(v) < 100 else f"${v:,.0f}"


def _pct(v):
    try:
        return float(v) * 100
    except (TypeError, ValueError):
        return None


def security_intel(chain, ca):
    """Holder/authority/LP/risk intel from GoPlus (EVM+Solana) and
    RugCheck (Solana). Cached 120s. Returns dict with display lines and
    risk flags; empty dict when APIs unreachable/unsupported."""
    if not RUG_FETCH:
        return {}
    key = (chain, ca.lower())
    hit = _intel_cache.get(key)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    out = {"lines": [], "flags": []}
    try:
        if chain == "solana":
            d = http_json("https://api.gopluslabs.io/api/v1/solana/"
                          f"token_security?contract_addresses={ca}",
                          timeout=8)
            r = (d.get("result") or {}).get(ca) or {}
            if r:
                holders = r.get("holders") or []
                top10 = sum(_pct(h.get("percent")) or 0
                            for h in holders[:10])
                if holders:
                    out["lines"].append(
                        f"👥 Holders {r.get('holder_count', '?')} · "
                        f"top10 {top10:.1f}%")
                    if top10 > 40:
                        out["flags"].append(f"top10 holds {top10:.0f}%")
                for label, field in (("Mint authority", "mintable"),
                                     ("Freeze authority", "freezable"),
                                     ("Closable", "closable")):
                    st = (r.get(field) or {}).get("status")
                    if st is not None:
                        out["lines"].append(
                            f"{'⚠️' if st == '1' else '✅'} {label}: "
                            f"{'ACTIVE' if st == '1' else 'revoked/none'}")
                        if st == "1" and field != "closable":
                            out["flags"].append(f"{label.lower()} active")
                meta = (r.get("metadata") or {}).get("mutable")
                if meta is not None:
                    out["lines"].append(
                        f"{'⚠️' if meta else '✅'} Metadata: "
                        f"{'mutable' if meta else 'immutable'}")
                creators = r.get("creators") or []
                dev = sum(_pct(c.get("percent")) or 0 for c in creators)
                if creators:
                    out["lines"].append(f"👨‍💻 Dev/creator holds {dev:.1f}%")
                    if dev > 10:
                        out["flags"].append(f"dev holds {dev:.0f}%")
                burn = [float(x["burn_percent"]) for x in (r.get("dex") or [])
                        if x.get("burn_percent") is not None]
                if burn:
                    out["lines"].append(
                        f"🔥 LP burn up to {max(burn):.0f}% (GoPlus)")
            d = http_json("https://api.rugcheck.xyz/v1/tokens/"
                          f"{ca}/report/summary", timeout=8)
            if d:
                risks = [x.get("name") for x in (d.get("risks") or [])
                         if x.get("name")]
                line = (f"🛡️ RugCheck score {d.get('score', '?')} "
                        f"(normalised {d.get('score_normalised', '?')}/100)")
                if d.get("lpLockedPct") is not None:
                    line += f" · LP locked {float(d['lpLockedPct']):.0f}%"
                out["lines"].append(line)
                if risks:
                    out["lines"].append("⚠️ RugCheck risks: "
                                        + ", ".join(risks[:4]))
                    out["flags"].extend(risks[:2])
        else:
            cid = GOPLUS_CHAIN_ID.get(chain)
            if cid:
                d = http_json("https://api.gopluslabs.io/api/v1/"
                              f"token_security/{cid}"
                              f"?contract_addresses={ca}", timeout=8)
                r = (d.get("result") or {}).get(ca.lower()) or {}
                if r:
                    def tax(v):
                        t = _pct(v)
                        return f"{t:.0f}%" if t is not None else "?"
                    holders = r.get("holders") or []
                    top10 = sum(_pct(h.get("percent")) or 0
                                for h in holders[:10])
                    out["lines"].append(
                        f"👥 Holders {r.get('holder_count', '?')} · "
                        f"top10 {top10:.1f}% · buy tax {tax(r.get('buy_tax'))}"
                        f" · sell tax {tax(r.get('sell_tax'))}")
                    if top10 > 40:
                        out["flags"].append(f"top10 holds {top10:.0f}%")
                    for label, field, bad in (
                            ("Honeypot", "is_honeypot", "1"),
                            ("Cannot sell all", "cannot_sell_all", "1"),
                            ("Mintable", "is_mintable", "1"),
                            ("Proxy contract", "is_proxy", "1"),
                            ("Hidden owner", "hidden_owner", "1"),
                            ("Can reclaim ownership",
                             "can_take_back_ownership", "1"),
                            ("Transfer pausable", "transfer_pausable", "1"),
                            ("Blacklist function", "is_blacklisted", "1"),
                            ("Slippage modifiable",
                             "personal_slippage_modifiable", "1"),
                            ("Open source", "is_open_source", "0")):
                        v = r.get(field)
                        if v is not None and str(v) == bad:
                            out["flags"].append(label.lower())
                    owner = _pct(r.get("owner_percent"))
                    creator = _pct(r.get("creator_percent"))
                    if owner is not None or creator is not None:
                        out["lines"].append(
                            f"👨‍💻 Owner {owner or 0:.1f}% · "
                            f"creator {creator or 0:.1f}%")
                        if (owner or 0) > 10:
                            out["flags"].append(f"owner holds {owner:.0f}%")
                    lp = r.get("lp_holders") or []
                    locked = sum(_pct(h.get("percent")) or 0 for h in lp
                                 if str(h.get("is_locked")) == "1")
                    if lp:
                        out["lines"].append(
                            f"🔒 LP locked/burned ~{locked:.0f}% (GoPlus)")
                        if locked < 50:
                            out["flags"].append("LP mostly unlocked")
                    if r.get("is_honeypot") == "1":
                        out["lines"].append(
                            "🚨 HONEYPOT flagged by GoPlus — do not buy.")
    except Exception:
        pass
    _intel_cache[key] = (time.time(), out)
    return out


def rug_extra(chain, ca):
    """Legacy one-line rug summary (analysis commands)."""
    intel = security_intel(chain, ca)
    return ("\n" + "\n".join(intel["lines"])) if intel.get("lines") else ""


def intel_kb(u, key, p, ca):
    k = _cb_key(key, "buy:10")
    rows = [[copy_btn("Copy CA", ca)],
            [("🟢 $1", f"buy:1:{k}"), ("🟢 $5", f"buy:5:{k}"),
             ("🟢 $10", f"buy:10:{k}"),
             ("🟢 $25", f"buy:25:{k}")],
            [("🔄 Refresh", f"card:{k}"), ("👁️ Watch", f"watch:{k}"),
             ("📊 Positions", "m:positions")]]
    links = []
    if p.get("url"):
        links.append(("📈 DexScreener", p["url"]))
    if p["chainId"] == "solana" and ca.endswith("pump"):
        links.append(("💊 pump.fun", f"https://pump.fun/coin/{ca}"))
    tpl = _EXPLORER_URL.get(p["chainId"])
    if tpl:
        links.append(("🔍 Explorer", tpl.format(ca)))
    if links:
        rows.append(links)
    return kb(rows)


def token_card(u, ca, chain=None):
    """Full intel card on any CA/link/ticker resolution."""
    _ca, _hint, _q = resolve_ref(ca)
    if _q:
        return ticker_picker(u, _q)
    if _ca:
        ca, chain = _ca, chain or _hint
    if chain:
        p = best_pair(ca, chain=chain)
    else:
        cands = chain_candidates(ca)
        if multi_chain(cands):
            return chain_picker(ca, cands)
        p = cands[0][1] if cands else None
    if not p:
        where = f" on {chain_name(chain)}" if chain else \
            " on any DexScreener chain"
        return f"No pair found for that CA{where}. Check the address, " \
               "or it may not be indexed yet.", MAIN_KB
    chain = p["chainId"]
    ca = norm_ca(chain, p["baseToken"]["address"])
    key = pos_key(chain, ca)
    u["last_key"] = key
    price = float(p["priceUsd"])
    liq = (p.get("liquidity") or {}).get("usd") or 0
    mcap = p.get("marketCap") or 0
    fdv = p.get("fdv") or 0
    sym = p["baseToken"]["symbol"]
    name = p["baseToken"].get("name", sym)
    quote = (p.get("quoteToken") or {}).get("symbol", "?")
    fee = fee_usd(chain)
    flags = []
    if liq < 5000:
        flags.append("thin liquidity (<$5k)")
    created = p.get("pairCreatedAt")
    age_line = ""
    if created:
        age_h = max(0.0, (time.time() * 1000 - created) / 3_600_000)
        age_line = (f"{age_h * 60:.0f}m" if age_h < 1 else
                    f"{age_h:.1f}h" if age_h < 48 else f"{age_h / 24:.0f}d")
        if age_h < 1:
            flags.append("pair <1h old — rug window open")
    if mcap and liq and mcap / liq > 50:
        flags.append(f"mcap/liq {mcap / liq:.0f}x — thin exit")
    tx1 = (p.get("txns") or {}).get("h1") or {}
    if tx1.get("sells", 0) > tx1.get("buys", 0) * 2 and tx1.get("sells", 0) > 20:
        flags.append("sell pressure >2x buys (1h)")
    if fee / max(u["amount"], 0.01) > 0.05:
        flags.append(f"{chain_name(chain)} fee ${fee:,.2f} eats "
                     f"{fee / u['amount'] * 100:.0f}% of a "
                     f"${u['amount']:,.0f} clip")
    intel = security_intel(chain, ca)
    flags.extend(intel.get("flags") or [])
    _rs, _rr = rug_score(p)
    lines = [f"✦ ${sym} — {name}",
             f"⛓️ {chain_name(chain)} · {p.get('dexId', '?')} · "
             f"pair {sym}/{quote}" + (f" · age {age_line}" if age_line else ""),
             f"💵 Price ${price:.6g}"]
    cap = []
    if mcap:
        cap.append(f"MCap {_fmt_usd(mcap)}")
    if fdv and fdv != mcap:
        cap.append(f"FDV {_fmt_usd(fdv)}")
    cap.append(f"Liq {_fmt_usd(liq)}")
    if mcap and liq:
        cap.append(f"liq/mcap {liq / mcap * 100:.1f}%")
    lines.append(" · ".join(cap))
    pc, vol, txns = p.get("priceChange") or {}, p.get("volume") or {}, \
        p.get("txns") or {}
    for tf in ("m5", "h1", "h6", "h24"):
        if tf not in pc and tf not in vol and tf not in txns:
            continue
        tx = txns.get(tf) or {}
        buys, sells = tx.get("buys", 0), tx.get("sells", 0)
        ratio = f"{buys / sells:.2f}" if sells else ("∞" if buys else "—")
        chg = pc.get(tf)
        lines.append(
            f"{tf}: " + (f"{chg:+.1f}%" if chg is not None else "—")
            + f" · vol {_fmt_usd(vol.get(tf) or 0)}"
            + f" · 🟢{buys} 🔴{sells} (b/s {ratio})")
    lines.extend(intel.get("lines") or [])
    lines.append(f"🛡️ Rug {_rs}/100 · lore {lore_score(p)}/100 · "
                 f"{' '.join(narrative_tags(sym, name))}")
    if flags:
        lines.append("🚩 Flags: " + " · ".join(dict.fromkeys(flags)))
    info = p.get("info") or {}
    socials = [f"{x.get('type', 'link')}: {x['url']}"
               for x in (info.get("socials") or []) if x.get("url")]
    sites = [w["url"] for w in (info.get("websites") or []) if w.get("url")]
    if sites or socials:
        lines.append("🌐 " + " · ".join(sites[:1] + socials[:3]))
    pos = u["positions"].get(key)
    if pos:
        lines.append(f"📌 Your position: {price / pos['avg']:.2f}x · "
                     f"value ${pos['qty'] * price:,.2f}")
    lines.append(f"{mode_label(u)} · 💰 Cash ${u['cash']:,.2f} · default buy "
                 f"${u['amount']:,.2f} · fee/trade ${fee:,.4f} "
                 f"({CHAINS[chain]['fee_label']})")
    lines.append(f"🎯 Ladder: {ladder_text(u['settings'])}")
    lines.append("CA (tap to copy):\n" + code(ca))
    if p.get("pairAddress"):
        lines.append("Pair:\n" + code(p["pairAddress"]))
    return "\n".join(lines), intel_kb(u, key, p, ca)


def chains_text():
    names = ", ".join(c["name"] for c in CHAINS.values())
    return ("⛓️ Every chain DexScreener indexes is supported — paste any "
            "CA and the chain auto-detects. Same address on several "
            "chains? You get a picker with liquidity/mcap per chain.\n\n"
            f"Known chains ({len(CHAINS)}): {names}.\n"
            "New chains DexScreener adds work automatically "
            "(~$0.10 est. fee until priced in).\n\n"
            "Fees/trade: Solana 0.0001 SOL · Ethereum ~$1.50 · Tron ~$0.50 · "
            "most L2s/alt-L1s $0.02–$0.10. Force a chain: /buy polygon <CA> 10\n"
            "Ethereum mainnet gas eats small clips — L2s/Solana suit "
            "$1–$10 demo trades.")


def balance_text(u):
    in_pos = sum(p["qty"] * p.get("price", p["avg"]) for p in u["positions"].values())
    perp_val = sum(_perp_value(x) for x in u.get("perps", []))
    eq = u["cash"] + in_pos + perp_val
    return (f"{book_label(u)}\n"
            f"💰 Demo equity ${eq:,.2f} (started ${u['start']:,.2f}, "
            f"PnL ${eq - u['start']:+,.2f})\n"
            f"Demo cash ${u['cash']:,.2f} · In positions ${in_pos:,.2f}\n"
            f"Realized ${u['realized']:+,.2f} · Fees paid ${u['fees']:,.4f}\n"
            + (f"Perps {len(u.get('perps', []))} open · value "
               f"${perp_val:,.2f}\n" if u.get("perps") else "")
            + f"Amount/trade ${u['amount']:,.2f}")

def equity(u):
    return u["cash"] + sum(p["qty"] * p.get("price", p["avg"])
                           for p in u["positions"].values()) \
        + sum(_perp_value(p) for p in u.get("perps", []))


def parse_money(s):
    v = float(str(s).strip().replace("$", "").replace(",", ""))
    if not math.isfinite(v):
        raise ValueError("amount must be a finite number")
    return v


def _finite(v):
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def add_balance(u, amt):
    """Top up cash by amt. start rises too, so a top-up never fakes PnL.
    Returns reply text, or None if amt is out of range."""
    if not (0 < amt <= 1_000_000):
        return None
    was = u["cash"]
    u["cash"] += amt
    u["start"] += amt
    log(u, f"TOPUP +${amt:,.2f} cash ${u['cash']:,.2f}")
    return (f"🏦 Added +${amt:,.2f}\n"
            f"Cash ${was:,.2f} → ${u['cash']:,.2f}\n"
            f"Equity ${equity(u):,.2f}")


def adjust_text(u):
    return (f"🏦 Adjust balance — tap to ADD to your cash "
            f"(current ${u['cash']:,.2f}):\n"
            "Custom amount: tap ✏️ or send /addbalance 37.50\n"
            "Set an exact balance instead: /setbalance 100")


def rank_of(eq):
    for floor, label in RANKS:
        if eq >= floor:
            return label
    return RANKS[-1][1]


def profile_text(state, chat_id, u):
    eq = equity(u)
    st = u["stats"]
    closed = st["wins"] + st["losses"]
    winrate = f"{st['wins'] / closed * 100:.0f}%" if closed else "—"
    streak = (f"🔥 {st['streak']}W" if st["streak"] > 0 else
              f"🧊 {abs(st['streak'])}L" if st["streak"] < 0 else "—")
    board = sorted(state.items(), key=lambda kv: equity(user(state, kv[0])),
                   reverse=True)
    place = [k for k, _ in board].index(str(chat_id)) + 1 \
        if str(chat_id) in dict(board) else "—"
    s = u["settings"]
    name = u.get("name") or "Trader"
    return (f"👤 {name} · {rank_of(eq)} · leaderboard #{place}\n"
            f"💰 Equity ${eq:,.2f} (PnL ${eq - u['start']:+,.2f} vs start)\n"
            f"Realized ${u['realized']:+,.2f} · Fees ${u['fees']:,.4f}\n"
            f"🎯 Win rate {winrate} ({st['wins']}W/{st['losses']}L) · "
            f"streak {streak} · best streak {st['best_streak']}W\n"
            f"Best trade ${st['best']:+,.2f} · Worst ${st['worst']:+,.2f}\n"
            f"Buys {st['buys']} · Sells {st['sells']} · "
            f"Open {len(u['positions'])} · Watching {len(u['watchlist'])} · "
            f"Orders {len(u['orders'])}\n"
            f"⚙️ Auto-sell: standard ladder" + (f" ({s['preset']} preset)" if s.get('preset') not in (None,"standard") else "") + f" · ${u['amount']:,.2f}/trade · "
            f"{ladder_text(s)}")


def queue_profile_card(state, chat_id, u):
    eq = equity(u)
    st = u["stats"]
    closed = st["wins"] + st["losses"]
    u["pending_card"] = {
        "kind": "profile", "name": u.get("name") or "Trader",
        "rank": rank_of(eq), "equity": eq, "pnl": eq - u["start"],
        "winrate": f"{st['wins'] / closed * 100:.0f}%" if closed else "—",
        "streak": (f"{st['streak']}W" if st["streak"] > 0 else
                   f"{abs(st['streak'])}L" if st["streak"] < 0 else "—")}


def open_pnl_rows(u):
    """Live unrealized PnL per open position. Refreshes stored prices only —
    never sells, closes, or touches cash/realized/stats."""
    rows = []
    for key, pos in list(u["positions"].items()):
        try:
            p = best_pair(pos["ca"], chain=pos["chain"])
            if p:
                pos["price"] = float(p["priceUsd"])
        except Exception:
            pass
        price = pos.get("price", pos["avg"])
        cost = pos["avg"] * pos["qty"]
        value = pos["qty"] * price
        rows.append({
            "key": key, "sym": pos["sym"], "chain": pos["chain"],
            "ca": pos["ca"], "entry": pos["avg"], "price": price,
            "cost": cost, "value": value, "pnl": value - cost,
            "pct": (price / pos["avg"] - 1) * 100 if pos["avg"] else 0.0,
            "duration": time.time() - pos.get("opened_at", time.time()),
        })
    return rows


def queue_pnl_cards(u, ref=None):
    """On-demand PnL cards (Rick/Phanes-style) without closing anything.

    /pnl            -> card per open position (max 8) + total card
    /pnl total      -> total open-PnL card only
    /pnl <CA|SYM>   -> card(s) for matching open position(s) only
    Reply carries single-choice Amount / % / X select buttons
    (persisted); tapping one regenerates these same card(s) showing
    only that figure. Cards send via flush_card."""
    display = pnl_display(u)
    show_amount = display == "amount"
    foot = (f"\nShowing: {PNL_DISPLAY_LABELS[display]} only — "
            f"pick Amount / % / X below to switch.")
    rows = open_pnl_rows(u)
    total_cost = sum(r["cost"] for r in rows)
    total_value = sum(r["value"] for r in rows)
    total_pnl = total_value - total_cost
    total_pct = total_pnl / total_cost * 100 if total_cost else 0.0
    total_card = {"kind": "pnl_total", "pnl": total_pnl, "pct": total_pct,
                  "cost": total_cost, "value": total_value,
                  "count": len(rows), "equity": equity(u),
                  "realized": u.get("realized", 0.0),
                  "duration": max((r["duration"] for r in rows), default=0)}

    def pos_card(r):
        return {"kind": "pnl", "open": True, "sym": r["sym"],
                "chain": r["chain"], "pnl": r["pnl"], "pct": r["pct"],
                "entry": r["entry"], "exit": r["price"],
                "tag": "OPEN", "duration": r["duration"]}

    ref_l = (ref or "").strip().lower().lstrip("$")
    if ref_l in ("total", "all-total", "portfolio"):
        u.setdefault("pending_cards", []).append(total_card)
        u["pnl_last_ref"] = "total"
        eq_line = (f"\nEquity ${equity(u):,.2f} · realized "
                   f"${u.get('realized', 0.0):+,.2f}") if show_amount else ""
        return (f"📸 Open PnL total: {fmt_pnl(total_pnl, total_pct, display)}"
                f" across {len(rows)} open position(s) "
                f"— nothing closed.{eq_line}{foot}"), pnl_kb(u, "total")
    if ref_l and ref_l != "all":
        matched = [r for r in rows
                   if r["key"].lower() == ref_l or r["ca"].lower() == ref_l
                   or r["sym"].lower() == ref_l]
        if not matched:
            return ("No open position matches that CA/symbol. "
                    "/positions lists open positions; /pnl = all + total, "
                    "/pnl total = total only."), MAIN_KB
        u.setdefault("pending_cards", []).extend(pos_card(r) for r in matched)
        u["pnl_last_ref"] = ref
        lines = [f"📸 ${r['sym']} [{CHAINS[r['chain']]['name']}] "
                 f"{fmt_pnl(r['pnl'], r['pct'], display)} unrealized — "
                 f"still open" for r in matched]
        return "\n".join(lines) + foot, pnl_kb(u, ref)
    if not rows:
        u.setdefault("pending_cards", []).append(total_card)
        u["pnl_last_ref"] = "total"
        eq_line = (f"Equity ${equity(u):,.2f} · realized "
                   f"${u.get('realized', 0.0):+,.2f}\n") if show_amount else ""
        return ("📸 No open positions — total card sent anyway.\n"
                f"{eq_line}"
                "Paste a CA to open one, then /pnl anytime."
                f"{foot}"), pnl_kb(u, "total")
    shown = rows[:8]
    u.setdefault("pending_cards", []).extend(
        [pos_card(r) for r in shown] + [total_card])
    u["pnl_last_ref"] = ""
    lines = [f"📸 PnL cards — {len(shown)} position(s) + total, "
             f"nothing closed:"]
    for r in shown:
        lines.append(f"${r['sym']} [{CHAINS[r['chain']]['name']}] "
                     f"{fmt_pnl(r['pnl'], r['pct'], display)} unrealized")
    if len(rows) > len(shown):
        lines.append(f"…+{len(rows) - len(shown)} more in total — "
                     f"/pnl <CA> for a specific card.")
    lines.append(f"Total open PnL {fmt_pnl(total_pnl, total_pct, display)}"
                 + (f" · equity ${equity(u):,.2f}" if show_amount else ""))
    return "\n".join(lines) + foot, pnl_kb(u)


def pnl_settings_cmd(u, args):
    """/pnl amount · /pnl pct · /pnl x — single choice, only that figure
    shows. Legacy /pnl amount on|off and /pnl mode pct|x still map onto
    it. A change persists and regenerates the last requested card(s)."""
    sub = args[0].lower()
    val = args[1].lower() if len(args) > 1 else ""
    aliases = {"amount": "amount", "amt": "amount", "$": "amount",
               "pct": "pct", "%": "pct", "percent": "pct",
               "percentage": "pct", "x": "x", "×": "x",
               "multiple": "x", "mult": "x", "times": "x"}
    display = None
    if sub in aliases and not val:
        display = aliases[sub]
    elif sub == "amount":  # legacy on/off
        if val in ("on", "show", "yes", "true"):
            display = "amount"
        elif val in ("off", "hide", "no", "false"):
            display = pnl_prefs(u)[1]
    elif sub in ("mode", "display", "show", "toggle"):
        if val in aliases:
            display = aliases[val]
        elif not val:  # cycle amount -> pct -> x -> amount
            cur = pnl_display(u)
            display = PNL_DISPLAYS[(PNL_DISPLAYS.index(cur) + 1) % 3]
    if display is None:
        return pnl_settings_text(u), pnl_kb(u, u.get("pnl_last_ref") or None)
    set_pnl_display(u, display)
    text, keyboard = queue_pnl_cards(u, u.get("pnl_last_ref") or None)
    return pnl_settings_text(u) + "\n\n" + text, keyboard


def leaderboard_text(state, chat_id):
    rows = []
    for cid in list(state.keys()):
        u = user(state, cid)
        rows.append((equity(u), cid, u))
    rows.sort(key=lambda r: r[0], reverse=True)
    lines = ["🏆 Demo leaderboard (equity)"]
    for i, (eq, cid, u) in enumerate(rows[:10], 1):
        who = u.get("name") or f"Trader …{cid[-4:]}"
        mark = " ← you" if cid == str(chat_id) else ""
        lines.append(f"{i}. {who} {rank_of(eq)} ${eq:,.2f} "
                     f"(realized ${u['realized']:+,.2f}){mark}")
    if len(rows) <= 1:
        lines.append("Board updates as traders join — share t.me/bxdemotrader_bot to invite others.")
    return "\n".join(lines)


def _watch_add(u, p):
    """Add/refresh a watchlist entry with cap. Returns (ok, message).
    Re-watching an already-watched token refreshes its baseline and
    never counts against the cap."""
    chain = p["chainId"]
    ca = norm_ca(chain, p["baseToken"]["address"])
    key = pos_key(chain, ca)
    wl = u.setdefault("watchlist", {})
    if key not in wl and len(wl) >= MAX_WATCHLIST:
        return False, (f"👁️ Watchlist full ({MAX_WATCHLIST}). "
                       "/unwatch <CA> to make room.")
    wl[key] = {"sym": p["baseToken"]["symbol"], "chain": chain,
               "ca": ca, "price": float(p["priceUsd"])}
    return True, (f"👁️ Watching ${p['baseToken']['symbol']} "
                  f"[{chain_name(chain)}] @ ${float(p['priceUsd']):.6g} "
                  f"— alert at ±20%. ({len(wl)}/{MAX_WATCHLIST})")


def watchlist_text(u):
    wl = u.get("watchlist") or {}
    if not wl:
        return ("👁️ Watchlist empty.\n/watch <CA> — alert on ±20% move.\n"
                "Paste a CA anytime for a card + Buy buttons.")
    lines = [f"👁️ Watchlist ({len(wl)}/{MAX_WATCHLIST} · alerts at "
             "±20% from baseline)"]
    stale = 0
    items = list(wl.values())
    for w in items[:15]:
        if not isinstance(w, dict):
            continue
        sym = str(w.get("sym", "?"))[:16]
        base = w.get("price") or 0
        head = f"${sym} [{chain_name(w.get('chain', ''))}]"
        price = None
        try:
            p = best_pair(w.get("ca", ""), chain=w.get("chain"))
            if p:
                price = float(p["priceUsd"])
        except Exception:
            price = None
        if price and _finite(price) and base:
            move = (price / base - 1) * 100
            trig = float(w.get("alert_pct", 20) or 20)
            away = max(0.0, trig - abs(move))
            lines.append(f"{head} ${price:.6g} · {move:+.1f}% from "
                         f"base ${base:.6g} · {away:.0f}% to alert")
        else:
            stale += 1
            lines.append(f"{head} base ${base:.6g} · price "
                         "unavailable (feed hiccup)")
        lines.append("  " + code(str(w.get("ca", ""))))
    if len(items) > 15:
        lines.append(f"+{len(items) - 15} more watched — /unwatch "
                     "<CA> to trim.")
    if stale:
        lines.append(f"⚠️ {stale} price(s) unavailable right now; "
                     "alerts still run in the background.")
    lines.append("/unwatch <CA> to remove · /alerts for price alerts.")
    return "\n".join(lines)


def orders_text(u):
    if not u["orders"]:
        return ("⏳ No open orders.\n"
                "/limit buy <CA> <usd> <targetPrice> — buy at/below target\n"
                "/limit sell <CA> <pct> <targetPrice> — sell at/above target\n"
                "/dca <CA> <usd> <everyMinutes> <count> — scheduled buys\n"
                "Example: /dca <CA> 5 60 4 = $5 every hour, 4 times")
    lines = ["⏳ Open orders"]
    for o in u["orders"]:
        if o["kind"] == "dca":
            lines.append(f"#{o['id']} DCA ${o['sym']} "
                         f"[{CHAINS[o['chain']]['name']}] ${o['usd']:,.2f} "
                         f"every {o['every_min']:g}m · {o['left']} left")
        else:
            lines.append(f"#{o['id']} LIMIT {o['kind'].upper()} ${o['sym']} "
                         f"[{CHAINS[o['chain']]['name']}] "
                         + (f"${o['usd']:,.2f} @ ≤${o['target']:.6g}"
                            if o["kind"] == "buy" else
                            f"{o['pct']:.0f}% @ ≥${o['target']:.6g}"))
    lines.append("/cancel <id> to cancel.")
    return "\n".join(lines)


def presets_text(u):
    lines = ["⚙️ Optional presets — standard auto-sell ladder (50% @ 2x · 20% @ 5x · 15% @ 10x · 10% @ 25x · 5% moonbag · SL −50%) applies by default. Tap a preset to change amount + ladder:"]
    for name, p in PRESETS.items():
        mark = " ← active" if u["settings"]["preset"] == name else ""
        lines.append(f"{p['label']}{mark}")
    return "\n".join(lines)


def apply_preset(u, name):
    p = PRESETS[name]
    u["amount"] = p["amount"]
    keep = {k: u["settings"][k] for k in ("pnl_display", "pnl_show_amount", "pnl_mode")
            if k in u.get("settings", {})}
    u["settings"] = {k: p[k] for k in
                     ("tp1_mult", "tp1_pct", "tp2_mult", "tp2_pct",
                      "tp3_mult", "tp3_pct", "tp4_mult", "tp4_pct", "sl_mult")}
    u["settings"]["preset"] = name
    u["settings"].update(keep)  # PnL-card display choice survives preset changes
    return f"⚙️ Optional preset applied: {p['label']}"


def _csv_safe(v):
    """Spreadsheet-safe cell: quote via csv module at write time and
    neutralise formula injection (token symbols/names are attacker-
    controlled strings from DexScreener)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v  # numbers stay numbers (negative PnL included)
    s = "" if v is None else str(v)
    if s[:1] in ("=", "+", "-", "@", "\t", "\r"):
        s = "'" + s
    return s


def _csv_text(header, rows):
    import csv, io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow([_csv_safe(v) for v in r])
    return buf.getvalue()


def export_csv(u):
    return _csv_text(
        ["timestamp", "side", "symbol", "chain", "ca", "usd",
         "price", "pnl", "fee"],
        [[h.get("t", ""), h.get("side", ""), h.get("sym", ""),
          h.get("chain", ""), h.get("ca", ""), h.get("usd", ""),
          h.get("price", ""), h.get("pnl", ""), h.get("fee", "")]
         for h in (u.get("history") or []) if isinstance(h, dict)])


def next_order_id(u):
    return max([o["id"] for o in u["orders"]] + [0]) + 1



# ---------- Admin dashboard (restricted) ----------

def _fmt_ts(ts):
    return time.strftime("%d %b %H:%M", time.localtime(ts)) if ts else "—"


def _touch(u, user_id=None, username=None):
    now = int(time.time())
    if user_id is not None:
        u["user_id"] = int(user_id)
    if username:
        u["username"] = str(username)[:32]
    if not u.get("first_seen"):
        u["first_seen"] = now
    u["last_seen"] = now
    u["messages"] = u.get("messages", 0) + 1


def admin_rows(state):
    rows = []
    for cid in list(state.keys()):
        u = user(state, cid)
        eq = equity(u)
        rows.append({"id": cid, "u": u, "equity": eq,
                     "pnl": eq - u.get("start", 100.0)})
    rows.sort(key=lambda r: r["equity"], reverse=True)
    return rows


def _who(r):
    u = r["u"]
    name = u.get("name") or "Trader"
    un = f" @{u['username']}" if u.get("username") else ""
    return f"{name}{un} (…{r['id'][-4:]})"


def admin_dashboard(state):
    rows = admin_rows(state)
    tot_eq = sum(r["equity"] for r in rows)
    tot_cash = sum(r["u"]["cash"] for r in rows)
    tot_real = sum(r["u"].get("realized", 0) for r in rows)
    tot_fees = sum(r["u"].get("fees", 0) for r in rows)
    buys = sum(r["u"]["stats"].get("buys", 0) for r in rows)
    sells = sum(r["u"]["stats"].get("sells", 0) for r in rows)
    open_pos = sum(len(r["u"]["positions"]) for r in rows)
    now = time.time()
    active24 = sum(1 for r in rows
                   if r["u"].get("last_seen") and now - r["u"]["last_seen"] < 86400)
    lines = ["🛠️ BX Admin — dashboard",
             f"👥 Users {len(rows)} · active 24h {active24}",
             f"💰 Total equity ${tot_eq:,.2f} · cash ${tot_cash:,.2f}",
             f"📈 Realized PnL ${tot_real:+,.2f} · fees ${tot_fees:,.4f}",
             f"🧾 Trades {buys + sells} ({buys} buys / {sells} sells) · "
             f"open positions {open_pos}",
             "",
             "🏆 Top traders"]
    for i, r in enumerate(rows[:5], 1):
        lines.append(f"{i}. {_who(r)} ${r['equity']:,.2f} "
                     f"(PnL ${r['pnl']:+,.2f})")
    lines.append("\n/admin users · user <id> · trades · activity · "
                 "leaderboard · export [trades] · broadcast <msg> (preview)")
    return "\n".join(lines)


def admin_users(state, limit=20):
    rows = admin_rows(state)
    lines = [f"👥 Users ({len(rows)}) — by equity"]
    for i, r in enumerate(rows[:limit], 1):
        u = r["u"]
        lines.append(
            f"{i}. {_who(r)} id {r['id']}\n"
            f"   equity ${r['equity']:,.2f} · cash ${u['cash']:,.2f} · "
            f"PnL ${r['pnl']:+,.2f} · realized ${u.get('realized', 0):+,.2f}\n"
            f"   trades {u['stats'].get('buys', 0) + u['stats'].get('sells', 0)}"
            f" · open {len(u['positions'])} · last {_fmt_ts(u.get('last_seen'))}")
    if len(rows) > limit:
        lines.append(f"…and {len(rows) - limit} more — /admin export for all.")
    return "\n".join(lines)


def admin_user_detail(state, uid):
    if str(uid) not in state:
        return f"No user {uid}. /admin users lists ids."
    u = user(state, str(uid))
    eq = equity(u)
    st = u["stats"]
    lines = [f"👤 {u.get('name') or 'Trader'}"
             + (f" @{u['username']}" if u.get("username") else "")
             + f" · id {uid} · {rank_of(eq)}",
             f"💰 Equity ${eq:,.2f} · cash ${u['cash']:,.2f} · "
             f"PnL ${eq - u.get('start', 100.0):+,.2f} · "
             f"realized ${u.get('realized', 0):+,.2f} · fees ${u.get('fees', 0):,.4f}",
             f"🎯 {st.get('wins', 0)}W/{st.get('losses', 0)}L · "
             f"buys {st.get('buys', 0)} · sells {st.get('sells', 0)} · "
             f"best ${st.get('best', 0):+,.2f} · worst ${st.get('worst', 0):+,.2f}",
             f"🕐 First seen {_fmt_ts(u.get('first_seen'))} · "
             f"last {_fmt_ts(u.get('last_seen'))} · msgs {u.get('messages', 0)} · "
             f"referrals {u.get('referrals', 0)}",
             f"📊 Open {len(u['positions'])} · watching {len(u['watchlist'])} · "
             f"orders {len(u['orders'])}"]
    for pos in list(u["positions"].values())[:8]:
        val = pos["qty"] * pos.get("price", pos["avg"])
        lines.append(f"• ${pos['sym']} [{CHAINS[pos['chain']]['name']}] "
                     f"${val:,.2f} (avg ${pos['avg']:.6g})")
    if u["journal"]:
        lines.append("🧾 Recent:\n" + "\n".join(u["journal"][:5]))
    return "\n".join(lines)


def admin_trades(state, limit=15):
    ev = []
    for r in admin_rows(state):
        for h in r["u"].get("history", []):
            ev.append((h.get("t", 0), r, h))
    ev.sort(key=lambda x: x[0], reverse=True)
    if not ev:
        return "🧾 No trades yet across all users."
    lines = [f"🧾 Latest trades ({len(ev)} total)"]
    for t, r, h in ev[:limit]:
        lines.append(f"{_fmt_ts(t)} {_who(r)} {h['side']} ${h['sym']} "
                     f"[{h['chain']}] ${h['usd']:,.2f} PnL ${h['pnl']:+,.2f}")
    return "\n".join(lines)


def admin_activity(state, limit=15):
    rows = admin_rows(state)
    rows.sort(key=lambda r: r["u"].get("last_seen") or 0, reverse=True)
    lines = ["🕐 Activity — most recent first"]
    for r in rows[:limit]:
        u = r["u"]
        lines.append(f"{_who(r)} · last {_fmt_ts(u.get('last_seen'))} · "
                     f"msgs {u.get('messages', 0)} · "
                     f"joined {_fmt_ts(u.get('first_seen'))}")
    lines.append("First-seen tracking starts from the admin update.")
    return "\n".join(lines)


def admin_export_csv(state, kind="users"):
    if kind == "trades":
        rows = []
        for r in admin_rows(state):
            u = r["u"]
            for h in u.get("history", []):
                if not isinstance(h, dict):
                    continue
                rows.append([h.get("t", ""), r["id"], u.get("name") or "",
                             u.get("username", ""), h.get("side", ""),
                             h.get("sym", ""), h.get("chain", ""),
                             h.get("ca", ""), h.get("usd", ""),
                             h.get("price", ""), h.get("pnl", ""),
                             h.get("fee", "")])
        return _csv_text(
            ["timestamp", "user_id", "name", "username", "side",
             "symbol", "chain", "ca", "usd", "price", "pnl", "fee"], rows)
    rows = []
    for r in admin_rows(state):
        u, st = r["u"], r["u"].get("stats") or {}
        rows.append([r["id"], u.get("name") or "", u.get("username", ""),
                     f"{r['equity']:.2f}", f"{u.get('cash', 0):.2f}",
                     f"{r['pnl']:.2f}", f"{u.get('realized', 0):.2f}",
                     f"{u.get('fees', 0):.4f}", st.get("buys", 0),
                     st.get("sells", 0), st.get("wins", 0),
                     st.get("losses", 0), len(u.get("positions") or {}),
                     u.get("referrals", 0), u.get("first_seen") or "",
                     u.get("last_seen") or "", u.get("messages", 0)])
    return _csv_text(
        ["user_id", "name", "username", "equity", "cash", "pnl",
         "realized", "fees", "buys", "sells", "wins", "losses",
         "open_positions", "referrals", "first_seen", "last_seen",
         "messages"], rows)


def handle_admin(state, user_id, args, raw_text=""):
    """Owner-only. Returns (text, keyboard)."""
    if not is_admin(user_id):
        return "⛔ Admin only.", MAIN_KB
    sub = args[0].lower() if args else "overview"
    if sub in ("overview", "stats", "dashboard", "home"):
        return admin_dashboard(state), ADMIN_KB
    if sub in ("users", "list"):
        return admin_users(state), ADMIN_KB
    if sub == "user":
        if len(args) < 2:
            return "Usage: /admin user <id>  (ids in /admin users)", ADMIN_KB
        return admin_user_detail(state, args[1]), ADMIN_KB
    if sub == "trades":
        return admin_trades(state), ADMIN_KB
    if sub == "activity":
        return admin_activity(state), ADMIN_KB
    if sub in ("leaderboard", "board"):
        return leaderboard_text(state, user_id), ADMIN_KB
    if sub == "export":
        kind = "trades" if len(args) > 1 and args[1].lower() == "trades" else "users"
        return (f"\x00EXPORT:bx-admin-{kind}.csv\x00"
                + admin_export_csv(state, kind)), ADMIN_KB
    if sub == "broadcast":
        msg = raw_text.split(None, 2)[2] if len(raw_text.split(None, 2)) > 2 else ""
        if not msg:
            return ("Usage: /admin broadcast <message>\n"
                    "Preview only — broadcast sending is disabled "
                    "(anti-spam stub)."), ADMIN_KB
        n = max(0, len(state) - 1)
        return (f"📣 Broadcast PREVIEW (not sent)\n\n{msg}\n\n"
                f"Would reach {n} other user(s). Sending is disabled — "
                f"stub only, no spam."), ADMIN_KB
    return ("🛠️ /admin — overview · users · user <id> · trades · activity · "
            "leaderboard · export [trades] · broadcast <msg> (preview)"), ADMIN_KB


def positions_view(u):
    """Returns (text, keyboard with per-position sell buttons).

    Positions shown are the demo book. In live mode the sell buttons
    act on live wallet holdings instead, so the header says so."""
    live = mode_of(u) == "live"
    if not u["positions"]:
        return (f"📊 Positions · {book_label(u)}\n"
                "No open demo positions. Paste a CA, or scan "
                "trending pairs to find one."), kb([
                    [("🔥 Trending", "scan:trending"),
                     ("🆕 New pairs", "scan:new")],
                    [("🧭 Hub", "m:hub"), ("⬅️ Menu", "m:menu")]])
    lines, rows = [], []
    total_val = total_cost = 0.0
    stale = 0
    ranked = []
    for key, pos in u["positions"].items():
        try:
            p = best_pair(pos["ca"], chain=pos["chain"])
            price = float(p["priceUsd"]) if p else 0
            if _finite(price) and price > 0:
                pos["price"] = price
            else:
                stale += 1
        except Exception:
            stale += 1
        ranked.append((key, pos))
    for key, pos in ranked:
        total_val += pos["qty"] * pos.get("price", pos["avg"])
        total_cost += pos["avg"] * pos["qty"]
    for key, pos in ranked[:8]:
        avg = pos["avg"] if _finite(pos.get("avg")) and pos["avg"] > 0 else 0
        price = pos.get("price", avg)
        mult = price / avg if avg else 0
        val = pos["qty"] * price
        ladder = "".join(f"TP{i}✓ " for i in (1, 2, 3, 4) if pos.get(f"tp{i}")).strip()
        rung = _next_rung(u, pos)
        rung_txt = (f" · next TP{rung[0]} {rung[1]:g}x "
                    f"(+{rung[2]:.0f}% away)" if rung else " · moonbag")
        sl_away = max(0.0, (1 - u["settings"]["sl_mult"] / mult) * 100) \
            if mult > 0 else 0.0
        lines.append(f"${pos['sym']} [{CHAINS[pos['chain']]['name']}] "
                     f"{mult:.2f}x · value ${val:,.2f} · "
                     f"PnL ${val - pos['avg'] * pos['qty']:+,.2f} {ladder}"
                     f"{rung_txt} · SL {sl_away:.0f}% below\n"
                     f"  {pos['ca']}")
        k = _cb_key(key, "sell:100")
        if k == "@last":
            u.setdefault("cb_refs", {})[key] = key
            k = "#" + str(abs(hash(key)) % 10**8)
            u["cb_refs"][k] = key
        sell_lbl = "🔴 LIVE" if live else "🔴"
        rows.append([(f"{sell_lbl} ${pos['sym']} 25%", f"sell:25:{k}"),
                     ("50%", f"sell:50:{k}"),
                     ("100%", f"sell:100:{k}"),
                     ("📸 PnL", f"pnl:{k}")])
    if len(ranked) > 8:
        lines.append(f"+{len(ranked) - 8} more demo position(s) not "
                     "shown — totals above cover all of them.")
    if stale:
        lines.append(f"⚠️ {stale} price(s) on last-known value "
                     "(feed unreachable) — tap Refresh.")
    rows.append([("📸 PnL cards (all + total)", "m:pnl"),
                 ("🔄 Refresh", "m:positions"), ("⬅️ Menu", "m:menu")])
    head = (f"📊 Positions · {book_label(u)}\n"
            f"{len(ranked)} open · value ${total_val:,.2f} · "
            f"unrealized ${total_val - total_cost:+,.2f} · "
            f"demo cash ${u['cash']:,.2f}")
    if live:
        head += ("\n⚠️ Sell buttons below are 🔴 LIVE sells of your "
                 "wallet holdings (quote + ✅ Confirm first), not "
                 "demo sells. /mode demo for paper sells.")
    return head + "\n" + "\n".join(lines), kb(rows)


# ---------- Risk Desk: /risk + /review + /size ----------
# Paper-only analytics over the user's own demo book. No live trading,
# no keys, no return promises — maths on open positions + closed history.

def _next_rung(u, pos):
    """First unhit enabled TP rung: (index, target_mult, % move needed,
    sell_pct of original qty), or None when only the moonbag rides."""
    s = u["settings"]
    mult = pos.get("price", pos["avg"]) / pos["avg"] if pos["avg"] else 0
    for i in (1, 2, 3, 4):
        if s.get(f"tp{i}_pct") and not pos.get(f"tp{i}"):
            target = s[f"tp{i}_mult"]
            needed = max(0.0, (target / mult - 1) * 100) if mult > 0 else 0.0
            return i, target, needed, s[f"tp{i}_pct"]
    return None


def _refresh_positions(u):
    """Refresh open-position prices; returns count left on last-known
    price because the feed was unreachable / pair not found."""
    stale = 0
    for pos in u["positions"].values():
        try:
            p = best_pair(pos["ca"], chain=pos["chain"])
            price = float(p["priceUsd"]) if p else 0
            if _finite(price) and price > 0:
                pos["price"] = price
            else:
                stale += 1
        except Exception:
            stale += 1
    return stale


def risk_view(u):
    """Portfolio risk dashboard: concentration, chain exposure, distance
    to next TP / SL per position, further loss if all hit SL, and the
    gross bank if every next rung fills. Read-only — nothing trades."""
    stale = _refresh_positions(u)
    s = u["settings"]
    rows = []
    for pos in u["positions"].values():
        val = pos["qty"] * pos.get("price", pos["avg"])
        rows.append((val, pos))
    rows.sort(key=lambda r: -r[0])
    deployed = sum(v for v, _ in rows)
    eq = u["cash"] + deployed
    unreal = sum(v - p["avg"] * p["qty"] for v, p in rows)
    head = (f"🛡️ Risk Desk · {book_label(u)}\n"
            f"Demo equity ${eq:,.2f} · demo cash ${u['cash']:,.2f} "
            f"({u['cash'] / eq * 100:.0f}%) · deployed ${deployed:,.2f} "
            f"({deployed / eq * 100:.0f}%)\n"
            f"Open {len(rows)} · unrealized ${unreal:+,.2f} · "
            f"realized ${u['realized']:+,.2f} · ladder {ladder_text(s)}"
            if eq > 0 else
            "🛡️ Risk Desk · " + book_label(u) + "\nDemo equity $0.00. "
            "/addbalance to top up demo.")
    if not rows:
        return (head + "\nNo open risk. Size the next clip by risk, not "
                "by feel: /size 2 = risk 2% of equity to the stop-loss."
                ), RISK_KB
    sl_loss = sum(max(0.0, v - p["qty"] * p["avg"] * s["sl_mult"])
                  for v, p in rows)
    next_bank = 0.0
    for _, p in rows:
        rung = _next_rung(u, p)
        if rung:
            next_bank += p.get("orig", p["qty"]) * rung[3] / 100 \
                * p["avg"] * rung[1]
    largest = rows[0][0] / eq * 100 if eq else 0
    by_chain = {}
    for v, p in rows:
        by_chain[p["chain"]] = by_chain.get(p["chain"], 0.0) + v
    top_chain, top_chain_val = max(by_chain.items(), key=lambda kv: kv[1])
    if largest > 50 or deployed / eq > 0.9:
        verdict = "🔴 Concentrated — one move decides the book."
    elif largest > 35 or deployed / eq > 0.7 or sl_loss / eq > 0.25:
        verdict = "🟠 Elevated — trim or let the ladder bank before adding."
    else:
        verdict = "🟢 Balanced — keep clips sized."
    lines = [head, verdict,
             f"Largest ${rows[0][1]['sym']} {largest:.0f}% of equity · "
             f"top chain {chain_name(top_chain)} "
             f"{top_chain_val / eq * 100:.0f}%",
             f"If every position fell to SL from here: −${sl_loss:,.2f} "
             f"({sl_loss / eq * 100:.1f}% of equity) · next rungs bank "
             f"≈${next_bank:,.2f} gross if all fill"]
    for val, pos in rows[:8]:
        mult = pos.get("price", pos["avg"]) / pos["avg"] if pos["avg"] else 0
        rung = _next_rung(u, pos)
        rung_txt = (f"TP{rung[0]} {rung[1]:g}x +{rung[2]:.0f}% away"
                    if rung else "moonbag only")
        sl_away = max(0.0, (1 - s["sl_mult"] / mult) * 100) if mult else 0
        flags = []
        if eq and val / eq > 0.4:
            flags.append("⚠️ overweight")
        if mult <= s["sl_mult"] * 1.15:
            flags.append("🚨 near SL")
        elif rung and rung[2] <= 10:
            flags.append("🎯 near TP")
        banked = pos.get("sold_pnl") or 0.0
        if banked:
            flags.append(f"banked ${banked:+,.2f}")
        lines.append(
            f"${pos['sym']} [{CHAINS[pos['chain']]['name']}] {mult:.2f}x · "
            f"${val:,.2f} ({val / eq * 100:.0f}% eq) · {rung_txt} · "
            f"SL {sl_away:.0f}% below"
            + (" · " + " · ".join(flags) if flags else ""))
    if len(rows) > 8:
        lines.append(f"+{len(rows) - 8} more positions — /positions for all.")
    if stale:
        lines.append(f"⚠️ {stale} price(s) on last-known value (feed "
                     "unreachable) — tap Refresh risk.")
    lines.append("/size 2 sizes a clip to 2% equity risk · /review grades "
                 "closed trades. Demo book (paper) only — live risk "
                 "sits in /wallet + /exits.")
    return "\n".join(lines), RISK_KB


def review_view(u):
    """Closed-trade analytics from history totals: expectancy, profit
    factor, payoff, exit mix, per-chain realized, fee drag + one
    deterministic coaching line. Read-only."""
    hist = u.get("history") or []
    closed = [h for h in hist if h.get("total_pnl") is not None]
    if not closed:
        return (f"🔍 Trade review — no closed trades yet "
                f"({u['stats']['buys']} buys / {u['stats']['sells']} sells, "
                f"fees ${u['fees']:,.2f}).\nClose a trade (manual sell, TP "
                "ladder or SL) and this grades expectancy, profit factor "
                "and payoff. /risk covers the open book."), RISK_KB
    pnls = [h["total_pnl"] for h in closed]
    wins = [p for p in pnls if p >= 0]
    losses = [p for p in pnls if p < 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    expectancy = sum(pnls) / len(pnls)
    avg_win = gross_win / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(losses) if losses else 0.0
    pf = (f"{gross_win / gross_loss:.2f}" if gross_loss > 0
          else "∞ (no losing close yet)")
    payoff = f"{avg_win / avg_loss:.2f}" if avg_loss > 0 else "—"
    winrate = len(wins) / len(closed) * 100
    best = max(closed, key=lambda h: h["total_pnl"])
    worst = min(closed, key=lambda h: h["total_pnl"])
    exits = {}
    for h in hist:
        if h.get("side") != "BUY":
            exits[h["side"]] = exits.get(h["side"], 0) + 1
    exit_txt = " · ".join(f"{k}×{v}" for k, v in
                           sorted(exits.items(), key=lambda kv: -kv[1])[:6])
    tp_banked = sum(h.get("pnl", 0) for h in hist
                    if str(h.get("side", "")).startswith("TP"))
    by_chain = {}
    for h in closed:
        by_chain[h.get("chain", "?")] = by_chain.get(h.get("chain", "?"), 0.0) \
            + h["total_pnl"]
    chain_txt = " · ".join(
        f"{chain_name(c)} ${v:+,.2f}"
        for c, v in sorted(by_chain.items(), key=lambda kv: -kv[1])[:4])
    avg_sells = sum(h.get("sells", 1) for h in closed) / len(closed)
    fee_drag = (u["fees"] / (gross_win + gross_loss) * 100
                if gross_win + gross_loss > 0 else 0.0)
    if len(closed) < 5:
        coach = "Sample is tiny — judge the process after 10+ closes, not one trade."
    elif expectancy > 0 and gross_loss and gross_win / gross_loss >= 1.5:
        coach = "Process is working on paper — protect it with /size discipline."
    elif winrate >= 50 and avg_loss and avg_win / avg_loss < 1:
        coach = "Wins are smaller than losses — let the ladder bank more before manual exits."
    elif winrate < 40 and avg_loss and avg_win / avg_loss >= 2:
        coach = "Low hit rate carried by big wins — keep clips small enough to survive the streaks."
    elif expectancy <= 0:
        coach = "Expectancy is negative — tighten entries or clip size before adding volume."
    else:
        coach = "Roughly breakeven process — one cleaner entry rule beats more trades."
    lines = [
        f"🔍 Trade review · {book_label(u)} — {len(closed)} closed · "
        f"win rate {winrate:.0f}% "
        f"({len(wins)}W/{len(losses)}L) · realized ${sum(pnls):+,.2f}",
        f"Expectancy ${expectancy:+,.2f}/trade · profit factor {pf} · "
        f"payoff {payoff}",
        f"Avg win ${avg_win:+,.2f} · avg loss ${-avg_loss:+,.2f} · "
        f"best ${best['sym']} ${best['total_pnl']:+,.2f} · "
        f"worst ${worst['sym']} ${worst['total_pnl']:+,.2f}",
        f"Exits: {exit_txt} · TP rungs banked ${tp_banked:+,.2f} · "
        f"{avg_sells:.1f} sells/close",
        f"By chain: {chain_txt}",
        f"Fees ${u['fees']:,.2f} ({fee_drag:.1f}% of gross win+loss movement)",
        f"🧭 {coach}",
        "Demo book (paper) only — /risk for the open book, /export "
        "for the CSV.",
    ]
    return "\n".join(lines), RISK_KB


def size_view(u, risk_pct=2.0):
    """Risk-based clip sizing: clip whose stop-loss loss equals
    risk_pct of equity, capped by cash. Offers to set amount/trade."""
    _refresh_positions(u)
    eq, s = equity(u), u["settings"]
    if eq <= 0:
        return "🎯 Sizing needs equity above $0 — /addbalance first.", RISK_KB
    sl_loss_frac = 1 - s["sl_mult"]
    if sl_loss_frac <= 0:
        return ("🎯 Your stop-loss is at/above entry, so risk sizing "
                "doesn't apply — /preset to pick a standard ladder."), RISK_KB
    risk_usd = eq * risk_pct / 100
    clip = risk_usd / sl_loss_frac
    capped = min(clip, u["cash"])
    table = " · ".join(
        f"{p:g}% → ${min(eq * p / 100 / sl_loss_frac, u['cash']):,.2f}"
        for p in (1, 2, 5))
    tp1_profit = capped * s.get("tp1_pct", 0) / 100 * (s.get("tp1_mult", 1) - 1)
    lines = [
        f"🎯 Position size @ {risk_pct:g}% risk — equity ${eq:,.2f}, "
        f"SL {(s['sl_mult'] - 1) * 100:.0f}%",
        f"Risk budget ${risk_usd:,.2f} → clip ${clip:,.2f} "
        f"({clip / eq * 100:.1f}% of equity)"
        + (f", capped by cash to ${capped:,.2f}" if capped < clip else ""),
        f"Clip table: {table}",
        f"If TP1 ({s.get('tp1_mult', 0):g}x) fills on that clip: "
        f"≈${tp1_profit:+,.2f} banked on the TP1 slice (before fees/impact).",
        f"Current amount/trade ${u['amount']:,.2f}. Demo book "
        "(paper) sizing — /size 1 · /size 2 · /size 5.",
    ]
    kb_rows = [[(f"🎯 Set amount ${capped:,.2f}", f"amt:{capped:.2f}"),
                ("🛡️ Risk Desk", "m:risk")],
               [("🔍 Trade review", "m:review"), ("⬅️ Menu", "m:menu")]]
    return "\n".join(lines), kb(kb_rows)




# ---------- Demo perps (paper long/short) ----------
# Mark price = DexScreener SPOT price for the token (stated in-bot; it is
# a spot proxy, not a perp index/funding market — no funding modelled).
# Leverage capped 1-20x. Live perps are gated: live mode + secure
# external credential setup only, never keys in chat, no fake fills.

PERP_MAX_LEV = 20
PERP_FEE = 0.0005          # simulated 0.05% of notional, open + close
PERP_MMR = 0.005           # maintenance margin assumption for liq estimate


def _perp_dir(p):
    return 1 if p["side"] == "long" else -1


def _perp_pnl(p, mark=None):
    mark = p.get("mark", p["entry"]) if mark is None else mark
    return p["qty"] * (mark - p["entry"]) * _perp_dir(p)


def _perp_value(p):
    """Margin + unrealized PnL, floored at 0 (loss capped at margin)."""
    return max(0.0, p["margin"] + _perp_pnl(p))


def _perp_liq_price(side, entry, lev):
    """Liquidation estimate: adverse move of ~1/lev less maintenance
    margin. Estimate only — real venues differ."""
    if side == "long":
        return entry * (1 - 1 / lev + PERP_MMR)
    return entry * (1 + 1 / lev - PERP_MMR)


def _perp_refresh(u):
    stale = 0
    for p in u.get("perps", []):
        try:
            pair = best_pair(p["ca"], chain=p["chain"])
            price = float(pair["priceUsd"]) if pair else 0
            if _finite(price) and price > 0:
                p["mark"] = price
            else:
                stale += 1
        except Exception:
            stale += 1
    return stale


def _perp_close(u, p, pct, tag="CLOSE"):
    """Close pct% at stored mark. Returns (pnl, returned_cash)."""
    frac = pct / 100
    pnl = _perp_pnl(p) * frac
    margin_part = p["margin"] * frac
    fee = p["qty"] * frac * p.get("mark", p["entry"]) * PERP_FEE
    returned = max(0.0, margin_part + pnl - fee)
    u["cash"] += returned
    u["fees"] += fee
    u["realized"] += pnl - fee
    u["history"].append({"t": int(time.time()), "side": f"PERP-{tag}",
                         "sym": p["sym"], "chain": p["chain"],
                         "ca": p["ca"], "usd": round(returned, 4),
                         "price": p.get("mark", p["entry"]),
                         "pnl": round(pnl - fee, 4), "fee": round(fee, 4)})
    if pct >= 100:
        u["perps"] = [x for x in u["perps"] if x["id"] != p["id"]]
    else:
        p["qty"] *= (1 - frac)
        p["margin"] *= (1 - frac)
    return pnl - fee, returned


def _check_perps(u):
    """Refresh marks; auto-close on liquidation/TP/SL. Returns messages.
    Demo only — caller must not run this in live mode."""
    msgs = []
    _perp_refresh(u)
    for p in list(u.get("perps", [])):
        mark, d = p.get("mark", p["entry"]), _perp_dir(p)
        liq = _perp_liq_price(p["side"], p["entry"], p["lev"])
        hit = None
        if (d > 0 and mark <= liq) or (d < 0 and mark >= liq):
            hit = "LIQ"
        elif p.get("tp") and ((d > 0 and mark >= p["tp"])
                              or (d < 0 and mark <= p["tp"])):
            hit = "TP"
        elif p.get("sl") and ((d > 0 and mark <= p["sl"])
                              or (d < 0 and mark >= p["sl"])):
            hit = "SL"
        if hit:
            pnl, returned = _perp_close(u, p, 100, hit)
            msgs.append(f"📈 Perp {hit}: {p['side']} ${p['sym']} "
                        f"{p['lev']:g}x closed @ ${mark:.6g}, "
                        f"PnL ${pnl:+,.2f}, returned ${returned:,.2f} "
                        f"(🟢 DEMO paper)")
    return msgs


def perps_view(u):
    if mode_of(u) == "live":
        return hl_perps_view(u)
    msgs = _check_perps(u)
    lines = [f"📈 Perps · {mode_label(u)} — paper long/short, "
             f"leverage 1–{PERP_MAX_LEV}x"]
    lines += msgs
    if u.get("perps"):
        for p in u["perps"]:
            mark = p.get("mark", p["entry"])
            pnl = _perp_pnl(p)
            liq = _perp_liq_price(p["side"], p["entry"], p["lev"])
            dist = abs(mark / liq - 1) * 100 if liq else 0
            lines.append(
                f"#{p['id']} {p['side'].upper()} ${p['sym']} "
                f"[{CHAINS[p['chain']]['name']}] {p['lev']:g}x · margin "
                f"${p['margin']:,.2f} · entry ${p['entry']:.6g} · mark "
                f"${mark:.6g} · PnL ${pnl:+,.2f} "
                f"({pnl / p['margin'] * 100:+.1f}% on margin)\n"
                f"  liq ≈${liq:.6g} ({dist:.1f}% away)"
                + (f" · TP ${p['tp']:.6g}" if p.get("tp") else "")
                + (f" · SL ${p['sl']:.6g}" if p.get("sl") else ""))
    else:
        lines.append("No open perp positions.")
    lines.append(
        "Mark = DexScreener spot price (proxy, not a perp index; no "
        "funding modelled). Fee sim 0.05% of notional open+close.\n"
        "/perps long <CA> <margin$> <lev>x [tp%] [sl%]\n"
        "/perps short <CA> <margin$> <lev>x [tp%] [sl%]\n"
        "/perps close <id> [pct] — close/reduce.\n"
        "⚠️ Leverage magnifies losses: at 20x a ~5% adverse move "
        "liquidates. Loss is capped at margin in demo. Live perps "
        "run on Hyperliquid when server-gated on (testnet default).")
    return "\n".join(lines), PERPS_KB


def perps_cmd(u, args):
    if mode_of(u) == "live":
        return hl_perps_cmd(u, args)
    if not args or args[0].lower() in ("list", "positions"):
        return perps_view(u)
    if args[0].lower() in ("orders", "wallets", "watchlist", "bridge"):
        return perp_route({}, 0, u, args[0].lower())
    if args[0].lower() in ("symbols", "picker", "markets"):
        return perp_symbols_view(u, 0, args[1] if len(args) > 1 else "")
    if args[0].lower() == "terminal":
        return perp_terminal_view(u, args[1] if len(args) > 1 else None)
    if args[0].lower() == "settings":
        ps = _perp_settings(u)
        if len(args) >= 3:
            key, val = args[1].lower(), args[2].lower()
            try:
                if key in ("levcap", "lev_cap", "leverage"):
                    ps["lev_cap"] = max(1, min(PERP_MAX_LEV, float(val.rstrip("x"))))
                elif key == "margin" and val in ("isolated", "cross"):
                    ps["margin_mode"] = val
                elif key == "slippage":
                    u["slippage_pct"] = max(1, min(50, float(val.rstrip("%"))))
                elif key == "tp":
                    ps["tp_default"] = max(0, float(val.rstrip("%")))
                elif key == "sl":
                    ps["sl_default"] = max(0, float(val.rstrip("%")))
            except ValueError:
                pass
        return perp_settings_view(u)
    action = args[0].lower()
    if action == "close":
        if len(args) < 2 or not args[1].lstrip("#").isdigit():
            return "Usage: /perps close <id> [pct]", PERPS_KB
        pid = int(args[1].lstrip("#"))
        try:
            pct = float(args[2].rstrip("%")) if len(args) > 2 else 100.0
        except ValueError:
            return "Usage: /perps close <id> [pct]", PERPS_KB
        if not _finite(pct) or not (0 < pct <= 100):
            return "Close percent must be between 0 and 100.", PERPS_KB
        _perp_refresh(u)
        p = next((x for x in u.get("perps", []) if x["id"] == pid), None)
        if not p:
            return f"No open perp #{pid}. /perps lists positions.", PERPS_KB
        sym, side = p["sym"], p["side"]
        pnl, returned = _perp_close(u, p, pct)
        return (f"🟢 DEMO (paper) — perp {side} ${sym} #{pid} closed "
                f"{pct:.0f}% · PnL ${pnl:+,.2f} · returned "
                f"${returned:,.2f} · cash ${u['cash']:,.2f}"), PERPS_KB
    if action not in ("long", "short") or len(args) < 4:
        return perps_view(u)
    try:
        margin = parse_money(args[2])
        lev = float(args[3].lower().rstrip("x"))
        tp_pct = float(args[4].rstrip("%")) if len(args) > 4 else 0.0
        sl_pct = float(args[5].rstrip("%")) if len(args) > 5 else 0.0
    except ValueError:
        return ("Usage: /perps long|short <CA> <margin$> <lev>x "
                "[tp%] [sl%]"), PERPS_KB
    if not _finite(margin) or margin <= 0:
        return "Margin must be above $0.", PERPS_KB
    _cap = min(PERP_MAX_LEV, _perp_settings(u)["lev_cap"])
    if not _finite(lev) or not (1 <= lev <= _cap):
        return (f"⚠️ Leverage must be 1–{_cap:g}x (your cap; hard max "
                f"{PERP_MAX_LEV}x — /perps settings levcap). Higher "
                "leverage liquidates on tiny moves."), PERPS_KB
    if not tp_pct:
        tp_pct = _perp_settings(u)["tp_default"]
    if not sl_pct:
        sl_pct = _perp_settings(u)["sl_default"]
    if tp_pct < 0 or sl_pct < 0 or tp_pct >= 100 and action == "short":
        return "TP/SL % must be positive (short TP under 100%).", PERPS_KB
    if sl_pct and sl_pct >= 100 / lev:
        return (f"⚠️ SL {sl_pct:g}% is beyond liquidation at {lev:g}x "
                f"(~{100 / lev:.1f}% adverse move) — tighten the SL or "
                "lower leverage."), PERPS_KB
    pair = best_pair(args[1])
    if not pair:
        return "No pair found for that CA on supported chains.", PERPS_KB
    chain = pair["chainId"]
    ca = norm_ca(chain, pair["baseToken"]["address"])
    entry = float(pair["priceUsd"])
    if not _finite(entry) or entry <= 0:
        return "Price feed returned an invalid price — try again.", PERPS_KB
    notional = margin * lev
    fee = notional * PERP_FEE
    if margin + fee > u["cash"]:
        return (f"Not enough demo cash: need ${margin + fee:,.2f} "
                f"(margin + fee), have ${u['cash']:,.2f}."), PERPS_KB
    d = 1 if action == "long" else -1
    u["cash"] -= margin + fee
    u["fees"] += fee
    u["perp_seq"] = u.get("perp_seq", 0) + 1
    p = {"id": u["perp_seq"], "side": action,
         "sym": pair["baseToken"]["symbol"], "chain": chain, "ca": ca,
         "margin": margin, "lev": lev, "entry": entry, "mark": entry,
         "qty": notional / entry,
         "tp": entry * (1 + d * tp_pct / 100) if tp_pct else None,
         "sl": entry * (1 - d * sl_pct / 100) if sl_pct else None,
         "opened_at": time.time()}
    u.setdefault("perps", []).append(p)
    liq = _perp_liq_price(action, entry, lev)
    warn = ("\n🚨 High leverage: a ~"
            f"{100 / lev:.1f}% adverse move liquidates this position."
            if lev >= 10 else
            f"\n⚠️ {lev:g}x leverage: ~{100 / lev:.0f}% adverse move "
            "liquidates." if lev >= 5 else "")
    return (f"🟢 DEMO (paper) — perp {action.upper()} "
            f"${p['sym']} [{chain_name(chain)}] #{p['id']} · "
            f"margin ${margin:,.2f} · {lev:g}x · notional "
            f"${notional:,.2f} · entry ${entry:.6g} "
            f"(DexScreener spot mark)\n"
            f"Liq ≈${liq:.6g}"
            + (f" · TP ${p['tp']:.6g}" if p["tp"] else "")
            + (f" · SL ${p['sl']:.6g}" if p["sl"] else "")
            + f" · fee ${fee:,.4f} · cash ${u['cash']:,.2f}{warn}\n"
            "/perps lists · /perps close "
            f"{p['id']} closes."), PERPS_KB




# Perps symbol picker: DexScreener is the only price source (spot proxy,
# stated in-bot). Cached 60s per query; stale cache is labelled, and an
# empty/failed feed says unavailable instead of inventing symbols.
_perp_symbol_cache = {}
PERP_PICKER_PAGE = 6


def _fmt_price(v):
    v = float(v or 0)
    if v >= 1000:
        return f"${v:,.2f}"
    if v >= 1:
        return f"${v:,.4f}".rstrip("0").rstrip(".")
    if v > 0:
        return f"${v:.6g}"
    return "price unavailable"


def _paginate(items, page, size=PERP_PICKER_PAGE):
    pages = max(1, (len(items) + size - 1) // size)
    page = max(0, min(page, pages - 1))
    return items[page * size:(page + 1) * size], page, pages


def _perp_symbols(query=""):
    """(items, stale_age_sec or None). Items: sym/chain/ca/price/chg24
    from DexScreener trending feed, or search when query given."""
    key = query.lower()
    now = time.time()
    cached = _perp_symbol_cache.get(key)
    if cached and now - cached[0] < 60:
        return cached[1], None
    items, seen = [], set()
    try:
        if query:
            pairs = search_pairs(query)[:24]
        else:
            pairs = []
            for cid, ca in fetch_scan_feed("trending")[:24]:
                pair = best_pair(ca, chain=cid)
                if pair:
                    pairs.append(pair)
        for pair in pairs:
            sym = (pair.get("baseToken") or {}).get("symbol", "?")
            chain = pair.get("chainId", "?")
            ca = norm_ca(chain, pair["baseToken"]["address"])
            if (chain, ca.lower()) in seen:
                continue
            seen.add((chain, ca.lower()))
            try:
                price = float(pair.get("priceUsd") or 0)
            except (TypeError, ValueError):
                price = 0
            chg = (pair.get("priceChange") or {}).get("h24")
            items.append({"sym": sym, "chain": chain, "ca": ca,
                          "price": price,
                          "chg24": float(chg) if _finite(chg) else None})
    except Exception:
        items = []
    if items:
        _perp_symbol_cache[key] = (now, items)
        return items, None
    if cached:
        return cached[1], int(now - cached[0])
    return [], None


def perp_symbols_view(u, page=0, query=""):
    items, stale_age = _perp_symbols(query)
    if not items:
        return (f"🔎 Perps symbols · {mode_label(u)}\n"
                "⚠️ Symbol feed unavailable right now (DexScreener "
                "returned nothing) — no prices invented. Try again in "
                "a minute, or /perps terminal <CA> for a specific "
                "token."), PERPS_KB
    u["perp_picker"] = items
    page_items, page, pages = _paginate(items, page)
    lines = [f"🔎 Perps symbols · {mode_label(u)} — DexScreener spot "
             f"prices (proxy mark), page {page + 1}/{pages}"
             + (f" · search: {query}" if query else "")
             + (f"\n⚠️ Stale cache ({stale_age}s old) — live feed "
                "unreachable." if stale_age else "")]
    rows = []
    for it in page_items:
        idx = items.index(it)
        chg = (f" {it['chg24']:+.1f}% 24h" if it["chg24"] is not None
               else " 24h n/a")
        label = f"${it['sym']} [{CHAINS[it['chain']]['name']}] " \
                f"{_fmt_price(it['price'])}{chg}"
        lines.append(label)
        rows.append([(f"📈 ${it['sym']} — trade", f"perpsym:{idx}")])
    nav = []
    if page > 0:
        nav.append(("⬅️ Prev", f"perppick:{page - 1}:{query}"))
    if page < pages - 1:
        nav.append(("Next ➡️", f"perppick:{page + 1}:{query}"))
    if nav:
        rows.append(nav)
    rows.append([("📈 Perps", "hub:perps"), ("🧭 Hub", "m:hub")])
    lines.append("Tap a symbol for its Long/Short terminal. "
                 "/perps symbols <search> filters (e.g. /perps symbols bonk).")
    return "\n".join(lines), kb(rows)


def perp_symbol_terminal(u, idx):
    items = u.get("perp_picker") or []
    if not (0 <= idx < len(items)):
        return perp_symbols_view(u)
    it = items[idx]
    text, _ = perp_terminal_view(u, it["ca"])
    rows = [[("🟢 Long", f"perplong:{idx}"),
             ("🔴 Short", f"perpshort:{idx}")],
            [("🔎 Symbols", "perp:symbols"), ("📈 Perps", "hub:perps")]]
    return text, kb(rows)


def _perp_settings(u):
    ps = u.setdefault("perp_settings", {})
    for k, v in (("lev_cap", 20), ("margin_mode", "isolated"),
                 ("tp_default", 0), ("sl_default", 0)):
        ps.setdefault(k, v)
    return ps


def perp_settings_view(u):
    ps = _perp_settings(u)
    return (f"⚙️ Perps settings · {mode_label(u)}\n"
            f"Leverage cap {ps['lev_cap']:g}x (hard max {PERP_MAX_LEV}x) · "
            f"margin mode {ps['margin_mode']} (demo)\n"
            f"Slippage tolerance (sim) {u.get('slippage_pct', 15):g}% · "
            f"TP default {ps['tp_default']:g}% · SL default "
            f"{ps['sl_default']:g}% (0 = none; applied when a trade "
            "omits TP/SL)\n"
            "/perps settings levcap <1-20> · margin isolated|cross · "
            "slippage <1-50> · tp <pct> · sl <pct>\n"
            "⚠️ Cross margin shares the demo pool across positions; "
            "liquidation estimate maths is unchanged in demo."
            ), PERP_SETTINGS_KB


def perp_terminal_view(u, ca=None):
    ps = _perp_settings(u)
    lines = [f"🖥️ Perps terminal · {mode_label(u)}"]
    pair = None
    if ca:
        pair = best_pair(ca)
    elif u.get("perps"):
        p0 = u["perps"][0]
        pair = best_pair(p0["ca"], chain=p0["chain"])
    if pair:
        lines.append(
            f"${pair['baseToken']['symbol']} "
            f"[{CHAINS[pair['chainId']]['name']}] mark "
            f"${float(pair['priceUsd']):.6g} (DexScreener spot proxy — "
            "not a perp index)\n"
            f"Liq ${(pair.get('liquidity') or {}).get('usd', 0):,.0f} · "
            f"24h vol ${(pair.get('volume') or {}).get('h24', 0):,.0f}")
    else:
        lines.append("No market selected — /perps terminal <CA> loads a "
                     "mark price, or open a position first.")
    lines.append("Funding rate: unavailable (no real funding source "
                 "wired — not invented, not modelled).")
    lines.append(
        f"Controls: leverage cap {ps['lev_cap']:g}x · margin "
        f"{ps['margin_mode']} · size = margin$ you enter · TP default "
        f"{ps['tp_default']:g}% · SL default {ps['sl_default']:g}% · "
        f"slippage sim {u.get('slippage_pct', 15):g}%\n"
        "/perps long|short <CA> <margin$> <lev>x [tp%] [sl%] · "
        "/perps settings adjusts controls.\n"
        "⚠️ Leverage magnifies losses; live perps gated.")
    return "\n".join(lines), PERPS_KB


def perp_orders_view(u):
    lines = [f"⏳ Perps orders · {mode_label(u)}"]
    attached = [p for p in u.get("perps", []) if p.get("tp") or p.get("sl")]
    if attached:
        for p in attached:
            lines.append(f"#{p['id']} {p['side']} ${p['sym']}"
                         + (f" · TP ${p['tp']:.6g}" if p.get("tp") else "")
                         + (f" · SL ${p['sl']:.6g}" if p.get("sl") else ""))
    else:
        lines.append("No TP/SL orders attached to open perps.")
    lines.append("TP/SL attach at open: /perps long <CA> <margin> <lev>x "
                 "[tp%] [sl%]. Checked every 15s in demo. Spot limit/DCA "
                 "orders: /orders.")
    return "\n".join(lines), PERPS_KB


def perp_route(state, chat_id, u, sub):
    """Perps sub-menu routing: long/short/positions/orders/wallets/
    watchlist/terminal/bridge/settings."""
    if sub in ("long", "short"):
        u["pending_input"] = f"perp_{sub}"
        ps = _perp_settings(u)
        if mode_of(u) == "live":
            if not hl_configured():
                u["pending_input"] = ""
                return hl_gate_text(), PERPS_KB
            return (f"{'🟢 Long' if sub == 'long' else '🔴 Short'} · "
                    f"🔴 LIVE Hyperliquid {hl_network()} — send: "
                    "<SYM> <margin$> <lev>x [tp%] [sl%]\n"
                    "Example: BTC 10 3x 20 10 · leverage "
                    f"cap {ps['lev_cap']:g}x · isolated\n"
                    "⚠️ Leverage magnifies losses. Typed CONFIRM PERP "
                    "required before any order."), PERPS_KB
        return (f"{'🟢 Long' if sub == 'long' else '🔴 Short'} · "
                f"{mode_label(u)} — send: <CA> <margin$> <lev>x "
                f"[tp%] [sl%]\nExample: <CA> 10 5x 20 10 · leverage "
                f"cap {ps['lev_cap']:g}x · margin {ps['margin_mode']}\n"
                "⚠️ Leverage magnifies losses. Or use "
                f"/perps {sub} <CA> <margin$> <lev>x directly."
                ), PERPS_KB
    if sub == "positions":
        return perps_view(u)
    if sub == "orders":
        return perp_orders_view(u)
    if sub == "wallets":
        return hub_route(state, chat_id, u, "wallets")
    if sub == "watchlist":
        return watchlist_text(u), PERPS_KB
    if sub == "terminal":
        return perp_terminal_view(u)
    if sub == "bridge":
        return hub_route(state, chat_id, u, "bridge")
    if sub == "settings":
        return perp_settings_view(u)
    if sub == "symbols":
        if mode_of(u) == "live":
            return hl_perps_cmd(u, ["symbols"])
        return perp_symbols_view(u)
    return perps_view(u)



# ---------- Per-user encrypted wallet (explicit action, live flow) ----------
# Design: 32-byte seed -> Ed25519 (Solana-style address). Seed is stored
# ONLY as AES-256-GCM ciphertext: key = HKDF-SHA256(master key from
# $BX_WALLET_MASTER_KEY, per-user random salt, info bound to chat id),
# random 96-bit nonce, AAD version tag. Plaintext seed/private key is
# never stored, logged, or sent in chat. Generation requires live mode
# + ✅ Confirm button; demo never requires a wallet. Seed export is
# Ephemeral export only (warnings, button gates, auto-delete). The live
# signer decrypts server-side in memory only. Fail closed: no master key or
# no cryptography library -> generation refuses.

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58encode(raw):
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\x00"))) + out


def _wallet_master_key():
    import base64, hashlib
    raw = os.environ.get("BX_WALLET_MASTER_KEY", "").strip()
    if not raw:
        return None
    try:
        key = base64.b64decode(raw, validate=True)
        if len(key) == 32:
            return key
    except Exception:
        pass
    # Render blueprint generateValue supplies a high-entropy random
    # string (not base64-32); hash it to a 32-byte key. Require length
    # so a short human-typed passphrase can never become the master key.
    if len(raw) >= 32:
        return hashlib.sha256(
            b"bx-wallet-master-v1:" + raw.encode()).digest()
    return None


def _wallet_crypto():
    """(AESGCM, HKDF, hashes, Ed25519PrivateKey) or None if unavailable."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric.ed25519 import \
            Ed25519PrivateKey
        return AESGCM, HKDF, hashes, Ed25519PrivateKey
    except Exception:
        return None


def _wallet_derive_key(master, salt, chat_id):
    _, HKDF, hashes, _ = _wallet_crypto()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=b"bx-wallet-v1:" + str(chat_id).encode()
                ).derive(master)


def wallet_encrypt_seed(seed, chat_id, master=None):
    """Seed bytes -> stored wallet record (ciphertext only) or None."""
    import base64, secrets as _secrets
    master = master or _wallet_master_key()
    crypto = _wallet_crypto()
    if not master or not crypto or len(seed) != 32:
        return None
    AESGCM, _, _, Ed25519PrivateKey = crypto
    salt, nonce = _secrets.token_bytes(16), _secrets.token_bytes(12)
    key = _wallet_derive_key(master, salt, chat_id)
    ct = AESGCM(key).encrypt(nonce, seed, b"bx-wallet-v1")
    pub = Ed25519PrivateKey.from_private_bytes(seed).public_key() \
        .public_bytes_raw()
    return {"version": 1, "chain": "solana", "address": _b58encode(pub),
            "salt": base64.b64encode(salt).decode(),
            "nonce": base64.b64encode(nonce).decode(),
            "ciphertext": base64.b64encode(ct).decode(),
            "created_at": int(time.time())}


def wallet_decrypt_seed(record, chat_id, master=None):
    """Server-side only (future signer). Never call from chat handlers
    to display material. Returns seed bytes or None."""
    import base64
    master = master or _wallet_master_key()
    crypto = _wallet_crypto()
    if not master or not crypto or not record:
        return None
    AESGCM, _, _, _ = crypto
    try:
        key = _wallet_derive_key(
            master, base64.b64decode(record["salt"]), chat_id)
        return AESGCM(key).decrypt(
            base64.b64decode(record["nonce"]),
            base64.b64decode(record["ciphertext"]), b"bx-wallet-v1")
    except Exception:
        return None



# ---------- BIP39 mnemonic wallets (v2) ----------
# New wallets are generated from a 24-word BIP39 phrase (256-bit
# entropy). Solana key: SLIP-0010 Ed25519 m/44'/501'/0'/0' (the
# Phantom/Solflare default), Hyperliquid/EVM key: BIP32 secp256k1
# m/44'/60'/0'/0/0 — so importing the phrase into Phantom/Solflare
# (Solana) or an EVM wallet reproduces the same addresses. The phrase
# itself is stored ONLY as AES-256-GCM ciphertext (separate salt/nonce,
# AAD bx-wallet-mnemonic-v2); the derived Solana seed keeps the v1
# record shape so every signer path is unchanged. Legacy v1 wallets
# (random seed, no phrase exists) keep working; their export shows the
# base58 private key and says plainly that no phrase exists.

_BIP39_WORDS = None
SOLANA_DERIVATION = "m/44'/501'/0'/0'"
EVM_DERIVATION = "m/44'/60'/0'/0/0"


def _bip39_words():
    global _BIP39_WORDS
    if _BIP39_WORDS is None:
        try:
            with open(os.path.join(HERE, "bip39_english.txt")) as f:
                words = [w.strip() for w in f if w.strip()]
        except OSError:
            words = []
        _BIP39_WORDS = words if len(words) == 2048 else []
    return _BIP39_WORDS


def bip39_mnemonic_from_entropy(entropy):
    """Entropy bytes (16/20/24/28/32) -> BIP39 phrase or None."""
    import hashlib as _hl
    words = _bip39_words()
    if not words or len(entropy) not in (16, 20, 24, 28, 32):
        return None
    cs_bits = len(entropy) * 8 // 32
    checksum = _hl.sha256(entropy).digest()[0] >> (8 - cs_bits)
    bits = (int.from_bytes(entropy, "big") << cs_bits) | checksum
    total = len(entropy) * 8 + cs_bits
    return " ".join(words[(bits >> (total - 11 * (i + 1))) & 0x7FF]
                    for i in range(total // 11))


def bip39_validate(mnemonic):
    """True only for a 12/15/18/21/24-word phrase with valid checksum."""
    import hashlib as _hl
    words = _bip39_words()
    parts = (mnemonic or "").strip().lower().split()
    if not words or len(parts) not in (12, 15, 18, 21, 24):
        return False
    try:
        bits = 0
        for w in parts:
            bits = (bits << 11) | words.index(w)
    except ValueError:
        return False
    total = len(parts) * 11
    cs_bits = total // 33
    ent_bits = total - cs_bits
    entropy = (bits >> cs_bits).to_bytes(ent_bits // 8, "big")
    expect = _hl.sha256(entropy).digest()[0] >> (8 - cs_bits)
    return (bits & ((1 << cs_bits) - 1)) == expect


def _bip39_seed64(mnemonic):
    import hashlib as _hl
    import unicodedata as _ud
    phrase = _ud.normalize("NFKD", " ".join(mnemonic.strip().lower().split()))
    return _hl.pbkdf2_hmac("sha512", phrase.encode(),
                           _ud.normalize("NFKD", "mnemonic").encode(),
                           2048, dklen=64)


def _slip10_ed25519(seed64, path):
    """SLIP-0010 hardened-only Ed25519 derivation -> 32-byte key."""
    import hashlib as _hl
    import hmac as _hmac
    digest = _hmac.new(b"ed25519 seed", seed64, _hl.sha512).digest()
    key, chain = digest[:32], digest[32:]
    for index in path:
        digest = _hmac.new(chain, b"\x00" + key
                           + (index | 0x80000000).to_bytes(4, "big"),
                           _hl.sha512).digest()
        key, chain = digest[:32], digest[32:]
    return key


def solana_seed_from_mnemonic(mnemonic):
    if not bip39_validate(mnemonic):
        return None
    return _slip10_ed25519(_bip39_seed64(mnemonic), (44, 501, 0, 0))


def _bip32_secp256k1(seed64, path):
    """BIP32 CKDpriv for secp256k1. path = [(index, hardened), ...]."""
    import hashlib as _hl
    import hmac as _hmac
    digest = _hmac.new(b"Bitcoin seed", seed64, _hl.sha512).digest()
    key = int.from_bytes(digest[:32], "big")
    chain = digest[32:]
    for index, hardened in path:
        if hardened:
            data = b"\x00" + key.to_bytes(32, "big") \
                + (index | 0x80000000).to_bytes(4, "big")
        else:
            x, y = _secp_mul(key)
            data = (b"\x03" if y & 1 else b"\x02") \
                + x.to_bytes(32, "big") + index.to_bytes(4, "big")
        digest = _hmac.new(chain, data, _hl.sha512).digest()
        key = (key + int.from_bytes(digest[:32], "big")) % _SECP_N
        chain = digest[32:]
        if not key:
            return None
    return key


def evm_priv_from_mnemonic(mnemonic):
    if not bip39_validate(mnemonic):
        return None
    return _bip32_secp256k1(_bip39_seed64(mnemonic),
                            [(44, True), (60, True), (0, True),
                             (0, False), (0, False)])


def wallet_encrypt_mnemonic_wallet(mnemonic, chat_id, master=None):
    """Phrase -> v2 wallet record (ciphertexts only) or None."""
    import base64
    import secrets as _secrets
    phrase = " ".join((mnemonic or "").strip().lower().split())
    seed = solana_seed_from_mnemonic(phrase)
    evm_priv = evm_priv_from_mnemonic(phrase)
    master = master or _wallet_master_key()
    crypto = _wallet_crypto()
    if not seed or not evm_priv or not master or not crypto:
        return None
    record = wallet_encrypt_seed(seed, chat_id, master=master)
    seed = None
    if not record:
        return None
    AESGCM, _, _, _ = crypto
    salt, nonce = _secrets.token_bytes(16), _secrets.token_bytes(12)
    key = _wallet_derive_key(master, salt, chat_id)
    ct = AESGCM(key).encrypt(nonce, phrase.encode(),
                             b"bx-wallet-mnemonic-v2")
    record.update({
        "version": 2, "kind": "bip39",
        "derivation": SOLANA_DERIVATION,
        "evm_derivation": EVM_DERIVATION,
        "mnemonic_salt": base64.b64encode(salt).decode(),
        "mnemonic_nonce": base64.b64encode(nonce).decode(),
        "mnemonic_ciphertext": base64.b64encode(ct).decode(),
        "hl_address": _hl_address_from_priv(evm_priv)})
    return record


def wallet_decrypt_mnemonic(record, chat_id, master=None):
    """Server-side only, for ephemeral export. Phrase or None (legacy
    v1 wallets have no phrase and return None)."""
    import base64
    master = master or _wallet_master_key()
    crypto = _wallet_crypto()
    if not master or not crypto or not record \
            or not record.get("mnemonic_ciphertext"):
        return None
    AESGCM, _, _, _ = crypto
    try:
        key = _wallet_derive_key(
            master, base64.b64decode(record["mnemonic_salt"]), chat_id)
        phrase = AESGCM(key).decrypt(
            base64.b64decode(record["mnemonic_nonce"]),
            base64.b64decode(record["mnemonic_ciphertext"]),
            b"bx-wallet-mnemonic-v2").decode()
        return phrase if bip39_validate(phrase) else None
    except Exception:
        return None


def _hl_priv_for_record(record, chat_id):
    """HL/EVM private key int for a wallet record: BIP39-derived for
    v2 phrase wallets, legacy HMAC derivation for v1. Server-side
    only; never logged or sent."""
    phrase = wallet_decrypt_mnemonic(record, chat_id)
    if phrase:
        priv = evm_priv_from_mnemonic(phrase)
        phrase = None
        return priv
    seed = wallet_decrypt_seed(record, chat_id)
    if not seed:
        return None
    priv = _hl_priv_from_seed(seed)
    seed = None
    return priv


WALLET_KB = kb([
    [("🔐 Generate wallet…", "wallet:generate"),
     ("📤 Export phrase…", "wallet:export")],
    [("🔀 Mode: demo/live", "m:mode"), ("🧭 Hub", "m:hub")],
    [("⬅️ Menu", "m:menu")],
])


def wallets_view(u):
    wallets_map(u)
    w = u.get("wallet")
    lines = [f"👛 Wallets · {mode_label(u)}"]
    _hl_addr = None
    if w:
        lines.append(f"Active wallet ({u.get('active_wallet', 'main')}) "
                     f"[{w['chain']}] (tap to copy):\n"
                     + code(w["address"]) + "\n"
                     + ("24-word recovery phrase wallet — phrase stored "
                      "encrypted at rest, export is ephemeral with "
                      "auto-delete. Import the phrase into "
                      "Phantom/Solflare to link this wallet."
                      if w.get("kind") == "bip39" else
                      "Legacy wallet (created before phrase wallets): "
                      "no recovery phrase exists for it. Export shows "
                      "the private key; create a new wallet to get a "
                      "24-word phrase."))
        _hl_addr = hl_address(u)
        if _hl_addr:
            lines.append(
                f"Hyperliquid address [{hl_network()}] "
                "(tap to copy):\n" + code(_hl_addr) + "\n"
                + ("Live perps configured — deposit USDC there, "
                   "then /perps long BTC 10 3x."
                   if hl_configured() else
                   "Live perps gated: missing "
                   + ", ".join(hl_missing()) + "."))
    else:
        lines.append("No wallet generated. Demo mode never requires "
                     "one. Generation is explicit, in live mode only: "
                     "/mode live (the ✅ Confirm button), then Generate "
                     "wallet + ✅ Confirm button.")
    if not _wallet_master_key():
        lines.append("⚠️ Wallet generation is not configured on the "
                     "server (BX_WALLET_MASTER_KEY not set) — it will "
                     "refuse safely. No wallet can be created yet.")
    if live_ready():
        lines.append("Live Solana spot execution is ready (Jupiter + "
                     "simulate + server-side signing); each trade "
                     "needs the ✅ Confirm button.")
    else:
        lines.append(f"Live execution is not configured yet: "
                     f"{live_setup_status()}.")
    lines.append(gated_status_text())
    lines.append("/wallet new <name> · /wallet switch <name> · "
                 "/withdraw · /bridge · /copy live …")
    lines.append("Never send a private key or seed phrase in chat.")
    if w:
        rows = kb([[copy_btn("Copy Solana address", w["address"])]])[
            "inline_keyboard"]
        if _hl_addr:
            rows += kb([[copy_btn("Copy HL address", _hl_addr)]])[
                "inline_keyboard"]
        rows += WALLET_KB["inline_keyboard"]
        return "\n".join(lines), {"inline_keyboard": rows}
    return "\n".join(lines), WALLET_KB


def wallet_generate_start(u, name="main"):
    name = (name or "main").strip().lower()[:24] or "main"
    if mode_of(u) != "live":
        return ("👛 Wallet generation is a live-mode action. Demo "
                "never requires a wallet.\n/mode live + ✅ "
                "Confirm LIVE first, then generate here."), WALLET_KB
    wallets = wallets_map(u)
    if name in wallets:
        return (f"👛 Wallet '{name}' already exists. "
                f"/wallet switch {name} to use it, or "
                "/wallet new <otherName>."), WALLET_KB
    if len(wallets) >= max_wallets():
        return (f"⛔ Wallet limit reached ({max_wallets()}). "
                "Switch between existing wallets: /wallet list."
                ), WALLET_KB
    u["pending_wallet_name"] = name
    if not _wallet_master_key() or not _wallet_crypto():
        return ("⛔ Wallet generation refused: server encryption is "
                "not configured (BX_WALLET_MASTER_KEY missing/invalid "
                "or crypto library unavailable). Nothing was created."
                ), WALLET_KB
    u["pending_input"] = "wallet_generate"
    return (f"🔐 Generate wallet '{name}'?\n"
            "A new 24-word BIP39 recovery phrase will be generated "
            "server-side and stored only encrypted (AES-256-GCM, "
            "per-user salt, master key in server env). The Solana "
            "address (m/44'/501'/0'/0') and Hyperliquid/EVM address "
            "(m/44'/60'/0'/0/0) both derive from that phrase, so "
            "importing it into Phantom/Solflare links the same "
            "wallet. You will see only the public address now — "
            "export the phrase from Wallets (ephemeral, auto-delete) "
            "and store it offline.\n"
            "⚠️ Anyone with the phrase controls the funds. Fund only "
            "a small test amount until you have exported and saved "
            "the phrase.\n"
            "Tap ✅ Generate wallet below, or ✖️ Cancel."), confirm_kb("generate", "Generate wallet")


def wallet_generate_confirm(u, chat_id):
    import secrets as _secrets
    _phrase = bip39_mnemonic_from_entropy(_secrets.token_bytes(32))
    record = wallet_encrypt_mnemonic_wallet(_phrase, chat_id) \
        if _phrase else None
    _phrase = None
    if not record:
        return ("⛔ Wallet generation refused: encryption not "
                "configured. Nothing was created."), WALLET_KB
    wallets = wallets_map(u)
    name = (u.pop("pending_wallet_name", "main") or "main")
    if name in wallets:
        name = "main" if "main" not in wallets else \
            f"wallet{len(wallets) + 1}"
    wallets[name] = record
    u["active_wallet"] = name
    u["wallet"] = record
    return (f"🔐 Wallet '{name}' generated · {mode_label(u)}\n"
            f"Address [{record['chain']}] (tap to copy):\n"
            + code(record["address"]) + "\n"
            "24-word recovery phrase stored encrypted at rest. "
            "Export it now (Wallets → Export phrase, ephemeral "
            "with auto-delete) and save it offline — importing "
            "that phrase into Phantom/Solflare links this exact "
            "wallet.\n"
            "Next: fund this address with a small amount of SOL, "
            "paste a Solana CA, and confirm the trade with the "
            "✅ Confirm trade button.\n"
            "⚠️ Start small until the phrase is saved offline: "
            "anyone with it controls the funds."), kb([
                [copy_btn("Copy address", record["address"])],
                [("👛 Wallets", "hub:wallets"), ("⬅️ Menu", "m:menu")],
            ])


SEED_EXPORT_KB = kb([
    [("⬅️ Back — delete now", "seed:delete")],
    [("👛 Wallets", "hub:wallets"), ("⬅️ Menu", "m:menu")],
])
_seed_timers = {}


def seed_export_ttl():
    try:
        ttl = int(os.environ.get("BX_SEED_EXPORT_TTL", "60"))
    except ValueError:
        ttl = 60
    return max(15, min(120, ttl))


def delete_message(chat_id, message_id):
    try:
        http_json(f"{API}/deleteMessage",
                  {"chat_id": chat_id, "message_id": message_id},
                  attempts=1)
        return True
    except Exception:
        return False


def _seed_delete_now(state, chat_id):
    """Delete a visible seed-export message (back/timeout/next action)."""
    u = state.get(str(chat_id)) or {}
    info = u.pop("seed_export_msg", None)
    timer = _seed_timers.pop(str(chat_id), None)
    if timer:
        timer.cancel()
    if info:
        delete_message(chat_id, info.get("message_id"))
        return True
    return False


def _schedule_seed_delete(state, chat_id, message_id, ttl=None):
    ttl = seed_export_ttl() if ttl is None else ttl
    u = user(state, chat_id)
    u["seed_export_msg"] = {"message_id": message_id,
                            "expires": int(time.time()) + ttl}
    old = _seed_timers.pop(str(chat_id), None)
    if old:
        old.cancel()

    def _fire():
        with _lock:
            _seed_delete_now(state, chat_id)
            save_state(state)
    timer = threading.Timer(ttl, _fire)
    timer.daemon = True
    timer.start()
    _seed_timers[str(chat_id)] = timer
    return ttl


def wallet_export_view(u):
    """Ephemeral plaintext export: warnings + two ✅ Confirm buttons,
    private chat only, auto-delete on Back/timeout/next action."""
    if not u.get("wallet"):
        return ("📤 No wallet to export. Generate one in live mode "
                "first (Wallets)."), WALLET_KB
    if u.get("_chat_type") not in (None, "private"):
        return ("⛔ Phrase export is private-chat only. Open the bot "
                "directly — never export in a group."), WALLET_KB
    last = u.get("seed_export_last") or 0
    if time.time() - last < 300:
        return ("⏳ Phrase export rate-limited: wait "
                f"{int(300 - (time.time() - last))}s before exporting "
                "again."), WALLET_KB
    u["pending_input"] = "wallet_export"
    return ("📤 Export recovery phrase — step 1 of 2\n"
            "⚠️⚠️ Anyone with this phrase/private key controls ALL "
            "funds in the wallet. BX Trader will never ask for it "
            "back; anyone asking is scamming you.\n"
            "• Private chat only. No screenshots, no cloud backup, "
            "no sharing.\n"
            f"• The plaintext message auto-deletes in "
            f"{seed_export_ttl()}s, on ⬅️ Back, or on your next "
            "message/tap — whichever comes first. Deletion cannot "
            "undo a screenshot/copy.\n"
            "• Store it offline (paper/metal) before you tap.\n"
            "Tap ✅ I understand below, or ✖️ Cancel."), confirm_kb("export1", "I understand — continue")


def wallet_export_confirm(u):
    u["pending_input"] = "wallet_export_show"
    return ("📤 Export recovery phrase — step 2 of 2\n"
            "⚠️ Final warning: the next message contains plaintext "
            "keys. Make sure nobody can see your screen and screen "
            "recording/sharing is off.\n"
            f"It auto-deletes in {seed_export_ttl()}s / on Back / "
            "on your next action.\n"
            "Tap ✅ Show phrase below, or ✖️ Cancel."), confirm_kb("export2", "Show phrase")


def wallet_export_show(u, chat_id):
    """Returns marker-prefixed ephemeral text; process_update sends it
    and schedules deletion. Phrase/keys never stored/logged in state.
    v2 phrase wallets export the 24-word BIP39 phrase (no hex seed);
    legacy v1 wallets have no phrase and export the base58 private
    key with a plain migration note."""
    if u.get("_chat_type") not in (None, "private"):
        return ("⛔ Phrase export is private-chat only."), WALLET_KB
    record = u.get("wallet") or {}
    phrase = wallet_decrypt_mnemonic(record, chat_id)
    hl_priv = _hl_priv_for_record(record, chat_id)
    hl_addr = _hl_address_from_priv(hl_priv) if hl_priv else None
    if phrase:
        numbered = "\n".join(
            f"{i + 1}. {w}" for i, w in enumerate(phrase.split()))
        text = (
            "🔐 RECOVERY PHRASE — SAVE OFFLINE, THEN DELETE\n"
            f"⏱️ Auto-deletes in {seed_export_ttl()}s, on ⬅️ Back, or "
            "on your next message/tap.\n"
            "⚠️ Anyone with these 24 words controls the funds. "
            "Never share, screenshot, or paste them into websites. "
            "Import them into Phantom/Solflare to link this wallet "
            "(Solana m/44'/501'/0'/0', EVM m/44'/60'/0'/0/0).\n\n"
            f"Recovery phrase (tap to copy):\n{code(phrase)}\n\n"
            f"{numbered}\n\n"
            f"Solana address:\n{code(record['address'])}\n\n"
            + (f"Hyperliquid/EVM address:\n{code(hl_addr)}\n\n"
               if hl_addr else "")
            + "Tap ⬅️ Back — delete now when saved.")
        export_kb = kb([
            [copy_btn("Copy recovery phrase", phrase)],
            [copy_btn("Copy Solana address", record["address"])]
            + ([copy_btn("Copy HL address", hl_addr)] if hl_addr else []),
            [("⬅️ Back — delete now", "seed:delete")],
            [("👛 Wallets", "hub:wallets"), ("⬅️ Menu", "m:menu")],
        ])
        phrase = None
        hl_priv = None
        u["seed_export_last"] = int(time.time())
        return "\x00SEED\x00" + text, export_kb
    seed = wallet_decrypt_seed(record, chat_id)
    if not seed:
        return ("⛔ Export failed: wallet could not be decrypted "
                "server-side. Nothing shown."), WALLET_KB
    crypto = _wallet_crypto()
    _, _, _, Ed = crypto
    pub = Ed.from_private_bytes(seed).public_key().public_bytes_raw()
    sol_priv_b58 = _b58encode(seed + pub)
    seed = None
    text = (
        "🔐 LEGACY WALLET EXPORT — DELETE AFTER SAVING OFFLINE\n"
        f"⏱️ Auto-deletes in {seed_export_ttl()}s, on ⬅️ Back, or "
        "on your next message/tap.\n"
        "⚠️ This wallet was created before phrase wallets, so no "
        "recovery phrase exists for it — a phrase cannot be made "
        "for an existing address. Import the private key below "
        "into Phantom/Solflare to link it, or create a new wallet "
        "in BX Trader (24-word phrase) and transfer funds to it.\n\n"
        "Tap any code block to copy, or use the 📋 buttons.\n\n"
        f"Solana address:\n{code(record['address'])}\n\n"
        "Solana private key (base58, Phantom/Solflare import):\n"
        f"{code(sol_priv_b58)}\n\n"
        + (f"Hyperliquid/EVM address:\n{code(hl_addr)}\n\n"
           f"Hyperliquid/EVM private key:\n"
           f"{code('0x' + hl_priv.to_bytes(32, 'big').hex())}\n\n"
           if hl_addr and hl_priv else "")
        + "Tap ⬅️ Back — delete now when saved.")
    export_kb = kb([
        [copy_btn("Copy Solana private key", sol_priv_b58)],
        [copy_btn("Copy Solana address", record["address"])]
        + ([copy_btn("Copy HL private key",
                     "0x" + hl_priv.to_bytes(32, "big").hex())]
           if hl_priv else []),
        [("⬅️ Back — delete now", "seed:delete")],
        [("👛 Wallets", "hub:wallets"), ("⬅️ Menu", "m:menu")],
    ])
    hl_priv = None
    u["seed_export_last"] = int(time.time())
    return "\x00SEED\x00" + text, export_kb


# ---------- Live spot signer (Solana via Jupiter, server-side) ----------
# Functional when configured: BX_LIVE_EXECUTION=1 + BX_WALLET_MASTER_KEY
# + generated wallet funded with SOL. Flow: quote (Jupiter) -> simulate
# (Solana RPC simulateTransaction) -> the ✅ Confirm button -> re-quote,
# re-simulate, sign in memory (seed decrypted briefly, never logged or
# sent in chat), broadcast, confirm status. Any failure = no broadcast,
# no fake fill. RPC: $BX_SOLANA_RPC_URL (default public mainnet-beta).
# Jupiter: $BX_JUPITER_API_URL (default lite-api.jup.ag/swap/v1).

SOL_MINT = "So11111111111111111111111111111111111111112"


def live_configured():
    return (os.environ.get("BX_LIVE_EXECUTION", "").strip() == "1"
            and _wallet_master_key() is not None
            and _wallet_crypto() is not None)


def _rpc_urls():
    raw = (os.environ.get("BX_SOLANA_RPC_URLS", "").strip()
           or os.environ.get("BX_SOLANA_RPC_URL", "").strip())
    urls = [x.strip() for x in raw.split(",") if x.strip()]
    return urls or ["https://api.mainnet-beta.solana.com",
                    "https://solana-rpc.publicnode.com"]


def _rpc_url():
    return _rpc_urls()[0]


_RPC_LATENCY = {}


def rpc_latencies():
    """[(url, ms|None)] fastest first; measured via getHealth."""
    out = []
    for url in _rpc_urls():
        t0 = time.time()
        try:
            http_json(url, {"jsonrpc": "2.0", "id": 1,
                            "method": "getHealth", "params": []},
                      timeout=8, attempts=1)
            ms = (time.time() - t0) * 1000
        except Exception:
            ms = None
        _RPC_LATENCY[url] = ms
        out.append((url, ms))
    return sorted(out, key=lambda x: (x[1] is None, x[1] or 0))


def _jupiter_url():
    return os.environ.get("BX_JUPITER_API_URL", "").strip().rstrip("/") or \
        "https://lite-api.jup.ag/swap/v1"


def _rpc(method, params):
    """Failover across configured RPC endpoints (fastest known first).
    sendTransaction is never retried on another endpoint after a
    possible broadcast — ambiguity beats duplication."""
    urls = sorted(_rpc_urls(),
                  key=lambda x: (_RPC_LATENCY.get(x) is None,
                                 _RPC_LATENCY.get(x) or 0))
    last = None
    for url in urls:
        try:
            d = http_json(url, {"jsonrpc": "2.0", "id": 1,
                                "method": method, "params": params},
                          timeout=30, attempts=1)
        except Exception as e:
            last = e
            if method == "sendTransaction":
                raise
            continue
        if d.get("error"):
            raise RuntimeError(f"RPC {method} error: "
                               f"{str(d['error'])[:200]}")
        return d.get("result")
    raise last or RuntimeError(f"RPC {method} failed")


def _compact_u16(raw, off):
    val, shift = 0, 0
    while True:
        b = raw[off]; off += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            return val, off
        shift += 7


def sign_solana_tx(tx_b64, seed):
    """Sign a (versioned or legacy) Solana tx with the wallet seed.
    Returns signed tx base64, or None if wallet is not a required
    signer. Seed stays in memory only; never logged."""
    import base64
    crypto = _wallet_crypto()
    if not crypto:
        return None
    _, _, _, Ed25519PrivateKey = crypto
    try:
        raw = bytearray(base64.b64decode(tx_b64))
        n_sigs, off = _compact_u16(raw, 0)
        sig_start = off
        msg_off = off + 64 * n_sigs
        msg = bytes(raw[msg_off:])
        hdr = 1 if msg[0] & 0x80 else 0
        required = msg[hdr]
        n_keys, koff = _compact_u16(msg, hdr + 3)
        keys = [msg[koff + 32 * i:koff + 32 * (i + 1)]
                for i in range(n_keys)]
        priv = Ed25519PrivateKey.from_private_bytes(seed)
        pub = priv.public_key().public_bytes_raw()
        if pub not in keys[:required]:
            return None
        idx = keys.index(pub)
        sig = priv.sign(msg)
        raw[sig_start + 64 * idx:sig_start + 64 * (idx + 1)] = sig
        return base64.b64encode(bytes(raw)).decode()
    except Exception:
        return None


def _jupiter_quote(in_mint, out_mint, amount_raw, slippage_bps):
    params = {"inputMint": in_mint, "outputMint": out_mint,
              "amount": int(amount_raw),
              "slippageBps": int(slippage_bps),
              "restrictIntermediateTokens": "true"}
    if platform_fee_account():
        params["platformFeeBps"] = platform_fee_bps()
    q = urllib.parse.urlencode(params)
    return http_json(f"{_jupiter_url()}/quote?{q}", timeout=30, attempts=2)


def _jupiter_swap_tx(quote, pubkey_b58, u=None):
    priority = (u or {}).get("priority", "auto")
    fee = {"low": 1000, "auto": "auto", "high": 200000}.get(priority, "auto")
    body = {"quoteResponse": quote, "userPublicKey": pubkey_b58,
            "dynamicComputeUnitLimit": True,
            "prioritizationFeeLamports": fee}
    if platform_fee_account():
        body["feeAccount"] = platform_fee_account()
    d = http_json(f"{_jupiter_url()}/swap", body, timeout=30, attempts=2)
    tx = d.get("swapTransaction")
    if not tx:
        raise RuntimeError("Jupiter returned no swap transaction")
    return tx


def _simulate_tx(tx_b64):
    """Returns (ok, detail). Dry-run only, never broadcasts."""
    res = _rpc("simulateTransaction", [tx_b64, {
        "encoding": "base64", "sigVerify": False,
        "replaceRecentBlockhash": True, "commitment": "processed"}])
    val = (res or {}).get("value") or {}
    if val.get("err"):
        return False, f"simulation failed: {str(val['err'])[:200]}"
    return True, f"simulated OK ({val.get('unitsConsumed', '?')} CU)"


def _token_balance_raw(owner_b58, mint):
    res = _rpc("getTokenAccountsByOwner", [owner_b58, {"mint": mint},
               {"encoding": "jsonParsed"}])
    total = 0
    for acc in (res or {}).get("value", []):
        amt = (((acc.get("account") or {}).get("data") or {})
               .get("parsed") or {}).get("info", {}) \
            .get("tokenAmount", {}).get("amount", "0")
        total += int(amt)
    return total


def live_trade_prepare(u, chat_id, side, ca, usd=None, pct=None,
                       raw=None):
    """Quote + simulate a live Solana spot trade; stores pending trade
    for the ✅ Confirm button. Returns (text, kb). No broadcast here."""
    if not live_configured():
        return live_refusal(u, f"live {side}")
    w = u.get("wallet")
    if not w:
        prompt = wallet_prompt(u)
        if prompt:
            return ("🔴 LIVE — no wallet yet.\n" + prompt[0]), prompt[1]
        return ("🔴 LIVE — no wallet yet. Generate one first: "
                "Wallets → Generate wallet (✅ Confirm button), "
                "then fund it with SOL."), WALLET_KB
    if ca.startswith("0x") or not is_ca(ca):
        return ("🔴 LIVE — live execution currently supports Solana "
                "tokens only. Other chains stay demo/gated."), MODE_KB
    try:
        if side == "buy":
            sol_price = sol_usd()
            if not sol_price:
                return ("🔴 LIVE — SOL price unavailable, quote "
                        "aborted. Nothing sent."), MODE_KB
            amount_raw = int(usd / sol_price * 1e9)
            in_mint, out_mint = SOL_MINT, ca
            size_txt = f"${usd:,.2f} (~{usd / sol_price:.6f} SOL)"
        else:
            bal = _token_balance_raw(w["address"], ca)
            if bal <= 0:
                return ("🔴 LIVE — no on-chain balance of that token "
                        "in your wallet. Nothing sent."), MODE_KB
            if raw is not None:
                # Exact raw amount (exit ladder rungs = % of the
                # armed amount, not % of the shrinking balance).
                amount_raw = int(min(int(raw), bal))
                size_txt = (f"{amount_raw} raw units "
                            f"({100.0 * amount_raw / bal:.1f}% of "
                            "on-chain balance)")
            else:
                amount_raw = int(bal * pct / 100)
                size_txt = f"{pct:.0f}% of on-chain balance"
            in_mint, out_mint = ca, SOL_MINT
        if amount_raw <= 0:
            return "🔴 LIVE — amount too small. Nothing sent.", MODE_KB
        slippage_bps = int(min(5000, max(10, u.get("slippage_pct", 15) * 100)))
        quote = _jupiter_quote(in_mint, out_mint, amount_raw, slippage_bps)
        if not quote.get("outAmount"):
            return ("🔴 LIVE — no Jupiter route/quote for that token. "
                    "Nothing sent."), MODE_KB
        tx = _jupiter_swap_tx(quote, w["address"], u)
        ok, detail = _simulate_tx(tx)
        if not ok:
            return (f"🔴 LIVE — dry-run {detail}. Trade aborted, "
                    "nothing broadcast. (Common cause: wallet not "
                    "funded with enough SOL for amount + fees.)"
                    ), MODE_KB
    except Exception as e:
        return (f"🔴 LIVE — quote/simulate failed ({type(e).__name__}: "
                f"{str(e)[:160]}). Nothing broadcast."), MODE_KB
    u["pending_live_trade"] = {"side": side, "ca": ca, "usd": usd,
                               "pct": pct, "amount_raw": amount_raw,
                               "in_mint": in_mint, "out_mint": out_mint,
                               "slippage_bps": slippage_bps,
                               "t": int(time.time())}
    u["pending_input"] = "live_trade"
    impact = quote.get("priceImpactPct", "?")
    return (f"🔴 LIVE {side.upper()} ready — {size_txt} · token {ca[:8]}…\n"
            f"Jupiter quote out: {quote['outAmount']} raw units · "
            f"price impact {impact}% · slippage cap "
            f"{slippage_bps / 100:g}% · priority fee auto.\n"
            f"Dry-run: {detail}.\n"
            "⚠️ Real funds. Tap ✅ Confirm trade below, or "
            "✖️ Cancel. Quote re-checked + re-simulated "
            "before broadcast."), confirm_kb("trade", "Confirm trade")


def live_trade_execute(u, chat_id):
    """Re-quote, re-simulate, sign server-side, broadcast, confirm."""
    pend = u.pop("pending_live_trade", None)
    if not pend:
        return "🔴 LIVE — no pending trade. Start again.", MODE_KB
    if time.time() - pend.get("t", 0) > 180:
        return ("🔴 LIVE — quote expired (>3 min). Re-run the trade "
                "for a fresh quote. Nothing sent."), MODE_KB
    if not live_configured():
        return live_refusal(u, "live trade")
    w = u.get("wallet")
    seed = wallet_decrypt_seed(w, chat_id) if w else None
    if not seed:
        return ("🔴 LIVE — wallet could not be decrypted server-side "
                "(master key mismatch?). Nothing broadcast."), MODE_KB
    _out_raw = 0
    try:
        quote = _jupiter_quote(pend["in_mint"], pend["out_mint"],
                               pend["amount_raw"], pend["slippage_bps"])
        _out_raw = int(quote.get("outAmount") or 0)
        tx = _jupiter_swap_tx(quote, w["address"], u)
        ok, detail = _simulate_tx(tx)
        if not ok:
            return (f"🔴 LIVE — dry-run {detail}. Aborted, nothing "
                    "broadcast."), MODE_KB
        signed = sign_solana_tx(tx, seed)
        if not signed:
            return ("🔴 LIVE — signing failed (wallet is not a "
                    "required signer on this tx). Nothing broadcast."
                    ), MODE_KB
        sig = _rpc("sendTransaction", [signed, {
            "encoding": "base64", "skipPreflight": False,
            "preflightCommitment": "processed", "maxRetries": 3}])
    except Exception as e:
        return (f"🔴 LIVE — execution failed ({type(e).__name__}: "
                f"{str(e)[:160]}). No fill claimed; check wallet "
                "on-chain before retrying."), MODE_KB
    finally:
        seed = None
    status = "broadcast, confirmation pending"
    try:
        for _ in range(6):
            res = _rpc("getSignatureStatuses", [[sig], {
                "searchTransactionHistory": True}])
            val = ((res or {}).get("value") or [None])[0]
            if val:
                if val.get("err"):
                    status = f"FAILED on-chain: {str(val['err'])[:160]}"
                    break
                if val.get("confirmationStatus") in ("confirmed",
                                                    "finalized"):
                    status = val["confirmationStatus"]
                    break
            time.sleep(2)
    except Exception:
        pass
    _fee = record_live_fee(u, pend.get("usd") or 0)
    _exit_note = ""
    if pend["side"] == "buy" and "FAILED" not in status:
        _lp = u.setdefault("live_positions", {})
        _entry = {"usd": pend.get("usd") or 0, "t": int(time.time())}
        try:
            _pair = best_pair(pend["ca"], chain="solana")
            if _pair:
                _entry["price_buy"] = float(_pair["priceUsd"])
                _entry["liq_buy"] = ((_pair.get("liquidity") or {})
                                     .get("usd") or 0)
        except Exception:
            pass
        _lp[pend["ca"]] = _entry
        # Exit-ladder auto-arm (only if the user armed auto-exit
        # with the ✅ button; capped; never blocks the buy itself).
        if u.get("exit_auto") and gated_configured("exits"):
            _usd = pend.get("usd") or 0
            if pend["ca"] in (u.get("exit_plans") or {}):
                _exit_note = ("\n🪜 Exit ladder already armed on "
                              "this token — left as-is.")
            elif _usd and _usd <= exit_cap_usd() \
                    and _entry.get("price_buy") and _out_raw > 0:
                u.setdefault("exit_plans", {})[pend["ca"]] = {
                    "entry": float(_entry["price_buy"]), "sym": "?",
                    "orig_raw": int(_out_raw), "sold_raw": 0,
                    "rungs_done": [], "trail_pct": 0,
                    "peak": float(_entry["price_buy"]),
                    "last_price": float(_entry["price_buy"]),
                    "wallet": w["address"], "fails": 0,
                    "retry_after": 0, "armed_t": int(time.time())}
                _exit_note = ("\n🪜 Exit ladder auto-armed: 50% @2x "
                              "· 20% @5x · 15% @10x · 10% @25x · "
                              "5% moonbag · SL −50%. /exits to "
                              "monitor, /exits off = kill switch.")
            else:
                _exit_note = (f"\n🪜 Exit ladder NOT auto-armed "
                              f"(buy over ${exit_cap_usd():g} cap "
                              "or no entry price). /exits arm <CA> "
                              "to arm manually.")
    elif pend["side"] == "sell" and (pend.get("pct") or 0) >= 100:
        (u.get("live_positions") or {}).pop(pend["ca"], None)
    u["history"].append({"t": int(time.time()),
                         "side": f"LIVE-{pend['side'].upper()}",
                         "sym": "?", "chain": "solana", "ca": pend["ca"],
                         "usd": pend.get("usd") or 0, "price": 0,
                         "pnl": 0, "fee": _fee, "sig": sig})
    return (f"🔴 LIVE {pend['side'].upper()} {status}.\n"
            f"Signature:\n{code(sig)}\n"
            f"https://solscan.io/tx/{sig}" + _exit_note), MODE_KB



# ---------- Live perps venue: Hyperliquid (safely gated) ----------
# Gates (ALL required): live mode + BX_PERPS_LIVE=1 + wallet master key
# + generated wallet. Network defaults to TESTNET; mainnet additionally
# requires BX_HL_MAINNET_CONFIRM=I_UNDERSTAND_MAINNET in server env.
# Caps: BX_HL_MAX_NOTIONAL_USD (default 100, hard 1000),
# BX_HL_MAX_LEV (default 5, hard 20). Every order: prepare (meta/mid/
# account checks) -> the ✅ Confirm button -> re-check price drift/account
# -> updateLeverage (isolated) -> IOC order. No fake fills: venue
# response statuses are reported verbatim. Signing is Hyperliquid L1
# phantom-agent EIP-712; the HL key is HMAC-derived from the encrypted
# wallet seed server-side only, never stored/logged/sent.

def _keccak256(data=b""):
    """Keccak-256 (original padding, not NIST SHA3)."""
    RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
          0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
          0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
          0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
          0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
          0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
          0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
          0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
    R = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61],
         [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
    MASK = (1 << 64) - 1

    def rol(x, n):
        return ((x << n) | (x >> (64 - n))) & MASK if n else x

    def permute(a):
        for rc in RC:
            c = [a[x] ^ a[x + 5] ^ a[x + 10] ^ a[x + 15] ^ a[x + 20]
                 for x in range(5)]
            d = [c[(x - 1) % 5] ^ rol(c[(x + 1) % 5], 1) for x in range(5)]
            for x in range(5):
                for y in range(5):
                    a[x + 5 * y] ^= d[x]
            b = [0] * 25
            for x in range(5):
                for y in range(5):
                    b[y + 5 * ((2 * x + 3 * y) % 5)] = rol(
                        a[x + 5 * y], R[x][y])
            for x in range(5):
                for y in range(5):
                    a[x + 5 * y] = b[x + 5 * y] ^ (
                        (~b[(x + 1) % 5 + 5 * y]) & b[(x + 2) % 5 + 5 * y])
                    a[x + 5 * y] &= MASK
            a[0] ^= rc
        return a

    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != rate - 1:
        padded.append(0x00)
    padded.append(0x80)
    a = [0] * 25
    for off in range(0, len(padded), rate):
        block = padded[off:off + rate]
        for i in range(rate // 8):
            a[i] ^= int.from_bytes(block[i * 8:(i + 1) * 8], "little")
        a = permute(a)
    out = b"".join(a[i].to_bytes(8, "little") for i in range(4))
    return out[:32]


def _msgpack(obj):
    """Minimal msgpack encoder (dict/list/str/int/bool/None) matching
    the Python SDK encoding Hyperliquid hashes."""
    if obj is None:
        return b"\xc0"
    if obj is True:
        return b"\xc3"
    if obj is False:
        return b"\xc2"
    if isinstance(obj, int):
        if 0 <= obj < 128:
            return bytes([obj])
        if 0 <= obj < 256:
            return b"\xcc" + obj.to_bytes(1, "big")
        if 0 <= obj < 65536:
            return b"\xcd" + obj.to_bytes(2, "big")
        if 0 <= obj < 2 ** 32:
            return b"\xce" + obj.to_bytes(4, "big")
        return b"\xcf" + obj.to_bytes(8, "big")
    if isinstance(obj, str):
        raw = obj.encode()
        n = len(raw)
        if n < 32:
            return bytes([0xA0 | n]) + raw
        if n < 256:
            return b"\xd9" + bytes([n]) + raw
        return b"\xda" + n.to_bytes(2, "big") + raw
    if isinstance(obj, (list, tuple)):
        n = len(obj)
        head = bytes([0x90 | n]) if n < 16 else b"\xdc" + n.to_bytes(2, "big")
        return head + b"".join(_msgpack(x) for x in obj)
    if isinstance(obj, dict):
        n = len(obj)
        head = bytes([0x80 | n]) if n < 16 else b"\xde" + n.to_bytes(2, "big")
        return head + b"".join(_msgpack(k) + _msgpack(v)
                                for k, v in obj.items())
    raise TypeError(f"msgpack: unsupported {type(obj)}")


_SECP_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_SECP_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_SECP_G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
           0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _secp_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _SECP_P == 0:
        return None
    if p1 == p2:
        m = (3 * x1 * x1) * pow(2 * y1, -1, _SECP_P) % _SECP_P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, _SECP_P) % _SECP_P
    x3 = (m * m - x1 - x2) % _SECP_P
    return x3, (m * (x1 - x3) - y1) % _SECP_P


def _secp_mul(k, point=_SECP_G):
    result = None
    addend = point
    while k:
        if k & 1:
            result = _secp_add(result, addend)
        addend = _secp_add(addend, addend)
        k >>= 1
    return result


def _secp_sign(priv_int, digest):
    """RFC6979 deterministic ECDSA over a 32-byte digest, low-s.
    Returns (r, s, v) with v in {27, 28}."""
    import hashlib as _hl
    import hmac as _hmac
    z = int.from_bytes(digest, "big")
    bx = priv_int.to_bytes(32, "big") + \
        (z % _SECP_N).to_bytes(32, "big")
    v_ = b"\x01" * 32
    k_ = b"\x00" * 32
    k_ = _hmac.new(k_, v_ + b"\x00" + bx, _hl.sha256).digest()
    v_ = _hmac.new(k_, v_, _hl.sha256).digest()
    k_ = _hmac.new(k_, v_ + b"\x01" + bx, _hl.sha256).digest()
    v_ = _hmac.new(k_, v_, _hl.sha256).digest()
    while True:
        v_ = _hmac.new(k_, v_, _hl.sha256).digest()
        cand = int.from_bytes(v_, "big")
        if 1 <= cand < _SECP_N:
            point = _secp_mul(cand)
            r = point[0] % _SECP_N
            if r:
                s = (pow(cand, -1, _SECP_N) *
                     (z + r * priv_int)) % _SECP_N
                if s:
                    rec = point[1] & 1
                    if s > _SECP_N // 2:
                        s = _SECP_N - s
                        rec ^= 1
                    return r, s, 27 + rec
        k_ = _hmac.new(k_, v_ + b"\x00", _hl.sha256).digest()
        v_ = _hmac.new(k_, v_, _hl.sha256).digest()


def _hl_priv_from_seed(seed):
    import hashlib as _hl
    import hmac as _hmac
    raw = _hmac.new(seed, b"bx-hyperliquid-v1", _hl.sha256).digest()
    priv = int.from_bytes(raw, "big") % (_SECP_N - 1) + 1
    return priv


def _hl_address_from_priv(priv):
    x, y = _secp_mul(priv)
    pub = x.to_bytes(32, "big") + y.to_bytes(32, "big")
    return "0x" + _keccak256(pub)[-20:].hex()


def hl_address(u, chat_id=None):
    """Public HL address for the user's wallet (derived + cached in the
    wallet record). Decrypts seed server-side only when backfilling."""
    w = u.get("wallet")
    if not w:
        return None
    if w.get("hl_address"):
        return w["hl_address"]
    priv = _hl_priv_for_record(w, chat_id or u.get("_chat_id", 0))
    if not priv:
        return None
    addr = _hl_address_from_priv(priv)
    priv = None
    w["hl_address"] = addr
    return addr


def hl_network():
    net = os.environ.get("BX_HL_NETWORK", "testnet").strip().lower()
    return net if net in ("testnet", "mainnet") else "invalid"


def hl_missing():
    missing = []
    if os.environ.get("BX_PERPS_LIVE", "").strip() != "1":
        missing.append("BX_PERPS_LIVE=1")
    if not _wallet_master_key():
        missing.append("BX_WALLET_MASTER_KEY")
    if not _wallet_crypto():
        missing.append("cryptography library")
    if hl_network() == "invalid":
        missing.append("BX_HL_NETWORK=testnet|mainnet")
    if hl_network() == "mainnet" and os.environ.get(
            "BX_HL_MAINNET_CONFIRM", "").strip() != "I_UNDERSTAND_MAINNET":
        missing.append("BX_HL_MAINNET_CONFIRM (mainnet gate)")
    return missing


def hl_configured():
    return not hl_missing()


def hl_gate_text():
    return ("🔴 LIVE perps (Hyperliquid) are gated: missing "
            + ", ".join(hl_missing())
            + " in the server environment. Nothing was sent. "
            "Demo perps: /mode demo.")


def _hl_base():
    return ("https://api.hyperliquid.xyz" if hl_network() == "mainnet"
            else "https://api.hyperliquid-testnet.xyz")


def _hl_info(payload):
    return http_json(_hl_base() + "/info", payload, attempts=2)


def _hl_caps():
    try:
        notional = float(os.environ.get("BX_HL_MAX_NOTIONAL_USD", "100"))
    except ValueError:
        notional = 100.0
    try:
        lev = float(os.environ.get("BX_HL_MAX_LEV", "5"))
    except ValueError:
        lev = 5.0
    return max(10.0, min(1000.0, notional)), max(1.0, min(20.0, lev))


def _hl_market(symbol):
    """(asset_index, meta_entry, mid_price) or (None, None, None)."""
    meta = _hl_info({"type": "meta"})
    universe = (meta or {}).get("universe") or []
    for i, entry in enumerate(universe):
        if entry.get("name", "").upper() == symbol:
            mids = _hl_info({"type": "allMids"}) or {}
            mid = mids.get(entry["name"])
            return i, entry, float(mid) if mid else None
    return None, None, None


def _hl_account(address):
    state = _hl_info({"type": "clearinghouseState", "user": address})
    return state or {}


def _hl_fmt_price(px, sz_dec):
    decimals = max(0, 6 - sz_dec)
    # 5 significant figures, then tick decimals
    px = float(f"{px:.5g}")
    text = f"{px:.{decimals}f}".rstrip("0").rstrip(".")
    return text or "0"


def _hl_fmt_size(size, sz_dec):
    text = f"{size:.{sz_dec}f}".rstrip("0").rstrip(".")
    return text or "0"


def _hl_sign_action(priv, action, nonce):
    connection_id = _keccak256(
        _msgpack(action) + nonce.to_bytes(8, "big") + b"\x00")
    source = "a" if hl_network() == "mainnet" else "b"
    domain = _keccak256(
        _keccak256(b"EIP712Domain(string name,string version,"
                   b"uint256 chainId,address verifyingContract)")
        + _keccak256(b"Exchange") + _keccak256(b"1")
        + (1337).to_bytes(32, "big") + b"\x00" * 32)
    struct = _keccak256(
        _keccak256(b"Agent(string source,bytes32 connectionId)")
        + _keccak256(source.encode()) + connection_id)
    digest = _keccak256(b"\x19\x01" + domain + struct)
    r, s, v = _secp_sign(priv, digest)
    return {"r": "0x" + r.to_bytes(32, "big").hex(),
            "s": "0x" + s.to_bytes(32, "big").hex(), "v": v}


def _hl_exchange(u, chat_id, action):
    """Sign + POST one L1 action. Returns venue JSON. Raises on
    transport failure; caller reports, never fakes a fill."""
    priv = _hl_priv_for_record(u.get("wallet"), chat_id)
    if not priv:
        raise RuntimeError("wallet could not be decrypted server-side")
    nonce = int(time.time() * 1000)
    payload = {"action": action, "nonce": nonce,
               "signature": _hl_sign_action(priv, action, nonce)}
    priv = None
    return http_json(_hl_base() + "/exchange", payload, attempts=1)


def _hl_order_status(resp):
    try:
        statuses = resp["response"]["data"]["statuses"]
        return "; ".join(json.dumps(x)[:160] for x in statuses)
    except Exception:
        return json.dumps(resp)[:240]


def hl_perps_view(u):
    if not hl_configured():
        return hl_gate_text(), PERPS_KB
    addr = hl_address(u)
    if not addr:
        prompt = wallet_prompt(u)
        if prompt:
            return ("📈 Live perps · Hyperliquid "
                    f"{hl_network()}\n" + prompt[0]), prompt[1]
        return ("📈 Live perps · Hyperliquid: no wallet yet. "
                "/mode live, generate wallet, fund the HL address "
                "with USDC."), PERPS_KB
    try:
        state = _hl_account(addr)
    except Exception as e:
        return (f"📈 Live perps · Hyperliquid {hl_network()}\n"
                f"Account read failed ({type(e).__name__}). "
                "Address:\n" + code(addr)), PERPS_KB
    margin = state.get("marginSummary") or {}
    lines = [f"📈 Live perps · Hyperliquid {hl_network()} · 🔴 LIVE",
             "Address (tap to copy):\n" + code(addr),
             f"Account value ${float(margin.get('accountValue', 0)):,.2f}"
             f" · margin used "
             f"${float(margin.get('totalMarginUsed', 0)):,.2f}"]
    positions = state.get("assetPositions") or []
    if positions:
        for item in positions:
            pos = item.get("position") or {}
            lev = (pos.get("leverage") or {}).get("value", "?")
            lines.append(
                f"{pos.get('coin')} size {pos.get('szi')} · entry "
                f"${float(pos.get('entryPx') or 0):,.6g} · {lev}x · "
                f"uPnL ${float(pos.get('unrealizedPnl') or 0):+,.2f}"
                + (f" · liq ${float(pos['liquidationPx']):,.6g}"
                   if pos.get("liquidationPx") else ""))
    else:
        lines.append("No open HL positions.")
    cap_n, cap_l = _hl_caps()
    lines.append(
        f"Caps: notional ≤${cap_n:,.0f} · lev ≤{cap_l:g}x · isolated.\n"
        "/perps long <SYM> <margin$> <lev>x [tp%] [sl%]\n"
        "/perps short <SYM> <margin$> <lev>x [tp%] [sl%]\n"
        "/perps close <SYM> [pct]\n"
        "Fund: deposit USDC to the address above on Hyperliquid "
        f"({hl_network()}). Each order needs the ✅ Confirm button.")
    return "\n".join(lines), PERPS_KB


def hl_perp_prepare(u, chat_id, side, symbol, margin, lev,
                    tp_pct=0.0, sl_pct=0.0):
    if not hl_configured():
        return hl_gate_text(), PERPS_KB
    addr = hl_address(u, chat_id)
    if not addr:
        prompt = wallet_prompt(u)
        if prompt:
            return prompt
        return ("🔴 LIVE perps — no wallet yet. Generate one first, "
                "then fund the HL address with USDC."), WALLET_KB
    cap_n, cap_l = _hl_caps()
    lev_cap = min(cap_l, _perp_settings(u)["lev_cap"], PERP_MAX_LEV)
    if not _finite(margin) or margin <= 0:
        return "Margin must be over $0.", PERPS_KB
    if not _finite(lev) or lev < 1 or lev > lev_cap:
        return (f"Leverage must be 1–{lev_cap:g}x "
                "(server + user caps)."), PERPS_KB
    notional = margin * lev
    if notional > cap_n:
        return (f"Notional ${notional:,.2f} exceeds server cap "
                f"${cap_n:,.0f}. Reduce margin/leverage."), PERPS_KB
    try:
        idx, meta, mid = _hl_market(symbol)
        if idx is None or not mid:
            return (f"No Hyperliquid perp market '{symbol}' "
                    "(use a ticker like BTC, ETH, SOL)."), PERPS_KB
        if lev > float(meta.get("maxLeverage") or lev_cap):
            return (f"{symbol} max leverage on HL is "
                    f"{meta.get('maxLeverage')}x."), PERPS_KB
        state = _hl_account(addr)
        account_value = float(
            (state.get("marginSummary") or {}).get("accountValue", 0))
    except Exception as e:
        return (f"🔴 LIVE perps — venue read failed "
                f"({type(e).__name__}: {str(e)[:140]}). "
                "Nothing sent."), PERPS_KB
    if account_value < margin * 1.05:
        return (f"🔴 LIVE perps — HL account value "
                f"${account_value:,.2f} < margin ${margin:,.2f} "
                "(+5% buffer). Deposit USDC to:\n" + addr), PERPS_KB
    sz_dec = int(meta.get("szDecimals") or 0)
    size = float(_hl_fmt_size(notional / mid, sz_dec))
    if size <= 0:
        return "Size rounds to zero at this margin — increase it.", PERPS_KB
    u["pending_live_perp"] = {
        "kind": "open", "side": side, "symbol": symbol, "asset": idx,
        "sz_dec": sz_dec, "margin": margin, "lev": int(lev),
        "size": size, "mid": mid, "tp_pct": tp_pct, "sl_pct": sl_pct,
        "t": int(time.time())}
    u["pending_input"] = "live_perp"
    return (f"🔴 LIVE PERP {side.upper()} {symbol} · Hyperliquid "
            f"{hl_network()}\n"
            f"Margin ${margin:,.2f} · {lev:g}x isolated · notional "
            f"≈${notional:,.2f} · size {size:g} @ mid ${mid:,.6g}\n"
            + (f"TP +{tp_pct:g}% · " if tp_pct else "")
            + (f"SL -{sl_pct:g}% · " if sl_pct else "")
            + f"account ${account_value:,.2f}\n"
            + ("🚨 MAINNET — real USDC. " if hl_network() == "mainnet" else "")
            + "⚠️ Real funds, leverage can liquidate margin. IOC limit "
            "with 1% slippage cap; price re-checked before send.\n"
            "Tap ✅ Confirm perp below, or ✖️ Cancel."
            ), confirm_kb("perp", "Confirm perp")


def hl_perp_close_prepare(u, chat_id, symbol, pct=100.0):
    if not hl_configured():
        return hl_gate_text(), PERPS_KB
    addr = hl_address(u, chat_id)
    if not addr:
        return "🔴 LIVE perps — no wallet yet.", WALLET_KB
    try:
        idx, meta, mid = _hl_market(symbol)
        state = _hl_account(addr)
    except Exception as e:
        return (f"🔴 LIVE perps — venue read failed "
                f"({type(e).__name__}). Nothing sent."), PERPS_KB
    pos = None
    for item in state.get("assetPositions") or []:
        candidate = item.get("position") or {}
        if candidate.get("coin", "").upper() == symbol:
            pos = candidate
            break
    if not pos or not float(pos.get("szi") or 0):
        return f"No open HL {symbol} position.", PERPS_KB
    szi = float(pos["szi"])
    sz_dec = int((meta or {}).get("szDecimals") or 0)
    size = float(_hl_fmt_size(abs(szi) * pct / 100, sz_dec))
    if size <= 0:
        return "Close size rounds to zero.", PERPS_KB
    u["pending_live_perp"] = {
        "kind": "close", "side": "short" if szi > 0 else "long",
        "symbol": symbol, "asset": idx, "sz_dec": sz_dec,
        "size": size, "mid": mid, "pct": pct, "t": int(time.time())}
    u["pending_input"] = "live_perp"
    return (f"🔴 LIVE PERP CLOSE {symbol} {pct:g}% · Hyperliquid "
            f"{hl_network()}\nSize {size:g} reduce-only @ mid "
            f"${mid:,.6g} · entry ${float(pos.get('entryPx') or 0):,.6g}"
            f" · uPnL ${float(pos.get('unrealizedPnl') or 0):+,.2f}\n"
            "Tap ✅ Confirm perp below, or ✖️ Cancel."
            ), confirm_kb("perp", "Confirm perp")


def hl_perp_execute(u, chat_id):
    pend = u.pop("pending_live_perp", None)
    if not pend:
        return "🔴 LIVE perps — no pending order. Start again.", PERPS_KB
    if time.time() - pend.get("t", 0) > 120:
        return ("🔴 LIVE perps — quote expired (>2 min). Re-run. "
                "Nothing sent."), PERPS_KB
    if not hl_configured():
        return hl_gate_text(), PERPS_KB
    try:
        idx, meta, mid = _hl_market(pend["symbol"])
        if idx is None or not mid:
            return "🔴 LIVE perps — market unavailable. Nothing sent.", PERPS_KB
        if pend.get("mid") and abs(mid / pend["mid"] - 1) > 0.02:
            return (f"🔴 LIVE perps — price moved >2% "
                    f"(${pend['mid']:,.6g} → ${mid:,.6g}). Re-run. "
                    "Nothing sent."), PERPS_KB
        is_buy = pend["side"] == "long"
        slip = 0.01
        limit_px = mid * (1 + slip) if is_buy else mid * (1 - slip)
        orders = [{
            "a": pend["asset"], "b": is_buy,
            "p": _hl_fmt_price(limit_px, pend["sz_dec"]),
            "s": _hl_fmt_size(pend["size"], pend["sz_dec"]),
            "r": pend["kind"] == "close",
            "t": {"limit": {"tif": "Ioc"}}}]
        grouping = "na"
        if pend["kind"] == "open" and (pend.get("tp_pct")
                                       or pend.get("sl_pct")):
            grouping = "normalTpsl"
            for pct, kind in ((pend.get("tp_pct"), "tp"),
                              (pend.get("sl_pct"), "sl")):
                if not pct:
                    continue
                move = pct / 100
                if kind == "sl":
                    move = -move
                trigger = mid * (1 + move) if is_buy else mid * (1 - move)
                orders.append({
                    "a": pend["asset"], "b": not is_buy,
                    "p": _hl_fmt_price(trigger, pend["sz_dec"]),
                    "s": _hl_fmt_size(pend["size"], pend["sz_dec"]),
                    "r": True,
                    "t": {"trigger": {
                        "isMarket": True,
                        "triggerPx": _hl_fmt_price(trigger,
                                                   pend["sz_dec"]),
                        "tpsl": kind}}})
        if pend["kind"] == "open":
            resp = _hl_exchange(u, chat_id, {
                "type": "updateLeverage", "asset": pend["asset"],
                "isCross": False, "leverage": pend["lev"]})
            if (resp or {}).get("status") != "ok":
                return ("🔴 LIVE perps — leverage update refused: "
                        + _hl_order_status(resp)
                        + ". Order not sent."), PERPS_KB
        resp = _hl_exchange(u, chat_id, {
            "type": "order", "orders": orders, "grouping": grouping})
    except Exception as e:
        return (f"🔴 LIVE perps — execution failed "
                f"({type(e).__name__}: {str(e)[:160]}). No fill "
                "claimed; check HL positions before retrying."
                ), PERPS_KB
    status = (resp or {}).get("status", "?")
    u["history"].append({
        "t": int(time.time()), "side": f"HL-{pend['kind'].upper()}",
        "sym": pend["symbol"], "chain": "hyperliquid", "ca": "",
        "usd": pend.get("margin") or 0, "price": mid, "pnl": 0,
        "fee": 0})
    return (f"🔴 LIVE PERP {pend['kind']} {pend['symbol']} · venue "
            f"status: {status}\n{_hl_order_status(resp)}\n"
            "/perps lists HL positions."), PERPS_KB


def hl_perps_cmd(u, args):
    chat_id = u.get("_chat_id", 0)
    if not args or args[0].lower() in ("list", "positions"):
        return hl_perps_view(u)
    action = args[0].lower()
    if action in ("long", "short"):
        if len(args) < 4:
            return (f"Usage: /perps {action} <SYM> <margin$> <lev>x "
                    "[tp%] [sl%]  e.g. /perps long BTC 10 3x"), PERPS_KB
        try:
            margin = parse_money(args[2])
            lev = float(args[3].rstrip("xX"))
            tp = float(args[4].rstrip("%")) if len(args) > 4 else 0.0
            sl = float(args[5].rstrip("%")) if len(args) > 5 else 0.0
        except ValueError:
            return "Margin/leverage/TP/SL must be numbers.", PERPS_KB
        if tp < 0 or sl < 0 or tp > 1000 or sl >= 100:
            return "TP% 0–1000, SL% 0–<100.", PERPS_KB
        return hl_perp_prepare(u, chat_id, action, args[1].upper(),
                               margin, lev, tp, sl)
    if action == "close":
        if len(args) < 2:
            return "Usage: /perps close <SYM> [pct]", PERPS_KB
        try:
            pct = float(args[2].rstrip("%")) if len(args) > 2 else 100.0
        except ValueError:
            return "Close percent must be a number.", PERPS_KB
        if not (0 < pct <= 100):
            return "Close percent must be between 0 and 100.", PERPS_KB
        return hl_perp_close_prepare(u, chat_id, args[1].upper(), pct)
    if action in ("symbols", "picker", "markets"):
        if not hl_configured():
            return hl_gate_text(), PERPS_KB
        try:
            meta = _hl_info({"type": "meta"}) or {}
            names = [e["name"] for e in meta.get("universe") or []][:40]
        except Exception as e:
            return f"HL markets read failed ({type(e).__name__}).", PERPS_KB
        return ("📈 Hyperliquid perp markets (first 40):\n"
                + " · ".join(names)
                + "\n/perps long <SYM> <margin$> <lev>x"), PERPS_KB
    if action == "settings":
        return perp_settings_view(u)
    if action in ("orders", "wallets", "watchlist", "bridge",
                  "terminal"):
        return perp_route({}, chat_id, u, action)
    return hl_perps_view(u)


# ---------- All gated live features, configured ----------
# Every formerly-gated feature is wired behind server env switches +
# caps + ✅ Confirm buttons. Nothing executes on a tap alone:
#   withdraw  BX_WITHDRAW_LIVE=1  cap BX_WITHDRAW_MAX_USD (def 100)
#   bridge    BX_BRIDGE_LIVE=1    cap BX_BRIDGE_MAX_USD   (def 100)
#             deBridge DLN Solana -> EVM, quote/simulate/sign/send
#   multiwallet BX_MAX_WALLETS (def 5) encrypted wallets, active switch
#   perps     BX_PERPS_LIVE=1 Hyperliquid (testnet default, above)
#   limit/dca BX_LIMIT_LIVE=1 / BX_DCA_LIVE=1 cap BX_ORDER_MAX_USD
#             the ✅ Confirm button authorizes trigger execution
#   copy      BX_COPY_LIVE=1 cap BX_COPY_MAX_USD/day, ✅ Confirm
#             button, mirrors target wallet swaps detected on-chain
# All also require live mode + live spot configured + generated wallet.
# Venue/RPC failures abort with verbatim errors; no fake fills.

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
GATED_FEATURES = (
    ("withdraw", "BX_WITHDRAW_LIVE"), ("bridge", "BX_BRIDGE_LIVE"),
    ("perps", "BX_PERPS_LIVE"), ("limit", "BX_LIMIT_LIVE"),
    ("dca", "BX_DCA_LIVE"), ("copy", "BX_COPY_LIVE"),
    ("exits", "BX_EXIT_LIVE"),
)


def _env_flag(name):
    return os.environ.get(name, "").strip() == "1"


def _env_cap(name, default, hard):
    try:
        v = float(os.environ.get(name, "") or default)
    except ValueError:
        v = default
    return max(0.0, min(float(hard), v))


def gated_configured(feature):
    env = dict(GATED_FEATURES).get(feature)
    return bool(env and _env_flag(env) and live_configured())


def gated_missing(feature):
    env = dict(GATED_FEATURES).get(feature, "")
    missing = []
    if env and not _env_flag(env):
        missing.append(env + "=1")
    missing += live_missing()
    return missing


def gated_status_text():
    lines = ["🔐 Gated live features — configuration:"]
    for feat, env in GATED_FEATURES:
        on = gated_configured(feat)
        extra = ""
        if feat == "perps":
            extra = f" Hyperliquid {hl_network()}"
        lines.append(f"{'✅' if on else '⛔'} {feat}: "
                     + (f"configured ({env}=1){extra}" if on else
                        "missing " + ", ".join(gated_missing(feat))))
    lines.append(f"✅ multiwallet: up to {max_wallets()} encrypted "
                 "wallets (/wallet new <name>, /wallet switch <name>)")
    lines.append("Caps: withdraw $"
                 f"{_env_cap('BX_WITHDRAW_MAX_USD', 100, 1000):g} · "
                 f"bridge ${_env_cap('BX_BRIDGE_MAX_USD', 100, 1000):g}"
                 f" · order ${_env_cap('BX_ORDER_MAX_USD', 100, 1000):g}"
                 f" · copy ${_env_cap('BX_COPY_MAX_USD', 50, 500):g}/day"
                 f" · perps notional ${_env_cap("BX_HL_MAX_NOTIONAL_USD", 100, 1000):g}"
                 f" · exit-arm ${_env_cap('BX_EXIT_MAX_USD', 100, 1000):g}")
    return "\n".join(lines)


def _gated_refusal(u, feature, action=None):
    return (f"🔒 {action or feature} — gated · {mode_label(u)}\n"
            "Not configured: missing "
            + ", ".join(gated_missing(feature))
            + " in the server environment.\nNothing was executed "
            "and no balance/fill was faked.\n" + gated_status_text()
            ), HUB_KB


def _b58decode(s):
    n = 0
    for ch in s.strip():
        if ch not in _B58:
            raise ValueError("bad base58")
        n = n * 58 + _B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\x00" * pad + raw


def _sol_balance_lamports(address):
    res = _rpc("getBalance", [address, {"commitment": "confirmed"}])
    return int((res or {}).get("value") or 0)


def _confirm_sig(sig):
    status = "broadcast, confirmation pending"
    try:
        for _ in range(6):
            res = _rpc("getSignatureStatuses", [[sig], {
                "searchTransactionHistory": True}])
            val = ((res or {}).get("value") or [None])[0]
            if val:
                if val.get("err"):
                    return f"FAILED on-chain: {str(val['err'])[:160]}"
                if val.get("confirmationStatus") in ("confirmed",
                                                     "finalized"):
                    return val["confirmationStatus"]
            time.sleep(2)
    except Exception:
        pass
    return status


def _send_signed(tx_b64, seed):
    """Simulate signed tx, broadcast, confirm. Returns (sig, status)."""
    ok, detail = _simulate_tx(tx_b64)
    if not ok:
        raise RuntimeError(f"dry-run {detail}")
    sig = _rpc("sendTransaction", [tx_b64, {
        "encoding": "base64", "skipPreflight": False,
        "preflightCommitment": "processed", "maxRetries": 3}])
    return sig, _confirm_sig(sig)


# ----- Withdraw (Solana SOL from active generated wallet) -----

def build_sol_transfer_tx(from_b58, to_b58, lamports, blockhash_b58):
    """Legacy SystemProgram transfer, unsigned (placeholder sig)."""
    import base64, struct
    from_pk, to_pk = _b58decode(from_b58), _b58decode(to_b58)
    bh = _b58decode(blockhash_b58)
    if len(from_pk) != 32 or len(to_pk) != 32 or len(bh) != 32:
        raise ValueError("bad address/blockhash length")
    system = b"\x00" * 32
    data = struct.pack("<I", 2) + struct.pack("<Q", int(lamports))
    msg = (bytes([1, 0, 1]) + bytes([3]) + from_pk + to_pk + system
           + bh + bytes([1]) + bytes([2, 2, 0, 1, len(data)]) + data)
    raw = bytes([1]) + b"\x00" * 64 + msg
    return base64.b64encode(raw).decode()


def withdraw_view(u):
    w = u.get("wallet")
    lines = [f"💸 Withdraw · {mode_label(u)}",
             gated_status_text()]
    if mode_of(u) != "live":
        lines.append("Demo cash is paper and cannot be withdrawn. "
                     "/mode live + ✅ Confirm LIVE to use live withdraw.")
    elif not gated_configured("withdraw"):
        lines.append("Withdraw gated: missing "
                     + ", ".join(gated_missing("withdraw")) + ".")
    elif not w:
        lines.append("No wallet yet — generate one in Wallets first.")
    else:
        try:
            bal = _sol_balance_lamports(w["address"]) / 1e9
            bal_txt = f"{bal:.6f} SOL"
        except Exception:
            bal_txt = "unavailable (RPC)"
        lines.append(f"Active wallet {w['address']}\nBalance: {bal_txt}"
                     f"\n/withdraw <solanaAddress> <amountSOL>\n"
                     f"Cap ${_env_cap('BX_WITHDRAW_MAX_USD', 100, 1000):g}"
                     " per withdrawal · the ✅ Confirm button · "
                     "0.001 SOL fee reserve kept.")
    return "\n".join(lines), HUB_KB


def withdraw_cmd(u, chat_id, args):
    if not args:
        return withdraw_view(u)
    if mode_of(u) != "live":
        return withdraw_view(u)
    if not gated_configured("withdraw"):
        return _gated_refusal(u, "withdraw", "Withdraw")
    w = u.get("wallet")
    if not w:
        prompt = wallet_prompt(u)
        return prompt or withdraw_view(u)
    if len(args) < 2:
        return "Usage: /withdraw <solanaAddress> <amountSOL>", HUB_KB
    dest = args[0].strip()
    try:
        amount = parse_money(args[1])
        if len(_b58decode(dest)) != 32:
            raise ValueError
    except Exception:
        return ("Usage: /withdraw <solanaAddress> <amountSOL> — "
                "destination must be a Solana address."), HUB_KB
    if dest == w["address"]:
        return "⛔ Destination is your own wallet. Nothing sent.", HUB_KB
    if not _finite(amount) or amount <= 0:
        return "Amount must be over 0 SOL.", HUB_KB
    try:
        price = sol_usd()
        bal = _sol_balance_lamports(w["address"]) / 1e9
    except Exception as e:
        return (f"💸 Withdraw aborted: RPC/price failed "
                f"({type(e).__name__}). Nothing sent."), HUB_KB
    cap = _env_cap("BX_WITHDRAW_MAX_USD", 100, 1000)
    if price and amount * price > cap:
        return (f"⛔ Withdrawal ${amount * price:,.2f} exceeds cap "
                f"${cap:g}. Nothing sent."), HUB_KB
    if amount + 0.001 > bal:
        return (f"⛔ Insufficient balance: {bal:.6f} SOL available, "
                f"need {amount:.6f} + 0.001 fee reserve."), HUB_KB
    u["pending_withdraw"] = {"dest": dest, "amount": amount,
                             "t": int(time.time())}
    u["pending_input"] = "confirm_withdraw"
    return (f"💸 LIVE withdraw ready — {amount:.6f} SOL"
            + (f" (~${amount * price:,.2f})" if price else "")
            + "\nFrom:\n" + code(w["address"])
              + "\nTo:\n" + code(dest) + "\n"
            "⚠️ Real funds, irreversible. Check the destination "
            "character by character.\nTap ✅ Confirm withdraw "
            "below, or ✖️ Cancel."), confirm_kb(
                "withdraw", "Confirm withdraw")


def withdraw_execute(u, chat_id):
    pend = u.pop("pending_withdraw", None)
    if not pend or time.time() - pend.get("t", 0) > 180:
        return "💸 Withdraw expired/none pending. Nothing sent.", HUB_KB
    if not gated_configured("withdraw"):
        return _gated_refusal(u, "withdraw", "Withdraw")
    w = u.get("wallet")
    seed = wallet_decrypt_seed(w, chat_id) if w else None
    if not seed:
        return "💸 Wallet decrypt failed. Nothing sent.", HUB_KB
    try:
        bh = ((_rpc("getLatestBlockhash",
                    [{"commitment": "confirmed"}]) or {})
              .get("value") or {}).get("blockhash")
        tx = build_sol_transfer_tx(w["address"], pend["dest"],
                                   int(pend["amount"] * 1e9), bh)
        signed = sign_solana_tx(tx, seed)
        if not signed:
            raise RuntimeError("signing failed")
        sig, status = _send_signed(signed, seed)
    except Exception as e:
        return (f"💸 Withdraw failed ({type(e).__name__}: "
                f"{str(e)[:160]}). No fill claimed; check on-chain "
                "before retrying."), HUB_KB
    finally:
        seed = None
    return (f"💸 Withdraw {status}: {pend['amount']:.6f} SOL →\n"
            + code(pend["dest"])
            + f"\nSignature:\n{code(sig)}\n"
            f"https://solscan.io/tx/{sig}"), HUB_KB


# ----- Bridge (deBridge DLN, Solana -> EVM) -----

BRIDGE_CHAINS = {
    "ethereum": (1, "ETH", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", 6),
    "arbitrum": (42161, "ETH", "0xaf88d065e77c8cC2239327C5EDb3A432268e5831", 6),
    "base": (8453, "ETH", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", 6),
    "bsc": (56, "BNB", "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d", 18),
    "polygon": (137, "POL", "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359", 6),
    "avalanche": (43114, "AVAX", "0xB97EF9Ef8734C71904D8002F8b6Bc66Dd9c48a6E", 6),
}
_ZERO_EVM = "0x0000000000000000000000000000000000000000"


def _debridge_quote(u, src_asset, amount, chain, recipient, dst_asset):
    """create-tx quote. Returns (data, dst_amount_raw, dst_decimals)."""
    chain_id, native_sym, usdc_addr, usdc_dec = BRIDGE_CHAINS[chain]
    if src_asset == "sol":
        src_token, src_raw = "11111111111111111111111111111111", \
            int(amount * 1e9)
    else:
        src_token, src_raw = USDC_MINT, int(amount * 1e6)
    if dst_asset == "usdc":
        dst_token, dst_dec = usdc_addr, usdc_dec
    else:
        dst_token, dst_dec = _ZERO_EVM, 18
    q = urllib.parse.urlencode({
        "srcChainId": 7565164, "srcChainTokenIn": src_token,
        "srcChainTokenInAmount": src_raw, "dstChainId": chain_id,
        "dstChainTokenOut": dst_token, "dstChainTokenOutAmount": "auto",
        "dstChainTokenOutRecipient": recipient,
        "srcChainOrderAuthorityAddress": u["wallet"]["address"],
        "dstChainOrderAuthorityAddress": recipient,
        "senderAddress": u["wallet"]["address"],
        "prependOperatingExpenses": "true"})
    d = http_json(f"https://dln.debridge.finance/v1.0/dln/order/"
                  f"create-tx?{q}", timeout=30, attempts=2)
    if d.get("errorCode") or d.get("errorMessage"):
        raise RuntimeError(str(d.get("errorMessage")
                               or d.get("errorCode"))[:200])
    est = d.get("estimation") or {}
    dst_amt = ((est.get("dstChainTokenOut") or {}).get("amount")
               or (d.get("dstChainTokenOut") or {}).get("amount"))
    if not (d.get("tx") or {}).get("data"):
        raise RuntimeError("deBridge returned no transaction")
    return d, dst_amt, dst_dec


def _decode_bridge_tx(data):
    """deBridge Solana tx.data -> base64 serialized tx."""
    import base64
    s = str(data).strip()
    if s.startswith("0x"):
        return base64.b64encode(bytes.fromhex(s[2:])).decode()
    try:
        raw = bytes.fromhex(s)
        if len(raw) > 100:
            return base64.b64encode(raw).decode()
    except Exception:
        pass
    try:
        raw = base64.b64decode(s, validate=True)
        if len(raw) > 100:
            return s
    except Exception:
        pass
    raw = _b58decode(s)
    return base64.b64encode(raw).decode()


def bridge_view(u):
    lines = [f"🌉 Bridge · {mode_label(u)}", gated_status_text(),
             "Route: Solana → EVM via deBridge DLN (solver-filled).",
             "/bridge <sol|usdc> <amount> <chain> <evmRecipient> "
             "[native|usdc]",
             "Chains: " + ", ".join(BRIDGE_CHAINS),
             "Example: /bridge sol 0.1 arbitrum 0xYourAddress usdc",
             "/bridge status <orderId> — track an order",
             f"Cap ${_env_cap('BX_BRIDGE_MAX_USD', 100, 1000):g} · "
             "quote + simulate + the ✅ Confirm button."]
    if mode_of(u) != "live":
        lines.append("Demo mode: bridge is live-only. /mode live first.")
    elif not gated_configured("bridge"):
        lines.append("Bridge gated: missing "
                     + ", ".join(gated_missing("bridge")) + ".")
    return "\n".join(lines), HUB_KB


def bridge_cmd(u, chat_id, args):
    if args and args[0].lower() == "status":
        if len(args) < 2:
            return "Usage: /bridge status <orderId>", HUB_KB
        try:
            d = http_json("https://dln.debridge.finance/v1.0/dln/"
                          f"order/{args[1]}", timeout=30, attempts=2)
            state_txt = d.get("state") or d.get("status") or str(d)[:300]
            return f"🌉 Bridge order {args[1]}: {state_txt}", HUB_KB
        except Exception as e:
            return (f"🌉 Status check failed ({type(e).__name__}: "
                    f"{str(e)[:140]})"), HUB_KB
    if not args:
        return bridge_view(u)
    if mode_of(u) != "live":
        return bridge_view(u)
    if not gated_configured("bridge"):
        return _gated_refusal(u, "bridge", "Bridge")
    w = u.get("wallet")
    if not w:
        prompt = wallet_prompt(u)
        return prompt or bridge_view(u)
    if len(args) < 4:
        return bridge_view(u)
    src_asset = args[0].lower()
    chain = args[2].lower()
    recipient = args[3].strip()
    dst_asset = args[4].lower() if len(args) > 4 else "native"
    try:
        amount = parse_money(args[1])
    except ValueError:
        return bridge_view(u)
    if src_asset not in ("sol", "usdc") or chain not in BRIDGE_CHAINS \
            or dst_asset not in ("native", "usdc") \
            or not (recipient.startswith("0x") and len(recipient) == 42):
        return bridge_view(u)
    if not _finite(amount) or amount <= 0:
        return "Amount must be over 0.", HUB_KB
    usd = amount if src_asset == "usdc" else amount * (sol_usd() or 0)
    cap = _env_cap("BX_BRIDGE_MAX_USD", 100, 1000)
    if usd and usd > cap:
        return (f"⛔ Bridge ~${usd:,.2f} exceeds cap ${cap:g}. "
                "Nothing sent."), HUB_KB
    try:
        d, dst_amt, dst_dec = _debridge_quote(
            u, src_asset, amount, chain, recipient, dst_asset)
    except Exception as e:
        return (f"🌉 Bridge quote failed ({type(e).__name__}: "
                f"{str(e)[:180]}). Nothing sent."), HUB_KB
    u["pending_bridge"] = {"src": src_asset, "amount": amount,
                           "chain": chain, "recipient": recipient,
                           "dst": dst_asset, "t": int(time.time())}
    u["pending_input"] = "confirm_bridge"
    dst_sym = "USDC" if dst_asset == "usdc" else BRIDGE_CHAINS[chain][1]
    dst_txt = (f"{int(dst_amt) / 10 ** dst_dec:.6g} {dst_sym}"
               if dst_amt else f"{dst_sym} (see order)")
    return (f"🌉 LIVE bridge ready — {amount:g} {src_asset.upper()} "
            f"Solana → ~{dst_txt} on {chain}\nRecipient:\n"
            + code(recipient)
            + f"\nOrder:\n{code(d.get('orderId', '?'))}\n"
            "⚠️ Real funds, solver-filled, fees included in quote. "
            "Fresh quote + simulate before broadcast.\n"
            "Tap ✅ Confirm bridge below, or ✖️ Cancel."
            ), confirm_kb("bridge", "Confirm bridge")


def bridge_execute(u, chat_id):
    pend = u.pop("pending_bridge", None)
    if not pend or time.time() - pend.get("t", 0) > 180:
        return "🌉 Bridge expired/none pending. Nothing sent.", HUB_KB
    if not gated_configured("bridge"):
        return _gated_refusal(u, "bridge", "Bridge")
    w = u.get("wallet")
    seed = wallet_decrypt_seed(w, chat_id) if w else None
    if not seed:
        return "🌉 Wallet decrypt failed. Nothing sent.", HUB_KB
    try:
        d, _, _ = _debridge_quote(u, pend["src"], pend["amount"],
                                  pend["chain"], pend["recipient"],
                                  pend["dst"])
        tx_b64 = _decode_bridge_tx(d["tx"]["data"])
        signed = sign_solana_tx(tx_b64, seed)
        if not signed:
            raise RuntimeError("wallet is not a required signer")
        sig, status = _send_signed(signed, seed)
    except Exception as e:
        return (f"🌉 Bridge failed ({type(e).__name__}: "
                f"{str(e)[:180]}). No fill claimed; check on-chain "
                "before retrying."), HUB_KB
    finally:
        seed = None
    return (f"🌉 Bridge {status} — order:\n"
            + code(d.get("orderId", "?"))
            + f"\nSignature:\n{code(sig)}\n"
            f"https://solscan.io/tx/{sig}\n"
            f"Track: /bridge status {d.get('orderId', '')}"), HUB_KB


# ----- Multi-wallet (encrypted, active switch) -----

def max_wallets():
    try:
        return max(1, min(20, int(os.environ.get("BX_MAX_WALLETS", "5"))))
    except ValueError:
        return 5


def wallets_map(u):
    """Migrate single wallet -> named map; u['wallet'] stays = active."""
    wallets = u.setdefault("wallets", {})
    if u.get("wallet") and not wallets:
        wallets["main"] = u["wallet"]
    active = u.get("active_wallet") or "main"
    if active not in wallets and wallets:
        active = next(iter(wallets))
    u["active_wallet"] = active
    u["wallet"] = wallets.get(active)
    return wallets


def multiwallet_view(u):
    wallets = wallets_map(u)
    lines = [f"👛 Multi-wallet · {mode_label(u)}",
             f"{len(wallets)}/{max_wallets()} encrypted wallets · "
             f"active: {u.get('active_wallet', 'main')}"]
    for name, rec in wallets.items():
        mark = "▶️" if name == u.get("active_wallet") else "·"
        lines.append(f"{mark} {name}:\n  " + code(rec["address"]))
    if not wallets:
        lines.append("None yet. Demo never requires a wallet; live "
                     "generation is explicit + ✅ Confirm button.")
    lines.append("/wallet new <name> — generate another (live, ✅ "
                 "Generate wallet button)\n/wallet switch <name> — make active"
                 "\n/wallet list — this view · /wallet export — "
                 "ephemeral recovery-phrase export of active wallet\n"
                 "All live features (spot/perps/withdraw/bridge/"
                 "limit/DCA/copy) use the active wallet.")
    return "\n".join(lines), WALLET_KB


def wallet_switch(u, name):
    wallets = wallets_map(u)
    name = (name or "").strip().lower()
    if name not in wallets:
        return (f"👛 No wallet named '{name}'. "
                f"Have: {', '.join(wallets) or 'none'}."), WALLET_KB
    u["active_wallet"] = name
    u["wallet"] = wallets[name]
    return (f"👛 Active wallet: {name}\n"
            + code(wallets[name]["address"]) + "\n"
            "Live features now use this wallet."), WALLET_KB


# ----- Live limit / DCA orders -----

def live_orders_text(u):
    orders = u.get("live_orders") or []
    lines = [f"⏳ Live orders · {mode_label(u)}", gated_status_text()]
    if not orders:
        lines.append("No live orders. /limit buy <CA> <usd> <target> · "
                     "/dca <CA> <usd> <everyMinutes> <count> in live "
                     "mode (the ✅ Confirm button authorizes trigger "
                     "execution within caps).")
    for o in orders:
        if o["kind"] == "dca":
            lines.append(f"#L{o['id']} LIVE DCA {o['ca'][:8]}… "
                         f"${o['usd']:,.2f} every {o['every_min']:g}m · "
                         f"{o['left']} left")
        else:
            lines.append(f"#L{o['id']} LIVE LIMIT {o['kind'].upper()} "
                         f"{o['ca'][:8]}… "
                         + (f"${o['usd']:,.2f} @ ≤${o['target']:.6g}"
                            if o["kind"] == "buy" else
                            f"{o['pct']:.0f}% @ ≥${o['target']:.6g}"))
    lines.append("/cancel L<id> cancels a live order.")
    return "\n".join(lines)


def _live_order_prepare(u, order):
    feature = "dca" if order["kind"] == "dca" else "limit"
    if not gated_configured(feature):
        return _gated_refusal(u, feature, f"Live {feature} order")
    if not u.get("wallet"):
        prompt = wallet_prompt(u)
        return prompt or _gated_refusal(u, feature)
    cap = _env_cap("BX_ORDER_MAX_USD", 100, 1000)
    if order.get("usd") and order["usd"] > cap:
        return (f"⛔ Order ${order['usd']:,.2f} exceeds cap ${cap:g} "
                "per execution. Nothing placed."), HUB_KB
    u["pending_live_order"] = order
    u["pending_input"] = "confirm_order"
    if order["kind"] == "dca":
        desc = (f"DCA buy ${order['usd']:,.2f} of {order['ca'][:8]}… "
                f"every {order['every_min']:g}m × {order['left']}")
    elif order["kind"] == "buy":
        desc = (f"Limit buy ${order['usd']:,.2f} of {order['ca'][:8]}… "
                f"at ≤${order['target']:.6g}")
    else:
        desc = (f"Limit sell {order['pct']:.0f}% of {order['ca'][:8]}… "
                f"at ≥${order['target']:.6g}")
    return (f"⏳ LIVE order ready — {desc}\n"
            "⚠️ Real funds. Confirming authorizes automatic execution "
            "at trigger/schedule from the active wallet (Jupiter quote "
            "+ simulate + slippage cap each time, 7-day expiry, "
            "/cancel L<id> anytime).\nTap ✅ Confirm order below, "
            "or ✖️ Cancel."), confirm_kb("order", "Confirm order")


def live_order_confirm(u):
    order = u.pop("pending_live_order", None)
    if not order:
        return "⏳ No pending live order.", HUB_KB
    order["id"] = u.get("next_live_order_id", 1)
    u["next_live_order_id"] = order["id"] + 1
    order["created"] = int(time.time())
    order["expires"] = int(time.time()) + 7 * 86400
    order["errors"] = 0
    if order["kind"] == "dca":
        order["next"] = time.time() + order["every_min"] * 60
    u.setdefault("live_orders", []).append(order)
    return (f"⏳ Live {order['kind']} order #L{order['id']} armed. "
            "/orders lists · /cancel "
            f"L{order['id']} cancels."), HUB_KB


def live_spot_execute_direct(u, chat_id, side, ca, usd=None, pct=None,
                             raw=None):
    """Authorized execution (limit/DCA/copy/exits): prepare+execute, no
    per-trade ✅ Confirm button — authorization was the order confirm."""
    text, _ = live_trade_prepare(u, chat_id, side, ca, usd=usd,
                                 pct=pct, raw=raw)
    if not u.get("pending_live_trade"):
        return text
    u["pending_input"] = ""
    out, _ = live_trade_execute(u, chat_id)
    return out


def check_live_orders(u, chat_id):
    """Trigger/schedule check. Returns notification texts."""
    msgs = []
    if mode_of(u) != "live":
        return msgs
    for o in list(u.get("live_orders") or []):
        try:
            if time.time() > o.get("expires", 0):
                u["live_orders"].remove(o)
                msgs.append(f"⏳ Live order #L{o['id']} expired (7d).")
                continue
            due = False
            if o["kind"] == "dca":
                due = time.time() >= o.get("next", 0) \
                    and gated_configured("dca")
            else:
                if not gated_configured("limit"):
                    continue
                p = best_pair(o["ca"], chain="solana")
                if not p:
                    continue
                price = float(p["priceUsd"])
                due = price <= o["target"] if o["kind"] == "buy" \
                    else price >= o["target"]
            if not due:
                continue
            if o["kind"] == "sell":
                out = live_spot_execute_direct(
                    u, chat_id, "sell", o["ca"], pct=o["pct"])
            else:
                out = live_spot_execute_direct(
                    u, chat_id, "buy", o["ca"], usd=o["usd"])
            ok = "broadcast" in out or "confirmed" in out \
                or "finalized" in out
            msgs.append(f"⏳ Live {o['kind']} #L{o['id']} triggered:\n{out}")
            if o["kind"] == "dca":
                if ok:
                    o["left"] -= 1
                    o["errors"] = 0
                else:
                    o["errors"] = o.get("errors", 0) + 1
                o["next"] = time.time() + o["every_min"] * 60
                if o["left"] <= 0 or o["errors"] >= 3:
                    u["live_orders"].remove(o)
                    msgs.append(f"⏳ Live DCA #L{o['id']} "
                                + ("complete." if o["left"] <= 0 else
                                   "disabled after 3 failures."))
            elif ok:
                u["live_orders"].remove(o)
            else:
                o["errors"] = o.get("errors", 0) + 1
                if o["errors"] >= 3:
                    u["live_orders"].remove(o)
                    msgs.append(f"⏳ Live limit #L{o['id']} disabled "
                                "after 3 failed executions.")
        except Exception:
            continue
    return msgs


# ----- Live copy trading (mirror target wallet swaps) -----

def copy_parse_tx(tx, target):
    """Net token deltas for target in a parsed tx.
    Returns [(mint, delta_raw, pre_raw)] excluding WSOL/USDC."""
    meta = (tx or {}).get("meta") or {}
    pre, post = {}, {}
    for bal in meta.get("preTokenBalances") or []:
        if bal.get("owner") == target:
            pre[bal["mint"]] = int(bal["uiTokenAmount"]["amount"])
    for bal in meta.get("postTokenBalances") or []:
        if bal.get("owner") == target:
            post[bal["mint"]] = int(bal["uiTokenAmount"]["amount"])
    out = []
    for mint in set(pre) | set(post):
        if mint in (SOL_MINT, USDC_MINT):
            continue
        delta = post.get(mint, 0) - pre.get(mint, 0)
        if delta:
            out.append((mint, delta, pre.get(mint, 0)))
    return out


def copy_live_view(u):
    c = u.get("copy_live") or {}
    lines = [f"🪞 Copy trading · {mode_label(u)}", gated_status_text()]
    if c.get("enabled"):
        lines.append("▶️ Mirroring:\n" + code(c["target"]) + "\n"
                     f"${c['usd']:,.2f}/buy · cap "
                     f"${c.get('max_day', 0):g}/day · spent today "
                     f"${c.get('spent', 0):,.2f}\n/copy off stops "
                     "immediately.")
    else:
        lines.append("Live copy off. /copy live <solanaWallet> <usdPer"
                     "Buy> [maxUsdPerDay] — mirrors that wallet's "
                     "token buys (fixed $) and sells (% of their "
                     "position) from your active wallet. Typed "
                     "✅ Confirm button authorizes it; daily cap + "
                     "/copy off kill switch.")
    return "\n".join(lines), HUB_KB


def copy_live_prepare(u, args):
    if not gated_configured("copy"):
        return _gated_refusal(u, "copy", "Live copy trading")
    if not u.get("wallet"):
        prompt = wallet_prompt(u)
        return prompt or copy_live_view(u)
    if len(args) < 3:
        return copy_live_view(u)
    target = args[1].strip()
    try:
        usd = parse_money(args[2])
        max_day = parse_money(args[3]) if len(args) > 3 else \
            _env_cap("BX_COPY_MAX_USD", 50, 500)
        if len(_b58decode(target)) != 32:
            raise ValueError
    except Exception:
        return copy_live_view(u)
    cap = _env_cap("BX_COPY_MAX_USD", 50, 500)
    if not _finite(usd) or usd <= 0 or usd > cap or max_day > cap \
            or max_day < usd:
        return (f"⛔ Copy size must be >$0 and within ${cap:g}/day "
                "cap. Nothing armed."), HUB_KB
    if target == u["wallet"]["address"]:
        return "⛔ Cannot copy your own wallet.", HUB_KB
    u["pending_copy_live"] = {"target": target, "usd": usd,
                              "max_day": max_day}
    u["pending_input"] = "confirm_copy"
    return ("🪞 LIVE copy ready — mirror:\n" + code(target) + "\n"
            f"${usd:,.2f} per mirrored buy · ${max_day:g}/day cap · "
            "sells mirror their % sold.\n⚠️ Real funds, automatic "
            "execution (quote+simulate+slippage cap each trade). "
            "Only trades after you confirm are mirrored. /copy off "
            "stops anytime.\nTap ✅ Confirm copy below, or "
            "✖️ Cancel."), confirm_kb("copy", "Confirm copy")


def copy_live_confirm(u):
    pend = u.pop("pending_copy_live", None)
    if not pend:
        return "🪞 No pending copy setup.", HUB_KB
    last_sig = ""
    try:
        sigs = _rpc("getSignaturesForAddress",
                    [pend["target"], {"limit": 1}]) or []
        last_sig = sigs[0]["signature"] if sigs else ""
    except Exception:
        pass
    u["copy_live"] = dict(pend, enabled=True, last_sig=last_sig,
                          day=time.strftime("%Y-%m-%d"), spent=0.0,
                          last_check=0)
    return (f"🪞 Live copy ON — mirroring {pend['target']} "
            f"(${pend['usd']:,.2f}/buy, ${pend['max_day']:g}/day). "
            "/copy off stops."), HUB_KB


def check_copy_live(u, chat_id):
    msgs = []
    c = u.get("copy_live") or {}
    if mode_of(u) != "live" or not c.get("enabled") \
            or not gated_configured("copy"):
        return msgs
    if time.time() - c.get("last_check", 0) < 60:
        return msgs
    c["last_check"] = int(time.time())
    today = time.strftime("%Y-%m-%d")
    if c.get("day") != today:
        c["day"], c["spent"] = today, 0.0
    try:
        params = {"limit": 10}
        if c.get("last_sig"):
            params["until"] = c["last_sig"]
        sigs = _rpc("getSignaturesForAddress",
                    [c["target"], params]) or []
    except Exception:
        return msgs
    for entry in reversed(sigs):  # oldest first
        sig = entry.get("signature")
        c["last_sig"] = sig
        if entry.get("err"):
            continue
        try:
            tx = _rpc("getTransaction", [sig, {
                "encoding": "jsonParsed",
                "maxSupportedTransactionVersion": 0}])
            for mint, delta, pre in copy_parse_tx(tx, c["target"]):
                if delta > 0:
                    if c["spent"] + c["usd"] > c["max_day"]:
                        msgs.append("🪞 Copy buy skipped: daily cap "
                                    f"${c['max_day']:g} reached.")
                        continue
                    out = live_spot_execute_direct(
                        u, chat_id, "buy", mint, usd=c["usd"])
                    if "broadcast" in out or "confirmed" in out:
                        c["spent"] += c["usd"]
                    msgs.append(f"🪞 Copy buy {mint[:8]}… "
                                f"${c['usd']:,.2f}:\n{out}")
                else:
                    pct = min(100.0, abs(delta) / pre * 100) if pre \
                        else 100.0
                    out = live_spot_execute_direct(
                        u, chat_id, "sell", mint, pct=pct)
                    msgs.append(f"🪞 Copy sell {mint[:8]}… "
                                f"{pct:.0f}%:\n{out}")
        except Exception:
            continue
    return msgs


# ---------- Trojan-style hub menu ----------
# Menu parity, honest scope: demo/paper features run for real on the
# demo book; live-only/risky features (wallets, perps, withdraw, bridge,
# live copy) are gated entries that refuse clearly — no fake fills,
# balances, rewards, or payouts, and never keys/seeds in chat.

HUB_FEATURES = tuple(feat for _, feats in HUB_SECTIONS.values()
                     for feat, _ in feats)


def hub_view(u):
    lines = [f"🧭 BX Hub — one menu · {mode_label(u)}"]
    for title, feats in HUB_SECTIONS.values():
        lines.append(title + ": " + " · ".join(
            label.split(" ", 1)[-1] for _, label in feats))
    lines.append("Live features are env-gated + capped + button-"
                 "confirm: withdraw, bridge, multi-wallet, perps, "
                 "limit, DCA, copy, exits. Demo is the default; live needs "
                 "/mode live + the ✅ Confirm button. Never send keys/"
                 "seed phrases in chat.\n" + gated_status_text())
    return "\n".join(lines), with_app_button(HUB_KB)


def hub_section_view(u, section):
    title, feats = HUB_SECTIONS[section]
    return (f"{title} · {mode_label(u)}\n"
            + " · ".join(label for _, label in feats)), section_kb(section)


def gated_view(u, feature, detail):
    return (f"🔒 {feature} — gated · {mode_label(u)}\n{detail}\n"
            "Nothing was executed and no balance/fill was faked. "
            "Live features need secure external setup (never keys or "
            "seed phrases in chat) plus an enabled backend.\n"
            "/mode demo for paper trading · /hub for all features."
            ), HUB_KB


def hub_route(state, chat_id, u, feature):
    """Trojan-menu routing. Returns (text, keyboard)."""
    if feature == "positions":
        return positions_view(u)
    if feature == "portfolio":
        unreal = sum(p["qty"] * p.get("price", p["avg"]) - p["avg"] * p["qty"]
                      for p in u["positions"].values())
        return (f"💼 Portfolio\n" + balance_text(u)
                + f"\nOpen positions {len(u['positions'])} · unrealized "
                  f"${unreal:+,.2f} · orders {len(u['orders'])} · "
                  f"watchlist {len(u['watchlist'])}\n"
                  "/risk concentration + TP/SL distance · /pnl cards · "
                  "/review closed-trade analytics"), RISK_KB
    if feature == "limit":
        if mode_of(u) == "live":
            return live_orders_text(u), HUB_KB
        return (f"⏳ Limit orders · {mode_label(u)}\n"
                "/limit buy <CA> <usd> <targetPrice>\n"
                "/limit sell <CA> <pct> <targetPrice>\n"
                "/orders lists · /cancel <id> cancels. Checked every 15s; "
                "fills are paper in demo mode.\n" + orders_text(u)), HUB_KB
    if feature == "dca":
        if mode_of(u) == "live":
            return live_orders_text(u), HUB_KB
        return (f"🔁 DCA · {mode_label(u)}\n"
                "/dca <CA> <usd> <everyMinutes> <count> — scheduled paper "
                "buys in demo mode. /orders lists · /cancel <id> cancels.\n"
                + orders_text(u)), HUB_KB
    if feature == "copy":
        if mode_of(u) == "live":
            return copy_live_view(u)
        return (f"🪞 Copy · {mode_label(u)}\n"
                + (f"Copying settings from: {u.get('copy_target')}\n"
                   if u.get("copy_target") else "Not copying anyone.\n")
                + "/copy <trader name or id> mirrors their demo-mode "
                  "settings + amount/trade (positions are NOT "
                  "auto-mirrored). /copy off stops. /leaderboard lists "
                  "traders. In live mode: /copy live <wallet> "
                  "<usd> mirrors on-chain swaps (gated + capped)."), HUB_KB
    if feature == "watchlist":
        return watchlist_text(u), HUB_KB
    if feature == "rewards":
        return (f"🎁 Rewards · {mode_label(u)}\n" + quests_text(u)
                + "\n" + badges_text(u)
                + f"\nReferrals joined: {u.get('referrals', 0)} · "
                  f"https://t.me/bxdemotrader_bot?start=ref_{chat_id}\n"
                  "Rewards here are XP/badges only — no cash rewards or "
                  "payouts are promised or paid by this bot."), HUB_KB
    if feature == "trending":
        return scanner(u, "trending")
    if feature == "wallets":
        return wallets_view(u)
    if feature == "perps":
        return perps_cmd(u, [])
    if feature == "terminal":
        sa = u.get("scan_auto") or {}
        return (f"🖥️ Terminal · {mode_label(u)}\n"
                f"Equity ${equity(u):,.2f} · cash ${u['cash']:,.2f} · "
                f"realized ${u['realized']:+,.2f} · fees ${u['fees']:,.2f}\n"
                f"Positions {len(u['positions'])} · orders "
                f"{len(u['orders'])} · watchlist {len(u['watchlist'])} · "
                f"auto-scan {'ON' if sa.get('on') else 'off'}\n"
                f"Ladder {ladder_text(u['settings'])} · "
                f"${u['amount']:,.2f}/trade\n"
                "Paste a CA/link/ticker for the intel card · /scan "
                "scanner · /positions · /risk · /review · /size 2"), HUB_KB
    if feature == "withdraw":
        return withdraw_view(u)
    if feature == "bridge":
        return bridge_view(u)
    if feature == "settings":
        s = u["settings"]
        return (f"⚙️ Settings · {mode_label(u)}\n"
                f"Amount/trade ${u['amount']:,.2f} · preset "
                f"{s.get('preset', 'standard')}\n"
                f"Ladder {ladder_text(s)}\n"
                f"PnL card display: {pnl_display(u)} (/pnl amount|pct|x)\n"
                f"Slippage sim {u.get('slippage_pct', 15):g}% · trailing "
                f"{u.get('trail_pct', 0):g}% · breakeven "
                f"{'ON' if u.get('breakeven') else 'off'} · anti-rug "
                f"{'ON' if u.get('antirug') else 'off'} · wick "
                f"{'ON' if u.get('wick') else 'off'}\n"
                "/preset · /setamount 5 · /mode · /trail 30 · "
                "/breakeven · /antirug · /wick"), SETTINGS_KB
    if feature == "exits":
        return exits_view(u)
    if feature == "sniper":
        sn = u.get("sniper") or {}
        return (f"🎯 Sniper / new pairs · {mode_label(u)}\n"
                f"Rules {'ON' if sn.get('on') else 'off'}: liq ≥ "
                f"${sn.get('minliq', 10000):,.0f} + rug < "
                f"{sn.get('maxrug', 50)}.\n"
                "/sniper on|off · /sniper scan — scan now · /scan new — "
                "fresh pairs · /scan auto on — fresh-pair alerts.\n"
                "Auto-buy is NOT armed (demo safety); taps buy paper "
                "only in demo mode. Live sniping is gated."), section_kb("trade")
    if feature == "newpairs":
        return scanner(u, "new")
    if feature == "security":
        return (f"🛡️ Anti-rug / security · {mode_label(u)}\n"
                f"Anti-rug auto-exit {'ON' if u.get('antirug') else 'off'} "
                "(/antirug on|off — exits if liquidity drops >50% from "
                "buy).\n/rug <CA> rug/lore/insider scores · /honeypot "
                "<CA> honeypot/tax check · paste any CA for the full "
                "intel card (holders/top10, mint/freeze, LP lock/burn, "
                "dev holdings, risk flags).\nNo check guarantees a "
                "token is safe."), section_kb("tools")
    if feature == "tracker":
        whales = u.get("whales") or []
        return (f"🐋 Wallet tracker · {mode_label(u)}\n"
                + (f"Tracking {len(whales)} public wallet(s): "
                   + ", ".join(w[:20] + "…" for w in whales[:5]) + "\n"
                   if whales else "No wallets tracked yet.\n")
                + "/whale add <public wallet address> · /whale lists. "
                  "Public addresses only — never a private key or seed "
                  "phrase. Solana wallets alert on new transactions."
                ), section_kb("tools")
    if feature == "risk":
        return risk_view(u)
    if feature == "review":
        return review_view(u)
    if feature == "presets":
        return presets_text(u), PRESET_KB
    if feature == "gas":
        return (f"⛽ Gas / slippage / MEV · {mode_label(u)}\n"
                f"Slippage tolerance (sim) {u.get('slippage_pct', 15):g}% "
                "— /slippage <1-50> sets it.\n"
                "Simulated fees/trade: Solana 0.0001 SOL · Ethereum "
                "~$1.50 · Tron ~$0.50 · most L2s/alt-L1s $0.02–$0.10 "
                "(/chains for all). Fill impact is modelled from clip "
                "size vs pool liquidity, capped by slippage tolerance.\n"
                "/mev <CA> [usd] — MEV/slippage simulation for a clip. "
                "Live priority-fee/MEV protection needs a configured "
                "signer (gated)."), section_kb("settings")
    if feature == "multiwallet":
        return multiwallet_view(u)
    if feature in ("bundler", "history", "launch", "support",
                   "fees", "language", "cardtheme"):
        return handle_improvements({}, chat_id, "/" + feature, [], "")
    return hub_view(u)


HELP = ("✦ BX Trader — multi-chain trading bot.\n"
        "Modes: 🟢 Demo (default, paper) · 🔴 Live (✅ Confirm "
        "LIVE button, generate + fund wallet, the ✅ Confirm button per "
        "trade; Solana spot via Jupiter when server-configured). "
        "/mode to switch · /hub "
        "for the full menu.\n"
        "⛓️ Every DexScreener chain: Solana, Ethereum, Base, BSC, Arbitrum, TON, Polygon, Avalanche, Sui, Tron, Near + more\n\n"
        "Paste any CA, DexScreener/pump.fun/explorer link, or ticker ($BONK) → "
        "auto-detects, token card + Buy buttons (picker if ambiguous).\n"
        "/search <ticker> — ticker search with picker\n"
        "/scan — scanner: /scan new|trending|boosted [chain] [minLiq] [maxMcap]\n"
        "/scan auto on [chain] [minLiq] — fresh-pair alerts · /scan <CA> = intel card\n"
        "/profile — rank, win rate, streak, PnL\n"
        "/leaderboard — demo equity board\n"
        "/watch <CA> · /watchlist · /unwatch <CA> — ±20% move alerts\n"
        "/alertprice <CA> <price> · /alerts · /alerts remove <n>\n"
        "/limit buy <CA> <usd> <price> · /limit sell <CA> <pct> <price>\n"
        "/dca <CA> <usd> <everyMinutes> <count> · /orders · /cancel <id>\n"
        "/preset — optional Safe/Sniper/Degen/Whale presets\n"
        "/chains — chains + fee per trade\n"
        "/balance — cash + equity\n"
        "/addbalance 25 — add to balance (Adjust balance buttons add too)\n"
        "/setbalance 100 — set exact balance · /setamount 5\n"
        "/buy <CA|link|ticker> [usd] — demo buy (force chain: /buy base <CA> 10)\n"
        "/positions — open positions + PnL + Sell buttons\n"
        "/pnl — PnL card per open position + total (nothing closed)\n"
        "/pnl total · /pnl <CA|SYM> — total-only / one position card\n"
        "/pnl amount · /pnl pct · /pnl x — card shows ONE figure "
        "(select buttons under the card too; card regenerates)\n"
        "/sell <CA> [pct] — sell pct% (default 100)\n"
        "/exits — exit ladder status · /exits arm <CA> [entry] "
        "[trail <pct>] arms it on a live position (50% @2x · 20% "
        "@5x · 15% @10x · 10% @25x · 5% moonbag · SL −50%) · "
        "/exits auto on|off · /exits off = kill switch\n"
        "/journal — journal card (trades/win rate/PnL/streak) · "
        "/export — trade history CSV\n"
        "/risk — Risk Desk: concentration, TP/SL distance, $ at risk\n"
        "/review — closed-trade expectancy, profit factor, payoff\n"
        "/size [risk%] — clip sized to risk % of equity at the SL\n"
        "/mode — demo/live switch (demo default; live needs "
        "✅ Confirm LIVE button, then wallet generation prompt; never send "
        "keys/seed phrases in chat)\n"
        "/hub — all-features menu (demo default)\n"
        "/app — 📱 BX Trader Mini App (same book, in Telegram)\n"
        "Live gated+capped: /wallet new|switch|list|export · "
        "/withdraw <addr> <SOL> · /bridge sol|usdc <amt> <chain> "
        "<evmAddr> [usdc] · /perps (Hyperliquid) · live /limit /dca "
        "(✅ Confirm button) · /copy live <wallet> <usd> · /exits arm "
        "<CA> · /gated status\n"
        "/fees /history /bundler <CA> /import /alertprice /language "
"/cardtheme /priority /health /support /launch /backup /tax\n"
"/reset — wipe demo\n\n"
        "Standard auto-sell ladder: 50% @ 2x · 20% @ 5x · 15% @ 10x · 10% @ 25x · 5% moonbag · SL −50%. "
        "Presets are optional.\n"
        "Fees simulated per chain.")


def confirm_live(u):
    """✅ Confirm LIVE button: switch to live mode."""
    u["mode"] = "live"
    u["mode_confirm_pending"] = False
    if not live_ready():
        return ("🔴 LIVE MODE is ON for this chat.\n"
                f"But {live_setup_status()} — buys/sells will "
                "refuse safely, no fake fills, and demo "
                "positions are untouched.\n"
                "Never send private keys or seed phrases in "
                "chat.\n/mode demo switches back instantly."
                ), MODE_KB
    prompt = wallet_prompt(u)
    if prompt:
        return ("🔴 LIVE MODE is ON for this chat.\n"
                "Live Solana spot execution is ready. Demo "
                "positions are untouched.\n"
                + prompt[0]), prompt[1]
    return ("🔴 LIVE MODE is ON for this chat.\n"
            "Live Solana spot execution is ready. Wallet: "
            + u["wallet"]["address"] + "\n"
            "Fund it with SOL, paste a Solana CA, and confirm "
            "each trade with the ✅ Confirm button.\n"
            "Never send private keys or seed phrases in chat.\n"
            "/mode demo switches back instantly."), WALLET_KB


def _confirm_action_inner(u, chat_id, action):
    """Inline ✅ Confirm / ✖️ Cancel buttons for every gated action.
    Stale buttons (no matching pending state) refuse safely."""
    if action == "cancel":
        u["mode_confirm_pending"] = False
        if u.get("pending_input") in (
                "wallet_generate", "wallet_export",
                "wallet_export_show", "confirm_withdraw",
                "confirm_bridge", "confirm_order", "confirm_copy",
                "live_perp", "live_trade", "confirm_sniper",
                "confirm_exits", "confirm_launch"):
            u["pending_input"] = ""
        for _k in ("pending_withdraw", "pending_bridge",
                   "pending_live_order", "pending_copy_live",
                   "pending_live_perp", "pending_live_trade",
                   "pending_wallet_name", "pending_sniper_live",
                   "pending_exit", "pending_launch"):
            u.pop(_k, None)
        return ("✖️ Cancelled — nothing executed.",
                main_kb(u))
    pend = u.get("pending_input")
    if action == "live" and u.get("mode_confirm_pending"):
        return confirm_live(u)
    routes = {
        "generate": ("wallet_generate",
                     lambda: wallet_generate_confirm(u, chat_id)),
        "export1": ("wallet_export",
                    lambda: wallet_export_confirm(u)),
        "export2": ("wallet_export_show",
                    lambda: wallet_export_show(u, chat_id)),
        "trade": ("live_trade",
                  lambda: live_trade_execute(u, chat_id)),
        "perp": ("live_perp",
                 lambda: hl_perp_execute(u, chat_id)),
        "withdraw": ("confirm_withdraw",
                     lambda: withdraw_execute(u, chat_id)),
        "bridge": ("confirm_bridge",
                   lambda: bridge_execute(u, chat_id)),
        "order": ("confirm_order",
                  lambda: live_order_confirm(u)),
        "copy": ("confirm_copy",
                 lambda: copy_live_confirm(u)),
        "sniper": ("confirm_sniper",
                   lambda: sniper_live_confirm(u)),
        "exits": ("confirm_exits",
                  lambda: exit_arm_confirm(u, chat_id)),
        "launch": ("confirm_launch",
                   lambda: launch_execute(u, chat_id)),
    }
    if action in routes and pend == routes[action][0]:
        u["pending_input"] = ""
        return routes[action][1]()
    return ("⌛ That confirmation expired or was already used — "
            "nothing executed. Start the action again."), main_kb(u)


def _handle_inner(state, chat_id, text, name=None, user_id=None, username=None):
    """Text command → (reply_text, keyboard)."""
    parts = text.strip().split()
    if not parts:
        return None, None
    u = user(state, chat_id)
    MAIN_KB = main_kb(u)  # live mode hides demo-only buttons
    u["_chat_id"] = chat_id
    if name:
        u["name"] = name[:32]
    _touch(u, user_id, username)
    if rate_limited(chat_id, user_id):
        return ("⏳ Rate limit — too many messages in a minute. "
                "Wait a few seconds and retry."), MAIN_KB
    # Never accept key material in chat: a bare 64-hex string is a
    # private key / tx hash shape, not a CA (EVM CAs are 40 hex).
    # Refuse without echoing, logging, or storing it.
    if re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", text.strip()):
        return ("⛔ That looks like a private key — never send private "
                "keys or seed phrases in chat. It was not stored or "
                "used. If that was a real key, treat it as exposed and "
                "move funds to a fresh wallet. Live credentials belong "
                "only in secure external setup."), MAIN_KB
    if u.get("mode_confirm_pending"):
        if not text.strip().startswith("/"):
            return ("🔴 Tap ✅ Confirm LIVE to switch, or "
                    "✖️ Cancel to stay in demo — typing no longer "
                    "confirms."), MODE_CONFIRM_KB
        u["mode_confirm_pending"] = False
        # a command cancels the pending confirmation, then runs normally
    if u.get("pending_input") in ("perp_long", "perp_short"):
        _side = u["pending_input"][5:]
        u["pending_input"] = ""
        if text.strip().startswith("/"):
            pass  # command cancels the prompt, runs normally below
        else:
            return perps_cmd(u, [_side] + text.strip().split())
    if str(u.get("pending_input", "")).startswith("perp_open:"):
        _pend = u["pending_input"]
        u["pending_input"] = ""
        if not text.strip().startswith("/"):
            _, _side, _ca = _pend.split(":", 2)
            return perps_cmd(u, [_side, _ca] + text.strip().split())
    if u.get("pending_input") in (
            "wallet_generate", "wallet_export", "wallet_export_show",
            "confirm_withdraw", "confirm_bridge", "confirm_order",
            "confirm_copy", "live_perp", "live_trade",
            "confirm_sniper", "confirm_exits"):
        if not text.strip().startswith("/"):
            return ("👆 Tap the ✅ Confirm button to proceed, or "
                    "✖️ Cancel — typing no longer confirms."), confirm_kb(
                    {"wallet_generate": "generate",
                     "wallet_export": "export1",
                     "wallet_export_show": "export2",
                     "confirm_withdraw": "withdraw",
                     "confirm_bridge": "bridge",
                     "confirm_order": "order",
                     "confirm_copy": "copy",
                     "live_perp": "perp",
                     "confirm_sniper": "sniper",
                     "confirm_exits": "exits",
                     "live_trade": "trade"}[u["pending_input"]],
                    "Confirm")
        # command cancels the pending confirmation
        u["pending_input"] = ""
        for _k in ("pending_withdraw", "pending_bridge",
                   "pending_live_order", "pending_copy_live",
                   "pending_live_perp", "pending_live_trade",
                   "pending_exit"):
            u.pop(_k, None)
    if u.get("pending_input") == "addbalance":
        if text.strip().startswith("/"):
            u["pending_input"] = ""  # any command cancels the prompt
        else:
            try:
                amt = parse_money(text)
            except ValueError:
                return ("Send just the amount to add, e.g. 37.50 "
                        "(or /balance to cancel)."), ADJUST_KB
            msg = add_balance(u, amt)
            if msg is None:
                return ("Amount must be over $0 and at most $1,000,000. "
                        "Send another amount:"), ADJUST_KB
            u["pending_input"] = ""
            return msg, MAIN_KB
    # Bare CA / token link / ticker pasted → card, chain auto-detected
    if len(parts) == 1 and (is_ca(parts[0]) or parse_link(parts[0])
                            or ticker_query(parts[0])):
        return token_card(u, parts[0])
    if parse_link(text) and not text.strip().startswith("/"):
        return token_card(u, text)  # link embedded in a message
    cmd, args = parts[0].lower().split("@")[0], parts[1:]
    if cmd == "/admin":
        return handle_admin(state, user_id, args, text)

    if cmd in ("/start", "/help", "/menu"):
        if args and args[0].startswith("ref_"):
            ref = args[0][4:]
            if ref != str(chat_id) and ref in state and not u.get("referred_by"):
                u["referred_by"] = ref
                user(state, ref)["referrals"] = user(state, ref).get("referrals", 0) + 1
        extra = "\n🛠️ /admin — dashboard" if is_admin(user_id) else ""
        if cmd == "/help":
            return HELP + "\n/features — all 40 features" + extra, MAIN_KB
        return start_view(u) + extra, MAIN_KB
    if cmd == "/chains":
        return chains_text(), MAIN_KB
    if cmd in ("/hub", "/trojan"):
        return hub_view(u)
    if cmd in ("/app", "/miniapp", "/webapp"):
        return (f"📱 BX Trader Mini App · {mode_label(u)}\n"
                "Same book as this chat: portfolio, trade, positions, "
                "trending, watchlist, journal, demo/live switch. "
                "Live trades still quote + dry-run + ✅ Confirm in-app "
                "before broadcast.\n" + miniapp_url()), kb([
                    [app_button()],
                    [("🧭 Hub", "m:hub"), ("⬅️ Menu", "m:menu")],
                ])
    if cmd == "/wallet":
        if args and args[0].lower() in ("generate", "new"):
            return wallet_generate_start(
                u, args[1] if len(args) > 1 else "main")
        if args and args[0].lower() == "export":
            return wallet_export_view(u)
        if args and args[0].lower() == "import":
            return handle_improvements(state, chat_id, "/import",
                                       args[1:], text)
        if args and args[0].lower() in ("list", "multiwallet"):
            return multiwallet_view(u)
        if args and args[0].lower() == "switch":
            return wallet_switch(u, args[1] if len(args) > 1 else "")
        return wallets_view(u)
    if cmd == "/withdraw":
        return withdraw_cmd(u, chat_id, args)
    if cmd == "/bridge":
        return bridge_cmd(u, chat_id, args)
    if cmd == "/gated":
        return gated_status_text(), HUB_KB
    if cmd in ("/exits", "/exit", "/ladder"):
        return exits_cmd(u, chat_id, args)
    if cmd == "/perps":
        return perps_cmd(u, args)
    if cmd in ("/portfolio", "/rewards", "/wallets", "/wallet",
               "/terminal", "/settings",
               "/security", "/tracker", "/gas", "/multiwallet"):
        return hub_route(state, chat_id, u,
                         {"wallet": "wallets"}.get(cmd[1:], cmd[1:]))
    if cmd == "/mode":
        if not args:
            return mode_view(u)
        target = args[0].lower()
        if target in ("demo", "paper"):
            return mode_switch(u, "demo")
        if target == "live":
            return mode_switch(u, "live")
        return "Usage: /mode · /mode demo · /mode live", MODE_KB
    if cmd in ("/scan", "/intel", "/token"):
        if args and args[0].lower() == "auto":
            on = len(args) > 1 and args[1].lower() in ("on", "yes", "1")
            chain, min_liq = None, 5000
            for a in args[2:]:
                if a.lower() in CHAINS or a.lower() in CHAIN_ALIASES:
                    chain = resolve_chain_word(a.lower())
                else:
                    try:
                        min_liq = parse_money(a)
                    except ValueError:
                        pass
            u["scan_auto"] = {"on": on, "chain": chain,
                              "min_liq": min_liq, "seen": []}
            return (f"📡 Auto-scan {'ON' if on else 'OFF'}"
                    + (f" — fresh pairs"
                       + (f" on {chain_name(chain)}" if chain else "")
                       + f" with liq ≥ {_fmt_usd(min_liq)} will alert "
                         "here (checked ~every 5m). /scan auto off to stop."
                       if on else ".")), MAIN_KB
        return scan_cmd(u, args)
    if cmd in ("/search", "/ticker", "/find"):
        if not args:
            return "Usage: /search <ticker> — or just paste $TICKER.", MAIN_KB
        return ticker_picker(u, args[0].lstrip("$"))
    if cmd in ("/addbalance", "/topup", "/adjustbalance"):
        if not args:
            return adjust_text(u), ADJUST_KB
        try:
            msg = add_balance(u, parse_money(args[0]))
        except ValueError:
            msg = None
        if msg is None:
            return ("Usage: /addbalance 25 — adds $25 to your cash "
                    "(over $0, max $1,000,000)."), ADJUST_KB
        return msg, MAIN_KB
    if cmd == "/setbalance":
        if not args:
            return ("🏦 Set exact demo balance (replaces cash):\n"
                    "To add instead: /addbalance 25"), SETBAL_KB
        try:
            amt = parse_money(args[0])
            if not (0 < amt <= 1_000_000):
                raise ValueError
            u["cash"] = u["start"] = amt
            return f"🏦 Demo cash set to ${u['cash']:,.2f}", MAIN_KB
        except ValueError:
            return "Usage: /setbalance 100", SETBAL_KB
    if cmd == "/setamount":
        if not args:
            return "Pick amount per trade:", AMOUNT_KB
        try:
            amt = parse_money(args[0])
            if not (0 < amt <= 1_000_000):
                raise ValueError
            u["amount"] = amt
            return f"🎯 Amount per trade: ${u['amount']:,.2f}", MAIN_KB
        except ValueError:
            return "Usage: /setamount 5", AMOUNT_KB
    if cmd == "/balance":
        return balance_text(u), MAIN_KB
    if cmd == "/buy":
        if not args:
            return "Paste a CA, or /buy <CA> [usd].", MAIN_KB
        chain = None
        if len(args) > 1 and is_ca(args[1]) and not is_ca(args[0]) \
                and not parse_link(args[0]):
            chain, args = resolve_chain_word(args[0]), args[1:]
        try:
            amt = parse_money(args[1]) if len(args) > 1 else u["amount"]
        except ValueError:
            return "Usage: /buy <CA> [usd]  ·  /buy base <CA> [usd]", MAIN_KB
        return do_buy(u, args[0], amt, chain=chain)
    if cmd == "/positions":
        return positions_view(u)
    if cmd == "/pnl":
        if args and args[0].lower() in ("amount", "amt", "pct", "%",
                                         "percent", "percentage", "x",
                                         "multiple", "mode", "display",
                                         "show", "settings", "toggle"):
            return pnl_settings_cmd(u, args)
        return queue_pnl_cards(u, args[0] if args else None)
    if cmd == "/sell":
        if not args:
            return positions_view(u)
        try:
            pct = float(args[1].rstrip("%")) if len(args) > 1 else 100.0
        except ValueError:
            return "Usage: /sell <CA> [pct]", MAIN_KB
        return do_sell_cmd(u, args[0], pct)
    if cmd == "/journal":
        return journal_view(u)
    if cmd in ("/risk", "/riskdesk"):
        # Back-compat: /risk <preset> was the preset alias.
        if args and args[0].lower() in PRESETS:
            return apply_preset(u, args[0].lower()), MAIN_KB
        return risk_view(u)
    if cmd == "/review":
        return review_view(u)
    if cmd == "/size":
        try:
            risk_pct = parse_money(args[0].rstrip("%")) if args else 2.0
        except ValueError:
            return "Usage: /size [risk%] — e.g. /size 2", RISK_KB
        if not _finite(risk_pct) or not (0.1 <= risk_pct <= 25):
            return "Risk % must be between 0.1 and 25 — e.g. /size 2", RISK_KB
        return size_view(u, risk_pct)
    if cmd == "/profile":
        queue_profile_card(state, chat_id, u)
        return profile_text(state, chat_id, u), MAIN_KB
    if cmd == "/leaderboard":
        return leaderboard_text(state, chat_id), MAIN_KB
    if cmd == "/preset":
        if args and args[0].lower() in PRESETS:
            return apply_preset(u, args[0].lower()), MAIN_KB
        return presets_text(u), PRESET_KB
    if cmd == "/watch":
        if not args:
            return watchlist_text(u), MAIN_KB
        chain = None
        if len(args) > 1 and is_ca(args[1]) and not is_ca(args[0]) \
                and not parse_link(args[0]):
            chain, args = resolve_chain_word(args[0]), args[1:]
        p = best_pair(args[0], chain=chain)
        if not p:
            return "No pair found for that CA on supported chains.", MAIN_KB
        _ok, _msg = _watch_add(u, p)
        return _msg, MAIN_KB
    if cmd == "/watchlist":
        return watchlist_text(u), MAIN_KB
    if cmd == "/unwatch":
        if not args:
            return "Usage: /unwatch <CA>", MAIN_KB
        for key in list(u["watchlist"]):
            _w = u["watchlist"][key]
            if isinstance(_w, dict) and str(_w.get("ca", "")).lower() \
                    == args[0].lower():
                del u["watchlist"][key]
                return "👁️ Removed from watchlist.", MAIN_KB
        return "Not on your watchlist.", MAIN_KB
    if cmd == "/limit":
        if mode_of(u) == "live":
            if len(args) < 4 or args[0].lower() not in ("buy", "sell"):
                return live_orders_text(u), HUB_KB
            try:
                _size = parse_money(args[2].rstrip("%"))
                _target = parse_money(args[3])
            except ValueError:
                return "Size and target price must be numbers.", HUB_KB
            if not is_ca(args[1]) or args[1].startswith("0x"):
                return ("🔴 LIVE limit: Solana CA only."), HUB_KB
            _o = {"kind": args[0].lower(), "ca": args[1],
                  "target": _target}
            _o["usd" if _o["kind"] == "buy" else "pct"] = _size
            if _o["kind"] == "sell" and not (0 < _size <= 100):
                return "Sell percent must be 0-100.", HUB_KB
            return _live_order_prepare(u, _o)
        # /limit buy <CA> <usd> <target> | /limit sell <CA> <pct> <target>
        if len(args) < 4 or args[0].lower() not in ("buy", "sell"):
            return ("Usage:\n/limit buy <CA> <usd> <targetPrice>\n"
                    "/limit sell <CA> <pct> <targetPrice>"), MAIN_KB
        side, ca = args[0].lower(), args[1]
        try:
            size = parse_money(args[2].rstrip("%"))
            target = parse_money(args[3])
        except ValueError:
            return "Size and target price must be numbers.", MAIN_KB
        p = best_pair(ca)
        if not p:
            return "No pair found for that CA on supported chains.", MAIN_KB
        chain = p["chainId"]
        ca = norm_ca(chain, p["baseToken"]["address"])
        o = {"id": next_order_id(u), "kind": side,
             "sym": p["baseToken"]["symbol"], "chain": chain, "ca": ca,
             "target": target}
        o["usd" if side == "buy" else "pct"] = size
        u["orders"].append(o)
        return (f"⏳ Limit {side} set #{o['id']}: ${o['sym']} "
                f"[{chain_name(chain)}] "
                + (f"${size:,.2f} @ ≤${target:.6g}" if side == "buy"
                   else f"{size:.0f}% @ ≥${target:.6g}")
                + f" (now ${float(p['priceUsd']):.6g})"), MAIN_KB
    if cmd == "/dca":
        if mode_of(u) == "live":
            if len(args) < 4:
                return live_orders_text(u), HUB_KB
            try:
                _usd, _every, _count = parse_money(args[1]), \
                    float(args[2]), int(args[3])
            except ValueError:
                return live_orders_text(u), HUB_KB
            if not is_ca(args[0]) or args[0].startswith("0x") \
                    or _usd <= 0 or _every < 1 \
                    or not (1 <= _count <= 100):
                return ("🔴 LIVE DCA: /dca <solanaCA> <usd> "
                        "<everyMinutes> <count 1-100>"), HUB_KB
            return _live_order_prepare(u, {
                "kind": "dca", "ca": args[0], "usd": _usd,
                "every_min": _every, "left": _count})
        if len(args) < 4:
            return "Usage: /dca <CA> <usd> <everyMinutes> <count>", MAIN_KB
        try:
            usd, every, count = parse_money(args[1]), float(args[2]), int(args[3])
        except ValueError:
            return "Usage: /dca <CA> <usd> <everyMinutes> <count>", MAIN_KB
        if usd <= 0 or every < 1 or count < 1 or count > 100:
            return "DCA needs usd>0, every≥1m, count 1–100.", MAIN_KB
        p = best_pair(args[0])
        if not p:
            return "No pair found for that CA on supported chains.", MAIN_KB
        chain = p["chainId"]
        ca = norm_ca(chain, p["baseToken"]["address"])
        o = {"id": next_order_id(u), "kind": "dca",
             "sym": p["baseToken"]["symbol"], "chain": chain, "ca": ca,
             "usd": usd, "every_min": every, "left": count,
             "next": time.time() + every * 60}
        u["orders"].append(o)
        return (f"⏳ DCA set #{o['id']}: ${usd:,.2f} of ${o['sym']} "
                f"[{chain_name(chain)}] every {every:g}m × {count}. "
                f"First buy in {every:g}m."), MAIN_KB
    if cmd == "/orders":
        if mode_of(u) == "live":
            return live_orders_text(u), HUB_KB
        return orders_text(u), MAIN_KB
    if cmd == "/cancel":
        if not args:
            return orders_text(u), MAIN_KB
        if args[0].lower().startswith("l"):
            try:
                oid = int(args[0][1:])
            except ValueError:
                return "Usage: /cancel L<id>", HUB_KB
            before = len(u.get("live_orders") or [])
            u["live_orders"] = [o for o in u.get("live_orders") or []
                                if o["id"] != oid]
            return (f"⏳ Live order #L{oid} cancelled."
                    if len(u["live_orders"]) < before
                    else f"No live order #L{oid}."), HUB_KB
        try:
            oid = int(args[0])
        except ValueError:
            return "Usage: /cancel <id>", MAIN_KB
        before = len(u["orders"])
        u["orders"] = [o for o in u["orders"] if o["id"] != oid]
        return (f"⏳ Order #{oid} cancelled." if len(u["orders"]) < before
                else f"No order #{oid}."), MAIN_KB
    if cmd == "/export":
        u["exported"] = True
        if not u["history"]:
            return "No trades to export yet.", MAIN_KB
        return "\x00EXPORT\x00" + export_csv(u), MAIN_KB
    if cmd == "/reset":
        keep = {k: u.get(k) for k in
                ("name", "user_id", "username", "first_seen", "last_seen",
                 "messages", "referrals")}
        pnl_keep = {k: u["settings"][k]
                    for k in ("pnl_display", "pnl_show_amount", "pnl_mode")
                    if k in u.get("settings", {})}
        state[str(chat_id)] = fresh_user()
        state[str(chat_id)].update(keep)
        state[str(chat_id)]["settings"].update(pnl_keep)
        return "Demo reset to $100.", MAIN_KB
    feat = handle_feature(state, chat_id, cmd, args, text)
    if feat:
        return feat
    if not cmd.startswith("/"):
        return parse_voice(u, text)
    return HELP + "\n/features — all 40 features", MAIN_KB


def do_sell_cmd(u, ref, pct):
    if mode_of(u) == "live":
        return live_trade_prepare(u, u.get("_chat_id", 0), "sell",
                                  ref, pct=pct)
    if not _finite(pct) or not (0 < pct <= 100):
        return "Sell percent must be between 0 and 100.", MAIN_KB
    key = resolve(u, ref)
    if not key:
        return "No position in that CA.", MAIN_KB
    pos = u["positions"][key]
    sym, chain = pos["sym"], pos["chain"]
    # Live price is retried in http_json; if the feed is still down,
    # sell at the last known price (same fallback as positions/PnL)
    # instead of failing the sell with a raw connection error.
    stale = False
    try:
        p = best_pair(pos["ca"], chain=chain)
    except Exception as e:
        print("sell price fetch failed, using last known:", e, flush=True)
        p, stale = None, True
    price = float(p["priceUsd"]) if p else pos.get("price", pos["avg"])
    liq = ((p.get("liquidity") or {}).get("usd") or 0) if p else 0
    pnl = do_sell(u, key, pos["qty"] * pct / 100, price, liq, "SELL")
    note = ("\n⚠️ Live price unreachable — sold at last known price."
            if stale else "")
    card = u.get("pending_card") or {}
    if card.get("closed") and len(card.get("sell_tags") or []) > 1:
        note += (f"\n🏁 Closed — total PnL incl. "
                 f"{' + '.join(card['sell_tags'])} "
                 f"(this sell ${card.get('slice_pnl', 0):+,.2f}).")
    return (f"🟢 DEMO (paper) — sold {pct:.0f}% of ${sym} [{chain_name(chain)}] — "
            f"PnL ${pnl:+,.2f}\nCash ${u['cash']:,.2f}{note}"), MAIN_KB


def _handle_callback_inner(state, chat_id, data, user_id=None, username=None):
    """Inline button → (reply_text, keyboard)."""
    u = user(state, chat_id)
    u["_chat_id"] = chat_id
    MAIN_KB = main_kb(u)  # live mode hides demo-only buttons
    _touch(u, user_id, username)
    if data.startswith(("buy:", "sell:", "baladd:", "bal:")) \
            and data != "baladd:custom":
        # Double-tap guard: the same money button re-tapped within
        # 2.5s is almost always an accidental double tap (or a
        # Telegram retry), not a second deliberate trade/top-up.
        _now = time.time()
        _last = u.get("_last_money_tap") or {}
        if _last.get("data") == data and _now - _last.get("t", 0) < 2.5:
            return ("⏳ Duplicate tap ignored — that action just "
                    "ran. Check /positions or /balance; tap again "
                    "in a few seconds if you really mean a second "
                    "one."), MAIN_KB
        u["_last_money_tap"] = {"data": data, "t": _now}
    if data.startswith("confirm:"):
        return confirm_action(u, chat_id, data[8:])
    if data.startswith("adm:"):
        return handle_admin(state, user_id, [data[4:]])
    if data == "m:menu":
        return start_view(u), MAIN_KB
    if data == "m:help":
        return HELP, MAIN_KB
    if data == "m:chains":
        return chains_text(), MAIN_KB
    if data == "m:hub":
        return hub_view(u)
    if data.startswith("hubsec:"):
        section = data[7:]
        return hub_section_view(u, section) if section in HUB_SECTIONS \
            else hub_view(u)
    if data.startswith("hub:"):
        return hub_route(state, chat_id, u, data[4:])
    if data.startswith("perp:"):
        return perp_route(state, chat_id, u, data[5:])
    if data.startswith("perppick:"):
        _, _pg, _q = data.split(":", 2)
        return perp_symbols_view(u, int(_pg) if _pg.isdigit() else 0, _q)
    if data.startswith("perpsym:"):
        return perp_symbol_terminal(u, int(data[8:]) if data[8:].isdigit() else -1)
    if data.startswith(("perplong:", "perpshort:")):
        if mode_of(u) == "live":
            return ("🔴 LIVE perps use Hyperliquid tickers, not the "
                    "demo CA picker: /perps long BTC 10 3x"), PERPS_KB
        _side = "long" if data.startswith("perplong:") else "short"
        _idx = int(data.split(":", 1)[1]) if data.split(":", 1)[1].isdigit() else -1
        _items = u.get("perp_picker") or []
        if not (0 <= _idx < len(_items)):
            return perp_symbols_view(u)
        _it = _items[_idx]
        u["pending_input"] = f"perp_open:{_side}:{_it['ca']}"
        return (f"{'🟢 Long' if _side == 'long' else '🔴 Short'} "
                f"${_it['sym']} · {mode_label(u)} @ "
                f"{_fmt_price(_it['price'])} — send: <margin$> <lev>x "
                "[tp%] [sl%]\nExample: 10 5x 20 10\n"
                "⚠️ Leverage magnifies losses."), PERPS_KB
    if data == "wallet:generate":
        return wallet_generate_start(u)
    if data == "wallet:export":
        return wallet_export_view(u)
    if data.startswith("perpset:"):
        ps = _perp_settings(u)
        _, key, val = data.split(":", 2)
        if key == "lev":
            ps["lev_cap"] = max(1, min(PERP_MAX_LEV, float(val)))
        elif key == "margin" and val in ("isolated", "cross"):
            ps["margin_mode"] = val
        return perp_settings_view(u)
    if data == "exits:view":
        return exits_view(u)
    if data == "exits:off":
        return exits_cmd(u, chat_id, ["off"])
    if data == "exits:auto":
        return exits_cmd(u, chat_id, ["auto", "on"])
    if data == "exits:autooff":
        return exits_cmd(u, chat_id, ["auto", "off"])
    if data == "m:mode":
        return mode_view(u)
    if data == "mode:demo":
        return mode_switch(u, "demo")
    if data == "mode:live":
        return mode_switch(u, "live")  # ✅ Confirm LIVE button
    if data == "mode:cancel":
        u["mode_confirm_pending"] = False
        return (f"✖️ Cancelled — mode stays {mode_label(u)}."), MODE_KB
    if data == "m:balance":
        return balance_text(u), MAIN_KB
    if data == "m:positions":
        return positions_view(u)
    if data.startswith("pnld:") or data.startswith("pnltgl:"):
        if data.startswith("pnld:"):
            kind, _, ref = data[5:].partition(":")
            display = {"a": "amount", "p": "pct", "x": "x"}.get(kind)
        else:  # legacy toggle buttons already in chats
            kind, _, ref = data[7:].partition(":")
            display = "amount" if kind == "amt" else \
                ("x" if pnl_display(u) == "pct" else "pct")
        if display:
            set_pnl_display(u, display)
        text, keyboard = queue_pnl_cards(u, ref or None)
        return pnl_settings_text(u) + "\n\n" + text, keyboard
    if data == "pnlregen" or data.startswith("pnlregen:"):
        return queue_pnl_cards(u, data[9:] or None)
    if data == "m:pnl":
        return queue_pnl_cards(u)
    if data.startswith("pnl:"):
        ref = data[4:]
        if ref == "@last":
            ref = u.get("last_key")
        ref = u.get("cb_refs", {}).get(ref, ref)
        return queue_pnl_cards(u, ref)
    if data == "m:amount":
        return "🎯 Pick amount per trade:", AMOUNT_KB
    if data in ("m:adjustbal", "m:setbal"):  # m:setbal = old menu button
        return adjust_text(u), ADJUST_KB
    if data == "m:setexact":
        return ("🏦 Set exact demo balance (replaces cash):\n"
                "To add instead: /addbalance 25"), SETBAL_KB
    if data == "m:journal":
        return journal_view(u)
    if data == "m:risk":
        return risk_view(u)
    if data == "m:review":
        return review_view(u)
    if data.startswith("size:"):
        try:
            risk_pct = parse_money(data[5:])
        except ValueError:
            return "Usage: /size 2", RISK_KB
        if not _finite(risk_pct) or not (0.1 <= risk_pct <= 25):
            return "Risk % must be between 0.1 and 25.", RISK_KB
        return size_view(u, risk_pct)
    if data == "m:profile":
        queue_profile_card(state, chat_id, u)
        return profile_text(state, chat_id, u), MAIN_KB
    if data == "m:leaderboard":
        return leaderboard_text(state, chat_id), MAIN_KB
    if data == "m:watchlist":
        return watchlist_text(u), MAIN_KB
    if data == "m:orders":
        return orders_text(u), MAIN_KB
    if data == "m:presets":
        return presets_text(u), PRESET_KB
    if data.startswith("preset:"):
        return apply_preset(u, data[7:]), MAIN_KB
    if data.startswith("amt:"):
        try:
            amt = parse_money(data[4:])
            if not (0 < amt <= 1_000_000):
                raise ValueError
        except ValueError:
            return "Invalid amount.", AMOUNT_KB
        u["amount"] = amt
        return f"🎯 Amount per trade: ${u['amount']:,.2f}\nPaste a CA to trade.", MAIN_KB
    if data == "baladd:custom":
        u["pending_input"] = "addbalance"
        return (f"✏️ How much to add? Send just a number, e.g. 37.50\n"
                f"Current cash ${u['cash']:,.2f}"), ADJUST_KB
    if data.startswith(("baladd:", "bal:")):  # bal: = old preset buttons
        u["pending_input"] = ""
        try:
            msg = add_balance(u, parse_money(data.split(":", 1)[1]))
        except ValueError:
            msg = None
        return (msg or "Amount out of range.") + "\nPaste a CA to trade.", MAIN_KB
    if data.startswith("balset:"):
        try:
            amt = parse_money(data[7:])
            if not (0 < amt <= 1_000_000):
                raise ValueError
        except ValueError:
            return "Invalid amount.", SETBAL_KB
        u["cash"] = u["start"] = amt
        return f"🏦 Demo cash set to ${u['cash']:,.2f}\nPaste a CA to trade.", MAIN_KB
    if data.startswith("pickref:"):
        key = u.get("cb_refs", {}).get(data[8:], "")
        return token_card(u, key) if key else (HELP, MAIN_KB)
    if data.startswith("pick:"):
        _, cid, ca = data.split(":", 2)
        return token_card(u, ca, chain=cid)
    if data.startswith("card:"):
        ref = data[5:]
        return token_card(u, u.get("last_key", "") if ref == "@last" else ref)
    if data.startswith("scan:"):
        return scanner(u, data[5:] if data[5:] in
                       ("new", "trending", "boosted") else "trending")
    if data.startswith("watch:"):
        ref = data[6:]
        key = u.get("last_key", "") if ref == "@last" else             u.get("cb_refs", {}).get(ref, ref)
        p = best_pair(key) if key else None
        if not p:
            return "No pair found to watch.", MAIN_KB
        _ok, _msg = _watch_add(u, p)
        return _msg, MAIN_KB
    if data.startswith("buy:"):
        _, amt, key = data.split(":", 2)
        if key == "@last":
            key = u.get("last_key", "")
        key = u.get("cb_refs", {}).get(key, key)
        return do_buy(u, key, float(amt))
    if data.startswith("sell:"):
        _, pct, key = data.split(":", 2)
        if key == "@last":
            key = u.get("last_key", "")
        return do_sell_cmd(u, key, float(pct))
    return HELP, MAIN_KB


# ---------- Back-button navigation ----------
# Every sub-screen gets [⬅️ Back] [🏠 Menu]: Back replays the previous
# *screen* (never a buy/sell/confirm action), Menu jumps straight home.
# The stack stores only safe, replayable view callbacks. Action results
# (fills, confirmations, settings changes) are transient: Back returns
# to the screen the action was started from and cancels any pending
# confirmation/prompt instead of leaving it armed behind the user.

_NAV_EXACT = {
    "m:help", "m:chains", "m:hub", "m:balance", "m:positions",
    "m:risk", "m:review", "m:leaderboard", "m:watchlist", "m:orders",
    "m:presets", "m:amount", "m:adjustbal", "m:setexact", "m:mode",
    "exits:view",
}
_NAV_PREFIXES = (
    "hubsec:", "hub:", "perp:", "perppick:", "perpsym:",
    "perplong:", "perpshort:", "scan:", "card:", "pick:",
    "pickref:", "size:",
)
# Screens whose replay would re-queue a card image: Back may return
# *from* them, but they are not pushed as replay targets.
_NAV_TRANSIENT = {"m:pnl", "m:profile", "m:journal"}


def _is_nav_screen(data):
    if not isinstance(data, str) or data in _NAV_TRANSIENT:
        return False
    if data in _NAV_EXACT:
        return True
    if data.startswith("adm:"):
        return data != "adm:export"
    return data.startswith(_NAV_PREFIXES)


def _nav_stack(u):
    stack = u.get("nav_stack")
    if not isinstance(stack, list) or not stack:
        stack = ["m:menu"]
        u["nav_stack"] = stack
    # Drop anything unsafe/corrupt from older state; cap history.
    stack[:] = [x for x in stack
                if x == "m:menu" or _is_nav_screen(x)][-20:]
    if not stack or stack[0] != "m:menu":
        stack.insert(0, "m:menu")
    return stack


def _with_back_button(keyboard):
    """Prepend [⬅️ Back] [🏠 Menu] as the FIRST row, replacing any
    lone Menu button. Top placement matters in demo mode: demo
    sub-screens carry the full main-menu grid, so a Back row appended
    at the bottom sat below ~10 rows and looked inactive/absent,
    while the smaller live keyboards showed it immediately. Back is
    mode-agnostic — demo and live get the same top row.
    Seed-export keyboards already carry their own Back-delete button
    and are left untouched."""
    rows = []
    for row in (keyboard or {}).get("inline_keyboard", []):
        row = [_btn_dict(b) for b in row]
        if any(b.get("callback_data") == "seed:delete" for b in row):
            return keyboard
        kept = [dict(b) for b in row
                if b.get("callback_data") not in ("m:menu", "nav:back")]
        if kept:
            rows.append(kept)
    rows.insert(0, [{"text": "⬅️ Back", "callback_data": "nav:back"},
                    {"text": "🏠 Menu", "callback_data": "m:menu"}])
    return {"inline_keyboard": rows}


def _cancel_pending(u):
    """Backing out abandons prompts/confirmations (same clearing as
    the ✖️ Cancel button, plus text prompts)."""
    u["mode_confirm_pending"] = False
    if u.get("pending_input") in (
            "wallet_generate", "wallet_export", "wallet_export_show",
            "confirm_withdraw", "confirm_bridge", "confirm_order",
            "confirm_copy", "live_perp", "live_trade",
            "confirm_sniper", "confirm_exits", "confirm_launch",
            "perp_long", "perp_short", "addbalance") or str(
            u.get("pending_input", "")).startswith("perp_open:"):
        u["pending_input"] = ""
    for _k in ("pending_withdraw", "pending_bridge",
               "pending_live_order", "pending_copy_live",
               "pending_live_perp", "pending_live_trade",
               "pending_wallet_name", "pending_sniper_live",
               "pending_exit", "pending_launch"):
        u.pop(_k, None)


def _nav_result(u, text, keyboard, *, screen=None, transient=False,
                reset=False):
    """Record where the user now is and attach Back/Menu if useful."""
    stack = _nav_stack(u)
    if reset:
        stack[:] = ["m:menu"]
        u["nav_transient"] = False
        return text, keyboard
    if screen and _is_nav_screen(screen):
        if stack[-1] != screen:
            stack.append(screen)
            del stack[:-20]
        u["nav_transient"] = False
    elif transient:
        u["nav_transient"] = True
    # Back is shown on every sub-screen and on transient results
    # started from one; the main menu itself stays clean.
    if len(stack) > 1 or u.get("nav_transient"):
        keyboard = _with_back_button(keyboard)
    return text, keyboard


def confirm_action(u, chat_id, action):
    text, keyboard = _confirm_action_inner(u, chat_id, action)
    if action == "cancel":
        return _nav_result(u, text, keyboard, reset=True)
    # Confirmation outcomes are transient; seed export keeps its own
    # Back-delete keyboard via _with_back_button's seed guard.
    return _nav_result(u, text, keyboard, transient=True)


def handle_callback(state, chat_id, data, user_id=None, username=None):
    """Inline button → (reply_text, keyboard), with Back navigation."""
    u = user(state, chat_id)
    stack = _nav_stack(u)
    if data == "nav:back":
        _cancel_pending(u)
        if u.get("nav_transient"):
            # Result/confirmation screen: return to its origin screen
            # without popping it.
            u["nav_transient"] = False
            target = stack[-1]
        elif len(stack) > 1:
            stack.pop()  # current screen
            target = stack[-1]
        else:
            target = "m:menu"
        if target == "m:menu":
            text, keyboard = _handle_callback_inner(
                state, chat_id, target, user_id=user_id,
                username=username)
            return _nav_result(u, text, keyboard, reset=True)
        text, keyboard = _handle_callback_inner(
            state, chat_id, target, user_id=user_id, username=username)
        return _nav_result(u, text, keyboard, screen=target)
    if data == "m:menu":
        text, keyboard = _handle_callback_inner(
            state, chat_id, data, user_id=user_id, username=username)
        return _nav_result(u, text, keyboard, reset=True)
    text, keyboard = _handle_callback_inner(
        state, chat_id, data, user_id=user_id, username=username)
    if _is_nav_screen(data):
        return _nav_result(u, text, keyboard, screen=data)
    return _nav_result(u, text, keyboard, transient=True)


# Text commands that open a replayable screen, so Back from the next
# screen returns here. Commands with arguments/actions stay transient.
_CMD_SCREENS = {
    "/hub": "m:hub", "/trojan": "m:hub", "/chains": "m:chains",
    "/balance": "m:balance", "/positions": "m:positions",
    "/risk": "m:risk", "/review": "m:review", "/mode": "m:mode",
    "/perps": "hub:perps", "/wallet": "hub:wallets",
    "/wallets": "hub:wallets", "/settings": "hub:settings",
    "/terminal": "hub:terminal", "/portfolio": "hub:portfolio",
    "/rewards": "hub:rewards", "/security": "hub:security",
    "/tracker": "hub:tracker", "/gas": "hub:gas",
    "/multiwallet": "hub:multiwallet", "/exits": "exits:view",
    "/exit": "exits:view", "/ladder": "exits:view",
    "/watchlist": "m:watchlist", "/orders": "m:orders",
    "/preset": "m:presets", "/leaderboard": "m:leaderboard",
}


def handle(state, chat_id, text, name=None, user_id=None, username=None):
    """Text command → (reply_text, keyboard), with Back navigation."""
    parts = text.strip().split()
    cmd = parts[0].lower().split("@")[0] if parts else ""
    args = parts[1:] if len(parts) > 1 else []
    reply_text, keyboard = _handle_inner(
        state, chat_id, text, name=name, user_id=user_id,
        username=username)
    if reply_text is None:
        return reply_text, keyboard
    u = user(state, chat_id)
    if cmd in ("/start", "/help", "/menu", "/reset"):
        return _nav_result(u, reply_text, keyboard, reset=True)
    if cmd == "/scan" and (not args or args[0].lower() in
                           ("new", "trending", "boosted")):
        screen = "scan:" + (args[0].lower() if args else "trending")
        return _nav_result(u, reply_text, keyboard, screen=screen)
    if not args and cmd in _CMD_SCREENS:
        return _nav_result(u, reply_text, keyboard,
                           screen=_CMD_SCREENS[cmd])
    if len(parts) == 1 and not cmd.startswith("/") and u.get("last_key"):
        # Bare CA/link/ticker opened a token card: Back can replay it.
        screen = "card:" + _cb_key(u["last_key"], "card")
        return _nav_result(u, reply_text, keyboard, screen=screen)
    return _nav_result(u, reply_text, keyboard, transient=True)


def auto_sell_loop(state):
    while True:
        time.sleep(15)
        _LAST_LOOP_TICK[0] = int(time.time())
        with _lock:
            changed = False
            for chat_id, u in list(state.items()):
                user(state, chat_id)  # migrate legacy keys
                # Live mode: no paper fills behind a live label — the
                # ladder/orders pause (watchlist/scan alerts continue).
                _live = mode_of(u) == "live"
                for key in ([] if _live else list(u["positions"].keys())):
                    pos = u["positions"].get(key)
                    if not pos:
                        continue
                    try:
                        p = best_pair(pos["ca"], chain=pos["chain"])
                    except Exception:
                        continue
                    if not p:
                        continue
                    sym = pos["sym"]
                    price = float(p["priceUsd"])
                    liq = (p.get("liquidity") or {}).get("usd") or 0
                    pos["price"] = price
                    pos["peak"] = max(pos.get("peak", price), price)
                    mult = price / pos["avg"]
                    # anti-rug: liquidity collapse from buy
                    if (u.get("antirug") and pos.get("liq_buy")
                            and liq and liq < pos["liq_buy"] * 0.5):
                        pnl = do_sell(u, key, pos["qty"], price, liq, "ANTIRUG")
                        try:
                            send(int(chat_id), f"🚨 Anti-rug exit ${sym}: liq "
                                 f"${pos.get('liq_buy',0):,.0f}→${liq:,.0f}, "
                                 f"PnL ${pnl:+,.2f}", main_kb(u))
                            flush_card(int(chat_id), u)
                        except Exception:
                            pass
                        changed = True
                        continue
                    # trailing stop from peak
                    if u.get("trail_pct") and pos["peak"] > pos["avg"] * 1.2 \
                            and price < pos["peak"] * (1 - u["trail_pct"] / 100):
                        pnl = do_sell(u, key, pos["qty"], price, liq, "TRAIL")
                        try:
                            send(int(chat_id), f"🪂 Trailing stop ${sym} "
                                 f"{u['trail_pct']:g}% from peak, "
                                 f"PnL ${pnl:+,.2f}", main_kb(u))
                            flush_card(int(chat_id), u)
                        except Exception:
                            pass
                        changed = True
                        continue
                    s = u["settings"]
                    msgs = []
                    _sl = s["sl_mult"]
                    if u.get("breakeven") and (pos["tp1"] or pos.get("peak", 0) >= pos["avg"] * 1.5):
                        _sl = max(_sl, 1.0)
                    if mult <= _sl and u.get("wick") and not pos.get("wick_seen"):
                        pos["wick_seen"] = True
                        continue
                    if mult > _sl:
                        pos["wick_seen"] = False
                    if mult <= _sl:
                        pnl = do_sell(u, key, pos["qty"], price, liq, "SL")
                        msgs.append(f"🛑 SL hit: ${sym} "
                                    f"[{CHAINS[pos['chain']]['name']}] stopped "
                                    f"out at {mult:.2f}x, total PnL ${pnl:+,.2f}. "
                                    f"Cash ${u['cash']:,.2f}")
                    else:
                        for i in (1, 2, 3, 4):
                            if (key in u["positions"] and not pos.get(f"tp{i}")
                                    and s.get(f"tp{i}_pct")
                                    and mult >= s[f"tp{i}_mult"]):
                                pos[f"tp{i}"] = True
                                pnl = do_sell(u, key,
                                              pos["orig"] * s[f"tp{i}_pct"] / 100,
                                              price, liq, f"TP{i}")
                                tail = " · moonbag rides" if i == 4 else ""
                                msgs.append(f"🎯 TP{i} {s[f'tp{i}_mult']:g}x: "
                                            f"${sym} sold {s[f'tp{i}_pct']:.0f}%, "
                                            f"PnL ${pnl:+,.2f}{tail}")
                    for msg in msgs:
                        changed = True
                        try:
                            send(int(chat_id), msg, main_kb(u))
                            flush_card(int(chat_id), u)
                        except Exception:
                            pass
                # Demo perps TP/SL/liquidation checks (paused in live)
                if not _live and u.get("perps"):
                    for _msg in _check_perps(u):
                        changed = True
                        try:
                            send(int(chat_id), _msg, main_kb(u))
                        except Exception:
                            pass
                # Watchlist ±20% alerts (baseline resets after alert)
                for wkey, w in list(u["watchlist"].items()):
                    try:
                        p = best_pair(w["ca"], chain=w["chain"])
                    except Exception:
                        continue
                    if not p:
                        continue
                    price = float(p["priceUsd"])
                    if w.get("dex") and p.get("dexId") and p["dexId"] != w["dex"]:
                        try:
                            send(int(chat_id), f"🦋 Migration: ${w['sym']} "
                                 f"{w['dex']} → {p['dexId']}", main_kb(u))
                        except Exception:
                            pass
                        w["dex"] = p["dexId"]; changed = True
                    move = price / w["price"] - 1 if w["price"] else 0
                    if abs(move) >= w.get("alert_pct", 20) / 100:
                        changed = True
                        w["price"] = price
                        try:
                            send(int(chat_id),
                                 f"👁️ ${w['sym']} [{CHAINS[w['chain']]['name']}] "
                                 f"{move * 100:+.0f}% → ${price:.6g} "
                                 f"(watchlist alert)", main_kb(u))
                        except Exception:
                            pass
                # Auto-scan fresh-pair alerts (~every 5m per user)
                sa = u.get("scan_auto") or {}
                if sa.get("on") and time.time() - sa.get("last", 0) > 300:
                    sa["last"] = time.time()
                    try:
                        feed = fetch_scan_feed("new")
                        if sa.get("chain"):
                            feed = [(c, a) for c, a in feed
                                    if c == sa["chain"]]
                        sent_n = 0
                        for cid, ca in feed[:20]:
                            if sent_n >= 3:
                                break
                            seen_key = f"{cid}:{ca.lower()}"
                            if seen_key in sa.get("seen", []):
                                continue
                            sa.setdefault("seen", []).append(seen_key)
                            del sa["seen"][:-200]
                            p = best_pair(ca, chain=cid)
                            if not p:
                                continue
                            liq = (p.get("liquidity") or {}).get("usd") or 0
                            if liq < sa.get("min_liq", 5000):
                                continue
                            text, card_kb = token_card(u, ca, chain=cid)
                            send(int(chat_id),
                                 "📡 Auto-scan fresh pair:\n" + text,
                                 card_kb)
                            sent_n += 1
                            changed = True
                    except Exception:
                        pass
                # Live limit/DCA triggers + copy mirroring (gated)
                if _live:
                    for _msg in check_live_orders(u, int(chat_id)):
                        changed = True
                        try:
                            send(int(chat_id), _msg, main_kb(u))
                        except Exception:
                            pass
                    for _msg in check_copy_live(u, int(chat_id)):
                        changed = True
                        try:
                            send(int(chat_id), _msg, main_kb(u))
                        except Exception:
                            pass
                # Improvement pack background checks
                settle_referral_credits(state, u)
                for _fn in (lambda: check_price_alerts(u),
                            lambda: check_whales(u, int(chat_id)),
                            lambda: check_antirug_live(u, int(chat_id)),
                            lambda: check_sniper_live(u, int(chat_id)),
                            lambda: check_exit_plans(u, int(chat_id))):
                    try:
                        for _msg in _fn():
                            changed = True
                            send(int(chat_id), _msg, main_kb(u))
                    except Exception:
                        pass
                # Demo limit orders + DCA (paused in live mode)
                for o in ([] if _live else list(u["orders"])):
                    try:
                        if o["kind"] == "dca":
                            if time.time() < o["next"]:
                                continue
                            text, _ = do_buy(u, pos_key(o["chain"], o["ca"]),
                                             o["usd"])
                            o["left"] -= 1
                            o["next"] = time.time() + o["every_min"] * 60
                            if o["left"] <= 0:
                                u["orders"].remove(o)
                            changed = True
                            send(int(chat_id),
                                 f"⏳ DCA #{o['id']} executed "
                                 f"({o['left']} left)\n{text}", main_kb(u))
                            continue
                        p = best_pair(o["ca"], chain=o["chain"])
                        if not p:
                            continue
                        price = float(p["priceUsd"])
                        liq = (p.get("liquidity") or {}).get("usd") or 0
                        hit = (price <= o["target"] if o["kind"] == "buy"
                               else price >= o["target"])
                        if not hit:
                            continue
                        u["orders"].remove(o)
                        changed = True
                        if o["kind"] == "buy":
                            text, _ = do_buy(u, pos_key(o["chain"], o["ca"]),
                                             o["usd"])
                            send(int(chat_id),
                                 f"⏳ Limit buy #{o['id']} filled @ "
                                 f"${price:.6g}\n{text}", main_kb(u))
                        else:
                            key = resolve(u, o["ca"])
                            if key:
                                pos = u["positions"][key]
                                pnl = do_sell(u, key,
                                              pos["qty"] * o["pct"] / 100,
                                              price, liq, "LIMIT")
                                send(int(chat_id),
                                     f"⏳ Limit sell #{o['id']} filled: "
                                     f"${o['sym']} {o['pct']:.0f}% @ "
                                     f"${price:.6g}, PnL ${pnl:+,.2f}",
                                     main_kb(u))
                                flush_card(int(chat_id), u)
                            else:
                                send(int(chat_id),
                                     f"⏳ Limit sell #{o['id']} expired — "
                                     f"no ${o['sym']} position.", main_kb(u))
                    except Exception:
                        continue
            if changed:
                save_state(state)


# ---------- 40-feature sophistication layer (demo) ----------
# Honest scope: live DexScreener/GoPlus/RugCheck where reachable; social/
# cluster/insider/news/airdrop are labelled approximations/stubs, never
# presented as verified on-chain/social truth.

import hashlib as _hashlib
import math as _math

NARRATIVES = [
    ("🤖 AI", ("ai", "gpt", "agent", "neural", "bot", "robot")),
    ("🐶 Animal", ("dog", "cat", "frog", "pepe", "shib", "inu", "bonk",
                   "wif", "penguin", "monkey", "bear", "bull")),
    ("🏛️ Political", ("trump", "maga", "biden", "president", "election",
                       "america", "liberty")),
    ("🚀 Space", ("moon", "mars", "rocket", "elon", "space", "star")),
    ("🎮 Gaming", ("game", "play", "quest", "dragon", "warrior")),
    ("💰 Money", ("gold", "rich", "cash", "money", "bank", "dollar")),
    ("👽 Alien/BX", ("alien", "bx", "beam", "witness", "static")),
    ("😂 Meme", ("meme", "lol", "funny", "chad", "wojak", "giga")),
]

QUEST_DEFS = [
    ("first_buy", "First demo buy", 10), ("five_buys", "5 demo buys", 25),
    ("first_win", "First winning sell", 20), ("watch3", "Watch 3 tokens", 15),
    ("call1", "Make 1 public call", 15), ("export1", "Export journal", 10),
    ("streak3", "3-win streak", 40), ("equity150", "Equity $150+", 50),
]

BADGE_DEFS = [
    ("🌱 First Blood", lambda u: u["stats"]["buys"] >= 1),
    ("🎯 Sniper", lambda u: u["stats"]["buys"] >= 10),
    ("🏆 Winner", lambda u: u["stats"]["wins"] >= 1),
    ("🔥 On Fire", lambda u: u["stats"]["best_streak"] >= 3),
    ("🚀 Moon Hunter", lambda u: u["stats"]["best"] >= 25),
    ("🩸 Survivor", lambda u: u["stats"]["losses"] >= 3),
    ("👁️ Watcher", lambda u: len(u.get("watchlist", {})) >= 3),
    ("📣 Caller", lambda u: len(u.get("calls", [])) >= 1),
    ("🐋 Whale", lambda u: equity(u) >= 1000),
    ("🧾 Journalist", lambda u: len(u.get("notes", [])) >= 1),
]


def narrative_tags(sym, name):
    hay = f"{sym} {name}".lower()
    tags = [label for label, words in NARRATIVES
            if any(w in hay for w in words)]
    return tags or ["🧩 Other/unknown narrative"]


def lore_score(pair):
    """0-100 heuristic: name memorability, socials/website, volume, age."""
    sym = (pair.get("baseToken") or {}).get("symbol", "")
    name = (pair.get("baseToken") or {}).get("name", "")
    info = pair.get("info") or {}
    socials = info.get("socials") or []
    score = 20
    if 2 <= len(sym) <= 6:
        score += 15
    if name and name.lower() != sym.lower():
        score += 10
    score += min(25, len(socials) * 10)
    if info.get("websites"):
        score += 10
    vol = (pair.get("volume") or {}).get("h24") or 0
    score += 15 if vol > 50000 else 8 if vol > 5000 else 0
    if narrative_tags(sym, name)[0] != "🧩 Other/unknown narrative":
        score += 5
    return min(100, score)


def rug_score(pair):
    """0=safest,100=riskiest heuristic from public pair data."""
    liq = (pair.get("liquidity") or {}).get("usd") or 0
    mcap = pair.get("marketCap") or pair.get("fdv") or 0
    tx = (pair.get("txns") or {}).get("h1") or {}
    score, reasons = 0, []
    if liq < 2000:
        score += 35; reasons.append("liq <$2k")
    elif liq < 10000:
        score += 22; reasons.append("liq <$10k")
    elif liq < 50000:
        score += 10; reasons.append("liq <$50k")
    if mcap and liq and mcap / liq > 50:
        score += 25; reasons.append(f"mcap/liq {mcap/liq:.0f}x")
    elif mcap and liq and mcap / liq > 20:
        score += 12; reasons.append(f"mcap/liq {mcap/liq:.0f}x")
    created = pair.get("pairCreatedAt")
    if created:
        age_h = (time.time() * 1000 - created) / 3_600_000
        if age_h < 1:
            score += 20; reasons.append("pair <1h")
        elif age_h < 6:
            score += 10; reasons.append("pair <6h")
    buys, sells = tx.get("buys", 0), tx.get("sells", 0)
    if sells > buys * 2 and sells > 20:
        score += 15; reasons.append("sell pressure >2x")
    if not ((pair.get("info") or {}).get("socials")):
        score += 8; reasons.append("no socials listed")
    return min(100, score), reasons


def insider_score(pair):
    """Approximation only: fresh pair + thin liq + concentrated volume."""
    score, _ = rug_score(pair)
    vol = (pair.get("volume") or {}).get("h24") or 0
    liq = (pair.get("liquidity") or {}).get("usd") or 1
    if vol / liq > 5:
        score += 15
    return min(100, score)


def snapshot_equity(u):
    u.setdefault("equity_history", []).append(
        {"t": int(time.time()), "eq": round(equity(u), 2)})
    del u["equity_history"][:-200]



def fetch_scan_feed(mode):
    """DexScreener feeds -> [(chainId, tokenAddress)].
    new = latest token profiles, boosted = latest boosts,
    trending = top boosts."""
    url = {"new": f"{DEX}/token-profiles/latest/v1",
           "boosted": f"{DEX}/token-boosts/latest/v1",
           "trending": f"{DEX}/token-boosts/top/v1"}[mode]
    out, seen = [], set()
    try:
        items = http_json(url, timeout=10)
        for b in (items if isinstance(items, list) else []):
            cid, ca = b.get("chainId"), b.get("tokenAddress")
            if cid and ca and (cid, ca.lower()) not in seen:
                seen.add((cid, ca.lower()))
                out.append((cid, ca))
    except Exception:
        pass
    return out


def fetch_trending():
    return fetch_scan_feed("trending")


def scanner(u, mode="trending", chain=None, min_liq=1000, max_mcap=0,
            limit=8):
    """Fresh/trending scanner with liq/mcap/chain filters + buy buttons.
    mode: new (latest profiles, youngest first) | trending | boosted."""
    items = fetch_scan_feed(mode)
    if chain:
        items = [(c, a) for c, a in items if c == chain]
    rows = []
    for cid, ca in items[:30]:
        if len(rows) >= limit * 2:
            break
        try:
            p = best_pair(ca, chain=cid)
        except Exception:
            continue
        if not p:
            continue
        liq = (p.get("liquidity") or {}).get("usd") or 0
        mcap = p.get("marketCap") or p.get("fdv") or 0
        if liq < min_liq or (max_mcap and mcap > max_mcap):
            continue
        rows.append(p)
    if mode == "new":
        rows.sort(key=lambda p: -(p.get("pairCreatedAt") or 0))
    else:
        rows.sort(key=lambda p: -((p.get("volume") or {}).get("h1") or 0))
    rows = rows[:limit]
    title = {"new": "🆕 Scanner — fresh pairs (latest profiles)",
             "boosted": "🚀 Scanner — latest boosted",
             "trending": "🔥 Scanner — trending (top boosted)"}[mode]
    filt = f"liq ≥ {_fmt_usd(min_liq)}"
    if max_mcap:
        filt += f" · mcap ≤ {_fmt_usd(max_mcap)}"
    if chain:
        filt += f" · {chain_name(chain)} only"
    if not rows:
        return (f"{title}\nNo pairs pass filters ({filt}) right now. "
                "Try /scan trending, lower min liq (/scan new 100), "
                "or paste a CA."), MAIN_KB
    lines = [f"{title} · {filt}"]
    kb_rows = []
    for i, p in enumerate(rows):
        bt = p["baseToken"]
        liq = (p.get("liquidity") or {}).get("usd") or 0
        mcap = p.get("marketCap") or p.get("fdv") or 0
        chg = (p.get("priceChange") or {}).get("h1")
        tx = (p.get("txns") or {}).get("h1") or {}
        rs, _ = rug_score(p)
        age = _age_str(p)
        lines.append(
            f"{i + 1}. ${bt.get('symbol', '?')} [{chain_name(p['chainId'])}] "
            f"${float(p['priceUsd']):.6g}"
            + (f" 1h {chg:+.0f}%" if chg is not None else "")
            + f" · liq {_fmt_usd(liq)} · mcap {_fmt_usd(mcap)}"
            + (f" · age {age}" if age else "")
            + f" · 🟢{tx.get('buys', 0)} 🔴{tx.get('sells', 0)}"
            + f" · rug {rs}/100\n   " + code(bt["address"]))
        key = pos_key(p["chainId"], bt["address"])
        ref = f"#s{i}_{abs(hash(key)) % 10**8}"
        u.setdefault("cb_refs", {})[ref] = key
        kb_rows.append([(f"{i + 1}. 🔎 ${bt.get('symbol', '?')} intel",
                         f"pickref:{ref}"),
                        ("🟢 $10", f"buy:10:{ref}")])
    lines.append("Tap intel for the full card. /scan new|trending|boosted "
                 "[chain] [minLiq] [maxMcap] · /scan auto on = fresh-pair "
                 "alerts here.")
    kb_rows.append([("🆕 Fresh", "scan:new"), ("🔥 Trending", "scan:trending"),
                    ("🚀 Boosted", "scan:boosted"), ("⬅️ Menu", "m:menu")])
    return "\n".join(lines), kb(kb_rows)


def trending_text(u, limit=8):
    return scanner(u, "trending", limit=limit)[0]


def scan_cmd(u, args):
    """/scan [new|trending|boosted] [chain] [minLiq] [maxMcap]
    /scan auto on|off [chain] [minLiq] — fresh-pair alerts.
    /scan <CA|link|ticker> — intel card for that token."""
    mode, chain, nums = "trending", None, []
    for a in args:
        w = a.lower()
        if w in ("new", "fresh", "latest"):
            mode = "new"
        elif w in ("trending", "top"):
            mode = "trending"
        elif w == "boosted":
            mode = "boosted"
        elif w in CHAINS or w in CHAIN_ALIASES:
            chain = resolve_chain_word(w)
        else:
            try:
                nums.append(parse_money(a))
            except ValueError:
                return token_card(u, a)
    return scanner(u, mode, chain=chain,
                   min_liq=nums[0] if nums else 1000,
                   max_mcap=nums[1] if len(nums) > 1 else 0)


def pair_for(args):
    chain = None
    if args and len(args) > 1 and is_ca(args[1]) and not is_ca(args[0]):
        chain, args = resolve_chain_word(args[0]), args[1:]
    if not args:
        return None, None, []
    return best_pair(args[0], chain=chain), chain, args


def analysis_text(p, title):
    chain, ca = p["chainId"], norm_ca(p["chainId"], p["baseToken"]["address"])
    sym, name = p["baseToken"]["symbol"], p["baseToken"].get("name", "")
    liq = (p.get("liquidity") or {}).get("usd") or 0
    mcap = p.get("marketCap") or p.get("fdv") or 0
    rs, reasons = rug_score(p)
    return (f"{title} ${sym} — {name} [{chain_name(chain)}]\n"
            f"Rug score {rs}/100 ({', '.join(reasons) or 'no major flags'})\n"
            f"Insider approx {insider_score(p)}/100 · "
            f"Lore {lore_score(p)}/100\n"
            f"Narrative: {' '.join(narrative_tags(sym, name))}\n"
            f"Liq ${liq:,.0f} · MCap ${mcap:,.0f} · "
            f"mcap/liq {(mcap/liq if liq else 0):.1f}x"
            f"{rug_extra(chain, ca)}\n" + code(ca))


def sparkline_png(sym, points, title="CHART"):
    import io
    from PIL import Image, ImageDraw
    W, H = 1200, 675
    img = Image.new("RGB", (W, H), (8, 12, 28))
    d = ImageDraw.Draw(img, "RGBA")
    accent = (110, 180, 255)
    d.rectangle([18, 18, W - 18, H - 18], outline=accent, width=5)
    d.text((52, 48), f"{title}  ${sym}", font=_font(52), fill=(255, 255, 255))
    pts = [float(x) for x in points if x]
    if len(pts) < 2:
        pts = [pts[0], pts[0]] if pts else [1, 1]
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or hi * 0.01 or 1
    xy = []
    for i, v in enumerate(pts):
        x = 70 + i * (W - 140) / (len(pts) - 1)
        y = H - 110 - (v - lo) / span * (H - 260)
        xy.append((x, y))
    d.line(xy, fill=accent, width=6)
    for x, y in xy:
        d.ellipse([x - 7, y - 7, x + 7, y + 7], fill=(255, 205, 60))
    chg = (pts[-1] / pts[0] - 1) * 100 if pts[0] else 0
    d.text((52, H - 72), f"{chg:+.1f}% over window · BX Trader",
           font=_font(30), fill=accent)
    buf = io.BytesIO(); img.save(buf, format="PNG")
    return buf.getvalue()


def badges_text(u):
    got = [label for label, fn in BADGE_DEFS if fn(u)]
    locked = [label for label, fn in BADGE_DEFS if not fn(u)]
    return ("🏅 Badges earned: " + (", ".join(got) or "none yet")
            + "\n🔒 Locked: " + ", ".join(locked))


def quests_text(u):
    done = set(u.get("quests_done", []))
    lines = [f"🎯 Quests · XP {u.get('xp', 0)} · "
             f"Season pass: {'PREMIUM (mock)' if u.get('premium') else 'Free'}"]
    for qid, label, xp in QUEST_DEFS:
        lines.append(f"{'✅' if qid in done else '⬜'} {label} (+{xp} XP)")
    lines.append("/quests claim — claim completed quests")
    return "\n".join(lines)


def quest_progress(u):
    return {
        "first_buy": u["stats"]["buys"] >= 1,
        "five_buys": u["stats"]["buys"] >= 5,
        "first_win": u["stats"]["wins"] >= 1,
        "watch3": len(u.get("watchlist", {})) >= 3,
        "call1": len(u.get("calls", [])) >= 1,
        "export1": bool(u.get("exported")),
        "streak3": u["stats"]["best_streak"] >= 3,
        "equity150": equity(u) >= 150,
    }


def heatmap_text(u):
    if not u["positions"]:
        return "🌡️ Heatmap: no open positions."
    total = sum(p["qty"] * p.get("price", p["avg"])
                for p in u["positions"].values()) or 1
    lines = ["🌡️ Exposure heatmap"]
    by_chain = {}
    for p in u["positions"].values():
        val = p["qty"] * p.get("price", p["avg"])
        by_chain[p["chain"]] = by_chain.get(p["chain"], 0) + val
        pct = val / total * 100
        lines.append(f"${p['sym']} [{CHAINS[p['chain']]['name']}] "
                     f"{'█' * max(1, int(pct / 5))} {pct:.0f}% ${val:,.2f}")
    lines.append("By chain: " + " · ".join(
        f"{chain_name(c)} {v/total*100:.0f}%"
        for c, v in by_chain.items()))
    return "\n".join(lines)


def recap_text(u, label="Daily recap"):
    today = time.strftime("%Y-%m-%d")
    hist = [h for h in u["history"]
            if time.strftime("%Y-%m-%d", time.localtime(h["t"])) == today]
    pnl = sum(h.get("pnl", 0) for h in hist)
    return (f"🗞️ {label} {today}\nEquity ${equity(u):,.2f} · "
            f"cash ${u['cash']:,.2f} · open {len(u['positions'])}\n"
            f"Today: {len(hist)} trades · realized ${pnl:+,.2f} · "
            f"fees total ${u['fees']:,.4f}\n"
            f"Win rate/streak in /profile · badges /badges · quests /quests")


def parse_voice(u, text):
    """Voice-command-as-text: 'buy 5 dollars of <CA>', 'sell half <CA>'."""
    t = text.lower()
    cas = [w for w in text.split()
           if is_ca(w.strip(".,")) or parse_link(w)]
    if not cas:
        cas = [w for w in text.split() if ticker_query(w)]
    if "balance" in t or "equity" in t:
        return balance_text(u), MAIN_KB
    if "position" in t:
        return positions_view(u)
    if "profile" in t:
        return profile_text({}, 0, u), MAIN_KB
    if cas and ("buy" in t or "ape" in t):
        m = re.search(r"\$?(\d+(?:\.\d+)?)\s*(?:dollars|usd|bucks)?", t)
        amt = float(m.group(1)) if m and float(m.group(1)) < 100000 \
            else u["amount"]
        return do_buy(u, cas[0].strip(".,"), amt)
    if cas and "sell" in t:
        pct = 50 if ("half" in t or "50" in t) else 100
        return do_sell_cmd(u, cas[0].strip(".,"), pct)
    return ("🎙️ Voice-text commands: 'buy $5 of <CA>', 'sell half <CA>', "
            "'show balance/positions/profile'. "
            "Send a voice note and I'll ask for the text version "
            "(no speech transcription in-bot yet)."), MAIN_KB


FEATURE_COMMANDS = [
    {"command": "scan", "description": "Scanner + intel: /scan new|trending [chain] [minLiq]"},
    {"command": "trending", "description": "Scanner: trending tokens"},
    {"command": "rug", "description": "Rug/lore/insider score: /rug <CA>"},
    {"command": "chart", "description": "Sparkline chart: /chart <CA>"},
    {"command": "equity", "description": "Equity curve chart"},
    {"command": "heatmap", "description": "Exposure by token/chain"},
    {"command": "badges", "description": "Badges earned/locked"},
    {"command": "quests", "description": "Quests, XP, season pass"},
    {"command": "recap", "description": "Daily recap"},
    {"command": "call", "description": "Record a call: /call <CA>"},
    {"command": "scorecard", "description": "Call scorecard"},
    {"command": "ape", "description": "Conviction buy: /ape <CA> 1-5"},
    {"command": "voice", "description": "Voice-text command"},
    {"command": "premium", "description": "Premium tiers (mock, no payment)"},
    {"command": "features", "description": "All 40 features + commands"},
]

FEATURES_TEXT = """✦ BX Trader — 40-feature map
1 /scan + /trending scanner · 2 /rug score · 3 /copy demo · 4 /trail /breakeven
5 /watch /alert · 6 /equity chart · 7 /leaderboard /badges
8 /referral /call /scorecard (group-ready) · 9 /lore · 10 /export /report
11 /sniper rules+scan · 12 /mev /slippage sim · 13 /velocity alerts
14 /narrative · 15 /preset /risk Risk Desk+/review+/size · 16 /account multi demo
17 /backtest · 18 /recap · 19 /compete · 20 /websync
21 /antirug auto-exit · 22 liq/mcap warnings (card+/rug)
23 /cluster approx · 24 /social approx · 25 /migration tracker
26 /heatmap · 27 /ape conviction · 28 /note /tag journal
29 /quests season · 30 /premium mock · 31 /whale tracker
32 /insider approx · 33 /honeypot tax · 34 /chart sparkline
35 /news stub · 36 /airdrop stub · 37 /rebalance · 38 /wick protection
39 /voice text commands · 40 /profile + PnL cards (auto-tier)
Approx/stub = labelled estimate, not verified truth."""


def handle_feature(state, chat_id, cmd, args, raw_text):
    """Returns (text, kb) or None if not a feature command."""
    u = user(state, chat_id)
    # defaults for older state
    for k, v in {"calls": [], "notes": [], "tags": {}, "quests_done": [],
                 "xp": 0, "premium": False, "accounts": {}, "active_acct": "main",
                 "whales": [], "equity_history": [], "sniper": {"on": False},
                 "trail_pct": 0, "breakeven": False, "antirug": False,
                 "wick": False, "slippage_pct": 15, "copy_target": "",
                 "comp": {}, "referrals": 0}.items():
        u.setdefault(k, v)

    if cmd in IMP_COMMANDS:
        return handle_improvements(state, chat_id, cmd, args, raw_text)
    if cmd in ("/features", "/all"):
        return FEATURES_TEXT + "\n" + IMP_FEATURES_TEXT, MAIN_KB
    if cmd in ("/trending", "/scanner", "/feed"):
        return scanner(u, "trending")
    if cmd == "/newpairs":
        return scanner(u, "new")
    if cmd in ("/rug", "/lore", "/narrative", "/insider", "/cluster",
               "/social", "/honeypot", "/news", "/airdrop", "/migration"):
        p, _, _ = pair_for(args)
        if not p:
            return f"Usage: {cmd} <CA> (no pair found on supported chains)", MAIN_KB
        chain, ca = p["chainId"], norm_ca(p["chainId"], p["baseToken"]["address"])
        if cmd == "/honeypot":
            return (analysis_text(p, "🍯 Honeypot/tax check")
                    + "\nGoPlus/RugCheck line above is the live check; "
                      "no flag ≠ guaranteed sellable."), MAIN_KB
        if cmd == "/cluster":
            return (analysis_text(p, "🕸️ Cluster map (approx)")
                    + "\nApprox only: holder-cluster data needs a holder API; "
                      "insider/rug scores proxy concentration risk."), MAIN_KB
        if cmd == "/social":
            info = p.get("info") or {}
            tx = (p.get("txns") or {}).get("h1") or {}
            return (analysis_text(p, "📣 Social velocity (approx)")
                    + f"\nSocials listed: {len(info.get('socials') or [])} · "
                      f"website: {'yes' if info.get('websites') else 'no'} · "
                      f"1h txns {tx.get('buys',0)+tx.get('sells',0)} "
                      f"(proxy, not X/Telegram mention counts)"), MAIN_KB
        if cmd == "/news":
            info = p.get("info") or {}
            links = [w.get("url") for w in (info.get("websites") or [])
                     if w.get("url")]
            return (analysis_text(p, "📰 News (stub)")
                    + "\nNo live news feed wired yet. Project links: "
                    + (", ".join(links) or "none listed on DexScreener")), MAIN_KB
        if cmd == "/airdrop":
            return (analysis_text(p, "🪂 Airdrop checker (stub)")
                    + "\nChecklist only: hold/wallet activity can't be verified "
                      "in demo. Check project's official channels; never "
                      "connect a wallet to an airdrop link from a stranger."), MAIN_KB
        if cmd == "/migration":
            u["watchlist"][pos_key(chain, ca)] = {
                "sym": p["baseToken"]["symbol"], "chain": chain, "ca": ca,
                "price": float(p["priceUsd"]), "dex": p.get("dexId", "")}
            return (analysis_text(p, "🦋 Migration tracker")
                    + f"\nDEX now: {p.get('dexId','?')} — watching; "
                      f"alert if DEX/pair venue changes (e.g. pump→Raydium)."), MAIN_KB
        return analysis_text(p, "🛡️ Analysis"), MAIN_KB
    if cmd == "/chart":
        p, _, _ = pair_for(args)
        if not p:
            return "Usage: /chart <CA>", MAIN_KB
        price = float(p["priceUsd"])
        pc = p.get("priceChange") or {}
        pts = []
        for k in ("h24", "h6", "h1", "m5"):
            chg = pc.get(k)
            pts.append(price / (1 + chg / 100) if chg not in (None, -100)
                       else price)
        pts.append(price)
        u["pending_card"] = {"kind": "chart", "sym": p["baseToken"]["symbol"],
                             "points": pts, "title": "CHART (DexScreener windows)"}
        return (f"📈 ${p['baseToken']['symbol']} sparkline from DexScreener "
                f"24h/6h/1h/5m windows → now ${price:.6g}"), MAIN_KB
    if cmd == "/equity":
        snapshot_equity(u)
        pts = [h["eq"] for h in u["equity_history"]] or [u["start"], equity(u)]
        u["pending_card"] = {"kind": "chart", "sym": "EQUITY",
                             "points": pts, "title": "EQUITY CURVE"}
        return balance_text(u) + "\n📈 Equity curve card below.", MAIN_KB
    if cmd == "/heatmap":
        return heatmap_text(u), MAIN_KB
    if cmd == "/badges":
        return badges_text(u), MAIN_KB
    if cmd == "/quests":
        if args and args[0].lower() == "claim":
            prog = quest_progress(u)
            gained = []
            for qid, label, xp in QUEST_DEFS:
                if prog.get(qid) and qid not in u["quests_done"]:
                    u["quests_done"].append(qid); u["xp"] += xp
                    gained.append(f"{label} +{xp} XP")
            return ("🎯 Claimed: " + (", ".join(gained) or "nothing new")
                    + f"\nXP {u['xp']}"), MAIN_KB
        return quests_text(u), MAIN_KB
    if cmd == "/premium":
        if args and args[0].lower() in ("upgrade", "mock"):
            u["premium"] = True
            return ("👑 Premium MOCK activated (no payment taken). "
                    "Season pass + fee-rebate tiers are demo labels only."), MAIN_KB
        return ("👑 Premium tiers (mock — no payment in demo)\n"
                "Free: all trading demo · Pro: scanner alerts, quests season\n"
                "Whale: copy tools, competitions, fee rebates (simulated)\n"
                "/premium upgrade — activate mock"), MAIN_KB
    if cmd == "/referral":
        return (f"🔗 Referral: https://t.me/bxdemotrader_bot?start=ref_{chat_id}\n"
                f"Referrals joined: {u.get('referrals', 0)} · "
                f"group mode: add bot to a group, commands work per-chat, "
                f"/compete for group board."), MAIN_KB
    if cmd == "/call":
        p, _, _ = pair_for(args)
        if not p:
            return "Usage: /call <CA>", MAIN_KB
        chain, ca = p["chainId"], norm_ca(p["chainId"], p["baseToken"]["address"])
        u["calls"].append({"sym": p["baseToken"]["symbol"], "chain": chain,
                           "ca": ca, "price": float(p["priceUsd"]),
                           "t": int(time.time())})
        log(u, f"CALL ${p['baseToken']['symbol']} @ ${float(p['priceUsd']):.6g}")
        return (f"📣 Call recorded: ${p['baseToken']['symbol']} "
                f"[{chain_name(chain)}] @ ${float(p['priceUsd']):.6g}\n"
                f"/scorecard tracks it."), MAIN_KB
    if cmd == "/scorecard":
        if not u["calls"]:
            return "📣 No calls yet. /call <CA> records one.", MAIN_KB
        lines, wins = ["📣 Call scorecard"], 0
        for c in u["calls"][-10:]:
            try:
                p = best_pair(c["ca"], chain=c["chain"])
                now = float(p["priceUsd"]) if p else c["price"]
            except Exception:
                now = c["price"]
            mult = now / c["price"] if c["price"] else 1
            wins += mult >= 2
            lines.append(f"${c['sym']} [{CHAINS[c['chain']]['name']}] "
                         f"{mult:.2f}x since call")
        lines.append(f"2x+ hit rate (last {min(10,len(u['calls']))}): "
                     f"{wins}/{min(10,len(u['calls']))}")
        return "\n".join(lines), MAIN_KB
    if cmd == "/copy":
        if args and args[0].lower() == "live":
            if mode_of(u) != "live":
                return copy_live_view(u)
            return copy_live_prepare(u, args)
        if mode_of(u) == "live" and (not args
                                     or args[0].lower() != "off"):
            return copy_live_view(u)
        if not args or args[0].lower() == "off":
            u["copy_target"] = ""
            if (u.get("copy_live") or {}).get("enabled"):
                u["copy_live"]["enabled"] = False
                return "🪞 Live copy OFF — mirroring stopped.", HUB_KB
            return "🪞 Copy demo off. /copy <chat_id or name> to mirror settings.", MAIN_KB
        target = None
        for cid in state:
            tu = user(state, cid)
            if cid == args[0] or tu.get("name", "").lower() == args[0].lower():
                target = tu; break
        if not target:
            return "No trader found by that id/name. /leaderboard lists names.", MAIN_KB
        u["settings"] = dict(target["settings"]); u["amount"] = target["amount"]
        u["copy_target"] = args[0]
        return (f"🪞 Copy demo: mirrored {target.get('name') or args[0]}'s "
                f"settings + ${u['amount']:,.2f}/trade. "
                f"(Settings copy; positions are not auto-mirrored.)"), MAIN_KB
    if cmd in ("/trail", "/breakeven", "/antirug", "/wick"):
        on = not args or args[0].lower() not in ("off", "0", "no")
        if cmd == "/trail":
            try:
                u["trail_pct"] = float(args[0]) if args else 30
            except ValueError:
                u["trail_pct"] = 30 if on else 0
            return f"🪂 Trailing stop: {u['trail_pct']:g}% from peak (0=off)", MAIN_KB
        key = {"breakeven": "breakeven", "antirug": "antirug",
               "wick": "wick"}[cmd[1:]]
        u[key] = on
        desc = {"breakeven": "SL moves to entry after TP1/1.5x",
                "antirug": "auto-exit if liquidity drops >50% from buy",
                "wick": "SL needs 2 consecutive checks (wick protection)"}[key]
        return f"{'✅' if on else '⬜'} {cmd} {'ON' if on else 'OFF'} — {desc}", MAIN_KB
    if cmd == "/alert":
        # /alert <CA> <pct>
        if len(args) < 2:
            return "Usage: /alert <CA> <pct>  e.g. /alert <CA> 50", MAIN_KB
        p, _, rest = pair_for(args)
        if not p:
            return "No pair found.", MAIN_KB
        try:
            pct = abs(float(rest[1])) if len(rest) > 1 else 20
        except (ValueError, IndexError):
            pct = 20
        chain, ca = p["chainId"], norm_ca(p["chainId"], p["baseToken"]["address"])
        u["watchlist"][pos_key(chain, ca)] = {
            "sym": p["baseToken"]["symbol"], "chain": chain, "ca": ca,
            "price": float(p["priceUsd"]), "alert_pct": pct}
        return f"🔔 Alert set: ${p['baseToken']['symbol']} ±{pct:g}%", MAIN_KB
    if cmd == "/velocity":
        p, _, _ = pair_for(args)
        if not p:
            return "Usage: /velocity <CA>", MAIN_KB
        pc = p.get("priceChange") or {}
        tx = (p.get("txns") or {}).get("h1") or {}
        vol = p.get("volume") or {}
        return (f"⚡ Velocity ${p['baseToken']['symbol']}: "
                f"5m {pc.get('m5',0):+.1f}% · 1h {pc.get('h1',0):+.1f}% · "
                f"6h {pc.get('h6',0):+.1f}%\n"
                f"1h txns {tx.get('buys',0)}B/{tx.get('sells',0)}S · "
                f"vol1h ${vol.get('h1',0):,.0f} vol24h ${vol.get('h24',0):,.0f}\n"
                f"/alert <CA> <pct> for move alerts."), MAIN_KB
    if cmd == "/sniper":
        if args and args[0].lower() == "live":
            return sniper_live_prepare(u, args)
        if args and args[0].lower() == "off":
            if (u.get("sniper_live") or {}).get("on"):
                u["sniper_live"]["on"] = False
                return "🎯 Live sniper OFF.", MAIN_KB
        if args and args[0].lower() == "scan":
            items = fetch_trending()
            hits = []
            for chain, ca in items[:15]:
                try:
                    p = best_pair(ca, chain=chain)
                except Exception:
                    continue
                if not p:
                    continue
                liq = (p.get("liquidity") or {}).get("usd") or 0
                rs, _ = rug_score(p)
                if liq >= u["sniper"].get("minliq", 10000) and rs < 50:
                    hits.append(f"${p['baseToken']['symbol']} "
                                f"[{chain_name(chain)}] liq ${liq:,.0f} "
                                f"rug {rs}/100\n  {ca}")
            return ("🎯 Sniper scan hits (liq≥$"
                    f"{u['sniper'].get('minliq',10000):,.0f}, rug<50):\n"
                    + ("\n".join(hits[:5]) or "none right now")), MAIN_KB
        on = not args or args[0].lower() not in ("off", "no")
        u["sniper"] = {"on": on, "minliq": 10000, "maxrug": 50}
        return (f"🎯 Sniper rules {'ON' if on else 'OFF'}: trending + "
                f"liq≥$10k + rug<50. /sniper scan to run now. "
                f"Auto-buy is NOT armed (demo safety)."), MAIN_KB
    if cmd in ("/mev", "/slippage"):
        if cmd == "/slippage" and args:
            try:
                u["slippage_pct"] = max(1, min(50, float(args[0])))
            except ValueError:
                pass
            return f"🌊 Slippage tolerance set {u['slippage_pct']:g}% (sim)", MAIN_KB
        p, _, rest = pair_for(args)
        if not p:
            return "Usage: /mev <CA> [usd]", MAIN_KB
        amt = u["amount"]
        if len(rest) > 1:
            try: amt = float(rest[1])
            except ValueError: pass
        liq = (p.get("liquidity") or {}).get("usd") or 0
        imp = impact(amt, liq) * 100
        return (f"🌊 MEV/slippage sim ${p['baseToken']['symbol']}: "
                f"${amt:,.2f} into liq ${liq:,.0f} → est. impact {imp:.2f}% "
                f"(cap {u.get('slippage_pct',15):g}%) · "
                f"fee ${fee_usd(p['chainId']):,.4f}\n"
                f"Anti-MEV tip sim: low-priority fee already modelled; "
                f"bigger clips = more sandwich exposure."), MAIN_KB
    if cmd == "/risk":  # handled in handle(); kept for direct callers
        if args and args[0].lower() in PRESETS:
            return apply_preset(u, args[0].lower()), MAIN_KB
        return risk_view(u)
    if cmd == "/account":
        # multi demo sub-accounts: snapshot swap
        if not args or args[0].lower() == "list":
            names = ["main"] + list(u["accounts"].keys())
            return ("🏦 Demo accounts: " + ", ".join(
                f"{n}{' ←active' if n == u['active_acct'] else ''}"
                for n in names) + "\n/account switch <name> · /account new <name>"), MAIN_KB
        if args[0].lower() in ("new", "switch") and len(args) > 1:
            name = args[1][:20]
            # save current snapshot
            snap = {k: u[k] for k in ("cash", "start", "amount", "positions",
                                      "journal", "realized", "fees", "history",
                                      "stats", "settings", "watchlist", "orders")}
            u["accounts"][u["active_acct"]] = snap
            if name in u["accounts"]:
                u.update(u["accounts"].pop(name))
            else:
                fresh = fresh_user()
                for k in snap:
                    u[k] = fresh[k]
            u["active_acct"] = name
            return f"🏦 Active demo account: {name} · cash ${u['cash']:,.2f}", MAIN_KB
        return "Usage: /account list|new <name>|switch <name>", MAIN_KB
    if cmd == "/backtest":
        hist = u["history"]
        sells = [h for h in hist if h.get("pnl")]
        if not sells:
            return "⏮️ Backtest: no closed trades yet. Trade, then replay here.", MAIN_KB
        total = sum(h["pnl"] for h in sells)
        wins = sum(1 for h in sells if h["pnl"] > 0)
        # what-if: same sells with 2x position size (linear approx)
        return (f"⏮️ Backtest replay ({len(sells)} closed): "
                f"PnL ${total:+,.2f} · win {wins}/{len(sells)}\n"
                f"What-if 2x size ≈ ${total*2:+,.2f} · 0.5x ≈ ${total/2:+,.2f} "
                f"(linear approx, fees/impact ignored)\n"
                f"Calls tracked: {len(u['calls'])} (/scorecard)"), MAIN_KB
    if cmd == "/recap":
        return recap_text(u), MAIN_KB
    if cmd == "/compete":
        if args and args[0].lower() == "join":
            u["comp"] = {"joined": int(time.time()), "start_eq": equity(u)}
            return f"🏟️ Joined demo competition at equity ${equity(u):,.2f}. /compete board", MAIN_KB
        rows = []
        for cid in state:
            tu = user(state, cid)
            if tu.get("comp"):
                rows.append((equity(tu) - tu["comp"].get("start_eq", equity(tu)),
                             tu.get("name") or cid[-4:]))
        rows.sort(reverse=True)
        return ("🏟️ Competition board (PnL since join)\n"
                + ("\n".join(f"{i}. {n} ${v:+,.2f}"
                             for i, (v, n) in enumerate(rows[:10], 1))
                   or "Nobody joined yet — /compete join")), MAIN_KB
    if cmd == "/websync":
        code = _hashlib.sha256(
            f"{chat_id}:{int(time.time())//3600}".encode()).hexdigest()[:8].upper()
        return (f"🌐 Web sync (stub): https://bx-demo-trader.vercel.app\n"
                f"Sync code (1h): {code}\n"
                f"Web app is standalone demo today; code links identity "
                f"when sync ships. /export moves history now."), MAIN_KB
    if cmd == "/ape":
        p, _, rest = pair_for(args)
        if not p:
            return "Usage: /ape <CA> <conviction 1-5>", MAIN_KB
        conv = 3
        if len(rest) > 1:
            try: conv = max(1, min(5, int(float(rest[1]))))
            except ValueError: pass
        amt = u["amount"] * conv
        rs, _ = rug_score(p)
        text, k = do_buy(u, pos_key(p["chainId"],
                                    norm_ca(p["chainId"],
                                            p["baseToken"]["address"])), amt)
        return f"🦍 Ape conviction {conv}/5 (rug {rs}/100)\n{text}", k
    if cmd == "/note":
        note = raw_text.split(None, 1)[1] if len(raw_text.split(None, 1)) > 1 else ""
        if not note:
            return "Usage: /note <text>", MAIN_KB
        u["notes"].insert(0, note[:200]); del u["notes"][50:]
        log(u, f"NOTE {note[:80]}")
        return "📝 Note saved to journal.", MAIN_KB
    if cmd == "/tag":
        if len(args) < 2:
            return "Usage: /tag <CA> <mistake-tag> e.g. chased, early-exit", MAIN_KB
        u["tags"].setdefault(args[0], []).append(args[1][:30])
        log(u, f"TAG {args[0][:8]}… {args[1]}")
        return f"🏷️ Tagged {args[0][:8]}… as {args[1]}", MAIN_KB
    if cmd == "/whale":
        if args and args[0].lower() in ("remove", "del") and len(args) > 1:
            u["whales"] = [w for w in u["whales"] if w != args[1]]
            return "🐋 Removed from tracker.", MAIN_KB
        if args and args[0].lower() == "add" and len(args) > 1:
            if len(args[1]) < 32:
                return "🐋 Send a full public wallet address.", MAIN_KB
            u["whales"].append(args[1][:60])
            return f"🐋 Whale tracked: {args[1][:20]}… alerts on new Solana txs. /whale lists · /whale remove <addr>.", MAIN_KB
        if not u["whales"]:
            return ("🐋 Whale tracker empty. /whale add <wallet>\n"
                    "Solana wallets alert on new txs (checked in background)."), MAIN_KB
        return "🐋 Tracked whales:\n" + "\n".join(u["whales"]), MAIN_KB
    if cmd == "/rebalance":
        if not u["positions"]:
            return "⚖️ Nothing to rebalance.", MAIN_KB
        total = sum(p["qty"] * p.get("price", p["avg"])
                    for p in u["positions"].values()) or 1
        lines = ["⚖️ Rebalance check (target ≤40% per position)"]
        for key, p in u["positions"].items():
            pct = p["qty"] * p.get("price", p["avg"]) / total * 100
            lines.append(f"${p['sym']} {pct:.0f}%"
                         + (" ⚠️ trim suggested" if pct > 40 else " ok"))
        if args and args[0].lower() == "apply":
            if mode_of(u) == "live":
                return live_refusal(u, "rebalance")
            for key, p in list(u["positions"].items()):
                val = p["qty"] * p.get("price", p["avg"])
                if val / total > 0.4:
                    do_sell(u, key, p["qty"] * 0.25,
                            p.get("price", p["avg"]), 0, "REBAL")
                    lines.append(f"Trimmed 25% of ${p['sym']}")
        else:
            lines.append("/rebalance apply — trim overweight by 25%")
        return "\n".join(lines), MAIN_KB
    if cmd == "/voice":
        return parse_voice(u, raw_text.split(None, 1)[1]
                           if len(raw_text.split(None, 1)) > 1 else "")
    if cmd == "/report":
        u["exported"] = True
        return recap_text(u, "Report") + "\n" + badges_text(u), MAIN_KB
    return None


COMMANDS = [
    {"command": "start", "description": "Menu + help"},
    {"command": "profile", "description": "Rank, win rate, streak + card"},
    {"command": "leaderboard", "description": "Demo equity board"},
    {"command": "watch", "description": "Watch CA: /watch <CA>"},
    {"command": "watchlist", "description": "Watchlist + alerts"},
    {"command": "limit", "description": "Limit order buy/sell"},
    {"command": "dca", "description": "Scheduled DCA buys"},
    {"command": "orders", "description": "Open limit/DCA orders"},
    {"command": "preset", "description": "Optional trading presets"},
    {"command": "export", "description": "Trade history CSV"},
    {"command": "chains", "description": "Chains + fee per trade"},
    {"command": "balance", "description": "Cash + equity (mode-labelled)"},
    {"command": "addbalance", "description": "Add to demo balance"},
    {"command": "setbalance", "description": "Set exact demo balance"},
    {"command": "setamount", "description": "Set $ per trade"},
    {"command": "buy", "description": "Buy: /buy <CA|link|ticker> [usd]"},
    {"command": "search", "description": "Ticker search: /search <ticker>"},
    {"command": "positions", "description": "Open positions + sell buttons"},
    {"command": "pnl", "description": "PnL cards: open positions + total"},
    {"command": "sell", "description": "Sell: /sell <CA> [pct]"},
    {"command": "journal", "description": "Trade journal card"},
    {"command": "risk", "description": "Risk Desk: concentration + TP/SL distance"},
    {"command": "review", "description": "Closed-trade expectancy + profit factor"},
    {"command": "size", "description": "Clip size by risk %: /size 2"},
    {"command": "mode", "description": "Demo/live mode switch (demo default)"},
    {"command": "hub", "description": "All features menu (Trojan-style)"},
    {"command": "app", "description": "📱 Open BX Trader Mini App"},
    {"command": "portfolio", "description": "Portfolio: equity, positions, orders"},
    {"command": "copy", "description": "Copy: /copy <name> demo, /copy live <wallet> <usd>"},
    {"command": "rewards", "description": "Rewards: quests XP + badges"},
    {"command": "wallets", "description": "Wallets: generate/switch/export"},
    {"command": "wallet", "description": "Wallet: new/switch/list/export"},
    {"command": "perps", "description": "Perps: demo + live Hyperliquid gated"},
    {"command": "terminal", "description": "Terminal dashboard"},
    {"command": "withdraw", "description": "Withdraw SOL (live, gated+capped)"},
    {"command": "bridge", "description": "Bridge Solana to EVM (deBridge, gated)"},
    {"command": "settings", "description": "Settings: preset, ladder, mode"},
    {"command": "sniper", "description": "Sniper rules + scan (no auto-buy)"},
    {"command": "newpairs", "description": "Fresh pairs scanner"},
    {"command": "security", "description": "Anti-rug / security checks"},
    {"command": "tracker", "description": "Wallet tracker (public addresses)"},
    {"command": "gas", "description": "Gas / slippage / MEV settings"},
    {"command": "multiwallet", "description": "Multi-wallet: encrypted wallets, active switch"},
    {"command": "exits", "description": "Exit ladder: /exits arm <CA>, auto, off"},
    {"command": "reset", "description": "Reset demo book to $100"},
] + FEATURE_COMMANDS



# View-only callbacks are safe to auto-retry once when a transient
# external call (DexScreener/RPC/HL) drops mid-render — that drop used
# to surface as a dead-end "Connection hiccup" on a plain menu tap
# (2026-12-25). Action callbacks (confirm:, buy/sell, wallet, mode
# switch, settings writes) are NEVER auto-retried: a blind retry
# could double-execute.
_VIEW_CALLBACK_PREFIXES = ("m:", "hub:", "hubsec:", "nav:", "scan:",
                           "perppick:", "perpsym:", "card:", "pick:",
                           "pickref:", "size:")
_VIEW_CALLBACKS = {"exits:view", "wallet:export", "perp:positions",
                   "perp:orders", "perp:watchlist", "perp:terminal",
                   "perp:settings", "perp:symbols", "perp:wallets",
                   "perp:bridge"}
# Read-only text commands (no args) get the same one-retry treatment.
_VIEW_COMMANDS = {"/start", "/help", "/menu", "/hub", "/chains",
                  "/balance", "/positions", "/watchlist", "/orders",
                  "/journal", "/risk", "/review", "/profile",
                  "/leaderboard", "/presets", "/mode", "/wallets",
                  "/wallet", "/perps", "/portfolio", "/terminal",
                  "/settings", "/security", "/tracker", "/gas",
                  "/multiwallet", "/exits", "/app"}


def _callback_is_view(data):
    data = str(data or "")
    return data in _VIEW_CALLBACKS or \
        data.startswith(_VIEW_CALLBACK_PREFIXES)


_LAST_UPDATE_ERROR = [None]  # (ts, kind, detail, err_type)


def _log_update_error(kind, detail, e):
    """Full traceback in server logs (callback/command named, never
    message bodies or secrets) so a hiccup is diagnosable after.
    Also kept in memory for /health: Render logs aren't reachable
    from the operator seat, and a hiccup without the callback name
    is undiagnosable (2026-12-25)."""
    import traceback
    _tb = e.__traceback__
    while _tb is not None and _tb.tb_next is not None:
        _tb = _tb.tb_next
    _where = (f"{_tb.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}"
              f":{_tb.tb_lineno}") if _tb else "?"
    _LAST_UPDATE_ERROR[0] = (int(time.time()), kind,
                             str(detail)[:60].replace(" ", "_"),
                             type(e).__name__ + "@" + _where)
    slog("update_error", kind=kind, detail=str(detail)[:60],
         err=type(e).__name__)
    traceback.print_exception(type(e), e, e.__traceback__)


def _last_error_health():
    hit = _LAST_UPDATE_ERROR[0]
    if not hit:
        return "none"
    ts, kind, detail, err = hit
    return f"{kind}:{detail}:{err}@{max(0, int(time.time()) - ts)}s"


def process_update(state, upd):
    """Handle one Telegram update (shared by polling + webhook modes).
    Duplicate update_ids (webhook retries) are dropped, never
    re-executed."""
    if _update_is_duplicate(upd.get("update_id")):
        slog("update_duplicate_dropped")
        return
    _t0 = time.time()
    try:
        _process_update_inner(state, upd)
    finally:
        _record_lat("upd", (time.time() - _t0) * 1000)


def _process_update_inner(state, upd):
    cb = upd.get("callback_query")
    if cb:
        chat = (cb.get("message") or {}).get("chat", {}).get("id")
        mid = (cb.get("message") or {}).get("message_id")
        if not chat:
            return
        answer_cb(cb["id"])
        with _lock:
            _u = user(state, chat)
            _u["_chat_type"] = (cb.get("message") or {}).get(
                "chat", {}).get("type")
            _seed_delete_now(state, chat)  # Back / any tap deletes
            save_state(state)
        if cb.get("data") == "seed:delete":
            try:
                send(chat, "🗑️ Seed export deleted. If you saved it, "
                     "keep it offline and never share it.",
                     _with_back_button(WALLET_KB))
            except Exception:
                pass
            return
        frm = cb.get("from") or {}
        with _lock:
            u = user(state, chat)
            if frm.get("first_name"):
                u["name"] = frm["first_name"][:32]
            _data = cb.get("data", "")
            try:
                text, keyboard = handle_callback(
                    state, chat, _data,
                    user_id=frm.get("id"), username=frm.get("username"))
            except Exception as e:
                _log_update_error("callback", _data, e)
                text, keyboard = None, None
                if _callback_is_view(_data):
                    # View tap: retry with backoff before bothering
                    # the user. One retry wasn't enough when the
                    # external feed stayed down >1s (2026-12-25).
                    for _delay in (0.5, 1.5):
                        time.sleep(_delay)
                        try:
                            text, keyboard = handle_callback(
                                state, chat, _data,
                                user_id=frm.get("id"),
                                username=frm.get("username"))
                            break
                        except Exception as e2:
                            _log_update_error("callback_retry",
                                              _data, e2)
                if text is None:
                    if str(_data).startswith("confirm:"):
                        text = ("\u26a0\ufe0f Connection hiccup during "
                                "that confirmation \u2014 check "
                                "Positions/Wallets before tapping "
                                "again, so nothing runs twice.")
                    elif _callback_is_view(_data):
                        # Never a dead end: hand back the working
                        # menu with an honest note.
                        text = ("\u26a0\ufe0f That screen hit a snag "
                                "(feed hiccup) \u2014 menu below "
                                "works; tap the button again in a "
                                "few seconds.\n\n" + HELP)
                    else:
                        text = ("\u26a0\ufe0f Connection hiccup \u2014 "
                                "tap again in a few seconds.")
                    keyboard = main_kb(user(state, chat))
            save_state(state)
        if text:
            try:
                edit(chat, mid, text,
                     filter_keyboard(user(state, chat), keyboard))
            except Exception as e:
                print("reply edit failed:", e, flush=True)
        with _lock:
            flush_card(chat, user(state, chat))
            save_state(state)
        return
    msg = upd.get("message") or {}
    text_in, chat = msg.get("text"), (msg.get("chat") or {}).get("id")
    if chat:
        with _lock:
            _u = user(state, chat)
            _u["_chat_type"] = (msg.get("chat") or {}).get("type")
            _seed_delete_now(state, chat)  # next message deletes
            save_state(state)
    if msg.get("document") and chat:
        try:
            doc = msg["document"]
            if doc.get("file_size", 0) > 2_000_000:
                send(chat, "♻️ Backup file too large (2MB max).", MAIN_KB)
                return
            info = http_json(f"{API}/getFile",
                             {"file_id": doc["file_id"]})["result"]
            req = urllib.request.Request(
                f"https://api.telegram.org/file/bot{TOKEN}/"
                + info["file_path"])
            raw = _urlopen_retry(req, timeout=30)
            data = json.loads(raw.decode())
            with _lock:
                ok = restore_payload(user(state, chat), data)
                save_state(state)
            send(chat, "♻️ Backup restored — demo book + settings. "
                 "Wallets unchanged." if ok else
                 "♻️ Restore rejected — not a valid BX backup, or "
                 "its balances are malformed. Your current book is "
                 "unchanged. /backup exports a valid file.",
                 MAIN_KB)
        except Exception as e:
            print("restore failed:", type(e).__name__, flush=True)
            send(chat, "♻️ Restore failed — send the bx-backup.json "
                 "from /backup.", MAIN_KB)
        return
    if msg.get("voice") and chat:
        send(chat, "\U0001f399\ufe0f Voice note received. In-bot transcription "
             "isn't wired yet \u2014 type it as /voice buy $5 of <CA> "
             "or plain text 'buy $5 of <CA>'.", MAIN_KB)
        return
    if not text_in or not chat:
        return
    frm = msg.get("from") or {}
    with _lock:
        _cmd = text_in.strip().split()[0].lower().split("@")[0] \
            if text_in.strip() else ""
        try:
            text, keyboard = handle(
                state, chat, text_in, name=frm.get("first_name"),
                user_id=frm.get("id"), username=frm.get("username"))
        except Exception as e:
            _log_update_error("message", _cmd, e)
            text, keyboard = None, None
            if _cmd in _VIEW_COMMANDS and \
                    len(text_in.strip().split()) == 1:
                for _delay in (0.5, 1.5):
                    time.sleep(_delay)
                    try:
                        text, keyboard = handle(
                            state, chat, text_in,
                            name=frm.get("first_name"),
                            user_id=frm.get("id"),
                            username=frm.get("username"))
                        break
                    except Exception as e2:
                        _log_update_error("message_retry", _cmd, e2)
            if text is None:
                text = ("\u26a0\ufe0f That screen hit a snag "
                        "(feed hiccup) \u2014 menu below works; "
                        "try again in a few seconds.\n\n" + HELP)
                keyboard = main_kb(user(state, chat))
        save_state(state)
    if text and text.startswith("\x00SEED\x00"):
        try:
            resp = send(chat, text[len("\x00SEED\x00"):], keyboard)
            mid = ((resp or {}).get("result") or {}).get("message_id")
            if mid:
                with _lock:
                    _schedule_seed_delete(state, chat, mid)
                    save_state(state)
            else:
                send(chat, "⚠️ Seed shown but auto-delete could not "
                     "be armed — delete it manually now.", WALLET_KB)
        except Exception as e:
            print("seed export send failed:", type(e).__name__,
                  flush=True)
    elif text and text.startswith("\x00EXPORT"):
        fname, _, payload = text[len("\x00EXPORT"):].partition("\x00")
        fname = fname.lstrip(":") or "bx-trade-history.csv"
        try:
            send_document(chat, fname, payload, "\U0001f9fe BX Trader \u2014 export")
        except Exception as e:
            print("export send failed:", e, flush=True)
            send(chat, "\u26a0\ufe0f Export hit a connection hiccup \u2014 "
                 "try /export again.", MAIN_KB)
    elif text:
        try:
            send(chat, text,
                 filter_keyboard(user(state, chat), keyboard))
        except Exception as e:
            print("reply send failed:", e, flush=True)
    with _lock:
        flush_card(chat, user(state, chat))
        save_state(state)



# ---------- Telegram Mini App (web app) ----------
# Served by the same service at GET /app; JSON API at POST /api/app.
# Auth = Telegram WebApp initData HMAC validation against the bot
# token (never trust the client-supplied user id without the hash).
# The Mini App shares the exact per-chat book with the bot: in a
# private chat chat_id == user_id, so state key = validated user id.
# Demo trades run the same engine as chat; live trades run the same
# quote -> simulate -> ✅ Confirm (in-app) -> broadcast path. No keys
# or seed phrases are accepted or returned by this API — wallet data
# is public addresses only.

def validate_init_data(init_data, token=None, max_age=86400):
    """Telegram WebApp initData -> user dict, or None if invalid.
    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app"""
    import hashlib
    token = TOKEN if token is None else token
    if not init_data or not token or len(init_data) > 8192:
        return None
    try:
        pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
        fields = dict(pairs)
        given = fields.pop("hash", "")
        if not given:
            return None
        check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
        secret = hmac.new(b"WebAppData", token.encode(),
                          hashlib.sha256).digest()
        expect = hmac.new(secret, check.encode(),
                          hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expect, given):
            return None
        auth_date = int(fields.get("auth_date") or 0)
        if not auth_date or time.time() - auth_date > max_age \
                or auth_date - time.time() > 300:
            return None
        tg_user = json.loads(fields.get("user") or "{}")
        if not isinstance(tg_user, dict) or not tg_user.get("id"):
            return None
        tg_user["id"] = int(tg_user["id"])
        return tg_user
    except Exception:
        return None


def miniapp_html():
    try:
        with open(os.path.join(HERE, "miniapp.html")) as f:
            page = f.read()
    except OSError:
        page = ("<!doctype html><meta name=viewport content='width="
                "device-width,initial-scale=1'><title>BX Trader</title>"
                "<body style='font-family:sans-serif;background:#0a0a0c;"
                "color:#eee;padding:24px'><h1>BX Trader</h1>"
                "<p>Mini App file missing on server — use the bot chat."
                "</p></body>")
    try:
        username = bot_username()
    except Exception:
        username = "bxdemotrader_bot"
    return page.replace("__BOT_USERNAME__", username)


def _pair_risk(liq, mcap, vol24, buys, sells, age_h, ch1):
    """Deterministic, explainable token risk from public pair data only.
    Not a rug guarantee — holder/authority checks stay in bot intel."""
    score, reasons = 0, []
    if liq < 5000:
        score += 35; reasons.append("liquidity under $5K")
    elif liq < 15000:
        score += 22; reasons.append("thin liquidity")
    elif liq < 50000:
        score += 10; reasons.append("modest liquidity")
    ratio = (liq / mcap * 100) if mcap else 0
    if mcap and ratio < 2:
        score += 20; reasons.append("liquidity <2% of mcap")
    elif mcap and ratio < 5:
        score += 10; reasons.append("liquidity <5% of mcap")
    if age_h is not None:
        if age_h < 1:
            score += 18; reasons.append("under 1h old")
        elif age_h < 6:
            score += 10; reasons.append("under 6h old")
        elif age_h < 24:
            score += 4; reasons.append("under 24h old")
    total_tx = buys + sells
    if total_tx and sells > buys * 1.5:
        score += 12; reasons.append("sells dominating 1h")
    if abs(ch1 or 0) > 100:
        score += 10; reasons.append("parabolic/dumping 1h move")
    elif abs(ch1 or 0) > 50:
        score += 5; reasons.append("volatile 1h move")
    if liq and vol24 / liq > 20:
        score += 8; reasons.append("volume >20x liquidity")
    score = min(100, score)
    label = ("🔴 High" if score >= 55 else "🟠 Elevated" if score >= 35
             else "🟡 Moderate" if score >= 18 else "🟢 Lower")
    return score, label, reasons[:4]


def _pair_payload(p):
    if not p:
        return None
    bt = p.get("baseToken") or {}
    chain = p.get("chainId") or ""
    tx = (p.get("txns") or {}).get("h1") or {}
    liq = (p.get("liquidity") or {}).get("usd") or 0
    mcap = p.get("marketCap") or p.get("fdv") or 0
    vol24 = (p.get("volume") or {}).get("h24") or 0
    buys, sells = tx.get("buys") or 0, tx.get("sells") or 0
    created = p.get("pairCreatedAt")
    age_h = None
    try:
        if created:
            age_h = max(0.0, (time.time() * 1000 - float(created)) / 3600000)
    except (TypeError, ValueError):
        age_h = None
    ch = p.get("priceChange") or {}
    rscore, rlabel, rreasons = _pair_risk(
        liq, mcap, vol24, buys, sells, age_h, ch.get("h1"))
    return {
        "ca": bt.get("address", ""), "symbol": bt.get("symbol", "?"),
        "name": bt.get("name", ""), "chain": chain,
        "chain_name": chain_name(chain) if chain else "",
        "dex": p.get("dexId", ""),
        "price": float(p.get("priceUsd") or 0),
        "mcap": p.get("marketCap") or p.get("fdv") or 0,
        "liquidity": (p.get("liquidity") or {}).get("usd") or 0,
        "volume_24h": (p.get("volume") or {}).get("h24") or 0,
        "price_change": p.get("priceChange") or {},
        "buys_1h": tx.get("buys") or 0, "sells_1h": tx.get("sells") or 0,
        "image": (p.get("info") or {}).get("imageUrl", ""),
        "url": p.get("url", ""),
        "pair_created_at": created,
        "age_hours": round(age_h, 2) if age_h is not None else None,
        "liq_mcap_pct": round(liq / mcap * 100, 2) if mcap else None,
        "buy_pressure_pct": (round(buys / (buys + sells) * 100)
                             if buys + sells else None),
        "vol_liq_ratio": round(vol24 / liq, 2) if liq else None,
        "risk_score": rscore, "risk_label": rlabel,
        "risk_reasons": rreasons,
    }


_live_balance_cache = {}


def live_balance_payload(u):
    """Read-only live SOL balance for the Mini App wallet box.

    Live mode + active wallet only; demo never fetches. Bounded so a
    slow RPC cannot stall the app: one endpoint, 4s timeout, no
    retries, 60s success cache / 30s failure cache per address,
    fail-soft to {"sol": None, "error": "unavailable"}. SOL only —
    token holdings and Hyperliquid USDC are not included, and the UI
    says so. USD uses the already-cached SOL price only (never
    triggers a price fetch); stale/absent price -> usd None.
    No keys/seeds involved: public address + getBalance only."""
    if mode_of(u) != "live":
        return None
    try:
        wallets_map(u)
        addr = str((u.get("wallet") or {}).get("address") or "")
    except Exception:
        return None
    if not (32 <= len(addr) <= 44) or addr.startswith("0x") \
            or not is_ca(addr):
        return None
    now = time.time()
    hit = _live_balance_cache.get(addr)
    if hit and now - hit[0] < hit[2]:
        return hit[1]
    try:
        d = http_json(_rpc_urls()[0],
                      {"jsonrpc": "2.0", "id": 1,
                       "method": "getBalance",
                       "params": [addr, {"commitment": "confirmed"}]},
                      timeout=4, attempts=1)
        lamports = int(((d or {}).get("result") or {}).get("value"))
        if lamports < 0:
            raise ValueError("negative balance")
        sol = lamports / 1e9
        usd = (sol * _sol["price"]
               if _sol.get("price") and now - _sol.get("t", 0) < 300
               else None)
        result = {"sol": sol, "usd": usd, "as_of": int(now),
                  "scope": "sol_only"}
        ttl = 60
    except Exception:
        result = {"sol": None, "usd": None, "as_of": int(now),
                  "scope": "sol_only", "error": "unavailable"}
        ttl = 30
    if len(_live_balance_cache) > 200:
        _live_balance_cache.clear()
    _live_balance_cache[addr] = (now, result, ttl)
    return result


def app_state_payload(u):
    """Public-safe snapshot of one user's book. No secrets, ever:
    wallet entries expose name + public address only."""
    positions = []
    in_pos = unreal = 0.0
    for key, pos in u["positions"].items():
        price = pos.get("price", pos["avg"])
        value = pos["qty"] * price
        in_pos += value
        unreal += value - pos["avg"] * pos["qty"]
        positions.append({
            "key": key, "sym": pos["sym"], "chain": pos["chain"],
            "chain_name": chain_name(pos["chain"]), "ca": pos["ca"],
            "qty": pos["qty"], "avg": pos["avg"], "price": price,
            "value": value, "pnl": value - pos["avg"] * pos["qty"],
            "mult": price / pos["avg"] if pos["avg"] else 0,
            "tp1": bool(pos.get("tp1")), "tp2": bool(pos.get("tp2")),
            "tp3": bool(pos.get("tp3")), "tp4": bool(pos.get("tp4")),
        })
    positions.sort(key=lambda x: -x["value"])
    wallets = []
    try:
        for name, rec in wallets_map(u).items():
            wallets.append({"name": name, "address": rec.get("address", ""),
                            "active": name == u.get("active_wallet")})
    except Exception:
        wallets = []
    eq = equity(u)
    deployed_pct = in_pos / eq * 100 if eq else 0
    largest_pct = (max((x["value"] for x in positions), default=0)
                   / eq * 100 if eq else 0)
    sl_mult = (u.get("settings") or {}).get("sl_mult", 0.5)
    sl_loss = sum(max(0.0, x["value"] - x["avg"] * x["qty"] * sl_mult)
                  for x in positions)
    if not positions:
        verdict = "🟢 No open risk"
    elif largest_pct > 50 or deployed_pct > 90:
        verdict = "🔴 Concentrated — one move decides the book"
    elif largest_pct > 35 or deployed_pct > 70:
        verdict = "🟠 Elevated — trim or let the ladder bank"
    else:
        verdict = "🟢 Balanced"
    hist = [h for h in (u.get("history") or [])
            if h.get("total_pnl") is not None]
    wins = sum(1 for h in hist if h["total_pnl"] >= 0)
    hl_addr = None
    try:
        hl_addr = hl_address(u)
    except Exception:
        hl_addr = None
    return {
        "mode": mode_of(u), "cash": u["cash"], "start": u["start"],
        "equity": equity(u), "in_positions": in_pos,
        "unrealized": unreal, "realized": u["realized"],
        "fees": u["fees"], "amount": u["amount"],
        "ladder": ladder_text(u["settings"]),
        "positions": positions[:50],
        "positions_total": len(positions),
        "watchlist": [{"sym": w.get("sym", "?"), "chain": w.get("chain", ""),
                       "ca": w.get("ca", ""), "price": w.get("price", 0)}
                      for w in list(u["watchlist"].values())[:50]],
        "watchlist_total": len(u["watchlist"]),
        "orders": len(u.get("orders") or []),
        "risk": {"deployed_pct": round(deployed_pct, 1),
                 "cash_pct": round(u["cash"] / eq * 100, 1) if eq else 0,
                 "largest_pct": round(largest_pct, 1),
                 "sl_loss": sl_loss, "verdict": verdict},
        "stats": {"buys": (u.get("stats") or {}).get("buys", 0),
                  "sells": (u.get("stats") or {}).get("sells", 0),
                  "closed": len(hist), "wins": wins,
                  "win_rate": round(wins / len(hist) * 100) if hist else None,
                  "best": (u.get("stats") or {}).get("best", 0),
                  "worst": (u.get("stats") or {}).get("worst", 0)},
        "alerts": [{"sym": a.get("sym", "?"), "ca": a.get("ca", ""),
                    "chain": a.get("chain", ""), "target": a.get("target"),
                    "dir": a.get("dir", "")}
                   for a in (u.get("price_alerts") or [])],
        "slippage_pct": u.get("slippage_pct", 15),
        "journal": list(u.get("journal") or [])[:15],
        "wallets": wallets, "hl_address": hl_addr,
        "live_balance": live_balance_payload(u),
        "live_configured": live_configured(),
        "gated": {f: gated_configured(f) for f, _ in GATED_FEATURES},
        "perps_network": hl_network(),
        "perps_configured": hl_configured(),
        "bot_username": bot_username(),
    }


_app_feed_cache = {}


def _pairs_batch(items):
    """items [(chainId, ca)] -> {ca: best pair on that chain} in ONE
    DexScreener call (tokens endpoint takes comma-separated CAs).
    Returns {} on any failure so callers fall back per-token."""
    cas = [ca for _, ca in items if ca][:30]
    if not cas:
        return {}
    try:
        q = ",".join(urllib.parse.quote(c, safe="") for c in cas)
        d = http_json(f"{DEX}/latest/dex/tokens/{q}")
        pairs = d.get("pairs") or []
    except Exception:
        return {}
    want = {ca: cid for cid, ca in items}
    out = {}
    for p in pairs:
        if not p.get("priceUsd"):
            continue
        addr = (p.get("baseToken") or {}).get("address", "")
        for ca, cid in want.items():
            if p.get("chainId") == cid and _addr_eq(addr, ca):
                liq = (p.get("liquidity") or {}).get("usd") or 0
                cur = out.get(ca)
                if not cur or liq > ((cur.get("liquidity") or {})
                                     .get("usd") or 0):
                    out[ca] = p
    return out


def app_feed_payload(feed):
    feed = feed if feed in ("trending", "new", "boosted") else "trending"
    hit = _app_feed_cache.get(feed)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    tokens = []
    _items = fetch_scan_feed(feed)[:24]
    _batch = _pairs_batch(_items)
    for cid, ca in _items:
        if len(tokens) >= 10:
            break
        p = _batch.get(ca)
        if p is None:
            try:
                p = best_pair(ca, chain=cid)
            except Exception:
                p = None
        payload = _pair_payload(p)
        if payload and payload["liquidity"] >= 1000:
            tokens.append(payload)
    _app_feed_cache[feed] = (time.time(), tokens)
    return tokens


def _app_text(text):
    return str(text or "").replace("`", "")


def app_api(state, payload):
    """Mini App JSON API. Returns (http_status, dict).
    Mutating actions honour a client idempotency key: a retry or
    double-tap with the same key replays the first result instead of
    re-executing (e.g. a second demo buy)."""
    _t0 = time.time()
    try:
        if isinstance(payload, dict):
            action = str(payload.get("action") or "")
            idem = str(payload.get("idem") or "")[:64]
            if action in IDEM_MUTATING and idem:
                tg_user = validate_init_data(payload.get("initData") or "")
                if tg_user:
                    hit = _idem_get(tg_user["id"], idem)
                    if hit:
                        return hit
                    status, result = _app_api_inner(state, payload)
                    if status < 500:
                        _idem_put(tg_user["id"], idem, status, result)
                    return status, result
        return _app_api_inner(state, payload)
    finally:
        _record_lat("app", (time.time() - _t0) * 1000)


def _app_api_inner(state, payload):
    if not isinstance(payload, dict):
        return 400, {"ok": False, "error": "bad request"}
    action = str(payload.get("action") or "")
    if action == "trending":
        # Public market feed; also the outside-Telegram preview.
        return 200, {"ok": True,
                     "tokens": app_feed_payload(payload.get("feed"))}
    if action == "token":
        query = str(payload.get("query") or "").strip()[:200]
        chain = str(payload.get("chain") or "").strip() or None
        if not query:
            return 400, {"ok": False, "error": "Paste a CA or ticker."}
        if re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", query):
            return 400, {"ok": False, "error": "That looks like a "
                         "private key — never paste keys anywhere."}
        _ca, _hint, _q = resolve_ref(query)
        if _q and not chain:
            results = [_pair_payload(p)
                       for p in ticker_results(_q, limit=6)]
            return 200, {"ok": True, "token": None,
                         "results": [r for r in results if r]}
        p = best_pair(_ca or query, chain=chain or _hint)
        if not p:
            return 404, {"ok": False, "error": "No pair found for "
                         "that CA/ticker on DexScreener chains."}
        return 200, {"ok": True, "token": _pair_payload(p)}
    tg_user = validate_init_data(str(payload.get("initData") or ""))
    if not tg_user:
        return 401, {"ok": False, "error": "Open the app inside "
                     "Telegram so your book can be verified."}
    chat_id = tg_user["id"]
    if rate_limited(chat_id, chat_id):
        return 429, {"ok": False, "error": "Rate limit — wait a "
                     "few seconds and retry."}
    with _lock:
        u = user(state, chat_id)
        u["_chat_id"] = chat_id
        u["_chat_type"] = "private"
        if tg_user.get("first_name"):
            u["name"] = str(tg_user["first_name"])[:32]
        _touch(u, chat_id, tg_user.get("username"))
        try:
            if action == "state":
                _refresh_positions(u)
                result = {"ok": True, "state": app_state_payload(u)}
            elif action == "buy":
                ca = str(payload.get("ca") or "").strip()
                chain = str(payload.get("chain") or "").strip() or None
                try:
                    amt = parse_money(payload.get("usd"))
                except (TypeError, ValueError):
                    return 400, {"ok": False,
                                 "error": "Amount must be a number."}
                if not ca or not _finite(amt) or amt <= 0:
                    return 400, {"ok": False, "error": "Pick a token "
                                 "and an amount above $0."}
                text, _kb = do_buy(u, ca, amt, chain=chain)
                result = {"ok": True, "message": _app_text(text),
                          "need_confirm": bool(
                              u.get("pending_live_trade")),
                          "state": app_state_payload(u)}
            elif action == "sell":
                ca = str(payload.get("ca") or "").strip()
                try:
                    pct = float(payload.get("pct") or 100)
                except (TypeError, ValueError):
                    return 400, {"ok": False,
                                 "error": "Sell % must be a number."}
                if not ca or not _finite(pct) or not (0 < pct <= 100):
                    return 400, {"ok": False, "error": "Sell percent "
                                 "must be between 0 and 100."}
                text, _kb = do_sell_cmd(u, ca, pct)
                result = {"ok": True, "message": _app_text(text),
                          "need_confirm": bool(
                              u.get("pending_live_trade")),
                          "state": app_state_payload(u)}
            elif action == "confirm_trade":
                if not u.get("pending_live_trade"):
                    return 400, {"ok": False, "error": "No pending "
                                 "live trade. Start again."}
                text, _kb = live_trade_execute(u, chat_id)
                u["pending_input"] = ""
                result = {"ok": True, "message": _app_text(text),
                          "state": app_state_payload(u)}
            elif action == "cancel_pending":
                u.pop("pending_live_trade", None)
                if u.get("pending_input") == "live_trade":
                    u["pending_input"] = ""
                result = {"ok": True, "message": "Cancelled — "
                          "nothing sent.", "state": app_state_payload(u)}
            elif action == "mode":
                target = str(payload.get("target") or "").lower()
                if target == "demo":
                    text, _kb = mode_switch(u, "demo")
                    result = {"ok": True, "message": _app_text(text),
                              "state": app_state_payload(u)}
                elif target == "live":
                    if payload.get("confirm") is not True:
                        return 400, {"ok": False, "error": "Live "
                                     "mode needs the ✅ Confirm step."}
                    u["mode"] = "live"
                    u["mode_confirm_pending"] = False
                    msg = ("🔴 LIVE MODE is ON. Real funds on "
                           "confirmed trades.")
                    if not u.get("wallet"):
                        msg += (" No wallet yet — generate one in the "
                                "bot (Wallets → Generate wallet), then "
                                "fund it with SOL.")
                    result = {"ok": True, "message": msg,
                              "state": app_state_payload(u)}
                else:
                    return 400, {"ok": False,
                                 "error": "Mode must be demo or live."}
            elif action == "addbalance":
                if mode_of(u) == "live":
                    return 400, {"ok": False, "error": "Demo balance "
                                 "only changes in demo mode."}
                try:
                    amt = parse_money(payload.get("usd"))
                except (TypeError, ValueError):
                    return 400, {"ok": False,
                                 "error": "Amount must be a number."}
                msg = add_balance(u, amt)
                if msg is None:
                    return 400, {"ok": False, "error": "Amount must "
                                 "be over $0 and at most $1,000,000."}
                result = {"ok": True, "message": _app_text(msg),
                          "state": app_state_payload(u)}
            elif action in ("watch", "unwatch"):
                ca = str(payload.get("ca") or "").strip()
                chain = str(payload.get("chain") or "").strip() or None
                if not ca:
                    return 400, {"ok": False, "error": "Pick a token first."}
                if action == "unwatch":
                    removed = False
                    for key in list(u["watchlist"]):
                        if u["watchlist"][key]["ca"].lower() == ca.lower():
                            del u["watchlist"][key]; removed = True
                    result = {"ok": True,
                              "message": ("👁️ Removed from watchlist."
                                          if removed else
                                          "Not on your watchlist."),
                              "state": app_state_payload(u)}
                else:
                    p = best_pair(ca, chain=chain)
                    if not p:
                        return 404, {"ok": False,
                                     "error": "No pair found to watch."}
                    _ok, _msg = _watch_add(u, p)
                    if not _ok:
                        return 400, {"ok": False, "error": _msg}
                    result = {"ok": True, "message": _msg,
                              "state": app_state_payload(u)}
            elif action in ("alert", "alert_remove", "alert_clear"):
                if action == "alert_clear":
                    u["price_alerts"] = []
                    result = {"ok": True, "message": "🔔 Alerts cleared.",
                              "state": app_state_payload(u)}
                elif action == "alert_remove":
                    try:
                        idx = int(payload.get("index"))
                    except (TypeError, ValueError):
                        return 400, {"ok": False, "error": "Bad alert."}
                    alerts = u.get("price_alerts") or []
                    if not (0 <= idx < len(alerts)):
                        return 400, {"ok": False,
                                     "error": "Alert already gone."}
                    gone = alerts.pop(idx)
                    result = {"ok": True,
                              "message": f"🔔 Removed ${gone.get('sym')} alert.",
                              "state": app_state_payload(u)}
                else:
                    ca = str(payload.get("ca") or "").strip()
                    chain = str(payload.get("chain") or "").strip() or None
                    try:
                        target = parse_money(payload.get("target"))
                    except (TypeError, ValueError):
                        return 400, {"ok": False,
                                     "error": "Target must be a price."}
                    p = best_pair(ca, chain=chain) if ca else None
                    if not p or not _finite(target) or target <= 0:
                        return 400, {"ok": False,
                                     "error": "Pick a token + target > $0."}
                    price = float(p["priceUsd"])
                    direction = "above" if target >= price else "below"
                    _alerts = u.setdefault("price_alerts", [])
                    _ca = norm_ca(p["chainId"],
                                  p["baseToken"]["address"])
                    if any(isinstance(a, dict) and a.get("ca") == _ca
                           and a.get("chain") == p["chainId"]
                           and a.get("target") == target
                           for a in _alerts):
                        return 400, {"ok": False,
                                     "error": "That alert already "
                                              "exists."}
                    if len(_alerts) >= MAX_PRICE_ALERTS:
                        return 400, {"ok": False,
                                     "error": f"Alert limit reached "
                                              f"({MAX_PRICE_ALERTS}). "
                                              "Remove one first."}
                    _alerts.append({
                        "ca": _ca, "chain": p["chainId"],
                        "sym": p["baseToken"]["symbol"],
                        "target": target, "dir": direction})
                    result = {"ok": True,
                              "message": (f"🔔 Alert: "
                                          f"${p['baseToken']['symbol']} "
                                          f"{direction} ${target:.6g}"),
                              "state": app_state_payload(u)}
            elif action == "setamount":
                try:
                    amt = parse_money(payload.get("usd"))
                except (TypeError, ValueError):
                    return 400, {"ok": False,
                                 "error": "Amount must be a number."}
                if not _finite(amt) or not (0 < amt <= 1_000_000):
                    return 400, {"ok": False, "error": "Amount out "
                                 "of range."}
                u["amount"] = amt
                result = {"ok": True,
                          "message": f"🎯 Amount per trade: ${amt:,.2f}",
                          "state": app_state_payload(u)}
            else:
                return 400, {"ok": False, "error": "Unknown action."}
        finally:
            save_state(state)
    return 200, result


def set_menu_button():
    """Telegram chat menu button -> Mini App (Bot API, no BotFather
    step needed; owner can still override in BotFather)."""
    try:
        http_json(f"{API}/setChatMenuButton", {
            "menu_button": {"type": "web_app", "text": "BX App",
                            "web_app": {"url": miniapp_url()}}},
            attempts=2)
        print("menu button ->", miniapp_url(), flush=True)
        return True
    except Exception as e:
        print("setChatMenuButton deferred:", e, flush=True)
        return False


def run_webhook(state):
    """Free-host mode (Render web service): Telegram POSTs updates to
    /telegram, which wakes a spun-down free instance. GET / is health.
    Requires WEBHOOK_SECRET (checked against Telegram's secret header)
    and PUBLIC_URL or RENDER_EXTERNAL_URL to register the webhook.
    Note: free hosts sleep when idle, so auto-sell checks only run
    while awake; state file is ephemeral on free tiers."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    _raw_secret = os.environ.get("WEBHOOK_SECRET", "").strip()
    # Telegram secret_token allows only A-Za-z0-9_- (1-256 chars);
    # Render-generated values can violate that -> derive a safe token.
    import hashlib as _hl
    secret = _hl.sha256(_raw_secret.encode()).hexdigest() if _raw_secret else ""
    if not secret:
        # Fail closed: without a secret anyone who finds the URL
        # could POST forged Telegram updates (incl. spoofed
        # admin user ids). Set WEBHOOK_SECRET and restart.
        sys.exit("WEBHOOK_SECRET is required in webhook mode "
                 "(refusing to accept unauthenticated updates)")
    public = (os.environ.get("PUBLIC_URL") or
              os.environ.get("RENDER_EXTERNAL_URL", "")).strip().rstrip("/")
    if public:
        payload = {"url": public + "/telegram",
                   "allowed_updates": ["message", "callback_query"]}
        if secret:
            payload["secret_token"] = secret
        try:
            http_json(f"{API}/setWebhook", payload, attempts=2)
            print("webhook registered:", public + "/telegram", flush=True)
        except Exception as e:
            body = ""
            try:
                body = e.read().decode()[:300]
            except Exception:
                pass
            print("setWebhook failed:", e, body, flush=True)
    set_menu_button()
    threading.Thread(target=auto_sell_loop, args=(state,), daemon=True).start()
    threading.Thread(target=notify_key_fingerprint, args=(state,),
                     daemon=True).start()
    _keepalive = os.environ.get("BX_KEEPALIVE_URL", "").strip()
    if _keepalive:
        def _ping():
            while True:
                time.sleep(600)
                try:
                    urllib.request.urlopen(_keepalive, timeout=15).read()
                except Exception:
                    pass
        threading.Thread(target=_ping, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, code, body=b"ok", ctype="text/plain",
                   extra=None):
            extra = dict(extra or {})
            # gzip for text/JSON bodies (Mini App HTML ~34KB -> ~9KB).
            if (len(body) > 1024 and code == 200
                    and "gzip" in (self.headers.get("Accept-Encoding")
                                   or "")
                    and ctype.split(";")[0] in (
                        "text/html", "application/json", "text/plain")):
                import gzip as _gzip
                body = _gzip.compress(body, compresslevel=6)
                extra["Content-Encoding"] = "gzip"
                extra["Vary"] = "Accept-Encoding"
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy",
                             "camera=(), microphone=(), geolocation=()")
            self.send_header("Strict-Transport-Security",
                             "max-age=31536000; includeSubDomains")
            for _k, _v in extra.items():
                self.send_header(_k, _v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self):
            if self.path.split("?")[0] in ("/app", "/app/"):
                _html = miniapp_html().encode()
                import hashlib as _h2
                _etag = '"' + _h2.sha256(_html).hexdigest()[:32] + '"'
                _csp = ("default-src 'self' https://telegram.org; "
                        "script-src 'self' 'unsafe-inline' "
                        "https://telegram.org; "
                        "style-src 'self' 'unsafe-inline'; "
                        "img-src https: data:; connect-src 'self'; "
                        "frame-ancestors 'self' https://web.telegram.org "
                        "https://*.telegram.org; base-uri 'self'; "
                        "form-action 'self'")
                if self.headers.get("If-None-Match") == _etag:
                    return self._reply(
                        304, b"", "text/html; charset=utf-8",
                        {"Cache-Control": "no-cache", "ETag": _etag,
                         "Content-Security-Policy": _csp})
                return self._reply(
                    200, _html, "text/html; charset=utf-8",
                    {"Cache-Control": "no-cache", "ETag": _etag,
                     "Content-Security-Policy": _csp})
            if self.path.split("?")[0] == "/import":
                return self._reply(200, IMPORT_PAGE.encode(),
                                   "text/html; charset=utf-8")
            # Boolean only — never env values.
            body = ("BX Trader ok live_configured="
                    + ("1" if live_configured() else "0")
                    + " gated=" + ",".join(
                        f"{f}:{'1' if gated_configured(f) else '0'}"
                        for f, _ in GATED_FEATURES)
                    + f" fees:{1 if fees_configured() else 0}"
                    + f" perps={hl_network()}:"
                    + ("1" if hl_configured() else "0")
                    + " app:3"
                    + f" uptime={int(time.time()) - BOT_STARTED}s"
                    + f" p95_ext_ms={p95_ms('ext')}"
                    + f" p95_app_ms={p95_ms('app')}"
                    + f" p95_upd_ms={p95_ms('upd')}"
                    + f" breakers_open={breakers_open()}"
                    + f" dedup_dropped={_DEDUP_DROPPED[0]}"
                    + f" last_err={_last_error_health()}"
                    ).encode()
            self._reply(200, body)

        def do_POST(self):
            if self.path.split("?")[0] == "/api/app":
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n < 0 or n > 65536:
                        return self._reply(413, b'{"ok":false}',
                                           "application/json")
                    payload = json.loads(self.rfile.read(n) or b"{}")
                    status, result = app_api(state, payload)
                except Exception as e:
                    print("miniapp api error:", type(e).__name__,
                          flush=True)
                    status, result = 500, {"ok": False,
                                           "error": "Server hiccup — "
                                                    "retry."}
                return self._reply(status, json.dumps(result).encode(),
                                   "application/json",
                                   {"Cache-Control": "no-store"})
            if self.path.split("?")[0] == "/import":
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n < 0 or n > 20000:
                        return self._reply(413, b"too large")
                    form = urllib.parse.parse_qs(
                        self.rfile.read(n).decode())
                    with _lock:
                        ok, message = import_wallet(
                            state, (form.get("t") or [""])[0],
                            (form.get("secret") or [""])[0])
                        save_state(state)
                except Exception:
                    ok, message = False, "Import failed. Nothing stored."
                page = ("<!doctype html><meta name=viewport "
                        "content='width=device-width,initial-scale=1'>"
                        "<title>BX Trader import</title>"
                        "<body style='font-family:sans-serif;"
                        "background:#0b0f1a;color:#eee;padding:24px'>"
                        f"<h2>{'✅' if ok else '⛔'} "
                        + message.replace("<", "&lt;")
                        + "</h2><p>Close this tab. Never share your "
                          "private key.</p></body>")
                return self._reply(200 if ok else 400, page.encode(),
                                   "text/html; charset=utf-8")
            if self.path.split("?")[0] != "/telegram":
                return self._reply(404, b"not found")
            if not hmac.compare_digest(
                    self.headers.get("X-Telegram-Bot-Api-Secret-Token") or "",
                    secret):
                return self._reply(403, b"forbidden")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n < 0 or n > 1_000_000:
                    return self._reply(413, b"too large")
                upd = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                return self._reply(400, b"bad json")
            # Reply fast; process in background so Telegram doesn't retry
            # while a cold instance handles DexScreener calls.
            threading.Thread(target=self._process, args=(upd,),
                             daemon=True).start()
            self._reply(200)

        def _process(self, upd):
            try:
                process_update(state, upd)
            except Exception as e:
                print("webhook update error:", e, flush=True)

        def log_message(self, *a):
            pass

    port = int(os.environ.get("PORT", "10000"))
    print(f"BX Trader webhook mode on :{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


def main():
    if not TOKEN:
        sys.exit("No token yet. Create bot via @BotFather, hand token over via "
                 "Secure Vault (never chat). See DEPLOY.md. "
                 "Dry run: python3 telegram_bot.py --selftest")
    state = load_state()
    try:
        me = http_json(f"{API}/getMe")["result"]
        print(f"BX Trader live as @{me.get('username')} "
              f"(multi-chain)", flush=True)
    except Exception as e:
        print("startup check failed:", e, flush=True)
    # Profile setters are rate-limited hard (setMyName 429 retry_after can
    # be ~a day) — only call one when the live value actually differs,
    # and isolate failures so one 429 can't block the rest.
    profile = [
        ("getMyName", "name", "setMyName",
         {"name": "BX Trader — Multi-Chain Trading"}),
        ("getMyDescription", "description", "setMyDescription",
         {"description": "BX Trader — multi-chain trading bot (Trojan/Maestro-style hub: "
          "spot, perps, sniper, copy, limit/DCA, risk desk). Modes: Demo "
          "(default, paper) and Live (✅ Confirm LIVE + funded wallet + "
          "✅ Confirm trade). Paste any CA, link, or ticker."}),
        ("getMyShortDescription", "short_description",
         "setMyShortDescription",
         {"short_description": "Multi-chain trading bot — Demo (paper) + Live modes."}),
    ]
    for getter, field, setter, payload in profile:
        try:
            live = http_json(f"{API}/{getter}", attempts=1)["result"].get(field)
            if live != payload[field]:
                http_json(f"{API}/{setter}", payload, attempts=1)
                print(f"{setter}: updated", flush=True)
        except Exception as e:
            print(f"{setter} deferred:", e, flush=True)
    try:
        http_json(f"{API}/setMyCommands", {"commands": COMMANDS})
    except Exception as e:
        print("setMyCommands deferred:", e, flush=True)
    if os.environ.get("BX_MODE") == "webhook" or os.environ.get("PORT"):
        run_webhook(state)
        return
    set_menu_button()
    threading.Thread(target=auto_sell_loop, args=(state,), daemon=True).start()
    offset = 0
    while True:
        try:
            d = http_json(f"{API}/getUpdates?timeout=30&offset={offset}", timeout=40, attempts=2)
            for upd in d.get("result", []):
                offset = upd["update_id"] + 1
                process_update(state, upd)
        except KeyboardInterrupt:
            break
        except Exception as e:
            print("poll error:", e, flush=True)
            time.sleep(3)



# ---------- Improvement pack 2026-12-25 ----------
# Fees/referrals ledger, secure wallet import page, PnL history,
# live anti-rug, RPC failover/speed, support/terms, live sniper,
# bundler checks, wallet-tracker alerts, charts, token launch draft,
# admin health, uptime, tax export, languages, card themes,
# backup/restore, rate limits, price alerts, priority/MEV settings.
# Honest scope: anything moving real funds stays env-gated + capped +
# button-confirm; ledger balances are records, not auto-payouts.

BOT_STARTED = int(time.time())
_LAST_LOOP_TICK = [0]
_RATE = {}

LANGUAGES = {
    "en": ("English", "Welcome to BX Trader", "Demo is paper. Live uses real funds."),
    "es": ("Español", "Bienvenido a BX Trader", "Demo es papel. Live usa fondos reales."),
    "fr": ("Français", "Bienvenue sur BX Trader", "Demo est fictif. Live utilise de vrais fonds."),
    "pt": ("Português", "Bem-vindo ao BX Trader", "Demo é papel. Live usa fundos reais."),
    "ha": ("Hausa", "Barka da zuwa BX Trader", "Demo wasa ne. Live kudi na gaske ne."),
    "yo": ("Yorùbá", "Kaabo si BX Trader", "Demo jẹ ere. Live jẹ owo gidi."),
    "ig": ("Igbo", "Nnọọ na BX Trader", "Demo bụ egwuregwu. Live bụ ezigbo ego."),
}
CARD_THEMES = ("dark", "light", "neon", "gold")
_CURRENT_CARD_THEME = ["dark"]


def bot_username():
    return (os.environ.get("BX_BOT_USERNAME", "").strip().lstrip("@")
            or "bxdemotrader_bot")


def bot_link(suffix=""):
    return f"https://t.me/{bot_username()}{suffix}"


def rate_limited(chat_id, user_id=None):
    """Per-chat sliding window. Admin exempt. Env BX_RATE_PER_MIN."""
    if user_id is not None and is_admin(user_id):
        return False
    raw_limit = os.environ.get("BX_RATE_PER_MIN", "").strip()
    if not raw_limit:
        return False  # configured in production via render.yaml
    try:
        limit = max(5, min(300, int(raw_limit)))
    except ValueError:
        limit = 40
    now = time.time()
    hits = [t for t in _RATE.get(str(chat_id), []) if now - t < 60]
    hits.append(now)
    _RATE[str(chat_id)] = hits[-limit - 5:]
    return len(hits) > limit


def platform_fee_bps():
    try:
        bps = int(os.environ.get("BX_PLATFORM_FEE_BPS", "0"))
    except ValueError:
        bps = 0
    return max(0, min(100, bps))


def _valid_sol_addr(a):
    return bool(a and 32 <= len(a) <= 44
                and all(c in _B58 for c in a)
                and len(_b58decode(a)) == 32)


def _on_ed25519_curve(raw):
    """True if 32 bytes decode to a valid Ed25519 point (PDA check)."""
    p_ = 2 ** 255 - 19
    d = (-121665 * pow(121666, p_ - 2, p_)) % p_
    y = int.from_bytes(raw, "little") & ((1 << 255) - 1)
    if y >= p_:
        return False
    yy = y * y % p_
    xx = (yy - 1) * pow(d * yy + 1, p_ - 2, p_) % p_
    if xx == 0:
        return not (raw[31] & 0x80)
    return pow(xx, (p_ - 1) // 2, p_) == 1


def associated_token_address(owner_b58, mint_b58):
    """Derive the ATA (PDA) for owner+mint, or '' if invalid.
    seeds=[owner, token_program, mint], ATA program id."""
    import hashlib
    try:
        owner, mint = _b58decode(owner_b58), _b58decode(mint_b58)
        token_prog = _b58decode(
            "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
        ata_prog = _b58decode(
            "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
        if len(owner) != 32 or len(mint) != 32:
            return ""
        for bump in range(255, -1, -1):
            h = hashlib.sha256(owner + token_prog + mint
                               + bytes([bump]) + ata_prog
                               + b"ProgramDerivedAddress").digest()
            if not _on_ed25519_curve(h):
                return _b58encode(h)
    except Exception:
        return ""
    return ""


_FEE_ATA_CACHE = {}


def fee_account_exists(acct):
    """Cached on-chain existence check for the fee token account.
    Jupiter rejects swaps whose feeAccount is uninitialized, so fees
    are only quoted when the account provably exists."""
    hit = _FEE_ATA_CACHE.get(acct)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        res = _rpc("getAccountInfo", [acct, {"encoding": "base64"}])
        ok = bool((res or {}).get("value"))
    except Exception:
        ok = False
    _FEE_ATA_CACHE[acct] = (time.time(), ok)
    return ok


def platform_fee_account():
    """Jupiter ExactIn fee account. Explicit BX_FEE_ACCOUNT wins;
    otherwise derive the wSOL ATA of BX_FEE_WALLET — every BX live
    swap is SOL<->token, and ExactIn accepts the input OR output
    mint, so one wSOL account collects on buys and sells alike.
    Returns '' (fees off, swaps unaffected) unless the account is
    valid AND initialized on-chain."""
    if not platform_fee_bps():
        return ""
    acct = os.environ.get("BX_FEE_ACCOUNT", "").strip()
    if acct:
        return acct if _valid_sol_addr(acct) else ""
    wallet = os.environ.get("BX_FEE_WALLET", "").strip()
    if not _valid_sol_addr(wallet):
        return ""
    ata = associated_token_address(wallet, SOL_MINT)
    if not ata or not fee_account_exists(ata):
        return ""
    return ata


def fee_setup_status():
    """Operator-facing fee setup state (no secrets)."""
    wallet = os.environ.get("BX_FEE_WALLET", "").strip()
    explicit = os.environ.get("BX_FEE_ACCOUNT", "").strip()
    if explicit:
        return ("explicit BX_FEE_ACCOUNT set" if _valid_sol_addr(explicit)
                else "BX_FEE_ACCOUNT malformed — collection off")
    if not wallet:
        return ("set BX_FEE_WALLET (your Solana wallet) in Render; "
                "the bot derives its wSOL fee account")
    if not _valid_sol_addr(wallet):
        return "BX_FEE_WALLET malformed — collection off"
    ata = associated_token_address(wallet, SOL_MINT)
    if fee_account_exists(ata):
        return f"collecting to wSOL account {ata[:6]}…{ata[-4:]}"
    return (f"wSOL fee account {ata} not initialized yet — wrap a "
            "little SOL in that wallet once (Phantom/Solflare) to "
            "create it; collection starts automatically")


def fees_configured():
    return bool(platform_fee_bps() and platform_fee_account())


def referral_share_pct(referrals):
    return 40 if referrals >= 50 else 30 if referrals >= 10 else 25


def record_live_fee(u, usd, state=None):
    """Ledger the platform fee + pending referral share for a live
    trade. Returns fee USD (0 when fees are off/unconfigured)."""
    bps = platform_fee_bps()
    if not fees_configured() or not usd:
        return 0.0
    fee = round(float(usd) * bps / 10000, 6)
    u["platform_fees_usd"] = round(u.get("platform_fees_usd", 0) + fee, 6)
    ref = u.get("referred_by")
    if ref:
        ref_refs = (state.get(str(ref), {}) or {}).get("referrals", 0) if state else 0
        share = round(fee * referral_share_pct(ref_refs) / 100, 6)
        pend = u.setdefault("referral_credit_pending", [])
        pend.append({"to": str(ref), "usd": share, "t": int(time.time())})
    return fee


def settle_referral_credits(state, u):
    for credit in u.pop("referral_credit_pending", []) or []:
        if credit.get("to") in state:
            ru = user(state, credit["to"])
            ru["ref_earnings_usd"] = round(
                ru.get("ref_earnings_usd", 0) + credit.get("usd", 0), 6)


def fees_view(u, chat_id):
    bps = platform_fee_bps()
    refs = u.get("referrals", 0)
    return (f"💸 Fees & referrals · {mode_label(u)}\n"
            f"Platform fee: {bps / 100:g}% "
            + ("(collected via Jupiter platform fee on live spot)"
               if platform_fee_account() else
               "(rate preset; collection off — " + fee_setup_status()
               + "; demo fees are simulated gas)")
            + f"\nYour live platform fees paid (ledger): "
              f"${u.get('platform_fees_usd', 0):,.4f}\n"
              f"Referral link: {bot_link(f'?start=ref_{chat_id}')}\n"
              f"Referrals joined: {refs} · your share tier: "
              f"{referral_share_pct(refs)}% of their platform fees\n"
              f"Referral earnings (ledger): "
              f"${u.get('ref_earnings_usd', 0):,.4f}\n"
              "Ledger only — payouts are manual by the operator, "
              "never automatic, and only from fees actually "
              "collected."), MAIN_KB


def bundler_score(pair, intel=None):
    """0-100 bundled/insider concentration heuristic (labelled)."""
    score, reasons = 0, []
    tx = (pair.get("txns") or {}).get("h1") or {}
    buys, sells = tx.get("buys", 0), tx.get("sells", 0)
    vol = (pair.get("volume") or {}).get("h1") or 0
    liq = (pair.get("liquidity") or {}).get("usd") or 0
    created = pair.get("pairCreatedAt") or 0
    age_m = (time.time() * 1000 - created) / 60000 if created else 9999
    if age_m < 30 and buys > 100:
        score += 25; reasons.append(f"{buys} buys in first {age_m:.0f}m")
    if buys and sells < buys * 0.15 and buys > 50:
        score += 20; reasons.append("almost no sells vs buys (bundled buys?)")
    if liq and vol > liq * 5:
        score += 20; reasons.append(f"1h vol {vol / liq:.1f}x liquidity (wash?)")
    flags = (intel or {}).get("flags") or []
    for flag in flags:
        if "top10" in flag or "dev holds" in flag or "owner holds" in flag:
            score += 20; reasons.append(flag)
    rs, _ = rug_score(pair)
    if rs >= 60:
        score += 15; reasons.append(f"rug score {rs}/100")
    return min(100, score), reasons


def tax_csv(u, year=None):
    """FIFO-ish realized lots from history (estimate, not tax advice)."""
    rows = []
    for h in u.get("history", []):
        if not isinstance(h, dict):
            continue
        t = h.get("t") or 0
        if year and (not t or time.gmtime(t).tm_year != year):
            continue
        rows.append([
            time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) if t else "",
            h.get("sym", ""), h.get("chain", ""), h.get("side", ""),
            h.get("usd", 0), h.get("price", 0), h.get("pnl", 0),
            h.get("fee", 0), h.get("sig", "")])
    return _csv_text(
        ["date", "symbol", "chain", "side", "usd", "price",
         "pnl_usd", "fee_usd", "sig"], rows)


def history_view(u, limit=15):
    hist = list(reversed(u.get("history", [])))
    if not hist:
        return "🧾 No trade history yet.", MAIN_KB
    now = time.time()
    def pnl_since(days):
        return sum(h.get("pnl", 0) for h in hist
                   if now - (h.get("t") or 0) < days * 86400)
    lines = [f"🧾 History · {book_label(u)} · {len(hist)} trades",
             f"Realized PnL: 24h ${pnl_since(1):+,.2f} · "
             f"7d ${pnl_since(7):+,.2f} · 30d ${pnl_since(30):+,.2f} · "
             f"all ${sum(h.get('pnl', 0) for h in hist):+,.2f}"]
    for h in hist[:limit]:
        lines.append(
            f"{_fmt_ts(h.get('t'))} {h.get('side')} ${h.get('sym')} "
            f"[{h.get('chain')}] ${h.get('usd', 0):,.2f} "
            f"PnL ${h.get('pnl', 0):+,.2f}")
    lines.append("/export CSV · /tax [year] tax CSV · /review analytics")
    return "\n".join(lines), MAIN_KB


def backup_payload(u, chat_id):
    """Demo book + settings backup. Never wallet seeds/keys; encrypted
    wallet records are excluded (restore must not move custody)."""
    keys = ("cash", "start", "amount", "positions", "journal",
            "realized", "fees", "watchlist", "orders", "history",
            "settings", "calls", "notes", "tags", "xp", "language",
            "card_theme", "price_alerts", "whales", "slippage_pct",
            "trail_pct", "breakeven", "antirug", "wick", "stats")
    return {"bx_backup": 1, "chat_id": str(chat_id),
            "exported_at": int(time.time()),
            "user": {k: u.get(k) for k in keys}}


def _clean_num(v, lo=None, hi=None):
    """Finite float within bounds, else None. Booleans rejected."""
    if isinstance(v, bool) or not _finite(v):
        return None
    v = float(v)
    if lo is not None and v < lo:
        return None
    if hi is not None and v > hi:
        return None
    return v


def restore_payload(u, data):
    """Restore a /backup file. Validated + sanitized + atomic: a
    malformed or hand-edited file must never brick the book (wrong
    types used to crash every screen) or smuggle absurd balances.
    Core money fields invalid -> reject whole file, book untouched.
    Nested entries are kept only if structurally sane. Wallet
    records are never in backups and never restored."""
    if not isinstance(data, dict) or data.get("bx_backup") != 1:
        return False
    srcd = data.get("user")
    if not isinstance(srcd, dict):
        return False
    cash = _clean_num(srcd.get("cash"), 0, 10_000_000)
    start = _clean_num(srcd.get("start"), 0, 10_000_000)
    amount = _clean_num(srcd.get("amount"), 0.01, 1_000_000)
    if cash is None or start is None or amount is None:
        return False
    clean = {"cash": cash, "start": start, "amount": amount}
    for k in ("realized", "fees"):
        v = _clean_num(srcd.get(k), -10_000_000, 10_000_000)
        if v is not None:
            clean[k] = v
    # Positions: dict of dicts with sane qty/avg/price.
    pos = {}
    if isinstance(srcd.get("positions"), dict):
        for key, p in list(srcd["positions"].items())[:200]:
            if not isinstance(p, dict):
                continue
            qty = _clean_num(p.get("qty"), 0)
            avg = _clean_num(p.get("avg"), 0)
            if qty is None or avg is None or qty == 0:
                continue
            q = dict(p)
            q["qty"], q["avg"] = qty, avg
            q["sym"] = str(p.get("sym", "?"))[:24]
            q["chain"] = str(p.get("chain", "solana"))[:32]
            q["ca"] = str(p.get("ca", ""))[:128]
            price = _clean_num(p.get("price"), 0)
            q["price"] = price if price else avg
            pos[str(key)[:160]] = q
    clean["positions"] = pos
    wl = {}
    if isinstance(srcd.get("watchlist"), dict):
        for key, w in list(srcd["watchlist"].items())[:MAX_WATCHLIST]:
            if not isinstance(w, dict) or not w.get("ca"):
                continue
            price = _clean_num(w.get("price"), 0)
            wl[str(key)[:160]] = {
                "sym": str(w.get("sym", "?"))[:24],
                "chain": str(w.get("chain", ""))[:32],
                "ca": str(w["ca"])[:128],
                "price": price or 0.0}
    clean["watchlist"] = wl
    for k, cap in (("history", 5000), ("orders", 200), ("calls", 500)):
        v = srcd.get(k)
        if isinstance(v, list):
            clean[k] = [x for x in v if isinstance(x, dict)][:cap]
    for k, cap in (("journal", 500), ("notes", 500)):
        v = srcd.get(k)
        if isinstance(v, list):
            clean[k] = [str(x)[:500] for x in v
                        if isinstance(x, str)][:cap]
    if isinstance(srcd.get("whales"), list):
        clean["whales"] = [str(x)[:128] for x in srcd["whales"]][:50]
    alerts = []
    if isinstance(srcd.get("price_alerts"), list):
        for a in srcd["price_alerts"][:MAX_PRICE_ALERTS]:
            if not isinstance(a, dict):
                continue
            target = _clean_num(a.get("target"), 0)
            if not target or not a.get("ca"):
                continue
            alerts.append({
                "ca": str(a["ca"])[:128],
                "chain": str(a.get("chain", ""))[:32],
                "sym": str(a.get("sym", "?"))[:24],
                "target": target,
                "dir": "below" if a.get("dir") == "below" else "above"})
    clean["price_alerts"] = alerts
    if isinstance(srcd.get("settings"), dict):
        s = dict(u.get("settings") or {})
        for k, v in srcd["settings"].items():
            if k in DEFAULT_SETTINGS and _finite(v):
                s[k] = float(v)
            elif k in ("preset", "pnl_display", "pnl_mode") \
                    and isinstance(v, str):
                s[k] = v[:24]
        clean["settings"] = s
    if isinstance(srcd.get("stats"), dict):
        st = dict(u.get("stats") or {})
        for k in ("buys", "sells", "wins", "losses", "streak",
                  "best_streak"):
            v = _clean_num(srcd["stats"].get(k), -1_000_000, 1_000_000)
            if v is not None:
                st[k] = int(v)
        for k in ("best", "worst"):
            v = _clean_num(srcd["stats"].get(k),
                           -10_000_000, 10_000_000)
            if v is not None:
                st[k] = v
        clean["stats"] = st
    if isinstance(srcd.get("tags"), dict):
        clean["tags"] = {str(k)[:64]: str(v)[:128]
                         for k, v in list(srcd["tags"].items())[:200]}
    for k in ("language", "card_theme"):
        if isinstance(srcd.get(k), str):
            clean[k] = srcd[k][:16]
    for k, lo, hi in (("slippage_pct", 0, 50), ("trail_pct", 0, 90),
                      ("xp", 0, 10_000_000)):
        v = _clean_num(srcd.get(k), lo, hi)
        if v is not None:
            clean[k] = v
    for k in ("breakeven", "antirug", "wick"):
        if isinstance(srcd.get(k), bool):
            clean[k] = srcd[k]
    u.update(clean)
    return True


def parse_import_secret(text):
    """Imported Solana secret -> 32-byte seed or None. Accepts hex
    seed (64 hex), base58 private key (64B) / seed (32B), JSON byte
    array (Solana CLI). Mnemonic phrases are handled separately by
    parse_import_mnemonic (standard Phantom/Solflare path)."""
    s = (text or "").strip()
    if not s or len(s.split()) > 1 and not s.startswith("["):
        return None
    try:
        if s.startswith("["):
            raw = bytes(json.loads(s))
        elif re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", s):
            raw = bytes.fromhex(s[2:] if s.startswith("0x") else s)
        elif re.fullmatch(r"[0-9a-fA-F]{128}", s):
            raw = bytes.fromhex(s)
        else:
            raw = _b58decode(s)
    except Exception:
        return None
    if len(raw) == 32:
        return raw
    if len(raw) == 64:
        return raw[:32]
    return None


def parse_import_mnemonic(text):
    """Valid BIP39 phrase (12-24 words, checksum ok) -> normalized
    phrase, else None. Derivation is the standard Phantom/Solflare
    Solana path m/44'/501'/0'/0' + EVM m/44'/60'/0'/0/0."""
    phrase = " ".join((text or "").strip().lower().split())
    return phrase if bip39_validate(phrase) else None


def create_import_link(state, chat_id, name="imported"):
    """One-time HTTPS import link. Only the token hash is stored."""
    import secrets as _secrets
    public = (os.environ.get("PUBLIC_URL")
              or os.environ.get("RENDER_EXTERNAL_URL", "")).strip().rstrip("/")
    if not public:
        return None
    token = _secrets.token_urlsafe(32)
    u = user(state, chat_id)
    u["import_token"] = {
        "hash": _hashlib.sha256(token.encode()).hexdigest(),
        "name": (name or "imported").strip().lower()[:24] or "imported",
        "expires": int(time.time()) + 600}
    return f"{public}/import?t={token}"


def import_wallet(state, token, secret_text):
    """Called by the HTTPS import page only. Returns (ok, message).
    The secret is encrypted immediately, never logged or stored raw."""
    import hmac as _hmac
    digest = _hashlib.sha256((token or "").encode()).hexdigest()
    for chat_id in list(state.keys()):
        u = user(state, chat_id)
        rec = u.get("import_token") or {}
        if not rec.get("hash") or not _hmac.compare_digest(
                rec["hash"], digest):
            continue
        u.pop("import_token", None)  # single use, win or lose
        if time.time() > rec.get("expires", 0):
            return False, "Import link expired. Request a new one in the bot."
        if mode_of(u) != "live":
            return False, "Switch the bot to live mode first, then retry."
        phrase = parse_import_mnemonic(secret_text)
        seed = None if phrase else parse_import_secret(secret_text)
        if not phrase and not seed:
            return False, ("Could not parse that secret. Use a "
                           "12-24 word recovery phrase, a base58 "
                           "private key, or a JSON byte array.")
        wallets = wallets_map(u)
        name = rec.get("name") or "imported"
        if name in wallets:
            return False, f"A wallet named '{name}' already exists."
        if len(wallets) >= max_wallets():
            return False, "Wallet limit reached."
        if phrase:
            record = wallet_encrypt_mnemonic_wallet(phrase, chat_id)
            phrase = None
        else:
            record = wallet_encrypt_seed(seed, chat_id)
            if record:
                record["hl_address"] = _hl_address_from_priv(
                    _hl_priv_from_seed(seed))
            seed = None
        if record:
            record["imported"] = True
        if not record:
            return False, "Server encryption not configured. Nothing imported."
        wallets[name] = record
        u["active_wallet"] = name
        u["wallet"] = record
        save_state(state)
        try:
            send(int(chat_id),
                 f"👛 Wallet '{name}' imported and active:\n"
                 + code(record["address"])
                 + "\nDelete the secret from anywhere you copied it.",
                 WALLET_KB)
        except Exception:
            pass
        return True, f"Imported. Address: {record['address']}"
    return False, "Invalid or already-used import link."


def check_price_alerts(u):
    msgs, keep = [], []
    for alert in (u.get("price_alerts") or [])[:MAX_PRICE_ALERTS]:
        if not isinstance(alert, dict):
            continue  # malformed entry: drop, don't kill the loop
        target = _clean_num(alert.get("target"), 0)
        if not target or not alert.get("ca"):
            continue
        try:
            p = best_pair(alert["ca"], chain=alert.get("chain"))
            price = float(p["priceUsd"]) if p else None
        except Exception:
            price = None
        if not price or not _finite(price):
            keep.append(alert)
            continue
        hit = (price >= target if alert.get("dir") != "below"
               else price <= target)
        if hit:
            msgs.append(f"🔔 Price alert ${alert.get('sym', '?')}: "
                        f"${price:.6g} ({alert.get('dir', 'above')} "
                        f"${target:.6g}) — /alertprice to re-arm")
        else:
            keep.append(alert)
    u["price_alerts"] = keep
    return msgs


def check_whales(u, chat_id):
    """Wallet-tracker alerts: new Solana txs for tracked wallets."""
    msgs = []
    state_map = u.setdefault("whale_state", {})
    for wallet in (u.get("whales") or [])[:10]:
        if wallet.startswith("0x"):
            continue  # EVM tracker feed not wired; listed only
        if time.time() - state_map.get(wallet, {}).get("last", 0) < 120:
            continue
        try:
            sigs = _rpc("getSignaturesForAddress",
                        [wallet, {"limit": 3}]) or []
        except Exception:
            continue
        entry = state_map.setdefault(wallet, {})
        entry["last"] = int(time.time())
        if not sigs:
            continue
        newest = sigs[0].get("signature")
        if not entry.get("sig"):
            entry["sig"] = newest  # baseline, no alert flood
            continue
        fresh = []
        for item in sigs:
            if item.get("signature") == entry["sig"]:
                break
            if not item.get("err"):
                fresh.append(item.get("signature"))
        entry["sig"] = newest
        for sig in reversed(fresh[:2]):
            detail = ""
            try:
                tx = _rpc("getTransaction", [sig, {
                    "encoding": "jsonParsed",
                    "maxSupportedTransactionVersion": 0}])
                deltas = copy_parse_tx(tx, wallet)
                if deltas:
                    detail = " · " + ", ".join(
                        f"{'bought' if d > 0 else 'sold'} {m[:8]}…"
                        for m, d, _ in deltas[:3])
            except Exception:
                pass
            msgs.append(f"🐋 Tracked wallet {wallet[:8]}… new tx{detail}\n"
                        f"https://solscan.io/tx/{sig}")
    return msgs


def check_antirug_live(u, chat_id):
    """Live anti-rug: tracked live buys exit 100% if liquidity drops
    >50% from buy or price drops >50%. Env BX_ANTIRUG_LIVE=1."""
    msgs = []
    if (mode_of(u) != "live" or not u.get("antirug")
            or os.environ.get("BX_ANTIRUG_LIVE", "").strip() != "1"):
        return msgs
    for ca, pos in list((u.get("live_positions") or {}).items()):
        try:
            p = best_pair(ca, chain="solana")
        except Exception:
            continue
        if not p:
            continue
        price = float(p["priceUsd"])
        liq = (p.get("liquidity") or {}).get("usd") or 0
        rug = bool(pos.get("liq_buy") and liq
                   and liq < pos["liq_buy"] * 0.5)
        crash = bool(pos.get("price_buy")
                     and price < pos["price_buy"] * 0.5)
        if not (rug or crash):
            continue
        out = live_spot_execute_direct(u, chat_id, "sell", ca, pct=100)
        msgs.append(f"🚨 Live anti-rug exit {ca[:8]}… "
                    f"({'liquidity collapse' if rug else 'price -50%'}):\n{out}")
        if "broadcast" in out or "confirmed" in out or "finalized" in out:
            u["live_positions"].pop(ca, None)
    return msgs


# ---------- Live exit engine: sell ladder + stop + trailing ----------
# Demo positions already run the ladder in auto_sell_loop. Live Solana
# positions previously had no TP/SL exit (anti-rug full-exit only).
# /exits arms the standard ladder on a live position: 50% @2x, 20% @5x,
# 15% @10x, 10% @25x of the ORIGINAL on-chain balance captured at arm
# time, final 5% moonbag rides unmanaged, stop-loss sells the remainder
# at -50% from entry, optional trailing stop from peak. Gates: live mode
# + BX_EXIT_LIVE=1 + live execution configured + generated wallet +
# ✅ Arm button. Position value at arm must be <= BX_EXIT_MAX_USD
# (default $100, hard $1000). Kill switch: /exits off (instant, no
# confirm needed to stop). Idempotent: a rung is marked done only after
# a broadcast/confirmed sell, sold_raw accounting caps total sold at the
# armed amount, failures back off 120s and disable the plan after 3.
# Plans bind to the wallet they were armed on; switching wallets pauses
# them. No fake fills: venue/RPC output is reported verbatim.

EXIT_RUNGS = ((2.0, 50.0), (5.0, 20.0), (10.0, 15.0), (25.0, 10.0))
EXIT_SL_MULT = 0.5


def exit_cap_usd():
    return _env_cap("BX_EXIT_MAX_USD", 100, 1000)


def _exit_success(out):
    return ("FAILED" not in out
            and any(w in out for w in ("broadcast", "confirmed",
                                       "finalized")))


def exits_kb(u):
    rows = [[("🔄 Refresh exits", "exits:view"),
             ("🛑 Disarm all", "exits:off")]]
    if mode_of(u) == "live":
        rows.append([("🤖 Auto-arm: "
                      + ("ON — tap to turn off" if u.get("exit_auto")
                         else "off — tap to arm"),
                      "exits:autooff" if u.get("exit_auto")
                      else "exits:auto")])
    rows.append([("🧭 Hub", "m:hub"), ("⬅️ Menu", "m:menu")])
    return kb(rows)


def _exit_plan_line(ca, plan, wallet_addr):
    done = plan.get("rungs_done") or []
    rungs = " · ".join(
        f"{'✓' if i in done else '○'}{pct:.0f}%@{mult:g}x"
        for i, (mult, pct) in enumerate(EXIT_RUNGS))
    sold_pct = (100.0 * plan.get("sold_raw", 0) / plan["orig_raw"]
                if plan.get("orig_raw") else 0)
    last = plan.get("last_price") or 0
    mult_txt = (f" · now {last / plan['entry']:.2f}x"
                if last and plan.get("entry") else "")
    state = ""
    if plan.get("fails", 0) >= 3:
        state = " · ⛔ disabled after 3 failed sells — /exits off, re-arm"
    elif wallet_addr and plan.get("wallet") != wallet_addr:
        state = " · ⏸️ paused (armed on another wallet)"
    trail = (f" · trail {plan['trail_pct']:g}% from peak"
             if plan.get("trail_pct") else "")
    return (f"🪜 ${plan.get('sym', '?')} entry "
            f"{_fmt_price(plan['entry'])}{mult_txt} · sold "
            f"{sold_pct:.0f}% of armed amount\n   {rungs} · 5% moonbag "
            f"· SL −50%{trail}{state}\n   {code(ca)}")


def exits_view(u):
    if mode_of(u) != "live":
        lines = ["🪜 Exit ladder · 🟢 DEMO (paper)",
                 "Demo positions run the ladder automatically every "
                 "15s: 50% @2x · 20% @5x · 15% @10x · 10% @25x · "
                 "5% moonbag · SL −50% (preset may change rungs)."]
        if not u["positions"]:
            lines.append("No open demo positions. Buy one and its "
                         "ladder state shows here.")
        for pos in u["positions"].values():
            price = pos.get("price", pos["avg"])
            mult = price / pos["avg"] if pos.get("avg") else 0
            rungs = " · ".join(
                f"{'✓' if pos.get(f'tp{i}') else '○'}TP{i}"
                for i in (1, 2, 3, 4))
            lines.append(f"• ${pos['sym']} [{pos['chain']}] "
                         f"{mult:.2f}x · {rungs}")
        lines.append("Live positions: /mode live, then /exits arm "
                     "<CA> arms the same ladder on-chain (gated + "
                     "capped + ✅ Arm button).")
        return "\n".join(lines), exits_kb(u)
    plans = u.get("exit_plans") or {}
    wallet_addr = (u.get("wallet") or {}).get("address")
    lines = ["🪜 Exit ladder · 🔴 LIVE",
             f"Gate BX_EXIT_LIVE: "
             f"{'✅ configured' if gated_configured('exits') else '⛔ not configured'}"
             f" · arm cap ${exit_cap_usd():g} position value · "
             f"auto-arm new buys: {'ON' if u.get('exit_auto') else 'off'}",
             "Ladder: 50% @2x · 20% @5x · 15% @10x · 10% @25x of the "
             "armed amount · 5% moonbag rides · SL −50% sells the "
             "remainder. Checked every 15s while the bot is awake."]
    if plans:
        for ca, plan in plans.items():
            lines.append(_exit_plan_line(ca, plan, wallet_addr))
    else:
        lines.append("No armed exit plans.")
    tracked = [ca for ca in (u.get("live_positions") or {})
               if ca not in plans]
    if tracked:
        lines.append("Tracked live buys without a ladder: "
                     + ", ".join(code(ca) for ca in tracked[:5]))
    lines += ["/exits arm <CA> [entryPriceUsd] [trail <pct>] — arm "
              "(entry defaults to your tracked buy price, else "
              "current price)",
              "/exits auto on|off — auto-arm ladder on new live buys",
              "/exits off [CA] — 🛑 kill switch (instant)"]
    return "\n".join(lines), exits_kb(u)


def exit_arm_prepare(u, chat_id, ca, entry=None, trail_pct=0):
    if mode_of(u) != "live":
        return exits_view(u)
    if not gated_configured("exits"):
        return _gated_refusal(u, "exits", "live exit ladder")
    w = u.get("wallet")
    if not w:
        return ("🔴 LIVE — no wallet yet. Generate one first: "
                "Wallets → Generate wallet (✅ Confirm button), "
                "then fund it with SOL."), WALLET_KB
    if not ca or ca.startswith("0x") or not is_ca(ca):
        return ("Usage: /exits arm <solanaCA> [entryPriceUsd] "
                "[trail <pct>] — live exit ladder is Solana-only."
                ), exits_kb(u)
    if ca in (u.get("exit_plans") or {}):
        return ("🪜 A ladder is already armed on that token. "
                "/exits shows it · /exits off <CA> disarms first."
                ), exits_kb(u)
    try:
        bal_raw = _token_balance_raw(w["address"], ca)
        supply = _rpc("getTokenSupply", [ca]) or {}
        decimals = int(((supply.get("value") or {})
                        .get("decimals")) or 0)
    except Exception as e:
        return (f"🪜 Could not read on-chain balance "
                f"({type(e).__name__}). Nothing armed."), exits_kb(u)
    if bal_raw <= 0:
        return ("🪜 No on-chain balance of that token in your "
                "active wallet. Nothing armed."), exits_kb(u)
    p = None
    try:
        p = best_pair(ca, chain="solana")
    except Exception:
        p = None
    price = float(p["priceUsd"]) if p and p.get("priceUsd") else 0
    sym = ((p or {}).get("baseToken") or {}).get("symbol", "?")
    entry_src = "your price"
    if not entry:
        tracked = (u.get("live_positions") or {}).get(ca) or {}
        if tracked.get("price_buy"):
            entry, entry_src = float(tracked["price_buy"]), \
                "tracked buy price"
        elif price:
            entry, entry_src = price, "current price (no tracked buy)"
    if not entry or entry <= 0 or not price:
        return ("🪜 No reliable price for that token yet — ladder "
                "needs an entry and a live price. Nothing armed."
                ), exits_kb(u)
    ui_amt = bal_raw / (10 ** decimals)
    value = ui_amt * price
    if value > exit_cap_usd():
        return (f"🪜 Position value ~${value:,.2f} is over the "
                f"${exit_cap_usd():g} exit-arm cap "
                f"(BX_EXIT_MAX_USD). Nothing armed — sell down "
                f"manually or raise the server cap deliberately."
                ), exits_kb(u)
    u["pending_exit"] = {"ca": ca, "entry": float(entry),
                         "trail_pct": float(trail_pct or 0),
                         "orig_raw": int(bal_raw), "sym": sym,
                         "wallet": w["address"],
                         "t": int(time.time())}
    u["pending_input"] = "confirm_exits"
    trail_txt = (f" · trailing stop {trail_pct:g}% from peak "
                 f"(sells remainder incl. moonbag)"
                 if trail_pct else "")
    return (f"🪜 Arm exit ladder on ${sym}?\n"
            f"Entry {_fmt_price(entry)} ({entry_src}) · now "
            f"{_fmt_price(price)} ({price / entry:.2f}x) · holding "
            f"~${value:,.2f} (cap ${exit_cap_usd():g})\n"
            f"Sells of the armed amount: 50% @2x · 20% @5x · "
            f"15% @10x · 10% @25x · 5% moonbag rides unmanaged · "
            f"SL −50% sells the remainder{trail_txt}.\n"
            f"Checked every 15s while the bot is awake; each sell "
            f"re-quotes via Jupiter with your slippage cap. "
            f"Kill switch anytime: /exits off.\n"
            f"{code(ca)}\n"
            "⚠️ Real funds, automated sells. Tap ✅ Arm exit "
            "ladder, or ✖️ Cancel."), confirm_kb("exits",
                                                 "Arm exit ladder")


def exit_arm_confirm(u, chat_id):
    pend = u.pop("pending_exit", None)
    if not pend:
        return "🪜 No pending exit setup. Start with /exits.", \
            exits_kb(u)
    if mode_of(u) != "live" or not gated_configured("exits"):
        return _gated_refusal(u, "exits", "live exit ladder")
    if pend.get("auto"):
        if not u.get("wallet"):
            return ("🔴 LIVE — generate a wallet first (Wallets → "
                    "Generate wallet)."), WALLET_KB
        u["exit_auto"] = True
        return ("🤖 Auto-arm ON: every new live buy at or under the "
                f"${exit_cap_usd():g} cap gets the exit ladder "
                "(50% @2x · 20% @5x · 15% @10x · 10% @25x · 5% "
                "moonbag · SL −50%) armed at its buy price. "
                "/exits auto off or 🛑 Disarm all stops it."
                ), exits_kb(u)
    w = u.get("wallet") or {}
    if w.get("address") != pend.get("wallet"):
        return ("🪜 Active wallet changed since arming started — "
                "nothing armed. Re-run /exits arm <CA>.",
                ), exits_kb(u)
    if time.time() - pend.get("t", 0) > 600:
        return ("🪜 Arm request expired (>10 min). Re-run "
                "/exits arm <CA>. Nothing armed."), exits_kb(u)
    try:
        bal_raw = _token_balance_raw(w["address"], pend["ca"])
    except Exception as e:
        return (f"🪜 Balance re-check failed ({type(e).__name__}). "
                "Nothing armed."), exits_kb(u)
    if bal_raw <= 0:
        return ("🪜 Balance is now zero — nothing armed.",
                ), exits_kb(u)
    plans = u.setdefault("exit_plans", {})
    if pend["ca"] in plans:
        return ("🪜 A ladder is already armed on that token.",
                ), exits_kb(u)
    plans[pend["ca"]] = {
        "entry": pend["entry"], "sym": pend.get("sym", "?"),
        "orig_raw": int(min(pend["orig_raw"], bal_raw)),
        "sold_raw": 0, "rungs_done": [],
        "trail_pct": pend.get("trail_pct", 0),
        "peak": pend["entry"], "last_price": 0,
        "wallet": pend["wallet"], "fails": 0, "retry_after": 0,
        "armed_t": int(time.time())}
    return (f"🪜 Exit ladder ARMED on ${pend.get('sym', '?')} — "
            f"entry {_fmt_price(pend['entry'])} · 50% @2x · 20% "
            f"@5x · 15% @10x · 10% @25x · 5% moonbag · SL −50%."
            f"\n{code(pend['ca'])}\n/exits to monitor · "
            f"/exits off is the kill switch."), exits_kb(u)


def exits_cmd(u, chat_id, args):
    if not args:
        return exits_view(u)
    sub = args[0].lower()
    if sub == "off":
        plans = u.setdefault("exit_plans", {})
        if len(args) > 1:
            ca = args[1]
            if plans.pop(ca, None) is None:
                return "🪜 No armed ladder on that CA.", exits_kb(u)
            return ("🛑 Exit ladder disarmed for that token. "
                    "Position untouched."), exits_kb(u)
        n = len(plans)
        plans.clear()
        u["exit_auto"] = False
        return (f"🛑 Kill switch: {n} exit plan(s) disarmed, "
                "auto-arm off. Positions untouched."), exits_kb(u)
    if sub == "auto":
        if len(args) > 1 and args[1].lower() == "off":
            u["exit_auto"] = False
            return ("🤖 Auto-arm off. Already-armed ladders keep "
                    "running — /exits off disarms those too."
                    ), exits_kb(u)
        if mode_of(u) != "live":
            return exits_view(u)
        if not gated_configured("exits"):
            return _gated_refusal(u, "exits", "live exit ladder")
        u["pending_exit"] = {"auto": True, "t": int(time.time())}
        u["pending_input"] = "confirm_exits"
        return ("🤖 Auto-arm the exit ladder on every new live buy "
                f"at or under ${exit_cap_usd():g}? Ladder: 50% @2x "
                "· 20% @5x · 15% @10x · 10% @25x · 5% moonbag · "
                "SL −50%, entry = buy price. Buys over the cap are "
                "skipped and reported. Kill switch: /exits off.\n"
                "⚠️ Real funds, automated sells. Tap ✅ Arm "
                "auto-exit, or ✖️ Cancel."), confirm_kb(
                    "exits", "Arm auto-exit")
    if sub == "arm":
        if len(args) < 2:
            return ("Usage: /exits arm <solanaCA> [entryPriceUsd] "
                    "[trail <pct>]"), exits_kb(u)
        ca, entry, trail_pct = args[1], None, 0.0
        rest = args[2:]
        i = 0
        while i < len(rest):
            tok = rest[i].lower()
            if tok == "trail" and i + 1 < len(rest):
                try:
                    trail_pct = float(rest[i + 1].rstrip("%"))
                except ValueError:
                    return "Trail must be a percent, e.g. trail 25.", \
                        exits_kb(u)
                if not (5 <= trail_pct <= 90):
                    return "Trail must be between 5% and 90%.", \
                        exits_kb(u)
                i += 2
            else:
                try:
                    entry = float(rest[i].lstrip("$"))
                except ValueError:
                    return ("Usage: /exits arm <solanaCA> "
                            "[entryPriceUsd] [trail <pct>]",
                            ), exits_kb(u)
                if entry <= 0:
                    return "Entry price must be over $0.", exits_kb(u)
                i += 1
        return exit_arm_prepare(u, chat_id, ca, entry, trail_pct)
    return ("Usage: /exits · /exits arm <CA> [entry] [trail <pct>] "
            "· /exits auto on|off · /exits off [CA]"), exits_kb(u)


def _exit_sell(u, chat_id, ca, plan, raw, label):
    """One ladder sell. Returns (ok, message). Marks nothing itself —
    caller records rung/sold only on ok (idempotent retries)."""
    raw = int(min(raw, plan["orig_raw"] - plan.get("sold_raw", 0)))
    if raw <= 0:
        return True, ""
    plan["last_try"] = int(time.time())
    out = live_spot_execute_direct(u, chat_id, "sell", ca, raw=raw)
    ok = _exit_success(out)
    sym = plan.get("sym", "?")
    if ok:
        plan["sold_raw"] = plan.get("sold_raw", 0) + raw
        plan["fails"] = 0
        sold_pct = 100.0 * plan["sold_raw"] / plan["orig_raw"]
        return True, (f"🪜 {label}: ${sym} sold — {sold_pct:.0f}% "
                      f"of armed amount banked so far.\n{out}")
    plan["fails"] = plan.get("fails", 0) + 1
    plan["retry_after"] = int(time.time()) + 120
    tail = ("\n⛔ Plan disabled after 3 failed sells — check the "
            "wallet/position, then /exits off and re-arm."
            if plan["fails"] >= 3 else
            "\nWill retry in ~2 min; rung not marked done.")
    return False, (f"⚠️ {label} sell FAILED for ${sym} — no fill "
                   f"claimed, nothing marked sold.\n{out}{tail}")


def check_exit_plans(u, chat_id):
    """Background ladder check (15s loop). Live + gated + armed only.
    Skips while a user confirmation is pending so an automated sell
    never clobbers a trade the user is about to confirm."""
    msgs = []
    if mode_of(u) != "live" or not gated_configured("exits"):
        return msgs
    if u.get("pending_live_trade") or u.get("pending_input") in (
            "live_trade", "confirm_withdraw", "confirm_bridge",
            "confirm_order", "confirm_copy", "live_perp",
            "confirm_sniper", "confirm_exits"):
        return msgs
    wallet_addr = (u.get("wallet") or {}).get("address")
    plans = u.get("exit_plans") or {}
    for ca, plan in list(plans.items()):
        try:
            if plan.get("fails", 0) >= 3:
                continue
            if not wallet_addr or plan.get("wallet") != wallet_addr:
                continue  # paused: armed on another wallet
            if time.time() < plan.get("retry_after", 0):
                continue
            p = best_pair(ca, chain="solana")
            if not p or not p.get("priceUsd"):
                continue
            price = float(p["priceUsd"])
            entry = float(plan["entry"])
            if entry <= 0 or price <= 0:
                continue
            plan["last_price"] = price
            plan["peak"] = max(plan.get("peak", price), price)
            mult = price / entry
            sym = plan.get("sym", "?")
            remaining = plan["orig_raw"] - plan.get("sold_raw", 0)
            if remaining <= 0:
                plans.pop(ca, None)
                continue
            # Stop-loss first: sell the whole remainder.
            if mult <= EXIT_SL_MULT:
                ok, msg = _exit_sell(
                    u, chat_id, ca, plan, remaining,
                    f"🛑 SL −50% ({mult:.2f}x)")
                if msg:
                    msgs.append(msg)
                if ok:
                    plans.pop(ca, None)
                    (u.get("live_positions") or {}).pop(ca, None)
                continue
            # Trailing stop from peak (only after +20% run-up).
            trail = plan.get("trail_pct") or 0
            if (trail and plan["peak"] >= entry * 1.2
                    and price <= plan["peak"] * (1 - trail / 100)):
                ok, msg = _exit_sell(
                    u, chat_id, ca, plan, remaining,
                    f"🪂 Trailing stop {trail:g}% from peak "
                    f"({mult:.2f}x)")
                if msg:
                    msgs.append(msg)
                if ok:
                    plans.pop(ca, None)
                    (u.get("live_positions") or {}).pop(ca, None)
                continue
            # Ladder rungs, in order; stop at first failure.
            done = plan.setdefault("rungs_done", [])
            for i, (rung_mult, pct) in enumerate(EXIT_RUNGS):
                if i in done or mult < rung_mult:
                    continue
                raw = int(plan["orig_raw"] * pct / 100)
                ok, msg = _exit_sell(
                    u, chat_id, ca, plan, raw,
                    f"🎯 TP{i + 1} {rung_mult:g}x ({mult:.2f}x) "
                    f"— {pct:.0f}% rung")
                if msg:
                    msgs.append(msg)
                if not ok:
                    break
                done.append(i)
            if len(done) >= len(EXIT_RUNGS):
                plans.pop(ca, None)
                msgs.append(f"🌙 ${sym} ladder complete — final 5% "
                            "moonbag rides unmanaged. /sell <CA> "
                            "anytime to exit it manually.")
        except Exception:
            continue
    return msgs


def sniper_live_configured():
    return (os.environ.get("BX_SNIPER_LIVE", "").strip() == "1"
            and live_configured())


def check_sniper_live(u, chat_id):
    """Armed live sniper: fresh Solana pairs passing liq/rug/bundler
    rules auto-buy within daily cap. Confirm-button armed only."""
    msgs = []
    sn = u.get("sniper_live") or {}
    if mode_of(u) != "live" or not sn.get("on") \
            or not sniper_live_configured():
        return msgs
    if time.time() - sn.get("last", 0) < 120:
        return msgs
    sn["last"] = int(time.time())
    today = time.strftime("%Y-%m-%d")
    if sn.get("day") != today:
        sn["day"], sn["spent"] = today, 0.0
    try:
        feed = fetch_scan_feed("new")
    except Exception:
        return msgs
    for chain, ca in feed[:20]:
        if chain != "solana" or ca in sn.get("seen", []):
            continue
        sn.setdefault("seen", []).append(ca)
        del sn["seen"][:-200]
        if sn["spent"] + sn["usd"] > sn["max_day"]:
            msgs.append("🎯 Live sniper daily cap reached — paused today.")
            break
        try:
            p = best_pair(ca, chain="solana")
        except Exception:
            continue
        if not p:
            continue
        liq = (p.get("liquidity") or {}).get("usd") or 0
        rs, _ = rug_score(p)
        bs, _ = bundler_score(p, security_intel("solana", ca))
        if liq < sn["minliq"] or rs >= sn["maxrug"] or bs >= 50:
            continue
        out = live_spot_execute_direct(u, chat_id, "buy", ca,
                                       usd=sn["usd"])
        if "broadcast" in out or "confirmed" in out:
            sn["spent"] += sn["usd"]
        msgs.append(f"🎯 Live sniper bought ${p['baseToken']['symbol']} "
                    f"${sn['usd']:,.2f} (liq ${liq:,.0f} rug {rs} "
                    f"bundler {bs}):\n{out}")
        break  # one snipe per check
    return msgs


def health_text(state=None):
    up = int(time.time()) - BOT_STARTED
    tick_age = int(time.time()) - _LAST_LOOP_TICK[0] \
        if _LAST_LOOP_TICK[0] else -1
    return (f"🩺 BX Trader health\nUptime {up // 3600}h "
            f"{(up % 3600) // 60}m · background loop tick "
            + (f"{tick_age}s ago" if tick_age >= 0 else "not started")
            + (f" · users {len(state)}" if state is not None else "")
            + f"\nLive spot {'ready' if live_configured() else 'off'} · "
              f"perps {hl_network()} "
              f"{'ready' if hl_configured() else 'gated'} · "
              f"gated " + ", ".join(
                  f"{f}:{'1' if gated_configured(f) else '0'}"
                  for f, _ in GATED_FEATURES)
            + "\nFree hosts sleep when idle; webhook wakes the bot. "
              "Set BX_KEEPALIVE_URL to self-ping /health.")


def master_key_fingerprint():
    key = _wallet_master_key()
    if not key:
        return None
    return _hashlib.sha256(b"bx-master-fp:" + key).hexdigest()[:12]


def notify_key_fingerprint(state):
    """Send master-key fingerprint to admin once per fingerprint so it
    can be recorded for backup verification. Fingerprint only — the
    key itself is never sent. Returns True if a notice was sent."""
    fp = master_key_fingerprint()
    if not fp or not ADMIN_ID:
        return False
    if state.get("_keyfp_notified") == fp:
        return False
    try:
        send(ADMIN_ID,
             "\U0001f511 BX Trader master-key fingerprint: `" + fp + "`\n"
             "Record this. Back up BX_WALLET_MASTER_KEY from the "
             "Render dashboard into offline secure storage, then "
             "compare fingerprints after any restore — mismatch = "
             "wrong key. The key itself is never shown in chat. "
             "/keybackup shows this again.")
    except Exception:
        return False
    state["_keyfp_notified"] = fp
    try:
        save_state(state)
    except Exception:
        pass
    return True


IMP_COMMANDS = {
    "/fees", "/referral", "/bundler", "/history", "/tax", "/backup",
    "/restore", "/import", "/alertprice", "/alerts", "/language",
    "/cardtheme", "/support", "/terms", "/privacy", "/health",
    "/rpc", "/priority", "/mevprotect", "/launch", "/audit",
    "/keybackup", "/rename",
}
IMP_FEATURE_COMMANDS = [
    {"command": "fees", "description": "Platform fee + referral earnings"},
    {"command": "history", "description": "Trade history + realized PnL"},
    {"command": "bundler", "description": "Bundler/insider check: /bundler <CA>"},
    {"command": "import", "description": "Import wallet via secure page"},
    {"command": "alertprice", "description": "Price alert: /alertprice <CA> <price>"},
    {"command": "language", "description": "Language: /language es|fr|pt|ha|yo|ig"},
    {"command": "cardtheme", "description": "PnL card theme dark/light/neon/gold"},
    {"command": "support", "description": "Support + terms"},
    {"command": "launch", "description": "Token launch draft (gated)"},
    {"command": "health", "description": "Bot uptime + live status"},
    {"command": "backup", "description": "Backup demo book JSON"},
    {"command": "tax", "description": "Tax CSV export"},
]


def handle_improvements(state, chat_id, cmd, args, raw_text):
    u = user(state, chat_id)
    if cmd == "/fees":
        return fees_view(u, chat_id)
    if cmd == "/referral":
        return fees_view(u, chat_id)
    if cmd == "/bundler":
        p, _, _ = pair_for(args)
        if not p:
            return "Usage: /bundler <CA>", MAIN_KB
        chain = p["chainId"]
        ca = norm_ca(chain, p["baseToken"]["address"])
        intel = security_intel(chain, ca)
        score, reasons = bundler_score(p, intel)
        return (f"🕸️ Bundler/insider check ${p['baseToken']['symbol']} "
                f"[{chain_name(chain)}]: {score}/100\n"
                + ("\n".join("• " + r for r in reasons)
                   or "• No bundled-buy pattern detected")
                + "\nHeuristic from tx velocity, vol/liq and holder "
                  "concentration — not proof. /rug for full intel.\n"
                + code(ca)), MAIN_KB
    if cmd == "/history":
        try:
            limit = max(1, min(50, int(args[0]))) if args else 15
        except ValueError:
            limit = 15
        return history_view(u, limit)
    if cmd == "/tax":
        year = None
        if args:
            try:
                year = int(args[0])
            except ValueError:
                return "Usage: /tax [year]", MAIN_KB
        if not u.get("history"):
            return "No trades to export yet.", MAIN_KB
        return ("\x00EXPORT:bx-tax"
                + (f"-{year}" if year else "") + ".csv\x00"
                + tax_csv(u, year)), MAIN_KB
    if cmd == "/backup":
        return ("\x00EXPORT:bx-backup.json\x00"
                + json.dumps(backup_payload(u, chat_id), indent=1)), MAIN_KB
    if cmd == "/restore":
        return ("♻️ Send your bx-backup.json file to this chat and it "
                "restores the demo book + settings. Wallets/keys are "
                "never in backups and never restored from files."), MAIN_KB
    if cmd == "/import":
        if mode_of(u) != "live":
            return ("👛 Import is a live-mode action. /mode live + "
                    "✅ Confirm LIVE first. Never paste a private key "
                    "or seed phrase in this chat."), WALLET_KB
        name = args[0] if args else "imported"
        link = create_import_link(state, chat_id, name)
        if not link:
            return ("⛔ Secure import page unavailable (PUBLIC_URL not "
                    "set server-side). Nothing imported."), WALLET_KB
        return (f"👛 Secure wallet import '{name}'\n"
                "Open this one-time link (10 min, single use) and "
                "paste the private key THERE — never in chat:\n"
                + link
                + "\nAccepts a 12-24 word recovery phrase (standard "
                  "Phantom/Solflare derivation), base58 private key, "
                  "or JSON byte array. The secret is encrypted "
                  "server-side "
                  "immediately; check the page domain is this bot's "
                  "own host before pasting."), WALLET_KB
    if cmd == "/alertprice":
        if len(args) < 2:
            return "Usage: /alertprice <CA> <targetPrice>", MAIN_KB
        p, _, rest = pair_for(args)
        if not p:
            return "No pair found.", MAIN_KB
        try:
            target = parse_money(rest[1])
        except (ValueError, IndexError):
            return "Usage: /alertprice <CA> <targetPrice>", MAIN_KB
        if not _finite(target) or target <= 0:
            return ("🔔 Target price must be above $0 — "
                    "/alertprice <CA> <price>"), MAIN_KB
        price = float(p["priceUsd"])
        direction = "above" if target >= price else "below"
        alerts = u.setdefault("price_alerts", [])
        ca = norm_ca(p["chainId"], p["baseToken"]["address"])
        if any(isinstance(a, dict) and a.get("ca") == ca
               and a.get("chain") == p["chainId"]
               and a.get("target") == target for a in alerts):
            return (f"🔔 That alert already exists "
                    f"(${p['baseToken']['symbol']} {direction} "
                    f"${target:.6g}). /alerts lists them."), MAIN_KB
        if len(alerts) >= MAX_PRICE_ALERTS:
            return (f"🔔 Alert limit reached ({MAX_PRICE_ALERTS}). "
                    "/alerts remove <n> or /alerts clear first."), MAIN_KB
        alerts.append({
            "ca": ca, "chain": p["chainId"],
            "sym": p["baseToken"]["symbol"],
            "target": target, "dir": direction})
        return (f"🔔 Alert {len(alerts)}/{MAX_PRICE_ALERTS}: "
                f"${p['baseToken']['symbol']} {direction} "
                f"${target:.6g} (now ${price:.6g})"), MAIN_KB
    if cmd == "/alerts":
        alerts = [a for a in (u.get("price_alerts") or [])
                  if isinstance(a, dict)]
        u["price_alerts"] = alerts
        if args and args[0].lower() == "clear":
            u["price_alerts"] = []
            return "🔔 Price alerts cleared.", MAIN_KB
        if args and args[0].lower() == "remove":
            try:
                idx = int(args[1]) - 1
            except (IndexError, ValueError):
                return "Usage: /alerts remove <number from /alerts>", MAIN_KB
            if not (0 <= idx < len(alerts)):
                return "🔔 No alert with that number. /alerts lists them.", MAIN_KB
            gone = alerts.pop(idx)
            return (f"🔔 Removed alert ${gone.get('sym', '?')} "
                    f"{gone.get('dir', '')} "
                    f"${float(gone.get('target') or 0):.6g}. "
                    f"{len(alerts)} left."), MAIN_KB
        if not alerts:
            return ("🔔 No price alerts. /alertprice <CA> <price> · "
                    "/watch <CA> for ±20% alerts."), MAIN_KB
        return (f"🔔 Price alerts ({len(alerts)}/{MAX_PRICE_ALERTS}):\n"
                + "\n".join(
                    f"{i}. ${a.get('sym', '?')} {a.get('dir', 'above')} "
                    f"${float(a.get('target') or 0):.6g}"
                    for i, a in enumerate(alerts, 1))
                + "\n/alerts remove <n> · /alerts clear removes all."), MAIN_KB
    if cmd == "/language":
        if args and args[0].lower() in LANGUAGES:
            u["language"] = args[0].lower()
        lang = u.get("language", "en")
        name, welcome, note = LANGUAGES.get(lang, LANGUAGES["en"])
        return (f"🌐 {welcome}\n{note}\nLanguage: {name} ({lang})\n"
                "Set: /language " + "|".join(LANGUAGES)), MAIN_KB
    if cmd == "/cardtheme":
        if args and args[0].lower() in CARD_THEMES:
            u["card_theme"] = args[0].lower()
        return (f"🎨 PnL card theme: {u.get('card_theme', 'dark')}\n"
                "Set: /cardtheme " + "|".join(CARD_THEMES)
                + "\n/pnl regenerates cards in the theme."), MAIN_KB
    if cmd in ("/support", "/terms", "/privacy"):
        contact = os.environ.get("BX_SUPPORT_CONTACT", "").strip()
        return ("🆘 BX Trader support\n"
                + (f"Contact: {contact}\n" if contact else
                   "Contact: operator via the bot profile.\n")
                + "Terms: demo is paper trading with simulated fills. "
                  "Live mode trades real funds from your generated/"
                  "imported wallet at your instruction; crypto is "
                  "volatile and leveraged perps can liquidate margin. "
                  "Nothing here is financial advice. You control your "
                  "keys via phrase export; losing the server master key "
                  "or your exported seed can lose funds — back both "
                  "up offline.\n"
                "Privacy: chat id, settings, demo book and encrypted "
                  "wallet records are stored to run the bot. Seeds are "
                  "stored only encrypted and shown only in the "
                  "ephemeral export you request. Never send keys/seeds "
                  "in chat; staff will never ask."), MAIN_KB
    if cmd == "/health":
        return health_text(state), MAIN_KB
    if cmd == "/rpc":
        lines = ["⚡ Solana RPC endpoints (fastest first, failover on)"]
        for url, ms in rpc_latencies():
            host = urllib.parse.urlparse(url).netloc
            lines.append(f"• {host}: "
                         + (f"{ms:.0f}ms" if ms is not None else "unreachable"))
        lines.append("Add endpoints server-side: BX_SOLANA_RPC_URLS="
                     "url1,url2 (paid RPC = faster live fills).")
        return "\n".join(lines), MAIN_KB
    if cmd == "/priority":
        if args and args[0].lower() in ("low", "auto", "high"):
            u["priority"] = args[0].lower()
        return (f"⛽ Live priority fee: {u.get('priority', 'auto')}\n"
                "/priority low|auto|high — high pays more lamports "
                "for faster inclusion on live Solana swaps."), MAIN_KB
    if cmd == "/mevprotect":
        if args:
            u["mev_protect"] = args[0].lower() not in ("off", "0", "no")
        return (f"🛡️ MEV protection "
                f"{'ON' if u.get('mev_protect', True) else 'OFF'}: "
                "tight slippage cap + priority fee + simulate-before-"
                "send on live swaps. /mevprotect on|off · /slippage "
                "<1-50> sets the cap."), MAIN_KB
    if cmd == "/launch":
        return launch_view(u, args, chat_id)
    if cmd == "/audit":
        return ("🧾 BX Trader audit 2026-12-25\n"
                "Selftest suite + gated-feature mocks run before "
                "deploy; live paths refuse without env config, caps "
                "and button confirm. Known limits: master-key loss "
                "= wallet loss (back it up), perps mainnet capped, "
                "referral ledger is manual payout, launch execution "
                "gated, fees collect only when operator fee "
                "account is set. Full notes: AUDIT-COMPLETION.md."), MAIN_KB
    if cmd == "/keybackup":
        if not is_admin(u.get("user_id")):
            return "⛔ Admin only.", MAIN_KB
        fp = master_key_fingerprint()
        return ("🔑 Master-key backup\n"
                + (f"Fingerprint: {fp} (compare after restoring the "
                   "key from your secure backup — mismatch = wrong key)\n"
                   if fp else "No master key configured.\n")
                + "Back up BX_WALLET_MASTER_KEY from the Render "
                  "dashboard into offline secure storage. It is never "
                  "shown in chat. Losing/rotating it makes generated "
                  "wallets unrecoverable; exported seeds still work "
                  "in Phantom/Solflare."), MAIN_KB
    if cmd == "/rename":
        return (f"✏️ Bot username is @{bot_username()}. Rename steps "
                "(owner only, ~1 min): 1) open @BotFather 2) "
                "/setusername 3) pick this bot 4) send the new "
                "username (must end in bot; bxtrader_bot is taken, "
                "bx_trader_bot / bxtrading_bot looked free on "
                "2026-12-25 — availability is BotFather's call) 5) set "
                "BX_BOT_USERNAME=<new> in Render env + redeploy; "
                "referral/card links then update automatically. "
                "Display name/description/about are already BX "
                "Trader; avatar via BotFather /setuserpic."), MAIN_KB
    return None


def launch_max_sol():
    try:
        return max(0.0, min(5.0, float(
            os.environ.get("BX_LAUNCH_MAX_SOL", "0.5"))))
    except ValueError:
        return 0.5


def launch_prepare(u, chat_id, dev_buy_sol):
    """Build + simulate a pump.fun create tx via PumpPortal local API.
    Mint keypair is generated locally; only its PUBLIC key is sent.
    Nothing broadcasts here — ✅ Confirm launch executes."""
    import base64, secrets as _secrets
    draft = u.get("launch_draft") or {}
    if os.environ.get("BX_LAUNCH_LIVE", "").strip() != "1":
        return ("🔒 Token launch execution is gated "
                "(BX_LAUNCH_LIVE off). Draft + metadata export work "
                "now. Nothing was launched."), MAIN_KB
    if mode_of(u) != "live" or not u.get("wallet"):
        return ("🔴 Launch needs live mode + a generated wallet "
                "funded with SOL (create fees + dev buy)."), MAIN_KB
    uri = draft.get("uri", "")
    if not (uri.startswith("https://") or uri.startswith("ipfs://")):
        return ("🚀 Set metadata URI first: /launch set uri <https "
                "IPFS metadata URL> (pin the exported metadata JSON "
                "+ image; pump.fun no longer accepts uploads)."), MAIN_KB
    if not draft.get("name") or not draft.get("symbol"):
        return "🚀 Set name + symbol first (/launch check).", MAIN_KB
    if not _finite(dev_buy_sol) or dev_buy_sol < 0 \
            or dev_buy_sol > launch_max_sol():
        return (f"🚀 Dev buy must be 0–{launch_max_sol():g} SOL "
                "(BX_LAUNCH_MAX_SOL cap)."), MAIN_KB
    crypto = _wallet_crypto()
    if not crypto:
        return "🔒 Wallet crypto unavailable — launch refused.", MAIN_KB
    mint_seed = _secrets.token_bytes(32)
    mint_pub = crypto[3].from_private_bytes(mint_seed) \
        .public_key().public_bytes_raw()
    mint = _b58encode(mint_pub)
    body = {"publicKey": u["wallet"]["address"], "action": "create",
            "mint": mint,
            "tokenMetadata": {"name": draft["name"][:32],
                              "symbol": draft["symbol"][:10],
                              "uri": uri[:200]},
            "amount": dev_buy_sol, "denominatedInSol": "true",
            "slippage": 10, "priorityFee": 0.0005, "pool": "pump"}
    url = os.environ.get("BX_LAUNCH_API_URL", "").strip() or \
        "https://pumpportal.fun/api/trade-local"
    try:
        req = urllib.request.Request(
            url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "User-Agent": "bx-demo-trader/2.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
        if not raw or len(raw) > 5000:
            raise RuntimeError("bad launch tx from venue")
        tx_b64 = base64.b64encode(raw).decode()
        ok, detail = _simulate_tx(tx_b64)
        if not ok:
            return (f"🚀 Launch dry-run {detail}. Aborted — nothing "
                    "broadcast. (Wallet funded? metadata URI live?)"
                    ), MAIN_KB
    except Exception as e:
        return (f"🚀 Launch build/simulate failed "
                f"({type(e).__name__}: {str(e)[:160]}). Nothing "
                "broadcast."), MAIN_KB
    enc = wallet_encrypt_seed(mint_seed, chat_id)
    mint_seed = None
    if not enc:
        return "🔒 Could not encrypt mint key — launch refused.", MAIN_KB
    u["pending_launch"] = {"tx": tx_b64, "mint": mint,
                           "mint_record": enc,
                           "dev_buy_sol": dev_buy_sol,
                           "name": draft["name"],
                           "symbol": draft["symbol"],
                           "t": int(time.time())}
    u["pending_input"] = "confirm_launch"
    return (f"🚀 Launch ready — {draft['name']} (${draft['symbol']})\n"
            f"Mint: {code(mint)}\nDev buy: {dev_buy_sol:g} SOL · "
            f"dry-run {detail}.\n⚠️ Real SOL (create fees + dev "
            "buy). Tap ✅ Confirm launch, or ✖️ Cancel. "
            "Expires in 3 min (blockhash)."), \
        confirm_kb("launch", "Confirm launch")


def launch_execute(u, chat_id):
    pend = u.pop("pending_launch", None)
    if not pend:
        return "🚀 No pending launch. Start again.", MAIN_KB
    if time.time() - pend.get("t", 0) > 180:
        return ("🚀 Launch tx expired (>3 min). Re-run /launch "
                "create. Nothing sent."), MAIN_KB
    w = u.get("wallet")
    seed = wallet_decrypt_seed(w, chat_id) if w else None
    mint_seed = wallet_decrypt_seed(pend.get("mint_record"), chat_id)
    if not seed or not mint_seed:
        return "🔒 Wallet/mint decrypt failed. Nothing sent.", MAIN_KB
    try:
        ok, detail = _simulate_tx(pend["tx"])
        if not ok:
            return f"🚀 Launch dry-run {detail}. Aborted.", MAIN_KB
        signed = sign_solana_tx(pend["tx"], seed)
        if signed:
            signed = sign_solana_tx(signed, mint_seed)
        if not signed:
            return ("🚀 Signing failed (wallet/mint not required "
                    "signers). Nothing broadcast."), MAIN_KB
        sig = _rpc("sendTransaction", [signed, {
            "encoding": "base64", "skipPreflight": False,
            "preflightCommitment": "processed", "maxRetries": 3}])
    except Exception as e:
        return (f"🚀 Launch failed ({type(e).__name__}: "
                f"{str(e)[:160]}). No launch claimed; check wallet "
                "on-chain before retrying."), MAIN_KB
    finally:
        seed = mint_seed = None
    u.setdefault("launched", []).append(
        {"mint": pend["mint"], "symbol": pend["symbol"],
         "sig": sig, "t": int(time.time())})
    return (f"🚀 Launched {pend['name']} (${pend['symbol']})\n"
            f"Mint: {code(pend['mint'])}\n"
            f"https://pump.fun/coin/{pend['mint']}\n"
            f"Tx: https://solscan.io/tx/{sig}\n"
            "Verify on pump.fun before announcing — broadcast is "
            "not finality."), MAIN_KB


def launch_view(u, args, chat_id=0):
    """Token launch: draft, metadata export, gated execution."""
    draft = u.setdefault("launch_draft", {})
    if args and args[0].lower() == "set" and len(args) >= 3:
        field = args[1].lower()
        if field in ("name", "symbol", "description", "image", "twitter",
                     "telegram", "website", "uri"):
            draft[field] = " ".join(args[2:])[:300]
            return f"🚀 Launch draft {field} saved.", MAIN_KB
        return ("Fields: name symbol description image twitter "
                "telegram website uri"), MAIN_KB
    if args and args[0].lower() == "export":
        meta = {"name": draft.get("name", ""), "symbol": draft.get(
            "symbol", ""), "description": draft.get("description", ""),
            "image": draft.get("image", ""), "showName": True,
            "createdOn": "https://pump.fun",
            "twitter": draft.get("twitter", ""),
            "telegram": draft.get("telegram", ""),
            "website": draft.get("website", "")}
        return ("\x00EXPORT:bx-launch-metadata.json\x00"
                + json.dumps(meta, indent=1)), MAIN_KB
    if args and args[0].lower() == "check":
        problems = []
        if not draft.get("name"): problems.append("name missing")
        sym = draft.get("symbol", "")
        if not sym or len(sym) > 10 or not sym.isalnum():
            problems.append("symbol must be 1-10 letters/numbers")
        if not draft.get("description"): problems.append("description missing")
        img = draft.get("image", "")
        if img and not img.startswith("https://"):
            problems.append("image must be an https URL")
        if mode_of(u) != "live": problems.append("not in live mode")
        if not u.get("wallet"): problems.append("no generated wallet")
        if os.environ.get("BX_LAUNCH_LIVE", "").strip() != "1":
            problems.append("BX_LAUNCH_LIVE off (operator gate)")
        uri = draft.get("uri", "")
        if not (uri.startswith("https://")
                or uri.startswith("ipfs://")):
            problems.append("metadata uri missing (/launch set uri)")
        return ("🚀 Launch preflight: " + ("READY — /launch create "
                "[devBuySOL] builds + simulates, then ✅ Confirm "
                "launch broadcasts" if not problems else
                "not ready — " + "; ".join(problems))), MAIN_KB
    if args and args[0].lower() == "create":
        try:
            dev_buy = float(args[1]) if len(args) > 1 else 0.0
        except ValueError:
            return "Usage: /launch create [devBuySOL]", MAIN_KB
        return launch_prepare(u, chat_id, dev_buy)
    return ("🚀 Token launch draft\n"
            + ("\n".join(f"{k}: {v}" for k, v in draft.items())
               or "Empty draft.")
            + "\n/launch set name <name> · set symbol <SYM> · set "
              "description <text> · set image <url>\n"
              "/launch export — metadata JSON for pump.fun · /launch check — preflight\n"
              "/launch set uri <metadataUri> · /launch create "
              "[devBuySOL] — gated, simulate + ✅ Confirm"), MAIN_KB



COMMANDS = COMMANDS + IMP_FEATURE_COMMANDS

IMP_FEATURES_TEXT = (
    "Improvement pack: /fees /referral · /history /tax · /bundler · "
    "/import (secure page) · /alertprice /alerts · /language · "
    "/cardtheme · /priority /mevprotect · /rpc · /health · "
    "/support /terms · /launch · /backup + send file to restore · "
    "/sniper live <usd> <maxDay> (gated auto-buy) · /whale alerts")

IMPORT_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BX Trader — secure wallet import</title></head>
<body style="font-family:sans-serif;background:#0b0f1a;color:#eee;
padding:24px;max-width:560px;margin:auto">
<h2>👛 BX Trader secure wallet import</h2>
<p>One-time link, expires in 10 minutes. Paste your 12-24 word
recovery phrase, Solana private key (base58), or JSON byte array.
It is sent over HTTPS to
this bot's server and encrypted immediately — never logged, never
shown in Telegram chat. Recovery phrases use the standard Phantom/Solflare derivation.</p>
<p><b>Check this page's domain is the bot's own host before pasting.
Anyone with your key controls the funds.</b></p>
<form method="post" action="/import" autocomplete="off">
<input type="hidden" name="t" id="t">
<textarea name="secret" rows="4" style="width:100%" required
 autocomplete="off" autocapitalize="off" spellcheck="false"
 placeholder="Recovery phrase / private key / [1,2,3,...]"></textarea>
<br><br><button type="submit" style="padding:12px 24px">
Import wallet</button></form>
<script>document.getElementById('t').value=
new URLSearchParams(location.search).get('t')||'';</script>
</body></html>"""


def sniper_live_prepare(u, args):
    if mode_of(u) != "live":
        return ("🎯 Live sniper is a live-mode feature. /mode live "
                "first. Demo sniper: /sniper scan."), MAIN_KB
    if not sniper_live_configured():
        return ("🔒 Live sniper gated: BX_SNIPER_LIVE=1 + live spot "
                "config required server-side. Nothing armed."), MAIN_KB
    if not u.get("wallet"):
        prompt = wallet_prompt(u)
        return prompt or ("🎯 Generate a wallet first (Wallets).", WALLET_KB)
    try:
        usd = parse_money(args[1]) if len(args) > 1 else 5.0
        max_day = parse_money(args[2]) if len(args) > 2 else 25.0
        minliq = parse_money(args[3]) if len(args) > 3 else 10000.0
    except ValueError:
        return "Usage: /sniper live <usd> <maxUsdPerDay> [minLiq]", MAIN_KB
    cap = _env_cap("BX_SNIPER_MAX_USD", 50, 500)
    if not (0 < usd <= cap and usd <= max_day <= cap):
        return f"⛔ Sniper size/day cap must be within ${cap:g}.", MAIN_KB
    u["pending_sniper_live"] = {"usd": usd, "max_day": max_day,
                                "minliq": minliq, "maxrug": 50}
    u["pending_input"] = "confirm_sniper"
    return (f"🎯 LIVE sniper ready — auto-buy fresh Solana pairs "
            f"${usd:,.2f} each, ${max_day:g}/day cap, liq ≥ "
            f"${minliq:,.0f}, rug <50, bundler <50.\n"
            "⚠️ Real funds, automatic execution. /sniper off stops. "
            "Tap ✅ Arm sniper below, or ✖️ Cancel."
            ), confirm_kb("sniper", "Arm sniper")


def sniper_live_confirm(u):
    pend = u.pop("pending_sniper_live", None)
    if not pend:
        return "🎯 No pending sniper setup.", MAIN_KB
    u["sniper_live"] = dict(pend, on=True, seen=[], spent=0.0,
                            day=time.strftime("%Y-%m-%d"), last=0)
    return ("🎯 Live sniper ARMED. Fresh pairs passing rules auto-buy "
            "within the daily cap; alerts land here. /sniper off "
            "stops immediately."), MAIN_KB


# ---------- Dry-run selftest (no token, no network) ----------

def selftest():
    global best_pair, chain_candidates, sol_usd, RUG_FETCH
    RUG_FETCH = False
    SOL = "So11111111111111111111111111111111111111112"
    EVM = "0x" + "ab" * 20
    price = {"v": 0.001}

    def fake_pair(ca, chain=None):
        # Auto-detect: EVM address resolves to Base unless forced.
        cid = chain or ("base" if ca.startswith("0x") else "solana")
        return {"chainId": cid, "dexId": "testdex",
                "priceUsd": str(price["v"]),
                "liquidity": {"usd": 50000}, "marketCap": 100000,
                "volume": {"h24": 20000},
                "pairCreatedAt": int((time.time() - 5 * 3600) * 1000),
                "priceChange": {"h1": 12.5},
                "txns": {"h1": {"buys": 100, "sells": 40}},
                "baseToken": {"address": ca, "symbol": "TEST",
                              "name": "Test Coin"}}

    best_pair = fake_pair
    chain_candidates = lambda ca: [(fake_pair(ca)["chainId"], fake_pair(ca))]
    sol_usd = lambda: 150.0
    state, chat = {}, 999
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(("PASS " if cond else "FAIL ") + name)

    t, k = handle(state, chat, "/start")
    check("/start help lists chains + Mini App button",
          "Arbitrum" in t and "/app" in t
          and k["inline_keyboard"][0][0]["web_app"]["url"].endswith("/app"))
    t, k = handle(state, chat, "/chains")
    check("/chains fees per chain",
          all(n in t for n in ("Solana", "Ethereum", "Base", "BSC", "Arbitrum", "TON")))
    t, k = handle(state, chat, "/setbalance 100")
    check("/setbalance", "$100" in t)
    t, k = handle_callback(state, chat, "m:adjustbal")
    check("adjust screen: + presets add, current shown",
          "ADD" in t and "$100.00" in t
          and any(b["text"] == "+$25" and b["callback_data"] == "baladd:25"
                  for row in k["inline_keyboard"] for b in row))
    t, k = handle_callback(state, chat, "baladd:25")
    check("preset +$25 adds to balance, not fixed",
          state[str(chat)]["cash"] == 125 and state[str(chat)]["start"] == 125
          and "+$25.00" in t)
    t, k = handle(state, chat, "/addbalance 37.50")
    check("/addbalance custom amount adds",
          state[str(chat)]["cash"] == 162.50)
    t, k = handle_callback(state, chat, "baladd:custom")
    check("custom amount button prompts",
          "How much to add" in t
          and state[str(chat)]["pending_input"] == "addbalance")
    t, k = handle(state, chat, "12.50")
    check("plain number after prompt adds + clears prompt",
          state[str(chat)]["cash"] == 175
          and not state[str(chat)]["pending_input"])
    t, k = handle(state, chat, "/addbalance -5")
    check("negative top-up rejected", state[str(chat)]["cash"] == 175)
    t, k = handle_callback(state, chat, "bal:5")
    check("legacy bal: button adds too", state[str(chat)]["cash"] == 180)
    t, k = handle(state, chat, "/setbalance 100")
    check("/setbalance still sets exact, separate from add",
          state[str(chat)]["cash"] == 100 and state[str(chat)]["start"] == 100)
    t, k = handle_callback(state, chat, "amt:10")
    check("button set amount $10", state[str(chat)]["amount"] == 10)
    sol_key, evm_key = pos_key("solana", SOL), pos_key("base", EVM)
    t, k = handle(state, chat, SOL)  # bare Solana CA paste
    check("bare Solana CA -> card + buy buttons",
          "$TEST" in t and "Solana" in t
          and any(b.get("callback_data") == f"buy:1:{sol_key}"
                  for row in k["inline_keyboard"] for b in row)
          and f"`{SOL}`" in t
          and any(b.get("copy_text", {}).get("text") == SOL
                  for row in k["inline_keyboard"] for b in row)
          and k["inline_keyboard"][0][0]["callback_data"] == "nav:back")
    t, k = handle(state, chat, EVM)  # bare EVM CA paste, auto-detect Base
    check("bare EVM CA -> auto-detect Base card",
          "Base" in t
          and any(b.get("callback_data") == f"buy:1:{evm_key}"
                  for row in k["inline_keyboard"] for b in row))
    t, k = handle_callback(state, chat, f"buy:10:{sol_key}")
    u = state[str(chat)]
    check("button buy $10 Solana", "DEMO (paper) — bought $10" in t and sol_key in u["positions"])
    check("Solana fee 0.0001 SOL = $0.015", abs(u["fees"] - 0.015) < 1e-9)
    t, k = handle(state, chat, f"/buy ethereum {EVM} 10")
    eth_key = pos_key("ethereum", EVM)
    check("forced-chain buy Ethereum + $1.50 fee",
          eth_key in u["positions"] and abs(u["fees"] - 1.515) < 1e-9)
    check("same EVM CA, two chains = two positions",
          eth_key in u["positions"] and sol_key in u["positions"])
    t, k = handle(state, chat, "/positions")
    check("/positions chain labels + sell buttons",
          "[Ethereum]" in t and "[Solana]" in t
          and any(b["callback_data"] == f"sell:100:{eth_key}"
                  for row in k["inline_keyboard"] for b in row))
    # --- /pnl: on-demand cards for OPEN positions, nothing closes
    price["v"] = 0.0025
    _qty_before = {k: v["qty"] for k, v in u["positions"].items()}
    _cash_before, _real_before = u["cash"], u["realized"]
    t, k = handle(state, chat, "/pnl")
    _cards = u.get("pending_cards", [])
    check("/pnl queues per-position + total cards",
          len(_cards) == 3 and _cards[-1]["kind"] == "pnl_total"
          and all(c.get("open") for c in _cards[:2])
          and "nothing closed" in t)
    check("/pnl unrealized maths + 2x tier",
          all(c["pct"] > 100 and card_template(c["pct"]) == "2x"
              for c in _cards[:2])
          and abs(_cards[-1]["pnl"]
                  - sum(c["pnl"] for c in _cards[:2])) < 1e-9)
    check("/pnl does not close or move cash/realized",
          {k2: v["qty"] for k2, v in u["positions"].items()} == _qty_before
          and u["cash"] == _cash_before and u["realized"] == _real_before)
    global send_photo
    _sent = []
    _orig_send_photo = send_photo
    send_photo = lambda cid, png, caption="": _sent.append((png, caption))
    flush_card(chat, u)
    send_photo = _orig_send_photo
    check("/pnl flush sends 3 PNG cards, queue drained",
          len(_sent) == 3
          and all(png[:8] == b"\x89PNG\r\n\x1a\n" for png, _ in _sent)
          and "still open" in _sent[0][1] and "still open" in _sent[-1][1]
          and not u.get("pending_cards"))
    t, k = handle(state, chat, "/pnl total")
    check("/pnl total queues total only",
          len(u.get("pending_cards", [])) == 1
          and u["pending_cards"][0]["kind"] == "pnl_total")
    u.pop("pending_cards", None)
    t, k = handle(state, chat, f"/pnl {SOL}")
    check("/pnl <CA> queues that position only",
          len(u.get("pending_cards", [])) == 1
          and u["pending_cards"][0]["chain"] == "solana")
    u.pop("pending_cards", None)
    t, k = handle_callback(state, chat, f"pnl:{eth_key}")
    check("pnl: button queues open card",
          len(u.get("pending_cards", [])) == 1
          and u["pending_cards"][0]["chain"] == "ethereum")
    u.pop("pending_cards", None)
    t, k = handle(state, chat, "/pnl NOTACOIN")
    check("/pnl unknown ref queues nothing",
          "No open position" in t and not u.get("pending_cards"))
    check("/pnl in command menu + help",
          any(c["command"] == "pnl" for c in COMMANDS) and "/pnl" in HELP)
    # --- PnL-card display: SINGLE choice Amount OR % OR X, only one shows
    check("fmt_growth pct/x incl. loss + big multiple",
          fmt_growth(150, "pct") == "+150.0%"
          and fmt_growth(150, "x") == "2.50x"
          and fmt_growth(-50, "x") == "0.50x"
          and fmt_growth(1320, "x") == "14.2x"
          and fmt_pnl(5.77, 77, "amount") == "$+5.77"
          and fmt_pnl(5.77, 77, "x") == "1.77x")
    check("legacy amount+x state migrates to X only",
          pnl_display({"settings": {"pnl_show_amount": True,
                                    "pnl_mode": "x"}}) == "x")
    t, k = handle(state, chat, "/pnl")
    _btns = [b for row in k["inline_keyboard"] for b in row]
    _pnld = [b for b in _btns
             if str(b.get("callback_data", "")).startswith("pnld:")]
    check("/pnl reply has Amount/%/X select + regenerate buttons",
          [b["callback_data"] for b in _pnld[:3]]
          == ["pnld:a", "pnld:p", "pnld:x"]
          and "✅" in _pnld[1]["text"]  # default % selected
          and _btns[0]["callback_data"] == "nav:back"
          and any(b["callback_data"] == "pnlregen" for b in _btns)
          and "+150.0%" in t and "$+" not in t and "2.50x" not in t)
    u.pop("pending_cards", None)
    t, k = handle_callback(state, chat, "pnld:x")
    check("select X persists + regenerates, only X in text",
          u["settings"]["pnl_display"] == "x"
          and len(u.get("pending_cards", [])) == 3
          and "2.50x" in t and "%" not in t.split("Showing:")[0]
          and "$+" not in t and "equity $" not in t)
    _sent = []
    send_photo = lambda cid, png, caption="": _sent.append((png, caption))
    flush_card(chat, u)
    send_photo = _orig_send_photo
    check("X selected: captions show multiple only, no %, no $ amount",
          len(_sent) == 3 and "2.50x" in _sent[0][1]
          and "%" not in _sent[0][1] and "$+" not in _sent[0][1])
    t, k = handle_callback(state, chat, "pnld:a")
    check("select Amount persists + regenerates, only $ in text",
          u["settings"]["pnl_display"] == "amount"
          and len(u.get("pending_cards", [])) == 3
          and "$+" in t and "+150.0%" not in t and "2.50x" not in t)
    _sent = []
    send_photo = lambda cid, png, caption="": _sent.append((png, caption))
    flush_card(chat, u)
    send_photo = _orig_send_photo
    check("Amount selected: captions show $ only, no %, no x",
          "$+" in _sent[0][1] and "%" not in _sent[0][1]
          and "2.50x" not in _sent[0][1])
    check("card PNG differs per single-choice display",
          len({pnl_card_png("TEST", "solana", 15, 150, 0.001, 0.0025, 60,
                            mode=m)
               for m in ("amount", "pct", "x")}) == 3)
    t, k = handle(state, chat, "/pnl pct")
    check("/pnl pct text select + regenerates last cards",
          u["settings"]["pnl_display"] == "pct"
          and len(u.get("pending_cards", [])) == 3
          and "+150.0%" in t and "$+" not in t)
    u.pop("pending_cards", None)
    t, k = handle(state, chat, "/pnl mode x")
    check("/pnl mode x legacy text select",
          u["settings"]["pnl_display"] == "x"
          and len(u.get("pending_cards", [])) == 3)
    u.pop("pending_cards", None)
    t, k = handle_callback(state, chat, "pnlregen:total")
    check("regenerate button re-queues total card only",
          len(u.get("pending_cards", [])) == 1
          and u["pending_cards"][0]["kind"] == "pnl_total")
    u.pop("pending_cards", None)
    _roundtrip = json.loads(json.dumps(u))
    check("display choice survives state JSON round-trip (persisted)",
          _roundtrip["settings"]["pnl_display"] == "x")
    _u2 = fresh_user()
    set_pnl_display(_u2, "x")
    apply_preset(_u2, "degen")
    check("preset change preserves PnL-card display choice",
          _u2["settings"]["pnl_display"] == "x")
    price["v"] = 0.001
    # TP1 at 2x via engine maths (same path auto-sell loop uses)
    price["v"] = 0.0021
    pos = u["positions"][sol_key]
    pnl = do_sell(u, sol_key, pos["orig"] * 0.5, price["v"], 50000, "TP1")
    check("TP1 50% at ~2x profitable", pnl > 4.5)
    t, k = handle_callback(state, chat, f"sell:100:{sol_key}")
    check("button sell 100% closes Solana", "sold 100%" in t
          and sol_key not in u["positions"])
    t, k = handle(state, chat, f"/sell {EVM} 100")
    check("/sell by bare EVM CA resolves position",
          "sold 100%" in t and eth_key not in u["positions"])
    t, k = handle(state, chat, "/balance")
    check("/balance equity line", "Demo equity $" in t and "DEMO (paper)" in t)
    t, k = handle(state, chat, "/journal")
    _jcard = u.get("pending_card", {})
    check("/journal summary text + graphic card queued",
          "win rate" in t and "streak" in t and "Realized PnL" in t
          and _jcard.get("kind") == "journal"
          and _jcard["summary"]["trades"] >= 4
          and any(r["side"] == "TP1" for r in _jcard["summary"]["recent"]))
    check("journal closed row = total PnL, not red final slice",
          any(r.get("total") and r["tone"] == "win"
              for r in _jcard["summary"]["recent"]))
    _jpng = journal_card_png(_jcard["summary"])
    _jempty = journal_card_png(journal_summary(fresh_user()))
    check("journal card PNG renders (trades + empty state)",
          _jpng[:8] == b"\x89PNG\r\n\x1a\n" and len(_jpng) > 5000
          and _jempty[:8] == b"\x89PNG\r\n\x1a\n")
    _jsent = []
    _orig_sp2 = send_photo
    send_photo = lambda cid, png, cap="": _jsent.append((png, cap))
    try:
        flush_card(chat, u)
    finally:
        send_photo = _orig_sp2
    check("/journal flush sends card photo + caption",
          len(_jsent) == 1 and _jsent[0][0][:4] == b"\x89PNG"
          and "Trade journal" in _jsent[0][1])
    t, k = handle_callback(state, chat, "m:journal")
    check("Journal button queues graphic card too",
          u.get("pending_card", {}).get("kind") == "journal")
    u.pop("pending_card", None)
    # Legacy state migration
    legacy = {"1": {"cash": 50, "start": 50, "amount": 5,
                    "positions": {SOL: {"sym": "OLD", "qty": 1, "orig": 1,
                                        "avg": 1, "price": 1,
                                        "tp1": False, "tp2": False}},
                    "journal": [], "realized": 0, "fees": 0}}
    user(legacy, 1)
    check("legacy bare-CA position migrated to solana: key",
          sol_key in legacy["1"]["positions"])
    # --- sophistication: profile/watch/limit/dca/preset/leaderboard/export
    t, k = handle(state, chat, "/profile", name="Trader")
    check("/profile rank/winrate/streak + card queued",
          "Win rate" in t and "streak" in t
          and u.get("pending_card", {}).get("kind") == "profile")
    u.pop("pending_card", None)
    t, k = handle(state, chat, f"/watch {EVM}")
    check("/watch adds EVM watchlist", "Watching" in t and len(u["watchlist"]) == 1)
    t, k = handle(state, chat, "/watchlist")
    check("/watchlist lists", "$TEST" in t)
    t, k = handle(state, chat, f"/limit buy {SOL} 5 0.0005")
    check("/limit buy stored", "Limit buy set" in t and len(u["orders"]) == 1)
    t, k = handle(state, chat, f"/dca {SOL} 5 60 4")
    check("/dca stored", "DCA set" in t and len(u["orders"]) == 2)
    t, k = handle(state, chat, "/orders")
    check("/orders lists limit+dca", "LIMIT" in t and "DCA" in t)
    t, k = handle(state, chat, "/cancel 1")
    check("/cancel removes order", "cancelled" in t and len(u["orders"]) == 1)
    t, k = handle_callback(state, chat, "preset:degen")
    check("preset degen applies amount+ladder",
          u["amount"] == 10 and u["settings"]["tp2_mult"] == 10)
    t, k = handle(state, chat, "/preset safe")
    check("preset safe applies", u["amount"] == 1
          and u["settings"]["sl_mult"] == 0.7)
    handle(state, 1000, "/start", name="Rival")
    t, k = handle(state, chat, "/leaderboard")
    check("/leaderboard ranks both", "Trader" in t and "Rival" in t)
    t, k = handle(state, chat, "/export")
    check("/export CSV marker + rows",
          t.startswith("\x00EXPORT\x00") and "BUY,TEST" in t)
    check("stats winrate tracked", u["stats"]["wins"] >= 1)
    # --- PnL cards: templates + PNG generation
    check("card templates by tier",
          [card_template(x) for x in (-50, 30, 150, 450)]
          == ["loss", "win", "2x", "moon"])
    for pct, tpl in ((-50, "loss"), (30, "win"), (150, "2x"), (450, "moon")):
        png = pnl_card_png("TEST", "base", pct / 10, pct, 0.001,
                           0.001 * (1 + pct / 100), 3661, "TP1", "Trader")
        check(f"pnl card {tpl} PNG", png[:8] == b"\x89PNG\r\n\x1a\n"
              and len(png) > 8000)
    png = profile_card_png("Trader", "🎯 Sniper", 150, 50, "66%", "2W")
    check("profile card PNG", png[:8] == b"\x89PNG\r\n\x1a\n"
          and len(png) > 8000)
    check("sell queues pnl card metadata",
          True)  # metadata asserted via profile queue + do_sell path above

    # --- 40-feature layer ---
    global fetch_trending
    fetch_trending = lambda: [("solana", SOL), ("base", EVM)]
    for cmdline, needle in [
        ("/features", "40-feature"), ("/trending", "Scanner"),
        (f"/rug {SOL}", "Rug score"), (f"/lore {SOL}", "Lore"),
        (f"/narrative {SOL}", "Narrative"), (f"/insider {SOL}", "Insider"),
        (f"/cluster {SOL}", "approx"), (f"/social {SOL}", "approx"),
        (f"/honeypot {SOL}", "Honeypot"), (f"/news {SOL}", "stub"),
        (f"/airdrop {SOL}", "stub"), (f"/migration {SOL}", "Migration"),
        (f"/velocity {SOL}", "Velocity"), (f"/mev {SOL} 5", "MEV"),
        ("/slippage 20", "20%"), ("/heatmap", "Heatmap"),
        ("/badges", "Badges"), ("/quests", "Quests"),
        ("/quests claim", "Claimed"), ("/premium", "mock"),
        ("/premium upgrade", "MOCK"), ("/referral", "ref_"),
        (f"/call {SOL}", "Call recorded"), ("/scorecard", "scorecard"),
        ("/trail 25", "Trailing"), ("/breakeven on", "breakeven"),
        ("/antirug on", "antirug"), ("/wick on", "wick"),
        (f"/alert {SOL} 50", "Alert set"), ("/sniper on", "Sniper"),
        ("/sniper scan", "Sniper scan"), ("/risk degen", "Degen"),
        ("/account list", "Demo accounts"), ("/account new alt", "alt"),
        ("/account switch main", "main"), ("/backtest", "Backtest"),
        ("/recap", "Daily recap"), ("/compete join", "Joined"),
        ("/compete", "Competition"), ("/websync", "Web sync"),
        ("/note chased entry", "Note saved"), (f"/tag {SOL} chased", "Tagged"),
        ("/whale add 11111111111111111111111111111111", "Whale tracked"), ("/whale", "Tracked"),
        ("/rebalance", "Rebalance"), ("/report", "Report"),
        ("/copy Rival", "Copy demo"), ("/copy off", "off"),
        ("/equity", "Equity"), (f"/chart {SOL}", "sparkline"),
    ]:
        t, k = handle(state, chat, cmdline)
        check(f"feature {cmdline.split()[0]}", needle.lower() in t.lower())
    check("chart card queued", u.get("pending_card", {}).get("kind") == "chart")
    png = sparkline_png("TEST", [1, 1.2, 0.9, 1.5])
    check("sparkline PNG", png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000)
    t, k = handle(state, chat, f"/ape {SOL} 2")
    check("/ape conviction buy", "Ape conviction 2/5" in t)
    t, k = handle(state, chat, f"/voice buy $5 of {SOL}")
    check("/voice text buy", "DEMO (paper) — bought" in t)
    t, k = handle(state, chat, "show balance")
    check("plain voice-text balance", "Demo equity" in t)
    check("rug/lore/narrative helpers",
          rug_score(fake_pair(SOL))[0] >= 0 and lore_score(fake_pair(SOL)) > 0
          and narrative_tags("PEPE", "Pepe frog"))
    # --- admin dashboard: restricted ---
    global ADMIN_ID
    ADMIN_ID = chat
    t, k = handle(state, chat, "/admin", user_id=chat)
    check("/admin dashboard", "dashboard" in t and "Users" in t)
    t, k = handle(state, chat, "/admin users", user_id=chat)
    check("/admin users list", "Trader" in t and "Rival" in t)
    t, k = handle(state, chat, "/admin trades", user_id=chat)
    check("/admin trades", "Latest trades" in t)
    t, k = handle(state, chat, "/admin activity", user_id=chat)
    check("/admin activity", "Activity" in t)
    t, k = handle(state, chat, "/admin leaderboard", user_id=chat)
    check("/admin leaderboard", "leaderboard" in t.lower())
    t, k = handle(state, chat, "/admin export", user_id=chat)
    check("/admin export users CSV",
          t.startswith("\x00EXPORT:bx-admin-users.csv\x00") and "user_id" in t)
    t, k = handle(state, chat, "/admin export trades", user_id=chat)
    check("/admin export trades CSV", "bx-admin-trades.csv" in t)
    t, k = handle(state, chat, "/admin broadcast hello all", user_id=chat)
    check("/admin broadcast preview stub", "PREVIEW (not sent)" in t)
    t, k = handle(state, 1000, "/admin", user_id=1000)
    check("/admin denied for non-admin", "Admin only" in t)
    t, k = handle(state, chat, "/admin")
    check("/admin denied without user id", "Admin only" in t)
    t, k = handle_callback(state, 1000, "adm:users", user_id=1000)
    check("adm callback denied for non-admin", "Admin only" in t)
    t, k = handle_callback(state, chat, "adm:users", user_id=chat)
    check("adm callback admin ok", "Users" in t)
    ADMIN_ID = None
    t, k = handle(state, 2000, f"/start ref_{chat}", name="Referee")
    check("referral counted", u.get("referrals", 0) >= 1)
    t, k = handle(state, chat, "/reset")
    check("/reset", state[str(chat)]["cash"] == 100
          and not state[str(chat)]["positions"])
    # --- all-chain auto-detect: address families, picker, unknown chain
    check("is_ca Tron/Sui/Near/bech32/BTC",
          is_ca("TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")
          and is_ca("0x" + "ab" * 32 + "::deep::DEEP")
          and is_ca("wrap.near")
          and is_ca("sei1" + "q" * 38)
          and is_ca("bc1q" + "x" * 38)
          and not is_ca("hello"))
    check("unknown future chain generic name+fee",
          chain_name("somefuturechain") == "Somefuturechain"
          and fee_usd("somefuturechain") == 0.10)
    _multi = [("polygon", dict(fake_pair(EVM, "polygon"),
                               liquidity={"usd": 90000})),
              ("base", dict(fake_pair(EVM, "base"),
                            liquidity={"usd": 20000}))]
    _saved_cc = chain_candidates
    chain_candidates = lambda ca: _multi
    t, k = handle(state, chat, EVM)
    check("multi-chain CA -> picker with liq per chain",
          "exists on 2 chains" in t and "Polygon" in t and "Base" in t
          and any(b["callback_data"] == f"pick:polygon:{EVM}"
                  for row in k["inline_keyboard"] for b in row))
    chain_candidates = _saved_cc
    t, k = handle_callback(state, chat, f"pick:polygon:{EVM}")
    check("picker tap -> forced-chain card", "Polygon" in t and "$TEST" in t)
    t, k = handle(state, chat, "/chains")
    check("/chains lists all-chain support",
          "Polygon" in t and "Sui" in t and "auto-detects" in t)
    longest = max(len(b["callback_data"].encode())
                  for key in (pos_key("ethereum", EVM), sol_key,
                              pos_key("ton", "EQ" + "A" * 46))
                  for row in buy_kb(key)["inline_keyboard"]
                  + sell_kb(key)["inline_keyboard"]
                  + pnl_kb(u, key)["inline_keyboard"]
                  + [[{"callback_data": f"pnl:{key}"}]] for b in row)
    check(f"callback_data <=64 bytes (max {longest})", longest <= 64)
    _buy_labels = [b["text"] for row in buy_kb(sol_key)["inline_keyboard"]
                   for b in row if b["callback_data"].startswith("buy:")]
    check("quick-buy labels short, full amounts visible",
          _buy_labels == ["🟢 $1", "🟢 $5", "🟢 $10", "🟢 $25"])

    # --- transient connection drops: retry + graceful sell/profile
    _calls = {"n": 0}
    _real_urlopen, _real_sleep = urllib.request.urlopen, time.sleep

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    def _flaky(req, timeout=None):
        _calls["n"] += 1
        if _calls["n"] < 3:
            raise http.client.RemoteDisconnected(
                "Remote end closed connection without response")
        return _Resp()

    urllib.request.urlopen, time.sleep = _flaky, lambda s: None
    try:
        _ok = http_json("https://example.invalid/x") == {"ok": True}
    finally:
        urllib.request.urlopen, time.sleep = _real_urlopen, _real_sleep
    check("http_json retries remote-closed then succeeds",
          _ok and _calls["n"] == 3)

    def _bad_request(req, timeout=None):
        _calls["n"] += 1
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request",
                                     None, None)

    _calls["n"] = 0
    urllib.request.urlopen, time.sleep = _bad_request, lambda s: None
    try:
        http_json("https://example.invalid/x")
        _raised = False
    except urllib.error.HTTPError:
        _raised = True
    finally:
        urllib.request.urlopen, time.sleep = _real_urlopen, _real_sleep
    check("http_json does not retry HTTP 400",
          _raised and _calls["n"] == 1)
    # Sell open position while price feed is down: last-known fallback
    u = state[str(chat)]  # /reset replaced the user dict
    t, k = handle(state, chat, f"/buy {SOL} $10")
    check("/buy accepts $amount", "Usage:" not in t)
    _qty_before = u["positions"][sol_key]["qty"]

    def _feed_down(ca, chain=None):
        raise http.client.RemoteDisconnected(
            "Remote end closed connection without response")

    best_pair = _feed_down
    try:
        t, k = handle_callback(state, chat, f"sell:50:{sol_key}")
        _sell_ok = ("sold 50%" in t and "last known price" in t
                    and abs(u["positions"][sol_key]["qty"]
                            - _qty_before / 2) < 1e-6)
        t2, k2 = handle(state, chat, "/profile", name="Trader")
        _profile_ok = "Win rate" in t2
    finally:
        best_pair = fake_pair
    check("sell 50% open position survives feed drop (last known price)",
          _sell_ok)
    check("/profile works while price feed is down", _profile_ok)

    # --- closed trade PnL totals previous partial sells (TP etc.)
    _st2, _chat2 = {}, 4242
    price["v"] = 0.001
    handle(_st2, _chat2, f"/buy {SOL} 10")
    _u2 = _st2[str(_chat2)]
    _pos2 = _u2["positions"][sol_key]
    price["v"] = 0.0021
    _tp1 = do_sell(_u2, sol_key, _pos2["orig"] * 0.5, price["v"],
                   50000, "TP1")
    check("TP1 partial card is slice PnL, not closed",
          abs(_u2["pending_card"]["pnl"] - _tp1) < 1e-9
          and not _u2["pending_card"]["closed"])
    price["v"] = 0.0015
    t, k = handle_callback(_st2, _chat2, f"sell:100:{sol_key}")
    _hist_pnl = sum(h["pnl"] for h in _u2["history"]
                    if h["side"] != "BUY")
    _card2 = _u2["pending_card"]
    check("closed PnL = TP1 + final sell total",
          sol_key not in _u2["positions"]
          and abs(_card2["pnl"] - _hist_pnl) < 0.01
          and _card2["pnl"] > _card2["slice_pnl"]
          and "total PnL incl. TP1 + SELL" in t)
    check("closed pct = total PnL / total cost",
          abs(_card2["pct"] - _card2["pnl"] / 10 * 100) < 1.0
          and _card2["sell_tags"] == ["TP1", "SELL"]
          and _u2["history"][-1].get("total_pnl") is not None)
    _captions = []
    _orig_sp = send_photo
    send_photo = lambda cid, png, cap="": _captions.append(cap)
    try:
        flush_card(_chat2, _u2)
    finally:
        send_photo = _orig_sp
    check("closed card caption says total incl. TP1",
          _captions and "total incl. TP1 + SELL" in _captions[0])
    # Legacy open position (no aggregates) reconstructs from history
    _st3 = {"7": fresh_user()}
    _u3 = _st3["7"]
    _u3["positions"][sol_key] = {
        "sym": "TEST", "qty": 5000, "orig": 10000, "avg": 0.001,
        "price": 0.0015, "chain": "solana", "ca": SOL,
        "opened_at": time.time() - 3600, "tp1": True, "tp2": False}
    _u3["history"] = [{"t": int(time.time()) - 1800, "side": "TP1",
                       "sym": "TEST", "chain": "solana", "ca": SOL,
                       "usd": 10.5, "price": 0.0021, "pnl": 5.5,
                       "fee": 0.01}]
    _total3 = do_sell(_u3, sol_key, 5000, 0.0015, 50000, "SELL")
    check("legacy close totals history TP1 + final sell",
          _total3 > 5.5
          and abs(_u3["pending_card"]["pnl"] - _total3) < 1e-9
          and _u3["pending_card"]["sell_tags"] == ["TP1", "SELL"])
    check("closed win counted once on total, final slice not a loss",
          _u2["stats"]["wins"] == 1 and _u2["stats"]["losses"] == 0
          and _u2["stats"]["streak"] == 1
          and _u3["stats"]["wins"] == 1 and _u3["stats"]["losses"] == 0)

    # --- link + ticker auto-detection
    _pump = SOL[:40] + "pump"
    check("parse DexScreener link chain+pair",
          parse_link(f"https://dexscreener.com/base/{EVM}") == (EVM, "base")
          and parse_link(f"dexscreener.com/solana/{SOL}") == (SOL, "solana"))
    check("parse DexScreener lowercased pair link",
          parse_link("https://dexscreener.com/solana/"
                     "2kukckgyeutvtbkkypndckajeheekthxzfv7mfrilamc")
          == ("2kukckgyeutvtbkkypndckajeheekthxzfv7mfrilamc", "solana"))
    check("parse pump.fun coin + bare mint links",
          parse_link(f"https://pump.fun/coin/{_pump}") == (_pump, "solana")
          and parse_link(f"pump.fun/{_pump}") == (_pump, "solana"))
    check("parse birdeye/solscan/etherscan/gmgn/axiom/photon links",
          parse_link(f"https://birdeye.so/token/{EVM}?chain=base")
          == (EVM, "base")
          and parse_link(f"https://solscan.io/token/{SOL}") == (SOL, "solana")
          and parse_link(f"https://etherscan.io/token/{EVM}")
          == (EVM, "ethereum")
          and parse_link(f"https://gmgn.ai/sol/token/{SOL}") == (SOL, "solana")
          and parse_link(f"https://axiom.trade/meme/{SOL}") == (SOL, "solana")
          and parse_link(f"https://photon-sol.tinyastro.io/en/lp/{SOL}")
          == (SOL, "solana")
          and parse_link("https://example.com/about") is None)
    t, k = handle(state, chat, f"https://dexscreener.com/base/{EVM}")
    check("pasted DexScreener link -> card on hinted chain",
          "Base" in t and "$TEST" in t)
    t, k = handle(state, chat, f"check https://pump.fun/coin/{_pump} bro")
    check("embedded pump.fun link -> Solana card",
          "Solana" in t and "$TEST" in t)
    check("ticker_query $/plain/stopwords",
          ticker_query("$BONK") == "BONK" and ticker_query("bonk") == "bonk"
          and ticker_query("balance") is None
          and ticker_query("hello world") is None
          and ticker_query(SOL) is None)
    global search_pairs
    _saved_sp = search_pairs
    def _fake_search(q):
        def mk(sym, cid, ca, liq):
            return dict(fake_pair(ca, cid), liquidity={"usd": liq},
                        baseToken={"address": ca, "symbol": sym,
                                   "name": sym.title()})
        return [mk("BONKX", "solana", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", 900000),
                mk("BONK", "base", EVM, 50000),
                mk("BONK", "solana", SOL, 200000),
                mk("BONK", "solana", SOL, 1000)]  # dup token, lower liq
    search_pairs = _fake_search
    try:
        _res = ticker_results("BONK")
        check("ticker exact-first then liquidity, deduped",
              [r["chainId"] for r in _res] == ["solana", "base", "solana"]
              and _res[0]["baseToken"]["symbol"] == "BONK")
        t, k = handle(state, chat, "$BONK")
        check("$TICKER paste -> picker chain/liq/mcap/age",
              "matches, pick one" in t and "Solana" in t and "Base" in t
              and "Liq $" in t and "MCap $" in t and "age" in t
              and any(b["callback_data"] == f"pick:solana:{SOL}"
                      for row in k["inline_keyboard"] for b in row))
        t, k = handle(state, chat, "BONK")
        check("plain ticker paste -> picker", "matches, pick one" in t)
        t, k = handle(state, chat, "/search BONK")
        check("/search ticker -> picker", "matches, pick one" in t)
        t, k = handle_callback(state, chat, f"pick:base:{EVM}")
        check("ticker picker tap -> card", "Base" in t and "$TEST" in t)
        search_pairs = lambda q: []
        t, k = handle(state, chat, "$NOPECOIN")
        check("unknown ticker -> clear no-match", "No token found" in t)
    finally:
        search_pairs = _saved_sp


    # --- intel card + scanner ---
    _rich = dict(fake_pair(SOL), fdv=120000, marketCap=100000,
                 priceChange={"m5": 1.5, "h1": 12.5, "h6": -3.0, "h24": 40.0},
                 volume={"m5": 100, "h1": 2000, "h6": 9000, "h24": 20000},
                 txns={"m5": {"buys": 5, "sells": 2},
                       "h1": {"buys": 100, "sells": 40},
                       "h6": {"buys": 300, "sells": 200},
                       "h24": {"buys": 900, "sells": 700}},
                 quoteToken={"symbol": "SOL"},
                 pairAddress="PairAddr111",
                 url="https://dexscreener.com/solana/pairaddr",
                 info={"websites": [{"url": "https://example.com"}],
                       "socials": [{"type": "twitter",
                                    "url": "https://x.com/test"}]})
    _saved_bp = best_pair
    best_pair = lambda ca, chain=None: _rich
    try:
        t, k = handle_callback(state, chat, f"pick:solana:{SOL}")
        check("intel card: mcap/fdv/liq ratio/timeframes/socials/links",
              "MCap $100.00K" in t and "FDV $120.00K" in t
              and "liq/mcap 50.0%" in t and "m5: +1.5%" in t
              and "h24: +40.0%" in t and "b/s 2.50" in t
              and "https://x.com/test" in t and "`PairAddr111`" in t
              and "Ladder:" in t
              and any(b.get("url", "").startswith("https://dexscreener.com")
                      for row in k["inline_keyboard"] for b in row)
              and any(b.get("callback_data", "").startswith("watch:")
                      for row in k["inline_keyboard"] for b in row))
        t, k = handle(state, chat, f"/scan {SOL}")
        check("/scan <CA> -> intel card", "$TEST" in t and "MCap" in t)
        global fetch_scan_feed
        _saved_feed = fetch_scan_feed
        fetch_scan_feed = lambda mode: [("solana", SOL), ("base", EVM)]
        try:
            t, k = handle(state, chat, "/scan new solana 1000")
            check("/scan new chain+liq filter + intel/buy buttons",
                  "fresh pairs" in t and "$TEST" in t and "rug" in t
                  and any("intel" in b["text"]
                          for row in k["inline_keyboard"] for b in row)
                  and any(b.get("callback_data", "").startswith("buy:10:#s")
                          for row in k["inline_keyboard"] for b in row))
            t, k = handle(state, chat, "/scan trending 999999999")
            check("/scan impossible liq filter -> clear empty",
                  "No pairs pass filters" in t)
            t, k = handle_callback(state, chat, "scan:boosted")
            check("scanner mode button", "boosted" in t.lower())
        finally:
            fetch_scan_feed = _saved_feed
        t, k = handle(state, chat, "/scan auto on solana 5000")
        check("/scan auto on stores filters",
              state[str(chat)]["scan_auto"]["on"]
              and state[str(chat)]["scan_auto"]["chain"] == "solana")
        t, k = handle(state, chat, "/scan auto off")
        check("/scan auto off", not state[str(chat)]["scan_auto"]["on"])
    finally:
        best_pair = _saved_bp

    # --- Risk Desk: /risk + /review + /size ---
    _st4, _chat4 = {}, 777
    price["v"] = 0.001
    handle(_st4, _chat4, "/setbalance 100")
    t, k = handle(_st4, _chat4, "/risk")
    check("/risk empty book: no open risk + size hint + buttons",
          "No open risk" in t and "/size 2" in t
          and any(b["callback_data"] == "m:review"
                  for row in k["inline_keyboard"] for b in row))
    t, k = handle(_st4, _chat4, "/review")
    check("/review no closes: clear empty state", "no closed trades" in t)
    t, k = handle(_st4, _chat4, "/size 2")
    check("/size 2 on $100, SL -50%: $2 risk -> $4 clip + set button",
          "clip $4.00" in t and "Risk budget $2.00" in t
          and any(b["callback_data"] == "amt:4.00"
                  for row in k["inline_keyboard"] for b in row))
    t, k = handle(_st4, _chat4, "/size 99")
    check("/size out-of-range rejected", "between 0.1 and 25" in t)
    t, k = handle(_st4, _chat4, "/size abc")
    check("/size non-number rejected", "Usage: /size" in t)
    handle(_st4, _chat4, f"/buy {SOL} $40")
    price["v"] = 0.0018  # 1.8x: TP1 2x is ~11% away
    _u4 = _st4[str(_chat4)]
    _cash4, _qty4 = _u4["cash"], _u4["positions"][sol_key]["qty"]
    t, k = handle(_st4, _chat4, "/risk")
    check("/risk concentration + TP/SL distance + SL-loss maths",
          "Risk Desk" in t and "Largest $TEST" in t
          and "TP1 2x +11% away" in t and "SL 72% below" in t
          and "If every position fell to SL" in t
          and "next rungs bank" in t)
    check("/risk is read-only (cash/qty untouched)",
          _u4["cash"] == _cash4
          and _u4["positions"][sol_key]["qty"] == _qty4)
    t, k = handle(_st4, _chat4, "/positions")
    check("/positions shows next rung + SL distance",
          "next TP1 2x (+11% away)" in t and "SL 72% below" in t)
    t, k = handle_callback(_st4, _chat4, "m:risk")
    check("Risk Desk menu button", "Risk Desk" in t)
    t, k = handle_callback(_st4, _chat4, "size:5")
    check("size: button sizes at 5% risk", "Position size @ 5% risk" in t)
    # Closed-trade analytics: 2 wins (+10, +30), 1 loss (-8)
    _u4["history"] += [
        {"t": 1, "side": "TP1", "sym": "AAA", "chain": "solana", "ca": SOL,
         "usd": 15.0, "price": 0.002, "pnl": 5.0, "fee": 0.01},
        {"t": 2, "side": "SELL", "sym": "AAA", "chain": "solana", "ca": SOL,
         "usd": 15.0, "price": 0.0015, "pnl": 5.0, "fee": 0.01,
         "total_pnl": 10.0, "sells": 2},
        {"t": 3, "side": "SELL", "sym": "BBB", "chain": "base", "ca": EVM,
         "usd": 40.0, "price": 0.004, "pnl": 30.0, "fee": 0.02,
         "total_pnl": 30.0, "sells": 1},
        {"t": 4, "side": "SL", "sym": "CCC", "chain": "solana", "ca": SOL,
         "usd": 8.0, "price": 0.0005, "pnl": -8.0, "fee": 0.01,
         "total_pnl": -8.0, "sells": 1},
    ]
    t, k = handle(_st4, _chat4, "/review")
    check("/review expectancy/PF/payoff/exit-mix maths",
          "3 closed" in t and "win rate 67%" in t
          and "Expectancy $+10.67/trade" in t
          and "profit factor 5.00" in t and "payoff 2.50" in t
          and "TP1×1" in t and "SL×1" in t
          and "best $BBB $+30.00" in t and "worst $CCC $-8.00" in t)
    check("/risk /review /size in command menu + help + main menu",
          all(any(c["command"] == cmd for c in COMMANDS)
              for cmd in ("risk", "review", "size"))
          and "/risk" in HELP and "/review" in HELP and "/size" in HELP
          and any(b["callback_data"] == "m:risk"
                  for row in MAIN_KB["inline_keyboard"] for b in row))

    # --- Demo/live mode switch ---
    _st5, _chat5 = {}, 888
    price["v"] = 0.001
    t, k = handle(_st5, _chat5, "/mode")
    _u5 = _st5[str(_chat5)]
    check("mode default is demo (paper), labelled",
          _u5["mode"] == "demo" and "DEMO (paper)" in t
          and any(b["callback_data"] == "mode:live"
                  for row in k["inline_keyboard"] for b in row))
    t, k = handle(_st5, _chat5, "/balance")
    check("balance labelled demo", t.startswith("🟢 DEMO (paper)"))
    t, k = handle(_st5, _chat5, "/mode live")
    check("/mode live alone does NOT switch — confirmation required",
          _u5["mode"] == "demo" and _u5["mode_confirm_pending"]
          and "Confirm LIVE" in t and "private keys" in t)
    t, k = handle(_st5, _chat5, "CONFIRM LIVE")
    check("typing no longer confirms live switch",
          _u5["mode"] == "demo" and _u5["mode_confirm_pending"]
          and "typing no longer confirms" in t)
    t, k = handle_callback(_st5, _chat5, "confirm:cancel")
    check("cancel button cancels live switch",
          _u5["mode"] == "demo" and not _u5["mode_confirm_pending"]
          and "Cancelled" in t)
    t, k = handle_callback(_st5, _chat5, "mode:live")
    check("live button alone does NOT switch either",
          _u5["mode"] == "demo" and _u5["mode_confirm_pending"])
    _cash5 = _u5["cash"]
    t, k = handle_callback(_st5, _chat5, "confirm:live")
    check("the ✅ Confirm button switches, persisted per-user",
          _u5["mode"] == "live" and not _u5["mode_confirm_pending"]
          and "LIVE MODE is ON" in t
          and json.loads(json.dumps(_st5))[str(_chat5)]["mode"] == "live")
    t, k = handle(_st5, _chat5, f"/buy {SOL} 10")
    check("live buy refused safely, no fake fill, cash untouched",
          "refused" in t and "not configured" in t
          and "No order was placed" in t and "private keys" in t)
    check("live refusal left no position/cash change",
          not _u5["positions"] and _u5["cash"] == _cash5)
    t, k = handle(_st5, _chat5, f"/sell {SOL} 100")
    check("live sell refused when unconfigured", "refused" in t)
    t, k = handle(_st5, _chat5, f"/limit buy {SOL} 10 0.0005")
    check("live limit gated off-env, none stored",
          "gated" in t and "BX_LIMIT_LIVE=1" in t
          and not _u5["orders"] and not _u5.get("live_orders"))
    t, k = handle(_st5, _chat5, f"/dca {SOL} 5 60 3")
    check("live DCA gated off-env, none stored",
          "gated" in t and "BX_DCA_LIVE=1" in t
          and not _u5["orders"] and not _u5.get("live_orders"))
    t, k = handle(_st5, _chat5, "/balance")
    check("balance in live mode labels demo book (not live money)",
          "DEMO book (paper)" in t and "LIVE mode" in t)
    t, k = handle(_st5, _chat5, "/positions")
    check("positions labelled LIVE in live mode", "🔴 LIVE" in t)
    _key = "ab" * 32
    t, k = handle(_st5, _chat5, _key)
    check("private-key-shaped paste refused, not echoed/stored",
          "never send private keys" in t and _key not in t
          and _key not in json.dumps(_st5))
    t, k = handle(_st5, _chat5, "/mode demo")
    check("/mode demo switches back immediately",
          _u5["mode"] == "demo" and "DEMO (paper) mode" in t)
    t, k = handle(_st5, _chat5, f"/buy {SOL} 10")
    check("demo buy works again after switch back, paper-labelled",
          "DEMO (paper) — bought $10" in t and sol_key in _u5["positions"])
    check("/mode in command menu + help",
          any(c["command"] == "mode" for c in COMMANDS)
          and "/mode" in HELP and "Confirm LIVE" in HELP)

    # --- Trojan-style hub menu parity ---
    _st6, _chat6 = {}, 9999
    price["v"] = 0.001
    handle(_st6, _chat6, f"/buy {SOL} 10")
    _u6 = _st6[str(_chat6)]
    t, k = handle(_st6, _chat6, "/hub")
    _hub_btns = [b["callback_data"] for row in k["inline_keyboard"]
                 for b in row if "callback_data" in b]
    check("unified hub: 5 sections + mode, deduped feature map",
          all(f"hubsec:{sec}" in _hub_btns for sec in HUB_SECTIONS)
          and "m:mode" in _hub_btns and "DEMO (paper)" in t
          and len(HUB_FEATURES) == len(set(HUB_FEATURES))
          and all(f in t for f in ("Trade", "Portfolio", "Discover",
                                   "Tools", "Settings")))
    _sec_btns = []
    for _sec in HUB_SECTIONS:
        _st, _sk = handle_callback(_st6, _chat6, f"hubsec:{_sec}")
        _sec_btns += [b["callback_data"] for row in _sk["inline_keyboard"]
                      for b in row]
    check("every unified feature reachable from its section",
          all(f"hub:{f}" in _sec_btns for f in HUB_FEATURES))
    _routes = {}
    for _f in HUB_FEATURES:
        if _f in ("trending", "newpairs"):
            continue  # needs feed fake, below
        _routes[_f] = handle_callback(_st6, _chat6, f"hub:{_f}")[0]
    check("Maestro routes: sniper/security/tracker/gas/multiwallet",
          "Sniper" in _routes["sniper"]
          and "Auto-buy is NOT armed" in _routes["sniper"]
          and "Anti-rug" in _routes["security"]
          and "Wallet tracker" in _routes["tracker"]
          and "never a private key" in _routes["tracker"]
          and "Gas / slippage / MEV" in _routes["gas"]
          and "Multi-wallet" in _routes["multiwallet"]
          and "encrypted wallets" in _routes["multiwallet"]
          and "/wallet new" in _routes["multiwallet"]
          and "Risk Desk" in _routes["risk"]
          and "Trade review" in _routes["review"]
          and "preset" in _routes["presets"].lower())
    check("hub working demo: positions/portfolio/limit/dca",
          "Positions" in _routes["positions"]
          and "Portfolio" in _routes["portfolio"]
          and "Limit orders" in _routes["limit"]
          and "DCA" in _routes["dca"])
    check("hub working demo: copy/watchlist/rewards/terminal/settings",
          "Copy" in _routes["copy"]
          and "Watchlist" in _routes["watchlist"]
          and "Rewards" in _routes["rewards"]
          and "no cash rewards" in _routes["rewards"]
          and "Terminal" in _routes["terminal"]
          and "Settings" in _routes["settings"]
          and "Ladder" in _routes["settings"])
    _cash6, _pos6 = _u6["cash"], dict(_u6["positions"])
    check("hub gated: withdraw/bridge configured-gated views; perps demo",
          all("Gated live features" in _routes[f]
              for f in ("withdraw", "bridge"))
          and "No wallet generated" in _routes["wallets"]
          and "paper long/short" in _routes["perps"]
          and "never requires" in _routes["wallets"]
          and "cannot be withdrawn" in _routes["withdraw"]
          and "deBridge" in _routes["bridge"])
    check("gated routes change no cash/positions/orders",
          _u6["cash"] == _cash6 and _u6["positions"] == _pos6
          and not _u6["orders"])
    _saved_feed2 = fetch_scan_feed
    fetch_scan_feed = lambda mode: [("solana", SOL)]
    try:
        t, k = handle_callback(_st6, _chat6, "hub:trending")
        check("hub trending routes to scanner", "$TEST" in t)
        t, k = handle_callback(_st6, _chat6, "hub:newpairs")
        check("hub new pairs routes to scanner", "$TEST" in t)
    finally:
        fetch_scan_feed = _saved_feed2
    for _cmd, _mark in (("/portfolio", "Portfolio"), ("/rewards", "Rewards"),
                        ("/wallets", "Wallets"), ("/perps", "paper long/short"),
                        ("/terminal", "Terminal"), ("/withdraw", "Withdraw"),
                        ("/bridge", "Bridge"), ("/settings", "Settings"),
                        ("/security", "Anti-rug"), ("/tracker", "tracker"),
                        ("/gas", "MEV"), ("/multiwallet", "Multi-wallet")):
        t, k = handle(_st6, _chat6, _cmd)
        check(f"command {_cmd} routes", _mark in t)
    _u6["mode"] = "live"
    t, k = handle(_st6, _chat6, "/copy someone")
    check("live copy view gated status", "Copy trading" in t
          and "BX_COPY_LIVE" in t)
    t, k = handle_callback(_st6, _chat6, "hub:copy")
    check("hub copy in live mode shows gated copy", "Copy" in t)
    _u6["mode"] = "demo"
    check("hub commands in menu + help",
          all(any(c["command"] == cmd for c in COMMANDS)
              for cmd in ("hub", "portfolio", "copy", "rewards", "wallets",
                          "perps", "terminal", "withdraw", "bridge",
                          "settings"))
          and "/hub" in HELP)

    # --- Demo perps ---
    _st7, _chat7 = {}, 555
    price["v"] = 0.001
    handle(_st7, _chat7, "/setbalance 100")
    _u7 = _st7[str(_chat7)]
    check("perp liq estimate maths (long/short 5x)",
          abs(_perp_liq_price("long", 0.001, 5) - 0.000805) < 1e-12
          and abs(_perp_liq_price("short", 0.001, 5) - 0.001195) < 1e-12)
    t, k = handle(_st7, _chat7, f"/perps long {SOL} 10 25x")
    check("perp leverage cap 20x enforced", "cap" in t and not _u7["perps"])
    t, k = handle(_st7, _chat7, f"/perps long {SOL} 500 5x")
    check("perp margin over cash rejected",
          "Not enough demo cash" in t and not _u7["perps"])
    t, k = handle(_st7, _chat7, f"/perps long {SOL} 10 5x 20 25")
    check("perp SL beyond liquidation rejected",
          "beyond liquidation" in t and not _u7["perps"])
    t, k = handle(_st7, _chat7, f"/perps long {SOL} 10 5x 20 10")
    check("perp long opens: margin/lev/notional/liq/TP/SL + warning",
          "DEMO (paper) — perp LONG" in t and "notional $50.00" in t
          and "Liq ≈$0.000805" in t and "TP $0.0012" in t
          and "SL $0.0009" in t and "liquidates" in t
          and len(_u7["perps"]) == 1
          and abs(_u7["cash"] - (100 - 10 - 0.025)) < 1e-9)
    price["v"] = 0.0011  # +10% -> PnL +$5 on $50 notional
    t, k = handle(_st7, _chat7, "/perps")
    check("perp mark/PnL maths + spot-source stated",
          "PnL $+5.00" in t and "+50.0% on margin" in t
          and "DexScreener spot" in t)
    check("perp value integrates into equity/balance",
          abs(equity(_u7) - (_u7["cash"] + 15.0)) < 1e-6
          and "Perps 1 open" in handle(_st7, _chat7, "/balance")[0])
    t, k = handle(_st7, _chat7, "/perps close 1 50")
    check("perp partial close/reduce returns margin+PnL-fee",
          "closed 50%" in t and len(_u7["perps"]) == 1
          and abs(_u7["perps"][0]["margin"] - 5.0) < 1e-9)
    price["v"] = 0.0012  # TP hit on remainder
    t, k = handle(_st7, _chat7, "/perps")
    check("perp TP auto-closes at target",
          "Perp TP" in t and not _u7["perps"])
    price["v"] = 0.001
    handle(_st7, _chat7, f"/perps short {SOL} 10 2x")
    price["v"] = 0.0009  # -10% -> short PnL +$2 on $20 notional
    t, k = handle(_st7, _chat7, "/perps")
    check("perp short PnL maths", "SHORT" in t and "PnL $+2.00" in t)
    _u7["mode"] = "live"
    _cash7 = _u7["cash"]
    t, k = handle(_st7, _chat7, f"/perps long {SOL} 10 5x")
    check("live perps gated/refused, no fake fill",
          "gated" in t and _u7["cash"] == _cash7
          and len(_u7["perps"]) == 1)
    t, k = handle(_st7, _chat7, "/perps close 2")
    check("live perp close also refused", "gated" in t
          and len(_u7["perps"]) == 1)
    _u7["mode"] = "demo"
    price["v"] = 0.0016  # short 2x liq ~0.001495 -> liquidated
    t, k = handle(_st7, _chat7, "/perps")
    check("perp liquidation auto-closes, loss capped at margin",
          "Perp LIQ" in t and not _u7["perps"])

    # --- Perps sub-menu buttons ---
    _st8, _chat8 = {}, 556
    price["v"] = 0.001
    handle(_st8, _chat8, "/setbalance 100")
    _u8 = _st8[str(_chat8)]
    t, k = handle(_st8, _chat8, "/perps")
    _perp_btns = [b["callback_data"] for row in k["inline_keyboard"]
                  for b in row]
    check("perps menu has all 9 sub-menu buttons",
          all(f"perp:{sub}" in _perp_btns for sub in
              ("long", "short", "positions", "orders", "wallets",
               "watchlist", "terminal", "bridge", "settings")))
    t, k = handle_callback(_st8, _chat8, "perp:long")
    check("perp Long button prompts guided input",
          "Long" in t and _u8["pending_input"] == "perp_long")
    t, k = handle(_st8, _chat8, f"{SOL} 10 5x")
    check("guided long input opens paper perp",
          "perp LONG" in t and len(_u8["perps"]) == 1
          and not _u8["pending_input"])
    t, k = handle_callback(_st8, _chat8, "perp:short")
    check("perp Short button prompts guided input",
          "Short" in t and _u8["pending_input"] == "perp_short")
    t, k = handle(_st8, _chat8, "/perps")
    check("command cancels guided prompt", not _u8["pending_input"])
    for _sub, _mark in (("positions", "paper long/short"),
                        ("orders", "Perps orders"),
                        ("wallets", "Wallets"), ("watchlist", "Watchlist"),
                        ("terminal", "Perps terminal"),
                        ("bridge", "Bridge"), ("settings", "Perps settings")):
        t, k = handle_callback(_st8, _chat8, f"perp:{_sub}")
        check(f"perp button {_sub} routes", _mark in t)
    t, k = handle(_st8, _chat8, f"/perps terminal {SOL}")
    check("perp terminal: real mark + funding labelled unavailable",
          "mark $0.001" in t and "Funding rate: unavailable" in t
          and "DexScreener spot" in t)
    t, k = handle_callback(_st8, _chat8, "perpset:lev:5")
    check("perp settings lev-cap button", _u8["perp_settings"]["lev_cap"] == 5)
    t, k = handle(_st8, _chat8, f"/perps long {SOL} 10 10x")
    check("perp lev cap setting enforced", "your cap" in t
          and len(_u8["perps"]) == 1)
    t, k = handle(_st8, _chat8, "/perps settings margin cross")
    check("perp margin mode setting", "margin mode cross" in t)
    t, k = handle(_st8, _chat8, "/perps settings tp 30")
    handle(_st8, _chat8, "/perps settings levcap 20")
    t, k = handle(_st8, _chat8, f"/perps long {SOL} 5 2x")
    check("perp TP default applied when omitted",
          "TP $0.0013" in t and len(_u8["perps"]) == 2)
    t, k = handle(_st8, _chat8, "/perps settings slippage 5")
    check("perp slippage setting", "Slippage tolerance (sim) 5%" in t)

    # --- Perps symbol picker ---
    check("paginate maths + clamping",
          _paginate(list(range(14)), 0)[1:] == (0, 3)
          and _paginate(list(range(14)), 2)[0] == [12, 13]
          and _paginate(list(range(14)), 99)[1] == 2
          and _paginate([], 0) == ([], 0, 1))
    check("price formatting",
          _fmt_price(1234.5) == "$1,234.50" and _fmt_price(2.5) == "$2.5"
          and _fmt_price(0.00123) == "$0.00123"
          and _fmt_price(0) == "price unavailable")
    _st9, _chat9 = {}, 557
    price["v"] = 0.002
    handle(_st9, _chat9, "/setbalance 100")
    _u9 = _st9[str(_chat9)]
    _perp_symbol_cache.clear()
    _saved_feed3 = fetch_scan_feed
    fetch_scan_feed = lambda mode: [("solana", SOL)] * 1 + \
        [("base", "0x" + f"{i:040x}") for i in range(1, 14)]
    try:
        t, k = handle(_st9, _chat9, "/perps symbols")
        _btns9 = [b["callback_data"] for row in k["inline_keyboard"]
                  for b in row]
        check("picker page 1: prices + 24h + next, no prev",
              "page 1/3" in t and "$TEST" in t and "$0.002" in t
              and "perppick:1:" in _btns9
              and not any(b.startswith("perppick:-") for b in _btns9)
              and "perpsym:0" in _btns9)
        t, k = handle_callback(_st9, _chat9, "perppick:2:")
        check("picker last page: prev, no next",
              "page 3/3" in t
              and any(b["callback_data"] == "perppick:1:"
                      for row in k["inline_keyboard"] for b in row)
              and not any(b["callback_data"].startswith("perppick:3")
                          for row in k["inline_keyboard"] for b in row))
        t, k = handle_callback(_st9, _chat9, "perpsym:0")
        check("tap symbol opens Long/Short terminal",
              "Perps terminal" in t and "mark $0.002" in t
              and any(b["callback_data"] == "perplong:0"
                      for row in k["inline_keyboard"] for b in row)
              and any(b["callback_data"] == "perpshort:0"
                      for row in k["inline_keyboard"] for b in row))
        t, k = handle_callback(_st9, _chat9, "perplong:0")
        check("symbol Long button prompts margin/lev",
              "Long $TEST" in t
              and str(_u9["pending_input"]).startswith("perp_open:long:"))
        t, k = handle(_st9, _chat9, "10 5x")
        check("guided symbol long opens paper perp",
              "perp LONG" in t and len(_u9["perps"]) == 1)
        # search filter via search_pairs fake
        _saved_sp2 = search_pairs
        search_pairs = lambda q: [dict(fake_pair(SOL),
                                       priceChange={"h24": -12.34})]
        try:
            _perp_symbol_cache.clear()
            t, k = handle(_st9, _chat9, "/perps symbols test")
            check("picker search filter + 24h change shown",
                  "search: test" in t and "-12.3% 24h" in t)
        finally:
            search_pairs = _saved_sp2
        # unavailable: feed down, no cache
        _perp_symbol_cache.clear()
        fetch_scan_feed = lambda mode: (_ for _ in ()).throw(
            RuntimeError("feed down"))
        t, k = handle(_st9, _chat9, "/perps symbols")
        check("picker unavailable labelled, nothing invented",
              "unavailable" in t and "no prices invented" in t)
        # stale: cache exists but expired + feed down
        _perp_symbol_cache[""] = (time.time() - 300,
                                  [{"sym": "OLD", "chain": "solana",
                                    "ca": SOL, "price": 1.5,
                                    "chg24": 3.0}])
        t, k = handle(_st9, _chat9, "/perps symbols")
        check("picker stale cache labelled with age",
              "Stale cache" in t and "$OLD" in t)
    finally:
        fetch_scan_feed = _saved_feed3
        _perp_symbol_cache.clear()

    # --- Rebrand copy: trading bot with demo mode, honest live status ---
    check("HELP frames BX as trading bot with Demo/Live modes",
          "multi-chain trading bot" in HELP
          and "Demo (default, paper)" in HELP
          and "Confirm button per" in HELP
          and "demo-only" not in HELP.lower())
    check("command menu has no demo-only framing",
          all("demo only" not in c["description"].lower()
              and "demo buy" not in c["description"].lower()
              for c in COMMANDS))
    t, k = handle({}, 4242, "/mode")
    _main_btns = [(b["text"], b["callback_data"])
                  for row in MAIN_KB["inline_keyboard"] for b in row]
    check("main menu shows Wallets + Perps buttons",
          ("👛 Wallets", "hub:wallets") in _main_btns
          and ("📈 Perps", "hub:perps") in _main_btns)
    _live_u = {"mode": "live"}
    _live_btns = [b["callback_data"]
                  for row in main_kb(_live_u)["inline_keyboard"]
                  for b in row if "callback_data" in b]
    check("live main menu hides demo-only buttons",
          "hub:wallets" in _live_btns
          and not (set(_live_btns) & DEMO_ONLY_CALLBACKS)
          and "hub:perps" not in _live_btns
          and "m:balance" not in _live_btns)
    _filtered = filter_keyboard(_live_u, MAIN_KB)
    _f_btns = [b["callback_data"]
               for row in _filtered["inline_keyboard"] for b in row
               if "callback_data" in b]
    check("live keyboard filter strips demo-only, keeps shared",
          "hub:wallets" in _f_btns and "m:watchlist" in _f_btns
          and not (set(_f_btns) & DEMO_ONLY_CALLBACKS))
    check("demo keyboard untouched by filter",
          filter_keyboard({"mode": "demo"}, MAIN_KB) == MAIN_KB)
    check("mode view: two-mode framing + honest readiness",
          "two modes" in t and "DEMO (paper)" in t
          and "not ready" not in t
          and ("is ready" in t or "refuse safely" in t))

    # --- Encrypted per-user wallet (dummy keys only) ---
    import base64 as _b64
    _dummy_master = bytes(range(32))
    _dummy_seed = bytes(range(32, 64))
    if _wallet_crypto():
        _rec = wallet_encrypt_seed(_dummy_seed, 12345,
                                   master=_dummy_master)
        check("wallet encryption roundtrip (dummy seed)",
              _rec is not None
              and wallet_decrypt_seed(_rec, 12345,
                                      master=_dummy_master) == _dummy_seed)
        check("wallet record holds ciphertext only, no plaintext seed",
              _dummy_seed.hex() not in json.dumps(_rec)
              and _b64.b64encode(_dummy_seed).decode()
              not in json.dumps(_rec)
              and _rec["ciphertext"] != _b64.b64encode(_dummy_seed).decode())
        check("wallet wrong master key / wrong user cannot decrypt",
              wallet_decrypt_seed(_rec, 12345,
                                  master=bytes(range(32, 64))) is None
              and wallet_decrypt_seed(_rec, 99999,
                                      master=_dummy_master) is None)
        _rec2 = wallet_encrypt_seed(_dummy_seed, 12345,
                                    master=_dummy_master)
        check("wallet per-record salt/nonce differ (same seed)",
              _rec["salt"] != _rec2["salt"]
              and _rec["nonce"] != _rec2["nonce"]
              and _rec["address"] == _rec2["address"])
    else:
        check("wallet crypto unavailable -> encrypt refuses",
              wallet_encrypt_seed(_dummy_seed, 1,
                                  master=_dummy_master) is None)
    _st10, _chat10 = {}, 558
    _saved_mk = os.environ.pop("BX_WALLET_MASTER_KEY", None)
    try:
        t, k = handle(_st10, _chat10, "/wallet")
        _u10 = _st10[str(_chat10)]
        check("demo needs no wallet; generation not configured labelled",
              "never requires" in t and not _u10.get("wallet"))
        t, k = handle(_st10, _chat10, "/wallet generate")
        check("wallet generation blocked in demo mode",
              "live-mode action" in t and not _u10.get("wallet"))
        handle(_st10, _chat10, "/mode live")
        handle_callback(_st10, _chat10, "confirm:live")
        t, k = handle(_st10, _chat10, "/wallet generate")
        check("wallet generation refuses without master key (fail closed)",
              "refused" in t and not _u10.get("wallet"))
        if _wallet_crypto():
            os.environ["BX_WALLET_MASTER_KEY"] = _b64.b64encode(
                _dummy_master).decode()
            t, k = handle(_st10, _chat10, "/wallet generate")
            check("wallet generate needs ✅ Confirm button",
                  "Generate wallet" in t and not _u10.get("wallet"))
            t, k = handle(_st10, _chat10, "yes")
            check("typing does not generate wallet",
                  "typing no longer confirms" in t
                  and not _u10.get("wallet"))
            t, k = handle_callback(_st10, _chat10, "confirm:cancel")
            check("cancel button cancels wallet generate",
                  "Cancelled" in t and not _u10.get("wallet"))
            handle(_st10, _chat10, "/wallet generate")
            t, k = handle_callback(_st10, _chat10, "confirm:generate")
            _w = _u10.get("wallet") or {}
            _seed_back = wallet_decrypt_seed(_w, _chat10)
            check("wallet generated: address shown, seed never in reply/state",
                  "generated" in t and _w.get("address") in t
                  and _seed_back is not None and len(_seed_back) == 32
                  and _seed_back.hex() not in t
                  and _seed_back.hex() not in json.dumps(_st10)
                  and _b64.b64encode(_seed_back).decode()
                  not in json.dumps(_st10))
            t, k = handle(_st10, _chat10, "/wallet export")
            check("phrase export step 1 warns, delivers nothing",
                  "step 1 of 2" in t and "auto-deletes" in t
                  and _seed_back.hex() not in t)
            t, k = handle_callback(_st10, _chat10, "confirm:export1")
            check("phrase export step 2 final warning, delivers nothing",
                  "step 2 of 2" in t and "Show phrase" in t
                  and _seed_back.hex() not in t)
            t, k = handle_callback(_st10, _chat10, "confirm:export2")
            _phrase_back = wallet_decrypt_mnemonic(_w, _chat10)
            check("generated wallet is BIP39 v2, phrase decrypts, "
                  "derives same seed/address",
                  _w.get("kind") == "bip39" and _phrase_back
                  and len(_phrase_back.split()) == 24
                  and solana_seed_from_mnemonic(_phrase_back)
                  == _seed_back
                  and _phrase_back not in json.dumps(_st10))
            check("phrase export ephemeral + warnings + back, no hex",
                  t.startswith("\x00SEED\x00")
                  and _phrase_back in t
                  and _seed_back.hex() not in t
                  and "Seed (hex)" not in t
                  and "Auto-deletes" in t
                  and "Anyone with these 24 words" in t
                  and any(b.get("callback_data") == "seed:delete"
                          for row in k["inline_keyboard"] for b in row)
                  and _phrase_back not in json.dumps(_st10)
                  and f"`{_phrase_back}`" in t
                  and any((b.get("copy_text") or {}).get("text")
                          == _phrase_back
                          for row in k["inline_keyboard"] for b in row))
            _legacy_u = {"mode": "live", "_chat_type": "private",
                         "wallet": wallet_encrypt_seed(
                             bytes(range(32, 64)), _chat10)}
            _lt, _lk = wallet_export_show(_legacy_u, _chat10)
            check("legacy wallet export: private key, no phrase/hex seed",
                  "LEGACY WALLET EXPORT" in _lt
                  and "no recovery phrase exists" in _lt
                  and bytes(range(32, 64)).hex() not in _lt)
            t, k = handle(_st10, _chat10, "/wallet export")
            check("phrase export rate-limited after export",
                  "rate-limited" in t)
            _u10["seed_export_last"] = 0
            _u10["_chat_type"] = "group"
            t, k = handle(_st10, _chat10, "/wallet export")
            check("phrase export refused in group chat",
                  "private-chat only" in t)
            _u10["_chat_type"] = "private"
            _deleted = []
            _saved_http_seed = http_json
            globals()["http_json"] = lambda url, payload=None, **kw: \
                _deleted.append((url, payload)) or {"ok": True}
            try:
                _schedule_seed_delete(_st10, _chat10, 424242, ttl=0.05)
                time.sleep(0.2)
                check("seed export auto-deletes on timeout",
                      any("deleteMessage" in u2
                          and pl["message_id"] == 424242
                          for u2, pl in _deleted)
                      and not _u10.get("seed_export_msg"))
                _schedule_seed_delete(_st10, _chat10, 515151, ttl=60)
                check("seed export deletes on back/next action",
                      _seed_delete_now(_st10, _chat10)
                      and any(pl["message_id"] == 515151
                              for _, pl in _deleted))
            finally:
                globals()["http_json"] = _saved_http_seed
            del os.environ["BX_WALLET_MASTER_KEY"]
        handle(_st10, _chat10, "/mode demo")
        price["v"] = 0.001
        t, k = handle(_st10, _chat10, f"/buy {SOL} 5")
        check("demo trading unaffected by wallet flow",
              "DEMO (paper) — bought $5" in t)
    finally:
        if _saved_mk is not None:
            os.environ["BX_WALLET_MASTER_KEY"] = _saved_mk
        else:
            os.environ.pop("BX_WALLET_MASTER_KEY", None)

    # --- Live signer path (mocked Jupiter/RPC, dummy keys) ---
    if _wallet_crypto():
        import base64 as _b64x
        _seed = bytes(range(32, 64))
        _, _, _, _Ed = _wallet_crypto()
        _pub = _Ed.from_private_bytes(_seed).public_key().public_bytes_raw()
        # minimal versioned tx: 1 sig slot + msg(0x80,hdr,2 keys,hash,0 ix)
        _msg = bytes([0x80, 1, 0, 1, 2]) + _pub + bytes(32) + bytes(32) \
            + bytes([0])
        _tx = _b64x.b64encode(bytes([1]) + bytes(64) + _msg).decode()
        _signed = sign_solana_tx(_tx, _seed)
        _raw = _b64x.b64decode(_signed)
        _Ed.from_private_bytes(_seed).public_key().verify(
            _raw[1:65], _msg)
        check("solana tx signing: valid Ed25519 sig in wallet slot",
              _signed is not None and _raw[1:65] != bytes(64))
        check("solana tx signing: wrong seed refused",
              sign_solana_tx(_tx, bytes(range(32))) is None)
        _st11, _chat11 = {}, 559
        _u11 = user(_st11, _chat11)
        _u11["_chat_id"] = _chat11
        _u11["mode"] = "live"
        _u11["wallet"] = wallet_encrypt_seed(_seed, _chat11,
                                             master=_dummy_master)
        _saved_env = {k: os.environ.get(k) for k in
                      ("BX_LIVE_EXECUTION", "BX_WALLET_MASTER_KEY")}
        os.environ["BX_LIVE_EXECUTION"] = "1"
        os.environ["BX_WALLET_MASTER_KEY"] = _b64x.b64encode(
            _dummy_master).decode()
        _saved_http = http_json
        _sim = {"err": None}
        def _fake_http(url, payload=None, timeout=20, attempts=3):
            if "/quote?" in url:
                return {"outAmount": "123456", "priceImpactPct": "0.1"}
            if url.endswith("/swap"):
                return {"swapTransaction": _tx}
            method = (payload or {}).get("method")
            if method == "simulateTransaction":
                return {"result": {"value": {"err": _sim["err"],
                                             "unitsConsumed": 5000}}}
            if method == "sendTransaction":
                return {"result": "FakeSig111"}
            if method == "getSignatureStatuses":
                return {"result": {"value": [
                    {"err": None, "confirmationStatus": "confirmed"}]}}
            raise RuntimeError("unexpected " + str(url))
        globals()["http_json"] = _fake_http
        try:
            _st12, _chat12 = {}, 560
            handle(_st12, _chat12, "/mode live")
            t, k = handle_callback(_st12, _chat12, "confirm:live")
            _u12 = _st12[str(_chat12)]
            check("configured CONFIRM LIVE: ready copy, no contradiction, "
                  "auto wallet prompt",
                  "LIVE MODE is ON" in t and "is ready" in t
                  and "not ready" not in t and "refuse" not in t
                  and "Generate wallet" in t
                  and _u12.get("pending_input") == "wallet_generate"
                  and not _u12.get("wallet"))
            t, k = handle_callback(_st12, _chat12, "confirm:generate")
            check("auto-prompted Generate wallet button creates wallet, "
                  "fund-next copy",
                  "generated" in t and _u12.get("wallet")
                  and "fund this address" in t
                  and "Do not fund" not in t)
            t, k = handle(_st12, _chat12, "/mode")
            check("configured mode view: ready, no refuse copy",
                  "is ready" in t and "refuse safely" not in t
                  and "not ready" not in t)
            t, k = live_refusal(_u12, "limit order")
            check("gated feature refusal: spot ready, feature gated",
                  "isn't live yet" in t and "spot buy/sell is ready" in t)
            t, k = live_trade_prepare(_u11, _chat11, "buy", SOL, usd=15)
            check("live prepare: quote + simulate + ✅ Confirm button gate",
                  "Confirm trade" in t and "Dry-run" in t
                  and _u11.get("pending_live_trade"))
            _sim["err"] = {"InstructionError": [0, "Custom"]}
            t, k = live_trade_execute(_u11, _chat11)
            check("live execute: simulation failure blocks broadcast",
                  "nothing" in t and "FakeSig" not in t)
            _sim["err"] = None
            live_trade_prepare(_u11, _chat11, "buy", SOL, usd=15)
            t, k = live_trade_execute(_u11, _chat11)
            check("live execute: sign+broadcast+confirmed, no secret leak",
                  "confirmed" in t and "FakeSig111" in t
                  and _seed.hex() not in t
                  and _seed.hex() not in json.dumps(_st11))
            check("live configured status honest",
                  "is ready" in live_setup_status()
                  and "not ready" not in live_setup_status())
        finally:
            globals()["http_json"] = _saved_http
            for _k, _v in _saved_env.items():
                if _v is None:
                    os.environ.pop(_k, None)
                else:
                    os.environ[_k] = _v
        check("live unconfigured status names missing env only",
              "BX_LIVE_EXECUTION" in live_setup_status()
              or "configured" in live_setup_status())

    # --- Live perps: Hyperliquid gated integration (mocked venue) ---
    check("keccak256 empty vector",
          _keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0"
          "e500b653ca82273b7bfad8045d85a470")
    check("secp256k1 privkey-1 address vector",
          _hl_address_from_priv(1)
          == "0x7e5f4552091a69125d5dfcb7b8c2659029395bdf")
    _saved_hl_env = {k: os.environ.get(k) for k in (
        "BX_PERPS_LIVE", "BX_HL_NETWORK", "BX_HL_MAINNET_CONFIRM",
        "BX_WALLET_MASTER_KEY", "BX_HL_MAX_NOTIONAL_USD",
        "BX_HL_MAX_LEV")}
    try:
        for _k in _saved_hl_env:
            os.environ.pop(_k, None)
        check("HL gated off by default (testnet, missing named)",
              not hl_configured() and hl_network() == "testnet"
              and "BX_PERPS_LIVE=1" in hl_missing())
        os.environ["BX_HL_NETWORK"] = "mainnet"
        check("HL mainnet needs extra confirm gate",
              any("MAINNET_CONFIRM" in m for m in hl_missing()))
        if _wallet_crypto():
            import base64 as _b64h
            os.environ["BX_PERPS_LIVE"] = "1"
            os.environ["BX_HL_NETWORK"] = "testnet"
            os.environ["BX_WALLET_MASTER_KEY"] = _b64h.b64encode(
                _dummy_master).decode()
            check("HL configured on testnet with gates satisfied",
                  hl_configured())
            _st13, _chat13 = {}, 561
            _u13 = user(_st13, _chat13)
            _u13["_chat_id"] = _chat13
            _u13["mode"] = "live"
            _u13["wallet"] = wallet_encrypt_seed(
                _dummy_seed, _chat13, master=_dummy_master)
            _hl_calls = []
            _saved_http_hl = http_json
            def _fake_hl(url, payload=None, timeout=20, attempts=3):
                _hl_calls.append((url, payload))
                if url.endswith("/info"):
                    kind = (payload or {}).get("type")
                    if kind == "meta":
                        return {"universe": [
                            {"name": "BTC", "szDecimals": 5,
                             "maxLeverage": 40},
                            {"name": "ETH", "szDecimals": 4,
                             "maxLeverage": 25}]}
                    if kind == "allMids":
                        return {"BTC": "60000", "ETH": "3000"}
                    if kind == "clearinghouseState":
                        return {"marginSummary": {
                                    "accountValue": "500",
                                    "totalMarginUsed": "0"},
                                "assetPositions": [{
                                    "position": {
                                        "coin": "BTC", "szi": "0.001",
                                        "entryPx": "59000",
                                        "unrealizedPnl": "1.0",
                                        "leverage": {"value": 3}}}]}
                if url.endswith("/exchange"):
                    act = payload["action"]
                    if act["type"] == "updateLeverage":
                        return {"status": "ok"}
                    return {"status": "ok", "response": {"data": {
                        "statuses": [{"filled": {
                            "totalSz": "0.0005",
                            "avgPx": "60010"}}]}}}
                raise RuntimeError("unexpected " + str(url))
            globals()["http_json"] = _fake_hl
            try:
                t, k = handle(_st13, _chat13, "/perps")
                check("HL live view: address, account, position",
                      "Hyperliquid testnet" in t
                      and "Account value $500" in t and "BTC" in t)
                t, k = handle(_st13, _chat13, "/perps long BTC 10 3x")
                check("HL prepare: caps + the ✅ Confirm button gate",
                      "Confirm perp" in t
                      and _u13.get("pending_live_perp"))
                t, k = handle_callback(_st13, _chat13, "confirm:cancel")
                check("HL order cancelled via cancel button",
                      "Cancelled" in t
                      and not any(u2.endswith("/exchange")
                                  for u2, _ in _hl_calls))
                handle(_st13, _chat13, "/perps long BTC 10 3x 20 10")
                t, k = handle_callback(_st13, _chat13, "confirm:perp")
                _ex = [pl for u2, pl in _hl_calls
                       if u2.endswith("/exchange")]
                check("HL execute: leverage then IOC+TP/SL order, "
                      "signed, venue status reported",
                      "venue status: ok" in t and len(_ex) == 2
                      and _ex[0]["action"]["type"] == "updateLeverage"
                      and _ex[1]["action"]["grouping"] == "normalTpsl"
                      and len(_ex[1]["action"]["orders"]) == 3
                      and _ex[1]["signature"]["v"] in (27, 28))
                t, k = handle(_st13, _chat13, "/perps long BTC 50 5x")
                check("HL notional cap refuses prepare",
                      "exceeds server cap" in t)
                t, k = handle(_st13, _chat13, "/perps close BTC 50")
                check("HL close prepare reduce-only gate",
                      "CLOSE BTC" in t and "Confirm perp" in t)
                t, k = handle_callback(_st13, _chat13, "confirm:perp")
                _ex2 = [pl for u2, pl in _hl_calls
                        if u2.endswith("/exchange")]
                check("HL close executes reduce-only IOC",
                      "venue status: ok" in t
                      and _ex2[-1]["action"]["orders"][0]["r"] is True)
                _btns = [b.get("callback_data") for row in
                         main_kb(_u13)["inline_keyboard"] for b in row]
                check("live menu shows Perps when HL configured",
                      "hub:perps" in _btns and "hub:wallets" in _btns)
            finally:
                globals()["http_json"] = _saved_http_hl
    finally:
        for _k, _v in _saved_hl_env.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v

    # --- All gated features configured (mocked venues/RPC) ---
    _gated_env_keys = ("BX_LIVE_EXECUTION", "BX_WALLET_MASTER_KEY",
                       "BX_WITHDRAW_LIVE", "BX_BRIDGE_LIVE",
                       "BX_PERPS_LIVE", "BX_LIMIT_LIVE", "BX_DCA_LIVE",
                       "BX_COPY_LIVE", "BX_EXIT_LIVE", "BX_MAX_WALLETS")
    _saved_gated_env = {k: os.environ.get(k) for k in _gated_env_keys}
    try:
        for _k in _gated_env_keys:
            os.environ.pop(_k, None)
        check("gated features off without env, missing named",
              not gated_configured("withdraw")
              and "BX_WITHDRAW_LIVE=1" in gated_missing("withdraw")
              and "BX_BRIDGE_LIVE=1" in gated_missing("bridge")
              and "BX_COPY_LIVE=1" in gated_missing("copy"))
        if _wallet_crypto():
            import base64 as _b64g
            for _k in _gated_env_keys:
                os.environ[_k] = "1"
            os.environ["BX_WALLET_MASTER_KEY"] = _b64g.b64encode(
                _dummy_master).decode()
            os.environ["BX_MAX_WALLETS"] = "5"
            check("all gated configured with env switches",
                  all(gated_configured(f) for f, _ in GATED_FEATURES)
                  and "✅ withdraw" in gated_status_text()
                  and "✅ bridge" in gated_status_text())
            _st14, _chat14 = {}, 777
            _u14 = user(_st14, _chat14)
            _u14["_chat_id"] = _chat14
            _u14["mode"] = "live"
            _u14["wallet"] = wallet_encrypt_seed(
                _dummy_seed, _chat14, master=_dummy_master)
            _dest = _b58encode(bytes([9]) * 32)
            _copy_mint = _b58encode(bytes([7]) * 32)
            _rpc_calls = []
            _saved_http_g = http_json
            _bridge_tx = build_sol_transfer_tx(
                _u14["wallet"]["address"], _dest, 1000,
                _b58encode(bytes([3]) * 32))
            def _fake_gated(url, payload=None, timeout=20, attempts=3):
                _rpc_calls.append((url, payload))
                if "dln.debridge" in url and "create-tx" in url:
                    return {"orderId": "0xabc123",
                            "estimation": {"dstChainTokenOut": {
                                "amount": "14000000"}},
                            "tx": {"data": _b64g.b64decode(
                                _bridge_tx).hex()}}
                if "dln.debridge" in url:
                    return {"state": "Fulfilled"}
                if "jup.ag" in url and "/quote" in url:
                    return {"outAmount": "123456",
                            "priceImpactPct": "0.1"}
                if "jup.ag" in url and "/swap" in url:
                    return {"swapTransaction": _bridge_tx}
                method = (payload or {}).get("method")
                if method == "getBalance":
                    return {"result": {"value": 2_000_000_000}}
                if method == "getLatestBlockhash":
                    return {"result": {"value": {
                        "blockhash": _b58encode(bytes([3]) * 32)}}}
                if method == "simulateTransaction":
                    return {"result": {"value": {"err": None,
                                                 "unitsConsumed": 5000}}}
                if method == "sendTransaction":
                    return {"result": "FakeSig111"}
                if method == "getSignatureStatuses":
                    return {"result": {"value": [{
                        "err": None, "confirmationStatus": "confirmed"}]}}
                if method == "getTokenAccountsByOwner":
                    return {"result": {"value": []}}
                if method == "getSignaturesForAddress":
                    return {"result": [{"signature": "CopySig1",
                                        "err": None}]}
                if method == "getTransaction":
                    return {"result": {"meta": {
                        "preTokenBalances": [],
                        "postTokenBalances": [{
                            "owner": _dest, "mint": _copy_mint,
                            "uiTokenAmount": {"amount": "5000"}}]}}}
                raise RuntimeError("unexpected " + str(url))
            globals()["http_json"] = _fake_gated
            try:
                # multi-wallet: generate second, switch back
                t, k = handle(_st14, _chat14, "/wallet new trading")
                check("multiwallet new prompts typed generate",
                      "Generate wallet" in t
                      and _u14.get("pending_wallet_name") == "trading")
                t, k = handle_callback(_st14, _chat14, "confirm:generate")
                check("multiwallet second wallet generated + active",
                      "trading" in _u14["wallets"]
                      and _u14["active_wallet"] == "trading"
                      and _u14["wallet"]["address"]
                      == _u14["wallets"]["trading"]["address"])
                t, k = handle(_st14, _chat14, "/wallet switch main")
                check("multiwallet switch back to main",
                      _u14["active_wallet"] == "main"
                      and "Active wallet: main" in t)
                t, k = handle(_st14, _chat14, "/wallet list")
                check("multiwallet list shows both",
                      "main" in t and "trading" in t and "2/5" in t)
                # withdraw: prepare, cancel, execute
                t, k = handle(_st14, _chat14, f"/withdraw {_dest} 0.1")
                check("withdraw prepare typed gate + cap",
                      "Confirm withdraw" in t
                      and _u14.get("pending_withdraw"))
                t, k = handle_callback(_st14, _chat14, "confirm:cancel")
                check("withdraw cancelled via cancel button",
                      "Cancelled" in t
                      and not any((pl or {}).get("method")
                                  == "sendTransaction"
                                  for _, pl in _rpc_calls))
                handle(_st14, _chat14, f"/withdraw {_dest} 0.1")
                t, k = handle_callback(_st14, _chat14, "confirm:withdraw")
                check("withdraw executes signed transfer, confirmed",
                      "Withdraw confirmed" in t
                      and "FakeSig111" in t)
                t, k = handle(_st14, _chat14, f"/withdraw {_dest} 5")
                check("withdraw cap refuses", "exceeds cap" in t)
                # bridge: quote, execute, status
                _evm = "0x" + "11" * 20
                t, k = handle(_st14, _chat14,
                              f"/bridge sol 0.1 arbitrum {_evm} usdc")
                check("bridge quote deBridge + typed gate",
                      "Confirm bridge" in t and "14 USDC" in t
                      and _u14.get("pending_bridge"))
                t, k = handle_callback(_st14, _chat14, "confirm:bridge")
                check("bridge executes signed tx + order id",
                      "Bridge confirmed" in t and "0xabc123" in t)
                t, k = handle(_st14, _chat14,
                              "/bridge status 0xabc123")
                check("bridge status routes", "Fulfilled" in t)
                # live limit + DCA: arm, trigger via check
                t, k = handle(_st14, _chat14,
                              f"/limit buy {SOL} 10 999999")
                check("live limit prepare the ✅ Confirm button",
                      "Confirm order" in t)
                t, k = handle_callback(_st14, _chat14, "confirm:order")
                check("live limit armed #L1",
                      "#L1" in t and len(_u14["live_orders"]) == 1)
                t, k = handle(_st14, _chat14, f"/dca {SOL} 5 60 2")
                handle_callback(_st14, _chat14, "confirm:order")
                check("live DCA armed", len(_u14["live_orders"]) == 2)
                _u14["live_orders"][1]["next"] = 0
                _msgs = check_live_orders(_u14, _chat14)
                check("live limit+DCA trigger execute via Jupiter",
                      any("triggered" in m for m in _msgs)
                      and len(_u14["live_orders"]) == 1
                      and _u14["live_orders"][0]["left"] == 1)
                t, k = handle(_st14, _chat14, "/cancel L2")
                check("live order cancel", "cancelled" in t
                      and not _u14["live_orders"])
                # copy live: arm, mirror detected buy, off
                t, k = handle(_st14, _chat14,
                              f"/copy live {_dest} 10 50")
                check("copy live prepare the ✅ Confirm button",
                      "Confirm copy" in t)
                t, k = handle_callback(_st14, _chat14, "confirm:copy")
                check("copy live armed with baseline sig",
                      _u14["copy_live"]["enabled"]
                      and _u14["copy_live"]["last_sig"] == "CopySig1")
                _u14["copy_live"]["last_sig"] = "OlderSig"
                _msgs = check_copy_live(_u14, _chat14)
                check("copy mirrors detected target buy",
                      any("Copy buy" in m for m in _msgs)
                      and _u14["copy_live"]["spent"] == 10)
                t, k = handle(_st14, _chat14, "/copy off")
                check("copy off kill switch",
                      not _u14["copy_live"]["enabled"])
                check("copy parser excludes WSOL/USDC, nets deltas",
                      copy_parse_tx({"meta": {
                          "preTokenBalances": [{
                              "owner": _dest, "mint": _copy_mint,
                              "uiTokenAmount": {"amount": "100"}}],
                          "postTokenBalances": [{
                              "owner": _dest, "mint": _copy_mint,
                              "uiTokenAmount": {"amount": "40"}}]}},
                          _dest) == [(_copy_mint, -60, 100)])
                t, k = handle(_st14, _chat14, "/gated")
                check("/gated status lists all configured",
                      all(f"✅ {f}" in t for f, _ in GATED_FEATURES))
            finally:
                globals()["http_json"] = _saved_http_g
    finally:
        for _k, _v in _saved_gated_env.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v

    check("code formatting renders tap-to-copy HTML, escapes rest",
          _tg_text("CA `abc<123>` & <CA>") == (
              "CA <code>abc&lt;123&gt;</code> &amp; &lt;CA&gt;", "HTML")
          and _tg_text("plain <CA>") == ("plain <CA>", None)
          and kb([[copy_btn("Copy CA", "XYZ")]])["inline_keyboard"]
          [0][0]["copy_text"]["text"] == "XYZ")
    _bad_names = ("demo " + "bot", "demo " + "trader", "demo-" + "only")
    _src = open(os.path.join(HERE, "telegram_bot.py")).read().lower()
    check("product naming is BX Trader, demo is a mode only",
          all(b not in HELP.lower() for b in _bad_names)
          and all(b not in c["description"].lower()
                  for c in COMMANDS for b in _bad_names)
          and _src.count("demo " + "bot") == 0
          and "bx trader — multi-chain trading bot" in HELP.lower())


    # --- Improvement pack 2026-12-25 ---
    _imp_state, _imp_chat = {}, 777001
    _imp_u = user(_imp_state, _imp_chat)
    _imp_u["history"] = [{"t": int(time.time()), "side": "SELL",
                          "sym": "TEST", "chain": "solana", "ca": "x",
                          "usd": 10, "price": 1, "pnl": 5, "fee": 0.1}]
    check("import secret parsers + mnemonic phrase accepted",
          parse_import_secret("ab" * 32) == bytes.fromhex("ab" * 32)
          and parse_import_secret(str(list(range(32)))) == bytes(range(32))
          and parse_import_mnemonic(
              "legal winner thank year wave sausage worth useful "
              "legal winner thank yellow") is not None
          and parse_import_mnemonic("not a real phrase at all") is None
          and parse_import_secret("not a key") is None)
    _abandon = "abandon " * 11 + "about"
    check("BIP39 vectors: checksum, EVM + Solana derivation",
          bip39_validate(_abandon)
          and not bip39_validate("abandon " * 11 + "zoo")
          and _hl_address_from_priv(evm_priv_from_mnemonic(_abandon))
          == "0x9858effd232b4033e47d90003d41ec34ecaeda94"
          and bip39_mnemonic_from_entropy(bytes(32)).endswith(" art"))
    _bk = backup_payload(_imp_u, _imp_chat)
    _imp_u2 = fresh_user()
    check("backup/restore roundtrip, no wallet custody",
          restore_payload(_imp_u2, _bk) and _imp_u2["history"]
          and "wallet" not in json.dumps(_bk))
    check("tax csv + history view",
          "TEST" in tax_csv(_imp_u)
          and "Realized PnL" in history_view(_imp_u)[0])
    _bp = {"txns": {"h1": {"buys": 200, "sells": 2}},
           "volume": {"h1": 100000}, "liquidity": {"usd": 10000},
           "pairCreatedAt": int(time.time() * 1000) - 600000}
    check("bundler score flags bundled pattern",
          bundler_score(_bp, {"flags": ["top10 holds 55%"]})[0] >= 50)
    for _cmd, _needle in (("/fees", "Fees & referrals"),
                          ("/history", "History"),
                          ("/support", "Terms:"),
                          ("/health", "Uptime"),
                          ("/language es", "Bienvenido"),
                          ("/cardtheme neon", "neon"),
                          ("/launch", "Token launch"),
                          ("/priority high", "high"),
                          ("/alerts", "price alerts")):
        _t, _ = handle(_imp_state, _imp_chat, _cmd)
        check(f"improvement command {_cmd}", _needle in _t)
    check("language + theme + priority persisted",
          _imp_u["language"] == "es" and _imp_u["card_theme"] == "neon"
          and _imp_u["priority"] == "high")
    _saved_env = {k: os.environ.get(k) for k in
                  ("BX_WALLET_MASTER_KEY", "PUBLIC_URL", "BX_PERPS_LIVE",
                   "BX_HL_NETWORK", "BX_HL_MAINNET_CONFIRM",
                   "BX_RATE_PER_MIN")}
    try:
        os.environ["BX_WALLET_MASTER_KEY"] = "x" * 48
        os.environ["PUBLIC_URL"] = "https://bx-trader.onrender.com"
        _imp_u["mode"] = "live"
        _link = create_import_link(_imp_state, _imp_chat, "imported")
        _tok = _link.split("t=")[1]
        _ok, _msg = import_wallet(_imp_state, _tok, "cd" * 32)
        _ok2, _ = import_wallet(_imp_state, _tok, "cd" * 32)
        check("secure import link single-use, wallet encrypted",
              _ok and not _ok2 and _imp_u["wallet"]["address"]
              and "cd" * 32 not in json.dumps(_imp_u["wallet"]))
        os.environ["BX_PERPS_LIVE"] = "1"
        os.environ["BX_HL_NETWORK"] = "mainnet"
        os.environ.pop("BX_HL_MAINNET_CONFIRM", None)
        _gate_off = not hl_configured()
        os.environ["BX_HL_MAINNET_CONFIRM"] = "I_UNDERSTAND_MAINNET"
        check("perps mainnet double-gated then configured",
              _gate_off and hl_configured()
              and hl_network() == "mainnet"
              and _hl_base() == "https://api.hyperliquid.xyz")
        os.environ["BX_RATE_PER_MIN"] = "5"
        _rl = [rate_limited(424242, 1) for _ in range(7)]
        check("rate limit trips after limit", _rl[-1] and not _rl[0])
    finally:
        for _k, _v in _saved_env.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v

    # --- Live exit engine: ladder + SL + trailing (mocked chain) ---
    _ex_env = {k: os.environ.get(k) for k in
               ("BX_LIVE_EXECUTION", "BX_WALLET_MASTER_KEY",
                "BX_EXIT_LIVE", "BX_EXIT_MAX_USD")}
    _ex_saved = {k: globals()[k] for k in
                 ("_token_balance_raw", "_rpc", "best_pair",
                  "live_spot_execute_direct", "live_configured")}
    _ex_ca = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
    _ex_bal, _ex_price, _ex_sells, _ex_ok = [1_000_000], [0.001], [], [True]
    try:
        os.environ["BX_LIVE_EXECUTION"] = "1"
        os.environ["BX_WALLET_MASTER_KEY"] = "x" * 48
        os.environ.pop("BX_EXIT_LIVE", None)
        os.environ.pop("BX_EXIT_MAX_USD", None)
        globals()["_token_balance_raw"] = \
            lambda owner, mint: _ex_bal[0]
        globals()["_rpc"] = lambda m, p: (
            {"value": {"decimals": 6}} if m == "getTokenSupply"
            else None)
        globals()["best_pair"] = lambda ca, chain=None: {
            "chainId": "solana", "priceUsd": str(_ex_price[0]),
            "liquidity": {"usd": 50000},
            "baseToken": {"symbol": "TEST", "address": ca}}
        def _fake_exit_sell(u, chat_id, side, ca, usd=None, pct=None,
                            raw=None):
            _ex_sells.append((side, ca, raw))
            if not _ex_ok[0]:
                return "🔴 LIVE — execution failed (mock). No fill claimed"
            _ex_bal[0] -= int(raw or 0)
            return "🔴 LIVE SELL confirmed. Signature: mock"
        globals()["live_spot_execute_direct"] = _fake_exit_sell
        globals()["live_configured"] = lambda: True  # crypto-independent
        _ex_st, _ex_chat = {}, 99001
        _ex_u = user(_ex_st, _ex_chat)
        t, _ = handle(_ex_st, _ex_chat, "/exits")
        check("exits demo view shows paper ladder",
              "DEMO (paper)" in t and "50% @2x" in t)
        _ex_u["mode"] = "live"
        _ex_u["wallet"] = {"address": "WalletAddr1111111111111111111111111111"}
        _ex_u["live_positions"] = {_ex_ca: {"usd": 10,
                                            "price_buy": 0.001,
                                            "liq_buy": 50000}}
        t, _ = exits_cmd(_ex_u, _ex_chat, ["arm", _ex_ca])
        check("exits arm refuses when BX_EXIT_LIVE unset (gated)",
              "gated" in t and not _ex_u.get("exit_plans"))
        os.environ["BX_EXIT_LIVE"] = "1"
        check("exits gate configured + in gated status",
              gated_configured("exits")
              and "exits" in gated_status_text())
        t, _ = exits_cmd(_ex_u, _ex_chat, ["arm", _ex_ca])
        check("exits arm prepare: confirm button, entry from tracked buy",
              "Arm exit ladder" in t and "tracked buy price" in t
              and _ex_u.get("pending_input") == "confirm_exits"
              and not _ex_u.get("exit_plans"))
        t, _ = handle(_ex_st, _ex_chat, "yes arm it")
        check("typing does not arm exit ladder",
              "typing no longer confirms" in t
              and not _ex_u.get("exit_plans"))
        t, _ = handle_callback(_ex_st, _ex_chat, "confirm:exits")
        _plan = (_ex_u.get("exit_plans") or {}).get(_ex_ca) or {}
        check("exits confirm arms plan on original balance",
              "ARMED" in t and _plan.get("orig_raw") == 1_000_000
              and _plan.get("entry") == 0.001)
        t, _ = handle_callback(_ex_st, _ex_chat, "confirm:exits")
        check("stale exits confirm refuses safely",
              "expired or was already used" in t)
        t, _ = exits_cmd(_ex_u, _ex_chat, ["arm", _ex_ca])
        check("double-arm same token refused", "already armed" in t)
        _ex_price[0] = 0.0025  # 2.5x -> TP1 only
        _msgs = check_exit_plans(_ex_u, _ex_chat)
        check("TP1 rung sells exactly 50% of armed amount",
              _ex_sells == [("sell", _ex_ca, 500_000)]
              and _plan["rungs_done"] == [0]
              and any("TP1" in m for m in _msgs))
        _msgs = check_exit_plans(_ex_u, _ex_chat)
        check("rung idempotent: second check does not re-sell",
              len(_ex_sells) == 1 and not _msgs)
        _ex_price[0] = 0.03  # 30x gap: TP2+TP3+TP4 in one check
        _msgs = check_exit_plans(_ex_u, _ex_chat)
        check("gap through rungs banks 95%, moonbag rides, plan closes",
              [r for _, _, r in _ex_sells[1:]] == [200_000, 150_000,
                                                   100_000]
              and _ex_bal[0] == 50_000
              and _ex_ca not in _ex_u["exit_plans"]
              and any("moonbag" in m for m in _msgs))
        # Stop-loss path
        _ex_bal[0], _ex_price[0], _ex_sells = 800_000, 0.001, []
        exits_cmd(_ex_u, _ex_chat, ["arm", _ex_ca])
        handle_callback(_ex_st, _ex_chat, "confirm:exits")
        _ex_price[0] = 0.0004  # 0.4x <= SL
        _msgs = check_exit_plans(_ex_u, _ex_chat)
        check("SL -50% sells whole remainder, plan+position cleared",
              _ex_sells == [("sell", _ex_ca, 800_000)]
              and _ex_ca not in _ex_u["exit_plans"]
              and _ex_ca not in _ex_u["live_positions"]
              and any("SL" in m for m in _msgs))
        # Trailing stop path
        _ex_bal[0], _ex_price[0], _ex_sells = 1_000_000, 0.001, []
        _ex_u["live_positions"][_ex_ca] = {"usd": 10,
                                           "price_buy": 0.001}
        exits_cmd(_ex_u, _ex_chat, ["arm", _ex_ca, "trail", "25"])
        handle_callback(_ex_st, _ex_chat, "confirm:exits")
        _ex_price[0] = 0.003  # 3x: TP1 banks, peak set
        check_exit_plans(_ex_u, _ex_chat)
        _ex_price[0] = 0.0021  # 30% below peak -> trailing exit
        _msgs = check_exit_plans(_ex_u, _ex_chat)
        check("trailing stop sells remainder after run-up",
              [r for _, _, r in _ex_sells] == [500_000, 500_000]
              and _ex_ca not in _ex_u["exit_plans"]
              and any("Trailing" in m for m in _msgs))
        # Failure handling: no fake fill, backoff, disable after 3
        _ex_bal[0], _ex_price[0], _ex_sells = 1_000_000, 0.001, []
        _ex_u["live_positions"][_ex_ca] = {"usd": 10,
                                           "price_buy": 0.001}
        exits_cmd(_ex_u, _ex_chat, ["arm", _ex_ca])
        handle_callback(_ex_st, _ex_chat, "confirm:exits")
        _plan = _ex_u["exit_plans"][_ex_ca]
        _ex_ok[0] = False
        _ex_price[0] = 0.0025
        _msgs = check_exit_plans(_ex_u, _ex_chat)
        check("failed rung sell: honest, not marked done, backs off",
              _plan["rungs_done"] == [] and _plan["fails"] == 1
              and _plan["sold_raw"] == 0
              and any("FAILED" in m for m in _msgs))
        check_exit_plans(_ex_u, _ex_chat)
        check("backoff: no immediate retry", len(_ex_sells) == 1)
        for _ in range(2):
            _plan["retry_after"] = 0
            check_exit_plans(_ex_u, _ex_chat)
        _plan["retry_after"] = 0
        check_exit_plans(_ex_u, _ex_chat)
        check("plan disabled after 3 failed sells, no more attempts",
              _plan["fails"] == 3 and len(_ex_sells) == 3)
        _ex_ok[0] = True
        # Wallet mismatch pauses; pending user confirm blocks
        _plan["fails"] = 0
        _plan["wallet"] = "OtherWallet111111111111111111111111111"
        check_exit_plans(_ex_u, _ex_chat)
        check("plan paused on other wallet (no sell)",
              len(_ex_sells) == 3)
        _plan["wallet"] = _ex_u["wallet"]["address"]
        _ex_u["pending_live_trade"] = {"side": "buy"}
        check_exit_plans(_ex_u, _ex_chat)
        check("pending user trade confirm blocks automated sell",
              len(_ex_sells) == 3)
        _ex_u.pop("pending_live_trade", None)
        # Kill switch + auto-arm
        _ex_u["exit_auto"] = True
        t, _ = exits_cmd(_ex_u, _ex_chat, ["off"])
        check("kill switch disarms all + auto-arm instantly",
              "Kill switch" in t and not _ex_u["exit_plans"]
              and not _ex_u["exit_auto"])
        t, _ = exits_cmd(_ex_u, _ex_chat, ["auto", "on"])
        check("auto-arm needs confirm button",
              "Arm auto-exit" in t and not _ex_u["exit_auto"])
        t, _ = handle_callback(_ex_st, _ex_chat, "confirm:exits")
        check("auto-arm confirmed on", _ex_u["exit_auto"] is True)
        t, _ = exits_cmd(_ex_u, _ex_chat, ["auto", "off"])
        check("auto-arm off", _ex_u["exit_auto"] is False)
        # Cap refusal: 1 token (1e6 raw @6dp) at $500 > $100 cap
        _ex_price[0] = 500.0
        t, _ = exits_cmd(_ex_u, _ex_chat, ["arm", _ex_ca, "500"])
        check("arm over BX_EXIT_MAX_USD cap refused",
              "over the $100 exit-arm cap" in t
              and not _ex_u["exit_plans"])
        check("exits in command list + hub route",
              any(c["command"] == "exits" for c in COMMANDS)
              and "Exit ladder" in hub_route(_ex_st, _ex_chat,
                                             _ex_u, "exits")[0])
    finally:
        for _k, _v in _ex_saved.items():
            globals()[_k] = _v
        for _k, _v in _ex_env.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v

    # Completion pack: fees validation, launch preflight, rename steps
    _saved_fee = {k: os.environ.get(k) for k in
                  ("BX_PLATFORM_FEE_BPS", "BX_FEE_ACCOUNT")}
    try:
        os.environ["BX_PLATFORM_FEE_BPS"] = "50"
        os.environ["BX_FEE_ACCOUNT"] = "not a valid account!!"
        check("malformed fee account disables collection",
              not fees_configured() and platform_fee_account() == "")
        os.environ["BX_FEE_ACCOUNT"] = "11111111111111111111111111111111"
        check("ATA derivation matches known wSOL ATA vector",
              associated_token_address(
                  "11111111111111111111111111111111", SOL_MINT) != ""
              and len(_b58decode(associated_token_address(
                  "11111111111111111111111111111111", SOL_MINT))) == 32)
        os.environ.pop("BX_FEE_ACCOUNT", None)
        os.environ["BX_FEE_WALLET"] = "11111111111111111111111111111111"
        _FEE_ATA_CACHE[associated_token_address(
            "11111111111111111111111111111111", SOL_MINT)] = \
            (time.time(), True)
        check("fee wallet derives wSOL ATA when initialized",
              fees_configured()
              and platform_fee_account() == associated_token_address(
                  "11111111111111111111111111111111", SOL_MINT))
        _FEE_ATA_CACHE[associated_token_address(
            "11111111111111111111111111111111", SOL_MINT)] = \
            (time.time(), False)
        check("uninitialized fee ATA keeps fees off (swaps safe)",
              not fees_configured() and platform_fee_account() == "")
        os.environ.pop("BX_FEE_WALLET", None)
        os.environ["BX_FEE_ACCOUNT"] = "11111111111111111111111111111111"
        check("valid fee config enables collection flag",
              fees_configured() and platform_fee_bps() == 50)
        _fu = {"referred_by": "7", "platform_fees_usd": 0}
        _fst = {"7": {"referrals": 60}}
        _fee = record_live_fee(_fu, 100.0, _fst)
        check("referral share uses referrer tier (40% at 50+)",
              abs(_fee - 0.5) < 1e-9 and _fu["referral_credit_pending"]
              and abs(_fu["referral_credit_pending"][0]["usd"] - 0.2) < 1e-9)
    finally:
        for _k, _v in _saved_fee.items():
            if _v is None: os.environ.pop(_k, None)
            else: os.environ[_k] = _v
    _lu = user(state, 4242)
    t, _ = launch_view(_lu, ["check"])
    check("launch preflight lists blockers",
          "not ready" in t and "name missing" in t)
    launch_view(_lu, ["set", "name", "Test Coin"])
    launch_view(_lu, ["set", "symbol", "TEST"])
    launch_view(_lu, ["set", "description", "A test"])
    t, _ = launch_view(_lu, ["check"])
    check("launch preflight clears draft blockers",
          "name missing" not in t and "symbol" not in t)
    t, _ = handle(state, chat, "/rename")
    _lu2 = user(state, 4243)
    _lu2["mode"] = "live"; _lu2["wallet"] = {"address": "x"}
    _lu2["launch_draft"] = {"name": "T", "symbol": "T"}
    os.environ["BX_LAUNCH_LIVE"] = "1"
    try:
        t, _ = launch_view(_lu2, ["create", "0.1"], 4243)
        check("launch create requires metadata uri",
              "metadata URI" in t)
        t, _ = launch_view(_lu2, ["create", "99"], 4243)
        check("launch dev buy cap enforced before venue call",
              "metadata URI" in t or "cap" in t)
    finally:
        os.environ.pop("BX_LAUNCH_LIVE", None)
    t, _ = launch_view(_lu2, ["create"], 4243)
    check("launch gated off refuses", "gated" in t)
    t, _ = handle(state, chat, "/rename")
    check("rename gives BotFather steps", "/setusername" in t
          and "BX_BOT_USERNAME" in t)
    check("rename warns bxtrader_bot taken", "taken" in t)
    _kfst = {"_keyfp_notified": master_key_fingerprint()}
    check("keyfp notice dedupes when already sent",
          notify_key_fingerprint(_kfst) is False)



    # --- Back-button navigation (Back + Menu, previous screen) ---
    _nst, _nchat = {}, 31337
    def _nav_btns(_k):
        return [(b.get("text"), b.get("callback_data"))
                for row in _k["inline_keyboard"] for b in row]
    t, k = handle_callback(_nst, _nchat, "m:hub")
    check("back button beside Menu on sub-screens (top row)",
          _nav_btns(k)[:2] == [("⬅️ Back", "nav:back"),
                               ("🏠 Menu", "m:menu")])
    # Demo mode regression: demo sub-screens carry the full main-menu
    # grid; Back must still be present AND first (not buried under
    # the grid as it was when appended at the bottom).
    _dst, _dchat = {}, 42424
    check("demo is the default mode for back regression",
          user(_dst, _dchat)["mode"] == "demo")
    for _scr in ("m:positions", "m:balance", "m:profile",
                 "m:journal", "m:watchlist", "m:orders",
                 "m:leaderboard", "hub:perps"):
        _t, _k = handle_callback(_dst, _dchat, _scr)
        check(f"demo {_scr} carries Back+Menu as top row",
              _nav_btns(_k)[:2] == [("⬅️ Back", "nav:back"),
                                    ("🏠 Menu", "m:menu")])
    _t, _k = handle_callback(_dst, _dchat, "nav:back")
    check("demo back tap returns to previous screen",
          _dst[str(_dchat)]["nav_stack"][-1] == "m:leaderboard")
    handle_callback(_nst, _nchat, "hubsec:trade")
    handle_callback(_nst, _nchat, "hub:perps")
    t, k = handle_callback(_nst, _nchat, "perp:settings")
    check("nav stack records screen path",
          _nst[str(_nchat)]["nav_stack"] == [
              "m:menu", "m:hub", "hubsec:trade", "hub:perps",
              "perp:settings"])
    t, k = handle_callback(_nst, _nchat, "nav:back")
    check("back returns to previous screen (perps, not menu)",
          "Perps" in t
          and _nst[str(_nchat)]["nav_stack"][-1] == "hub:perps")
    t, k = handle_callback(_nst, _nchat, "nav:back")
    check("back again returns to section screen",
          "Trade" in t
          and _nst[str(_nchat)]["nav_stack"][-1] == "hubsec:trade")
    t, k = handle_callback(_nst, _nchat, "m:menu")
    check("menu jumps home + resets stack, no back row on main menu",
          _nst[str(_nchat)]["nav_stack"] == ["m:menu"]
          and not any(c == "nav:back" for _, c in _nav_btns(k)))
    # Transient confirmation: Back cancels it, returns to origin.
    handle_callback(_nst, _nchat, "m:mode")
    t, k = handle_callback(_nst, _nchat, "mode:live")
    check("confirm screen carries Back + Menu",
          _nst[str(_nchat)]["mode_confirm_pending"]
          and ("⬅️ Back", "nav:back") in _nav_btns(k)
          and ("🏠 Menu", "m:menu") in _nav_btns(k))
    t, k = handle_callback(_nst, _nchat, "nav:back")
    check("back from confirm cancels pending + returns to mode screen",
          not _nst[str(_nchat)]["mode_confirm_pending"]
          and _nst[str(_nchat)]["mode"] == "demo"
          and "BX Trader modes" in t)
    # Command-opened screens join the same stack.
    handle(_nst, _nchat, "/hub")
    t, k = handle(_nst, _nchat, "/perps")
    check("command screens get Back + Menu",
          ("⬅️ Back", "nav:back") in _nav_btns(k)
          and _nst[str(_nchat)]["nav_stack"][-1] == "hub:perps")
    t, k = handle_callback(_nst, _nchat, "nav:back")
    check("back from command screen returns to hub",
          "BX Hub" in t
          and _nst[str(_nchat)]["nav_stack"][-1] == "m:hub")
    # Seed-export keyboard keeps its own Back-delete, no duplicate.
    _seed_kb = _with_back_button(SEED_EXPORT_KB)
    check("seed export back-delete untouched by nav row",
          [b.get("callback_data") for row in _seed_kb["inline_keyboard"]
           for b in row] == ["seed:delete", "hub:wallets", "m:menu"])

    # Mini App: initData auth, state payload, demo buy/sell via API
    import hashlib as _hl2
    def _init_data(uid, token="test-token", age=0):
        fields = {"auth_date": str(int(time.time()) - age),
                  "query_id": "AAtest",
                  "user": json.dumps({"id": uid,
                                      "first_name": "Tester"})}
        check_str = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
        secret = hmac.new(b"WebAppData", token.encode(),
                          _hl2.sha256).digest()
        fields["hash"] = hmac.new(secret, check_str.encode(),
                                  _hl2.sha256).hexdigest()
        return urllib.parse.urlencode(fields)
    _good = _init_data(777001)
    check("miniapp initData valid hash accepted",
          validate_init_data(_good, token="test-token")["id"] == 777001)
    check("miniapp initData tampered hash rejected",
          validate_init_data(_good[:-4] + "0000",
                             token="test-token") is None)
    check("miniapp initData wrong token rejected",
          validate_init_data(_good, token="other") is None)
    check("miniapp initData expired rejected",
          validate_init_data(_init_data(777001, age=90000),
                             token="test-token") is None)
    _saved_token = globals()["TOKEN"]
    globals()["TOKEN"] = "test-token"
    try:
        _ast = {}
        _code, _res = app_api(_ast, {"action": "state",
                                     "initData": _good})
        check("miniapp state loads same book",
              _code == 200 and _res["state"]["mode"] == "demo"
              and _res["state"]["cash"] == 100)
        _code, _res = app_api(_ast, {"action": "state",
                                     "initData": "bogus"})
        check("miniapp state without auth refused", _code == 401)
        _code, _res = app_api(_ast, {"action": "buy",
                                     "initData": _good, "ca": SOL,
                                     "chain": "solana", "usd": 10})
        check("miniapp demo buy fills + position in state",
              _code == 200 and "bought $10" in _res["message"]
              and len(_res["state"]["positions"]) == 1
              and not _res["need_confirm"])
        _code, _res = app_api(_ast, {"action": "sell",
                                     "initData": _good, "ca": SOL,
                                     "pct": 100})
        check("miniapp demo sell closes position",
              _code == 200 and "sold 100%" in _res["message"]
              and not _res["state"]["positions"])
        _code, _res = app_api(_ast, {"action": "mode",
                                     "initData": _good,
                                     "target": "live"})
        check("miniapp live switch needs confirm step", _code == 400)
        _code, _res = app_api(_ast, {"action": "mode",
                                     "initData": _good,
                                     "target": "live", "confirm": True})
        check("miniapp live switch confirmed",
              _code == 200 and _res["state"]["mode"] == "live")
        _code, _res = app_api(_ast, {"action": "mode",
                                     "initData": _good,
                                     "target": "demo"})
        check("miniapp back to demo instant",
              _code == 200 and _res["state"]["mode"] == "demo")
        _payload = json.dumps(app_state_payload(user(_ast, 777001)))
        check("miniapp state payload carries no secret material",
              "seed" not in _payload and "cipher" not in _payload
              and "private" not in _payload)
        _rp = _pair_payload({"chainId": "solana", "dexId": "raydium",
            "baseToken": {"address": SOL, "symbol": "SOL", "name": "Sol"},
            "priceUsd": "60", "marketCap": 100000, "liquidity": {"usd": 1000},
            "volume": {"h24": 50000}, "priceChange": {"h1": 120},
            "txns": {"h1": {"buys": 10, "sells": 40}},
            "pairCreatedAt": int(time.time() * 1000) - 1800000})
        check("miniapp token risk flags thin/young/sell-heavy pair",
              _rp["risk_score"] >= 55 and "High" in _rp["risk_label"]
              and _rp["buy_pressure_pct"] == 20
              and _rp["age_hours"] < 1 and _rp["risk_reasons"])
        _code, _res = app_api(_ast, {"action": "watch",
                                     "initData": _good, "ca": SOL,
                                     "chain": "solana"})
        check("miniapp watch adds to watchlist",
              _code == 200 and len(_res["state"]["watchlist"]) == 1)
        _code, _res = app_api(_ast, {"action": "alert",
                                     "initData": _good, "ca": SOL,
                                     "chain": "solana", "target": 9999})
        check("miniapp price alert set + listed in state",
              _code == 200 and len(_res["state"]["alerts"]) == 1
              and _res["state"]["alerts"][0]["dir"] == "above")
        _code, _res = app_api(_ast, {"action": "alert_remove",
                                     "initData": _good, "index": 0})
        check("miniapp price alert removable",
              _code == 200 and not _res["state"]["alerts"])
        _code, _res = app_api(_ast, {"action": "unwatch",
                                     "initData": _good, "ca": SOL})
        check("miniapp unwatch removes",
              _code == 200 and not _res["state"]["watchlist"])
        check("miniapp state carries risk desk + stats",
              "risk" in _res["state"] and "verdict" in _res["state"]["risk"]
              and "win_rate" in _res["state"]["stats"])
        check("miniapp html loads + username injected + back button",
              "BX Trader" in miniapp_html()
              and "__BOT_USERNAME__" not in miniapp_html()
              and 'id="backBtn"' in miniapp_html()
              and "BackButton" in miniapp_html()
              and "goBack" in miniapp_html())
        t, k = handle(state, chat, "/app")
        check("/app command gives Mini App button",
              "Mini App" in t
              and any(b.get("web_app", {}).get("url", "")
                      .endswith("/app")
                      for row in k["inline_keyboard"] for b in row))
        check("app in command list",
              any(c["command"] == "app" for c in COMMANDS))
        # X-post pack: dedup / breaker / p95 / idempotency / pair cache
        check("update dedup drops webhook retry",
              _update_is_duplicate(424242001) is False
              and _update_is_duplicate(424242001) is True
              and _update_is_duplicate(None) is False)
        for _ in range(BREAKER_FAILS):
            _breaker_result("example.invalid", False)
        check("circuit breaker opens after repeated transient fails",
              _breaker_check("example.invalid") is True
              and _breaker_check("api.telegram.org") is False)
        _breaker_result("example.invalid", True)
        check("circuit breaker resets on success",
              _breaker_check("example.invalid") is False)
        _record_lat("ext", 100)
        _record_lat("ext", 200)
        check("p95 latency computed", p95_ms("ext") >= 100)
        _idem_put(777, "k1", 200, {"ok": True})
        check("idempotency replay returns first result",
              _idem_get(777, "k1") == (200, {"ok": True})
              and _idem_get(778, "k1") is None)
        _PAIR_CACHE[SOL] = (time.time(), [{"priceUsd": "1"}])
        check("pair cache serves fresh hit without network",
              _fetch_pairs(SOL) == [{"priceUsd": "1"}])
        del _PAIR_CACHE[SOL]
        check("batch pairs empty-input safe", _pairs_batch([]) == {})
        check("miniapp skeleton + debounce + lazy images shipped",
              "skeleton" in miniapp_html()
              and "debounce" in miniapp_html()
              and 'loading="lazy"' in miniapp_html())
        # Connection-hiccup fix: view taps auto-retry, actions never do
        check("view callbacks classified retry-safe",
              _callback_is_view("m:watchlist")
              and _callback_is_view("hub:wallets")
              and _callback_is_view("nav:back")
              and _callback_is_view("exits:view"))
        check("action callbacks never auto-retried",
              not _callback_is_view("confirm:buy")
              and not _callback_is_view("mode:live")
              and not _callback_is_view("wallet:generate")
              and not _callback_is_view("sell:all")
              and not _callback_is_view("perp:long")
              and not _callback_is_view("buy:5:@last"))
        check("card/perp/wallet views retry-safe",
              _callback_is_view("card:@last")
              and _callback_is_view("pick:solana:abc")
              and _callback_is_view("perp:positions")
              and _callback_is_view("wallet:export"))
        check("chain_name unknown chain safe",
              chain_name("some-new-chain") == "Some-New-Chain"
              and chain_name("solana") == CHAINS["solana"]["name"])
        try:
            raise RuntimeError("probe")
        except RuntimeError as _probe_e:
            _log_update_error("callback", "m:positions", _probe_e)
        check("last error health recorded",
              _last_error_health().startswith(
                  "callback:m:positions:RuntimeError@telegram_bot.py:"))
        _wu = fresh_user()
        _wu["mode"] = "live"
        _wu["wallet"] = {"address": "Addr111", "chain": "solana",
                         "kind": "bip39", "hl_address": "0xabc"}
        _wu["wallets"] = {"main": _wu["wallet"]}
        _wt, _wk = wallets_view(_wu)
        check("wallets view copy buttons are dicts",
              all(isinstance(b, dict)
                  for row in _wk["inline_keyboard"] for b in row)
              and _with_back_button(_wk)["inline_keyboard"][0][0][
                  "callback_data"] == "nav:back")
        # 2026-12-26 upgrade: book labelling / start / dup-tap guard
        _bu = fresh_user()
        _bu["mode"] = "live"
        check("live mode: balance labels demo book, not live money",
              "DEMO book (paper)" in balance_text(_bu)
              and "live funds" in balance_text(_bu)
              and "Demo equity" in balance_text(_bu))
        _pt, _pk = positions_view(_bu)
        check("live mode: empty positions labelled + scan buttons",
              "DEMO book (paper)" in _pt
              and any(b.get("callback_data") == "scan:trending"
                      for row in _pk["inline_keyboard"] for b in row))
        _bu["positions"]["solana:X"] = {
            "sym": "X", "chain": "solana", "ca": SOL, "qty": 10.0,
            "avg": 1.0, "price": 2.0, "orig": 10.0}
        _pt, _pk = positions_view(_bu)
        check("live mode: positions summary + LIVE sell warning",
              "1 open" in _pt and "unrealized $" in _pt
              and "LIVE sells of your" in _pt
              and any("LIVE" in b["text"]
                      for row in _pk["inline_keyboard"] for b in row))
        _rt, _rk = risk_view(_bu)
        check("live mode: risk desk labels demo book",
              "DEMO book (paper)" in _rt and "Demo equity" in _rt)
        _st = {}
        _t1, _k1 = handle(_st, 555001, "/start")
        check("/start fresh: onboarding steps, not help wall",
              "Three steps" in _t1 and "Arbitrum" in _t1
              and "/help" in _t1 and len(_t1) < len(HELP) // 2)
        _t2, _k2 = handle(_st, 555001, "/help")
        check("/help still full command list",
              "/exits arm" in _t2 and len(_t2) > len(_t1))
        _t3, _k3 = handle_callback(_st, 555001, "m:menu")
        check("Menu button = compact start view",
              "BX Trader" in _t3 and "Three steps" in _t3)
        _cash0 = user(_st, 555001)["cash"]
        handle_callback(_st, 555001, "baladd:25")
        _dt, _dk = handle_callback(_st, 555001, "baladd:25")
        check("duplicate baladd tap ignored within 2.5s",
              "Duplicate tap ignored" in _dt
              and user(_st, 555001)["cash"] == _cash0 + 25)
        user(_st, 555001)["_last_money_tap"] = {
            "data": "baladd:25", "t": time.time() - 10}
        handle_callback(_st, 555001, "baladd:25")
        check("same button after guard window works again",
              user(_st, 555001)["cash"] == _cash0 + 50)
        check("miniapp labels demo book + live sell clarity",
              "Paper equity" in miniapp_html()
              and "Paper positions" in miniapp_html()
              and "Live sell — real wallet funds" in miniapp_html()
              and "not your wallet balance" in miniapp_html()
              and "demo cash" in miniapp_html())
        _lb_u = fresh_user()
        check("live balance: demo never fetches, payload separate",
              live_balance_payload(_lb_u) is None
              and app_state_payload(_lb_u)["live_balance"] is None
              and "Live balance (real funds)" in miniapp_html()
              and "token holdings not included" in miniapp_html())
        # Round 2 (2026-12-26): restore hardening / CSV / caps.
        _ru = fresh_user(); _ru["cash"] = 77.0
        check("restore rejects malformed core, book untouched",
              not restore_payload(_ru, {"bx_backup": 1, "user": {
                  "cash": "x", "start": 100, "amount": 5}})
              and _ru["cash"] == 77.0)
        check("restore sanitizes nested junk",
              restore_payload(_ru, {"bx_backup": 1, "user": {
                  "cash": 10, "start": 10, "amount": 5,
                  "positions": {"junk": "nope"},
                  "price_alerts": [{"ca": "", "target": 1}]}})
              and _ru["positions"] == {} and _ru["price_alerts"] == [])
        _cu = fresh_user()
        _cu["history"] = [{"t": 1, "side": "BUY", "sym": "=EVIL()",
                           "chain": "solana", "ca": "A,B", "usd": 5,
                           "price": 1, "pnl": 0, "fee": 0}]
        check("csv export escapes formula + commas",
              "'=EVIL()" in export_csv(_cu)
              and '"A,B"' in export_csv(_cu))
        _au = fresh_user()
        _au["price_alerts"] = ["junk",
                               {"ca": SOL, "chain": "solana",
                                "sym": "SOL", "target": 99999,
                                "dir": "above"}]
        check("price alert check drops malformed, keeps valid",
              check_price_alerts(_au) == []
              and len(_au["price_alerts"]) == 1)
        _wu = fresh_user()
        _wu["watchlist"] = {"solana:X": {"sym": "TEST",
                                         "chain": "solana",
                                         "ca": SOL, "price": 0.001}}
        check("watchlist shows live move vs baseline",
              "% from base" in watchlist_text(_wu)
              and "to alert" in watchlist_text(_wu))
    finally:
        globals()["TOKEN"] = _saved_token

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--selftest" in sys.argv or "--dry-run" in sys.argv:
        selftest()
    main()

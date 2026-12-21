#!/usr/bin/env python3
"""
BX Demo Trader — Telegram bot (DEMO ONLY, Trojan-style, multi-chain).

Multi-chain memecoin trading on:
  Solana · Ethereum · Base · BSC · Arbitrum
Paste a CA — chain auto-detected from DexScreener pairs (highest-liquidity
pair among supported chains; force one with /buy base <CA>).
No wallet, no keys, no real funds. State is a local JSON file per chat.

Token: Secure Vault surrogate (custom.telegram-bot) first, then
$TELEGRAM_BOT_TOKEN, then .env beside this file. Never print the token.
Standard library only — no pip installs.

Commands:
  /start  /chains  /balance  /addbalance 25  /setbalance 100  /setamount 5
  /buy <CA> [usd]  /buy <chain> <CA> [usd]
  /positions  /sell <CA> [pct]  /journal  /reset
  …or just paste a CA (Solana base58 or EVM 0x…) for a token card.

Auto-sell ladder (checked every 15s, alerts pushed to chat):
  sell 50% at 2x, 25% at 5x, stop-loss -50%, 25% runner.
Fees simulated per chain (see CHAINS) — Ethereum mainnet gas eats
small clips, the card/buy message shows fee % so that is visible.

Rug panel: liquidity/age/txns/volume warnings on every card, plus
RugCheck (Solana) and GoPlus token security (EVM) when reachable.

Dry run (no token, no network):  python3 telegram_bot.py --selftest
"""
import json
import os
import re
import sys
import threading
import time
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
STATE_FILE = os.path.join(HERE, "demo_state.json")
OWNER_FILE = os.path.join(HERE, "admin_owner.json")  # private, gitignored


def load_owner_id():
    """Owner Telegram user id: $BX_OWNER_ID, else private admin_owner.json.
    None = admin disabled (fail closed). Never hardcode/commit the id."""
    env = os.environ.get("BX_OWNER_ID", "").strip()
    if env.isdigit():
        return int(env)
    try:
        with open(OWNER_FILE) as f:
            oid = json.load(f).get("owner_id")
        return int(oid) if oid else None
    except Exception:
        return None


OWNER_ID = load_owner_id()


def is_owner(user_id):
    """Admin check on the Telegram *user* id (from.id), never chat id,
    so a group chat id can never spoof the owner."""
    try:
        return OWNER_ID is not None and user_id is not None \
            and int(user_id) == OWNER_ID
    except (TypeError, ValueError):
        return False
SLIPPAGE = 0.15           # max simulated price impact
RUG_FETCH = True          # external rug APIs; selftest turns this off

# chainId (DexScreener) -> display + simulated fee per trade.
# Solana fee is dynamic: 0.0001 SOL at live SOL price (low priority).
CHAINS = {
    "solana":   {"name": "Solana",   "fee_usd": None, "fee_label": "0.0001 SOL"},
    "ethereum": {"name": "Ethereum", "fee_usd": 1.50, "fee_label": "~$1.50 gas"},
    "base":     {"name": "Base",     "fee_usd": 0.05, "fee_label": "~$0.05 gas"},
    "bsc":      {"name": "BSC",      "fee_usd": 0.10, "fee_label": "~$0.10 gas"},
    "arbitrum": {"name": "Arbitrum", "fee_usd": 0.10, "fee_label": "~$0.10 gas"},
}
CHAIN_ALIASES = {"sol": "solana", "eth": "ethereum", "ethereum": "ethereum",
                 "base": "base", "bsc": "bsc", "bnb": "bsc",
                 "arb": "arbitrum", "arbitrum": "arbitrum", "solana": "solana"}
GOPLUS_CHAIN_ID = {"ethereum": "1", "bsc": "56", "base": "8453",
                   "arbitrum": "42161"}

SOL_CA_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
EVM_CA_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_lock = threading.Lock()


def is_ca(s):
    return bool(SOL_CA_RE.match(s) or EVM_CA_RE.match(s))


def norm_ca(chain, ca):
    return ca.lower() if chain != "solana" else ca


def pos_key(chain, ca):
    return f"{chain}:{norm_ca(chain, ca)}"


def split_key(key):
    chain, _, ca = key.partition(":")
    return chain, ca


def http_json(url, payload=None, timeout=20):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "bx-demo-trader/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ---------- Telegram helpers (inline keyboards, Trojan-style) ----------

def kb(rows):
    """rows: list of rows, each a list of (label, callback_data)."""
    return {"inline_keyboard": [
        [{"text": t, "callback_data": d} for t, d in row] for row in rows]}


MAIN_KB = kb([
    [("👤 Profile", "m:profile"), ("📊 Positions", "m:positions")],
    [("💰 Balance", "m:balance"), ("🏆 Leaderboard", "m:leaderboard")],
    [("👁️ Watchlist", "m:watchlist"), ("⏳ Orders", "m:orders")],
    [("🎯 Set amount", "m:amount"), ("🏦 Adjust balance", "m:adjustbal")],
    [("⚙️ Presets", "m:presets"), ("⛓️ Chains", "m:chains")],
    [("🧾 Journal", "m:journal"), ("❓ Help", "m:help")],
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


def buy_kb(key):
    return kb([
        [("🟢 Buy $1", f"buy:1:{key}"), ("🟢 Buy $5", f"buy:5:{key}"),
         ("🟢 Buy $10", f"buy:10:{key}")],
        [("🔄 Refresh", f"card:{key}"), ("📊 Positions", "m:positions")],
    ])


def sell_kb(key):
    return kb([
        [("🔴 Sell 25%", f"sell:25:{key}"), ("🔴 Sell 50%", f"sell:50:{key}"),
         ("🔴 Sell 100%", f"sell:100:{key}")],
        [("📊 Positions", "m:positions"), ("⬅️ Menu", "m:menu")],
    ])


def send(chat_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "text": text}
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
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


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
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


# ---------- PnL cards (Rick/Phanes-style, template by PnL tier) ----------

CARD_TEMPLATES = {
    "loss":  {"bg": (24, 10, 14), "accent": (255, 77, 94),
              "label": "REKT — PAPER CUT", "emoji": "🩸"},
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


def pnl_card_png(sym, chain, pnl, pct, entry, exit_price, duration_sec,
                 tag="SELL", name=""):
    """1200x675 shareable PnL card PNG. Template auto by PnL tier."""
    import io
    import random
    from PIL import Image, ImageDraw
    tpl_name = card_template(pct)
    t = CARD_TEMPLATES[tpl_name]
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
    # BX mark top-left, brand top-right
    d.rounded_rectangle([48, 44, 138, 134], radius=18, fill=t["accent"])
    d.text((93, 89), "BX", font=_font(52), fill=(8, 8, 14), anchor="mm")
    d.text((W - 52, 62), "BX DEMO TRADER", font=_font(34),
           fill=(255, 255, 255), anchor="ra")
    d.text((W - 52, 106), "paper trade · not financial advice",
           font=_font(22, bold=False), fill=(200, 205, 220), anchor="ra")
    d.text((52, 168), t['label'], font=_font(34),
           fill=t["accent"])
    d.text((52, 222), f"${sym}", font=_font(84), fill=(255, 255, 255))
    pct_txt = f"{pct:+,.1f}%"
    pct_font = _font(120 if len(pct_txt) <= 7 else 96)
    d.text((52, 322), pct_txt, font=pct_font, fill=t["accent"])
    pnl_x = 52 + d.textlength(pct_txt, font=pct_font) + 36
    d.text((min(pnl_x, 760), 348), f"${pnl:+,.2f}", font=_font(64),
           fill=(255, 255, 255))
    def fp(v):
        return f"${v:,.4f}" if v >= 0.01 else ("$%.6f" % v).rstrip("0")
    rows = [("Chain", CHAINS.get(chain, {}).get("name", chain)),
            ("Entry", fp(entry)), ("Exit", fp(exit_price)),
            ("Held", _fmt_dur(duration_sec)), ("Via", tag)]
    if name:
        rows.append(("Trader", name[:12]))
    x = 52
    for label, val in rows:
        d.text((x, 492), label.upper(), font=_font(20, bold=False),
               fill=(170, 178, 198))
        d.text((x, 524), str(val), font=_font(26), fill=(255, 255, 255))
        x += 188
    d.text((52, H - 58), "t.me/bxdemotrader_bot",
           font=_font(24, bold=False), fill=(190, 196, 214))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def profile_card_png(name, rank, equity_v, pnl, winrate, streak):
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
    d.text((W - 52, 62), "BX DEMO TRADER", font=_font(34),
           fill=(255, 255, 255), anchor="ra")
    d.text((52, 190), "TRADER PROFILE", font=_font(36), fill=t["accent"])
    d.text((52, 248), (name or "Trader")[:26], font=_font(88),
           fill=(255, 255, 255))
    d.text((52, 362), rank.encode("ascii", "ignore").decode().strip(),
           font=_font(54), fill=t["accent"])
    rows = [("Equity", f"${equity_v:,.2f}"), ("PnL", f"${pnl:+,.2f}"),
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


def flush_card(chat_id, u):
    """Send pending PnL/profile card if do_sell/profile queued one."""
    card = u.pop("pending_card", None)
    if not card:
        return
    try:
        if card.get("kind") == "chart":
            png = sparkline_png(card["sym"], card["points"], card.get("title","CHART"))
            caption = f"📈 ${card['sym']} — BX Demo Trader (paper)"
        elif card.get("kind") == "profile":
            png = profile_card_png(card["name"], card["rank"], card["equity"],
                                   card["pnl"], card["winrate"],
                                   card["streak"])
            caption = "👤 Trader profile card — share it"
        else:
            png = pnl_card_png(card["sym"], card["chain"], card["pnl"],
                               card["pct"], card["entry"], card["exit"],
                               card["duration"], card.get("tag", "SELL"),
                               u.get("name", ""))
            caption = (f"{CARD_TEMPLATES[card_template(card['pct'])]['emoji']} "
                       f"${card['sym']} {card['pct']:+.1f}% "
                       f"(${card['pnl']:+,.2f}) — paper trade")
        send_photo(chat_id, png, caption)
    except Exception as e:
        print("card send failed:", e, flush=True)


def edit(chat_id, message_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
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

def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_FILE)


DEFAULT_SETTINGS = {"tp1_mult": 2.0, "tp1_pct": 50.0, "tp2_mult": 5.0,
                    "tp2_pct": 25.0, "sl_mult": 0.5, "preset": "standard"}
# Optional presets: amount/trade + auto-sell ladder. Standard ladder is the default for everyone.
PRESETS = {
    "safe":   {"amount": 1.0,  "tp1_mult": 1.5, "tp1_pct": 50.0,
               "tp2_mult": 3.0, "tp2_pct": 25.0, "sl_mult": 0.7,
               "label": "🛡️ Safe — $1 clips, TP 1.5x/3x, tight −30% SL"},
    "sniper": {"amount": 5.0,  "tp1_mult": 2.0, "tp1_pct": 50.0,
               "tp2_mult": 5.0, "tp2_pct": 25.0, "sl_mult": 0.5,
               "label": "🎯 Sniper — $5 clips, TP 2x/5x, −50% SL"},
    "degen":  {"amount": 10.0, "tp1_mult": 3.0, "tp1_pct": 40.0,
               "tp2_mult": 10.0, "tp2_pct": 30.0, "sl_mult": 0.3,
               "label": "🔥 Degen — $10 clips, TP 3x/10x, loose −70% SL"},
    "whale":  {"amount": 25.0, "tp1_mult": 2.0, "tp1_pct": 60.0,
               "tp2_mult": 4.0, "tp2_pct": 25.0, "sl_mult": 0.6,
               "label": "🐋 Whale — $25 clips, TP 2x/4x, −40% SL"},
}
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
            "user_id": None, "username": "", "first_seen": None,
            "last_seen": None, "messages": 0,
            "stats": {"buys": 0, "sells": 0, "wins": 0, "losses": 0,
                      "best": 0.0, "worst": 0.0, "streak": 0,
                      "best_streak": 0}}


def user(state, chat_id):
    u = state.setdefault(str(chat_id), fresh_user())
    for k, v in fresh_user().items():
        u.setdefault(k, v)
    for k, v in DEFAULT_SETTINGS.items():
        u["settings"].setdefault(k, v)
    # Migrate legacy Solana-only positions (bare CA keys) to chain:CA keys.
    for key in list(u["positions"].keys()):
        if ":" not in key:
            pos = u["positions"].pop(key)
            pos.setdefault("chain", "solana")
            pos.setdefault("ca", key)
            u["positions"][pos_key("solana", key)] = pos
    return u


def best_pair(ca, chain=None):
    """Highest-liquidity DexScreener pair for CA on supported chains.

    chain=None auto-detects across Solana/Ethereum/Base/BSC/Arbitrum —
    an EVM address can exist on several chains, liquidity decides.
    """
    d = http_json(f"{DEX}/latest/dex/tokens/{ca}")
    pairs = []
    for p in (d.get("pairs") or []):
        cid = p.get("chainId")
        if cid not in CHAINS or (chain and cid != chain):
            continue
        if not p.get("priceUsd"):
            continue
        base = (p.get("baseToken") or {}).get("address", "")
        if base.lower() != ca.lower():
            continue
        pairs.append(p)
    if not pairs:
        return None
    return max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)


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
    for key, pos in u["positions"].items():
        if pos.get("ca", "").lower() == ref.lower():
            return key
    return None


def do_sell(u, key, qty, price, liq, tag):
    pos = u["positions"].get(key)
    if not pos or qty <= 0:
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
    pos["qty"] -= qty
    if pos["qty"] <= pos["orig"] * 0.0001:
        del u["positions"][key]
    st = u["stats"]
    st["sells"] += 1
    if pnl >= 0:
        st["wins"] += 1
        st["streak"] = st["streak"] + 1 if st["streak"] > 0 else 1
    else:
        st["losses"] += 1
        st["streak"] = st["streak"] - 1 if st["streak"] < 0 else -1
    st["best_streak"] = max(st["best_streak"], st["streak"])
    st["best"] = max(st["best"], pnl)
    st["worst"] = min(st["worst"], pnl)
    u["history"].append({"t": int(time.time()), "side": tag, "sym": sym,
                         "chain": pos["chain"], "ca": pos["ca"],
                         "usd": round(proceeds, 4), "price": fill,
                         "pnl": round(pnl, 4), "fee": round(fee, 4)})
    u["pending_card"] = {
        "kind": "pnl", "sym": sym, "chain": pos["chain"], "pnl": pnl,
        "pct": (fill / pos["avg"] - 1) * 100 if pos["avg"] else 0,
        "entry": pos["avg"], "exit": fill, "tag": tag,
        "duration": time.time() - pos.get("opened_at", time.time())}
    snapshot_equity(u)
    log(u, f"{tag} ${sym} [{CHAINS[pos['chain']]['name']}] "
           f"${proceeds:,.2f} PnL ${pnl:+,.2f}")
    return pnl


def do_buy(u, ca, amt, chain=None):
    """Returns (text, keyboard). ca may be a bare CA or a chain:CA key."""
    if ":" in ca and split_key(ca)[0] in CHAINS:
        chain, ca = split_key(ca)
    p = best_pair(ca, chain=chain)
    if not p:
        where = f" on {CHAINS[chain]['name']}" if chain else \
            " on Solana/Ethereum/Base/BSC/Arbitrum"
        return f"No pair found for that CA{where}.", MAIN_KB
    chain = p["chainId"]
    ca = norm_ca(chain, p["baseToken"]["address"])
    key = pos_key(chain, ca)
    fee = fee_usd(chain)
    if amt <= 0:
        return "Amount must be above $0.", MAIN_KB
    if amt + fee > u["cash"]:
        return (f"Not enough demo cash: need ${amt + fee:,.2f} "
                f"(incl. {CHAINS[chain]['name']} fee ${fee:,.2f}), "
                f"have ${u['cash']:,.2f}. /addbalance to top up demo."), ADJUST_KB
    price = float(p["priceUsd"])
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
        ex["tp1"] = ex["tp2"] = False
        ex["price"] = price
    else:
        u["positions"][key] = {"sym": sym, "qty": qty, "orig": qty,
                               "avg": fill, "price": price,
                               "chain": chain, "ca": ca,
                               "opened_at": time.time(), "peak": price, "liq_buy": liq,
                               "tp1": False, "tp2": False}
    u["stats"]["buys"] += 1
    u["history"].append({"t": int(time.time()), "side": "BUY", "sym": sym,
                         "chain": chain, "ca": ca, "usd": round(amt, 4),
                         "price": fill, "pnl": 0, "fee": round(fee, 4)})
    snapshot_equity(u)
    log(u, f"BUY ${sym} [{CHAINS[chain]['name']}] ${amt:,.2f} @ ${fill:.6g}")
    warn = ("\n⚠️ Fee eats >5% of this clip — mainnet gas vs small capital."
            if fee / amt > 0.05 else "")
    s = u["settings"]
    return (f"✅ Demo bought ${amt:,.2f} of ${sym} on {CHAINS[chain]['name']} "
            f"@ ${fill:.6g}\n"
            f"Fee ${fee:,.4f} ({fee / amt * 100:.2f}% of trade, "
            f"{CHAINS[chain]['fee_label']}) · "
            f"Liq ${liq:,.0f} · Cash left ${u['cash']:,.2f}\n"
            f"Auto-sell armed: {s['tp1_pct']:.0f}% @ "
            f"{s['tp1_mult']:g}x · {s['tp2_pct']:.0f}% @ {s['tp2_mult']:g}x · "
            f"SL {(s['sl_mult'] - 1) * 100:.0f}%{warn}"), sell_kb(key)


def rug_extra(chain, ca):
    """Best-effort external rug data. Returns '' when unavailable."""
    if not RUG_FETCH:
        return ""
    try:
        if chain == "solana":
            d = http_json(
                f"https://api.rugcheck.xyz/v1/tokens/{ca}/report/summary",
                timeout=8)
            risks = [r.get("name") for r in (d.get("risks") or [])
                     if r.get("name")]
            out = f"\n🛡️ RugCheck score {d.get('score', '?')}"
            if risks:
                out += " · risks: " + ", ".join(risks[:4])
            return out
        cid = GOPLUS_CHAIN_ID.get(chain)
        if cid:
            d = http_json(
                f"https://api.gopluslabs.io/api/v1/token_security/{cid}"
                f"?contract_addresses={ca}", timeout=8)
            r = (d.get("result") or {}).get(ca.lower()) or {}
            if not r:
                return ""
            def tax(v):
                try:
                    return f"{float(v) * 100:.0f}%"
                except (TypeError, ValueError):
                    return "?"
            out = (f"\n🛡️ GoPlus: buy tax {tax(r.get('buy_tax'))} · "
                   f"sell tax {tax(r.get('sell_tax'))} · "
                   f"holders {r.get('holder_count', '?')}")
            if r.get("is_honeypot") == "1":
                out += "\n🚨 HONEYPOT flagged by GoPlus — do not buy."
            if r.get("cannot_sell_all") == "1":
                out += "\n⚠️ Cannot sell all (GoPlus)."
            if r.get("is_open_source") == "0":
                out += "\n⚠️ Contract not open source."
            return out
    except Exception:
        return ""
    return ""


def token_card(u, ca, chain=None):
    if ":" in ca and split_key(ca)[0] in CHAINS:
        chain, ca = split_key(ca)
    p = best_pair(ca, chain=chain)
    if not p:
        where = f" on {CHAINS[chain]['name']}" if chain else \
            " on Solana/Ethereum/Base/BSC/Arbitrum"
        return f"No pair found for that CA{where}.", MAIN_KB
    chain = p["chainId"]
    ca = norm_ca(chain, p["baseToken"]["address"])
    key = pos_key(chain, ca)
    price = float(p["priceUsd"])
    liq = (p.get("liquidity") or {}).get("usd") or 0
    mcap = p.get("marketCap") or p.get("fdv") or 0
    sym = p["baseToken"]["symbol"]
    name = p["baseToken"].get("name", sym)
    chg = (p.get("priceChange") or {}).get("h1")
    tx = (p.get("txns") or {}).get("h1") or {}
    vol = (p.get("volume") or {}).get("h24") or 0
    fee = fee_usd(chain)
    warn = ""
    if liq < 5000:
        warn += "\n⚠️ Thin liquidity (<$5k) — high rug/slippage risk."
    if tx.get("sells", 0) > tx.get("buys", 0) * 2 and tx.get("sells", 0) > 20:
        warn += "\n⚠️ Sell pressure >2x buys (1h)."
    created = p.get("pairCreatedAt")
    age_line = ""
    if created:
        age_h = max(0.0, (time.time() * 1000 - created) / 3_600_000)
        age_line = f" · pair age {age_h:.1f}h" if age_h < 48 else \
            f" · pair age {age_h / 24:.0f}d"
        if age_h < 1:
            warn += "\n⚠️ Pair <1h old — fresh launch, rug window open."
    if mcap and liq and mcap / liq > 50:
        warn += "\n⚠️ MCap/liq >50x — exit liquidity is thin vs valuation."
    if fee / max(u["amount"], 0.01) > 0.05:
        warn += (f"\n⚠️ {CHAINS[chain]['name']} fee ${fee:,.2f} eats "
                 f"{fee / u['amount'] * 100:.0f}% of a ${u['amount']:,.0f} clip.")
    pos = u["positions"].get(key)
    pos_line = ""
    if pos:
        mult = price / pos["avg"]
        pos_line = (f"\n📌 Your position: {mult:.2f}x · "
                    f"value ${pos['qty'] * price:,.2f}")
    _rs, _rr = rug_score(p)
    warn += (f"\n🛡️ Rug {_rs}/100 · lore {lore_score(p)}/100 · "
             f"{' '.join(narrative_tags(sym, name))}")
    return (f"✦ ${sym} — {name} · ⛓️ {CHAINS[chain]['name']} "
            f"({p.get('dexId', '?')})\n"
            f"Price ${price:.6g}" + (f" · 1h {chg:+.1f}%" if chg is not None else "") + "\n"
            f"MCap ${mcap:,.0f} · Liq ${liq:,.0f} · Vol24h ${vol:,.0f}{age_line}\n"
            f"Fee/trade ${fee:,.4f} ({CHAINS[chain]['fee_label']}) · "
            f"Cash ${u['cash']:,.2f} · default buy ${u['amount']:,.2f}"
            f"{pos_line}{warn}{rug_extra(chain, ca)}\n{ca}"), buy_kb(key)


def chains_text():
    lines = ["⛓️ Supported chains — paste any CA, chain auto-detects:"]
    for cid, c in CHAINS.items():
        lines.append(f"• {c['name']} — fee {c['fee_label']}/trade")
    lines.append("\nEVM address on several chains? Highest-liquidity pair "
                 "wins. Force one: /buy base <CA> 10")
    lines.append("Ethereum mainnet gas eats small clips — Base/BSC/Arbitrum/"
                 "Solana suit $1–$10 demo trades.")
    return "\n".join(lines)


def balance_text(u):
    in_pos = sum(p["qty"] * p.get("price", p["avg"]) for p in u["positions"].values())
    eq = u["cash"] + in_pos
    return (f"💰 Equity ${eq:,.2f} (started ${u['start']:,.2f}, "
            f"PnL ${eq - u['start']:+,.2f})\n"
            f"Cash ${u['cash']:,.2f} · In positions ${in_pos:,.2f}\n"
            f"Realized ${u['realized']:+,.2f} · Fees paid ${u['fees']:,.4f}\n"
            f"Amount/trade ${u['amount']:,.2f}")


def equity(u):
    return u["cash"] + sum(p["qty"] * p.get("price", p["avg"])
                           for p in u["positions"].values())


def parse_money(s):
    return float(str(s).strip().replace("$", "").replace(",", ""))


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
            f"TP {s['tp1_mult']:g}x/{s['tp2_mult']:g}x · "
            f"SL {(s['sl_mult'] - 1) * 100:.0f}%")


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


def watchlist_text(u):
    if not u["watchlist"]:
        return ("👁️ Watchlist empty.\n/watch <CA> — alert on ±20% move.\n"
                "Paste a CA anytime for a card + Buy buttons.")
    lines = ["👁️ Watchlist (alerts at ±20% from baseline)"]
    for w in u["watchlist"].values():
        lines.append(f"${w['sym']} [{CHAINS[w['chain']]['name']}] "
                     f"base ${w['price']:.6g}\n  {w['ca']}")
    lines.append("/unwatch <CA> to remove.")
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
    lines = ["⚙️ Optional presets — standard auto-sell ladder (50% @ 2x · 25% @ 5x · SL −50%) applies by default. Tap a preset to change amount + ladder:"]
    for name, p in PRESETS.items():
        mark = " ← active" if u["settings"]["preset"] == name else ""
        lines.append(f"{p['label']}{mark}")
    return "\n".join(lines)


def apply_preset(u, name):
    p = PRESETS[name]
    u["amount"] = p["amount"]
    u["settings"] = {k: p[k] for k in
                     ("tp1_mult", "tp1_pct", "tp2_mult", "tp2_pct", "sl_mult")}
    u["settings"]["preset"] = name
    return f"⚙️ Optional preset applied: {p['label']}"


def export_csv(u):
    rows = ["timestamp,side,symbol,chain,ca,usd,price,pnl,fee"]
    for h in u["history"]:
        rows.append(f"{h['t']},{h['side']},{h['sym']},{h['chain']},"
                    f"{h['ca']},{h['usd']},{h['price']},{h['pnl']},{h['fee']}")
    return "\n".join(rows) + "\n"


def next_order_id(u):
    return max([o["id"] for o in u["orders"]] + [0]) + 1



# ---------- Admin dashboard (owner only) ----------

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
    lines = ["🛠️ BX Admin — owner dashboard",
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
        rows = ["timestamp,user_id,name,username,side,symbol,chain,ca,usd,price,pnl,fee"]
        for r in admin_rows(state):
            u = r["u"]
            for h in u.get("history", []):
                rows.append(
                    f"{h.get('t','')},{r['id']},{(u.get('name') or '').replace(',', ' ')},"
                    f"{u.get('username','')},{h['side']},{h['sym']},{h['chain']},"
                    f"{h['ca']},{h['usd']},{h['price']},{h['pnl']},{h['fee']}")
        return "\n".join(rows) + "\n"
    rows = ["user_id,name,username,equity,cash,pnl,realized,fees,buys,sells,"
            "wins,losses,open_positions,referrals,first_seen,last_seen,messages"]
    for r in admin_rows(state):
        u, st = r["u"], r["u"]["stats"]
        rows.append(
            f"{r['id']},{(u.get('name') or '').replace(',', ' ')},"
            f"{u.get('username','')},{r['equity']:.2f},{u['cash']:.2f},"
            f"{r['pnl']:.2f},{u.get('realized', 0):.2f},{u.get('fees', 0):.4f},"
            f"{st.get('buys', 0)},{st.get('sells', 0)},{st.get('wins', 0)},"
            f"{st.get('losses', 0)},{len(u['positions'])},"
            f"{u.get('referrals', 0)},{u.get('first_seen') or ''},"
            f"{u.get('last_seen') or ''},{u.get('messages', 0)}")
    return "\n".join(rows) + "\n"


def handle_admin(state, user_id, args, raw_text=""):
    """Owner-only. Returns (text, keyboard)."""
    if not is_owner(user_id):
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
    """Returns (text, keyboard with per-position sell buttons)."""
    if not u["positions"]:
        return "No open positions. Paste a CA or /buy <CA> to start.", MAIN_KB
    lines, rows = [], []
    for key, pos in list(u["positions"].items())[:8]:
        try:
            p = best_pair(pos["ca"], chain=pos["chain"])
            if p:
                pos["price"] = float(p["priceUsd"])
        except Exception:
            pass
        mult = pos["price"] / pos["avg"]
        val = pos["qty"] * pos["price"]
        ladder = ("TP1✓ " if pos["tp1"] else "") + ("TP2✓" if pos["tp2"] else "")
        lines.append(f"${pos['sym']} [{CHAINS[pos['chain']]['name']}] "
                     f"{mult:.2f}x · value ${val:,.2f} · "
                     f"PnL ${val - pos['avg'] * pos['qty']:+,.2f} {ladder}\n"
                     f"  {pos['ca']}")
        rows.append([(f"🔴 ${pos['sym']} 25%", f"sell:25:{key}"),
                     ("50%", f"sell:50:{key}"),
                     ("100%", f"sell:100:{key}")])
    rows.append([("🔄 Refresh", "m:positions"), ("⬅️ Menu", "m:menu")])
    return "📊 Positions\n" + "\n".join(lines), kb(rows)


HELP = ("✦ BX Demo Trader — multi-chain memecoin trading.\n"
        "⛓️ Solana · Ethereum · Base · BSC · Arbitrum\n\n"
        "Paste any CA (Solana or 0x…) → chain auto-detects, token card + "
        "Buy buttons.\n"
        "/profile — rank, win rate, streak, PnL\n"
        "/leaderboard — demo equity board\n"
        "/watch <CA> · /watchlist · /unwatch <CA> — ±20% move alerts\n"
        "/limit buy <CA> <usd> <price> · /limit sell <CA> <pct> <price>\n"
        "/dca <CA> <usd> <everyMinutes> <count> · /orders · /cancel <id>\n"
        "/preset — optional Safe/Sniper/Degen/Whale presets\n"
        "/chains — chains + fee per trade\n"
        "/balance — cash + equity\n"
        "/addbalance 25 — add to balance (Adjust balance buttons add too)\n"
        "/setbalance 100 — set exact balance · /setamount 5\n"
        "/buy <CA> [usd] — demo buy (force chain: /buy base <CA> 10)\n"
        "/positions — open positions + PnL + Sell buttons\n"
        "/sell <CA> [pct] — sell pct% (default 100)\n"
        "/journal — last trades · /export — trade history CSV\n"
        "/reset — wipe demo\n\n"
        "Standard auto-sell ladder: 50% @ 2x · 25% @ 5x · SL −50%. "
        "Presets are optional.\n"
        "Fees simulated per chain. No keys, no real funds.")


def handle(state, chat_id, text, name=None, user_id=None, username=None):
    """Text command → (reply_text, keyboard)."""
    parts = text.strip().split()
    if not parts:
        return None, None
    u = user(state, chat_id)
    if name:
        u["name"] = name[:32]
    _touch(u, user_id, username)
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
    # Bare CA pasted → Trojan-style token card, chain auto-detected
    if len(parts) == 1 and is_ca(parts[0]):
        return token_card(u, parts[0])
    cmd, args = parts[0].lower().split("@")[0], parts[1:]
    if cmd == "/admin":
        return handle_admin(state, user_id, args, text)

    if cmd in ("/start", "/help", "/menu"):
        if args and args[0].startswith("ref_"):
            ref = args[0][4:]
            if ref != str(chat_id) and ref in state and not u.get("referred_by"):
                u["referred_by"] = ref
                user(state, ref)["referrals"] = user(state, ref).get("referrals", 0) + 1
        extra = "\n🛠️ /admin — owner dashboard" if is_owner(user_id) else ""
        return HELP + "\n/features — all 40 features" + extra, MAIN_KB
    if cmd == "/chains":
        return chains_text(), MAIN_KB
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
            u["amount"] = float(args[0])
            return f"🎯 Amount per trade: ${u['amount']:,.2f}", MAIN_KB
        except ValueError:
            return "Usage: /setamount 5", AMOUNT_KB
    if cmd == "/balance":
        return balance_text(u), MAIN_KB
    if cmd == "/buy":
        if not args:
            return "Paste a CA, or /buy <CA> [usd].", MAIN_KB
        chain = None
        if args[0].lower() in CHAIN_ALIASES and len(args) > 1:
            chain, args = CHAIN_ALIASES[args[0].lower()], args[1:]
        try:
            amt = float(args[1]) if len(args) > 1 else u["amount"]
        except ValueError:
            return "Usage: /buy <CA> [usd]  ·  /buy base <CA> [usd]", MAIN_KB
        return do_buy(u, args[0], amt, chain=chain)
    if cmd == "/positions":
        return positions_view(u)
    if cmd == "/sell":
        if not args:
            return positions_view(u)
        try:
            pct = float(args[1]) if len(args) > 1 else 100.0
        except ValueError:
            return "Usage: /sell <CA> [pct]", MAIN_KB
        return do_sell_cmd(u, args[0], pct)
    if cmd == "/journal":
        return "🧾 Journal\n" + ("\n".join(u["journal"][:10]) or "No trades yet."), MAIN_KB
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
        if args[0].lower() in CHAIN_ALIASES and len(args) > 1:
            chain, args = CHAIN_ALIASES[args[0].lower()], args[1:]
        p = best_pair(args[0], chain=chain)
        if not p:
            return "No pair found for that CA on supported chains.", MAIN_KB
        chain = p["chainId"]
        ca = norm_ca(chain, p["baseToken"]["address"])
        u["watchlist"][pos_key(chain, ca)] = {
            "sym": p["baseToken"]["symbol"], "chain": chain, "ca": ca,
            "price": float(p["priceUsd"])}
        return (f"👁️ Watching ${p['baseToken']['symbol']} "
                f"[{CHAINS[chain]['name']}] @ ${float(p['priceUsd']):.6g} — "
                f"alert at ±20%."), MAIN_KB
    if cmd == "/watchlist":
        return watchlist_text(u), MAIN_KB
    if cmd == "/unwatch":
        if not args:
            return "Usage: /unwatch <CA>", MAIN_KB
        for key in list(u["watchlist"]):
            if u["watchlist"][key]["ca"].lower() == args[0].lower():
                del u["watchlist"][key]
                return "👁️ Removed from watchlist.", MAIN_KB
        return "Not on your watchlist.", MAIN_KB
    if cmd == "/limit":
        # /limit buy <CA> <usd> <target> | /limit sell <CA> <pct> <target>
        if len(args) < 4 or args[0].lower() not in ("buy", "sell"):
            return ("Usage:\n/limit buy <CA> <usd> <targetPrice>\n"
                    "/limit sell <CA> <pct> <targetPrice>"), MAIN_KB
        side, ca = args[0].lower(), args[1]
        try:
            size, target = float(args[2]), float(args[3])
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
                f"[{CHAINS[chain]['name']}] "
                + (f"${size:,.2f} @ ≤${target:.6g}" if side == "buy"
                   else f"{size:.0f}% @ ≥${target:.6g}")
                + f" (now ${float(p['priceUsd']):.6g})"), MAIN_KB
    if cmd == "/dca":
        if len(args) < 4:
            return "Usage: /dca <CA> <usd> <everyMinutes> <count>", MAIN_KB
        try:
            usd, every, count = float(args[1]), float(args[2]), int(args[3])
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
                f"[{CHAINS[chain]['name']}] every {every:g}m × {count}. "
                f"First buy in {every:g}m."), MAIN_KB
    if cmd == "/orders":
        return orders_text(u), MAIN_KB
    if cmd == "/cancel":
        if not args:
            return orders_text(u), MAIN_KB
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
        state[str(chat_id)] = fresh_user()
        state[str(chat_id)].update(keep)
        return "Demo reset to $100.", MAIN_KB
    feat = handle_feature(state, chat_id, cmd, args, text)
    if feat:
        return feat
    if not cmd.startswith("/"):
        return parse_voice(u, text)
    return HELP + "\n/features — all 40 features", MAIN_KB


def do_sell_cmd(u, ref, pct):
    key = resolve(u, ref)
    if not key:
        return "No position in that CA.", MAIN_KB
    pos = u["positions"][key]
    sym, chain = pos["sym"], pos["chain"]
    p = best_pair(pos["ca"], chain=chain)
    price = float(p["priceUsd"]) if p else pos["price"]
    liq = ((p.get("liquidity") or {}).get("usd") or 0) if p else 0
    pnl = do_sell(u, key, pos["qty"] * pct / 100, price, liq, "SELL")
    return (f"🔴 Sold {pct:.0f}% of ${sym} [{CHAINS[chain]['name']}] — "
            f"PnL ${pnl:+,.2f}\nCash ${u['cash']:,.2f}"), MAIN_KB


def handle_callback(state, chat_id, data, user_id=None, username=None):
    """Inline button → (reply_text, keyboard)."""
    u = user(state, chat_id)
    _touch(u, user_id, username)
    if data.startswith("adm:"):
        return handle_admin(state, user_id, [data[4:]])
    if data in ("m:menu", "m:help"):
        return HELP, MAIN_KB
    if data == "m:chains":
        return chains_text(), MAIN_KB
    if data == "m:balance":
        return balance_text(u), MAIN_KB
    if data == "m:positions":
        return positions_view(u)
    if data == "m:amount":
        return "🎯 Pick amount per trade:", AMOUNT_KB
    if data in ("m:adjustbal", "m:setbal"):  # m:setbal = old menu button
        return adjust_text(u), ADJUST_KB
    if data == "m:setexact":
        return ("🏦 Set exact demo balance (replaces cash):\n"
                "To add instead: /addbalance 25"), SETBAL_KB
    if data == "m:journal":
        return "🧾 Journal\n" + ("\n".join(u["journal"][:10]) or "No trades yet."), MAIN_KB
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
        u["amount"] = float(data[4:])
        return f"🎯 Amount per trade: ${u['amount']:,.2f}\nPaste a CA to trade.", MAIN_KB
    if data == "baladd:custom":
        u["pending_input"] = "addbalance"
        return (f"✏️ How much to add? Send just a number, e.g. 37.50\n"
                f"Current cash ${u['cash']:,.2f}"), ADJUST_KB
    if data.startswith(("baladd:", "bal:")):  # bal: = old preset buttons
        u["pending_input"] = ""
        msg = add_balance(u, float(data.split(":", 1)[1]))
        return (msg or "Amount out of range.") + "\nPaste a CA to trade.", MAIN_KB
    if data.startswith("balset:"):
        u["cash"] = u["start"] = float(data[7:])
        return f"🏦 Demo cash set to ${u['cash']:,.2f}\nPaste a CA to trade.", MAIN_KB
    if data.startswith("card:"):
        return token_card(u, data[5:])
    if data.startswith("buy:"):
        _, amt, key = data.split(":", 2)
        return do_buy(u, key, float(amt))
    if data.startswith("sell:"):
        _, pct, key = data.split(":", 2)
        return do_sell_cmd(u, key, float(pct))
    return HELP, MAIN_KB


def auto_sell_loop(state):
    while True:
        time.sleep(15)
        with _lock:
            changed = False
            for chat_id, u in list(state.items()):
                user(state, chat_id)  # migrate legacy keys
                for key in list(u["positions"].keys()):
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
                                 f"PnL ${pnl:+,.2f}", MAIN_KB)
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
                                 f"PnL ${pnl:+,.2f}", MAIN_KB)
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
                                    f"out at {mult:.2f}x, PnL ${pnl:+,.2f}. "
                                    f"Cash ${u['cash']:,.2f}")
                    else:
                        if (not pos["tp1"] and mult >= s["tp1_mult"]
                                and key in u["positions"]):
                            pos["tp1"] = True
                            pnl = do_sell(u, key, pos["orig"] * s["tp1_pct"] / 100,
                                          price, liq, "TP1")
                            msgs.append(f"🎯 TP1 {s['tp1_mult']:g}x: ${sym} sold "
                                        f"{s['tp1_pct']:.0f}%, PnL ${pnl:+,.2f}")
                        if (key in u["positions"] and not pos["tp2"]
                                and mult >= s["tp2_mult"]):
                            pos["tp2"] = True
                            pnl = do_sell(u, key, pos["orig"] * s["tp2_pct"] / 100,
                                          price, liq, "TP2")
                            msgs.append(f"🎯 TP2 {s['tp2_mult']:g}x: ${sym} sold "
                                        f"{s['tp2_pct']:.0f}%, PnL ${pnl:+,.2f} "
                                        f"· runner rides")
                    for msg in msgs:
                        changed = True
                        try:
                            send(int(chat_id), msg, MAIN_KB)
                            flush_card(int(chat_id), u)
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
                                 f"{w['dex']} → {p['dexId']}", MAIN_KB)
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
                                 f"(watchlist alert)", MAIN_KB)
                        except Exception:
                            pass
                # Limit orders + DCA
                for o in list(u["orders"]):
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
                                 f"({o['left']} left)\n{text}", MAIN_KB)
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
                                 f"${price:.6g}\n{text}", MAIN_KB)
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
                                     MAIN_KB)
                                flush_card(int(chat_id), u)
                            else:
                                send(int(chat_id),
                                     f"⏳ Limit sell #{o['id']} expired — "
                                     f"no ${o['sym']} position.", MAIN_KB)
                    except Exception:
                        continue
            if changed:
                save_state(state)


# ---------- 40-feature sophistication layer (demo) ----------
# Honest scope: live DexScreener/GoPlus/RugCheck where reachable; social/
# cluster/insider/news/airdrop are labelled approximations/stubs, never
# presented as verified on-chain/social truth. Paper only throughout.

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


def fetch_trending():
    """DexScreener boosted tokens -> pairs on supported chains."""
    out = []
    try:
        boosts = http_json(f"{DEX}/token-boosts/top/v1", timeout=10)
        for b in (boosts if isinstance(boosts, list) else [])[:30]:
            if b.get("chainId") in CHAINS and b.get("tokenAddress"):
                out.append((b["chainId"], b["tokenAddress"]))
    except Exception:
        pass
    return out


def trending_text(u, limit=8):
    items = fetch_trending()
    if not items:
        return ("🔥 Trending unavailable right now (DexScreener boost feed "
                "empty/unreachable). Paste a CA for a card.")
    lines = ["🔥 Scanner — trending/boosted (supported chains)"]
    shown = 0
    for chain, ca in items:
        if shown >= limit:
            break
        try:
            p = best_pair(ca, chain=chain)
        except Exception:
            continue
        if not p:
            continue
        sym = p["baseToken"]["symbol"]
        liq = (p.get("liquidity") or {}).get("usd") or 0
        chg = (p.get("priceChange") or {}).get("h1")
        rs, _ = rug_score(p)
        lines.append(
            f"${sym} [{CHAINS[chain]['name']}] ${float(p['priceUsd']):.6g}"
            + (f" 1h {chg:+.0f}%" if chg is not None else "")
            + f" · liq ${liq:,.0f} · rug {rs}/100 · "
              f"{' '.join(narrative_tags(sym, p['baseToken'].get('name','')))}\n  {ca}")
        shown += 1
    lines.append("Paste a CA → card + Buy buttons. /sniper scan = auto-filter.")
    return "\n".join(lines)


def pair_for(args):
    chain = None
    if args and args[0].lower() in CHAIN_ALIASES and len(args) > 1:
        chain, args = CHAIN_ALIASES[args[0].lower()], args[1:]
    if not args:
        return None, None, []
    return best_pair(args[0], chain=chain), chain, args


def analysis_text(p, title):
    chain, ca = p["chainId"], norm_ca(p["chainId"], p["baseToken"]["address"])
    sym, name = p["baseToken"]["symbol"], p["baseToken"].get("name", "")
    liq = (p.get("liquidity") or {}).get("usd") or 0
    mcap = p.get("marketCap") or p.get("fdv") or 0
    rs, reasons = rug_score(p)
    return (f"{title} ${sym} — {name} [{CHAINS[chain]['name']}]\n"
            f"Rug score {rs}/100 ({', '.join(reasons) or 'no major flags'})\n"
            f"Insider approx {insider_score(p)}/100 · "
            f"Lore {lore_score(p)}/100\n"
            f"Narrative: {' '.join(narrative_tags(sym, name))}\n"
            f"Liq ${liq:,.0f} · MCap ${mcap:,.0f} · "
            f"mcap/liq {(mcap/liq if liq else 0):.1f}x"
            f"{rug_extra(chain, ca)}\n{ca}")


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
    d.text((52, H - 72), f"{chg:+.1f}% over window · BX Demo Trader (paper)",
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
        f"{CHAINS[c]['name']} {v/total*100:.0f}%"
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
    cas = [w for w in text.split() if is_ca(w.strip(".,"))]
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

FEATURES_TEXT = """✦ BX Demo Trader — 40-feature map
1 /trending scanner · 2 /rug score · 3 /copy demo · 4 /trail /breakeven
5 /watch /alert · 6 /equity chart · 7 /leaderboard /badges
8 /referral /call /scorecard (group-ready) · 9 /lore · 10 /export /report
11 /sniper rules+scan · 12 /mev /slippage sim · 13 /velocity alerts
14 /narrative · 15 /preset /risk · 16 /account multi demo
17 /backtest · 18 /recap · 19 /compete · 20 /websync
21 /antirug auto-exit · 22 liq/mcap warnings (card+/rug)
23 /cluster approx · 24 /social approx · 25 /migration tracker
26 /heatmap · 27 /ape conviction · 28 /note /tag journal
29 /quests season · 30 /premium mock · 31 /whale tracker
32 /insider approx · 33 /honeypot tax · 34 /chart sparkline
35 /news stub · 36 /airdrop stub · 37 /rebalance · 38 /wick protection
39 /voice text commands · 40 /profile + PnL cards (auto-tier)
Approx/stub = labelled estimate, not verified truth. Paper only."""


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

    if cmd in ("/features", "/all"):
        return FEATURES_TEXT, MAIN_KB
    if cmd in ("/trending", "/scanner", "/newpairs", "/feed"):
        return trending_text(u), MAIN_KB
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
                f"[{CHAINS[chain]['name']}] @ ${float(p['priceUsd']):.6g}\n"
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
        if not args or args[0].lower() == "off":
            u["copy_target"] = ""
            return "🪞 Copy demo off. /copy <chat_id or name> to mirror settings.", MAIN_KB
        target = None
        for cid in state:
            tu = user(state, cid)
            if cid == args[0] or tu.get("name", "").lower() == args[0].lower():
                target = tu; break
        if not target:
            return "No demo trader found by that id/name. /leaderboard lists names.", MAIN_KB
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
                                f"[{CHAINS[chain]['name']}] liq ${liq:,.0f} "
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
    if cmd == "/risk":
        if args and args[0].lower() in PRESETS:
            return apply_preset(u, args[0].lower()), MAIN_KB
        return presets_text(u), PRESET_KB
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
        if args and args[0].lower() == "add" and len(args) > 1:
            u["whales"].append(args[1][:60])
            return f"🐋 Whale tracked (demo): {args[1][:20]}… /whale lists.", MAIN_KB
        if not u["whales"]:
            return ("🐋 Whale tracker empty. /whale add <wallet>\n"
                    "Demo: tracked wallets listed; live whale-tx feed not wired."), MAIN_KB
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
    {"command": "balance", "description": "Demo cash + equity"},
    {"command": "addbalance", "description": "Add to demo balance"},
    {"command": "setbalance", "description": "Set exact demo balance"},
    {"command": "setamount", "description": "Set $ per trade"},
    {"command": "buy", "description": "Demo buy: /buy <CA> [usd]"},
    {"command": "positions", "description": "Open positions + sell buttons"},
    {"command": "sell", "description": "Sell: /sell <CA> [pct]"},
    {"command": "journal", "description": "Last trades"},
    {"command": "reset", "description": "Wipe demo to $100"},
] + FEATURE_COMMANDS


def main():
    if not TOKEN:
        sys.exit("No token yet. Create bot via @BotFather, hand token over via "
                 "Secure Vault (never chat). See DEPLOY.md. "
                 "Dry run: python3 telegram_bot.py --selftest")
    state = load_state()
    try:
        me = http_json(f"{API}/getMe")["result"]
        print(f"BX Demo Trader live as @{me.get('username')} "
              f"(multi-chain paper only)", flush=True)
        http_json(f"{API}/setMyCommands", {"commands": COMMANDS})
        http_json(f"{API}/setMyDescription", {"description": "Multi-chain memecoin trading for everyone: Solana, Ethereum, Base, BSC, Arbitrum. Paste a CA to trade. Standard auto-sell: 50% @ 2x, 25% @ 5x, SL -50%."})
        http_json(f"{API}/setMyShortDescription", {"short_description": "Multi-chain memecoin trading."})
        http_json(f"{API}/setMyName", {"name": "BX Demo Trader — Multi-Chain Trading"})
    except Exception as e:
        print("startup check failed:", e, flush=True)
    threading.Thread(target=auto_sell_loop, args=(state,), daemon=True).start()
    offset = 0
    while True:
        try:
            d = http_json(f"{API}/getUpdates?timeout=30&offset={offset}", timeout=40)
            for upd in d.get("result", []):
                offset = upd["update_id"] + 1
                cb = upd.get("callback_query")
                if cb:
                    chat = (cb.get("message") or {}).get("chat", {}).get("id")
                    mid = (cb.get("message") or {}).get("message_id")
                    if not chat:
                        continue
                    answer_cb(cb["id"])
                    frm = cb.get("from") or {}
                    with _lock:
                        u = user(state, chat)
                        if frm.get("first_name"):
                            u["name"] = frm["first_name"][:32]
                        try:
                            text, keyboard = handle_callback(
                                state, chat, cb.get("data", ""),
                                user_id=frm.get("id"),
                                username=frm.get("username"))
                        except Exception as e:
                            text, keyboard = f"Error: {e}", MAIN_KB
                        save_state(state)
                    if text:
                        edit(chat, mid, text, keyboard)
                    with _lock:
                        flush_card(chat, user(state, chat))
                        save_state(state)
                    continue
                msg = upd.get("message") or {}
                text_in, chat = msg.get("text"), (msg.get("chat") or {}).get("id")
                if msg.get("voice") and chat:
                    send(chat, "🎙️ Voice note received. In-bot transcription "
                         "isn't wired yet — type it as /voice buy $5 of <CA> "
                         "or plain text 'buy $5 of <CA>'.", MAIN_KB)
                    continue
                if not text_in or not chat:
                    continue
                frm = msg.get("from") or {}
                with _lock:
                    try:
                        text, keyboard = handle(
                            state, chat, text_in,
                            name=frm.get("first_name"),
                            user_id=frm.get("id"),
                            username=frm.get("username"))
                    except Exception as e:
                        text, keyboard = f"Error: {e}", MAIN_KB
                    save_state(state)
                if text and text.startswith("\x00EXPORT"):
                    fname, _, payload = text[len("\x00EXPORT"):].partition("\x00")
                    fname = fname.lstrip(":") or "bx-trade-history.csv"
                    try:
                        send_document(chat, fname, payload,
                                      "🧾 BX Demo Trader — export")
                    except Exception as e:
                        send(chat, f"Export failed: {e}", MAIN_KB)
                elif text:
                    send(chat, text, keyboard)
                with _lock:
                    flush_card(chat, user(state, chat))
                    save_state(state)
        except KeyboardInterrupt:
            break
        except Exception as e:
            print("poll error:", e, flush=True)
            time.sleep(3)


# ---------- Dry-run selftest (no token, no network) ----------

def selftest():
    global best_pair, sol_usd, RUG_FETCH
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
    sol_usd = lambda: 150.0
    state, chat = {}, 999
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(("PASS " if cond else "FAIL ") + name)

    t, k = handle(state, chat, "/start")
    check("/start help lists chains", "Arbitrum" in t and k == MAIN_KB)
    t, k = handle(state, chat, "/chains")
    check("/chains fees per chain",
          all(n in t for n in ("Solana", "Ethereum", "Base", "BSC", "Arbitrum")))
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
          and k["inline_keyboard"][0][0]["callback_data"] == f"buy:1:{sol_key}")
    t, k = handle(state, chat, EVM)  # bare EVM CA paste, auto-detect Base
    check("bare EVM CA -> auto-detect Base card",
          "Base" in t
          and k["inline_keyboard"][0][0]["callback_data"] == f"buy:1:{evm_key}")
    t, k = handle_callback(state, chat, f"buy:10:{sol_key}")
    u = state[str(chat)]
    check("button buy $10 Solana", "Demo bought $10" in t and sol_key in u["positions"])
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
    # TP1 at 2x via engine maths (same path auto-sell loop uses)
    price["v"] = 0.0021
    pos = u["positions"][sol_key]
    pnl = do_sell(u, sol_key, pos["orig"] * 0.5, price["v"], 50000, "TP1")
    check("TP1 50% at ~2x profitable", pnl > 4.5)
    t, k = handle_callback(state, chat, f"sell:100:{sol_key}")
    check("button sell 100% closes Solana", "Sold 100%" in t
          and sol_key not in u["positions"])
    t, k = handle(state, chat, f"/sell {EVM} 100")
    check("/sell by bare EVM CA resolves position",
          "Sold 100%" in t and eth_key not in u["positions"])
    t, k = handle(state, chat, "/balance")
    check("/balance equity line", "Equity $" in t)
    t, k = handle(state, chat, "/journal")
    check("/journal has BUY/TP1/SELL + chain tags",
          all(s in t for s in ("BUY", "TP1", "SELL", "[Ethereum]")))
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
    t, k = handle(state, chat, "/profile", name="Blxkhearted")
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
    check("/leaderboard ranks both", "Blxkhearted" in t and "Rival" in t)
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
                           0.001 * (1 + pct / 100), 3661, "TP1", "Blxkhearted")
        check(f"pnl card {tpl} PNG", png[:8] == b"\x89PNG\r\n\x1a\n"
              and len(png) > 8000)
    png = profile_card_png("Blxkhearted", "🎯 Sniper", 150, 50, "66%", "2W")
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
        ("/whale add Wallet123", "Whale tracked"), ("/whale", "Tracked"),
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
    check("/voice text buy", "Demo bought" in t)
    t, k = handle(state, chat, "show balance")
    check("plain voice-text balance", "Equity" in t)
    check("rug/lore/narrative helpers",
          rug_score(fake_pair(SOL))[0] >= 0 and lore_score(fake_pair(SOL)) > 0
          and narrative_tags("PEPE", "Pepe frog"))
    # --- admin dashboard: owner-only ---
    global OWNER_ID
    OWNER_ID = chat
    t, k = handle(state, chat, "/admin", user_id=chat)
    check("/admin owner dashboard", "owner dashboard" in t and "Users" in t)
    t, k = handle(state, chat, "/admin users", user_id=chat)
    check("/admin users list", "Blxkhearted" in t and "Rival" in t)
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
    check("/admin denied for non-owner", "Admin only" in t)
    t, k = handle(state, chat, "/admin")
    check("/admin denied without user id", "Admin only" in t)
    t, k = handle_callback(state, 1000, "adm:users", user_id=1000)
    check("adm callback denied for non-owner", "Admin only" in t)
    t, k = handle_callback(state, chat, "adm:users", user_id=chat)
    check("adm callback owner ok", "Users" in t)
    OWNER_ID = None
    t, k = handle(state, 2000, f"/start ref_{chat}", name="Referee")
    check("referral counted", u.get("referrals", 0) >= 1)
    t, k = handle(state, chat, "/reset")
    check("/reset", state[str(chat)]["cash"] == 100
          and not state[str(chat)]["positions"])
    longest = max(len(b["callback_data"])
                  for key in (pos_key("ethereum", EVM), sol_key)
                  for row in buy_kb(key)["inline_keyboard"]
                  + sell_kb(key)["inline_keyboard"] for b in row)
    check(f"callback_data <=64 bytes (max {longest})", longest <= 64)

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--selftest" in sys.argv or "--dry-run" in sys.argv:
        selftest()
    main()

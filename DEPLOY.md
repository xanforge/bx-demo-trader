# BX Demo Trader on Telegram — go-live pack

Demo only: paper money, live DexScreener prices, **no wallet / keys / real funds**.
Bot is built, dry-run tested, ready. Only missing piece: your BotFather token.

## Your 2 minutes (Blxkhearted Xvn, in Telegram app)
1. Open **@BotFather** → tap **Start**.
2. Send `/newbot`
3. Name when asked: `BX Demo Trader`
4. Username when asked (must end in `bot`, must be unique — try in order):
   `bxdemotrader_bot` → `blxkhearted_demo_bot` → `bx_demo_trader_bot`
5. BotFather replies with a token like `123456789:AAE...` — **do NOT paste it
   in WhatsApp/chat.** Anyone with that token controls the bot.
6. Tell Vesper "bot created" → you get a **Secure Vault** link → paste token
   there only. That same minute the bot goes live (below).
7. Optional polish in BotFather: `/setdescription` →
   `Multi-chain memecoin trading. Paste a CA to trade.`
   (Commands menu sets itself automatically on first start.)

If a token ever leaks: @BotFather → `/revoke` → pick the bot → new token via
Secure Vault again.

## Assistant go-live (the minute token lands in Secure Vault)
1. Write `~/workspace/projects/bx-demo-trader/.env`:
   `TELEGRAM_BOT_TOKEN=<from vault>` then `chmod 600 .env`
   (never print/log/commit it; `.gitignore` already covers it).
2. `bash systemd/install.sh`
   - Runs `--selftest`, installs `bx-demo-trader.service` as a user systemd
     service (`Restart=always`), enables + starts it.
   - This VM currently has **no systemd user bus** (checked 2026-12-21:
     "Failed to connect to bus"), so install.sh auto-falls-back to
     `./run.sh` (nohup + pidfile + `bot.log`). Re-run install.sh after any
     VM change; service file stays ready in `systemd/`.
3. Verify: log shows `BX Demo Trader live as @<username>` (getMe check),
   commands registered via setMyCommands.
4. Send him the bot link `https://t.me/<username>` → he taps Start → `/start`.

## What he gets in Telegram (Trojan-style)
- `/start` menu buttons: Balance · Positions · Set amount · Set balance ·
  Journal · Help
- **Paste any Solana CA** → token card (price, 1h %, mcap, liquidity,
  thin-liq / sell-pressure warnings, his position if held) + 🟢 Buy $1/$5/$10
- Buy confirmation + 🔴 Sell 25/50/100% buttons; `/positions` lists every
  position with its own sell buttons
- `/setbalance 100` `/setamount 5` (or preset buttons $5–$1,000 / $1–$25)
- `/buy <CA> [usd]` `/sell <CA> [pct]` `/journal` `/reset`
- **Auto-sell alerts pushed to chat** every 15s check: 50% @ 2x 🎯,
  25% @ 5x 🎯, stop-loss −50% 🛑, 25% runner rides
- Fees simulated low-priority: 0.0001 SOL/trade, shown as % of trade so
  small capital ($1 clips) isn't eaten

## Verified 2026-12-21 (dry run, no token, no network)
`python3 telegram_bot.py --selftest` → **13/13 PASS**: /start keyboard,
setbalance, amount button, bare-CA card + buy buttons, $10 button buy,
fee = $0.015, positions + sell buttons, TP1 maths, sell-100% close,
balance/journal/reset, callback_data ≤64 bytes. No-token start exits
cleanly with instructions instead of crashing.
Live-price path is the same DexScreener engine already verified in the
web version (https://bx-demo-trader.vercel.app).

## Ops
- Status: `./run.sh status` or `systemctl --user status bx-demo-trader`
- Logs: `bot.log` or `journalctl --user -u bx-demo-trader -f`
- Restart: `./run.sh restart`
- State: `demo_state.json` (per-chat demo balances/positions/journal)

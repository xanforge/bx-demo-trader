# BX Demo Trader — paper memecoin bot

**Live bot:** https://t.me/bxdemotrader_bot · **Web:** https://bx-demo-trader.vercel.app

Trojan-style demo trading for everyone. Live Solana memecoin prices
(DexScreener), rug data (RugCheck). **No wallet, no keys, no real funds.**

## Web app — how to use
1. Set demo balance ($5 / $50 / $100 / $1,000 / custom).
2. Paste a contract address (CA), search a name, or tap a trending token.
3. Read the rug panel: liquidity, age, top-10 holders, mint/freeze authority,
   RugCheck score. Top-10 over 30% = red flag (his rule).
4. Set amount per trade ($1–$25 presets or custom), check the fill preview
   (price impact + fee % of trade), hit **BUY**.
5. Positions refresh every 12s. Auto-sell ladder: **50% at 2x, 25% at 5x,
   stop-loss −50%**, 25% runner. Manual sell 25/50/100% anytime.
   Auto-sell only runs while the page is open.
6. Journal + portfolio PnL (realized/unrealized, win rate, fees paid) persist
   in the browser (localStorage). Reset demo wipes everything.

## Settings (small-capital first)
- Priority fee simulated: Low 0.0001 SOL (default) / Med 0.001 / High 0.005,
  converted at live SOL price. UI shows exactly what % of a small trade the fee eats.
- Slippage tolerance slider 1–50% (default 15%); simulated fill impact comes
  from trade size vs pool liquidity, capped by tolerance.

## Telegram bot (multi-chain demo) — see DEPLOY.md
`telegram_bot.py` — Python standard library only, no pip installs.
**Chains: Solana · Ethereum · Base · BSC · Arbitrum.** Paste any CA
(Solana base58 or EVM `0x…`) → chain auto-detects via DexScreener
(highest-liquidity pair wins; force with `/buy base <CA> 10`) → token
card with rug panel (liquidity/age/txns warnings + RugCheck on Solana,
GoPlus taxes/honeypot/holders on EVM) + Buy $1/$5/$10 buttons.
Fees simulated per chain: Solana 0.0001 SOL, Ethereum ~$1.50 gas,
Base ~$0.05, BSC ~$0.10, Arbitrum ~$0.10 — card warns when fee eats
>5% of the clip (mainnet vs small capital).
Trojan-style inline buttons, positions with Sell 25/50/100% buttons,
preset amount buttons; Adjust balance presets (+$5/+$25/+$50/+$100/+$500/+$1,000) and ✏️ custom amount ADD to current cash (`/addbalance 37.50`), while `/setbalance 100` separately sets an exact balance.
Commands: `/start /chains /balance /addbalance /setbalance /setamount /buy <CA> [usd]
/positions /sell <CA> [pct] /journal /reset`. Auto-sell alerts (50% @ 2x,
25% @ 5x, SL −50%) pushed to chat, checked every 15s, all chains.
Selftest: `python3 telegram_bot.py --selftest` (115/115, 2026-12-21).
Go-live: BotFather `/newbot` (his step) → token via Secure Vault only,
never chat → assistant writes `.env` (600) → `bash systemd/install.sh`
(systemd service, run.sh fallback). Dry run: `--selftest`.

## Verified 2026-12-21
- Vercel production deploy READY, https://bx-demo-trader.vercel.app → 200.
- DexScreener + RugCheck APIs reachable, CORS open for browser calls.
- Trade maths unit-tested: $10 buy @ $0.001, fee 0.15% of trade,
  TP1 sell 50% at 2x banks +$4.98, journal/equity correct.
- Headless Chromium screenshots blocked in sandbox (WebGL domain policy);
  visual check pending on his phone.

## Sophistication update 2026-12-21
- Bot profile: name/description/about set via Bot API; avatar image
  `bot-avatar.png` prepared (BotFather `/setuserpic` upload still needed —
  no Bot API for bot photo).
- `/profile` rank (Rookie→Whale), win rate, streak, best/worst, PnL +
  profile card image. `/leaderboard` demo equity board across users.
- `/watch <CA>` ±20% alerts, `/limit buy|sell`, `/dca`, `/orders`,
  `/cancel <id>` — checked every 15s in background loop.
- `/preset` Safe/Sniper/Degen/Whale copy-settings (amount + TP/SL ladder,
  auto-sell follows preset). `/export` trade-history CSV document.
- PnL cards (1200×675 PNG, PIL): auto template by tier — loss (red),
  small win (teal), 2x (green), 5x+ moon (purple/gold stars) — sent on
  every sell/TP/SL/limit-fill + profile card on `/profile`. Token,
  entry/exit, %/$, held duration, chain, trader, BX branding.
  Samples in `screenshots/pnl-*.png`, `screenshots/profile-card.png`.
- Selftest 38/38. Roadmap: BotFather avatar upload, copy-trading other
  users, trending feed, price-chart sparkline on cards, web-app parity.

## 40-feature layer (2026-12-21)
`/features` lists all 40: trending scanner, rug/lore/insider scores,
copy-settings demo, trailing/breakeven/antirug/wick exits, custom alerts,
equity + sparkline chart cards, badges/quests/XP/season, referral/calls/
scorecard, sniper scan rules, MEV/slippage sim, velocity, narrative tags,
multi demo accounts, backtest, recap, competitions, web-sync stub,
cluster/social approximations, migration tracker, heatmap, ape conviction,
journal notes/tags, premium mock, whale list, honeypot/tax check,
news/airdrop stubs, rebalance, voice-text commands, profile + PnL cards.
Approx/stub items are labelled in-bot; no auto-buy sniper, no payments,
no speech transcription, no live whale/social/news feeds.
Selftest: 95/95.

## Admin dashboard (owner only, 2026-12-21)
`/admin` — hidden from the public command menu, shown in `/start` only to
the owner. Checked against the Telegram user id (`from.id`), never chat
id; everyone else gets "Admin only." Owner id comes from `$BX_OWNER_ID`
or private `admin_owner.json` (chmod 600, gitignored — never commit it);
no owner configured = admin disabled.
- `/admin` overview: users, active 24h, total equity/cash, realized PnL,
  fees, trade counts, open positions, top traders (+ inline buttons)
- `/admin users` list w/ balances/PnL/trades/last active · `/admin user <id>`
  full detail · `/admin trades` latest across users · `/admin activity`
- `/admin leaderboard` · `/admin export` users CSV · `/admin export trades`
- `/admin broadcast <msg>` preview only — sending disabled (anti-spam stub)
Activity (username, first/last seen, message count) tracked per user from
this update. Selftest: 107/107.

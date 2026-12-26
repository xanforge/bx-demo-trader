# BX Trader — multi-chain trading bot

**Live bot:** https://t.me/bxdemotrader_bot · **Mini App:** https://bx-trader.onrender.com/app (open inside Telegram: bot menu button “BX App”, 📱 button in menus, or `/app`) · **Web demo:** https://bx-demo-trader.vercel.app

Trojan/Maestro-style multi-chain trading bot with two modes: **🟢 Demo** (default, paper trading) and **🔴 Live** (✅ Confirm LIVE button + generated/imported encrypted wallet + ✅ Confirm button per trade; never paste keys/seed phrases in chat — import uses a one-time secure HTTPS page, export is ephemeral auto-delete). **Live is configured**: Solana spot via Jupiter, Hyperliquid perps **mainnet** (capped $100 notional / 5x isolated), withdraw, bridge, multi-wallet, live limit/DCA/copy/sniper/anti-rug — all env-gated, capped and button-confirmed, with no fake fills. Demo trades are clearly labelled paper. Prices/intel from DexScreener, rug data from RugCheck/GoPlus. Health: https://bx-trader.onrender.com/health

## Upgrade 2026-12-26 (round 3) — Mini App paper/live separation + live balance
- **DEMO | LIVE is a segmented control** in the sticky Mini App header
  ("DEMO / Paper only" | "LIVE / Real funds"). Live mode adds a red
  viewport frame, a paper banner on the book card ("Every number in
  this card is paper only, not your wallet balance"), demoted
  "Paper equity", paper-suffixed stats, a separate live-wallet box,
  "Paper positions" with its own banner, and every live sell inside a
  red "Live sell — real wallet funds" box (sells a % of the wallet
  holding, not the paper quantity). "% of demo cash" sizing no longer
  exists in live mode. Trade card shows price/mcap/liquidity/changes/
  age/risk before BUY; the rest sits behind "More pair data".
- **Live balance (read-only):** in live mode the wallet box now shows
  the active wallet's SOL balance (real funds, SOL only — token
  holdings not included, updated time shown). Server-side
  `live_balance` in the Mini App state payload: public-address
  `getBalance` only, one RPC endpoint, 4s timeout, no retries, 60s
  cache (30s on failure), fail-soft to "unavailable". Demo mode never
  fetches it. USD estimate uses the already-cached SOL price only.
  No trading logic, caps, gates, fees or wallet handling changed.
- **Accessibility:** clickable rows are real buttons, 44px targets,
  aria-labels/live regions, labels associated, focus-visible,
  emoji icon system removed in the Mini App and web demo.
- **Web demo decision (2026-12-26): keep, do not merge or retire.**
  `index.html` (https://bx-demo-trader.vercel.app) stays as the public
  paper-only demo with the same PAPER labelling; the Telegram Mini
  App is the primary surface (shared book, demo + live). Merging
  would break existing public links and the web demo's standalone
  settings/rug panel; retiring would remove the no-Telegram trial
  path. Revisit only if the two surfaces drift in trading rules —
  the sell ladder and paper labelling are kept in sync manually.
- Tests: unit suite in `tests/` (incl.
  `test_live_balance_2026_12_26.py`); selftest gains a live-balance
  separation check. No real trade exercised.

## Upgrade 2026-12-26 (round 2) — restore hardening, alerts, watchlist
- **Backup restore can no longer brick a book.** `/restore` validates
  and sanitizes the file before applying anything: malformed core
  balances reject the whole file with the current book untouched,
  nested positions/watchlist/alerts/history keep only structurally
  sane entries (capped), settings/stats keep only known numeric
  fields, and wallet records are never restored. Wrong-typed legacy
  state self-heals on load instead of crashing every screen.
- **CSV exports are spreadsheet-safe.** `/export`, `/tax` and admin
  exports use proper CSV quoting and neutralise formula injection
  from attacker-controlled token symbols/names; numbers stay numbers.
- **Price alerts:** target must be > $0, duplicates refused, cap
  20 per book (chat + Mini App), `/alerts` lists numbered alerts and
  `/alerts remove <n>` removes one (previously clear-all only).
  Malformed alert entries are dropped by the checker instead of
  killing the background loop.
- **Watchlist is live:** `/watchlist` shows current price, % move
  from baseline and distance to the ±20% trigger, with an explicit
  feed-unavailable note per stale entry. Watchlist capped at 30
  (chat, button and Mini App; re-watching refreshes the baseline).
- **Labels:** History and Trade Review headers now carry the same
  demo-book label as Balance/Positions — never a bare LIVE header
  over paper numbers.
- Selftest 477/477 with `cryptography` installed; unit tests in
  `tests/` 25/25. No caps changed, no fee collection, no real
  trade exercised.

## Upgrade 2026-12-26 — book labelling, onboarding, duplicate taps
- **Demo book is never labelled as live money.** Balance, Positions,
  Journal, Risk Desk, Review, Size and Portfolio always show the demo
  (paper) book; in live mode their headers now say so explicitly
  ("🟢 DEMO book (paper) · 🔴 LIVE mode — live funds sit in /wallet")
  instead of a bare 🔴 LIVE header. Positions sell buttons in live
  mode are labelled 🔴 LIVE with a warning that they sell wallet
  holdings (quote + ✅ Confirm), not the demo position on the card.
  The Mini App mirrors this: "Demo book (paper)" title, live-mode
  note that the numbers are not the wallet, 🔴 LIVE sell labels.
- **/start + Menu are now a status screen**, not the full help wall:
  mode, demo cash/equity, open positions, amount/trade, ladder, and a
  3-step onboarding for a fresh book. `/help` keeps the full list.
- **Duplicate-tap guard:** the same Buy/Sell/top-up button re-tapped
  within 2.5s is ignored with an explanation instead of executing
  twice. Different buttons and later taps are unaffected.
- **Positions summary:** open count, total value, total unrealized
  PnL, demo cash, stale-price disclosure, "+N more" when over 8
  positions; empty state offers Trending/New-pairs scan buttons.
- **Mini App:** positions header shows total value + PnL; demo buy
  note shows the clip as % of demo cash and warns when it exceeds
  cash; taps during an in-flight action get feedback instead of
  being silently dropped.
- Selftest 472/472 with `cryptography` installed (411/413 without it
  locally — the 2 known fail-closed crypto checks); unit tests in
  `tests/` 16/16. No caps changed, no real trade exercised.

## Telegram Mini App
`miniapp.html` + `/api/app` on the same Render service (`GET /app`).
Auth is Telegram WebApp `initData` HMAC validation against the bot token;
the app shares the exact per-chat book with the bot (private chat id = user
id): portfolio + risk desk (deployed %, largest position, SL loss, win
rate), trade (CA/link/ticker) with explainable pair-risk score (liquidity,
age, liq/mcap, buy pressure, volume/liquidity), quick % -of-cash sizing,
in-app watch/unwatch + price alerts, positions with sell % + sorting,
trending/new/boosted feeds with filter/sort, watchlist, journal, demo
balance top-up, demo/live switch, bottom navigation, 30s auto-refresh.
Navigation: every bot sub-screen carries **⬅️ Back** (previous screen)
beside **🏠 Menu** (straight home) as the top row, in demo and live
mode alike (demo grids are taller, so Back is never buried at the
bottom) — Back replays only safe view
screens, never a buy/sell/confirm action, and backing out of a
confirmation/prompt cancels it. The Mini App has a visible Back button
plus Telegram's native BackButton, returning to the previous section.
Demo trades use the same paper engine; live trades use the same Jupiter
quote → dry-run simulate → ✅ Confirm (in-app) → broadcast path, capped and
gated exactly as in chat. The API returns public wallet addresses only —
never keys/seeds — and refuses key-shaped input. Outside Telegram the page
is a public trending preview only (no book, no trading). The bot sets its
chat menu button to the Mini App via `setChatMenuButton` on startup (no
BotFather step needed; BotFather `/setmenubutton` can override). Env:
`BX_MINIAPP_URL` overrides the app URL (default `PUBLIC_URL` + `/app`).

Token launch: `/launch set name|symbol|description|uri`, `/launch check`,
`/launch create [devBuySOL]` builds a pump.fun create tx via PumpPortal
local API (mint keypair generated locally, only its public key sent),
simulates, then ✅ Confirm launch signs with wallet+mint and broadcasts.
Metadata URI must be pinned IPFS/https first.

## Web demo — how to use
1. Set demo balance ($5 / $50 / $100 / $1,000 / custom).
2. Paste a contract address (CA), search a name, or tap a trending token.
3. Read the rug panel: liquidity, age, top-10 holders, mint/freeze authority,
   RugCheck score. Top-10 over 30% = red flag.
4. Set amount per trade ($1–$25 presets or custom), check the fill preview
   (price impact + fee % of trade), hit **BUY**.
5. Positions refresh every 12s. Auto-sell ladder: **50% at 2x, 20% at 5x,
   15% at 10x, 10% at 25x, stop-loss −50%**, final 5% moonbag. Manual sell 25/50/100% anytime.
   Auto-sell only runs while the page is open.
6. Journal + portfolio PnL (realized/unrealized, win rate, fees paid) persist
   in the browser (localStorage). Reset demo wipes everything.

## Settings (small-capital first)
- Priority fee simulated: Low 0.0001 SOL (default) / Med 0.001 / High 0.005,
  converted at live SOL price. UI shows exactly what % of a small trade the fee eats.
- Slippage tolerance slider 1–50% (default 15%); simulated fill impact comes
  from trade size vs pool liquidity, capped by tolerance.

## Telegram bot (multi-chain, demo + live) — see DEPLOY.md
`telegram_bot.py` — stdlib + Pillow (cards) + cryptography (wallet encryption).
**Chains: every chain DexScreener indexes** — Solana, Ethereum, Base,
BSC, Arbitrum, TON, Polygon, Avalanche, Optimism, Linea, Scroll, Blast,
zkSync, Mantle, Celo, Fantom/Sonic, Cronos, Gnosis, PulseChain, Sui,
Aptos, Tron, Near, Sei, Injective, Cosmos chains, Bitcoin/Runes, and
any chain added later (generic name/fee fallback, no code change needed).
Paste any CA (EVM `0x…`, Solana base58, TON, Sui/Aptos coin type, Tron,
Near, bech32, …), a pair address, a token link (DexScreener, pump.fun,
Birdeye, Solscan, Etherscan-family explorers, GMGN, Axiom, Photon), or a
ticker (`$BONK` / `BONK` / `/search BONK`) → chain and token auto-detect;
same address on several chains, or several ticker matches, shows a
picker with liquidity/mcap/price/age per option
(force with `/buy polygon <CA> 10`)
→ full intel card (Phanes/Rick-style): price, mcap/FDV, liquidity +
liq/mcap ratio, pair age, 5m/1h/6h/24h price change + volume + buys/sells
with buy/sell ratio, holders/top-10 concentration, mint/freeze authority,
LP lock/burn, dev/owner holdings, taxes, honeypot/proxy/mintable risk
flags, socials/website, DexScreener/pump.fun/explorer link buttons
(GoPlus EVM+Solana, RugCheck Solana) + Buy $1/$5/$10/$25, Refresh and
Watch buttons.
Scanner: `/scan new|trending|boosted [chain] [minLiq] [maxMcap]` lists
fresh pairs (latest DexScreener profiles), trending (top boosted) or latest
boosted with liquidity/mcap/age/txn/rug summary + per-token intel and
quick-buy buttons; `/scan auto on [chain] [minLiq]` pushes fresh-pair
intel alerts (~every 5m); `/scan <CA|link|ticker>` = intel card.
Fees simulated per chain: Solana 0.0001 SOL, Ethereum ~$1.50 gas,
Tron ~$0.50, most L2s/alt-L1s $0.02–$0.10 — card warns when fee eats
>5% of the clip (mainnet vs small capital).
Trojan-style inline buttons, positions with Sell 25/50/100% buttons,
preset amount buttons; Adjust balance presets (+$5/+$25/+$50/+$100/+$500/+$1,000) and ✏️ custom amount ADD to current cash (`/addbalance 37.50`), while `/setbalance 100` separately sets an exact balance.
Commands: `/start /chains /balance /addbalance /setbalance /setamount /buy <CA> [usd]
/positions /pnl /sell <CA> [pct] /journal /reset`. Auto-sell alerts (50% @ 2x,
20% @ 5x, 15% @ 10x, 10% @ 25x, 5% moonbag, SL −50%) pushed to chat,
checked every 15s, all chains.
Selftest: `python3 telegram_bot.py --selftest` (377/379 locally without `cryptography` — the 2 failures are the known fail-closed crypto checks that pass on Render; all 10 Back-navigation checks pass, 2026-12-25).
Go-live: BotFather `/newbot` → token via Secure Vault only,
never chat → assistant writes `.env` (600) → `bash systemd/install.sh`
(systemd service, run.sh fallback). Dry run: `--selftest`.

## Verified 2026-12-21
- Vercel production deploy READY, https://bx-demo-trader.vercel.app → 200.
- DexScreener + RugCheck APIs reachable, CORS open for browser calls.
- Trade maths unit-tested: $10 buy @ $0.001, fee 0.15% of trade,
  TP1 sell 50% at 2x banks +$4.98, journal/equity correct.
- Headless Chromium screenshots blocked in sandbox (WebGL domain policy);
  visual check pending on mobile.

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
- On-demand open PnL cards (Rick/Phanes-style, 2026-12-21): `/pnl` sends a
  card per open position (max 8) + a portfolio total card at live prices,
  unrealized, STILL OPEN label, auto tier template — nothing is closed.
  `/pnl total` = total only; `/pnl <CA|SYM>` = one position. Also via
  📸 PnL Card menu button and per-position 📸 PnL buttons.
- PnL-card display (2026-12-21): SINGLE choice — 💵 Amount ($+5.77) OR
  📈 % Percent (+150.0%) OR ✖️ X Multiple (2.50x); only the chosen one
  shows on card + caption + reply (total/profile $ rows only in Amount).
  Select buttons under every `/pnl` reply (✅ = showing), or
  `/pnl amount`, `/pnl pct`, `/pnl x`, `/pnl settings`. Persisted per
  user; tapping a choice regenerates the same card(s), 📸 Regenerate
  re-sends at live prices. Sell/TP/SL cards follow the same choice.
  Bot name: BX Trader.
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

## Risk Desk update 2026-12-25
Paper-only portfolio analytics over the demo book (read-only, nothing trades):
- `/risk` — Risk Desk: equity/cash/deployed split, concentration verdict,
  largest position + top-chain exposure, per-position multiple, % of equity,
  distance to next TP rung and to SL, overweight/near-SL/near-TP flags,
  banked partial PnL, further loss if every position fell to SL, and gross
  bank if every next rung fills. Menu button + refresh/review/size buttons.
  Back-compat: `/risk <preset>` still applies a preset.
- `/review` — closed-trade analytics: win rate, expectancy per trade,
  profit factor, payoff ratio, avg win/loss, best/worst close, exit mix
  (TP/SL/manual…), TP-rung banked total, sells per close, per-chain
  realized PnL, fee drag, and one deterministic coaching line.
- `/size [risk%]` — clip sizing from risk: the clip whose stop-loss loss
  equals that % of equity (default 2%, range 0.1–25), capped by cash, with
  a 1/2/5% clip table, TP1 bank estimate, and a set-amount button.
- `/positions` now shows next TP rung + % away and SL distance per position.
Selftest: `python3 telegram_bot.py --selftest` (190/190, 2026-12-25).

## Demo/live mode switch 2026-12-25
- `/mode` shows the current mode; **demo (paper) is the safe default** and
  the mode persists per user. Trade/status replies are labelled
  `🟢 DEMO (paper)` or `🔴 LIVE`.
- `/mode live` only starts confirmation — the switch happens only after
  typing exactly `CONFIRM LIVE`; any other reply cancels. The live button
  likewise cannot switch by itself. `/mode demo` switches back instantly.
- **No keys in chat, ever:** the bot never asks for, accepts, logs, or
  stores private keys/seed phrases; a private-key-shaped paste is refused
  without being echoed or stored. Live credentials belong only in secure
  external setup / server environment (`BX_LIVE_EXECUTION`,
  `BX_LIVE_SIGNER_URL`).
- **Live readiness: not live-ready.** No signer is configured and no live
  execution adapter is enabled in this build, so in live mode buys, sells,
  limit/DCA orders and rebalance refuse safely with a clear message — no
  fake fills — and the auto-sell ladder/orders pause (watchlist/scan
  alerts continue). Demo trading is unchanged.
Selftest: `python3 telegram_bot.py --selftest` (207/207, 2026-12-25).

## Trojan-style hub menu 2026-12-25
`/hub` (menu button 🧭 Hub) — positions, portfolio, limit, DCA, copy,
watchlist, rewards, trending, wallets, perps, terminal, withdraw, bridge,
settings, each labelled with the current demo/live mode.
- Working demo: positions (+sell/PnL buttons), portfolio (equity/open/
  unrealized/orders), limit + DCA order flows, copy (demo settings mirror;
  positions not auto-mirrored), watchlist alerts, rewards (quests XP +
  badges + referral count — no cash rewards/payouts promised), trending
  scanner, terminal dashboard, settings (preset/ladder/amount/PnL display/
  trailing/breakeven/anti-rug/wick).
- Gated live-only: wallets (demo cash only, no real wallet connected),
  perps (no backend, demo spot only), withdraw (demo cash is paper),
  bridge (no backend; multi-chain = demo prices/intel), live copy trading.
  Each refuses clearly with no fake fills/balances; live needs secure
  external setup, never keys/seed phrases in chat.
Selftest: `python3 telegram_bot.py --selftest` (224/224, 2026-12-25).

## Unified BX menu + demo perps 2026-12-25
One menu (`/hub`, 🧭 Hub button) combining Trojan + Maestro features,
deduplicated into sections — no separate bots/menus:
- ⚡ Trade: terminal, limit, DCA, copy trade (demo settings), sniper
  (rules/scan, auto-buy NOT armed), perps (demo, below).
- 💼 Portfolio: portfolio, positions, wallets 🔒, multi-wallet (demo
  accounts; live gated), withdraw 🔒, bridge 🔒.
- 🔎 Discover: trending, new pairs, watchlist, rewards (XP/badges only).
- 🧰 Tools: anti-rug/security, wallet tracker (public addresses, demo
  list), Risk Desk, trade review.
- ⚙️ Settings: settings, presets, gas/slippage/MEV (simulated fees,
  slippage tolerance, MEV sim), plus demo/live mode switch.
🔒 = gated live-only: refuses clearly, no fake fills/balances, never
keys/seed phrases in chat.

Demo perps (`/perps`, Trade section): paper long/short on any CA,
margin + leverage 1–20x (per-user cap in settings, warnings at 5x/10x+),
entry/mark = DexScreener spot price (proxy, stated in-bot; funding
unavailable — no real source wired, not invented), TP/SL attached at
open (defaults configurable), liquidation estimate (1/lev less 0.5%
maintenance margin), margin/PnL maths, 0.05% simulated fee, positions in
portfolio/balance/equity, close/reduce partial, TP/SL/liquidation
auto-close checked every 15s in demo. Sub-menu buttons: Long, Short
(guided input), Positions, Orders (attached TP/SL), Wallets 🔒,
Watchlist, Terminal (mark + funding-unavailable + controls), Bridge 🔒,
Settings (leverage cap, isolated/cross demo margin, slippage, TP/SL
defaults). Live perps gated behind live-mode confirmation + secure
external credential setup; currently not configured, trades refuse.
Selftest: `python3 telegram_bot.py --selftest` (262/262, 2026-12-25).

## Rebrand 2026-12-25
BX Trader is framed as a multi-chain trading bot with Demo mode
(default, paper) and Live mode (explicit confirmation, secure setup) —
not a demo-only product. Paper trades stay clearly labelled
`🟢 DEMO (paper)`; live warnings and honest readiness ("live execution
not configured yet") stay in help/mode/profile copy. The Telegram
username `@bxdemotrader_bot` cannot be changed in code — renaming needs
BotFather by the account holder (suggested alternatives if desired:
`@bx_trader_bot`, `@bxtrading_bot` — `@bxtrader_bot` was taken
when checked 2026-12-25; subject to BotFather availability).
Selftest: `python3 telegram_bot.py --selftest` (275/275, 2026-12-25).

## Encrypted wallet + live signer 2026-12-25
Per-user wallet (explicit action, live mode only; demo never requires
one): 32-byte seed → Ed25519 Solana-style address, stored only as
AES-256-GCM ciphertext (HKDF-SHA256 from `BX_WALLET_MASTER_KEY` server
env + per-user salt, random nonce). Plaintext seed is never stored,
logged, or sent in chat; generation needs typed `GENERATE WALLET`.
Seed export is multi-step gated and **refused in Telegram chat** — the
secure route (one-time authenticated HTTPS export page with re-auth,
expiry, audit log) is designed but not built; export stays blocked
until it exists and is audited.
Live spot execution (Solana): functional when configured —
`BX_LIVE_EXECUTION=1` + `BX_WALLET_MASTER_KEY` + generated wallet
funded with SOL (optional `BX_SOLANA_RPC_URL`, `BX_JUPITER_API_URL`).
Flow: Jupiter quote → RPC `simulateTransaction` dry-run → typed
`CONFIRM TRADE` → re-quote/re-simulate → sign server-side in memory →
broadcast → confirmation status. Slippage cap from settings, priority
fee auto. Any failure aborts with no fake fill. Live perps/limit/DCA/
copy/bridge/withdraw remain gated. Before real funds: set env in the
host dashboard (never chat/repo), fund a fresh wallet with a small
amount, test a tiny trade, arrange master-key backup/KMS and an
independent audit; losing the master key loses the wallet.

## Live perps (Hyperliquid) + ephemeral phrase export 2026-12-25
Live perps venue: Hyperliquid L1 phantom-agent EIP-712 signing
(keccak/msgpack/secp256k1 implemented in-bot; signature verified
byte-identical to the official Python SDK for a fixture action).
Safely gated: live mode + `BX_PERPS_LIVE=1` + master key + generated
wallet; network defaults to **testnet** (`BX_HL_NETWORK`), mainnet
additionally requires `BX_HL_MAINNET_CONFIRM=I_UNDERSTAND_MAINNET`.
Caps `BX_HL_MAX_NOTIONAL_USD` (default 100, hard 1000) and
`BX_HL_MAX_LEV` (default 5, hard 20), isolated margin, IOC limit with
1% slippage cap, optional TP/SL trigger orders, prepare → typed
`CONFIRM PERP` → price-drift/account re-check → updateLeverage →
order; venue statuses reported verbatim, no fake fills.
`/perps long BTC 10 3x [tp%] [sl%]`, `/perps close BTC [pct]`.
New wallets are 24-word BIP39 recovery-phrase wallets: Solana
m/44'/501'/0'/0' (Phantom/Solflare default) and Hyperliquid/EVM
m/44'/60'/0'/0/0 both derive from the phrase, so importing the
phrase into Phantom/Solflare links the same wallet. The phrase is
stored only as AES-256-GCM ciphertext. Legacy pre-phrase wallets
keep their HMAC-derived HL key and export the base58 private key
(no phrase exists for them; create a new wallet + transfer to get
one). Deposit USDC to the HL address shown in Wallets.
Phrase export: the 24 words (tap-to-copy + numbered list, no hex
seed) only after warnings + ✅ buttons, private chat only,
rate-limited, and the message
auto-deletes after `BX_SEED_EXPORT_TTL` seconds (default 60), on
⬅️ Back, or on the next message/tap. Deletion cannot undo copies.
Selftest: `python3 telegram_bot.py --selftest` (322/322, 2026-12-25).

## All gated features configured 2026-12-25
Every gated feature is wired behind server env switches + caps +
typed confirmations (live mode + generated active wallet required):
- **Withdraw** `BX_WITHDRAW_LIVE=1`, cap `BX_WITHDRAW_MAX_USD` (100):
  `/withdraw <solanaAddress> <amountSOL>` → balance/cap check →
  typed `CONFIRM WITHDRAW` → signed SystemProgram transfer,
  simulate → broadcast → confirm.
- **Bridge** `BX_BRIDGE_LIVE=1`, cap `BX_BRIDGE_MAX_USD` (100):
  deBridge DLN Solana→EVM (ethereum/arbitrum/base/bsc/polygon/
  avalanche), `/bridge sol|usdc <amount> <chain> <evmRecipient>
  [native|usdc]` → quote → typed `CONFIRM BRIDGE` → fresh quote,
  simulate, sign, broadcast; `/bridge status <orderId>`.
- **Multi-wallet** `BX_MAX_WALLETS` (5): `/wallet new <name>`
  (typed `GENERATE WALLET`), `/wallet switch <name>`, `/wallet list`;
  all live features use the active encrypted wallet. Existing single
  wallet migrates to `main`.
- **Live perps** `BX_PERPS_LIVE=1` Hyperliquid (testnet default;
  mainnet needs extra env confirm), caps as above.
- **Live limit/DCA** `BX_LIMIT_LIVE=1`/`BX_DCA_LIVE=1`, cap
  `BX_ORDER_MAX_USD` (100/execution): same `/limit`/`/dca` commands
  in live mode → typed `CONFIRM ORDER` authorizes trigger/schedule
  execution (Jupiter quote+simulate+slippage cap each time, 7-day
  expiry, `/orders`, `/cancel L<id>`, disable after 3 failures).
- **Live copy** `BX_COPY_LIVE=1`, cap `BX_COPY_MAX_USD` (50/day):
  `/copy live <solanaWallet> <usdPerBuy> [maxPerDay]` → typed
  `CONFIRM COPY`; mirrors target wallet token buys (fixed $) and
  sells (% of their position) detected via RPC token-balance deltas,
  baseline signature set at arm (no historical mirroring),
  `/copy off` kill switch.
- `/gated` shows live configuration status + caps.
Selftest: `python3 telegram_bot.py --selftest` (346/346, 2026-12-25,
mocked RPC/Jupiter/deBridge/Hyperliquid; no real funds moved).

## Button confirmations 2026-12-25
All typed confirmations removed. Every gated action now confirms via
inline buttons: ✅ Confirm LIVE, ✅ Generate wallet, ✅ I understand /
✅ Show phrase (export), ✅ Confirm trade, ✅ Confirm perp,
✅ Confirm withdraw, ✅ Confirm bridge, ✅ Confirm order,
✅ Confirm copy — each with ✖️ Cancel. Typing the old phrases no
longer confirms (bot re-shows the buttons); stale/used confirm
buttons refuse safely. Selftest 348/348.

## Tap-to-copy code formatting + copy buttons 2026-12-25
CAs, pair addresses, wallet/HL addresses, signatures, bridge
recipient/order, copy targets, and the exported recovery phrase
render in Telegram `<code>` formatting (tap to copy; HTML-escaped,
plain-text fallback if Telegram rejects formatting). Inline
`copy_text` buttons added: 📋 Copy CA on token cards, copy
Solana/HL address in Wallets + on wallet generation, and copy
recovery phrase / addresses on the ephemeral phrase
export (buttons die with the auto-deleted message).
Selftest 349/349.

## Improvement pack 2026-12-25 + perps mainnet

- **Perps MAINNET** (Hyperliquid): blueprint sets
  `BX_HL_NETWORK=mainnet` + `BX_HL_MAINNET_CONFIRM=I_UNDERSTAND_MAINNET`.
  Caps $100 notional / 5x isolated, button confirm per order.
  Deposit mainnet USDC to the HL address in Wallets first.
- Fees/referrals: `/fees` ledger + tiers; collection via Jupiter
  platform fee stays off until `BX_PLATFORM_FEE_BPS` +
  `BX_FEE_WALLET` (bot derives its wSOL ATA; wrap a little SOL once to initialize it) or explicit `BX_FEE_ACCOUNT` are set server-side.
- Import wallet: `/import [name]` → one-time secure HTTPS page
  (never paste keys in chat). `/wallet import` too.
- `/history` PnL windows · `/tax [year]` CSV · `/bundler <CA>` ·
  `/alertprice <CA> <price>` + `/alerts` · whale tracker alerts on
  new Solana txs (`/whale add/remove`) · live anti-rug exit
  (`BX_ANTIRUG_LIVE`) · live sniper `/sniper live <usd> <maxDay>`
  (gated, capped, button-armed) · `/priority low|auto|high` ·
  `/mevprotect` · `/rpc` latencies + RPC failover
  (`BX_SOLANA_RPC_URLS`) · `/language en|es|fr|pt|ha|yo|ig` ·
  `/cardtheme dark|light|neon|gold` · `/support` `/terms` ·
  `/health` uptime · `/launch` draft + metadata export (execution
  gated) · `/backup` JSON + send file back to restore ·
  rate limits (`BX_RATE_PER_MIN`).
- Audit notes: `AUDIT-2026-12-25.md`. Selftest 366/366 with
  cryptography installed.

## Live exit engine 2026-12-25
Demo positions always ran the auto-sell ladder; live Solana positions
previously had no TP/SL exit (anti-rug full-exit only). `/exits` closes
that gap:
- `/exits` — demo: paper ladder state per position. Live: armed plans
  (entry, current multiple, rung ✓/○, % banked, paused/disabled state),
  tracked live buys without a ladder, gate + cap + auto-arm status.
  Hub → ⚡ Trade → 🪜 Exit ladder too.
- `/exits arm <CA> [entryPriceUsd] [trail <pct>]` — arm the standard
  ladder on a live position: **50% @2x · 20% @5x · 15% @10x · 10% @25x
  of the original on-chain balance captured at arm time, 5% moonbag
  rides unmanaged, SL −50% sells the remainder**, optional trailing
  stop (5–90% from peak after +20% run-up, sells remainder incl.
  moonbag). Entry defaults to the tracked buy price, else current
  price. Gates: live mode + `BX_EXIT_LIVE=1` + live execution +
  generated wallet + ✅ Arm button (typing never arms). Position value
  at arm must be ≤ `BX_EXIT_MAX_USD` (default $100, hard $1000).
- `/exits auto on|off` — ✅-button-armed auto-ladder on every new live
  buy at/under the cap (entry = buy price; over-cap buys skipped and
  reported in the fill message).
- `/exits off [CA]` — 🛑 kill switch, instant, no confirm needed to
  stop; also turns auto-arm off. Disarm button in `/exits` too.
- Safety: checked every 15s in the background loop; each rung sells an
  exact raw amount via Jupiter quote + simulate + slippage cap; a rung
  is marked done only after a broadcast/confirmed sell (idempotent —
  no double-sell of a rung), sold accounting caps total at the armed
  amount, failures report honestly with 120s backoff and disable the
  plan after 3, plans bind to the arming wallet (switching wallets
  pauses them), and automated sells never run while a user trade
  confirmation is pending. Exit plans are not in `/backup` (automation
  never restores silently). Health/`/gated` now include `exits:1`.
Selftest: `python3 telegram_bot.py --selftest` (390/390, 2026-12-25,
mocked RPC/Jupiter; no real funds moved).

## Command reference (improvement pack)
`/fees` `/referral` · `/history [n]` `/tax [year]` `/export` ·
`/bundler <CA>` `/rug <CA>` `/chart <CA>` · `/import [name]` ·
`/wallet new|switch|list|export|import` · `/alertprice <CA> <price>`
`/alerts [clear]` `/watch <CA>` · `/whale add|remove <addr>` ·
`/sniper scan|live <usd> <maxDay>|off` · `/perps long|short|close` ·
`/exits [arm <CA> [entry] [trail <pct>]|auto on|off|off [CA]]` ·
`/priority low|auto|high` `/mevprotect on|off` `/slippage <1-50>` ·
`/rpc` `/health` · `/language en|es|fr|pt|ha|yo|ig` ·
`/cardtheme dark|light|neon|gold` · `/support` `/terms` `/privacy` ·
`/launch set|export|create` · `/backup` (send the file back to
restore) · `/mode demo|live` · `/hub` full menu.

## Server env (Render blueprint, render.yaml)
Live gates: `BX_LIVE_EXECUTION`, `BX_WALLET_MASTER_KEY` (generated,
back it up offline), `BX_PERPS_LIVE`, `BX_HL_NETWORK=mainnet`,
`BX_HL_MAINNET_CONFIRM`, caps `BX_HL_MAX_NOTIONAL_USD=100`,
`BX_HL_MAX_LEV=5`, `BX_WITHDRAW_LIVE`, `BX_BRIDGE_LIVE`,
`BX_LIMIT_LIVE`, `BX_DCA_LIVE`, `BX_COPY_LIVE`, `BX_SNIPER_LIVE`,
`BX_ANTIRUG_LIVE`, `BX_EXIT_LIVE` + `BX_EXIT_MAX_USD=100`, `BX_RATE_PER_MIN=40`, `BX_BOT_USERNAME`.
Optional: `BX_SOLANA_RPC_URLS` (paid RPC, comma-separated),
`BX_PLATFORM_FEE_BPS` + `BX_FEE_WALLET` (bot derives its wSOL ATA; wrap a little SOL once to initialize it) or explicit `BX_FEE_ACCOUNT` (fee collection, off by
default), `BX_SUPPORT_CONTACT`, `BX_KEEPALIVE_URL`,
`BX_LAUNCH_LIVE=1` + `BX_LAUNCH_MAX_SOL=0.5` (pump.fun launch execution, simulate + button confirm).

## Completion pass 2026-12-25
- Fees: malformed fee account disables collection instead of
  breaking quotes; health reports `fees:0|1`; referral share uses the
  referrer's real tier. Collection turns on only when the operator
  sets `BX_FEE_WALLET` in Render env (bot derives its wSOL ATA; wrap a little SOL once to initialize it) or explicit `BX_FEE_ACCOUNT`.
- `/launch check` preflight lists every launch blocker; execution
  still refuses without a verified venue route (no fake launches).
- `/rename` gives the full BotFather rename sequence; username
  changes happen in BotFather, then set `BX_BOT_USERNAME` + redeploy.

## Operator steps pass 2026-12-25
- Fee rate preset in blueprint: `BX_PLATFORM_FEE_BPS=50` (0.5%).
  Collection still off (`fees:0`) until `BX_FEE_WALLET` (bot derives its wSOL ATA; wrap a little SOL once to initialize it) or explicit `BX_FEE_ACCOUNT` (a real
  Jupiter fee token account) is set in the Render dashboard —
  creating one needs a funded wallet, so it was not invented.
- Rename: display name/description verified via Bot API as
  "BX Trader — Multi-Chain Trading"; the username stays
  `@bxdemotrader_bot`.
- Master-key backup: copy `BX_WALLET_MASTER_KEY` from the Render
  dashboard into offline storage; losing it makes generated wallets
  unrecoverable. The key is never shown in chat.
  Selftest 396/396 with cryptography installed.

## Reliability/perf pack 2026-12-25 (X-post audit)
- Fast: gzip compression + ETag/304 revalidation for the Mini App,
  10s DexScreener pair cache, Discover feed batch fetch (one call
  instead of per-token), payload caps with totals (positions/watchlist).
- Looks: skeleton loaders, debounced feed filter, lazy token images
  with fixed dimensions (no layout shift), transitions with
  reduced-motion respect, double-tap-safe Mini App requests.
- Secure: HSTS + Permissions-Policy + CSP frame-ancestors on every
  reply (existing: initData HMAC, webhook secret, rate limiting,
  server-side keys only).
- Scalable/reliable: Telegram update dedup (webhook retries never
  re-execute), Mini App idempotency keys on mutating actions,
  per-host circuit breaker on external APIs (Telegram exempt),
  structured JSON logs, p95 latency + breaker/dedup counters on the
  health endpoint. Full 32-item map: `AUDIT-2026-12-25-XPOSTS.md`.
- Monetization lane (build/automation): platform fee preset 0.5%
  (`BX_PLATFORM_FEE_BPS=50`) + referral tiers already wired;
  collection stays off until `BX_FEE_WALLET` is set server-side.

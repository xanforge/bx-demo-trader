# BX Trader — completion audit 2026-12-25

Scope: close every remaining item that can be closed in code safely.
Owner-only / real-funds items are listed explicitly, not faked.

## Done in this pass
- **Fees**: malformed `BX_FEE_ACCOUNT` now disables collection instead
  of breaking live Jupiter quotes (address-shape validation);
  `fees_configured()` is the single gate for quote fee, swap
  feeAccount and the ledger; health endpoint reports `fees:0|1`;
  `/fees` gives exact operator setup. Referral share now uses the
  referrer's actual tier (25/30/40%) when state is available instead
  of always 25%.
- **Launch**: `/launch check` preflight — validates name, symbol
  (1–10 alphanumeric), description, https image URL, live mode,
  generated wallet and the `BX_LAUNCH_LIVE` gate, listing every
  blocker. Draft + metadata export unchanged. Execution still
  refuses without a verified venue route — no fake launches.
- **Rename**: `/rename` now gives the full BotFather sequence
  (`/setusername`, pick bot, new name ending in `bot`, then set
  `BX_BOT_USERNAME` in Render + redeploy; avatar via `/setuserpic`).
- **Audit**: selftest **396/396** with cryptography+pillow installed
  (337/339 without — the 2 are the known fail-closed crypto checks);
  `tests/` unittest 6/6; py_compile clean; secret-pattern scan of
  code/README/blueprint clean; no TODO/FIXME in telegram_bot.py.

## Verified live before this pass
- Health: `live_configured=1 gated=withdraw:1,bridge:1,perps:1,
  limit:1,dca:1,copy:1,exits:1 perps=mainnet:1`.
- Live: Solana spot (Jupiter), Hyperliquid perps mainnet ($100/5x
  caps), generated/imported encrypted wallets, ephemeral seed
  export, withdraw, bridge, multi-wallet, limit/DCA/copy/sniper/
  anti-rug, exit ladder, button confirmations, tap-to-copy.

## Owner-only / real-funds — cannot be done from code
1. **Fee collection ON**: rate preset `BX_PLATFORM_FEE_BPS=50` in
   blueprint (2026-12-25). Still set `BX_FEE_ACCOUNT` (your Jupiter
   fee token account) in Render env, redeploy, confirm health
   `fees:1`. Until then collection is off — deliberately, so no
   trade is charged to a wrong account.
2. **Username rename**: BotFather `/setusername` by the bot owner,
   then `BX_BOT_USERNAME` in Render. `bxtrader_bot` is taken;
   `bx_trader_bot` / `bxtrading_bot` looked free 2026-12-25
   (availability is BotFather's call). Display name/description
   already verified as BX Trader via Bot API.
3. **Master-key backup**: bot now sends the admin chat the key
   fingerprint once per fingerprint on startup. Copy
   `BX_WALLET_MASTER_KEY` from the Render dashboard into offline
   secure storage and compare fingerprints. Losing it makes
   generated wallets unrecoverable.
4. **Real tiny tests**: first live spot buy, perp, withdraw, bridge,
   copy, sniper and exit-ladder arm should be tiny amounts from the
   owner's seat; none were exercised with real funds in verification.
5. **Launch execution**: needs a verified launchpad route + funded
   wallet + `BX_LAUNCH_LIVE=1`; preflight (`/launch check`) is ready.
6. **Independent audit**: this is an internal audit. Before holding
   other users' meaningful funds, get an external security review.
7. **Render free sleep**: background loops pause while asleep;
   `BX_KEEPALIVE_URL` self-ping mitigates, paid host removes it.

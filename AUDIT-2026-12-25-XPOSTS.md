# BX Trader — X-post improvement audit (2026-12-25)

Two posts applied to BX Trader only:
1. Manixh02 "32 vibe-coding prompts" (fast / looks / secure / scalable / reliable).
2. beebrain AI "$500–$5k" guide: pick one monetizable lane, master the
   tools, produce consistently, sell the service/product. BX Trader is
   the Build/Automation lane product; monetization = platform fee +
   referrals (below).

## Already present before this pass
- Fast: feed cache (60s), ticker/search caching, async webhook replies
  (background thread), ThreadingHTTPServer, bounded payloads.
- Looks: responsive Mini App, empty states (positions/watchlist/
  journal/alerts/wallet), optimistic-feeling instant nav + toasts,
  fixed-size token images, Back+Menu top row (demo + live).
- Secure: API keys/tokens server-side only, admin RBAC (`is_admin` on
  Telegram user id), per-chat rate limiting (`BX_RATE_PER_MIN`),
  webhook secret (HMAC compare), Mini App initData HMAC validation,
  CSP + nosniff + no-referrer, input validation (CA regexes, money
  parsing, size caps), encrypted wallets, single-use confirm buttons
  (pending state consumed before execution), no key material in chat.
- Scalable: stateless-ish service (state in Upstash Redis when
  configured), background loops as threads (auto-sell, keepalive),
  per-user state isolation.
- Reliable: `/backup` export + restore, structured health endpoint,
  retry-with-backoff on transient external failures, API timeouts
  everywhere, 389-check selftest + regression tests, Render
  healthcheck + rollback via GitHub history.

## Implemented in this pass
- Fast: gzip compression for Mini App/JSON/text (>1KB), ETag +
  If-None-Match 304 revalidation for `/app`, 10s DexScreener pair
  cache (5s negative), Discover feed batch fetch (one tokens call
  instead of per-token N+1, per-token fallback kept), payload caps
  with additive totals (positions/watchlist 50).
- Looks: skeleton loaders (token + feed), debounced feed filter
  (150ms), lazy/async token images with width/height (no layout
  shift), card fade-in + button transitions, `prefers-reduced-motion`
  respected, reserved min-height for token/feed areas.
- Secure: HSTS, Permissions-Policy, CSP `frame-ancestors` (Telegram
  only) + `base-uri`/`form-action` on `/app`.
- Scalable: Telegram `update_id` dedup (bounded 2000) so webhook
  retries never re-execute a trade; Mini App idempotency keys on all
  mutating actions (server replay cache 10min, double-tap in-flight
  dedup client-side); per-host circuit breaker on external APIs
  (5 transient failures → 30s fail-fast; api.telegram.org exempt so
  sends always attempt).
- Reliable: structured JSON log lines (safe fields only — no tokens,
  keys, chat text, user ids), latency ring buffers + p95
  (external/app/update) and breaker/dedup counters on health.

## N/A (not faked)
- Argon2id passwords / secure cookies: no passwords or cookie
  sessions exist — auth is Telegram initData HMAC + webhook secret.
- SQL injection prevention: no SQL database (JSON state / Redis REST).
- Brotli: stdlib-only service; gzip ships instead (Render edge may
  add its own). No new dependency for one header.
- Horizontal scaling / load balancing / job queues: single free
  Render instance by design; threads + Redis state are the current
  ceiling. Revisit if user count forces a paid tier.
- Distributed tracing: single process; structured logs + p95 cover
  the same need at this scale.
- Image optimization pipeline: token images are remote DexScreener
  URLs; lazy-load + fixed dims is the applicable part.

## Monetization lane (post 2)
Build/Automation lane, one product, consistent shipping. Revenue
rails already wired: platform fee preset 0.5%
(`BX_PLATFORM_FEE_BPS=50`), referral tiers. Collection remains OFF
(`fees:0` on health) until the operator sets `BX_FEE_WALLET` in the
Render dashboard and initializes its wSOL ATA — that needs a funded
operator wallet, so it was not invented here. Next money step is
that one env var, then audience/consistent posting behind it.

## Verification
- Selftest: 395/397 locally (2 pre-existing fails = `cryptography`
  not installed in this shell; Render installs requirements.txt).
  8 new checks cover dedup, breaker open/reset, p95, idempotency
  replay, pair cache, batch empty-input, skeleton/debounce/lazy.
- Regression tests (`tests/test_audit_2026_12_22.py`): 6/6 OK.
- Live: health + `/app` headers verified after deploy (gzip, ETag,
  304, security headers, p95 fields).

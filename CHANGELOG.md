# Changelog

## 0.3.1 (2026-12-06)

- Dependency updates:
  - Bump the actions group with 5 updates (#9)
  - Bump the python group across 1 directory with 3 updates (#10)

## 0.3.0 (2026-12-04)

- Kalshi funding nowcast for gold (KXGOLDPERP): the plain (uniform) mean of the per-second premium with
  Kalshi's scheduled pauses left out (17:00-17:02 ET Mon-Fri, 03:00-05:00 ET Sat); `method` =
  `kalshi_uniform_twap_paused_v1`. Natural gas (KXHHGASFUTURE) uses the same rule over NYMEX open seconds.
  Crypto keeps the linear time weights (`kalshi_linear_twap_v1`). Premium fetches run concurrently.
- `raw_kalshi_premium_index` accepts windows up to 7 days (+1 h slack), fetched as concurrent hourly calls.
- HTTP: a 429 is retried up to 7 times with jittered backoff (~24 s; honours Retry-After when sent), and
  Kalshi requests are throttled to 12/s per process. 5xx keep 4 attempts.
- Bitnomial order book from the public WebSocket snapshot (`bitnomial_book.py`, fixed subscribe only,
  no credentials; new `aiohttp` dependency).
- Column / LATERAL arguments: `order_book`, `depth_metrics` and `kalshi_funding_nowcast` are now
  row transforms (`RowScan`), so their positional arguments may be columns of another table
  (`FROM legs l, LATERAL depth_metrics(l.venue, l.symbol)`). Literal calls are unchanged. Rows are
  fetched concurrently (up to 8) and carry parent-row provenance for 1 -> N fan-out.
- New `funding_history(venue, symbol, start_date, end_date)`: settled funding per named contract,
  same columns as `funding()`, usable with column arguments.
- Bitnomial order book: retry the "book changed before market status" snapshot race up to 3 times.
- Correct OG funding timing: hourly history stamps repeat the most recently settled
  rate, so map samples at T+1h through T+8h back to payment time T. The previous mapping
  delayed settlements by eight hours. Use a fresh current-window estimate for the next
  payment and label it provisional; the earlier "fixed one window ahead" interpretation
  was incorrect. Add boundary, freshness, deduplication and contradictory-sample tests.

## 0.2.0 (2026-11-25)

- Speaks VGI protocol 3.4: require vgi-python `>=0.55.2,<0.56`; uv.lock re-locked. This release
  needs Haybarn 2.0.1 (or stock DuckDB 2.0 with `INSTALL vgi FROM query_farm`): Haybarn 2.0.0
  loads a 3.3 `vgi` extension that cannot attach it.
- SQL tests run on haybarn-unittest 2.0.1rc3 (CI and Makefile).
- New `serve` extra (`vgi-python[http,oauth]`); the Docker image installs it, so the image runs in
  Orchard hosted mode (`VGI_ORCHARD_HOSTED=1` with VGI_JWT_ISSUER, VGI_JWT_AUDIENCE,
  VGI_JWT_JWKS_URI and VGI_SIGNING_KEY). The Docker HEALTHCHECK uses `HEAD /health`, which
  stays anonymous in hosted mode.

## 0.1.8 (2026-11-16)

- Bump vgi-python to 0.52.2.
- Requires Python 3.14 (CI, Docker image and tooling moved to 3.14).

## 0.1.7 (2026-11-14)

- Docs link to upstream: the catalog documentation now links the Kalshi, Coinbase Advanced
  Trade, Bitnomial and OG.com APIs, the Hyperliquid docs and CCXT (vgi-lint VGI183).
- The `main` schema comment is now one plain line; the Markdown overview stays in its
  `vgi.doc_md` tag instead of being repeated as the comment (VGI102).

## 0.1.6 (2026-11-14)

- The catalog comment is now one plain-text sentence saying what the worker covers (rule
  VGI001). The longer Markdown description stays in the catalog's `vgi.doc_md` and
  `vgi.doc_llm` tags.

## 0.1.5 (2026-11-13)

- Hyperliquid now includes its HIP-3 builder-deployed dexes (`xyz`, `para`, `io`, `mkts`;
  171 active markets: US stocks, ETFs, gold, silver, oil, FX, rate and index perps).
  `symbol` keeps the dex prefix (`xyz:NVDA`); `underlying` drops it (`NVDA`), so tickers
  shared with Kalshi pair up in `funding_spread` and `premium`. No further mapping
  (`GOLD` is not `XAU`). New nullable `dex` column on `instruments()`. Builder markets
  report `asset_class = 'unknown'` and no funding cap or maintenance margin.
- Underlyings containing `:` are rejected on every ccxt venue.
- HIP-3 dexes loaded: `xyz`, `para`, `io` (170 of 171 active markets), set with
  `PERPS_HYPERLIQUID_DEXES`. Hyperliquid's market list is cached for 10 minutes and ccxt
  calls retry HTTP 429 twice (0.5 s, 1 s). Funding-rate and ticker calls are grouped per dex
  (ccxt refuses funding rates across HIP-3 dexes in one call).

## 0.1.4 (2026-11-13)

- Fix: `marks(venue := 'og')` reported `next_funding_time` one window late (the rate
  shown settles at the next 00/08/16 UTC, not 8 hours after it). Regression test added.

## 0.1.3 (2026-11-13)

- New venue `og`: OG.com crypto perpetuals (North American Derivatives Exchange, Inc.,
  a Crypto.com affiliate; CFTC DCM + DCO; live since 2026-10-27), through Crypto.com's
  public FCM market-data API (`api.crypto.com/fcm/v1/public`, no key). Instruments,
  funding history (8-hour settlements at 00/08/16 UTC, about 14 days kept), the next
  rate (fixed one window ahead), marks with mark and index, open interest, order book,
  trades and 1m/1h/1d candles. Every cross-venue function picks it up.
- docs/VENUES.md: OG.com section, capability matrix, normalization and terms rows.

## 0.1.2 (2026-11-13)

- New: `kalshi_funding_nowcast(symbol, funding_time, assume_premium, recent_minutes)`.
  Kalshi's funding is the linear time-weighted mean of the per-second premium
  (second i of the window weighs i), zeroed inside the deadband and capped. This was
  reverse-engineered and verified against ten consecutive BTC settlements (to 5e-17) and
  Kalshi's own estimate (docs/VENUES.md). The function returns the accrued rate, the
  share of the window's weight already elapsed, a projection to settlement, and for a past
  window the settled rate beside the reconstruction.
- Kalshi instruments carry `funding_deadband` and `funding_invalid_premium_handling`.
- Live check `test_kalshi_funding_formula_reproduces_the_last_settlements`.

## 0.1.1 (2026-11-13)

- Fix: Bitnomial funding history longer than one page failed with HTTP 400. Bitnomial returns its pagination cursor already percent-encoded and it was encoded a second time; cross-venue queries silently dropped Bitnomial. The cursor is now decoded before reuse (regression test added).

## 0.1.0 (2026-11-13)

First version of the perps worker (catalog `perps`).

- Venues: Kalshi perps, Coinbase Derivatives perp-style futures, Bitnomial perpetuals
  (US-regulated) and Hyperliquid, Binance USD-M, Bybit (offshore benchmark via ccxt).
- Functions: `venues`, `capabilities`, `instruments`, `funding`, `marks`, `order_book`,
  `trades`, `candles`, `premium`, `funding_spread`, `depth_metrics`,
  `liquidation_estimate`, `raw_kalshi_markets`, `raw_kalshi_premium_index`,
  `raw_coinbase_products`, `raw_bitnomial_products`.
- One unit and sign convention across venues (price per underlying unit, positive
  funding = longs pay shorts, simple annualization); mappings documented in
  `docs/VENUES.md`.
- Read-only by construction: one `httpx` chokepoint (GET only) and one ccxt chokepoint
  (public `fetch_*` allowlist), with a structural guard test.
- Hermetic tests replaying recorded venue responses; `make live-check` for the real venues.
- Starter template examples (`greet`, `sequence_table`, `fetch_items`, `examples/`)
  removed.

Targets: vgi-python 0.51 · VGI protocol vgi.v3 3.3 · Haybarn 2.0.0rc11 · DuckDB 2.0.0 ·
vgi-lint-check 2.x (unpinned)

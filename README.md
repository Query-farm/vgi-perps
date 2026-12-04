<p align="center">
  <a href="https://query.farm">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://query.farm/media-kit/logo/wordmark-dark.svg">
      <img src="https://query.farm/media-kit/logo/wordmark-light.svg" alt="Query.Farm" width="300">
    </picture>
  </a>
</p>

<h1 align="center">Compare Perpetual Futures Funding, Basis & Depth Across Kalshi, Coinbase, Bitnomial & OG.com in DuckDB</h1>

<p align="center">
  <a href="https://github.com/Query-farm/vgi-perps/actions/workflows/ci.yml"><img src="https://github.com/Query-farm/vgi-perps/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://github.com/Query-farm/vgi-perps/releases/latest"><img src="https://img.shields.io/github/v/release/Query-farm/vgi-perps?sort=semver&color=45632F" alt="Latest release"></a>
  <a href="https://query.farm/products/orchard/connectors/perps/"><img src="https://img.shields.io/badge/docs-Orchard-D9A441" alt="Documentation on Orchard"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
  <a href="https://query.farm/vgi/"><img src="https://query.farm/media-kit/shields/vgi-worker.svg" alt="vgi worker: query.farm" height="20"></a>
</p>

<p align="center"><b>vgi-perps</b> · a <a href="https://query.farm/vgi/">VGI</a> worker by <a href="https://query.farm">Query.Farm</a></p>

Normalized, cross-venue market data for **US-regulated perpetual futures** (Kalshi,
Coinbase Derivatives, Bitnomial and OG.com) plus an offshore benchmark (Hyperliquid,
Binance USD-M and Bybit through [ccxt](https://github.com/ccxt/ccxt)), as DuckDB table
functions. Prices, sizes, funding rates and times are normalized in code so venues compare
directly, and the worker reads public market data only.

<p align="center">
  <a href="https://query.farm/products/orchard/connectors/perps/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://query.farm/media-kit/products/orchard/orchard-banner-dark.png">
      <img src="https://query.farm/media-kit/products/orchard/orchard-banner-light.png" alt="Documentation and hosting on Orchard: every function and table with runnable examples; run it yourself or let Query.Farm host it" width="640">
    </picture>
  </a>
</p>

## Quick start

```sql
SET allow_extension_repositories = 'allowed';

CREATE EXTENSION REPOSITORY IF NOT EXISTS query_farm
    WITH PREFIX 'https://duckdb-extensions.query.farm';

INSTALL vgi FROM query_farm;
LOAD vgi FROM query_farm;

ATTACH 'perps' AS perps (
  TYPE vgi,
  LOCATION 'uvx --from git+https://github.com/Query-farm/vgi-perps@v0.3.0 vgi-perps-worker'
);

-- Which venues are reachable right now
SELECT venue, status, instrument_count, last_error
FROM perps.main.venues()
ORDER BY venue;

-- What Coinbase Derivatives does not serve publicly, and why
SELECT capability, support, notes
FROM perps.main.capabilities(venue := 'coinbase')
WHERE support <> 'supported'
ORDER BY capability;

-- Every BTC perp: how much BTC one contract is and how often it funds
SELECT venue, symbol, contract_size, funding_interval_hours, funding_cap
FROM perps.main.instruments(underlying := 'BTC')
ORDER BY venue, contract_size;
```

## Documentation

- **[Orchard: Compare Perpetual Futures Funding, Basis & Depth Across Kalshi, Coinbase, Bitnomial & OG.com](https://query.farm/products/orchard/connectors/perps/)**: every function and table, with examples you can run, and setup for each way to run the worker (release binary, signed Docker image, or your own server).
- [Catalog reference](https://query.farm/products/orchard/connectors/perps/#catalog): the full list of functions and tables with their arguments and columns.
- [Executed notebooks](notebooks/README.md): worked analyses using the published worker.
- [What is VGI?](https://query.farm/vgi/): the protocol that connects workers like this one to DuckDB.

<p align="center">
  <a href="https://query.farm/vgi/"><img src="https://query.farm/media-kit/products/vgi/vgi-logo.png" alt="VGI: Vector Gateway Interface" width="160"></a>
</p>

## Development

```sh
make check   # everything CI runs: lint, unit tests, SQL tests, metadata lint
```

## License

MIT, see [LICENSE](LICENSE). Written by [Query.Farm](https://query.farm).

Copyright 2026 Query Farm LLC - https://query.farm

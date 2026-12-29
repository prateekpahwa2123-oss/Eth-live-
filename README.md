# ETH Deribit Options Monitor — Starter

A small, dashboard-only starter for continuous, event-driven monitoring of public ETH options market data from Deribit.

## What it does

- Connects to Deribit's WebSocket API.
- Loads active ETH options and subscribes to ticker and aggregated trade channels for the nearest active expiries.
- Updates a SQLite store as events arrive.
- Shows a simple dashboard with connection health, option-chain snapshots and event alerts.
- Generates alerts for large aggressor-side trade prints, meaningful open-interest changes and implied-volatility moves.

## Current intelligence layer

- Historical option OI/IV snapshots are retained in SQLite; current options analysis remains probabilistic and does not infer buyer/writer identity from OI alone.
- The options chain combines retained OI/IV changes with 60-minute per-contract buy/sell aggressor premium and supports net-aggressor ranking; these are clues, not position-opening proof.
- Public Deribit polling collects ETH perpetual ticker/funding/basis, top-of-book depth snapshots and incremental one-minute ETH/BTC perpetual candles (48h bootstrap, then cursor-based updates).
- Top-20 order-book levels are retained so the liquidity specialist can flag unusually large displayed bid/ask walls relative to typical level size.
- Public Binance ETHUSDT aggregated cash-spot trades are ingested incrementally by aggregate-trade ID for rolling aggressor-side spot CVD.
- Binance USD-M ETHUSDT aggregate futures trades are streamed independently and stored by exchange trade ID; 5m/15m/60m spot and futures aggressor notional is aligned on exchange timestamps and labelled aligned buying, aligned selling, divergence or insufficient fresh data.
- Deribit BTC-PERPETUAL 1m candles are collected to calculate fresh, timestamp-aligned BTC/ETH return correlation as context (not a directional signal).
- A separate Binance USD-M ETHUSDT public force-order stream records observed forced-liquidation events and $10 price buckets; this is one-venue sampled tape, not a complete liquidation map.
- Deterministic specialists cover options positioning, option trade flow, technical indicators, order-book depth, futures/leverage, volatility, spot tape and independent risk review.
- The controller only considers independent market domains for directional fusion; options-derived modules are not counted as independent confirmation.
- The dashboard stores one controller snapshot per 5-minute bucket and evaluates later 4h/12h/24h price direction as outcomes accumulate; these hit rates are historical checks, not calibrated probabilities.
- Conflicting independent specialist scores are surfaced as unresolved challenges rather than averaged into a false consensus.
- The dashboard defaults to strikes within ±10% of the ETH index and keeps other subscribed strikes available in a collapsed section.
- The IV view estimates per-expiry ATM IV and 25-delta call-minus-put risk reversal using the nearest available option Greeks.
- The Technical tab charts the Deribit ETH perpetual 1m feed and derives 5m/15m candles, EMA20/EMA50, RSI14 and a rolling 24h candle-volume VWAP estimate.
- It also identifies nearby 15m pivot swing support/resistance levels from the retained 24h candle window; these are technical reference levels, not institutional liquidity pools.
- The options chain compares each contract's first and latest retained OI/IV snapshots (up to 24h) and can rank OI increases or decreases without assigning buyer/writer identity.
- The options view calculates a tracked-chain max-pain estimate and put/call OI ratio per expiry, explicitly excluding untracked exchange contracts and avoiding dealer-inventory claims.
- It ranks unsigned gamma × OI concentration by strike using public exchange Greeks; this is not dealer net GEX because position direction is not observable.

The current `main` branch also includes per-strike aggressor/OI/IV evidence ranking, early-breakout monitoring against completed candle ranges, staged profit-protection warnings, and deterministic cross-examination across the eight specialists. The Streamlit theme uses a high-contrast dark palette and disables attention-grabbing motion. These specialists are transparent rule-based analyzers, not autonomous LLM agents; no paid model API is required.

Options trade-flow and OI/IV specialist evidence is freshness-gated: only the last 60 minutes of exchange-timestamped prints and OI/IV history are considered, and the latest OI/IV observation must be no older than three minutes. Technical indicators, breakout acceptance and profit-protection logic ignore unfinished one-minute candles; incomplete 5m/15m aggregates are excluded from multi-timeframe technical confirmation.

## Data coverage still incomplete

- Binance spot and USD-M futures aggressor flow are one venue's tapes, not total market demand or complete derivatives positioning; same-direction flow is confirmation of observed executions, not proof of position opening.
- ETF flow, wallet/exchange netflows and macro-event feeds are not integrated. Their absence is disclosed as a coverage limitation, not treated as a live-feed freshness failure; stale or missing required live feeds still block directional fusion.
- BTC/ETH return correlation is integrated from timestamp-aligned 1m perpetual candles as context only, not as a directional signal.
- Liquidation maps, historical block-trade classification, full multi-timeframe technical structure and calibrated 4H/12H/24H forecast outcomes are not available.
- The cross-examination layer is deterministic and transparent; it is not eight independent language-model agents debating each other.
- A missing or stale critical feed intentionally prevents a directional controller verdict.
## Important interpretation limits

This is a market-monitoring aid, not a trading system.

1. Every execution has a buyer and a seller. Deribit's trade `direction` is the aggressor side, not proof that the trade opened a new position.
2. Open interest is a count of outstanding contracts. A change in OI does not, by itself, identify call buying, call writing, put buying or put writing.
3. For stronger flow classification, combine aggressor direction with the trade price relative to contemporaneous bid/ask, IV response, volume and subsequent OI changes. This starter intentionally does not label an individual print as “call buying” or “call writing”.
4. Dealer gamma/inventory is not directly observable from public exchange data. This starter displays exchange ticker Greeks but does not claim to calculate dealer GEX.
5. Alerts are event prompts, not recommendations or predictions.

## Run locally

Python 3.10+ recommended.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

Open the local URL Streamlit prints (normally http://localhost:8501).

The WebSocket worker starts inside the Streamlit process. Keep the process running for continuous monitoring. The dashboard refreshes every 15 seconds; the data collector itself is event-driven.

## Deploy on Render

1. Create a GitHub repository and upload the contents of this folder.
2. Sign in to Render and choose **New → Blueprint**.
3. Connect the repository and let Render read `render.yaml`.
4. Review the service. The included blueprint uses a small paid instance and a 1 GB persistent disk so SQLite history survives restarts.
5. Deploy. Open the service URL once the build completes.
6. Check the Connection tile and Feed health section. If it remains disconnected, inspect Last error in the dashboard and Render logs.

For a no-cost smoke test, you can create a Docker web service without a persistent disk, but its local SQLite data may be lost on restart and free-instance sleep/availability policies may interrupt continuous monitoring. Do not treat that as an always-on deployment.

## Configuration

Copy `.env.example` to `.env` locally, or set environment variables in your host:

| Variable | Default | Meaning |
|---|---:|---|
| `DERIBIT_WS_URL` | production WebSocket URL | Deribit endpoint |
| `DB_PATH` | `data/monitor.sqlite` | SQLite database path |
| `MAX_EXPIRIES` | `8` | Number of nearest active expiries subscribed, plus the nearest monthly expiry if outside the range |
| `STRIKE_BAND_PCT` | `0.10` | Default strike display band around ETH spot (0.10 = ±10%); all subscribed strikes remain available when expanded |
| `INSTRUMENT_REFRESH_SECONDS` | `900` | Refresh active instrument list |
| `MIN_TRADE_USD` | `25000` | Large-trade alert threshold (amount × option price) |
| `OI_CHANGE_PCT` | `3.0` | OI-change alert threshold between successive ticker snapshots |
| `IV_CHANGE_POINTS` | `2.0` | IV-move alert threshold in volatility points |
| `ALERTS_LIMIT` | `40` | Number of alerts shown |

## Security

- The starter uses public market data and does not need an API key for the configured aggregated public feeds.
- Never add trading or withdrawal permissions to an API key for this project.
- Do not commit `.env`, credentials, or tokens to GitHub.

## Known starter limitations / next improvements

- The current expiry selector tracks the nearest active expiries, not every expiry on the exchange.
- The simple market-read panel summarizes aggressor-side notional. It is not a bullish/bearish price forecast.
- OI and IV alert comparisons are between successive ticker updates received by this process. They are not a full exchange-wide historical baseline.
- Further improvements include contemporaneous bid/ask quote matching for option prints, multi-venue spot and exchange netflows, complete liquidation heatmaps, alert lifecycle controls, database retention/persistence tuning and richer reconnect/backfill diagnostics.
- One Streamlit process runs both UI and collector for simplicity. For production hardening, separate the collector worker from the dashboard web process and use managed Postgres/Redis.

## Data/API notes

The implementation uses Deribit's documented JSON-RPC WebSocket API, `public/get_instruments`, and public `ticker` / aggregated `trades` subscription channels. See the official API docs:
- https://docs.deribit.com/
- https://docs.deribit.com/api-reference/market-data/public-get_instruments
- https://docs.deribit.com/api-reference/market-data/public-subscribe

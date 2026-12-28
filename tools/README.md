# ETH Intelligence Live Observer

A read-only Playwright browser monitor for the deployed Streamlit dashboard. It is
intended to replace paid browser-agent sessions for repeatable visual and runtime
checks. It does not place trades, submit forms, or modify the dashboard.

## Setup

```bash
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
```

## Run a five-minute observation

```bash
python tools/live_observer.py --url https://eth-deribit-monitor.onrender.com --duration 300
```

Optional flags: `--interval 5` (seconds between samples), `--headed` (show
Chromium), and `--output-dir artifacts/live-observer`.

The report includes sampled visible dashboard text, expected-section checks,
HTTP failures, failed requests, browser console/page errors, screenshots and a
Playwright trace. It is a browser/rendering diagnostic—not proof that the
underlying market calculations or all eight specialist conclusions are correct.
For that, use the dashboard's feed-health and specialist evidence alongside the
existing unit/integration tests.

The observer runs locally or on a machine you control. It is deliberately not
added to the Render production dependency list, so it adds no production browser
install, memory load or hosted automation charge.

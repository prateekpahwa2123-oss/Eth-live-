"""Five-minute browser observer for the deployed ETH Intelligence dashboard.

Install: pip install -r requirements-dev.txt
         playwright install chromium
Run:     python tools/live_observer.py --url https://eth-deribit-monitor.onrender.com --duration 300

This is a read-only observer. It never places trades or changes dashboard state.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright


EXPECTED_SECTIONS = (
    "ETH INTELLIGENCE",
    "Intelligence",
    "Overview",
    "Options chain",
    "Trade flow",
    "IV & volatility",
    "Technical confluence",
    "Alerts & health",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fingerprint(text: str) -> str:
    """Normalize volatile whitespace so repeated dashboard samples can be compared."""
    return re.sub(r"\s+", " ", text).strip()


def build_report(samples, responses, console_errors, page_errors, failed_requests,
                 start_url, started_at, ended_at, duration_seconds):
    statuses = Counter(str(item["status"]) for item in responses)
    fingerprints = [item["fingerprint"] for item in samples]
    visible = samples[-1]["text"] if samples else ""
    missing = [label for label in EXPECTED_SECTIONS
               if label.lower() not in visible.lower()]
    changed = sum(a != b for a, b in zip(fingerprints, fingerprints[1:]))
    return {
        "observer": "ETH Intelligence Playwright Live Observer",
        "url": start_url,
        "started_at_utc": started_at,
        "ended_at_utc": ended_at,
        "requested_duration_seconds": duration_seconds,
        "sample_count": len(samples),
        "distinct_visible_states": len(set(fingerprints)),
        "visible_state_changes": changed,
        "http_response_status_counts": dict(statuses),
        "http_errors": [r for r in responses if r["status"] >= 400],
        "console_errors": console_errors,
        "page_errors": page_errors,
        "failed_requests": failed_requests,
        "missing_expected_sections": missing,
        "last_visible_text_excerpt": visible[:12000],
        "samples": samples,
        "assessment": (
            "Review required: browser/runtime errors or HTTP failures were observed."
            if console_errors or page_errors or failed_requests or any(r["status"] >= 400 for r in responses)
            else "Observation completed. This checks the rendered page and browser transport; "
                 "it does not independently prove the correctness of market-feed calculations."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://eth-deribit-monitor.onrender.com")
    parser.add_argument("--duration", type=int, default=300)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--output-dir", default="artifacts/live-observer")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    if args.duration < 10 or args.interval <= 0:
        parser.error("--duration must be at least 10 seconds and --interval must be positive")
    parsed = urlparse(args.url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        parser.error("--url must be an absolute HTTP(S) URL")

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    samples, responses, console_errors, page_errors, failed_requests = [], [], [], [], []
    started_at = utc_now()
    start_clock = time.monotonic()
    end_clock = start_clock + args.duration

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.headed)
        context = browser.new_context(viewport={"width": 1440, "height": 1000},
                                      device_scale_factor=1)
        context.tracing.start(screenshots=True, snapshots=True, sources=True)
        page = context.new_page()
        page.on("console", lambda msg: console_errors.append(
            {"at_utc": utc_now(), "type": msg.type, "text": msg.text[:1000]})
            if msg.type == "error" else None)
        page.on("pageerror", lambda exc: page_errors.append(
            {"at_utc": utc_now(), "error": str(exc)[:1500]}))
        page.on("requestfailed", lambda req: failed_requests.append(
            {"at_utc": utc_now(), "url": req.url[:1000],
             "failure": (req.failure or "request failed")[:500]}))
        page.on("response", lambda response: responses.append(
            {"at_utc": utc_now(), "status": response.status,
             "url": response.url[:1000]})
            if response.status >= 400 else None)

        try:
            response = page.goto(args.url, wait_until="domcontentloaded", timeout=90000)
            if response is not None:
                responses.append({"at_utc": utc_now(), "status": response.status,
                                  "url": response.url[:1000]})
            page.wait_for_timeout(8000)
            page.screenshot(path=str(output_dir / "initial.png"), full_page=True)
            while time.monotonic() < end_clock:
                body_text = page.locator("body").inner_text(timeout=15000)
                samples.append({
                    "at_utc": utc_now(),
                    "elapsed_seconds": round(time.monotonic() - start_clock, 1),
                    "fingerprint": fingerprint(body_text),
                    "text": body_text[:12000],
                    "title": page.title(),
                })
                time.sleep(min(args.interval, max(0, end_clock - time.monotonic())))
            page.screenshot(path=str(output_dir / "final.png"), full_page=True)
        finally:
            context.tracing.stop(path=str(output_dir / "trace.zip"))
            context.close()
            browser.close()

    report = build_report(samples, responses, console_errors, page_errors,
                          failed_requests, args.url, started_at, utc_now(), args.duration)
    report_path = output_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items()
                      if k not in ("samples", "last_visible_text_excerpt")}, indent=2))
    print(f"Report: {report_path}")
    print(f"Screenshots: {output_dir / 'initial.png'}, {output_dir / 'final.png'}")
    print(f"Trace: {output_dir / 'trace.zip'}")


if __name__ == "__main__":
    main()

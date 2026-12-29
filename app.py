import os
from datetime import datetime, timezone, date
import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from monitor.store import Store
from monitor.config import DB_PATH, ALERTS_LIMIT, STRIKE_BAND_PCT
from monitor.worker import start_worker
from monitor.intelligence import build_intelligence
from monitor.market_store import MarketStore
from monitor.options_analytics import max_pain_by_expiry, volatility_surface_by_expiry, gamma_concentration_by_strike, rank_strike_flow, summarize_contract_history


st.set_page_config(
    page_title="ETH Intelligence | Deribit Monitor",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed",
)


@st.cache_resource
def launch_collector():
    return start_worker()


launch_collector()
st_autorefresh(interval=15000, key="eth_intelligence_refresh")

st.markdown(
    """
    <style>
    :root { color-scheme: dark; }
    /* Keep the trading terminal visually steady: no blinking, pulsing, fading or animated transitions. */
    *, *::before, *::after {
        animation: none !important;
        transition: none !important;
        scroll-behavior: auto !important;
    }
    /* High-contrast typography: keep all dashboard copy readable on the dark canvas. */
    .stApp, .stApp [data-testid="stAppViewContainer"] {
        color: #e8eef7 !important;
    }
    .stApp p, .stApp li, .stApp span, .stApp label,
    .stApp [data-testid="stMarkdownContainer"],
    .stApp [data-testid="stMarkdownContainer"] p,
    .stApp [data-testid="stMarkdownContainer"] li,
    .stApp [data-testid="stWidgetLabel"],
    .stApp [data-testid="stCaptionContainer"] {
        color: #e3ebf5 !important;
    }
    .stApp h1, .stApp h2, .stApp h3, .stApp h4,
    .stApp [data-testid="stSubheader"] {
        color: #f4f7fc !important;
    }
    .stApp [data-testid="stCaptionContainer"],
    .stApp .stCaption, .stApp small,
    .stApp .subtle {
        color: #b8c7d9 !important;
    }
    .stApp a, .stApp a:visited { color: #73d5ff !important; }
    .stApp [data-testid="stTabs"] button,
    .stApp [data-testid="stExpander"] summary,
    .stApp [data-testid="stSelectbox"] label,
    .stApp [data-testid="stCheckbox"] label {
        color: #e8eef7 !important;
    }
    .stApp input, .stApp textarea,
    .stApp [data-baseweb="select"] > div {
        color: #f4f7fc !important;
        background-color: #142235 !important;
    }
    .stApp [data-testid="stDataFrame"],
    .stApp [data-testid="stTable"] {
        color: #e8eef7 !important;
    }
    .stApp { background: radial-gradient(ellipse at 12% 0%, #263746 0%, #121d27 42%, #0d151d 100%); }
    .block-container { max-width: 1600px; padding-top: 1.15rem; padding-bottom: 2.5rem; }
    [data-testid="stMetric"] {
        background: linear-gradient(145deg, rgba(31,48,62,.98), rgba(18,31,43,.98));
        border: 1px solid rgba(125,180,210,.34); border-radius: 14px;
        padding: 13px 15px; min-height: 105px;
    }
    [data-testid="stMetricLabel"] { color: #9eb4ca !important; font-size: .78rem !important; }
    [data-testid="stMetricValue"] { color: #f2f7ff !important; font-weight: 700; }
    [data-testid="stMetricDelta"] { font-size: .78rem !important; }
    h1, h2, h3 { letter-spacing: -.025em; }
    h1 { font-size: clamp(1.65rem, 3vw, 2.45rem) !important; }
    h2 { font-size: 1.25rem !important; }
    h3 { font-size: 1.02rem !important; }
    .eyebrow { color:#62d9f3; text-transform:uppercase; letter-spacing:.16em; font-size:.69rem; font-weight:800; }
    .subtle { color:#8fa6bf; font-size:.82rem; }
    .hero {
        background: linear-gradient(115deg, rgba(32,55,72,.99), rgba(20,36,49,.98) 58%, rgba(29,39,55,.98));
        border:1px solid rgba(91,176,220,.25); border-radius:18px;
        padding:18px 20px; margin: 4px 0 18px 0;
    }
    .pill {
        display:inline-block; padding:4px 9px; border-radius:999px; font-size:.7rem;
        font-weight:800; letter-spacing:.04em; background:rgba(42,190,139,.13);
        color:#6ee7b7; border:1px solid rgba(42,190,139,.28);
    }
    div[data-testid="stTabs"] button { font-weight:650; }
    div[data-testid="stDataFrame"] { border:1px solid rgba(125,180,210,.30); border-radius:12px; overflow:hidden; }
    div[data-testid="stExpander"] { border:1px solid rgba(125,180,210,.30); border-radius:12px; }
    [data-testid="stAlert"] { border-radius:12px; }
    @media (max-width: 700px) {
        .block-container { padding-left:.75rem; padding-right:.75rem; }
        [data-testid="stMetric"] { padding:9px 10px; min-height:88px; }
        [data-testid="stMetricValue"] { font-size:1.15rem !important; }
        div[data-testid="stDataFrame"] { font-size:.76rem; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

store = Store(DB_PATH)
status = store.get_status()
summary = store.get_summary()
alerts = store.get_alerts(ALERTS_LIMIT)
instruments = store.get_instruments()
recent_trades = store.get_recent_trades(100)
trade_activity = store.get_trade_activity(60)
option_history = store.get_instrument_history(24)
market_store = MarketStore(DB_PATH)
market_context = market_store.context(48)
intelligence = build_intelligence(instruments, recent_trades, option_history, market_context)
market_store.record_intelligence_signals(
    intelligence.get("leading_signal"), intelligence.get("profit_booking")
)
persistent_signal_history = market_store.get_intelligence_signal_history(30)

now_utc = datetime.now(timezone.utc)


def parse_expiry(value):
    try:
        return datetime.strptime(str(value).upper(), "%d%b%y").date()
    except (ValueError, TypeError):
        return None


def is_monthly_expiry(expiry_date):
    if not expiry_date or expiry_date.weekday() != 4:
        return False
    next_week = expiry_date.replace(day=28)
    while True:
        try:
            next_week = next_week.replace(day=next_week.day + 1)
        except ValueError:
            break
    last_day = next_week
    while last_day.weekday() != 4:
        last_day = date.fromordinal(last_day.toordinal() - 1)
    return expiry_date == last_day


def fmt_num(value, digits=2):
    try:
        if pd.isna(value):
            return "—"
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "—"


df_all = pd.DataFrame(instruments)
history_df = pd.DataFrame(option_history)
history_metrics = pd.DataFrame(columns=[
    "instrument", "oi_change", "oi_change_pct", "iv_change", "history_samples"
])
if not history_df.empty:
    history_rows = summarize_contract_history(option_history)
    if history_rows:
        history_metrics = pd.DataFrame(history_rows)
if not df_all.empty:
    df_all["expiry_date"] = df_all["expiry"].apply(parse_expiry)
    df_all["days_to_expiry"] = df_all["expiry_date"].apply(
        lambda x: (x - now_utc.date()).days if x else None
    )
    df_all["option_side"] = df_all["option_type"].map({"C": "CALL", "P": "PUT"}).fillna(df_all["option_type"])
    df_all["iv_pct"] = pd.to_numeric(df_all["mark_iv"], errors="coerce")
    df_all["oi"] = pd.to_numeric(df_all["open_interest"], errors="coerce")
    df_all["volume"] = pd.to_numeric(df_all["volume"], errors="coerce")
    if not history_metrics.empty:
        df_all = df_all.merge(history_metrics, on="instrument", how="left")
    activity_df = pd.DataFrame(trade_activity)
    if not activity_df.empty:
        flow_cols = ["instrument", "buy_count", "sell_count", "buy_premium_eth", "sell_premium_eth"]
        df_all = df_all.merge(activity_df[[x for x in flow_cols if x in activity_df.columns]],
                              on="instrument", how="left")
        for column in ("buy_count", "sell_count", "buy_premium_eth", "sell_premium_eth"):
            if column in df_all.columns:
                df_all[column] = pd.to_numeric(df_all[column], errors="coerce").fillna(0)
        if "buy_premium_eth" in df_all.columns and "sell_premium_eth" in df_all.columns:
            df_all["net_aggressor_premium_eth"] = df_all["buy_premium_eth"] - df_all["sell_premium_eth"]

# Header
hleft, hright = st.columns([3, 1])
with hleft:
    st.markdown('<div class="eyebrow">Deribit · Live market intelligence</div>', unsafe_allow_html=True)
    st.title("ETH INTELLIGENCE")
    st.caption("Options positioning · volatility · market flow · technical context")
with hright:
    connected = bool(status.get("connected"))
    st.markdown(
        f'<div style="text-align:right;padding-top:12px"><span class="pill">'
        f'{"● LIVE FEED CONNECTED" if connected else "● FEED DISCONNECTED"}'
        f'</span><div class="subtle" style="margin-top:8px">Auto refresh · 15 seconds</div></div>',
        unsafe_allow_html=True,
    )

spot = summary.get("underlying_price")
metric_cols = st.columns(5)
metric_cols[0].metric("ETH INDEX", f"${spot:,.2f}" if spot else "—")
metric_cols[1].metric("OPTIONS TRACKED", f"{summary.get('tracked_count', 0):,}")
metric_cols[2].metric("RECENT ALERTS", f"{len(alerts):,}")
buy_total = sum(float(x.get("buy_usd") or 0) for x in trade_activity)
sell_total = sum(float(x.get("sell_usd") or 0) for x in trade_activity)
metric_cols[3].metric("BUY AGGRESSOR · 60M", f"${buy_total:,.0f}" if buy_total else "—")
metric_cols[4].metric("SELL AGGRESSOR · 60M", f"${sell_total:,.0f}" if sell_total else "—")

# Market read is deliberately labelled as tape flow, not directional intent.
st.markdown('<div class="hero">', unsafe_allow_html=True)
flow_label = summary.get("bias", "WAITING FOR TRADE FLOW")
st.markdown('<div class="eyebrow">LIVE TAPE READ · LAST 10 MINUTES</div>', unsafe_allow_html=True)
st.subheader(flow_label)
st.markdown(f'<div class="subtle">{summary.get("bias_reason", "Waiting for live trade flow.")}</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="subtle" style="margin-top:8px">Aggressor flow is executed trade direction. It does not by itself identify opening versus closing positions.</div>',
    unsafe_allow_html=True,
)
st.markdown("</div>", unsafe_allow_html=True)

tab_intel, tab_overview, tab_options, tab_flow, tab_vol, tab_tech, tab_alerts, tab_binance = st.tabs(
    ["✦  Intelligence", "⌂  Overview", "◈  Options chain", "⇄  Trade flow", "◌  IV & volatility", "⌁  Technical confluence", "⚑  Alerts & health", "₿  Binance flow"]
)


with tab_binance:
    st.subheader("Binance ETHUSDT · Spot + USD-M futures + liquidations")
    st.caption("Dedicated live panel. Spot and futures are separate public Binance feeds; alignment is calculated from exchange-time aggressor notional.")
    spot_futures = market_context.get("spot_futures_alignment") or {}
    alignment_rows = []
    for window in ("5m", "15m", "60m"):
        item = spot_futures.get(window) or {}
        spot_item = item.get("spot") or {}
        futures_item = item.get("futures") or {}
        alignment_rows.append({
            "Window": window,
            "Spot buy USD": spot_item.get("buy_usd", 0),
            "Spot sell USD": spot_item.get("sell_usd", 0),
            "Spot net CVD": spot_item.get("net_usd", 0),
            "Futures buy USD": futures_item.get("buy_usd", 0),
            "Futures sell USD": futures_item.get("sell_usd", 0),
            "Futures net CVD": futures_item.get("net_usd", 0),
            "Alignment": item.get("alignment", "UNAVAILABLE"),
            "Spot trades": spot_item.get("trade_count", 0),
            "Futures trades": futures_item.get("trade_count", 0),
        })
    st.dataframe(pd.DataFrame(alignment_rows), use_container_width=True, hide_index=True, column_config={
        "Spot buy USD": st.column_config.NumberColumn("Spot buy aggressor", format="$%.0f"),
        "Spot sell USD": st.column_config.NumberColumn("Spot sell aggressor", format="$%.0f"),
        "Spot net CVD": st.column_config.NumberColumn("Spot net CVD", format="$%+.0f"),
        "Futures buy USD": st.column_config.NumberColumn("Futures buy aggressor", format="$%.0f"),
        "Futures sell USD": st.column_config.NumberColumn("Futures sell aggressor", format="$%.0f"),
        "Futures net CVD": st.column_config.NumberColumn("Futures net CVD", format="$%+.0f"),
    })
    st.caption("Aligned buying/selling means both venues' net aggressor flow has the same sign. Divergence means opposite signs. Alignment is withheld when either venue's latest trade is older than 2 minutes.")
    spot_flow = market_context.get("spot_flow") or {}
    futures_flow = market_context.get("futures_flow") or {}
    st.subheader("Last 60 minutes · venue totals")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("SPOT BUY AGGRESSOR", f"${float(spot_flow.get('buy_usd') or 0):,.0f}")
    c2.metric("SPOT SELL AGGRESSOR", f"${float(spot_flow.get('sell_usd') or 0):,.0f}")
    c3.metric("FUTURES BUY AGGRESSOR", f"${float(futures_flow.get('buy_usd') or 0):,.0f}")
    c4.metric("FUTURES SELL AGGRESSOR", f"${float(futures_flow.get('sell_usd') or 0):,.0f}")
    feed_rows = market_context.get("feed_status") or []
    binance_feeds = [row for row in feed_rows if str(row.get("feed", "")).startswith("binance_")]
    st.subheader("Binance feed health")
    if binance_feeds:
        health_df = pd.DataFrame(binance_feeds)
        if "last_success_ms" in health_df.columns:
            health_df["last_success_utc"] = pd.to_datetime(health_df["last_success_ms"], unit="ms", utc=True, errors="coerce").dt.strftime("%Y-%m-%d %H:%M:%S")
            health_df = health_df.drop(columns=["last_success_ms"])
        st.dataframe(health_df, use_container_width=True, hide_index=True)
    else:
        st.warning("No Binance feed heartbeat has been recorded yet. Check the worker and deployment logs.")
    liquidation = market_context.get("liquidations") or {}
    st.subheader("Binance USD-M forced liquidations · last 60 minutes")
    q1, q2, q3 = st.columns(3)
    q1.metric("FORCED BUY · SHORTS LIQUIDATED", f"${float(liquidation.get('buy_usd') or 0):,.0f}")
    q2.metric("FORCED SELL · LONGS LIQUIDATED", f"${float(liquidation.get('sell_usd') or 0):,.0f}")
    q3.metric("OBSERVED EVENTS", f"{int(liquidation.get('event_count') or 0):,}")
    liquidation_bins = market_context.get("liquidation_bins") or []
    if liquidation_bins:
        st.dataframe(pd.DataFrame(liquidation_bins), use_container_width=True, hide_index=True)
    else:
        st.info("No ETHUSDT force-order events retained in the last hour. This is not evidence that no liquidations occurred elsewhere.")
    st.caption("Public Binance USD-M feeds are one-venue samples. Aggressor trades show execution direction, not whether a trade opened or closed a position. Force-order events are sampled liquidation notifications, not total-market liquidation volume.")

with tab_intel:
    st.subheader("ETH Smart Money Intelligence")
    st.caption("Evidence-based specialist modules. Missing feeds are shown as unavailable, never guessed.")
    st.metric("Controller verdict", intelligence["verdict"], intelligence["confidence"] + " confidence")
    st.write(intelligence["reason"])
    # Early warning and profit protection are separate from the confirmed controller verdict.
    early = intelligence.get("leading_signal") or {}
    st.subheader("Early-warning radar · before breakout")
    e1, e2, e3 = st.columns(3)
    e1.metric("Setup stage", early.get("stage", "UNAVAILABLE"))
    e2.metric("Watch bias", early.get("bias", "NEUTRAL"))
    e3.metric("Early warning", "YES" if early.get("early_warning") else "NO")
    for item in early.get("evidence", []):
        st.write("• " + item)
    for item in early.get("risks", []):
        st.caption("Caution: " + item)
    if early.get("risk_reward"):
        st.write("Illustrative setup geometry ·", early["risk_reward"])
    st.caption("WATCH/BUILDING is not a confirmed breakout or entry instruction. A single close outside the range is only an attempt; acceptance needs 2 of 3 closes plus volume, and rejected breaks are flagged separately.")

    profit = intelligence.get("profit_booking") or {}
    st.subheader("Profit protection · weakening-move alerts")
    p1, p2, p3 = st.columns(3)
    p1.metric("Detected move", profit.get("move_direction", "UNKNOWN"))
    p2.metric("Protection status", profit.get("status", "UNAVAILABLE"))
    p3.metric("Suggested to book", f'{int(profit.get("book_percent") or 0)}%')
    st.progress(min(1.0, max(0.0, float(profit.get("book_percent") or 0) / 100)))
    st.write(profit.get("note", "Waiting for sufficient evidence."))
    st.caption(f'Remaining position after suggested trim: {int(profit.get("remaining_position_percent") or 100)}% · Weakening clues: {int(profit.get("weakness_score") or 0)}')
    for item in profit.get("evidence", []):
        st.write("• " + item)
    for item in profit.get("warnings", []):
        st.caption("Data caution: " + item)
    st.caption("Booking percentages are staged rule-based prompts for a position aligned with the detected move. The dashboard does not know your actual entry, size or side; these are not automatic orders, guaranteed exits or calibrated profit forecasts.")
    if intelligence["missing_critical_feeds"]:
        st.warning("Critical independent feeds missing: " + ", ".join(intelligence["missing_critical_feeds"]))
    cards = st.columns(2)
    for i, report in enumerate(intelligence["reports"]):
        with cards[i % 2]:
            with st.container(border=True):
                st.markdown("**" + report["agent"] + "**")
                st.write(report["bias"] + " · " + report["status"])
                st.progress(min(1.0, abs(float(report["score"]))))
                for item in report["evidence"]:
                    st.write("• " + item)
                for item in report["limitations"]:
                    st.caption("Limit: " + item)
    st.subheader("Persistent signal history")
    if persistent_signal_history:
        signal_df = pd.DataFrame(persistent_signal_history)
        signal_df["created_at_utc"] = pd.to_datetime(
            signal_df["created_at_ms"], unit="ms", utc=True
        ).dt.strftime("%Y-%m-%d %H:%M:%S")
        st.dataframe(
            signal_df[["created_at_utc", "signal_type", "state", "severity", "message"]],
            use_container_width=True, hide_index=True,
            column_config={
                "created_at_utc": "Time (UTC)",
                "signal_type": "Signal",
                "state": "State",
                "severity": "Severity",
                "message": "Recorded transition",
            },
        )
    else:
        st.caption("Signal transitions will be recorded here as the early-warning and profit-protection states change.")
    st.caption("Signal history is stored locally and survives dashboard refreshes/restarts while the SQLite database is retained. Repeated identical refreshes do not create duplicate entries.")

    st.caption("Current specialists are deterministic evidence modules, not independent LLM agents. True multi-model debate, calibrated forecast probabilities, ETF/exchange netflows and macro-event feeds remain outstanding.")
    feed_rows = market_context.get("feed_status") or []
    if feed_rows:
        with st.expander("Independent market-feed health"):
            st.dataframe(pd.DataFrame(feed_rows), use_container_width=True, hide_index=True)
    ticker = market_context.get("ticker") or {}
    book = market_context.get("orderbook") or {}
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("PERP MARK", f"{float(ticker['mark_price']):,.2f}" if ticker.get("mark_price") else "—")
    m2.metric("PERP FUNDING · 8H", f"{float(ticker['funding_8h']):+.4%}" if ticker.get("funding_8h") is not None else "—")
    m3.metric("BOOK IMBALANCE", f"{float(book['imbalance']):+.1%}" if book.get("imbalance") is not None else "—")
    m4.metric("ETH 1M CANDLES", f"{len(market_context.get('candles') or []):,}")
    m5.metric("BTC 1M CANDLES", f"{len(market_context.get('btc_candles') or []):,}")
    # Cross-venue tape comparison uses identical rolling windows and exchange timestamps.
    spot_futures = market_context.get("spot_futures_alignment") or {}
    st.subheader("Binance cash spot vs USD-M futures · aggressor alignment")
    st.caption("Same ETHUSDT symbol, exchange timestamps and rolling windows. Buy/sell are aggressor-side executed notional, not proof of new position opening.")
    alignment_rows = []
    for window in ("5m", "15m", "60m"):
        item = spot_futures.get(window) or {}
        spot_item = item.get("spot") or {}
        futures_item = item.get("futures") or {}
        alignment_rows.append({
            "Window": window,
            "Spot buy USD": spot_item.get("buy_usd", 0),
            "Spot sell USD": spot_item.get("sell_usd", 0),
            "Spot net USD": spot_item.get("net_usd", 0),
            "Futures buy USD": futures_item.get("buy_usd", 0),
            "Futures sell USD": futures_item.get("sell_usd", 0),
            "Futures net USD": futures_item.get("net_usd", 0),
            "Spot/futures read": item.get("alignment", "UNAVAILABLE"),
            "Spot trades": spot_item.get("trade_count", 0),
            "Futures trades": futures_item.get("trade_count", 0),
        })
    alignment_df = pd.DataFrame(alignment_rows)
    st.dataframe(alignment_df, use_container_width=True, hide_index=True, column_config={
        "Spot buy USD": st.column_config.NumberColumn("Spot buy aggressor", format="$%.0f"),
        "Spot sell USD": st.column_config.NumberColumn("Spot sell aggressor", format="$%.0f"),
        "Spot net USD": st.column_config.NumberColumn("Spot net CVD", format="$%+.0f"),
        "Futures buy USD": st.column_config.NumberColumn("Futures buy aggressor", format="$%.0f"),
        "Futures sell USD": st.column_config.NumberColumn("Futures sell aggressor", format="$%.0f"),
        "Futures net USD": st.column_config.NumberColumn("Futures net CVD", format="$%+.0f"),
    })
    st.caption("ALIGNED_BUYING/ALIGNED_SELLING means spot and futures net aggressor flow have the same sign. DIVERGENCE means opposite signs. Alignment is withheld if either venue's latest trade is older than 2 minutes. Binance public feeds are one-venue samples.")

    liquidation = market_context.get("liquidations") or {}
    st.subheader("Binance USD-M forced-liquidation tape · 60 minutes")
    liq1, liq2, liq3 = st.columns(3)
    liq1.metric("FORCED BUY · SHORTS LIQUIDATED", f"${float(liquidation.get('buy_usd') or 0):,.0f}")
    liq2.metric("FORCED SELL · LONGS LIQUIDATED", f"${float(liquidation.get('sell_usd') or 0):,.0f}")
    liq3.metric("OBSERVED EVENTS", f"{int(liquidation.get('event_count') or 0):,}")
    liquidation_bins = market_context.get("liquidation_bins") or []
    if liquidation_bins:
        st.dataframe(pd.DataFrame(liquidation_bins), use_container_width=True, hide_index=True,
                     column_config={
                         "price_bucket": st.column_config.NumberColumn("ETH price bin", format="$%.0f"),
                         "buy_usd": st.column_config.NumberColumn("Forced-buy notional", format="$%.0f"),
                         "sell_usd": st.column_config.NumberColumn("Forced-sell notional", format="$%.0f"),
                         "event_count": "Events",
                     })
    else:
        st.caption("No Binance ETHUSDT forced-liquidation events retained in the last hour.")
    st.caption("This is Binance USD-M's public ETHUSDT force-order stream, not total-market liquidations or a predictive liquidation heatmap.")
    st.subheader("Controller signal outcome tracking")
    validation = market_context.get("forecast_validation") or {}
    v1, v2, v3 = st.columns(3)
    for column, horizon in zip((v1, v2, v3), ("4h", "12h", "24h")):
        item = validation.get(horizon) or {}
        evaluated = int(item.get("evaluated") or 0)
        directional = int(item.get("directional_signals") or 0)
        rate = item.get("hit_rate")
        column.metric(
            f"{horizon.upper()} OUTCOMES",
            f"{evaluated:,}",
            f"{rate:.1%} directional hit rate · n={directional}" if rate is not None else f"Directional samples: {directional}",
        )
    st.caption("The controller records one snapshot per 5-minute bucket and checks its later price direction after 4h/12h/24h. Hit rates are historical directional checks, not calibrated future probabilities; small samples are unreliable.")

with tab_overview:
    st.subheader("Market snapshot")
    a, b, c = st.columns(3)
    a.metric("Call option volume", fmt_num(df_all.loc[df_all.get("option_type", pd.Series(dtype=str)) == "C", "volume"].sum()) if not df_all.empty else "—")
    b.metric("Put option volume", fmt_num(df_all.loc[df_all.get("option_type", pd.Series(dtype=str)) == "P", "volume"].sum()) if not df_all.empty else "—")
    c.metric("Tracked expiries", f"{df_all['expiry'].nunique():,}" if not df_all.empty else "0")

    st.subheader("Highest traded strikes · last 60 minutes")
    if trade_activity:
        act = pd.DataFrame(trade_activity)
        meta = df_all[["instrument", "strike", "option_side", "expiry", "open_interest", "mark_iv"]].drop_duplicates("instrument") if not df_all.empty else pd.DataFrame()
        if not meta.empty:
            act = act.merge(meta, left_on="instrument", right_on="instrument", how="left")
        act["aggressor_premium_eth"] = act["buy_premium_eth"].fillna(0) + act["sell_premium_eth"].fillna(0)
        act["buy_share_pct"] = (
            act["buy_premium_eth"].fillna(0) /
            act["aggressor_premium_eth"].replace(0, pd.NA) * 100
        )
        display = act.head(12).copy()
        keep = ["instrument", "trade_count", "buy_count", "sell_count", "buy_premium_eth", "sell_premium_eth", "open_interest", "mark_iv"]
        display = display[[x for x in keep if x in display.columns]]
        st.dataframe(display, use_container_width=True, hide_index=True,
                     column_config={
                         "instrument": "Instrument", "trade_count": "Trades",
                         "buy_count": "Buy aggressor", "sell_count": "Sell aggressor",
                         "buy_premium_eth": st.column_config.NumberColumn("Buy premium (ETH)", format="%.4f"),
                         "sell_premium_eth": st.column_config.NumberColumn("Sell premium (ETH)", format="%.4f"),
                         "open_interest": st.column_config.NumberColumn("Current OI", format="%.2f"),
                         "mark_iv": st.column_config.NumberColumn("Mark IV", format="%.2f"),
                     })
        st.caption("Ranking uses recorded trade activity, not inferred position opening/closing. OI and IV shown are latest snapshots.")
    else:
        st.info("Waiting for recorded option trades. The collector stores live trade prints as they arrive.")

    st.subheader("Feed status")
    s1, s2, s3 = st.columns(3)
    s1.metric("Connection", "Connected" if connected else "Disconnected")
    s2.metric("Last market event", status.get("last_event_at") or "Waiting")
    s3.metric("Last instrument refresh", status.get("last_instrument_refresh") or "Waiting")
    if status.get("last_error"):
        st.error(f"Feed error: {status['last_error']}")

with tab_options:
    st.subheader("Expiry-wise options intelligence")
    st.caption("Only contracts currently subscribed and present in the local live snapshot are displayed.")
    if not df_all.empty:
        st.markdown("**Max pain + put/call OI by expiry**")
        pain_rows = max_pain_by_expiry(instruments, spot)
        if pain_rows:
            pain_df = pd.DataFrame(pain_rows)
            st.dataframe(
                pain_df, use_container_width=True, hide_index=True,
                column_config={
                    "expiry": "Expiry", "contracts": "Tracked contracts",
                    "call_oi": st.column_config.NumberColumn("Call OI", format="%.2f"),
                    "put_oi": st.column_config.NumberColumn("Put OI", format="%.2f"),
                    "put_call_oi_ratio": st.column_config.NumberColumn("Put/Call OI", format="%.3f"),
                    "max_pain_strike": st.column_config.NumberColumn("Max pain (tracked)", format="$%.0f"),
                    "distance_pct": st.column_config.NumberColumn("Distance from ETH spot", format="%+.2f%%"),
                    "tracked_oi_payout_index": st.column_config.NumberColumn("Payout index", format="%.2f"),
                },
            )
            st.caption("Max pain minimizes modeled intrinsic payout using only currently tracked contracts and OI weights. It is not dealer positioning, a settlement forecast, or a full-exchange calculation.")
        else:
            st.info("Insufficient positive call/put OI to calculate max pain.")
        gamma_rows = gamma_concentration_by_strike(instruments, spot)
        if gamma_rows:
            st.markdown("**Unsigned gamma concentration · Gamma × OI**")
            gamma_df = pd.DataFrame(gamma_rows)
            st.dataframe(
                gamma_df, use_container_width=True, hide_index=True,
                column_config={
                    "expiry": "Expiry",
                    "strike": st.column_config.NumberColumn("Strike", format="$%.0f"),
                    "call_gamma_oi": st.column_config.NumberColumn("Call γ × OI", format="%.4f"),
                    "put_gamma_oi": st.column_config.NumberColumn("Put γ × OI", format="%.4f"),
                    "total_gamma_oi": st.column_config.NumberColumn("Total γ × OI", format="%.4f"),
                    "distance_pct": st.column_config.NumberColumn("Distance from spot", format="%+.2f%%"),
                },
            )
            st.caption("This ranks unsigned gamma concentration from exchange Greeks and OI. Dealer long/short gamma and net GEX cannot be identified from public OI alone.")
    if not df_all.empty:
        st.subheader("Strike-level positioning clues · last 60m flow + fresh OI/IV")
        flow_rows = rank_strike_flow(instruments, trade_activity, option_history, spot, limit=500)
        if flow_rows:
            inside_rows = [row for row in flow_rows if row.get("distance_pct") is None or abs(row["distance_pct"]) <= STRIKE_BAND_PCT * 100]
            outside_rows = [row for row in flow_rows if row.get("distance_pct") is not None and abs(row["distance_pct"]) > STRIKE_BAND_PCT * 100]
            flow_df = pd.DataFrame(inside_rows)
            if not flow_df.empty:
                st.dataframe(
                    flow_df.drop(columns=["rank_score"]),
                    use_container_width=True, hide_index=True,
                    column_config={
                        "strike": st.column_config.NumberColumn("Strike", format="$%.0f"),
                        "distance_pct": st.column_config.NumberColumn("From spot", format="%+.2f%%"),
                        "buy_aggressor_usd": st.column_config.NumberColumn("Buy aggressor USD", format="$%.0f"),
                        "sell_aggressor_usd": st.column_config.NumberColumn("Sell aggressor USD", format="$%.0f"),
                        "net_aggressor_usd": st.column_config.NumberColumn("Net aggressor USD", format="$%+.0f"),
                        "activity_notional_usd": st.column_config.NumberColumn("Total activity USD", format="$%.0f"),
                        "buy_aggressor_share_pct": st.column_config.NumberColumn("Buy share", format="%.1f%%"),
                        "oi_change_pct": st.column_config.NumberColumn("OI change", format="%+.2f%%"),
                        "iv_change": st.column_config.NumberColumn("IV change", format="%+.2f"),
                    },
                )
            else:
                st.info(f"No ranked contracts currently fall inside the default ±{STRIKE_BAND_PCT * 100:.0f}% spot band.")
            if outside_rows:
                with st.expander(f"Other active strikes outside ±{STRIKE_BAND_PCT * 100:.0f}% ({len(outside_rows)}):"):
                    st.dataframe(pd.DataFrame(outside_rows).drop(columns=["rank_score"]),
                                 use_container_width=True, hide_index=True)
        else:
            st.info("Waiting for sufficient option aggressor activity to rank strikes.")
        st.caption("Ranked by observed aggressor activity and OI/IV observations from the last 60 minutes; the newest OI/IV sample must be no older than 3 minutes. Buy share is the observed aggressor split, not a buyer-versus-writer probability. OI build means both sides may be opening; these labels do not prove who opened, wrote or closed a position.")

    if df_all.empty:
        st.info("Waiting for the first Deribit ticker snapshots.")
    else:
        filter_col, sort_col = st.columns([1.2, 1])
        with filter_col:
            bucket = st.selectbox("Expiry bucket", ["All tracked", "Nearest 1 day", "Nearest 2 days", "Near 7 days", "Weekly", "Monthly"], index=0)
        with sort_col:
            sort_by = st.selectbox("Rank strikes by", ["Strike", "Open interest", "OI increase", "OI decrease", "Net buy premium", "Net sell premium", "Volume", "Mark IV"], index=0)
        view = df_all.copy()
        show_all_strikes = st.checkbox("Show all monitored strikes", value=False, help=f"By default, show strikes within ±{STRIKE_BAND_PCT * 100:.0f}% of the latest ETH index price. All subscribed strikes remain stored.")
        if bucket == "Nearest 1 day":
            view = view[view["days_to_expiry"].between(0, 1, inclusive="both")]
        elif bucket == "Nearest 2 days":
            view = view[view["days_to_expiry"].between(0, 2, inclusive="both")]
        elif bucket == "Near 7 days":
            view = view[view["days_to_expiry"].between(0, 7, inclusive="both")]
        elif bucket == "Weekly":
            view = view[view["expiry_date"].apply(lambda x: bool(x and x.weekday() == 4 and not is_monthly_expiry(x)))]
        elif bucket == "Monthly":
            view = view[view["expiry_date"].apply(is_monthly_expiry)]
        expiry_view = view.copy()
        if spot and not show_all_strikes:
            view = view[view["strike"].between(float(spot) * (1 - STRIKE_BAND_PCT), float(spot) * (1 + STRIKE_BAND_PCT))]
            outside = expiry_view[~expiry_view.index.isin(view.index)]
            with st.expander(f"Other monitored strikes outside ±{STRIKE_BAND_PCT * 100:.0f}% ({len(outside)}):"):
                if outside.empty:
                    st.caption("No outside-band strikes in this expiry bucket.")
                else:
                    st.dataframe(outside[["instrument", "expiry", "option_side", "strike", "open_interest", "volume", "mark_iv"]], use_container_width=True, hide_index=True)
        if view.empty:
            st.warning(f"No contracts in this bucket are currently present inside the default ±{STRIKE_BAND_PCT * 100:.0f}% strike band. Enable all monitored strikes to inspect the rest.")
        else:
            sort_key = {
                "Strike": "strike", "Open interest": "open_interest",
                "OI increase": "oi_change", "OI decrease": "oi_change",
                "Net buy premium": "net_aggressor_premium_eth",
                "Net sell premium": "net_aggressor_premium_eth",
                "Volume": "volume", "Mark IV": "mark_iv",
            }[sort_by]
            if sort_key not in view.columns:
                view[sort_key] = pd.NA
            view = view.sort_values(
                sort_key,
                ascending=(sort_by in ("Strike", "OI decrease", "Net sell premium")),
                na_position="last",
            )
            st.markdown("**Strike distribution · current tracked snapshot**")
            pivot = view.pivot_table(index="strike", columns="option_side", values="open_interest", aggfunc="sum", fill_value=0)
            if not pivot.empty:
                st.bar_chart(pivot, height=230, use_container_width=True)
            cols = ["instrument", "expiry", "days_to_expiry", "option_side", "strike", "mark_price", "mark_iv",
                    "open_interest", "oi_change", "oi_change_pct", "iv_change", "history_samples",
                    "buy_count", "sell_count", "buy_premium_eth", "sell_premium_eth", "net_aggressor_premium_eth",
                    "volume", "best_bid_price", "best_ask_price", "delta", "gamma", "updated_at"]
            out = view[[x for x in cols if x in view.columns]].copy()
            st.dataframe(
                out, use_container_width=True, hide_index=True,
                column_config={
                    "instrument": "Contract", "expiry": "Expiry", "days_to_expiry": "Days",
                    "option_side": "Type", "strike": st.column_config.NumberColumn("Strike", format="%.0f"),
                    "mark_price": st.column_config.NumberColumn("Mark", format="%.6f"),
                    "mark_iv": st.column_config.NumberColumn("IV", format="%.2f"),
                    "open_interest": st.column_config.NumberColumn("OI", format="%.2f"),
                    "oi_change": st.column_config.NumberColumn("OI change", format="%+.2f"),
                    "oi_change_pct": st.column_config.NumberColumn("OI change %", format="%+.2f%%"),
                    "iv_change": st.column_config.NumberColumn("IV change", format="%+.2f"),
                    "buy_premium_eth": st.column_config.NumberColumn("Buy aggressor premium (ETH)", format="%.4f"),
                    "sell_premium_eth": st.column_config.NumberColumn("Sell aggressor premium (ETH)", format="%.4f"),
                    "net_aggressor_premium_eth": st.column_config.NumberColumn("Net aggressor premium (ETH)", format="%+.4f"),
                    "volume": st.column_config.NumberColumn("Volume", format="%.2f"),
                    "best_bid_price": "Bid", "best_ask_price": "Ask", "delta": "Delta", "gamma": "Gamma",
                    "updated_at": "Updated (UTC)",
                }
            )
            st.caption("OI/IV changes use at least two observations in the last 60 minutes, with the newest observation no older than 3 minutes. Buy/sell premium is executed option premium by aggressor side over the last 60 minutes; positive/negative OI change does not identify buyer versus writer. These combined fields are flow clues, not proof of opening or closing intent.")

with tab_flow:
    st.subheader("Live options trade tape")
    st.caption("Deribit trade direction is aggressor side. It does not identify whether a trade opened or closed a position.")
    if recent_trades:
        tape = pd.DataFrame(recent_trades)
        if not df_all.empty:
            meta = df_all[["instrument", "strike", "option_side", "expiry"]].drop_duplicates("instrument")
            tape = tape.merge(meta, on="instrument", how="left")
        tape["aggressor"] = tape["direction"].fillna("unknown").str.upper()
        tape["premium_eth"] = pd.to_numeric(tape["amount"], errors="coerce") * pd.to_numeric(tape["price"], errors="coerce")
        tape["trade_time_utc"] = pd.to_datetime(tape["trade_timestamp"], unit="ms", utc=True, errors="coerce")
        cols = ["trade_time_utc", "instrument", "aggressor", "price", "amount", "premium_eth", "usd_size", "iv"]
        tape = tape[[x for x in cols if x in tape.columns]]
        st.dataframe(tape, use_container_width=True, hide_index=True,
                     column_config={
                         "trade_time_utc": st.column_config.DatetimeColumn("Trade time (UTC)", format="HH:mm:ss"),
                         "instrument": "Contract", "aggressor": "Aggressor", "price": "Option price",
                         "amount": "Amount", "premium_eth": st.column_config.NumberColumn("Premium (ETH)", format="%.5f"),
                         "usd_size": st.column_config.NumberColumn("Est. notional (USD)", format="$%.0f"),
                         "iv": st.column_config.NumberColumn("Trade IV", format="%.2f"),
                     })
    else:
        st.info("No trade prints have been recorded yet.")
    if trade_activity:
        st.subheader("Aggressor activity by contract · last 60 minutes")
        st.dataframe(pd.DataFrame(trade_activity), use_container_width=True, hide_index=True)
    st.warning("Do not label buy aggressor as long-call opening or sell aggressor as call writing. Position opening/closing requires additional OI history and careful inference.")

with tab_vol:
    st.subheader("Implied volatility monitor")
    if df_all.empty:
        st.info("Waiting for option IV snapshots.")
    else:
        iv_df = df_all.dropna(subset=["mark_iv"]).copy()
        if iv_df.empty:
            st.info("Mark IV has not arrived in the current ticker snapshots.")
        else:
            calls = iv_df[iv_df["option_type"] == "C"]["mark_iv"].dropna()
            puts = iv_df[iv_df["option_type"] == "P"]["mark_iv"].dropna()
            v1, v2, v3 = st.columns(3)
            v1.metric("Average call mark IV", f"{calls.mean():.2f}" if not calls.empty else "—")
            v2.metric("Average put mark IV", f"{puts.mean():.2f}" if not puts.empty else "—")
            v3.metric("Put minus call IV", f"{puts.mean()-calls.mean():+.2f}" if not calls.empty and not puts.empty else "—")
            st.caption("These simple averages are broad context only. The table below uses the nearest available option deltas for an approximate ATM IV term structure and 25-delta risk reversal.")
            surface_rows = volatility_surface_by_expiry(instruments)
            if surface_rows:
                surface_df = pd.DataFrame(surface_rows)
                st.markdown("**Delta-matched IV term structure + 25-delta skew**")
                st.dataframe(
                    surface_df, use_container_width=True, hide_index=True,
                    column_config={
                        "expiry": "Expiry",
                        "atm_call_iv": st.column_config.NumberColumn("ATM call IV", format="%.2f"),
                        "atm_put_iv": st.column_config.NumberColumn("ATM put IV", format="%.2f"),
                        "atm_iv": st.column_config.NumberColumn("ATM IV estimate", format="%.2f"),
                        "call_25d_iv": st.column_config.NumberColumn("25Δ call IV", format="%.2f"),
                        "put_25d_iv": st.column_config.NumberColumn("25Δ put IV", format="%.2f"),
                        "risk_reversal_25d": st.column_config.NumberColumn("25Δ RR (call-put)", format="%+.2f"),
                        "contracts_used": "Contracts",
                    },
                )
                st.caption("Risk reversal = 25Δ call IV minus 25Δ put IV. Values use the nearest available delta within ±0.15 and are estimates from the subscribed chain.")
            else:
                st.info("Delta-matched IV surface is unavailable until both sides have usable Greeks and IV.")
            iv_view = iv_df[["instrument", "expiry", "strike", "option_side", "mark_iv", "mark_price", "open_interest", "updated_at"]].sort_values(["expiry", "strike"])
            st.dataframe(iv_view, use_container_width=True, hide_index=True)
            st.info("IV squeeze detection needs a time-series baseline. The current database stores the latest ticker snapshot, not a historical IV series. We will not call a one-off low IV reading a squeeze.")

with tab_tech:
    st.subheader("Technical chart + multi-timeframe confluence")
    from monitor.market_intelligence import technical_snapshot
    tech = technical_snapshot(market_context)
    candles = sorted(market_context.get("candles") or [], key=lambda x: x.get("tick_ms") or 0)
    if candles:
        chart = pd.DataFrame(candles)
        chart["time_utc"] = pd.to_datetime(chart["tick_ms"], unit="ms", utc=True, errors="coerce")
        chart = chart.dropna(subset=["time_utc", "close"]).tail(720).set_index("time_utc")
        st.line_chart(chart[["close"]], height=280, use_container_width=True)
        st.caption("ETH-PERPETUAL · Deribit 1-minute candles · latest 12 hours shown when available · UTC")
    else:
        st.warning("Waiting for Deribit ETH perpetual OHLC candles.")
    vwap = tech.get("vwap_24h")
    latest = tech.get("latest_close")
    c1, c2, c3 = st.columns(3)
    c1.metric("LATEST PERP CLOSE", f"{latest:,.2f}" if latest is not None else "—")
    c2.metric("24H VOLUME-WEIGHTED VWAP", f"{vwap:,.2f}" if vwap is not None else "—")
    c3.metric("CANDLES RETAINED · 1M", f'{tech.get("candle_count_1m", 0):,}')
    support = tech.get("support_levels") or []
    resistance = tech.get("resistance_levels") or []
    l1, l2 = st.columns(2)
    l1.metric("NEAREST 15M SWING SUPPORT", f"{support[0]:,.2f}" if support else "—")
    l2.metric("NEAREST 15M SWING RESISTANCE", f"{resistance[0]:,.2f}" if resistance else "—")
    frames = tech.get("timeframes") or []
    if frames:
        st.markdown("**Multi-timeframe trend and momentum**")
        frame_df = pd.DataFrame(frames)
        st.dataframe(frame_df, use_container_width=True, hide_index=True,
                     column_config={
                         "timeframe": "Timeframe", "status": "Data status",
                         "candles": "Candles", "ema20": st.column_config.NumberColumn("EMA 20", format="%.2f"),
                         "ema50": st.column_config.NumberColumn("EMA 50", format="%.2f"),
                         "rsi14": st.column_config.NumberColumn("RSI 14", format="%.1f"),
                         "bias": "Trend read", "score": st.column_config.NumberColumn("Rule score", format="%.2f"),
                     })
    technical_report = next((x for x in intelligence["reports"] if x.get("agent") == "Technical analysis"), None)
    if technical_report:
        st.markdown("**Technical specialist assessment**")
        st.write(technical_report["bias"] + " · " + technical_report["status"])
        for item in technical_report["evidence"]:
            st.write("• " + item)
        for item in technical_report["limitations"]:
            st.caption("Limit: " + item)
    st.warning("This is a descriptive indicator stack, not a validated price forecast. Support/resistance, exchange-wide volume, liquidation clusters and calibrated breakout probabilities are still outstanding.")

with tab_alerts:
    left, right = st.columns([1.5, 1])
    with left:
        st.subheader("Recent event alerts")
        if alerts:
            adf = pd.DataFrame(alerts)
            cols = [x for x in ["created_at", "severity", "event_type", "instrument", "message"] if x in adf.columns]
            st.dataframe(adf[cols], use_container_width=True, hide_index=True)
        else:
            st.info("No alerts yet. Alerts appear when live market events cross configured thresholds.")
    with right:
        st.subheader("Collector health")
        st.write("**Last event:**", status.get("last_event_at") or "Waiting")
        st.write("**Last error:**", status.get("last_error") or "None")
        st.write("**Last instrument refresh:**", status.get("last_instrument_refresh") or "Waiting")
        st.write("**Database:**", DB_PATH)
        st.write("**Mode:** Public Deribit market data")

with st.expander("Signal definitions and limitations"):
    st.markdown("""
- **Buy/sell aggressor:** Deribit's reported aggressor side on an executed trade. It is not proof of opening or closing.
- **Open interest:** Outstanding contracts. OI alone cannot distinguish long accumulation from short accumulation.
- **Positioning classification:** Requires trade aggressor, trade price versus contemporaneous bid/ask, IV response and subsequent OI changes. The current collector does not persist enough OI history to make that classification reliably yet.
- **IV squeeze:** Requires a historical, comparable IV baseline. A single IV snapshot is insufficient.
- **Gamma exposure:** Public option Greeks are available, but dealer inventory and dealer GEX are not directly observable.
- **Technical confluence:** Will remain unscored until synchronized ETH OHLC history is connected.
- **Alerts:** Event prompts for investigation, not guaranteed signals or trade recommendations.
""")

st.caption("ETH only · Deribit public market data · No order execution · All timestamps UTC unless stated")

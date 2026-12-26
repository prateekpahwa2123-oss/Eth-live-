import os
import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh
from monitor.store import Store
from monitor.config import DB_PATH, ALERTS_LIMIT
from monitor.worker import start_worker

@st.cache_resource
def launch_collector():
    return start_worker()

launch_collector()

st.set_page_config(page_title="ETH Deribit Monitor", page_icon="📈", layout="centered")
st.markdown("""
<style>
.block-container {padding-top: 1.0rem; padding-bottom: 2rem; max-width: 1100px;}
[data-testid="stMetric"] {padding: .65rem .7rem; border: 1px solid rgba(128,128,128,.22); border-radius: 12px;}
[data-testid="stDataFrame"] {width: 100%; overflow-x: auto;}
h1 {font-size: clamp(1.45rem, 5vw, 2.2rem) !important;}
h2, h3 {font-size: clamp(1.1rem, 4vw, 1.45rem) !important;}
@media (max-width: 640px) {
  .block-container {padding-left: .8rem; padding-right: .8rem;}
  [data-testid="stMetric"] {padding: .5rem;}
  [data-testid="stMetricLabel"] {font-size: .78rem;}
  [data-testid="stMetricValue"] {font-size: 1.15rem;}
  [data-testid="stDataFrame"] {font-size: .8rem;}
}
</style>
""", unsafe_allow_html=True)
st.title("ETH Deribit Monitor")
st.caption("Live public market data · event-driven alerts")

st_autorefresh(interval=3000, key="refresh")
store = Store(DB_PATH)
status = store.get_status()
summary = store.get_summary()
alerts = store.get_alerts(ALERTS_LIMIT)
instruments = store.get_instruments()

c1, c2, c3, c4 = st.columns(4)
c1.metric("Connection", "Connected" if status.get("connected") else "Disconnected")
c2.metric("ETH index", f"${summary.get('underlying_price') or 0:,.2f}" if summary.get("underlying_price") else "—")
c3.metric("Tracked options", f"{summary.get('tracked_count', 0):,}")
c4.metric("Alerts (recent)", f"{len(alerts):,}")

st.subheader("Market read")
bias = summary.get("bias", "WAITING FOR DATA")
st.markdown(f"### {bias}")
st.caption(summary.get("bias_reason", "Waiting for enough live trade and ticker events to form a read."))

left, right = st.columns([1.4, 1])
with left:
    st.subheader("Recent event alerts")
    if alerts:
        df = pd.DataFrame(alerts)
        cols = [c for c in ["created_at", "severity", "event_type", "instrument", "message"] if c in df.columns]
        st.dataframe(df[cols], use_container_width=True, hide_index=True)
    else:
        st.info("No alerts yet. Alerts appear when live market events cross the configured thresholds.")
with right:
    st.subheader("Feed health")
    st.write("**Last event:**", status.get("last_event_at") or "Waiting")
    st.write("**Last error:**", status.get("last_error") or "None")
    st.write("**Last instrument refresh:**", status.get("last_instrument_refresh") or "Waiting")
    st.write("**Mode:**", "Public market data only")
    st.caption("A disconnect or stale feed is shown here; alerts are not generated from stale data.")

st.subheader("Options chain")
if instruments:
    df = pd.DataFrame(instruments)
    preferred = ["instrument", "expiry", "strike", "option_type", "mark_price", "mark_iv", "open_interest",
                 "volume", "best_bid_price", "best_ask_price", "delta", "gamma", "underlying_price", "updated_at"]
    df = df[[c for c in preferred if c in df.columns]]
    st.dataframe(df, use_container_width=True, hide_index=True)
else:
    st.info("Waiting for the first instrument/ticker snapshots.")

with st.expander("How to interpret this dashboard"):
    st.markdown("""
- **Trade direction** is the aggressor side reported by Deribit. It does not prove whether a trade opened or closed a position.
- **Call/put accumulation or writing** is an inference from aggressor direction, trade price relative to bid/ask, volume and subsequent open-interest changes.
- **Open interest** is not itself a buy/sell indicator. Each matched trade has both a buyer and seller.
- **Dealer gamma** is not directly observable from public exchange data. This starter does not claim to know dealer inventory.
- Alerts are prompts to investigate, not trade recommendations or guaranteed breakout signals.
""")
st.caption("ETH only · Deribit · Dashboard alerts only · No order execution")

import os

WS_URL = os.getenv("DERIBIT_WS_URL", "wss://www.deribit.com/ws/api/v2")
CURRENCY = "ETH"
DB_PATH = os.getenv("DB_PATH", "data/monitor.sqlite")
MAX_EXPIRIES = int(os.getenv("MAX_EXPIRIES", "8"))
STRIKE_BAND_PCT = float(os.getenv("STRIKE_BAND_PCT", "0.35"))
REFRESH_SECONDS = int(os.getenv("INSTRUMENT_REFRESH_SECONDS", "900"))
ALERTS_LIMIT = int(os.getenv("ALERTS_LIMIT", "40"))
MIN_TRADE_USD = float(os.getenv("MIN_TRADE_USD", "25000"))
OI_CHANGE_PCT = float(os.getenv("OI_CHANGE_PCT", "3.0"))
IV_CHANGE_POINTS = float(os.getenv("IV_CHANGE_POINTS", "2.0"))
VOLUME_SPIKE_MULTIPLE = float(os.getenv("VOLUME_SPIKE_MULTIPLE", "2.5"))

import os
from dotenv import load_dotenv

load_dotenv()

# ── Telegram ──────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "")

# ── Deriv ─────────────────────────────────────────────────
DERIV_APP_ID     = os.getenv("DERIV_APP_ID", "114791")
DERIV_API_TOKEN  = os.getenv("DERIV_API_TOKEN", "")
DERIV_WS_URL     = f"wss://ws.derivws.com/websockets/v3?app_id={DERIV_APP_ID}"

# ── Simbol & Timeframe ────────────────────────────────────
SYMBOLS          = ["frxXAUUSD"]
GRANULARITY      = int(os.getenv("GRANULARITY",     "300"))   # M5  — entry timeframe
HTF_GRANULARITY  = int(os.getenv("HTF_GRANULARITY", "900"))   # M15 — trend timeframe
CANDLE_COUNT     = int(os.getenv("CANDLE_COUNT",    "200"))
HTF_CANDLE_COUNT = int(os.getenv("HTF_CANDLE_COUNT","100"))
MIN_CANDLES      = int(os.getenv("MIN_CANDLES",     "30"))

# ── Fibonacci Levels ──────────────────────────────────────
FIB_LEVELS = {
    "0.0":   0.0,
    "23.6":  0.236,
    "38.2":  0.382,
    "50.0":  0.500,
    "61.8":  0.618,
    "78.6":  0.786,
    "100.0": 1.0,
    "-27.0": -0.27,
}

# ── Strategi Scalping ─────────────────────────────────────
# Entry: Golden Zone 61.8%–78.6% | TP: 0% (Swing High/Low) | SL: 100% (swing extreme)
ENTRY_FIB_LEVEL      = 0.618   # Entry di tepi atas golden zone
TP_FIB_LEVEL         = 0.0     # TP di 0% = swing high (BUY) / swing low (SELL)
SL_FIB_LOW           = 1.0     # SL di swing extremity (level 100%)
SL_FIB_HIGH          = 0.786   # Batas bawah golden zone
ENTRY_ZONE_TOLERANCE = float(os.getenv("ENTRY_ZONE_TOLERANCE", "0.002"))
PIVOT_LOOKBACK       = 5
SIGNAL_COOLDOWN      = 0

# ── Nama tampilan simbol ──────────────────────────────────
SYMBOL_DISPLAY = {
    "frxXAUUSD": "XAU/USD (Gold)",
}

TIMEFRAME_DISPLAY = {
    60:   "M1",
    300:  "M5",
    900:  "M15",
    3600: "H1",
}

# ── Mini App (Telegram Web App) ────────────────────────────
# Priority:
# 1. WEB_APP_URL env var (manual override / production secret)
# 2. First .replit.app domain found in REPLIT_DOMAINS (production auto-detect)
# 3. First domain in REPLIT_DOMAINS (dev fallback)
def _resolve_web_app_url() -> str:
    explicit = os.getenv("WEB_APP_URL", "")
    if explicit:
        return explicit

    raw = os.getenv("REPLIT_DOMAINS", "")
    if not raw:
        return ""

    domains = [d.strip() for d in raw.split(",") if d.strip()]

    # Prefer .replit.app (production domain)
    for d in domains:
        if d.endswith(".replit.app"):
            return f"https://{d}"

    # Fallback: first domain available (dev)
    return f"https://{domains[0]}" if domains else ""

WEB_APP_URL = _resolve_web_app_url()

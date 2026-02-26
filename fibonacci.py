import numpy as np
import pandas as pd
from config import (
    FIB_LEVELS, PIVOT_LOOKBACK, ENTRY_ZONE_TOLERANCE
)


# ──────────────────────────────────────────────────────────────
# HTF TREND ANALYSIS  (M15 / H1)
# ──────────────────────────────────────────────────────────────

def analyze_htf_trend(df: pd.DataFrame) -> dict:
    """
    Comprehensive Higher-Timeframe trend analysis.
    Returns a rich dict with trend direction, strength, EMA values, etc.
    """
    if df is None or len(df) < 20:
        return {"trend": "sideways", "strength": 0, "ema21": None, "ema50": None, "ema200": None}

    closes = df["close"]

    ema21  = float(closes.ewm(span=21,  adjust=False).mean().iloc[-1])
    ema50  = float(closes.ewm(span=50,  adjust=False).mean().iloc[-1])
    ema200 = float(closes.ewm(span=min(200, len(df)), adjust=False).mean().iloc[-1])

    current = float(closes.iloc[-1])

    # Trend scoring system
    score = 0

    # EMA alignment
    if ema21 > ema50:   score += 2
    elif ema21 < ema50: score -= 2

    if ema50 > ema200:   score += 1
    elif ema50 < ema200: score -= 1

    if current > ema21:  score += 1
    elif current < ema21: score -= 1

    # Higher-highs / lower-lows on recent candles
    recent = df.tail(20)
    ph_idx = find_pivot_highs(recent, lookback=3)
    pl_idx = find_pivot_lows(recent,  lookback=3)

    if len(ph_idx) >= 2 and len(pl_idx) >= 2:
        hh = recent["high"].iloc[ph_idx[-1]] > recent["high"].iloc[ph_idx[-2]]
        hl = recent["low"].iloc[pl_idx[-1]]  > recent["low"].iloc[pl_idx[-2]]
        lh = recent["high"].iloc[ph_idx[-1]] < recent["high"].iloc[ph_idx[-2]]
        ll = recent["low"].iloc[pl_idx[-1]]  < recent["low"].iloc[pl_idx[-2]]

        if hh and hl: score += 2
        elif lh and ll: score -= 2
        elif hh: score += 1
        elif ll: score -= 1

    # Slope of EMA50 over last 5 bars
    ema50_series = closes.ewm(span=50, adjust=False).mean()
    if len(ema50_series) >= 5:
        slope = float(ema50_series.iloc[-1] - ema50_series.iloc[-5])
        if slope > 0:   score += 1
        elif slope < 0: score -= 1

    # Determine trend & strength (0-100)
    max_score = 7
    strength  = int(min(abs(score) / max_score * 100, 100))

    if score >= 2:
        trend = "up"
    elif score <= -2:
        trend = "down"
    else:
        trend = "sideways"

    return {
        "trend":    trend,
        "strength": strength,
        "score":    score,
        "ema21":    float(round(ema21, 5)),
        "ema50":    float(round(ema50, 5)),
        "ema200":   float(round(ema200, 5)),
        "current":  float(round(current, 5)),
    }


# ──────────────────────────────────────────────────────────────
# ROLLING SWING FALLBACK  (always returns something)
# ──────────────────────────────────────────────────────────────

def get_rolling_swing(df: pd.DataFrame, trend: str, window: int = 20) -> tuple:
    """
    Fast fallback: use the highest high and lowest low of the last N candles
    as swing points.  No pivot confirmation needed — updates every candle.
    Used when pivot-based detection hasn't found anything recent.
    """
    try:
        recent     = df.tail(window)
        swing_high = float(recent["high"].max())
        swing_low  = float(recent["low"].min())

        if swing_high <= swing_low:
            return None, None, None, None
        if (swing_high - swing_low) < swing_low * 0.0005:
            return None, None, None, None

        # Use relative positions within the window slice (avoids index issues)
        h_pos = int(recent["high"].values.argmax())
        l_pos = int(recent["low"].values.argmin())

        return swing_high, swing_low, h_pos, l_pos
    except Exception:
        return None, None, None, None


# ──────────────────────────────────────────────────────────────
# CURRENT FIB ANALYSIS  (always-on — for chart display)
# ──────────────────────────────────────────────────────────────

def get_current_fib_analysis(df: pd.DataFrame, htf_trend: str = None) -> dict | None:
    """
    Always return the latest Fibonacci analysis (swing + levels) regardless
    of whether price is in the entry zone.  Used to keep chart lines visible
    at all times, not just when a signal is active.

    ANTI-STUCK: Uses a 3-tier swing detection strategy:
    1. Fast pivot (lookback=2)  — most responsive, updates within 2 candles
    2. Standard pivot (lookback=5) — accurate, used as fallback
    3. Rolling 20-candle high/low — ultimate fallback, ALWAYS returns something

    Strategy: Entry at 61.8-78.6% Golden Zone, TP at 0% (Swing High/Low), SL at 100%.
    """
    if len(df) < 15:
        return None

    trend = htf_trend if htf_trend in ("up", "down") else detect_trend(df)
    if trend == "sideways":
        trend = detect_trend(df)
    if trend == "sideways":
        trend = "up"

    # Tier 1: Fast pivot (lookback=2) — updates every 2 candles
    swing_high, swing_low, idx_h, idx_l = _get_last_swing_lookback(df, trend, lookback=2)

    # Tier 2: Standard pivot (lookback=5) — falls back if fast finds nothing
    if swing_high is None:
        swing_high, swing_low, idx_h, idx_l = get_last_swing(df, trend)

    # Tier 3: Rolling window — NEVER returns stuck/None, always updates with market
    if swing_high is None:
        swing_high, swing_low, idx_h, idx_l = get_rolling_swing(df, trend, window=20)

    if swing_high is None:
        return None

    fib_levels  = calculate_fib_levels(swing_high, swing_low, trend)
    current     = float(df["close"].iloc[-1])
    last_low    = float(df["low"].iloc[-1])
    last_high   = float(df["high"].iloc[-1])

    entry_price = fib_levels["61.8"]
    tolerance   = entry_price * ENTRY_ZONE_TOLERANCE

    if trend == "up":
        zone_entry = fib_levels["61.8"]
        zone_deep  = fib_levels["78.6"]
        near_entry = bool(
            last_low  <= zone_entry + tolerance * 2
            and current >= zone_deep - tolerance * 4
        )
    else:
        zone_entry = fib_levels["61.8"]
        zone_deep  = fib_levels["78.6"]
        near_entry = bool(
            last_high >= zone_entry - tolerance * 2
            and current <= zone_deep + tolerance * 4
        )

    return {
        "trend":      trend,
        "swing_high": float(round(swing_high, 5)),
        "swing_low":  float(round(swing_low, 5)),
        "fib_levels": {k: float(round(v, 5)) for k, v in fib_levels.items()},
        "near_entry": near_entry,
        "entry":      float(round(entry_price, 5)),
        "tp":         float(round(fib_levels["0.0"], 5)),
        "sl":         float(round(fib_levels["100.0"], 5)),
    }


# ──────────────────────────────────────────────────────────────
# PIVOT HIGH / LOW
# ──────────────────────────────────────────────────────────────

def find_pivot_highs(df: pd.DataFrame, lookback: int = PIVOT_LOOKBACK) -> list:
    pivots = []
    highs  = df["high"].values
    for i in range(lookback, len(highs) - lookback):
        window = highs[i - lookback: i + lookback + 1]
        if highs[i] == max(window):
            pivots.append(i)
    return pivots


def find_pivot_lows(df: pd.DataFrame, lookback: int = PIVOT_LOOKBACK) -> list:
    pivots = []
    lows   = df["low"].values
    for i in range(lookback, len(lows) - lookback):
        window = lows[i - lookback: i + lookback + 1]
        if lows[i] == min(window):
            pivots.append(i)
    return pivots


# ──────────────────────────────────────────────────────────────
# TREND DETECTION  (M5 / fallback)
# ──────────────────────────────────────────────────────────────

def detect_trend(df: pd.DataFrame, lookback: int = 20) -> str:
    """
    Detect trend via higher-high/lower-low structure + EMA crossover.
    """
    recent  = df.tail(lookback)
    pivot_h = find_pivot_highs(recent, lookback=3)
    pivot_l = find_pivot_lows(recent,  lookback=3)

    if len(pivot_h) >= 2 and len(pivot_l) >= 2:
        ph1, ph2 = pivot_h[-2], pivot_h[-1]
        pl1, pl2 = pivot_l[-2], pivot_l[-1]

        higher_highs = recent["high"].iloc[ph2] > recent["high"].iloc[ph1]
        higher_lows  = recent["low"].iloc[pl2]  > recent["low"].iloc[pl1]
        lower_highs  = recent["high"].iloc[ph2] < recent["high"].iloc[ph1]
        lower_lows   = recent["low"].iloc[pl2]  < recent["low"].iloc[pl1]

        if higher_highs and higher_lows:
            return "up"
        elif lower_highs and lower_lows:
            return "down"

    ema_fast = recent["close"].ewm(span=8).mean().iloc[-1]
    ema_slow = recent["close"].ewm(span=21).mean().iloc[-1]

    if ema_fast > ema_slow * 1.0005:
        return "up"
    elif ema_fast < ema_slow * 0.9995:
        return "down"
    return "sideways"


# ──────────────────────────────────────────────────────────────
# FIBONACCI LEVELS
# ──────────────────────────────────────────────────────────────

def calculate_fib_levels(swing_high: float, swing_low: float, trend: str) -> dict:
    diff   = swing_high - swing_low
    levels = {}

    if trend == "up":
        for name, ratio in FIB_LEVELS.items():
            levels[name] = swing_high - (diff * ratio)
    else:
        for name, ratio in FIB_LEVELS.items():
            levels[name] = swing_low + (diff * ratio)

    return levels


# ──────────────────────────────────────────────────────────────
# SWING DETECTION  (with temporal order enforcement)
# ──────────────────────────────────────────────────────────────

def _get_last_swing_lookback(df: pd.DataFrame, trend: str, lookback: int) -> tuple:
    """
    Same as get_last_swing but with configurable lookback.
    Used by get_current_fib_analysis for faster (smaller lookback) swing detection.
    """
    pivot_h_idx = find_pivot_highs(df, lookback=lookback)
    pivot_l_idx = find_pivot_lows(df,  lookback=lookback)

    if not pivot_h_idx or not pivot_l_idx:
        return None, None, None, None

    if trend == "up":
        for hi in reversed(pivot_h_idx):
            valid_lows = [li for li in pivot_l_idx if li < hi]
            if not valid_lows:
                continue
            li = valid_lows[-1]
            swing_high = df["high"].iloc[hi]
            swing_low  = df["low"].iloc[li]
            if swing_high <= swing_low:
                continue
            if (swing_high - swing_low) < swing_low * 0.001:
                continue
            return swing_high, swing_low, hi, li
    else:
        for li in reversed(pivot_l_idx):
            valid_highs = [hi for hi in pivot_h_idx if hi < li]
            if not valid_highs:
                continue
            hi = valid_highs[-1]
            swing_high = df["high"].iloc[hi]
            swing_low  = df["low"].iloc[li]
            if swing_high <= swing_low:
                continue
            if (swing_high - swing_low) < swing_low * 0.001:
                continue
            return swing_high, swing_low, hi, li

    return None, None, None, None


def get_last_swing(df: pd.DataFrame, trend: str) -> tuple:
    """
    Find the most recent valid swing pair with correct temporal order:
    - UPTREND  (BUY)  : swing_low must occur BEFORE swing_high
                        (price rose from low → high, now retracing to 61.8-78.6%)
    - DOWNTREND (SELL): swing_high must occur BEFORE swing_low
                        (price fell from high → low, now bouncing to 61.8-78.6%)
    """
    pivot_h_idx = find_pivot_highs(df, lookback=PIVOT_LOOKBACK)
    pivot_l_idx = find_pivot_lows(df,  lookback=PIVOT_LOOKBACK)

    if not pivot_h_idx or not pivot_l_idx:
        return None, None, None, None

    if trend == "up":
        # Need: low BEFORE high  →  low index < high index
        # Search from newest high backwards
        for hi in reversed(pivot_h_idx):
            # Find the most recent low that came BEFORE this high
            valid_lows = [li for li in pivot_l_idx if li < hi]
            if not valid_lows:
                continue
            li = valid_lows[-1]   # last low before this high

            swing_high = df["high"].iloc[hi]
            swing_low  = df["low"].iloc[li]

            if swing_high <= swing_low:
                continue

            # Sanity: the swing must be meaningful (not micro noise)
            diff = swing_high - swing_low
            if diff < swing_low * 0.001:   # less than 0.1% range
                continue

            return swing_high, swing_low, hi, li

    else:  # downtrend
        # Need: high BEFORE low  →  high index < low index
        # Search from newest low backwards
        for li in reversed(pivot_l_idx):
            # Find the most recent high that came BEFORE this low
            valid_highs = [hi for hi in pivot_h_idx if hi < li]
            if not valid_highs:
                continue
            hi = valid_highs[-1]   # last high before this low

            swing_high = df["high"].iloc[hi]
            swing_low  = df["low"].iloc[li]

            if swing_high <= swing_low:
                continue

            diff = swing_high - swing_low
            if diff < swing_low * 0.001:
                continue

            return swing_high, swing_low, hi, li

    return None, None, None, None


# ──────────────────────────────────────────────────────────────
# ENTRY SIGNAL  (M5 — filtered by HTF trend)
# ──────────────────────────────────────────────────────────────

def check_entry_signal(df: pd.DataFrame, htf_trend: str = None) -> dict | None:
    """
    Check for Fibonacci scalping entry signal on M5.

    STRUKTUR ENTRY (Strategi YouTube untuk Pemula):
    ═══════════════════════════════════════════════
    BUY  Setup:
      1. Trend bullish (M15 konfirmasi)
      2. Harga RETRACE turun ke zona 61.8%–78.6% (Golden Zone)
      3. Candle REJECTION muncul (wick menyentuh zona, close BULLISH)
      4. Entry BUY → TP ke 0% (Swing High — harga previous extreme)

    SELL Setup:
      1. Trend bearish (M15 konfirmasi)
      2. Harga RETRACE naik ke zona 61.8%–78.6% (Golden Zone)
      3. Candle REJECTION muncul (wick menyentuh zona, close BEARISH)
      4. Entry SELL → TP ke 0% (Swing Low — harga previous extreme)

    SL: Di luar zona (level 100% = swing extremity)

    htf_trend: 'up', 'down', atau None (M5 detection digunakan sebagai fallback)
    """
    if len(df) < 30:
        return None

    # ── TREND DIRECTION ─────────────────────────────────────────
    # HTF adalah penentu utama. Jika HTF jelas (up/down), pakai langsung.
    if htf_trend and htf_trend in ("up", "down"):
        effective_trend = htf_trend
    else:
        effective_trend = detect_trend(df)
        if effective_trend == "sideways":
            return None

    swing_high, swing_low, idx_h, idx_l = get_last_swing(df, effective_trend)
    if swing_high is None:
        return None

    fib_levels    = calculate_fib_levels(swing_high, swing_low, effective_trend)
    current_close = float(df["close"].iloc[-1])
    current_open  = float(df["open"].iloc[-1])
    current_high  = float(df["high"].iloc[-1])
    current_low   = float(df["low"].iloc[-1])

    # ── ENTRY ZONE: 61.8% – 78.6% (Golden Zone) ────────────────
    # Ini adalah zona retrace favorit — harga sering memantul dari sini.
    # Entry price ditampilkan di level 61.8% (tepi atas zona untuk BUY)
    entry_price = fib_levels["61.8"]   # Level entry utama (tepi zona)
    tp_price    = fib_levels["0.0"]    # TP di 0% (swing high untuk BUY / swing low untuk SELL)
    sl_price    = fib_levels["100.0"]  # SL di swing extremity (100%)

    tolerance   = entry_price * ENTRY_ZONE_TOLERANCE

    # ── ENTRY DETECTION ─────────────────────────────────────────
    # BUY (uptrend): Dalam uptrend, Fibonacci diukur dari HIGH (0%) ke LOW (100%)
    #   - 61.8% level (harga) LEBIH TINGGI dari 78.6% level
    #   - Harga retrace TURUN ke zona 61.8-78.6%
    #   - Wick (low) menyentuh zona → close BULLISH = rejection/pantul ke atas
    #
    # SELL (downtrend): Fibonacci diukur dari LOW (0%) ke HIGH (100%)
    #   - 61.8% level (harga) LEBIH RENDAH dari 78.6% level
    #   - Harga retrace NAIK ke zona 61.8-78.6%
    #   - Wick (high) menyentuh zona → close BEARISH = rejection/tekan ke bawah

    if effective_trend == "up":
        # Uptrend: zone_top > zone_bottom (price-wise)
        zone_top    = fib_levels["61.8"]   # batas atas zona (harga lebih tinggi)
        zone_bottom = fib_levels["78.6"]   # batas bawah zona (harga lebih rendah)

        # Wick (low) harus menyentuh atau masuk zona 61.8-78.6%
        zone_touched     = current_low <= zone_top + tolerance
        # Tidak terlalu dalam melampaui zona (masih ada potensi pantul)
        not_crashed      = current_low >= zone_bottom - tolerance * 3
        # Konfirmasi: candle tutup bullish (pembeli mengambil alih)
        candle_confirms  = current_close > current_open
        # Close tidak terlalu jauh di bawah zona
        close_acceptable = current_close >= zone_bottom - tolerance * 4

        in_signal = zone_touched and not_crashed and candle_confirms and close_acceptable
    else:
        # Downtrend: zone_top > zone_bottom (price-wise, but reversed)
        zone_top    = fib_levels["78.6"]   # batas atas zona (harga lebih tinggi)
        zone_bottom = fib_levels["61.8"]   # batas bawah zona (harga lebih rendah)

        # Wick (high) harus menyentuh atau masuk zona 61.8-78.6%
        zone_touched     = current_high >= zone_bottom - tolerance
        # Tidak terlalu dalam melampaui zona (masih ada potensi tekan)
        not_spiked       = current_high <= zone_top + tolerance * 3
        # Konfirmasi: candle tutup bearish (penjual mengambil alih)
        candle_confirms  = current_close < current_open
        # Close tidak terlalu jauh di atas zona
        close_acceptable = current_close <= zone_top + tolerance * 4

        in_signal = zone_touched and not_spiked and candle_confirms and close_acceptable

    if not in_signal:
        return None

    # Sanity check: TP harus di sisi yang benar dari entry
    if effective_trend == "up" and tp_price <= entry_price:
        return None
    if effective_trend == "down" and tp_price >= entry_price:
        return None

    if effective_trend == "up":
        risk      = abs(current_close - sl_price)
        reward    = abs(tp_price - current_close)
        direction = "BUY 📈"
    else:
        risk      = abs(sl_price - current_close)
        reward    = abs(current_close - tp_price)
        direction = "SELL 📉"

    if risk <= 0:
        return None

    rr_ratio = round(reward / risk, 2)

    return {
        "trend":       effective_trend,
        "direction":   direction,
        "entry":       round(float(entry_price), 5),
        "tp":          round(float(tp_price), 5),
        "sl":          round(float(sl_price), 5),
        "entry_zone_bottom": round(float(fib_levels["78.6"]), 5),
        "current":     round(float(current_close), 5),
        "swing_high":  round(float(swing_high), 5),
        "swing_low":   round(float(swing_low), 5),
        "idx_high":    int(idx_h),
        "idx_low":     int(idx_l),
        "fib_levels":  {k: float(round(v, 5)) for k, v in fib_levels.items()},
        "rr_ratio":    rr_ratio,
        "htf_confirm": bool(htf_trend and htf_trend in ("up", "down")),
    }

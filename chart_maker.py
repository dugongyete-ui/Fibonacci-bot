import io
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.lines import Line2D
from matplotlib.gridspec import GridSpec
from datetime import datetime

from config import TIMEFRAME_DISPLAY, SYMBOL_DISPLAY, GRANULARITY


# ── Warna tema dark ──────────────────────────────────────────
BG_COLOR      = "#0d1117"
PANEL_COLOR   = "#161b22"
TEXT_COLOR    = "#e6edf3"
GRID_COLOR    = "#21262d"
UP_COLOR      = "#26a641"
DOWN_COLOR    = "#f85149"
FIB_COLORS = {
    "0.0":   ("#3fb950", 1.0),
    "23.6":  ("#d2a8ff", 0.45),
    "38.2":  ("#d2a8ff", 0.45),
    "50.0":  ("#ffa657", 0.5),
    "61.8":  ("#58a6ff", 1.0),
    "78.6":  ("#a78bfa", 1.0),
    "100.0": ("#f85149", 1.0),
    "-27.0": ("#8b949e", 0.45),
}


def _calculate_rsi(closes: pd.Series, period: int = 14) -> pd.Series:
    delta = closes.diff()
    gain  = delta.clip(lower=0).rolling(window=period, min_periods=1).mean()
    loss  = (-delta.clip(upper=0)).rolling(window=period, min_periods=1).mean()
    rs    = gain / loss.replace(0, np.nan)
    return (100 - (100 / (1 + rs))).fillna(50)


def _calculate_ema(closes: pd.Series, span: int) -> pd.Series:
    return closes.ewm(span=span, adjust=False).mean()


def _draw_candlestick(ax, df: pd.DataFrame, up_color: str, down_color: str):
    width  = 0.6
    for idx, row in enumerate(df.itertuples()):
        o, h, l, c = row.open, row.high, row.low, row.close
        color  = up_color if c >= o else down_color
        bottom = min(o, c)
        height = abs(c - o) if abs(c - o) > 0 else (h - l) * 0.01
        ax.bar(idx, height, width, bottom=bottom, color=color, zorder=3)
        ax.plot([idx, idx], [l, h], color=color, linewidth=0.8, zorder=2)


def generate_chart(df: pd.DataFrame, signal: dict, symbol: str) -> io.BytesIO:
    display_df = df.tail(50).reset_index(drop=True)
    n = len(display_df)

    # ── EMA calculations ───────────────────────────────────
    ema21 = _calculate_ema(display_df["close"], 21)
    ema50 = _calculate_ema(display_df["close"], 50)
    rsi   = _calculate_rsi(display_df["close"], 14)

    # ── Layout: 2 panels (candle + RSI) ───────────────────
    fig = plt.figure(figsize=(14, 9.5), facecolor=BG_COLOR)
    gs  = GridSpec(2, 1, figure=fig, height_ratios=[3.5, 1], hspace=0.04)
    ax_c = fig.add_subplot(gs[0])
    ax_r = fig.add_subplot(gs[1], sharex=ax_c)

    ax_c.set_facecolor(PANEL_COLOR)
    ax_r.set_facecolor(PANEL_COLOR)

    # ── Candlestick ────────────────────────────────────────
    _draw_candlestick(ax_c, display_df, UP_COLOR, DOWN_COLOR)

    # ── EMA lines on candle chart ──────────────────────────
    x_vals = list(range(n))
    ax_c.plot(x_vals, ema21.values, color="#ffa657", linewidth=1.2,
              linestyle="-", alpha=0.85, zorder=4, label="EMA 21")
    ax_c.plot(x_vals, ema50.values, color="#d2a8ff", linewidth=1.2,
              linestyle="-", alpha=0.85, zorder=4, label="EMA 50")

    # ── Fibonacci levels ───────────────────────────────────
    fib_levels = signal["fib_levels"]
    price_min  = display_df["low"].min()
    price_max  = display_df["high"].max()

    full_len      = len(df)
    display_start = full_len - 50
    idx_h_disp    = signal["idx_high"] - display_start
    idx_l_disp    = signal["idx_low"]  - display_start

    is_buy = signal.get("trend") == "up"
    label_map = {
        "0.0":   "0% ← TP 🎯 (Swing High)" if is_buy else "0% ← TP 🎯 (Swing Low)",
        "23.6":  "23.6%",
        "38.2":  "38.2%",
        "50.0":  "50%",
        "61.8":  "61.8% ← ENTRY Zone Atas" if is_buy else "61.8% ← ENTRY Zone Bawah",
        "78.6":  "78.6% ← Zone Bawah (Batas Dalam)" if is_buy else "78.6% ← Zone Atas (Batas Dalam)",
        "100.0": "100% ← SL 🛑 (Swing Low)" if is_buy else "100% ← SL 🛑 (Swing High)",
        "-27.0": "-27% (Referensi Extension)",
    }

    for key, price in fib_levels.items():
        if price < price_min * 0.98 or price > price_max * 1.02:
            continue
        color, alpha = FIB_COLORS.get(key, ("#8b949e", 0.6))
        lw = 2.0 if key in ("0.0", "61.8", "100.0") else (1.2 if key == "78.6" else 0.8)
        ls = "-" if key in ("0.0", "61.8", "100.0") else "--"
        ax_c.axhline(y=price, color=color, linewidth=lw, linestyle=ls, alpha=alpha, zorder=4)
        label = label_map.get(key, f"{key}%")
        ax_c.text(n + 0.3, price, f" {label}  {price:.5f}",
                  color=color, fontsize=7.5, va="center",
                  fontweight="bold" if key in ("0.0", "61.8", "78.6", "100.0") else "normal")

    # ── Golden Zone highlight ──────────────────────────────
    fib_618 = fib_levels["61.8"]
    fib_786 = fib_levels["78.6"]
    zone_lo = min(fib_618, fib_786)
    zone_hi = max(fib_618, fib_786)
    ax_c.axhspan(zone_lo, zone_hi, color="#58a6ff", alpha=0.13, zorder=1,
                 label="Golden Zone 61.8-78.6%")

    # ── SL zone highlight ──────────────────────────────────
    sl_p = fib_levels["100.0"]
    tol  = abs(fib_618 - fib_786) * 0.25
    ax_c.axhspan(sl_p - tol, sl_p + tol, color="#f85149", alpha=0.22, zorder=1,
                 label="Zona SL (100%)")

    # ── Swing markers ──────────────────────────────────────
    if 0 <= idx_h_disp < n:
        ax_c.annotate("▼ H", xy=(idx_h_disp, display_df["high"].iloc[idx_h_disp]),
                      xytext=(idx_h_disp, display_df["high"].iloc[idx_h_disp] * 1.001),
                      color="#ffa657", fontsize=8, ha="center", fontweight="bold")
    if 0 <= idx_l_disp < n:
        ax_c.annotate("▲ L", xy=(idx_l_disp, display_df["low"].iloc[idx_l_disp]),
                      xytext=(idx_l_disp, display_df["low"].iloc[idx_l_disp] * 0.999),
                      color="#ffa657", fontsize=8, ha="center", fontweight="bold")

    # ── Diagonal swing line ────────────────────────────────
    if 0 <= idx_h_disp < n and 0 <= idx_l_disp < n:
        ax_c.plot([idx_l_disp, idx_h_disp],
                  [signal["swing_low"], signal["swing_high"]],
                  color="#ffa657", linewidth=1, linestyle=":", alpha=0.5, zorder=5)

    # ── Style candle axis ──────────────────────────────────
    ax_c.set_xlim(-1, n + 18)
    ypad = (price_max - price_min) * 0.15
    ax_c.set_ylim(price_min - ypad, price_max + ypad)
    ax_c.tick_params(colors=TEXT_COLOR, labelsize=7.5)
    for spine in ax_c.spines.values():
        spine.set_color(GRID_COLOR)
    ax_c.yaxis.set_major_formatter(plt.FormatStrFormatter("%.5f"))
    ax_c.grid(color=GRID_COLOR, linewidth=0.5, alpha=0.6)
    ax_c.set_xticks([])
    plt.setp(ax_c.get_xticklabels(), visible=False)

    # ── RSI panel ──────────────────────────────────────────
    ax_r.plot(x_vals, rsi.values, color="#58a6ff", linewidth=1.3, zorder=3)
    ax_r.axhline(70, color="#f85149", linewidth=0.8, linestyle="--", alpha=0.7)
    ax_r.axhline(30, color="#3fb950", linewidth=0.8, linestyle="--", alpha=0.7)
    ax_r.axhline(50, color="#8b949e", linewidth=0.5, linestyle=":", alpha=0.4)
    ax_r.fill_between(x_vals, rsi.values, 70,
                       where=[v >= 70 for v in rsi.values],
                       color="#f85149", alpha=0.18, zorder=2)
    ax_r.fill_between(x_vals, rsi.values, 30,
                       where=[v <= 30 for v in rsi.values],
                       color="#3fb950", alpha=0.18, zorder=2)
    ax_r.set_xlim(-1, n + 18)
    ax_r.set_ylim(0, 100)
    ax_r.set_yticks([30, 50, 70])
    ax_r.tick_params(colors=TEXT_COLOR, labelsize=7)
    for spine in ax_r.spines.values():
        spine.set_color(GRID_COLOR)
    ax_r.grid(color=GRID_COLOR, linewidth=0.4, alpha=0.5)
    ax_r.set_xticks([])
    ax_r.text(-0.8, 72, "RSI(14)", color="#8b949e", fontsize=7)

    current_rsi = rsi.values[-1]
    rsi_color = "#f85149" if current_rsi >= 70 else ("#3fb950" if current_rsi <= 30 else "#58a6ff")
    ax_r.text(n + 0.5, current_rsi, f"{current_rsi:.0f}",
              color=rsi_color, fontsize=7.5, va="center", fontweight="bold")

    # ── Title ──────────────────────────────────────────────
    sym_name  = SYMBOL_DISPLAY.get(symbol, symbol)
    tf_name   = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    direction = signal["direction"]
    rr        = signal["rr_ratio"]
    now_str   = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")

    title = (f"{sym_name}  |  {tf_name}  |  {direction}  |  R:R = 1:{rr}\n"
             f"Entry: {signal['entry']}   TP: {signal['tp']}   SL: {signal['sl']}")
    ax_c.set_title(title, color=TEXT_COLOR, fontsize=10, pad=12, fontweight="bold")

    # ── Watermark ──────────────────────────────────────────
    ax_r.text(0.5, 0.02, f"Fibonacci Scalping Bot  •  {now_str}",
              transform=ax_r.transAxes, color="#484f58",
              fontsize=7, ha="center", va="bottom")

    # ── Legend ─────────────────────────────────────────────
    legend_elems = [
        Line2D([0], [0], color="#3fb950", lw=2, label="TP 0% (Swing High/Low)"),
        Line2D([0], [0], color="#58a6ff", lw=2, label="61.8% Entry (Golden Zone)"),
        Line2D([0], [0], color="#a78bfa", lw=2, label="78.6% Batas Dalam Zone"),
        Line2D([0], [0], color="#f85149", lw=2, label="SL 100% (Swing Extreme)"),
        Line2D([0], [0], color="#ffa657", lw=1.5, label="EMA 21"),
        Line2D([0], [0], color="#d2a8ff", lw=1.5, label="EMA 50"),
        mpatches.Patch(facecolor=UP_COLOR,   label="Bullish Candle"),
        mpatches.Patch(facecolor=DOWN_COLOR, label="Bearish Candle"),
    ]
    ax_c.legend(handles=legend_elems, loc="upper left",
                facecolor=PANEL_COLOR, edgecolor=GRID_COLOR,
                labelcolor=TEXT_COLOR, fontsize=7)

    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130, bbox_inches="tight", facecolor=BG_COLOR)
    plt.close(fig)
    buf.seek(0)
    return buf


def generate_status_chart(df: pd.DataFrame, fib_analysis: dict,
                           htf_info: dict, symbol: str) -> io.BytesIO:
    """
    Generate a status chart (without an active signal) showing:
    - Candlesticks with EMA lines
    - Current Fibonacci levels
    - RSI
    - HTF trend info
    Called by /chart command.
    """
    display_df = df.tail(50).reset_index(drop=True)
    n = len(display_df)

    ema21 = _calculate_ema(display_df["close"], 21)
    ema50 = _calculate_ema(display_df["close"], 50)
    rsi   = _calculate_rsi(display_df["close"], 14)

    fig = plt.figure(figsize=(14, 9.5), facecolor=BG_COLOR)
    gs  = GridSpec(2, 1, figure=fig, height_ratios=[3.5, 1], hspace=0.04)
    ax_c = fig.add_subplot(gs[0])
    ax_r = fig.add_subplot(gs[1], sharex=ax_c)
    ax_c.set_facecolor(PANEL_COLOR)
    ax_r.set_facecolor(PANEL_COLOR)

    _draw_candlestick(ax_c, display_df, UP_COLOR, DOWN_COLOR)

    x_vals = list(range(n))
    ax_c.plot(x_vals, ema21.values, color="#ffa657", linewidth=1.2, alpha=0.85, zorder=4, label="EMA 21")
    ax_c.plot(x_vals, ema50.values, color="#d2a8ff", linewidth=1.2, alpha=0.85, zorder=4, label="EMA 50")

    price_min = display_df["low"].min()
    price_max = display_df["high"].max()

    if fib_analysis and "fib_levels" in fib_analysis:
        fib_levels = fib_analysis["fib_levels"]
        is_buy = fib_analysis.get("trend") == "up"
        label_map = {
            "0.0":   "0% TP 🎯" if is_buy else "0% TP 🎯",
            "61.8":  "61.8% Entry",
            "78.6":  "78.6% Zone",
            "100.0": "100% SL 🛑",
            "50.0":  "50%",
            "38.2":  "38.2%",
            "23.6":  "23.6%",
        }
        for key, price in fib_levels.items():
            if price < price_min * 0.98 or price > price_max * 1.02:
                continue
            color, alpha = FIB_COLORS.get(key, ("#8b949e", 0.4))
            lw = 1.8 if key in ("0.0", "61.8", "100.0") else 0.8
            ls = "-" if key in ("0.0", "61.8", "100.0") else "--"
            ax_c.axhline(y=price, color=color, linewidth=lw, linestyle=ls, alpha=alpha * 0.8, zorder=4)
            label = label_map.get(key, f"{key}%")
            ax_c.text(n + 0.3, price, f" {label}  {price:.5f}",
                      color=color, fontsize=7.5, va="center")

        fib_618 = fib_levels.get("61.8", 0)
        fib_786 = fib_levels.get("78.6", 0)
        if fib_618 and fib_786:
            ax_c.axhspan(min(fib_618, fib_786), max(fib_618, fib_786),
                         color="#58a6ff", alpha=0.10, zorder=1)

    ax_c.set_xlim(-1, n + 18)
    ypad = (price_max - price_min) * 0.15
    ax_c.set_ylim(price_min - ypad, price_max + ypad)
    ax_c.tick_params(colors=TEXT_COLOR, labelsize=7.5)
    for spine in ax_c.spines.values():
        spine.set_color(GRID_COLOR)
    ax_c.yaxis.set_major_formatter(plt.FormatStrFormatter("%.5f"))
    ax_c.grid(color=GRID_COLOR, linewidth=0.5, alpha=0.6)
    ax_c.set_xticks([])
    plt.setp(ax_c.get_xticklabels(), visible=False)

    ax_r.plot(x_vals, rsi.values, color="#58a6ff", linewidth=1.3, zorder=3)
    ax_r.axhline(70, color="#f85149", linewidth=0.8, linestyle="--", alpha=0.7)
    ax_r.axhline(30, color="#3fb950", linewidth=0.8, linestyle="--", alpha=0.7)
    ax_r.axhline(50, color="#8b949e", linewidth=0.5, linestyle=":", alpha=0.4)
    ax_r.fill_between(x_vals, rsi.values, 70,
                       where=[v >= 70 for v in rsi.values],
                       color="#f85149", alpha=0.18, zorder=2)
    ax_r.fill_between(x_vals, rsi.values, 30,
                       where=[v <= 30 for v in rsi.values],
                       color="#3fb950", alpha=0.18, zorder=2)
    ax_r.set_xlim(-1, n + 18)
    ax_r.set_ylim(0, 100)
    ax_r.set_yticks([30, 50, 70])
    ax_r.tick_params(colors=TEXT_COLOR, labelsize=7)
    for spine in ax_r.spines.values():
        spine.set_color(GRID_COLOR)
    ax_r.grid(color=GRID_COLOR, linewidth=0.4, alpha=0.5)
    ax_r.set_xticks([])
    ax_r.text(-0.8, 72, "RSI(14)", color="#8b949e", fontsize=7)

    current_rsi = rsi.values[-1]
    rsi_color = "#f85149" if current_rsi >= 70 else ("#3fb950" if current_rsi <= 30 else "#58a6ff")
    ax_r.text(n + 0.5, current_rsi, f"{current_rsi:.0f}",
              color=rsi_color, fontsize=7.5, va="center", fontweight="bold")

    sym_name = SYMBOL_DISPLAY.get(symbol, symbol)
    tf_name  = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    now_str  = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")

    htf_trend = htf_info.get("trend", "sideways") if htf_info else "sideways"
    htf_str   = ("📈 UPTREND" if htf_trend == "up"
                 else ("📉 DOWNTREND" if htf_trend == "down" else "↔ SIDEWAYS"))

    title = f"{sym_name}  |  {tf_name}  |  HTF: {htf_str}  |  {now_str}"
    ax_c.set_title(title, color=TEXT_COLOR, fontsize=10, pad=12, fontweight="bold")

    ax_r.text(0.5, 0.02, "Fibonacci Scalping Bot — Status Chart",
              transform=ax_r.transAxes, color="#484f58",
              fontsize=7, ha="center", va="bottom")

    legend_elems = [
        Line2D([0], [0], color="#58a6ff", lw=2, label="61.8% Golden Zone"),
        Line2D([0], [0], color="#3fb950", lw=2, label="0% (TP Level)"),
        Line2D([0], [0], color="#f85149", lw=2, label="100% (SL Level)"),
        Line2D([0], [0], color="#ffa657", lw=1.5, label="EMA 21"),
        Line2D([0], [0], color="#d2a8ff", lw=1.5, label="EMA 50"),
        mpatches.Patch(facecolor=UP_COLOR,   label="Bullish"),
        mpatches.Patch(facecolor=DOWN_COLOR, label="Bearish"),
    ]
    ax_c.legend(handles=legend_elems, loc="upper left",
                facecolor=PANEL_COLOR, edgecolor=GRID_COLOR,
                labelcolor=TEXT_COLOR, fontsize=7)

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130, bbox_inches="tight", facecolor=BG_COLOR)
    plt.close(fig)
    buf.seek(0)
    return buf

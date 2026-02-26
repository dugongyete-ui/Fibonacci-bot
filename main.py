"""
╔══════════════════════════════════════════════════════════════╗
║    XAU/USD FIBONACCI SCALPING BOT — MULTI-TIMEFRAME         ║
║  Trend   : M15 Higher-Timeframe analysis                    ║
║  Entry   : M5  Golden Zone 61.8%–78.6% + Rejection Candle   ║
║  TP      : 0% (Swing High/Low)  | SL : 100% (swing extreme) ║
║  Feature : Telegram Mini App · Real-time chart · MTF filter ║
╚══════════════════════════════════════════════════════════════╝
"""

import asyncio
import logging
import os
import signal
import sys
import time

import aiohttp
import pandas as pd
from telegram import (
    Bot, Update,
    InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo,
)
from telegram.ext import Application, CommandHandler, ContextTypes
from telegram.error import TelegramError

from config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    SYMBOLS, TIMEFRAME_DISPLAY, GRANULARITY, HTF_GRANULARITY,
    HTF_CANDLE_COUNT, CANDLE_COUNT,
    SYMBOL_DISPLAY, WEB_APP_URL,
)
from deriv_ws    import DerivClient
from fibonacci   import check_entry_signal, get_current_fib_analysis, analyze_htf_trend
from chart_maker import generate_chart, generate_status_chart
from market_hours import is_market_open, seconds_until_open, now_wib_str, market_status_str
import web_app

# ── Logging (stdout so deployment shows [Info] not [Error]) ──
logging.basicConfig(
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    level=logging.INFO,
    stream=sys.stdout,
)
logger = logging.getLogger("XAUBot")

# ── Global state ───────────────────────────────────────────
bot_app: Application = None
active_clients: list = []

# active_signals[symbol] = { "signal": dict, "entry_time": float }
active_signals: dict[str, dict] = {}

# Stats per symbol
stats: dict[str, dict] = {s: {"win": 0, "lose": 0, "total": 0} for s in SYMBOLS}

# Post-trade cooldown: symbol → number of new candles to skip before re-scanning
_post_trade_cooldown: dict[str, int] = {s: 0 for s in SYMBOLS}

# Momentum tracker: tracks consecutive candle direction for quick alerts
# { "frxXAUUSD": {"dir": "bull"/"bear", "count": int} }
_momentum: dict[str, dict] = {s: {"dir": None, "count": 0} for s in SYMBOLS}

# Last momentum notification time per symbol (throttle to max 1 per 15 min)
_last_momentum_notify: dict[str, float] = {s: 0.0 for s in SYMBOLS}

# M5 DataFrame cache
latest_df: dict[str, pd.DataFrame] = {}

# HTF (M15) DataFrame cache & analysed trend
latest_htf_df:    dict[str, pd.DataFrame] = {}
latest_htf_trend: dict[str, dict] = {}   # { "frxXAUUSD": {trend, strength, ema21, …} }

# Track previous HTF trend per symbol for change detection
_prev_htf_trend: dict[str, str] = {}     # { "frxXAUUSD": "up" | "down" | "sideways" }

# Market status (for one-shot notifications)
_market_was_open: bool | None = None

# Flask server started flag (only start once)
_flask_started: bool = False


# ══════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════

def _web_app_markup() -> InlineKeyboardMarkup | None:
    if not WEB_APP_URL:
        return None
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "📊 Lihat Chart Fibonacci",
            web_app=WebAppInfo(url=WEB_APP_URL),
        )
    ]])


# ══════════════════════════════════════════════════════════════
# MESSAGE BUILDERS
# ══════════════════════════════════════════════════════════════

def build_signal_message(symbol: str, signal: dict, htf: dict | None) -> str:
    sym_name   = SYMBOL_DISPLAY.get(symbol, symbol)
    tf_name    = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    htf_name   = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, f"{HTF_GRANULARITY}s")
    trend_str  = "📈 Uptrend" if signal["trend"] == "up" else "📉 Downtrend"
    now_str    = now_wib_str()
    sep        = "─" * 30

    htf_line = ""
    if htf:
        htf_dir  = "↑ NAIK" if htf["trend"] == "up" else "↓ TURUN"
        htf_line = (
            f"\n{sep}\n"
            f"📐 *Analisis {htf_name} (Trend)*\n"
            f"   Arah : `{htf_dir}`  ·  Kekuatan: `{htf.get('strength', 0)}%`\n"
            f"   EMA21: `{htf.get('ema21','—')}`  EMA50: `{htf.get('ema50','—')}`"
        )

    confirm = "✅ Konfirmasi MTF" if signal.get("htf_confirm") else "⚡ Sinyal M5 saja"

    return (
        f"🔔 *SINYAL XAU/USD*\n"
        f"{sep}\n"
        f"📊 *{sym_name}*  |  `{tf_name}`\n"
        f"🕐 {now_str}\n\n"
        f"*Arah:*  {signal['direction']}\n"
        f"*Tren:*  {trend_str}\n"
        f"*Filter:* {confirm}\n"
        f"{htf_line}\n\n"
        f"{sep}\n"
        f"🎯 *ENTRY* _(61.8% Golden Zone)_ →  `{signal['entry']}`\n"
        f"✅ *TAKE PROFIT* _(0% Swing Ext.)_ →  `{signal['tp']}`\n"
        f"❌ *STOP LOSS*  _(100% swing)_  →  `{signal['sl']}`\n\n"
        f"{sep}\n"
        f"📐 *R/R:*  `1 : {signal['rr_ratio']}`\n"
        f"💰 *Harga:*  `{signal['current']}`\n\n"
        f"⏳ _Tracking otomatis hingga TP/SL..._\n"
        f"⚠️ _Bukan financial advice._"
    )


def build_result_message(symbol: str, signal: dict, result: str,
                          close_price: float, duration_min: float,
                          pips: float) -> str:
    sym_name = SYMBOL_DISPLAY.get(symbol, symbol)
    tf_name  = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    now_str  = now_wib_str()
    pips_str = f"+{pips:.2f}" if result == "WIN" else f"-{pips:.2f}"
    header   = "🏆 *TRADE SELESAI — WIN!*" if result == "WIN" else "💔 *TRADE SELESAI — LOSE*"
    emoji    = "✅" if result == "WIN" else "❌"
    st       = stats[symbol]
    winrate  = round(st["win"] / st["total"] * 100, 1) if st["total"] > 0 else 0
    sep      = "─" * 30

    return (
        f"{header}\n"
        f"{sep}\n"
        f"📊 *{sym_name}*  |  `{tf_name}`\n"
        f"🕐 {now_str}\n\n"
        f"{emoji} *Hasil:*   `{result}`\n"
        f"🎯 *Entry:*   `{signal['entry']}`\n"
        f"🏁 *Close:*   `{close_price:.5f}`\n"
        f"📏 *Pips:*    `{pips_str}`\n"
        f"⏱ *Durasi:*  `{duration_min:.0f} menit`\n\n"
        f"{sep}\n"
        f"📈 *Statistik Sesi*\n"
        f"   WIN: `{st['win']}` | LOSE: `{st['lose']}` | Total: `{st['total']}`\n"
        f"   Winrate: `{winrate}%`\n\n"
        f"🔄 _Bot kembali scanning sinyal berikutnya..._"
    )


# ══════════════════════════════════════════════════════════════
# TELEGRAM SENDERS
# ══════════════════════════════════════════════════════════════

async def send_signal(symbol: str, df: pd.DataFrame, signal: dict):
    global bot_app
    if bot_app is None:
        return
    htf = latest_htf_trend.get(symbol)
    try:
        logger.info(f"[{symbol}] Generating chart...")
        chart_buf = generate_chart(df, signal, symbol)
        caption   = build_signal_message(symbol, signal, htf)
        markup    = _web_app_markup()

        await bot_app.bot.send_photo(
            chat_id      = TELEGRAM_CHAT_ID,
            photo        = chart_buf,
            caption      = caption,
            parse_mode   = "Markdown",
            reply_markup = markup,
        )
        logger.info(f"[{symbol}] ✅ Signal sent!")
    except TelegramError as e:
        logger.error(f"[{symbol}] Telegram error: {e}")
    except Exception as e:
        logger.error(f"[{symbol}] Send signal error: {e}", exc_info=True)


async def send_result(symbol: str, signal: dict, result: str,
                      close_price: float, duration_min: float, pips: float):
    global bot_app
    if bot_app is None:
        return
    try:
        msg    = build_result_message(symbol, signal, result, close_price, duration_min, pips)
        markup = _web_app_markup()
        await bot_app.bot.send_message(
            chat_id      = TELEGRAM_CHAT_ID,
            text         = msg,
            parse_mode   = "Markdown",
            reply_markup = markup,
        )
        logger.info(f"[{symbol}] 📤 Result: {result}")
    except TelegramError as e:
        logger.error(f"[{symbol}] Telegram error: {e}")
    except Exception as e:
        logger.error(f"[{symbol}] Send result error: {e}", exc_info=True)


# ══════════════════════════════════════════════════════════════
# MARKET NOTIFICATIONS
# ══════════════════════════════════════════════════════════════

async def notify_market_closed():
    global bot_app
    if bot_app is None:
        return
    secs  = seconds_until_open()
    hours = secs // 3600
    mins  = (secs % 3600) // 60
    msg = (
        f"🌙 *Market XAU/USD Tutup*\n\n"
        f"Pasar forex telah menutup hingga akhir pekan.\n"
        f"🕐 Waktu: `{now_wib_str()}`\n\n"
        f"⏳ Bot akan otomatis aktif kembali saat market buka\n"
        f"   *(Senin ~05:00 WIB, sekitar {hours}j {mins}m lagi)*\n\n"
        f"_Tidak ada sinyal yang dikirim selama weekend._"
    )
    try:
        await bot_app.bot.send_message(
            chat_id=TELEGRAM_CHAT_ID, text=msg, parse_mode="Markdown"
        )
    except Exception as e:
        logger.error(f"Market closed notification failed: {e}")


async def notify_market_open():
    global bot_app
    if bot_app is None:
        return
    tf    = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    htf   = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, f"{HTF_GRANULARITY}s")
    msg = (
        f"🟢 *Market XAU/USD Buka!*\n\n"
        f"Pasar forex kembali aktif — bot langsung scanning sinyal.\n"
        f"🕐 Waktu: `{now_wib_str()}`\n"
        f"📋 Entry TF: *{tf}*  |  Trend TF: *{htf}*\n\n"
        f"🚀 _Menunggu candle baru untuk sinyal pertama..._"
    )
    try:
        await bot_app.bot.send_message(
            chat_id      = TELEGRAM_CHAT_ID,
            text         = msg,
            parse_mode   = "Markdown",
            reply_markup = _web_app_markup(),
        )
    except Exception as e:
        logger.error(f"Market open notification failed: {e}")


async def notify_trend_change(symbol: str, old_trend: str, new_trend: str, htf_info: dict):
    """
    Sent to Telegram when M15 trend flips direction.
    Informs user that bot now scans opposite direction immediately.
    """
    global bot_app
    if bot_app is None:
        return

    sym_name = SYMBOL_DISPLAY.get(symbol, symbol)
    htf_name = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, "M15")
    tf_name  = TIMEFRAME_DISPLAY.get(GRANULARITY, "M5")
    sep      = "─" * 30

    old_emoji = "📈 NAIK" if old_trend == "up" else ("📉 TURUN" if old_trend == "down" else "↔ SIDEWAYS")
    new_emoji = "📈 NAIK" if new_trend == "up" else "📉 TURUN"
    entry_dir = "BUY 📈 (Long)" if new_trend == "up" else "SELL 📉 (Short)"
    entry_act = "turun ke" if new_trend == "up" else "naik ke"
    s         = htf_info.get("strength", 0)
    bar       = "▰" * (s // 10) + "▱" * (10 - s // 10)

    msg = (
        f"🔄 *TREND BERUBAH — {sym_name}*\n"
        f"{sep}\n"
        f"🕐 `{now_wib_str()}`\n\n"
        f"❌ Trend lama : *{old_emoji}*\n"
        f"✅ Trend baru : *{new_emoji}*\n\n"
        f"{sep}\n"
        f"📐 *Analisis {htf_name} terbaru:*\n"
        f"   Kekuatan  : `{bar}` {s}%\n"
        f"   EMA21     : `{htf_info.get('ema21', '—')}`\n"
        f"   EMA50     : `{htf_info.get('ema50', '—')}`\n"
        f"   EMA200    : `{htf_info.get('ema200', '—')}`\n\n"
        f"{sep}\n"
        f"🚀 *Bot sekarang scanning:* `{entry_dir}`\n"
        f"⏳ Menunggu harga {entry_act} *Golden Zone 61.8%–78.6%*\n"
        f"   lalu konfirmasi candle *rejection* di {tf_name} untuk entry.\n\n"
        f"⚠️ _Bukan financial advice._"
    )
    try:
        await bot_app.bot.send_message(
            chat_id      = TELEGRAM_CHAT_ID,
            text         = msg,
            parse_mode   = "Markdown",
            reply_markup = _web_app_markup(),
        )
        logger.info(f"[{symbol}] 🔄 Trend change: {old_trend} → {new_trend}")
    except Exception as e:
        logger.error(f"[{symbol}] Trend change notification failed: {e}")


async def market_watchdog():
    global _market_was_open
    while True:
        try:
            open_now = is_market_open()
            if _market_was_open is None:
                _market_was_open = open_now
            elif _market_was_open and not open_now:
                logger.info("🌙 Market tutup — standby.")
                _market_was_open = False
                for sym in list(active_signals.keys()):
                    del active_signals[sym]
                await notify_market_closed()
            elif not _market_was_open and open_now:
                logger.info("🟢 Market buka kembali!")
                _market_was_open = True
                await notify_market_open()
        except Exception as e:
            logger.error(f"market_watchdog error: {e}")
        await asyncio.sleep(60)


# ══════════════════════════════════════════════════════════════
# HTF CANDLE CALLBACK  (M15)
# ══════════════════════════════════════════════════════════════

async def on_htf_candle_update(symbol: str, df: pd.DataFrame,
                                live: bool = True, market_open: bool = True,
                                new_candle: bool = False):
    """
    Called on every M15 tick.  Analyses HTF trend and updates web_app state.
    Detects trend direction changes and sends immediate Telegram notification.
    Does NOT check entry signals — that's the M5 client's job.
    """
    latest_htf_df[symbol] = df

    htf_info   = analyze_htf_trend(df)
    new_trend  = htf_info["trend"]
    prev_trend = _prev_htf_trend.get(symbol)

    latest_htf_trend[symbol] = htf_info
    web_app.update_htf(htf_info)

    tf_name = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, "HTF")

    # Log at INFO only when trend or strength changes significantly; otherwise DEBUG
    prev_str  = _prev_htf_trend.get(f"{symbol}__strength", -1)
    curr_str  = htf_info["strength"]
    str_delta = abs(curr_str - prev_str)
    if prev_trend != new_trend or str_delta >= 10:
        logger.info(
            f"[{symbol}|{tf_name}] trend={new_trend} "
            f"strength={curr_str}% "
            f"EMA21={htf_info['ema21']} EMA50={htf_info['ema50']}"
        )
    else:
        logger.debug(
            f"[{symbol}|{tf_name}] trend={new_trend} "
            f"strength={curr_str}% "
            f"EMA21={htf_info['ema21']} EMA50={htf_info['ema50']}"
        )
    _prev_htf_trend[f"{symbol}__strength"] = curr_str

    # ── Detect and notify trend direction change ─────────────────
    # Only fire when: live candle, market open, and trend flips between up/down
    if (live and market_open
            and prev_trend is not None
            and prev_trend in ("up", "down")
            and new_trend in ("up", "down")
            and prev_trend != new_trend):
        asyncio.create_task(notify_trend_change(symbol, prev_trend, new_trend, htf_info))

    _prev_htf_trend[symbol] = new_trend


# ══════════════════════════════════════════════════════════════
# M5 CANDLE CALLBACK
# ══════════════════════════════════════════════════════════════

async def on_candle_update(symbol: str, df: pd.DataFrame,
                           live: bool = True, market_open: bool = True,
                           new_candle: bool = False):
    """
    Called on every M5 tick.
    Handles: web_app update → tracking phase → scanning phase.

    Signal scanning only runs when new_candle=True (previous candle just closed).
    This prevents spam — signals fire at most once per M5 candle close.
    """
    latest_df[symbol] = df

    htf_info  = latest_htf_trend.get(symbol)
    htf_trend = htf_info["trend"] if htf_info else None

    active_sig = active_signals.get(symbol, {}).get("signal") if symbol in active_signals else None
    try:
        fib_analysis = get_current_fib_analysis(df, htf_trend)
    except Exception as e:
        logger.warning(f"[{symbol}] fib_analysis error (non-fatal): {e}")
        fib_analysis = None

    web_app.update_data(
        signal       = active_sig,
        candles_df   = df,
        is_active    = symbol in active_signals,
        stats        = stats[symbol],
        fib_analysis = fib_analysis,
        htf_trend    = htf_info,
    )

    if not market_open or not is_market_open() or not live:
        return

    current_close = float(df["close"].iloc[-1])
    current_high  = float(df["high"].iloc[-1])
    current_low   = float(df["low"].iloc[-1])

    # ── TRACKING PHASE ────────────────────────────────────────
    if symbol in active_signals:
        active     = active_signals[symbol]
        signal     = active["signal"]
        entry_time = active["entry_time"]
        trend      = signal["trend"]
        tp         = signal["tp"]
        sl         = signal["sl"]
        entry      = signal["entry"]

        tp_hit = sl_hit = False
        close_price = current_close

        if trend == "up":
            if current_high >= tp:   tp_hit = True;  close_price = tp
            elif current_low <= sl:  sl_hit = True;  close_price = sl
        else:
            if current_low <= tp:    tp_hit = True;  close_price = tp
            elif current_high >= sl: sl_hit = True;  close_price = sl

        if tp_hit or sl_hit:
            result       = "WIN" if tp_hit else "LOSE"
            duration_min = (time.time() - entry_time) / 60
            pips         = abs(close_price - entry)

            stats[symbol]["total"] += 1
            if tp_hit:
                stats[symbol]["win"]  += 1
            else:
                stats[symbol]["lose"] += 1

            logger.info(
                f"[{symbol}] {'🏆 WIN' if tp_hit else '💔 LOSE'} | "
                f"close={close_price:.5f} | dur={duration_min:.0f}m"
            )

            del active_signals[symbol]

            # Cooldown: skip next 2 new candles to avoid re-entering on the same
            # price zone immediately after a trade closes
            _post_trade_cooldown[symbol] = 2

            web_app.update_data(
                signal       = None,
                candles_df   = df,
                is_active    = False,
                stats        = stats[symbol],
                fib_analysis = fib_analysis,
                htf_trend    = htf_info,
            )
            await send_result(symbol, signal, result, close_price, duration_min, pips)

        return   # No new signal while tracking

    # ── SCANNING PHASE ─────────────────────────────────────────
    # Only scan when a new candle has just opened (previous candle confirmed/closed).
    # This prevents repeated signals on every tick and ensures we act on
    # confirmed candle data, not a forming/live candle.
    if not new_candle:
        return

    # ── MOMENTUM DETECTION (quick direction alert) ─────────────
    # Checks the just-closed candle (second-to-last row after new candle opens).
    # Sends a Telegram alert when 3+ consecutive candles move in the same direction
    # AND that direction aligns with the HTF trend.  Throttled to 1 alert per 15 min.
    if len(df) >= 4:
        prev = df.iloc[-2]  # last closed candle
        candle_dir = "bull" if prev["close"] > prev["open"] else "bear"
        body_size  = abs(float(prev["close"]) - float(prev["open"]))
        # Only count candle if body is meaningful (> 0.3 pip = 0.03)
        if body_size >= 0.03:
            m = _momentum[symbol]
            if candle_dir == m["dir"]:
                m["count"] += 1
            else:
                m["dir"]   = candle_dir
                m["count"] = 1

            now         = time.time()
            throttle_ok = (now - _last_momentum_notify.get(symbol, 0)) > 900  # 15 min

            htf_dir    = latest_htf_trend.get(symbol, {}).get("trend")
            aligned    = (candle_dir == "bull" and htf_dir == "up") or \
                         (candle_dir == "bear" and htf_dir == "down")

            if m["count"] >= 3 and aligned and throttle_ok:
                _last_momentum_notify[symbol] = now
                price = float(df["close"].iloc[-1])
                if candle_dir == "bull":
                    msg = (
                        f"🚀 *MOMENTUM NAIK* | XAU/USD\n\n"
                        f"📈 {m['count']} candle M5 BULLISH berturut-turut\n"
                        f"✅ Konfirmasi tren M15: *NAIK*\n"
                        f"💰 Harga saat ini: `{price:.2f}`\n\n"
                        f"⚡ Pantau Golden Zone untuk entry BUY"
                    )
                else:
                    msg = (
                        f"🔻 *MOMENTUM TURUN* | XAU/USD\n\n"
                        f"📉 {m['count']} candle M5 BEARISH berturut-turut\n"
                        f"✅ Konfirmasi tren M15: *TURUN*\n"
                        f"💰 Harga saat ini: `{price:.2f}`\n\n"
                        f"⚡ Pantau Golden Zone untuk entry SELL"
                    )
                logger.info(
                    f"[{symbol}] 🔥 Momentum alert — "
                    f"{candle_dir.upper()} x{m['count']} aligned with {htf_dir}"
                )
                await notify_telegram(msg)

    # Handle post-trade cooldown
    if _post_trade_cooldown.get(symbol, 0) > 0:
        _post_trade_cooldown[symbol] -= 1
        logger.debug(
            f"[{symbol}] ⏳ Post-trade cooldown — "
            f"{_post_trade_cooldown[symbol]} candle(s) remaining"
        )
        return

    # Use confirmed (closed) candle data — exclude the forming candle (last row)
    # so signal detection is based on fully closed candles only.
    df_closed = df.iloc[:-1] if len(df) > 30 else df

    signal = check_entry_signal(df_closed, htf_trend=htf_trend)

    if signal:
        logger.info(
            f"[{symbol}] 🚨 SINYAL | {signal['direction']} | "
            f"HTF={htf_trend} | trend={signal['trend']} | "
            f"Entry:{signal['entry']} TP:{signal['tp']} SL:{signal['sl']} R:R={signal['rr_ratio']}"
        )
        active_signals[symbol] = {
            "signal":     signal,
            "entry_time": time.time(),
        }
        web_app.update_data(
            signal       = signal,
            candles_df   = df,
            is_active    = True,
            stats        = stats[symbol],
            fib_analysis = fib_analysis,
            htf_trend    = htf_info,
        )
        await send_signal(symbol, df, signal)


# ══════════════════════════════════════════════════════════════
# TELEGRAM COMMANDS
# ══════════════════════════════════════════════════════════════

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id  = update.effective_chat.id
    tf       = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    htf_name = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, f"{HTF_GRANULARITY}s")
    text = (
        f"🤖 *XAU/USD Fibonacci Scalping Bot*\n\n"
        f"Memantau *Gold (XAU/USD)* real-time via Deriv — "
        f"sinyal *Fibonacci Scalping* otomatis dengan filter multi-timeframe.\n\n"
        f"*Strategi Multi-Timeframe (Pemula):*\n"
        f"• 🔍 Analisis tren di *{htf_name}* (Higher TF)\n"
        f"• 🎯 Entry di *{tf}* saat harga retrace ke *Golden Zone 61.8%–78.6%*\n"
        f"• 💥 Konfirmasi: candle *rejection* di zona\n"
        f"• ✅ TP di *0%* (Swing High/Low — harga previous extreme)\n"
        f"• ❌ SL di *100%* (swing extremity)\n\n"
        f"*Mode:* Unlimited · Tracking TP/SL otomatis\n\n"
        f"/status — Status tracking\n"
        f"/stats  — Statistik sesi\n"
        f"/trend  — Analisis trend sekarang\n"
        f"/help   — Panduan\n"
        f"🆔 Chat ID: `{chat_id}`"
    )
    await update.message.reply_text(text, parse_mode="Markdown",
                                    reply_markup=_web_app_markup())


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    mkt   = market_status_str()
    tf    = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    htf_n = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, f"{HTF_GRANULARITY}s")
    lines = [f"📡 *Status Bot XAU/USD*\n", f"🕐 `{now_wib_str()}`\n", f"{mkt}\n"]

    for symbol in SYMBOLS:
        sym_name = SYMBOL_DISPLAY.get(symbol, symbol)
        htf_info = latest_htf_trend.get(symbol)

        htf_str = ""
        if htf_info:
            htf_dir  = "↑ NAIK" if htf_info["trend"] == "up" else ("↓ TURUN" if htf_info["trend"] == "down" else "→ SIDEWAYS")
            htf_str  = f"  {htf_n} Trend: `{htf_dir}` ({htf_info.get('strength',0)}%)\n"

        if not is_market_open():
            lines.append(f"• *{sym_name}*\n  Status: 🌙 *STANDBY*\n{htf_str}")
        elif symbol in active_signals:
            active  = active_signals[symbol]
            sig     = active["signal"]
            elapsed = (time.time() - active["entry_time"]) / 60
            lines.append(
                f"• *{sym_name}*\n"
                f"  Status: 🟡 *TRACKING {tf}*\n"
                f"  Arah: `{sig['direction']}`\n"
                f"  Entry: `{sig['entry']}`  TP: `{sig['tp']}`  SL: `{sig['sl']}`\n"
                f"  Durasi: `{elapsed:.0f} menit`\n"
                f"{htf_str}"
            )
        else:
            lines.append(f"• *{sym_name}*\n  Status: 🟢 *SCANNING {tf}*\n{htf_str}")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown",
                                    reply_markup=_web_app_markup())


async def cmd_trend(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    htf_n = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, f"{HTF_GRANULARITY}s")
    tf    = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    lines = [f"📐 *Analisis Multi-Timeframe*\n🕐 `{now_wib_str()}`\n"]

    for symbol in SYMBOLS:
        sym_name = SYMBOL_DISPLAY.get(symbol, symbol)
        htf_info = latest_htf_trend.get(symbol)

        if not htf_info:
            lines.append(f"• *{sym_name}* — belum ada data {htf_n}")
            continue

        t      = htf_info["trend"]
        s      = htf_info.get("strength", 0)
        bar    = "▰" * (s // 10) + "▱" * (10 - s // 10)
        emoji  = "🟢 UPTREND ↑" if t == "up" else ("🔴 DOWNTREND ↓" if t == "down" else "🟡 SIDEWAYS →")

        lines.append(
            f"• *{sym_name}*\n"
            f"  {htf_n} Trend: {emoji}\n"
            f"  Kekuatan: `{bar}` {s}%\n"
            f"  EMA21:  `{htf_info.get('ema21','—')}`\n"
            f"  EMA50:  `{htf_info.get('ema50','—')}`\n"
            f"  EMA200: `{htf_info.get('ema200','—')}`\n\n"
            f"  _{tf} entry {'hanya BUY' if t=='up' else ('hanya SELL' if t=='down' else 'BUY+SELL')}_\n"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown",
                                    reply_markup=_web_app_markup())


async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    lines = ["📊 *Statistik Sesi*\n"]
    for symbol in SYMBOLS:
        sym_name = SYMBOL_DISPLAY.get(symbol, symbol)
        st       = stats[symbol]
        winrate  = round(st["win"] / st["total"] * 100, 1) if st["total"] > 0 else 0
        lines.append(
            f"• *{sym_name}*\n"
            f"  ✅ WIN  : `{st['win']}`\n"
            f"  ❌ LOSE : `{st['lose']}`\n"
            f"  📈 Total: `{st['total']}`\n"
            f"  🎯 Winrate: `{winrate}%`\n"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cmd_chatid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"🆔 Chat ID: `{update.effective_chat.id}`", parse_mode="Markdown"
    )


async def cmd_chart(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    symbol = SYMBOLS[0]
    df     = latest_df.get(symbol)
    if df is None or len(df) < 30:
        await update.message.reply_text(
            "⏳ _Data candle belum siap. Tunggu beberapa detik lagi..._",
            parse_mode="Markdown"
        )
        return

    htf_info     = latest_htf_trend.get(symbol)
    fib_analysis = get_current_fib_analysis(
        df, htf_info["trend"] if htf_info else None
    )

    try:
        await update.message.reply_text("📊 _Generating chart..._", parse_mode="Markdown")
        chart_buf = generate_status_chart(df, fib_analysis, htf_info, symbol)
        sym_name  = SYMBOL_DISPLAY.get(symbol, symbol)
        htf_trend = htf_info.get("trend", "sideways") if htf_info else "sideways"
        htf_str   = "📈 UPTREND" if htf_trend == "up" else ("📉 DOWNTREND" if htf_trend == "down" else "↔ SIDEWAYS")
        s         = htf_info.get("strength", 0) if htf_info else 0
        caption   = (
            f"📊 *{sym_name} — Status Chart*\n"
            f"🕐 `{now_wib_str()}`\n\n"
            f"*HTF Trend:* {htf_str} ({s}%)\n"
            f"*Status:* {'🟡 TRACKING' if symbol in active_signals else '🟢 SCANNING'}\n\n"
            f"_Garis Fibonacci diperbarui real-time._\n"
            f"⚠️ _Bukan financial advice._"
        )
        await update.message.reply_photo(
            photo      = chart_buf,
            caption    = caption,
            parse_mode = "Markdown",
            reply_markup = _web_app_markup(),
        )
    except Exception as e:
        logger.error(f"cmd_chart error: {e}", exc_info=True)
        await update.message.reply_text("❌ Gagal generate chart.", parse_mode="Markdown")


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tf    = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    htf_n = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, f"{HTF_GRANULARITY}s")
    text = (
        f"📖 *Panduan XAU/USD Fibonacci Scalping Bot*\n\n"
        f"*Cara Kerja Multi-Timeframe:*\n"
        f"1. Bot memantau *{htf_n}* untuk analisis tren utama\n"
        f"2. Tren ditentukan via EMA21, EMA50, EMA200 + HH/HL/LH/LL\n"
        f"3. Fibonacci dihitung dari swing high–low terbaru\n"
        f"4. Bot menunggu harga *retrace* ke *Golden Zone 61.8%–78.6%*\n"
        f"5. Saat candle *rejection* muncul di zona → sinyal dikirim ke Telegram\n"
        f"6. TP di *0%* (Swing High/Low) | SL di *100%* (swing extremity)\n"
        f"7. Bot tracking otomatis hingga TP atau SL tercapai\n\n"
        f"*Commands:*\n"
        f"/start  — Info bot\n"
        f"/status — Status tracking saat ini\n"
        f"/trend  — Analisis trend multi-timeframe\n"
        f"/chart  — Chart Fibonacci terkini\n"
        f"/stats  — Statistik win/lose\n"
        f"/chatid — Chat ID\n"
        f"/help   — Panduan ini\n\n"
        f"⚠️ _Bot ini hanya alat bantu analisis. Selalu gunakan manajemen risiko yang baik._"
    )
    await update.message.reply_text(text, parse_mode="Markdown",
                                    reply_markup=_web_app_markup())


# ══════════════════════════════════════════════════════════════
# STARTUP NOTIFICATION
# ══════════════════════════════════════════════════════════════

async def startup_notification(app: Application):
    tf    = TIMEFRAME_DISPLAY.get(GRANULARITY, f"{GRANULARITY}s")
    htf_n = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, f"{HTF_GRANULARITY}s")
    mkt   = market_status_str()
    msg = (
        f"🤖 *XAU/USD Fibonacci Scalping Bot — AKTIF*\n\n"
        f"📊 Pair: *XAU/USD (Gold)*\n"
        f"📋 Entry TF: *{tf}*  |  Trend TF: *{htf_n}*\n"
        f"🕐 Waktu: `{now_wib_str()}`\n"
        f"{mkt}\n\n"
        f"🔄 Bot berjalan 24/7 — otomatis diam saat weekend,\n"
        f"langsung aktif kembali saat market buka. 🚀"
    )
    try:
        await app.bot.send_message(
            chat_id      = TELEGRAM_CHAT_ID,
            text         = msg,
            parse_mode   = "Markdown",
            reply_markup = _web_app_markup(),
        )
    except Exception as e:
        logger.error(f"Startup notification failed: {e}")


# ══════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════

async def run_deriv_clients():
    """Launch M5 (entry) and M15 (trend) clients per symbol."""
    clients = []
    for symbol in SYMBOLS:
        m5_client = DerivClient(
            symbol, on_candle_update,
            granularity=GRANULARITY,
            candle_count=CANDLE_COUNT,
            label="M5",
        )
        m15_client = DerivClient(
            symbol, on_htf_candle_update,
            granularity=HTF_GRANULARITY,
            candle_count=HTF_CANDLE_COUNT,
            label="M15",
        )
        clients.extend([m5_client, m15_client])

    active_clients.extend(clients)
    # return_exceptions=True — if one WS drops, others keep running
    await asyncio.gather(
        *[asyncio.create_task(c.start()) for c in clients],
        return_exceptions=True,
    )


async def keepalive_pinger():
    """
    Self-ping the health endpoint every 3 minutes.
    Keeps the deployment VM alive and ensures health checks always pass.
    """
    port = int(os.environ.get("PORT", 5000))
    url  = f"http://127.0.0.1:{port}/ping"
    await asyncio.sleep(15)
    while True:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                    logger.debug(f"[Keepalive] /ping → {resp.status}")
        except Exception as e:
            logger.debug(f"[Keepalive] ping failed: {e}")
        await asyncio.sleep(180)


async def daily_stats_reporter():
    """
    Send daily trading statistics summary at 17:00 WIB (10:00 UTC).
    """
    global bot_app
    while True:
        try:
            import datetime as _dt
            now_utc = _dt.datetime.utcnow()
            target  = now_utc.replace(hour=10, minute=0, second=0, microsecond=0)
            if now_utc >= target:
                target += _dt.timedelta(days=1)
            wait_secs = (target - now_utc).total_seconds()
            await asyncio.sleep(wait_secs)

            if bot_app is None:
                continue

            lines = ["📊 *Laporan Harian XAU/USD Bot*\n", f"🕐 `{now_wib_str()}` (17:00 WIB)\n"]
            has_activity = False
            for symbol in SYMBOLS:
                st = stats[symbol]
                if st["total"] == 0:
                    continue
                has_activity = True
                sym_name = SYMBOL_DISPLAY.get(symbol, symbol)
                winrate  = round(st["win"] / st["total"] * 100, 1)
                bar_w    = "▰" * round(winrate / 10) + "▱" * (10 - round(winrate / 10))
                lines.append(
                    f"*{sym_name}*\n"
                    f"  ✅ WIN  : `{st['win']}`\n"
                    f"  ❌ LOSE : `{st['lose']}`\n"
                    f"  📈 Total: `{st['total']}`\n"
                    f"  🎯 Winrate: `{bar_w}` {winrate}%\n"
                )

            if not has_activity:
                lines.append("_Tidak ada trade hari ini._\n")

            lines.append("\n🔄 _Bot terus berjalan mencari sinyal berikutnya..._")

            await bot_app.bot.send_message(
                chat_id    = TELEGRAM_CHAT_ID,
                text       = "\n".join(lines),
                parse_mode = "Markdown",
                reply_markup = _web_app_markup(),
            )
            logger.info("📊 Daily stats report sent.")

        except Exception as e:
            logger.error(f"daily_stats_reporter error: {e}")
            await asyncio.sleep(3600)


async def _safe_forever(name: str, coro_fn):
    """
    Run a coroutine forever, restarting automatically on any crash.
    This prevents a single task failure from bringing down the whole bot.
    """
    while True:
        try:
            await coro_fn()
            # Returned without error — shouldn't happen for infinite-loop tasks
            logger.warning(f"[Task:{name}] exited unexpectedly, restarting in 5s...")
        except asyncio.CancelledError:
            raise  # Honour cancellation — do not restart
        except Exception as e:
            logger.error(
                f"[Task:{name}] crashed — {type(e).__name__}: {e} — restarting in 5s"
            )
        await asyncio.sleep(5)


async def main():
    global bot_app

    if not TELEGRAM_BOT_TOKEN:
        logger.error("❌ TELEGRAM_BOT_TOKEN belum diset!")
        return
    if not TELEGRAM_CHAT_ID:
        logger.error("❌ TELEGRAM_CHAT_ID belum diset!")
        return

    tf    = TIMEFRAME_DISPLAY.get(GRANULARITY, GRANULARITY)
    htf_n = TIMEFRAME_DISPLAY.get(HTF_GRANULARITY, HTF_GRANULARITY)

    logger.info("🚀 Starting XAU/USD Fibonacci Scalping Bot...")
    logger.info(f"   Symbol      : XAU/USD (frxXAUUSD)")
    logger.info(f"   Entry TF    : {tf}  (signals + tracking)")
    logger.info(f"   Trend TF    : {htf_n}  (HTF filter)")
    logger.info(f"   Mode        : Unlimited signals + TP/SL tracking")
    logger.info(f"   Web App     : {WEB_APP_URL or 'Not configured'}")

    bot_app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    bot_app.add_handler(CommandHandler("start",  cmd_start))
    bot_app.add_handler(CommandHandler("status", cmd_status))
    bot_app.add_handler(CommandHandler("trend",  cmd_trend))
    bot_app.add_handler(CommandHandler("chart",  cmd_chart))
    bot_app.add_handler(CommandHandler("stats",  cmd_stats))
    bot_app.add_handler(CommandHandler("chatid", cmd_chatid))
    bot_app.add_handler(CommandHandler("help",   cmd_help))

    await bot_app.initialize()
    await bot_app.start()
    await startup_notification(bot_app)

    # ── SIGTERM: register but do NOT stop the bot ─────────────────
    # Replit Autoscale sends SIGTERM repeatedly as a readiness/rotation
    # probe.  If we exit on SIGTERM, Flask dies and health checks fail.
    # We IGNORE SIGTERM so the process stays alive and health checks
    # always pass.  Replit will send SIGKILL when it truly needs to stop
    # the process (e.g., replacing with a newer version), which is fine
    # — the new process re-establishes all connections from scratch.
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGTERM, lambda: logger.info(
            "🔕 SIGTERM received — ignored (health checks must stay green)"
        ))
    except NotImplementedError:
        signal.signal(signal.SIGTERM, lambda *_: None)  # Windows fallback

    # ── Run all background tasks forever (auto-restart on crash) ──
    await asyncio.gather(
        bot_app.updater.start_polling(drop_pending_updates=True),
        _safe_forever("deriv_ws",    run_deriv_clients),
        _safe_forever("watchdog",    market_watchdog),
        _safe_forever("keepalive",   keepalive_pinger),
        _safe_forever("daily_stats", daily_stats_reporter),
        return_exceptions=True,
    )

    logger.info("✅ All tasks stopped.")


def _reset_state():
    """Clear runtime state before a bot restart."""
    global bot_app
    bot_app = None
    active_signals.clear()
    active_clients.clear()
    latest_df.clear()
    latest_htf_df.clear()
    latest_htf_trend.clear()
    _prev_htf_trend.clear()


if __name__ == "__main__":
    # ── Start Flask BEFORE anything else ─────────────────────────
    # Deployment health checks hit / the moment the VM starts.
    # Flask MUST respond from second 0 — starting it here (outside the
    # asyncio loop) guarantees it is always up, even during bot restarts.
    _port = int(os.environ.get("PORT", 5000))
    if not _flask_started:
        logger.info(f"🌐 Starting Flask web server on port {_port}...")
        web_app.start_in_thread(port=_port)
        _flask_started = True
        logger.info("✅ Flask server ready — health checks will pass.")

    restart_count = 0
    while True:
        try:
            asyncio.run(main())

            # ── main() returned after SIGTERM ─────────────────────
            # Replit Autoscale sends SIGTERM as a readiness probe and
            # expects the app to STAY ALIVE (restart internally).
            # We do NOT break here — we restart the bot loop so Flask
            # keeps answering health checks without interruption.
            restart_count = 0  # reset on clean exit
            logger.info("🔄 Bot restarting after clean stop (SIGTERM)...")
            _reset_state()
            time.sleep(3)

        except KeyboardInterrupt:
            logger.info("⛔ Bot dihentikan (KeyboardInterrupt).")
            break

        except Exception as e:
            restart_count += 1
            wait = min(10 * restart_count, 60)
            logger.error(
                f"⚠️ Bot crashed (#{restart_count}) [{type(e).__name__}]: {e}. "
                f"Restarting in {wait}s..."
            )
            _reset_state()
            time.sleep(wait)

    # Only KeyboardInterrupt breaks the loop — Flask daemon exits with main thread

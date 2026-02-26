# XAU/USD Fibonacci Scalping Bot — Multi-Timeframe

Bot Telegram otomatis yang memantau XAU/USD (Gold) secara real-time via Deriv WebSocket.
Mengirim sinyal trading berbasis Fibonacci Scalping dengan filter Multi-Timeframe (MTF).

## Arsitektur

```
main.py          — Orchestrator: Telegram bot, M5+M15 clients, signal tracking, keepalive
deriv_ws.py      — WebSocket client Deriv (supports configurable granularity per instance)
fibonacci.py     — Core logic: pivot detection, HTF trend analysis, Fibonacci, WICK-based entry
chart_maker.py   — Static chart image generator (matplotlib) untuk Telegram signal notifications
web_app.py       — Flask web server — Telegram Mini App (real-time interactive chart)
static/index.html— Frontend: LightweightCharts + EMA 21/50 + Fibonacci overlay + Help modal
config.py        — Centralized config (symbols, timeframes, strategy parameters)
market_hours.py  — Market hours checker (WIB timezone, Forex open/close)
```

## Multi-Timeframe Strategy (Strategi YouTube Pemula)

```
BUY  Setup:  1. Trend bullish (M15 konfirmasi)
             2. Harga retrace TURUN ke Golden Zone 61.8%–78.6%
             3. Candle REJECTION muncul (wick sentuh zona, close bullish ↑)
             4. Entry BUY → TP ke -27% extension | SL di 100% (swing low)

SELL Setup:  1. Trend bearish (M15 konfirmasi)
             2. Harga retrace NAIK ke Golden Zone 61.8%–78.6%
             3. Candle REJECTION muncul (wick sentuh zona, close bearish ↓)
             4. Entry SELL → TP ke -27% extension | SL di 100% (swing high)
```

```
M15 (Trend TF)  → Authoritative trend direction using:
                   • EMA 21, EMA 50, EMA 200 alignment
                   • Higher-high / higher-low structure
                   • Trend scoring system (0–100% strength)
                   • Trend flip → instant Telegram notification + Mini App flash

M5  (Entry TF)  → Fibonacci entry when:
                   • M15 dictates direction (no M5 trend alignment required)
                   • Candle WICK (low/high) touches 61.8%–78.6% Golden Zone
                   • BUY: low enters zone + candle closes BULLISH (rejection)
                   • SELL: high enters zone + candle closes BEARISH (rejection)
```

## Entry Signal Logic (Golden Zone — Rejection Candle)

- **Entry Zone**: 61.8%–78.6% Fibonacci retracement (Golden Zone)
- **BUY**: candle LOW enters zone (<=61.8% + tolerance) AND close > open (bullish rejection)
- **SELL**: candle HIGH enters zone (>=61.8% - tolerance) AND close < open (bearish rejection)
- Close must not have crashed well past the zone (prevents false signals)

## Fibonacci Scalping Parameters

- **Entry**: 61.8%–78.6% Golden Zone (rejection candle confirmation)
- **Take Profit**: −27% extension (beyond swing high/low)
- **Stop Loss**: 100% level (swing extremity — trade invalid if exceeded)
- **Mode**: Unlimited signals, automatic TP/SL tracking

## Chart Features (Web Mini App)

- Candlestick chart (M5, 200 bars)
- EMA 21 (cyan) + EMA 50 (amber) overlaid
- Fibonacci levels always visible: Entry 61.8% (blue), 78.6% (purple), TP −27%, SL 100%
- Golden Zone highlight (61.8%–78.6% shaded area)
- Background Fibonacci structure (0%, 23.6%, 38.2%, 50%)
- Swing High/Low markers (H ↓ / L ↑)
- State guide strip: SCANNING / WAITING / ZONE ALERT / ACTIVE TRADE
- Wick detection badge shown when zone is touched
- ❓ Help modal with beginner-friendly guide (Panduan Pemula)
- M15 trend badge with strength bar (UP / DOWN / SIDE)
- Live P&L display during active trades
- Sound alerts + browser push notifications
- Full touch interaction: pinch-zoom, swipe, price-axis drag

## Signal Spam Prevention (Anti-Spam Fix)

- Sinyal HANYA dikirim saat candle M5 BARU mulai (candle sebelumnya resmi tertutup)
- `new_candle=True` flag dikirim dari `deriv_ws.py` ke `on_candle_update` di `main.py`
- `check_entry_signal` dipanggil maksimal 1x per candle close (bukan setiap tick)
- Sinyal dicek menggunakan `df.iloc[:-1]` (candle yang sudah tertutup, bukan yang sedang terbentuk)
- Post-trade cooldown: setelah WIN/LOSE, skip 2 candle sebelum scan ulang
- Ini mencegah: spam sinyal, sinyal yang langsung lose dalam 1 detik, entry berulang di zona yang sama

## Deployment (VM Always-Running)

- **CRITICAL FIX**: Flask starts in `__main__` block BEFORE `asyncio.run(main())` is called
  — This ensures health checks at `/` pass immediately from first second, even during asyncio startup
- Logging uses `stdout` (not stderr) so deployment logs show `[Info]` not `[Error]`
- SIGTERM handler exits gracefully (break) instead of restarting — deployment system handles restarts
- Auto-restart loop in `__main__` only handles `BaseException` crashes (not SIGTERM)
- Self-ping keepalive every 3 minutes via `keepalive_pinger()`
- Port mapped: localPort 5000 → externalPort 80
- 24/7 operation with auto-reconnect on WebSocket drops
- Health endpoints: `/` (index.html), `/health` (JSON), `/ping` (text) — all return 200

## Development Workflow Note

The development workflow (Run button) will sleep when no browser tab is actively open to the Replit workspace (free tier behavior). This is expected. The bot IS stable — confirmed running 3+ minutes in manual test with successful signal (BUY → WIN). For always-on 24/7 operation, use the Deployment (Publish button), not the development workflow.

## Telegram Commands

- `/start`  — Info bot + strategi MTF
- `/status` — Status tracking + HTF trend info
- `/trend`  — Analisis trend M15 detail (EMA, strength, direction)
- `/chart`  — Kirim chart Fibonacci terkini (tanpa perlu tunggu sinyal)
- `/stats`  — Statistik WIN/LOSE sesi
- `/chatid` — Tampilkan Chat ID
- `/help`   — Panduan lengkap

## Chart Features (Telegram Image & Web Mini App)

- Candlestick chart with EMA 21 (orange) + EMA 50 (purple) overlay
- RSI(14) subplot at bottom — overbought/oversold zones highlighted
- Fibonacci levels: 0% (TP, green), 61.8% (entry, blue), 78.6% (zone, purple), 100% (SL, red)
- Golden Zone (61.8%–78.6%) shaded highlight
- Swing High/Low markers with diagonal reference line
- `/chart` command: instant status chart any time (without needing a signal)

## Bonus Features (Added)

- **RSI panel** on all signal charts — confirms momentum before entry
- **EMA 21 & EMA 50** lines on all charts — visual trend confirmation
- **/chart command** — request current Fibonacci chart on demand at any time
- **Daily stats report** — automatic summary sent at 17:00 WIB (10:00 UTC) every day
- **Better logging** — stdout logging so deployment dashboard shows `[Info]` (not `[Error]`)
- **Flask-first startup** — health checks pass from second 1, before asyncio initializes

## Environment Secrets

| Key | Keterangan |
|-----|-----------|
| TELEGRAM_BOT_TOKEN | Token bot dari BotFather |
| TELEGRAM_CHAT_ID | Chat ID tujuan sinyal |
| DERIV_API_TOKEN | Token Deriv untuk akses forex real-time |

## Config Variables (env-overridable)

| Variable | Default | Keterangan |
|----------|---------|-----------|
| GRANULARITY | 300 | M5 entry timeframe (seconds) |
| HTF_GRANULARITY | 900 | M15 trend timeframe (seconds) |
| CANDLE_COUNT | 200 | M5 history count |
| HTF_CANDLE_COUNT | 100 | M15 history count |
| ENTRY_ZONE_TOLERANCE | 0.002 | Fibonacci entry zone tolerance (0.2%) |
| PORT | 5000 | Flask server port |

## Dependencies

- python-telegram-bot[all]==20.7
- websockets==12.0
- pandas==2.1.4
- numpy==1.26.3
- matplotlib==3.8.2
- mplfinance==0.12.10b0
- Pillow==10.2.0
- python-dotenv==1.0.0
- flask==3.0.0
- aiohttp==3.9.1

## Catatan Teknis

Ada konflik antara package `telegram` (stub v0.0.1) dan `python-telegram-bot`. Jika terjadi konflik, jalankan:
```bash
python3 -c "
import urllib.request, zipfile, io
url = 'https://files.pythonhosted.org/packages/e7/69/285c31caff09a10ce932711a63835775ed7c503783bd808a837ce803f055/python_telegram_bot-20.7-py3-none-any.whl'
with urllib.request.urlopen(url, timeout=60) as r: data = r.read()
with zipfile.ZipFile(io.BytesIO(data)) as z:
    content = z.read('telegram/__init__.py')
    open('/home/runner/workspace/.pythonlibs/lib/python3.11/site-packages/telegram/__init__.py', 'wb').write(content)
print('Fixed!')
"
```

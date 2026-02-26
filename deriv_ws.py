import asyncio
import json
import logging
import websockets
import pandas as pd
from config import DERIV_WS_URL, DERIV_API_TOKEN, CANDLE_COUNT, GRANULARITY
from market_hours import is_market_open, seconds_until_open

logger = logging.getLogger(__name__)


class DerivClient:
    """
    WebSocket client for Deriv API.
    Supports configurable granularity — run multiple instances for MTF analysis.
    Signals only processed after a NEW live candle forms (post-historical load).

    new_candle flag: True only when a NEW candle just started (previous just closed).
    Signal scanning should only run when new_candle=True to prevent spam.
    """

    def __init__(self, symbol: str, on_candle_update,
                 granularity: int = GRANULARITY,
                 candle_count: int = CANDLE_COUNT,
                 label: str = ""):
        self.symbol           = symbol
        self.on_candle_update = on_candle_update
        self.granularity      = granularity
        self.candle_count     = candle_count
        self.label            = label or f"G{granularity}"
        self.ws               = None
        self.candles_df       = pd.DataFrame()
        self._running         = False
        self._req_id          = 1
        self._authorized      = False
        self._last_hist_epoch = 0
        self._live_ready      = False
        self._new_candle      = False   # True only when a new candle epoch starts

    @property
    def _tag(self):
        return f"{self.symbol}|{self.label}"

    async def start(self):
        self._running  = True
        retry_delay    = 5
        _closed_logged = False

        while self._running:
            if not is_market_open():
                if not _closed_logged:
                    wait_secs = seconds_until_open()
                    hours, mins = wait_secs // 3600, (wait_secs % 3600) // 60
                    logger.info(
                        f"[{self._tag}] 🌙 Market tutup. "
                        f"Buka Senin ~05:00 WIB (~{hours}j {mins}m lagi)."
                    )
                    _closed_logged = True
                    if not self.candles_df.empty:
                        await self.on_candle_update(
                            self.symbol, self.candles_df.copy(),
                            live=False, market_open=False, new_candle=False,
                        )
                await asyncio.sleep(60)
                continue

            if _closed_logged:
                logger.info(f"[{self._tag}] 🟢 Market buka! Reconnecting...")
                _closed_logged = False
                retry_delay    = 5

            try:
                logger.info(f"[{self._tag}] Connecting to Deriv WebSocket...")
                async with websockets.connect(
                    DERIV_WS_URL,
                    ping_interval=30,
                    ping_timeout=10,
                ) as ws:
                    self.ws               = ws
                    self._authorized      = False
                    self._live_ready      = False
                    self._last_hist_epoch = 0
                    self._new_candle      = False
                    retry_delay           = 5
                    logger.info(f"[{self._tag}] Connected ✓")

                    if DERIV_API_TOKEN:
                        await self._authorize()
                    else:
                        await self._fetch_history()
                        await self._subscribe_candles()

                    async for raw_msg in ws:
                        if not self._running:
                            break
                        if not is_market_open():
                            logger.info(f"[{self._tag}] 🌙 Market tutup. Disconnect.")
                            break
                        await self._handle_message(raw_msg)

            except websockets.ConnectionClosed as e:
                if is_market_open():
                    logger.warning(
                        f"[{self._tag}] WS closed: {e}. "
                        f"Reconnecting in {retry_delay}s..."
                    )
            except Exception as e:
                logger.error(f"[{self._tag}] Error: {e}. Reconnecting in {retry_delay}s...")

            if self._running and is_market_open():
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 60)

    async def stop(self):
        self._running = False
        if self.ws:
            await self.ws.close()

    def _next_req_id(self) -> int:
        self._req_id += 1
        return self._req_id

    async def _send(self, payload: dict):
        if self.ws:
            await self.ws.send(json.dumps(payload))

    async def _authorize(self):
        logger.info(f"[{self._tag}] Authorizing with Deriv API Token...")
        await self._send({
            "authorize": DERIV_API_TOKEN,
            "req_id":    self._next_req_id(),
        })

    async def _fetch_history(self):
        await self._send({
            "ticks_history": self.symbol,
            "granularity":   self.granularity,
            "style":         "candles",
            "count":         self.candle_count,
            "end":           "latest",
            "req_id":        self._next_req_id(),
        })

    async def _subscribe_candles(self):
        await self._send({
            "ticks_history": self.symbol,
            "granularity":   self.granularity,
            "style":         "candles",
            "count":         1,
            "end":           "latest",
            "subscribe":     1,
            "req_id":        self._next_req_id(),
        })

    async def _handle_message(self, raw: str):
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return

        msg_type = msg.get("msg_type")

        if "error" in msg:
            logger.error(f"[{self._tag}] API error: {msg['error']['message']}")
            return

        if msg_type == "authorize":
            account = msg.get("authorize", {})
            logger.info(f"[{self._tag}] ✅ Authorized as: {account.get('email', 'unknown')}")
            self._authorized = True
            await self._fetch_history()
            await self._subscribe_candles()

        elif msg_type == "candles":
            candles = msg.get("candles", [])
            if candles:
                self.candles_df       = self._parse_candles(candles)
                self._last_hist_epoch = int(candles[-1]["epoch"])
                self._live_ready      = False
                self._new_candle      = False
                logger.info(
                    f"[{self._tag}] Loaded {len(self.candles_df)} historical candles "
                    f"(last epoch: {self._last_hist_epoch})"
                )
                await self.on_candle_update(
                    self.symbol, self.candles_df.copy(),
                    live=False, market_open=True, new_candle=False,
                )

        elif msg_type == "ohlc":
            ohlc = msg.get("ohlc", {})
            if not ohlc:
                return

            open_time = int(ohlc.get("open_time", ohlc.get("epoch")))

            # _update_or_append sets self._new_candle = True when a NEW candle opens
            self._update_or_append(ohlc)

            if not self._live_ready:
                if open_time > self._last_hist_epoch:
                    self._live_ready = True
                    self._new_candle = True   # First live candle counts as new
                    logger.info(
                        f"[{self._tag}] 🟢 Live mode aktif — "
                        f"candle baru open_time={open_time}"
                    )
                else:
                    await self.on_candle_update(
                        self.symbol, self.candles_df.copy(),
                        live=False, market_open=True, new_candle=False,
                    )
                    return

            if len(self.candles_df) >= 30:
                await self.on_candle_update(
                    self.symbol, self.candles_df.copy(),
                    live=True, market_open=True, new_candle=self._new_candle,
                )
            # Reset new_candle flag after firing — only True once per candle close
            self._new_candle = False

    def _parse_candles(self, candles: list) -> pd.DataFrame:
        rows = []
        for c in candles:
            rows.append({
                "time":  pd.to_datetime(c["epoch"], unit="s"),
                "open":  float(c["open"]),
                "high":  float(c["high"]),
                "low":   float(c["low"]),
                "close": float(c["close"]),
            })
        return pd.DataFrame(rows).sort_values("time").reset_index(drop=True)

    def _update_or_append(self, ohlc: dict):
        if self.candles_df.empty:
            return

        candle_start = int(ohlc.get("open_time", ohlc.get("epoch")))
        ts = pd.to_datetime(candle_start, unit="s")
        new_row = {
            "time":  ts,
            "open":  float(ohlc["open"]),
            "high":  float(ohlc["high"]),
            "low":   float(ohlc["low"]),
            "close": float(ohlc["close"]),
        }

        last_time = self.candles_df["time"].iloc[-1]

        if ts == last_time:
            # Same candle — just update OHLC values
            for col in ["open", "high", "low", "close"]:
                self.candles_df.loc[self.candles_df.index[-1], col] = new_row[col]
            self._new_candle = False
        else:
            # NEW candle opened — the previous candle just closed
            self._new_candle = True
            self.candles_df = pd.concat(
                [self.candles_df, pd.DataFrame([new_row])],
                ignore_index=True
            )
            if len(self.candles_df) > self.candle_count * 2:
                self.candles_df = self.candles_df.tail(self.candle_count).reset_index(drop=True)

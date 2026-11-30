"""Deterministic streaming analytics for 1m scalping research. Not a predictive ML model."""
import asyncio
import math
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any
import httpx
from app.config import settings


def _sma(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def _rsi(values: list[float], period: int = 14) -> float | None:
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes[-period:]]
    losses = [max(-x, 0.0) for x in changes[-period:]]
    avg_gain, avg_loss = sum(gains) / period, sum(losses) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def _atr(candles: list[dict[str, float]], period: int = 14) -> float | None:
    if len(candles) < period + 1:
        return None
    ranges = []
    for prev, cur in zip(candles[-period-1:-1], candles[-period:]):
        ranges.append(max(cur["high"] - cur["low"], abs(cur["high"] - prev["close"]),
                          abs(cur["low"] - prev["close"])))
    return sum(ranges) / period


def _vwap(candles: list[dict[str, float]], period: int = 20) -> float | None:
    sample = candles[-period:]
    volume = sum(x["volume"] for x in sample)
    if volume <= 0:
        return None
    return sum(((x["high"] + x["low"] + x["close"]) / 3) * x["volume"] for x in sample) / volume


class MarketAnalytics:
    """Consumes live events and maintains bounded per-market/symbol features and signals."""

    def __init__(self, max_symbols: int = 100, candle_history: int = 120, trade_history: int = 200):
        self.max_symbols = max_symbols
        self.candle_history = candle_history
        self.trade_history = trade_history
        self.states: dict[str, dict[str, Any]] = {}
        self.last_updated: str | None = None
        self.event_count = 0
        self.latest_events: dict[str, dict[str, Any]] = {}

    def ingest(self, event: dict[str, Any]) -> None:
        if event.get("type") != "market_event":
            return
        market, symbol, kind = event.get("market"), event.get("symbol"), event.get("kind")
        if not market or not symbol:
            return
        # Binance routes Futures bookTicker on /public and candles/trades/markPrice on /market.
        # Merge both routes into one analytics state per futures symbol.
        state_market = "futures_market" if market in {"futures_public", "futures_market"} else market
        key = f"{state_market}:{symbol}"
        if key not in self.states:
            if len(self.states) >= self.max_symbols:
                oldest = min(self.states, key=lambda k: self.states[k].get("last_event_epoch", 0))
                del self.states[oldest]
            self.states[key] = {"market": state_market, "symbol": symbol, "candles": deque(maxlen=self.candle_history),
                "trades": deque(maxlen=self.trade_history), "book": None, "mark": None,
                "last_price": None, "last_event_epoch": 0,
                "last_book_epoch": 0, "last_candle_epoch": 0, "last_trade_epoch": 0, "last_mark_epoch": 0,
                "last_book_at": None, "last_candle_at": None, "last_trade_at": None, "last_mark_at": None,
                "last_depth_epoch": 0, "last_depth_at": None, "depth": None,
                "signal": "insufficient_data"}
        state = self.states[key]
        if kind in {"mark_price", "book_ticker", "depth_snapshot"}:
            event_key = f"{market}:{symbol}:{kind}"
            max_events = self.max_symbols * 3
            if event_key not in self.latest_events and len(self.latest_events) >= max_events:
                self.latest_events.pop(next(iter(self.latest_events)))
            self.latest_events[event_key] = event
        now = time.time()
        received_at = event.get("received_at") or datetime.now(timezone.utc).isoformat()
        state["last_event_epoch"] = now
        state["last_event_at"] = received_at
        payload = event.get("payload", {})
        if kind == "book_ticker":
            state["last_book_epoch"] = now
            state["last_book_at"] = received_at
        elif kind == "agg_trade":
            state["last_trade_epoch"] = now
            state["last_trade_at"] = received_at
        elif kind == "kline" and payload.get("is_closed"):
            state["last_candle_epoch"] = now
            state["last_candle_at"] = received_at
        elif kind == "mark_price":
            state["last_mark_epoch"] = now
            state["last_mark_at"] = received_at
        elif kind == "depth_snapshot":
            state["last_depth_epoch"] = now
            state["last_depth_at"] = received_at

        if kind == "depth_snapshot":
            state["depth"] = payload
        elif kind == "book_ticker":
            state["book"] = payload
            if payload.get("bid") and payload.get("ask"):
                state["last_price"] = (float(payload["bid"]) + float(payload["ask"])) / 2
        elif kind == "agg_trade":
            state["trades"].append(payload)
            if payload.get("price"):
                state["last_price"] = float(payload["price"])
        elif kind == "kline" and payload.get("is_closed"):
            candle = {k: float(payload[k]) for k in ("open", "high", "low", "close", "volume")}
            candle["open_time"] = int(payload.get("open_time") or 0)
            state["candles"].append(candle)
            state["last_price"] = candle["close"]
        elif kind == "mark_price":
            state["mark"] = payload
            state["last_price"] = float(payload.get("mark_price") or state.get("last_price") or 0)
        self.event_count += 1
        self.last_updated = state["last_event_at"]
        self._recalculate(state)

    def _recalculate(self, state: dict[str, Any]) -> None:
        candles = list(state["candles"])
        trades = list(state["trades"])
        book = state.get("book") or {}
        mark = state.get("mark") or {}
        if len(candles) < 21:
            state["signal"] = "insufficient_data"
            state["features"] = {"closed_1m_candles": len(candles)}
            return
        closes = [c["close"] for c in candles]
        volumes = [c["volume"] for c in candles]
        fast, slow = _sma(closes, 9), _sma(closes, 21)
        momentum = ((closes[-1] / closes[-6]) - 1) * 100 if closes[-6] else 0
        avg_volume = sum(volumes[-21:-1]) / 20
        volume_ratio = volumes[-1] / avg_volume if avg_volume else 0
        rsi = _rsi(closes, 14)
        atr = _atr(candles, 14)
        vwap = _vwap(candles, 20)
        buy_quote = sum(float(t.get("quote_quantity", 0)) for t in trades if t.get("aggressor") == "buy")
        sell_quote = sum(float(t.get("quote_quantity", 0)) for t in trades if t.get("aggressor") == "sell")
        total_flow = buy_quote + sell_quote
        buy_ratio = buy_quote / total_flow if total_flow else 0.5
        imbalance = float(book.get("book_imbalance", 0) or 0)
        spread = book.get("spread_bps")
        spread = float(spread) if spread is not None else None
        price = float(state.get("last_price") or closes[-1])
        trend = "bullish" if fast is not None and fast > slow else "bearish"
        long_score = 0
        short_score = 0
        long_score += 25 if trend == "bullish" else 0
        short_score += 25 if trend == "bearish" else 0
        long_score += 20 if momentum > 0.03 else 0
        short_score += 20 if momentum < -0.03 else 0
        long_score += 15 if volume_ratio >= 1.1 else 0
        short_score += 15 if volume_ratio >= 1.1 else 0
        long_score += 15 if imbalance >= 0.08 else 0
        short_score += 15 if imbalance <= -0.08 else 0
        long_score += 15 if buy_ratio >= 0.55 else 0
        short_score += 15 if buy_ratio <= 0.45 else 0
        long_score += 10 if vwap is not None and price >= vwap else 0
        short_score += 10 if vwap is not None and price <= vwap else 0
        now_epoch = time.time()
        book_age = now_epoch - float(state.get("last_book_epoch", 0))
        candle_age = now_epoch - float(state.get("last_candle_epoch", 0))
        book_fresh = 0 <= book_age <= settings.max_scalp_signal_age_seconds
        candle_fresh = 0 <= candle_age <= settings.max_scalp_candle_age_seconds
        market = state["market"]
        mark_age = now_epoch - float(state.get("last_mark_epoch", 0))
        mark_fresh = (0 <= mark_age <= settings.max_futures_mark_age_seconds) if market == "futures_market" else True
        stream_fresh = book_fresh and candle_fresh and mark_fresh
        spread_ok = spread is not None and spread <= settings.max_scalp_spread_bps
        if not spread_ok or not stream_fresh:
            long_score = short_score = 0
        if rsi is not None:
            if rsi >= 75:
                long_score = 0
            if rsi <= 25:
                short_score = 0
        signal = "no_trade"
        side_score = max(long_score, short_score)
        if side_score >= settings.min_scalp_signal_score:
            signal = "long_watch" if long_score > short_score else "short_watch"
        funding = float(mark.get("funding_rate", 0) or 0)
        state["signal"] = signal
        state["features"] = {
            "last_price": price, "sma_9": fast, "sma_21": slow, "trend": trend,
            "momentum_5m_pct": round(momentum, 5), "volume_ratio": round(volume_ratio, 3),
            "rsi_14": round(rsi, 2) if rsi is not None else None,
            "atr_14": round(atr, 8) if atr is not None else None,
            "vwap_20": round(vwap, 8) if vwap is not None else None,
            "spread_bps": round(spread, 3) if spread is not None else None,
            "best_bid": float(book.get("bid", 0) or 0) or None,
            "best_ask": float(book.get("ask", 0) or 0) or None,
            "book_imbalance": round(imbalance, 4), "trade_buy_ratio": round(buy_ratio, 4),
            "buy_quote_flow": round(buy_quote, 4), "sell_quote_flow": round(sell_quote, 4),
            "long_score": long_score, "short_score": short_score,
            "funding_rate": funding if market.startswith("futures") else None,
            "mark_price": float(mark.get("mark_price", 0) or 0) if market.startswith("futures") else None,
            "next_funding_time": mark.get("next_funding_time") if market.startswith("futures") else None,
            "closed_1m_candles": len(candles),
            "book_age_seconds": round(book_age, 2) if book_age >= 0 else None,
            "candle_age_seconds": round(candle_age, 2) if candle_age >= 0 else None,
            "mark_age_seconds": round(mark_age, 2) if mark_age >= 0 else None,
            "book_fresh": book_fresh,
            "candle_fresh": candle_fresh,
            "mark_fresh": mark_fresh,
            "signal_fresh": stream_fresh and spread_ok,
            "last_book_at": state.get("last_book_at"),
            "last_candle_at": state.get("last_candle_at"),
            "last_mark_at": state.get("last_mark_at"),
            "depth_bid_quote": round(float((state.get("depth") or {}).get("bid_quote_depth", 0)), 4),
            "depth_ask_quote": round(float((state.get("depth") or {}).get("ask_quote_depth", 0)), 4),
            "depth_imbalance": round(
                (float((state.get("depth") or {}).get("bid_quote_depth", 0))
                 - float((state.get("depth") or {}).get("ask_quote_depth", 0)))
                / max(float((state.get("depth") or {}).get("bid_quote_depth", 0))
                      + float((state.get("depth") or {}).get("ask_quote_depth", 0)), 1e-12), 4
            ) if state.get("depth") else None,
            "last_depth_at": state.get("last_depth_at"),
            "depth_bids": (state.get("depth") or {}).get("bids", []),
            "depth_asks": (state.get("depth") or {}).get("asks", []),
            "depth_age_seconds": round(time.time() - float(state.get("last_depth_epoch", 0)), 2)
                if state.get("last_depth_epoch") else None,
        }

    def snapshot(self, market: str | None = None, include_inactive: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        result = []
        for state in self.states.values():
            if market and state["market"] != market:
                continue
            age = now - float(state.get("last_event_epoch", 0))
            if age > settings.market_stale_after_seconds:
                continue
            book_age = now - float(state.get("last_book_epoch", 0))
            candle_age = now - float(state.get("last_candle_epoch", 0))
            mark_age = now - float(state.get("last_mark_epoch", 0))
            mark_fresh = (0 <= mark_age <= settings.max_futures_mark_age_seconds) if state["market"] == "futures_market" else True
            fresh = (0 <= book_age <= settings.max_scalp_signal_age_seconds
                     and 0 <= candle_age <= settings.max_scalp_candle_age_seconds
                     and mark_fresh)
            signal = state.get("signal", "insufficient_data")
            if not fresh and not include_inactive:
                continue
            if not include_inactive and signal not in {"long_watch", "short_watch"}:
                continue
            result.append({"market": state["market"], "symbol": state["symbol"], "signal": signal,
                "features": state.get("features", {}), "last_event_at": state.get("last_event_at"),
                "age_seconds": round(age, 1),
                "book_age_seconds": round(book_age, 1) if state.get("last_book_epoch") else None,
                "candle_age_seconds": round(candle_age, 1) if state.get("last_candle_epoch") else None,
                "mark_age_seconds": round(mark_age, 1) if state.get("last_mark_epoch") else None,
                "signal_fresh": fresh})
        result.sort(key=lambda x: max(x["features"].get("long_score", 0), x["features"].get("short_score", 0)), reverse=True)
        return result


    async def warmup(self, spot_symbols: list[str], futures_symbols: list[str]) -> int:
        """Backfill closed 1m candles once per watched symbol; historical data is never marked live."""
        now_ms = int(time.time() * 1000)
        semaphore = asyncio.Semaphore(4)
        async with httpx.AsyncClient(timeout=12) as client:
            async def seed(market: str, symbol: str) -> int:
                key = f"{market}:{symbol}"
                state = self.states.get(key)
                if state and len(state["candles"]) >= 21:
                    return 0
                base = settings.binance_http_base if market == "spot" else settings.binance_futures_http_base
                endpoint = "/api/v3/klines" if market == "spot" else "/fapi/v1/klines"
                async with semaphore:
                    response = await client.get(f"{base.rstrip('/')}{endpoint}",
                        params={"symbol": symbol, "interval": "1m", "limit": 100})
                    response.raise_for_status()
                    rows = response.json()
                historical = []
                for row in rows if isinstance(rows, list) else []:
                    try:
                        if int(row[6]) >= now_ms:
                            continue
                        historical.append({"open_time": int(row[0]), "open": float(row[1]),
                            "high": float(row[2]), "low": float(row[3]), "close": float(row[4]),
                            "volume": float(row[5])})
                    except (IndexError, TypeError, ValueError):
                        continue
                if not historical:
                    return 0
                if state is None:
                    if len(self.states) >= self.max_symbols:
                        oldest = min(self.states, key=lambda k: self.states[k].get("last_event_epoch", 0))
                        del self.states[oldest]
                    state = {"market": market, "symbol": symbol, "candles": deque(maxlen=self.candle_history),
                        "trades": deque(maxlen=self.trade_history), "book": None, "mark": None,
                        "last_price": None, "last_event_epoch": 0,
                        "last_book_epoch": 0, "last_candle_epoch": 0, "last_trade_epoch": 0, "last_mark_epoch": 0,
                        "last_book_at": None, "last_candle_at": None, "last_trade_at": None, "last_mark_at": None,
                        "last_depth_epoch": 0, "last_depth_at": None, "depth": None,
                        "signal": "insufficient_data"}
                    self.states[key] = state
                merged = {c["open_time"]: c for c in list(state["candles"])}
                merged.update({c["open_time"]: c for c in historical})
                state["candles"] = deque(
                    sorted(merged.values(), key=lambda c: c["open_time"])[-self.candle_history:],
                    maxlen=self.candle_history)
                if state.get("last_price") is None:
                    state["last_price"] = state["candles"][-1]["close"]
                self._recalculate(state)
                # Do not update last_event_epoch: old candles do not prove that a live feed is fresh.
                return len(historical)

            tasks = [seed("spot", s) for s in dict.fromkeys(spot_symbols)]
            tasks += [seed("futures_market", s) for s in dict.fromkeys(futures_symbols)]
            results = await asyncio.gather(*tasks, return_exceptions=True) if tasks else []
        return sum(value for value in results if isinstance(value, int))

    def market_event_snapshot(self) -> list[dict[str, Any]]:
        """Latest event payloads used by the paper position monitor."""
        return list(self.latest_events.values())[-500:]

    async def run(self, hub) -> None:
        queue = hub.subscribe()
        try:
            while True:
                event = await queue.get()
                self.ingest(event)
        finally:
            hub.unsubscribe(queue)

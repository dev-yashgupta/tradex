"""Public Binance Spot and USD-M Futures WebSocket feeds with reconnect handling."""
import asyncio
import json
import random
import time
from collections import deque
from datetime import datetime, timezone
from urllib.parse import quote
from typing import Any

from app.config import settings


def build_stream_names(market: str, symbols: list[str]) -> list[str]:
    result = []
    for raw in symbols:
        symbol = raw.lower()
        if market == "spot":
            result.extend([f"{symbol}@bookTicker", f"{symbol}@depth20@100ms", f"{symbol}@aggTrade", f"{symbol}@kline_1m"])
        elif market == "futures_public":
            result.extend([f"{symbol}@bookTicker", f"{symbol}@depth20@100ms"])
        elif market == "futures_market":
            result.extend([f"{symbol}@aggTrade", f"{symbol}@markPrice@1s", f"{symbol}@kline_1m"])
        else:
            raise ValueError("Unknown market stream group")
    return result


def build_combined_url(base: str, streams: list[str]) -> str:
    if not streams:
        raise ValueError("At least one stream is required")
    return f"{base.rstrip('/')}/stream?streams={quote('/'.join(streams), safe='/@!_')}"


def normalize_market_message(market: str, message: dict[str, Any]) -> dict[str, Any] | None:
    stream = str(message.get("stream", ""))
    data = message.get("data", message)
    if not isinstance(data, dict):
        return None
    event_type = str(data.get("e", ""))
    if event_type == "serverShutdown":
        return {"type": "server_shutdown", "market": market}
    symbol = str(data.get("s", "")).upper()
    if not symbol:
        symbol = stream.split("@", 1)[0].upper() if "@" in stream else ""
    if not symbol:
        return None

    if "@depth" in stream or event_type == "depthUpdate" or ("bids" in data and "asks" in data):
        raw_bids = data.get("bids", data.get("b", []))
        raw_asks = data.get("asks", data.get("a", []))
        try:
            bids = [[float(level[0]), float(level[1])] for level in raw_bids[:20]
                    if len(level) >= 2 and float(level[0]) > 0 and float(level[1]) >= 0]
            asks = [[float(level[0]), float(level[1])] for level in raw_asks[:20]
                    if len(level) >= 2 and float(level[0]) > 0 and float(level[1]) >= 0]
        except (TypeError, ValueError, IndexError):
            return None
        if not bids or not asks:
            return None
        best_bid, best_ask = bids[0][0], asks[0][0]
        if best_ask < best_bid:
            return None
        payload = {
            "bids": bids, "asks": asks, "best_bid": best_bid, "best_ask": best_ask,
            "bid_quote_depth": sum(price * quantity for price, quantity in bids),
            "ask_quote_depth": sum(price * quantity for price, quantity in asks),
            "update_id": data.get("u", data.get("lastUpdateId")),
            "first_update_id": data.get("U"),
        }
        kind = "depth_snapshot"
    elif "@bookTicker" in stream or ("b" in data and "a" in data and "B" in data and "A" in data and "e" not in data):
        bid, ask = float(data.get("b", 0)), float(data.get("a", 0))
        bid_qty, ask_qty = float(data.get("B", 0)), float(data.get("A", 0))
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0
        payload = {"bid": bid, "ask": ask, "bid_qty": bid_qty, "ask_qty": ask_qty,
                   "spread_bps": ((ask - bid) / mid * 10000) if mid else None,
                   "book_imbalance": ((bid_qty - ask_qty) / (bid_qty + ask_qty)) if bid_qty + ask_qty else 0,
                   "update_id": data.get("u")}
        kind = "book_ticker"
    elif event_type in {"aggTrade", "trade"} or "@aggTrade" in stream:
        price, qty = float(data.get("p", 0)), float(data.get("q", 0))
        buyer_maker = bool(data.get("m", False))
        payload = {"price": price, "quantity": qty, "quote_quantity": price * qty,
                   "aggressor": "sell" if buyer_maker else "buy",
                   "trade_time": data.get("T", data.get("E")), "trade_id": data.get("a", data.get("t"))}
        kind = "agg_trade"
    elif event_type == "kline" or "@kline_" in stream:
        k = data.get("k", {})
        payload = {"interval": k.get("i"), "open_time": k.get("t"), "close_time": k.get("T"),
                   "open": float(k.get("o", 0)), "high": float(k.get("h", 0)),
                   "low": float(k.get("l", 0)), "close": float(k.get("c", 0)),
                   "volume": float(k.get("v", 0)), "quote_volume": float(k.get("q", 0)),
                   "trade_count": int(k.get("n", 0)), "is_closed": bool(k.get("x", False)),
                   "taker_buy_base_volume": float(k.get("V", 0)), "taker_buy_quote_volume": float(k.get("Q", 0))}
        kind = "kline"
    elif event_type in {"markPriceUpdate", "markPrice"} or "@markPrice" in stream:
        payload = {"mark_price": float(data.get("p", 0)), "index_price": float(data.get("i", 0)),
                   "funding_rate": float(data.get("r", 0)), "next_funding_time": data.get("T")}
        kind = "mark_price"
    elif event_type in {"24hrTicker", "24hrMiniTicker"}:
        payload = {"last_price": float(data.get("c", 0)), "change_pct": float(data.get("P", 0))}
        kind = "ticker"
    else:
        return None
    return {"type": "market_event", "market": market, "symbol": symbol, "kind": kind,
            "event_time": data.get("E", data.get("T")), "payload": payload}


class MarketDataHub:
    def __init__(self, queue_size: int = 300, history_size: int = 300, max_tracked_symbols: int = 200):
        self.queue_size = queue_size
        self.max_tracked_symbols = max(1, max_tracked_symbols)
        self._symbol_last_seen: dict[str, float] = {}
        self.latest: dict[str, dict[str, Any]] = {}
        self.status: dict[str, dict[str, Any]] = {}
        self.recent: deque[dict[str, Any]] = deque(maxlen=history_size)
        self.subscribers: set[asyncio.Queue] = set()
        self.trade_flow: dict[str, deque[float]] = {}

    async def publish(self, event: dict[str, Any]) -> None:
        event = {**event, "received_at": datetime.now(timezone.utc).isoformat()}
        if event.get("type") == "market_event":
            market, symbol, kind = event["market"], event["symbol"], event["kind"]
            symbol_key = f"{market}:{symbol}"
            if symbol_key not in self._symbol_last_seen and len(self._symbol_last_seen) >= self.max_tracked_symbols:
                oldest = min(self._symbol_last_seen, key=self._symbol_last_seen.get)
                self._symbol_last_seen.pop(oldest, None)
                self.trade_flow.pop(oldest, None)
                for cached_key in [key for key in self.latest if key.startswith(oldest + ":")]:
                    self.latest.pop(cached_key, None)
            self._symbol_last_seen[symbol_key] = time.monotonic()
            if kind == "agg_trade":
                key = f"{market}:{symbol}"
                flow = self.trade_flow.setdefault(key, deque(maxlen=200))
                signed = float(event["payload"]["quote_quantity"])
                if event["payload"]["aggressor"] == "sell":
                    signed = -signed
                flow.append(signed)
                buy = sum(x for x in flow if x > 0)
                sell = -sum(x for x in flow if x < 0)
                event["payload"]["flow_buy_quote"] = buy
                event["payload"]["flow_sell_quote"] = sell
                event["payload"]["flow_buy_ratio"] = buy / (buy + sell) if buy + sell else 0
            self.latest[f"{market}:{symbol}:{kind}"] = event
            self.recent.append(event)
            feed = {"spot": "spot", "futures_public": "futures_public", "futures_market": "futures_market"}.get(market, market)
            status = self.status.setdefault(feed, {"feed": feed, "reconnects": 0})
            status["last_event_at"] = event["received_at"]
            status["last_event_kind"] = kind
            status["last_symbol"] = symbol
        else:
            self.recent.append(event)
        for queue in tuple(self.subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def set_status(self, feed: str, state: str, **fields: Any) -> None:
        status = self.status.setdefault(feed, {"feed": feed, "reconnects": 0})
        status.update({"feed": feed, "state": state, "updated_at": datetime.now(timezone.utc).isoformat(), **fields})
        await self.publish({"type": "feed_status", **status})

    def status_snapshot(self) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        result = []
        for feed in ("spot", "futures_public", "futures_market", "watchlist"):
            item = dict(self.status.get(feed, {"feed": feed, "state": "starting"}))
            last = item.get("last_event_at")
            try:
                age = (now - datetime.fromisoformat(last)).total_seconds() if last else None
            except ValueError:
                age = None
            item["last_event_age_seconds"] = round(age, 1) if age is not None else None
            item["stale"] = item.get("state") == "connected" and (age is None or age > settings.market_stale_after_seconds)
            result.append(item)
        return result

    def latest_snapshot(self) -> list[dict[str, Any]]:
        return list(self.latest.values())[-200:]

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self.queue_size)
        self.subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.subscribers.discard(queue)

    def initial_snapshot(self) -> dict[str, Any]:
        return {"type": "initial_snapshot", "feeds": self.status_snapshot(), "latest": self.latest_snapshot()}


class BinanceStreamWorker:
    """Reconnects on errors, changed watchlists, server shutdown, and before the 24h limit."""

    def __init__(self, feed: str, market: str, base_url: str, hub: MarketDataHub):
        self.feed, self.market, self.base_url, self.hub = feed, market, base_url, hub
        self.symbols: tuple[str, ...] = ()
        self.connection = None
        self.changed = asyncio.Event()
        self.stopping = False
        self.reconnects = 0

    async def set_symbols(self, symbols: list[str]) -> None:
        cleaned = tuple(dict.fromkeys(s.upper() for s in symbols if s and s.isalnum()))
        if cleaned == self.symbols:
            return
        self.symbols = cleaned
        self.changed.set()
        if self.connection is not None:
            try:
                await self.connection.close(code=1000, reason="ORBIT watchlist refreshed")
            except Exception:
                pass

    async def run(self) -> None:
        from websockets.asyncio.client import connect
        backoff = 1.0
        while not self.stopping:
            self.changed.clear()
            symbols = self.symbols
            if not symbols:
                await self.hub.set_status(self.feed, "waiting_for_symbols", symbols=[])
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=30)
                except asyncio.TimeoutError:
                    continue
                continue
            streams = build_stream_names(self.market, list(symbols))
            url = build_combined_url(self.base_url, streams)
            await self.hub.set_status(self.feed, "connecting", symbols=list(symbols), stream_count=len(streams),
                                      reconnects=self.reconnects)
            try:
                # The websockets client automatically responds to Binance ping frames.
                async with connect(url, ping_interval=None, ping_timeout=None, open_timeout=15,
                                   close_timeout=5, max_queue=2048, max_size=2**20) as websocket:
                    self.connection = websocket
                    self.reconnects = 0
                    backoff = 1.0
                    connected_at = time.monotonic()
                    await self.hub.set_status(self.feed, "connected", symbols=list(symbols), stream_count=len(streams),
                                              reconnects=self.reconnects)
                    while not self.stopping:
                        if self.changed.is_set():
                            break
                        if time.monotonic() - connected_at >= settings.websocket_rotate_after_seconds:
                            await self.hub.set_status(self.feed, "rotating", reason="planned_connection_rotation")
                            break
                        try:
                            raw = await asyncio.wait_for(websocket.recv(), timeout=45)
                        except asyncio.TimeoutError:
                            status = next((x for x in self.hub.status_snapshot() if x["feed"] == self.feed), {})
                            age = status.get("last_event_age_seconds")
                            if age is not None and age > settings.market_stale_after_seconds:
                                raise TimeoutError("Market stream became stale")
                            continue
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", errors="replace")
                        try:
                            message = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        event = normalize_market_message(self.market, message)
                        if event and event.get("type") == "server_shutdown":
                            await self.hub.set_status(self.feed, "server_shutdown")
                            break
                        if event:
                            await self.hub.publish(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.reconnects += 1
                await self.hub.set_status(self.feed, "disconnected", reconnects=self.reconnects,
                                          last_error=type(exc).__name__)
            finally:
                self.connection = None
            if self.stopping:
                break
            if self.changed.is_set():
                continue
            delay = min(60.0, backoff) * random.uniform(0.7, 1.3)
            await self.hub.set_status(self.feed, "reconnecting", reconnects=self.reconnects,
                                      retry_in_seconds=round(delay, 1))
            await asyncio.sleep(delay)
            backoff = min(60.0, backoff * 2)

    async def stop(self) -> None:
        self.stopping = True
        self.changed.set()
        if self.connection is not None:
            try:
                await self.connection.close(code=1000, reason="ORBIT shutting down")
            except Exception:
                pass


class MarketDataSupervisor:
    def __init__(self):
        self.hub = MarketDataHub()
        self.workers = [
            BinanceStreamWorker("spot", "spot", settings.binance_spot_ws_base, self.hub),
            BinanceStreamWorker("futures_public", "futures_public", settings.binance_futures_ws_public_base, self.hub),
            BinanceStreamWorker("futures_market", "futures_market", settings.binance_futures_ws_market_base, self.hub),
        ]
        self.worker_tasks: list[asyncio.Task] = []
        self.base_spot_symbols: list[str] = []
        self.base_futures_symbols: list[str] = []
        self.priority_spot_symbols: set[str] = set()
        self.priority_futures_symbols: set[str] = set()

    async def _apply_watchlists(self) -> None:
        spot = list(dict.fromkeys(self.base_spot_symbols + sorted(self.priority_spot_symbols)))
        futures = list(dict.fromkeys(self.base_futures_symbols + sorted(self.priority_futures_symbols)))
        await self.workers[0].set_symbols(spot)
        await self.workers[1].set_symbols(futures)
        await self.workers[2].set_symbols(futures)

    async def set_priority_symbols(self, spot_symbols: list[str], futures_symbols: list[str]) -> None:
        """Keep symbols with open paper positions subscribed even outside the volume-ranked scan."""
        self.priority_spot_symbols = {
            str(symbol).upper() for symbol in spot_symbols
            if symbol and str(symbol).isalnum() and str(symbol).upper().endswith(settings.quote_asset)
        }
        self.priority_futures_symbols = {
            str(symbol).upper() for symbol in futures_symbols
            if symbol and str(symbol).isalnum() and str(symbol).upper().endswith(settings.quote_asset)
        }
        await self._apply_watchlists()

    async def refresh_watchlists(self) -> None:
        spot_symbols, futures_symbols, errors = [], [], []
        try:
            rows = await BinancePublicMarket().scan(limit=settings.max_live_stream_symbols)
            spot_symbols = [row.symbol for row in rows]
        except Exception as exc:
            errors.append(f"spot:{type(exc).__name__}")
        try:
            rows = await BinancePublicFuturesMarket().scan(limit=settings.max_live_stream_symbols)
            futures_symbols = [row["symbol"] for row in rows]
        except Exception as exc:
            errors.append(f"futures:{type(exc).__name__}")
        self.base_spot_symbols = spot_symbols
        self.base_futures_symbols = futures_symbols
        await self._apply_watchlists()
        watched_spot = list(dict.fromkeys(self.base_spot_symbols + sorted(self.priority_spot_symbols)))
        watched_futures = list(dict.fromkeys(self.base_futures_symbols + sorted(self.priority_futures_symbols)))
        await self.hub.set_status("watchlist", "partial" if errors else "updated",
            spot_symbols=watched_spot, futures_symbols=watched_futures,
            priority_spot_symbols=sorted(self.priority_spot_symbols),
            priority_futures_symbols=sorted(self.priority_futures_symbols), errors=errors,
            refreshed_at=datetime.now(timezone.utc).isoformat())

    async def run(self) -> None:
        self.worker_tasks = [asyncio.create_task(worker.run(), name=f"binance-{worker.feed}-stream")
                             for worker in self.workers]
        try:
            while True:
                await self.refresh_watchlists()
                await asyncio.sleep(max(60, settings.market_watchlist_refresh_seconds))
        except asyncio.CancelledError:
            raise
        finally:
            for worker in self.workers:
                await worker.stop()
            for task in self.worker_tasks:
                task.cancel()
            for task in self.worker_tasks:
                try:
                    await task
                except asyncio.CancelledError:
                    pass

"""Allow-listed agent tools. No exchange credentials and no live-order functions exist here."""
import re
from datetime import datetime, timezone
import httpx
from app.config import settings
from app.schemas import TradeProposal

SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,24}$")


def build_tools(pending_proposals: list[dict], live_signals: list[dict] | None = None):
    signals = live_signals or []

    def scan_market_tool(limit: int = 12) -> dict:
        """Scan Binance public Spot tickers and return liquid USDT candidates."""
        limit = max(1, min(int(limit), 20))
        response = httpx.get(f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/24hr", timeout=10)
        response.raise_for_status()
        ranked = []
        for row in response.json():
            symbol = str(row.get("symbol", ""))
            if not symbol.endswith("USDT") or not symbol.isalnum():
                continue
            try:
                volume = float(row["quoteVolume"]); price = float(row["lastPrice"]); change = float(row["priceChangePercent"])
            except (KeyError, TypeError, ValueError):
                continue
            if volume < settings.min_quote_volume_24h or price <= 0:
                continue
            score = min(volume / 50_000_000, 5) + min(abs(change), 10) * 0.25
            ranked.append({"symbol": symbol, "price": price, "change_pct": change, "quote_volume": volume, "score": round(score, 3)})
        ranked.sort(key=lambda x: x["score"], reverse=True)
        return {"source": "Binance public Spot ticker", "items": ranked[:limit]}

    def scan_futures_market_tool(limit: int = 10) -> dict:
        """Scan Binance USD-M perpetual contracts and current funding rates. Research only."""
        limit = max(1, min(int(limit), 15))
        base = settings.binance_futures_http_base.rstrip("/")
        with httpx.Client(timeout=10) as client:
            tickers = client.get(f"{base}/fapi/v1/ticker/24hr"); tickers.raise_for_status()
            funding = client.get(f"{base}/fapi/v1/premiumIndex"); funding.raise_for_status()
        rates = funding.json()
        if isinstance(rates, dict):
            rates = [rates]
        by_symbol = {x.get("symbol"): x for x in rates}
        ranked = []
        for row in tickers.json():
            symbol = str(row.get("symbol", ""))
            if not symbol.endswith("USDT") or not symbol.isalnum():
                continue
            try:
                volume = float(row["quoteVolume"]); price = float(row["lastPrice"]); change = float(row["priceChangePercent"])
                rate = float(by_symbol.get(symbol, {}).get("lastFundingRate", 0))
            except (KeyError, TypeError, ValueError):
                continue
            if volume < settings.min_quote_volume_24h or price <= 0:
                continue
            score = min(volume / 50_000_000, 5) + min(abs(change), 10) * 0.25
            ranked.append({"symbol": symbol, "price": price, "change_pct": change, "quote_volume": volume,
                           "funding_rate": rate, "score": round(score, 3)})
        ranked.sort(key=lambda x: x["score"], reverse=True)
        return {"source": "Binance USD-M public endpoints", "research_only": True, "items": ranked[:limit]}

    def get_live_scalping_signals_tool(market: str = "futures_market", limit: int = 12) -> dict:
        """Retrieve fresh streaming-derived scalping signals. Signals are watches, not guaranteed predictions."""
        if market not in {"spot", "futures_market"}:
            return {"error": "market must be spot or futures_market"}
        limit = max(1, min(int(limit), 20))
        rows = []
        for item in [x for x in signals if x.get("market") == market][:limit]:
            row = dict(item)
            features = dict(row.get("features") or {})
            # Raw depth levels are consumed by deterministic execution, not model prompts.
            features.pop("depth_bids", None)
            features.pop("depth_asks", None)
            row["features"] = features
            rows.append(row)
        return {"source": "ORBIT live WebSocket analytics", "market": market,
                "minimum_score": settings.min_scalp_signal_score, "items": rows,
                "warning": "Do not trade solely because a signal exists; inspect spread, freshness, costs and downside."}

    def inspect_symbol_tool(symbol: str, interval: str = "1m", limit: int = 40) -> dict:
        """Inspect Binance Spot candle history and deterministic moving-average/volume features."""
        symbol = symbol.upper().strip()
        if not SYMBOL_RE.fullmatch(symbol) or not symbol.endswith("USDT"):
            return {"error": "Only valid uppercase USDT symbols are supported."}
        if interval not in {"1m", "3m", "5m", "15m"}:
            return {"error": "Unsupported interval. Use 1m, 3m, 5m or 15m."}
        limit = max(20, min(int(limit), 100))
        base = settings.binance_http_base.rstrip("/")
        with httpx.Client(timeout=10) as client:
            ticker = client.get(f"{base}/api/v3/ticker/price", params={"symbol": symbol}); ticker.raise_for_status()
            candles = client.get(f"{base}/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": limit}); candles.raise_for_status()
        klines = candles.json(); closes = [float(k[4]) for k in klines]; volumes = [float(k[5]) for k in klines]
        if len(closes) < 21:
            return {"symbol": symbol, "error": "Insufficient candle history."}
        fast = sum(closes[-9:]) / 9; slow = sum(closes[-21:]) / 21
        momentum = (closes[-1] / closes[-6] - 1) * 100
        average_volume = sum(volumes[-21:-1]) / 20
        volume_ratio = volumes[-1] / average_volume if average_volume else 0
        return {"symbol": symbol, "last_price": float(ticker.json()["price"]), "interval": interval,
                "fast_sma_9": fast, "slow_sma_21": slow, "momentum_5_bars_pct": round(momentum, 4),
                "latest_volume_ratio": round(volume_ratio, 3), "trend": "bullish" if fast > slow else "bearish",
                "candle_count": len(closes), "note": "Simple moving-average and volume features; not a predictive model."}

    def get_risk_policy_tool() -> dict:
        """Read hard-coded risk limits. The agent cannot change these constraints."""
        return {"mode": "paper_only", "live_trading_enabled": False,
            "spot_position_risk_pct": settings.max_position_risk_pct,
            "max_portfolio_exposure_pct": settings.max_portfolio_exposure_pct,
            "max_daily_loss_pct": settings.max_daily_loss_pct, "max_open_positions": settings.max_open_positions,
            "minimum_risk_reward": settings.min_risk_reward, "minimum_confidence": settings.min_agent_confidence,
            "futures_paper_max_leverage": settings.paper_futures_max_leverage,
            "futures_maintenance_margin_rate_approx": settings.paper_futures_maintenance_margin_rate,
            "futures_liquidation_estimate": "constant MMR approximation; not exchange exact"}

    def _check_fresh_signal(symbol: str, market: str, direction: str) -> dict | None:
        candidates = [x for x in signals if x.get("market") == market and x.get("symbol") == symbol]
        if not candidates:
            return {"error": "No current streaming-derived signal for this symbol."}
        signal = candidates[0]
        if signal.get("signal") != f"{direction}_watch":
            return {"error": f"No {direction} watch signal for this symbol."}
        features = signal.get("features") or {}
        if not signal.get("signal_fresh") or not features.get("signal_fresh"):
            return {"error": "Signal is not currently validated by fresh order-book and candle events."}
        now = datetime.now(timezone.utc)
        def age_for(field: str):
            try:
                # Analytics snapshots keep timestamps in features; accept the outer
                # fields too for compatibility with persisted/replayed signal objects.
                stamp_value = signal.get(field) or features.get(field)
                stamp = datetime.fromisoformat(str(stamp_value))
                return (now - stamp).total_seconds()
            except (TypeError, ValueError):
                return float("inf")
        book_age = age_for("last_book_at")
        candle_age = age_for("last_candle_at")
        if book_age < -2 or book_age > settings.max_scalp_signal_age_seconds:
            return {"error": "Order-book quote is stale or timestamp is invalid.", "book_age_seconds": book_age}
        if candle_age < -2 or candle_age > settings.max_scalp_candle_age_seconds:
            return {"error": "Closed candle is stale or timestamp is invalid.", "candle_age_seconds": candle_age}
        if market == "futures_market":
            mark_age = age_for("last_mark_at")
            if not features.get("mark_fresh") or mark_age < -2 or mark_age > settings.max_futures_mark_age_seconds:
                return {"error": "Futures mark price is stale or timestamp is invalid.", "mark_age_seconds": mark_age}
        spread = features.get("spread_bps")
        if spread is None or float(spread) > settings.max_scalp_spread_bps:
            return {"error": "Order-book spread exceeds the configured limit."}
        score = features.get(f"{direction}_score", 0)
        if int(score or 0) < settings.min_scalp_signal_score:
            return {"error": "Signal score is below the configured threshold."}
        return signal

    def submit_paper_trade_proposal_tool(symbol: str, side: str, entry_price: float, stop_loss: float,
            take_profit: float, quantity: float, thesis: str, confidence: float,
            horizon_minutes: int = 5, market: str = "spot") -> dict:
        """Submit a Spot buy paper proposal after a fresh live long-watch signal; no live order is placed."""
        symbol = symbol.upper().strip()
        if not SYMBOL_RE.fullmatch(symbol) or not symbol.endswith("USDT"):
            return {"accepted": False, "reason": "Invalid USDT symbol."}
        if market != "spot" or side != "buy":
            return {"accepted": False, "reason": "Spot simulator supports buy/long only."}
        signal = _check_fresh_signal(symbol, "spot", "long")
        if not signal or "error" in signal:
            return {"accepted": False, "reason": (signal or {}).get("error", "Signal unavailable")}
        features = signal.get("features") or {}
        current_price = float(features.get("best_ask") or 0)
        if current_price <= 0:
            return {"accepted": False, "reason": "Fresh best ask is unavailable."}
        try:
            with httpx.Client(timeout=8) as client:
                quote = client.get(f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/price", params={"symbol": symbol})
                quote.raise_for_status(); last_price = float(quote.json()["price"])
            if last_price <= 0 or abs(last_price - current_price) / current_price * 100 > settings.max_proposal_price_deviation_pct:
                return {"accepted": False, "reason": "Best ask diverges from the latest public ticker."}
        except Exception as exc:
            return {"accepted": False, "reason": f"Fresh market quote unavailable: {type(exc).__name__}"}
        deviation = abs(float(entry_price) - current_price) / current_price * 100
        if deviation > settings.max_proposal_price_deviation_pct:
            return {"accepted": False, "reason": "Proposed entry is stale versus current market quote.", "current_price": current_price}
        try:
            proposal = TradeProposal(symbol=symbol, side="buy", market="spot", entry_price=current_price,
                stop_loss=stop_loss, take_profit=take_profit, quantity=quantity, thesis=thesis,
                confidence=confidence, horizon_minutes=horizon_minutes)
        except Exception as exc:
            return {"accepted": False, "reason": f"Invalid proposal: {type(exc).__name__}"}
        if pending_proposals:
            return {"accepted": False, "reason": "Only one proposal per agent cycle is allowed."}
        pending_proposals.append(proposal.model_dump())
        return {"accepted": True, "status": "awaiting_deterministic_risk_validation", "symbol": symbol,
                "market": "spot", "signal_score": signal.get("features", {}).get("long_score"),
                "current_price": current_price, "best_ask": current_price,
                "last_price": last_price, "message": "No exchange order was placed."}

    def submit_futures_paper_proposal_tool(symbol: str, direction: str, entry_price: float,
            stop_loss: float, take_profit: float, quantity: float, leverage: int,
            thesis: str, confidence: float, horizon_minutes: int = 5) -> dict:
        """Submit a Futures long/short paper proposal after a fresh stream signal. Maximum leverage is configured, no exchange order is placed."""
        symbol = symbol.upper().strip()
        if not SYMBOL_RE.fullmatch(symbol) or not symbol.endswith("USDT"):
            return {"accepted": False, "reason": "Invalid USDT perpetual symbol."}
        direction = direction.lower()
        if direction not in {"long", "short"}:
            return {"accepted": False, "reason": "direction must be long or short."}
        signal = _check_fresh_signal(symbol, "futures_market", direction)
        if not signal or "error" in signal:
            return {"accepted": False, "reason": (signal or {}).get("error", "Signal unavailable")}
        base = settings.binance_futures_http_base.rstrip("/")
        try:
            with httpx.Client(timeout=8) as client:
                response = client.get(f"{base}/fapi/v1/premiumIndex", params={"symbol": symbol})
                response.raise_for_status()
                market = response.json()
                mark = float(market.get("markPrice", 0))
            if mark <= 0:
                raise ValueError("Invalid mark price")
        except Exception as exc:
            return {"accepted": False, "reason": f"Fresh Futures mark price unavailable: {type(exc).__name__}"}
        features = signal.get("features") or {}
        execution_quote = float(features.get("best_ask" if direction == "long" else "best_bid") or 0)
        if execution_quote <= 0:
            return {"accepted": False, "reason": "Fresh executable Futures quote is unavailable."}
        deviation = abs(float(entry_price) - execution_quote) / execution_quote * 100
        if deviation > settings.max_proposal_price_deviation_pct:
            return {"accepted": False, "reason": "Proposed entry is stale versus the current executable quote.",
                    "current_mark_price": mark, "current_execution_quote": execution_quote,
                    "deviation_pct": round(deviation, 4)}
        try:
            proposal = TradeProposal(symbol=symbol, side="buy" if direction == "long" else "sell",
                market="futures", entry_price=execution_quote, stop_loss=stop_loss, take_profit=take_profit,
                quantity=quantity, leverage=leverage,
                funding_rate=float(market.get("lastFundingRate") or 0),
                next_funding_time=int(market.get("nextFundingTime") or 0) or None,
                thesis=thesis, confidence=confidence, horizon_minutes=horizon_minutes)
        except Exception as exc:
            return {"accepted": False, "reason": f"Invalid Futures proposal: {type(exc).__name__}"}
        if pending_proposals:
            return {"accepted": False, "reason": "Only one proposal per agent cycle is allowed."}
        pending_proposals.append(proposal.model_dump())
        return {"accepted": True, "status": "awaiting_deterministic_futures_risk_validation",
            "symbol": symbol, "market": "futures", "direction": direction,
            "execution_quote": execution_quote, "mark_price": mark,
            "leverage": leverage, "signal_score": signal.get("features", {}).get(f"{direction}_score"),
            "funding_rate": market.get("lastFundingRate"), "message": "Paper proposal only; no exchange order was placed."}

    return [scan_market_tool, scan_futures_market_tool, get_live_scalping_signals_tool,
        inspect_symbol_tool, get_risk_policy_tool, submit_paper_trade_proposal_tool,
        submit_futures_paper_proposal_tool]

"""Deterministic OHLCV backtesting for ORBIT.

Signals are computed only from candles already closed before the simulated entry
candle. Simulated entry is on the next candle open. If stop and target both trade
inside one candle, the stop is assumed to execute first (conservative ordering).
This is research code, not an exchange fill model.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx


ALLOWED_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"}
ALLOWED_STRATEGIES = {"sma_cross", "vwap_momentum"}


def parse_klines(rows: list[list[Any]]) -> list[dict[str, float | int]]:
    candles = []
    for row in rows:
        try:
            candle = {
                "open_time": int(row[0]), "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]), "volume": float(row[5]),
                "close_time": int(row[6]), "quote_volume": float(row[7]),
            }
        except (IndexError, TypeError, ValueError):
            continue
        if candle["open"] <= 0 or candle["close"] <= 0 or candle["high"] <= 0 or candle["low"] <= 0:
            continue
        if candle["high"] < max(candle["open"], candle["close"], candle["low"]):
            continue
        if candle["low"] > min(candle["open"], candle["close"], candle["high"]):
            continue
        candles.append(candle)
    candles.sort(key=lambda x: x["open_time"])
    deduped = {int(c["open_time"]): c for c in candles}
    return list(deduped.values())


async def fetch_klines(market: str, symbol: str, interval: str, start_time_ms: int,
                       end_time_ms: int, max_candles: int = 20_000) -> list[dict]:
    if market not in {"spot", "futures"}:
        raise ValueError("market must be spot or futures")
    if interval not in ALLOWED_INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}")
    if not symbol.isalnum() or not symbol.endswith("USDT"):
        raise ValueError(f"Unsupported USDT symbol: {symbol}")
    base = "https://api.binance.com" if market == "spot" else "https://fapi.binance.com"
    endpoint = "/api/v3/klines" if market == "spot" else "/fapi/v1/klines"
    page_limit = 1000
    collected: list[list[Any]] = []
    cursor = start_time_ms
    async with httpx.AsyncClient(timeout=20) as client:
        while cursor <= end_time_ms and len(collected) < max_candles:
            response = await client.get(f"{base}{endpoint}", params={
                "symbol": symbol, "interval": interval, "startTime": cursor,
                "endTime": end_time_ms, "limit": min(page_limit, max_candles - len(collected)),
            })
            response.raise_for_status()
            page = response.json()
            if not page:
                break
            collected.extend(page)
            next_cursor = int(page[-1][0]) + 1
            if next_cursor <= cursor:
                break
            cursor = next_cursor
            if len(page) < page_limit:
                break
            await asyncio.sleep(0.05)
    return parse_klines(collected)


async def fetch_funding_history(symbol: str, start_time_ms: int, end_time_ms: int,
                                max_records: int = 2000) -> list[dict]:
    """Fetch public historical funding records. No account key is used."""
    if not symbol.isalnum() or not symbol.endswith("USDT"):
        raise ValueError("Funding history requires a valid USDT perpetual symbol.")
    records: list[dict] = []
    cursor = start_time_ms
    async with httpx.AsyncClient(timeout=20) as client:
        while cursor <= end_time_ms and len(records) < max_records:
            response = await client.get("https://fapi.binance.com/fapi/v1/fundingRate", params={
                "symbol": symbol, "startTime": cursor, "endTime": end_time_ms,
                "limit": min(1000, max_records - len(records)),
            })
            response.raise_for_status()
            page = response.json()
            if not page:
                break
            records.extend(page)
            next_cursor = int(page[-1]["fundingTime"]) + 1
            if next_cursor <= cursor:
                break
            cursor = next_cursor
            if len(page) < 1000:
                break
            await asyncio.sleep(0.05)
    return sorted(
        [{"time": int(x["fundingTime"]), "rate": float(x["fundingRate"]), "mark_price": float(x.get("markPrice") or 0)} for x in records],
        key=lambda x: x["time"],
    )


def _sma(values: list[float], period: int) -> float | None:
    return sum(values[-period:]) / period if len(values) >= period else None


def _rsi(values: list[float], period: int = 14) -> float | None:
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))][-period:]
    gain = sum(max(x, 0) for x in changes) / period
    loss = sum(max(-x, 0) for x in changes) / period
    if loss == 0:
        return 100.0 if gain else 50.0
    return 100 - 100 / (1 + gain / loss)


def _vwap(candles: list[dict], period: int = 20) -> float | None:
    sample = candles[-period:]
    volume = sum(float(x["volume"]) for x in sample)
    if volume <= 0:
        return None
    return sum(((float(x["high"]) + float(x["low"]) + float(x["close"])) / 3) * float(x["volume"])
               for x in sample) / volume


def strategy_signal(candles: list[dict], strategy: str, market: str) -> str | None:
    """Return a direction using only the candles passed in (all prior to the entry bar)."""
    if strategy not in ALLOWED_STRATEGIES:
        raise ValueError(f"Unsupported strategy: {strategy}")
    if len(candles) < 22:
        return None
    closes = [float(c["close"]) for c in candles]
    volumes = [float(c["volume"]) for c in candles]
    fast = _sma(closes, 9)
    slow = _sma(closes, 21)
    prior_fast = _sma(closes[:-1], 9)
    prior_slow = _sma(closes[:-1], 21)
    if None in (fast, slow, prior_fast, prior_slow):
        return None

    if strategy == "sma_cross":
        if prior_fast <= prior_slow and fast > slow:
            return "long"
        if market == "futures" and prior_fast >= prior_slow and fast < slow:
            return "short"
        return None

    current_vwap = _vwap(candles, 20)
    rsi = _rsi(closes, 14)
    avg_volume = sum(volumes[-21:-1]) / 20
    volume_ratio = volumes[-1] / avg_volume if avg_volume else 0
    price = closes[-1]
    if current_vwap is None or rsi is None or volume_ratio < 1.1:
        return None
    if fast > slow and price > current_vwap and 48 <= rsi <= 70:
        return "long"
    if market == "futures" and fast < slow and price < current_vwap and 30 <= rsi <= 52:
        return "short"
    return None


def _metrics(trades: list[dict], starting_balance: float, equity_curve: list[float]) -> dict:
    pnl = [float(t["net_pnl"]) for t in trades]
    winners = [x for x in pnl if x > 0]
    losers = [x for x in pnl if x < 0]
    gross_profit = sum(winners)
    gross_loss = abs(sum(losers))
    peak = starting_balance
    max_drawdown = 0.0
    for equity in equity_curve:
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak * 100)
    return {
        "total_trades": len(trades),
        "winning_trades": len(winners),
        "losing_trades": len(losers),
        "win_rate_pct": round(len(winners) / len(trades) * 100, 3) if trades else 0.0,
        "net_profit": round(sum(pnl), 8),
        "return_pct": round((sum(pnl) / starting_balance) * 100, 5) if starting_balance else 0.0,
        "gross_profit": round(gross_profit, 8),
        "gross_loss": round(gross_loss, 8),
        "profit_factor": round(gross_profit / gross_loss, 5) if gross_loss else (None if not gross_profit else "infinite"),
        "expectancy_per_trade": round(sum(pnl) / len(pnl), 8) if pnl else 0.0,
        "average_win": round(sum(winners) / len(winners), 8) if winners else 0.0,
        "average_loss": round(sum(losers) / len(losers), 8) if losers else 0.0,
        "max_drawdown_pct": round(max_drawdown, 5),
        "drawdown_method": "closed-trade equity curve; intratrade mark-to-market drawdown is not captured",
    }


def run_backtest(
    candles: list[dict], *, market: str, strategy: str, symbol: str, interval: str,
    starting_balance: float = 10_000, fee_rate: float = 0.001, slippage_bps: float = 5,
    risk_per_trade_pct: float = 0.25, max_exposure_pct: float = 20,
    stop_pct: float = 0.004, take_profit_rr: float = 1.8, leverage: int = 1,
    funding_records: list[dict] | None = None, split_timestamp_ms: int | None = None,
    trade_start_timestamp_ms: int | None = None,
) -> dict:
    if market not in {"spot", "futures"}:
        raise ValueError("market must be spot or futures")
    if market == "spot" and leverage != 1:
        raise ValueError("Spot backtests must use 1x leverage.")
    if market == "futures" and not 1 <= leverage <= 5:
        raise ValueError("Futures backtest leverage must be between 1x and 5x.")
    if starting_balance <= 0 or fee_rate < 0 or slippage_bps < 0:
        raise ValueError("Invalid balance, fee or slippage setting.")
    if not 0 < risk_per_trade_pct <= 2 or not 0 < max_exposure_pct <= 100:
        raise ValueError("Risk and exposure settings are outside safe research bounds.")
    if not 0.001 <= stop_pct <= 0.05 or not 1.0 <= take_profit_rr <= 5:
        raise ValueError("Stop or reward/risk setting is outside allowed bounds.")
    if len(candles) < 30:
        raise ValueError("At least 30 candles are required (including indicator warm-up).")
    if strategy not in ALLOWED_STRATEGIES:
        raise ValueError(f"Unsupported strategy: {strategy}")

    funding = sorted(funding_records or [], key=lambda x: int(x["time"]))
    funding_index = 0
    equity = starting_balance
    position: dict | None = None
    trades: list[dict] = []
    equity_curve = [equity]
    split_trades: list[dict] = []

    for i in range(22, len(candles)):
        bar = candles[i]
        # Every supported signal uses at most 22 closed candles; keep this O(1) per bar.
        previous = candles[max(0, i - 22):i]
        bar_open = float(bar["open"])
        bar_high, bar_low = float(bar["high"]), float(bar["low"])
        bar_close = float(bar["close"])
        open_time, close_time = int(bar["open_time"]), int(bar["close_time"])

        if position and split_timestamp_ms and position["entry_time"] < split_timestamp_ms and open_time >= split_timestamp_ms:
            # A train/test boundary exit occurs at the next candle open. Reconcile all
            # historical Futures funding settlements through that open before flattening.
            if market == "futures":
                while funding_index < len(funding) and int(funding[funding_index]["time"]) <= open_time:
                    event = funding[funding_index]
                    funding_time = int(event["time"])
                    if funding_time > position["entry_time"]:
                        funding_mark = float(event.get("mark_price") or position["entry_price"])
                        cashflow = -position["direction"] * funding_mark * position["quantity"] * float(event["rate"])
                        position["funding_cashflow"] += cashflow
                    funding_index += 1
            # Do not allow an in-sample position to leak its outcome into the test period.
            fill = bar_open * (1 - slippage_bps / 10_000 if position["direction"] == 1 else 1 + slippage_bps / 10_000)
            gross = position["direction"] * (fill - position["entry_price"]) * position["quantity"]
            closing_fee = fill * position["quantity"] * fee_rate
            net = gross + position["funding_cashflow"] - position["entry_fee"] - closing_fee
            equity += net
            trades.append({
                "symbol": symbol, "market": market, "strategy": strategy,
                "side": "long" if position["direction"] == 1 else "short",
                "entry_time": position["entry_time"], "exit_time": open_time,
                "entry_price": round(position["entry_price"], 10), "exit_price": round(fill, 10),
                "quantity": round(position["quantity"], 10), "leverage": leverage,
                "gross_pnl": round(gross, 8), "fees": round(position["entry_fee"] + closing_fee, 8),
                "funding_cashflow": round(position["funding_cashflow"], 8),
                "net_pnl": round(net, 8), "exit_reason": "train_test_boundary",
            })
            position = None
            equity_curve.append(equity)

        if position:
            # Funding timestamps are charged/credited only while the position is open.
            if market == "futures":
                while funding_index < len(funding) and int(funding[funding_index]["time"]) <= close_time:
                    event = funding[funding_index]
                    if int(event["time"]) > position["entry_time"]:
                        rate = float(event["rate"])
                        funding_mark = float(event.get("mark_price") or position["entry_price"])
                        cashflow = -position["direction"] * funding_mark * position["quantity"] * rate
                        position["funding_cashflow"] += cashflow
                    funding_index += 1

            reason = None
            raw_exit = None
            stop_hit = (bar_low <= position["stop"] if position["direction"] == 1
                        else bar_high >= position["stop"])
            target_hit = (bar_high >= position["target"] if position["direction"] == 1
                          else bar_low <= position["target"])
            if stop_hit and target_hit:
                reason, raw_exit = "stop_loss_same_bar_priority", position["stop"]
            elif stop_hit:
                reason, raw_exit = "stop_loss", position["stop"]
            elif target_hit:
                reason, raw_exit = "take_profit", position["target"]

            if reason:
                gap_exit = (bar_open < raw_exit if position["direction"] == 1 else bar_open > raw_exit) if "stop_loss" in reason else False
                if gap_exit:
                    raw_exit = bar_open
                fill = raw_exit * (1 - slippage_bps / 10_000 if position["direction"] == 1 else 1 + slippage_bps / 10_000)
                gross = position["direction"] * (fill - position["entry_price"]) * position["quantity"]
                closing_fee = fill * position["quantity"] * fee_rate
                net = gross + position["funding_cashflow"] - position["entry_fee"] - closing_fee
                equity += net
                trade = {
                    "symbol": symbol, "market": market, "strategy": strategy, "side": "long" if position["direction"] == 1 else "short",
                    "entry_time": position["entry_time"], "exit_time": close_time,
                    "entry_price": round(position["entry_price"], 10), "exit_price": round(fill, 10),
                    "quantity": round(position["quantity"], 10), "leverage": leverage,
                    "gross_pnl": round(gross, 8), "fees": round(position["entry_fee"] + closing_fee, 8),
                    "funding_cashflow": round(position["funding_cashflow"], 8), "net_pnl": round(net, 8),
                    "exit_reason": reason,
                }
                trades.append(trade)
                if split_timestamp_ms and position["entry_time"] >= split_timestamp_ms:
                    split_trades.append(trade)
                position = None
                equity_curve.append(equity)

        if (position is None and equity > 0 and i < len(candles) - 1
                and (trade_start_timestamp_ms is None or open_time >= trade_start_timestamp_ms)):
            direction_name = strategy_signal(previous, strategy, market)
            if direction_name:
                direction = 1 if direction_name == "long" else -1
                raw_entry = bar_open
                entry = raw_entry * (1 + slippage_bps / 10_000 if direction == 1 else 1 - slippage_bps / 10_000)
                stop_distance = entry * stop_pct
                stop = entry - stop_distance if direction == 1 else entry + stop_distance
                target = entry + stop_distance * take_profit_rr if direction == 1 else entry - stop_distance * take_profit_rr
                risk_budget = equity * risk_per_trade_pct / 100
                quantity_by_risk = risk_budget / stop_distance
                exposure_cap = equity * max_exposure_pct / 100
                margin_cap = equity if market == "spot" else equity * leverage
                notional_cap = min(exposure_cap, margin_cap)
                quantity = min(quantity_by_risk, notional_cap / entry)
                notional = quantity * entry
                initial_margin = notional if market == "spot" else notional / leverage
                entry_fee = notional * fee_rate
                if quantity > 0 and initial_margin + entry_fee <= equity:
                    position = {"direction": direction, "entry_time": open_time, "entry_price": entry,
                        "quantity": quantity, "stop": stop, "target": target, "entry_fee": entry_fee,
                        "funding_cashflow": 0.0}

    if position:
        last = candles[-1]
        raw_exit = float(last["close"])
        fill = raw_exit * (1 - slippage_bps / 10_000 if position["direction"] == 1 else 1 + slippage_bps / 10_000)
        gross = position["direction"] * (fill - position["entry_price"]) * position["quantity"]
        closing_fee = fill * position["quantity"] * fee_rate
        net = gross + position["funding_cashflow"] - position["entry_fee"] - closing_fee
        equity += net
        trade = {"symbol": symbol, "market": market, "strategy": strategy,
            "side": "long" if position["direction"] == 1 else "short",
            "entry_time": position["entry_time"], "exit_time": int(last["close_time"]),
            "entry_price": round(position["entry_price"], 10), "exit_price": round(fill, 10),
            "quantity": round(position["quantity"], 10), "leverage": leverage,
            "gross_pnl": round(gross, 8), "fees": round(position["entry_fee"] + closing_fee, 8),
            "funding_cashflow": round(position["funding_cashflow"], 8), "net_pnl": round(net, 8),
            "exit_reason": "end_of_data"}
        trades.append(trade)
        if split_timestamp_ms and position["entry_time"] >= split_timestamp_ms:
            split_trades.append(trade)
        equity_curve.append(equity)

    in_sample = [t for t in trades if not split_timestamp_ms or t["entry_time"] < split_timestamp_ms]
    out_sample = [t for t in trades if split_timestamp_ms and t["entry_time"] >= split_timestamp_ms]
    in_sample_equity = starting_balance
    in_sample_curve = [in_sample_equity]
    for trade in in_sample:
        in_sample_equity += float(trade["net_pnl"])
        in_sample_curve.append(in_sample_equity)
    out_sample_curve = [in_sample_equity]
    out_sample_equity = in_sample_equity
    for trade in out_sample:
        out_sample_equity += float(trade["net_pnl"])
        out_sample_curve.append(out_sample_equity)
    first_time, last_time = int(candles[0]["open_time"]), int(candles[-1]["close_time"])
    return {
        "symbol": symbol, "market": market, "interval": interval, "strategy": strategy,
        "candle_count": len(candles), "start_time_ms": first_time, "end_time_ms": last_time,
        "starting_balance": starting_balance, "ending_balance": round(equity, 8),
        "metrics": _metrics(trades, starting_balance, equity_curve),
        "in_sample_metrics": _metrics(in_sample, starting_balance, in_sample_curve),
        "out_of_sample_metrics": _metrics(out_sample, in_sample_equity, out_sample_curve) if split_timestamp_ms else None,
        "in_sample_ending_balance": round(in_sample_equity, 8),
        "out_of_sample_ending_balance": round(out_sample_equity, 8) if split_timestamp_ms else None,
        "split_timestamp_ms": split_timestamp_ms,
        "trades": trades,
        "assumptions": {
            "entry": "next candle open, adverse slippage applied",
            "exit": "stop/target via candle high/low; if both hit within one candle, stop wins",
            "funding": "historical public funding rate and associated funding mark price applied at timestamps during open Futures positions",
            "liquidation": "not simulated in OHLCV backtest; futures notional exposure/leverage are capped",
            "fees": "configured constant fee rate, not an account-specific quote",
            "market_impact": "not modeled; slippage is a fixed basis-point assumption",
        },
    }

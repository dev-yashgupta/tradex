"""Binance exchange-info filters for realistic paper fills.

Only public read-only exchange metadata is fetched. No API credentials or order routes
are used. Values use Decimal to avoid binary floating-point step/tick errors.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, InvalidOperation
from typing import Any

import httpx

from app.config import settings


@dataclass(frozen=True)
class SymbolRules:
    market: str
    symbol: str
    status: str
    contract_type: str | None
    tick_size: Decimal
    min_price: Decimal
    max_price: Decimal
    step_size: Decimal
    min_qty: Decimal
    max_qty: Decimal
    min_notional: Decimal
    max_notional: Decimal | None
    quantity_filter: str


@dataclass(frozen=True)
class NormalizedPaperOrder:
    entry_price: Decimal
    quantity: Decimal
    stop_loss: Decimal
    take_profit: Decimal
    notional: Decimal


_CACHE: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
_LOCKS: dict[str, asyncio.Lock] = {"spot": asyncio.Lock(), "futures": asyncio.Lock()}


def _dec(value: Any, default: str = "0") -> Decimal:
    try:
        result = Decimal(str(value if value is not None else default))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Exchange returned an invalid numeric filter.") from exc
    if not result.is_finite():
        raise ValueError("Exchange returned a non-finite numeric filter.")
    return result


def parse_symbol_rules(market: str, payload: dict[str, Any], symbol: str) -> SymbolRules:
    if market not in {"spot", "futures"}:
        raise ValueError("market must be spot or futures")
    symbols = payload.get("symbols", [])
    item = next((row for row in symbols if str(row.get("symbol", "")).upper() == symbol.upper()), None)
    if item is None:
        raise ValueError(f"{symbol} is not listed in Binance {market} exchangeInfo.")
    if str(item.get("status", "")) != "TRADING":
        raise ValueError(f"{symbol} is not currently in TRADING status.")
    contract_type = item.get("contractType")
    if market == "futures" and contract_type != "PERPETUAL":
        raise ValueError(f"{symbol} is not a USD-M perpetual contract.")

    filters = {str(row.get("filterType")): row for row in item.get("filters", [])}
    price_filter = filters.get("PRICE_FILTER")
    lot_filter = filters.get("MARKET_LOT_SIZE") or filters.get("LOT_SIZE")
    if not price_filter or not lot_filter:
        raise ValueError(f"Exchange filters are incomplete for {symbol}.")
    quantity_filter = "MARKET_LOT_SIZE" if "MARKET_LOT_SIZE" in filters else "LOT_SIZE"

    min_notional = Decimal("0")
    max_notional = None
    notional_filter = filters.get("NOTIONAL")
    if notional_filter:
        min_notional = _dec(notional_filter.get("minNotional"))
        max_notional = _dec(notional_filter.get("maxNotional")) or None
    else:
        minimum = filters.get("MIN_NOTIONAL")
        if minimum:
            min_notional = _dec(minimum.get("notional", minimum.get("minNotional", "0")))

    return SymbolRules(
        market=market, symbol=symbol.upper(), status=str(item["status"]),
        contract_type=str(contract_type) if contract_type else None,
        tick_size=_dec(price_filter.get("tickSize")),
        min_price=_dec(price_filter.get("minPrice")),
        max_price=_dec(price_filter.get("maxPrice")),
        step_size=_dec(lot_filter.get("stepSize")),
        min_qty=_dec(lot_filter.get("minQty")),
        max_qty=_dec(lot_filter.get("maxQty")),
        min_notional=min_notional, max_notional=max_notional,
        quantity_filter=quantity_filter,
    )


async def _load_exchange_info(market: str) -> dict[str, dict[str, Any]]:
    now = time.monotonic()
    cached = _CACHE.get(market)
    if cached and now - cached[0] < settings.exchange_rules_cache_seconds:
        return cached[1]

    async with _LOCKS[market]:
        cached = _CACHE.get(market)
        now = time.monotonic()
        if cached and now - cached[0] < settings.exchange_rules_cache_seconds:
            return cached[1]
        if market == "spot":
            url = f"{settings.binance_http_base.rstrip('/')}/api/v3/exchangeInfo"
        else:
            url = f"{settings.binance_futures_http_base.rstrip('/')}/fapi/v1/exchangeInfo"
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(url)
            response.raise_for_status()
            payload = response.json()
        rows = payload.get("symbols")
        if not isinstance(rows, list) or not rows:
            raise ValueError("Binance exchangeInfo did not return a symbol list.")
        mapping = {str(row.get("symbol", "")).upper(): row for row in rows if row.get("symbol")}
        _CACHE[market] = (time.monotonic(), mapping)
        return mapping


async def get_symbol_rules(market: str, symbol: str) -> SymbolRules:
    symbol = symbol.upper().strip()
    if not symbol.isalnum() or not symbol.endswith(settings.quote_asset):
        raise ValueError("Only valid configured quote-asset symbols are supported.")
    mapping = await _load_exchange_info(market)
    item = mapping.get(symbol)
    if item is None:
        raise ValueError(f"{symbol} is not listed on Binance {market}.")
    return parse_symbol_rules(market, {"symbols": [item]}, symbol)


def _round_to_step(value: Decimal, step: Decimal, rounding) -> Decimal:
    if step <= 0:
        return value
    units = (value / step).to_integral_value(rounding=rounding)
    return units * step


def round_price(value: Decimal, rules: SymbolRules, side: str) -> Decimal:
    if value <= 0:
        raise ValueError("Price must be positive.")
    side = side.lower()
    if side not in {"buy", "sell"}:
        raise ValueError("Price side must be buy or sell.")
    rounding = ROUND_CEILING if side == "buy" else ROUND_FLOOR
    if rules.tick_size > 0 and rules.min_price > 0:
        units = ((value - rules.min_price) / rules.tick_size).to_integral_value(rounding=rounding)
        rounded = rules.min_price + units * rules.tick_size
    else:
        rounded = _round_to_step(value, rules.tick_size, rounding)
    if rules.min_price > 0 and rounded < rules.min_price:
        raise ValueError("Rounded price is below Binance PRICE_FILTER minimum.")
    if rules.max_price > 0 and rounded > rules.max_price:
        raise ValueError("Rounded price is above Binance PRICE_FILTER maximum.")
    return rounded


def normalize_paper_order(
    rules: SymbolRules, *, side: str, entry_price: float, quantity: float,
    stop_loss: float, take_profit: float,
) -> NormalizedPaperOrder:
    """Round a paper order conservatively and enforce exchange quantity/notional filters."""
    side = side.lower()
    if side not in {"buy", "sell"}:
        raise ValueError("Paper order side must be buy or sell.")
    if rules.status != "TRADING":
        raise ValueError("Symbol is not currently tradable.")
    if rules.market == "futures" and rules.contract_type != "PERPETUAL":
        raise ValueError("Only USD-M perpetuals are supported by the Futures paper engine.")

    raw_qty = _dec(quantity)
    if raw_qty <= 0:
        raise ValueError("Quantity must be positive.")
    normalized_qty = _round_to_step(raw_qty, rules.step_size, ROUND_FLOOR)
    if normalized_qty < rules.min_qty:
        raise ValueError(f"Rounded quantity is below {rules.quantity_filter} minQty.")
    if rules.max_qty > 0 and normalized_qty > rules.max_qty:
        raise ValueError(f"Quantity exceeds {rules.quantity_filter} maxQty.")

    normalized_entry = round_price(_dec(entry_price), rules, side)
    # A long exits by selling; a short exits by buying. Round both protective
    # levels in the adverse exit direction so we do not overstate the fill.
    exit_side = "sell" if side == "buy" else "buy"
    normalized_stop = round_price(_dec(stop_loss), rules, exit_side)
    normalized_target = round_price(_dec(take_profit), rules, exit_side)
    if side == "buy" and not (normalized_stop < normalized_entry < normalized_target):
        raise ValueError("Tick-size normalization invalidated the long stop/entry/target ordering.")
    if side == "sell" and not (normalized_target < normalized_entry < normalized_stop):
        raise ValueError("Tick-size normalization invalidated the short target/entry/stop ordering.")

    notional = normalized_entry * normalized_qty
    if rules.min_notional > 0 and notional < rules.min_notional:
        raise ValueError(f"Paper order notional is below Binance minimum ({rules.min_notional}).")
    if rules.max_notional and notional > rules.max_notional:
        raise ValueError(f"Paper order notional exceeds Binance maximum ({rules.max_notional}).")
    return NormalizedPaperOrder(
        entry_price=normalized_entry, quantity=normalized_qty,
        stop_loss=normalized_stop, take_profit=normalized_target, notional=notional,
    )


def clear_symbol_rules_cache() -> None:
    """Test helper to invalidate cached exchange metadata."""
    _CACHE.clear()

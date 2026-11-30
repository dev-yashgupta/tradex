from decimal import Decimal

import pytest

from app.exchange_rules import (
    SymbolRules, parse_symbol_rules, normalize_paper_order, round_price,
)


def spot_payload(status="TRADING"):
    return {"symbols":[{
        "symbol":"BTCUSDT","status":status,
        "filters":[
            {"filterType":"PRICE_FILTER","minPrice":"0.1","maxPrice":"100000","tickSize":"0.1"},
            {"filterType":"LOT_SIZE","minQty":"0.0001","maxQty":"1000","stepSize":"0.0001"},
            {"filterType":"MARKET_LOT_SIZE","minQty":"0.001","maxQty":"1000","stepSize":"0.001"},
            {"filterType":"MIN_NOTIONAL","minNotional":"5","applyToMarket":True},
        ],
    }]}


def futures_payload(contract_type="PERPETUAL"):
    return {"symbols":[{
        "symbol":"ETHUSDT","status":"TRADING","contractType":contract_type,
        "filters":[
            {"filterType":"PRICE_FILTER","minPrice":"0.1","maxPrice":"100000","tickSize":"0.1"},
            {"filterType":"LOT_SIZE","minQty":"0.001","maxQty":"10000","stepSize":"0.001"},
            {"filterType":"MARKET_LOT_SIZE","minQty":"0.01","maxQty":"10000","stepSize":"0.01"},
            {"filterType":"MIN_NOTIONAL","notional":"5"},
        ],
    }]}


def test_spot_market_quantity_and_price_are_rounded_conservatively():
    rules = parse_symbol_rules("spot", spot_payload(), "BTCUSDT")
    assert rules.quantity_filter == "MARKET_LOT_SIZE"
    normalized = normalize_paper_order(
        rules, side="buy", entry_price=100.01, quantity=0.1234,
        stop_loss=99.01, take_profit=102.01,
    )
    assert normalized.entry_price == Decimal("100.1")
    assert normalized.quantity == Decimal("0.123")
    assert normalized.stop_loss == Decimal("99.0")
    assert normalized.take_profit == Decimal("102.0")
    assert normalized.notional == Decimal("12.3123")


def test_futures_short_rounds_entry_and_exit_levels_in_correct_directions():
    rules = parse_symbol_rules("futures", futures_payload(), "ETHUSDT")
    normalized = normalize_paper_order(
        rules, side="sell", entry_price=100.01, quantity=0.1234,
        stop_loss=101.01, take_profit=98.99,
    )
    assert normalized.entry_price == Decimal("100.0")
    assert normalized.quantity == Decimal("0.12")
    assert normalized.stop_loss == Decimal("101.1")
    assert normalized.take_profit == Decimal("99.0")


def test_minimum_notional_is_enforced_after_quantity_step_rounding():
    rules = parse_symbol_rules("spot", spot_payload(), "BTCUSDT")
    with pytest.raises(ValueError, match="minimum"):
        normalize_paper_order(
            rules, side="buy", entry_price=100, quantity=0.001,
            stop_loss=99, take_profit=102,
        )


def test_inactive_symbol_is_rejected():
    with pytest.raises(ValueError, match="TRADING status"):
        parse_symbol_rules("spot", spot_payload(status="BREAK"), "BTCUSDT")


def test_non_perpetual_futures_contract_is_rejected():
    with pytest.raises(ValueError, match="perpetual"):
        parse_symbol_rules("futures", futures_payload(contract_type="CURRENT_QUARTER"), "ETHUSDT")


def test_price_rounding_uses_min_price_as_tick_anchor():
    rules = SymbolRules(
        market="spot",symbol="TESTUSDT",status="TRADING",contract_type=None,
        tick_size=Decimal("0.2"),min_price=Decimal("0.1"),max_price=Decimal("100"),
        step_size=Decimal("0.01"),min_qty=Decimal("0.01"),max_qty=Decimal("100"),
        min_notional=Decimal("0"),max_notional=None,quantity_filter="LOT_SIZE",
    )
    assert round_price(Decimal("1.11"),rules,"buy") == Decimal("1.3")
    assert round_price(Decimal("1.11"),rules,"sell") == Decimal("1.1")

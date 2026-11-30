from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict

class MarketCandidate(BaseModel):
    symbol: str
    last_price: float
    change_pct: float
    quote_volume: float
    trade_count: int = 0
    score: float = 0
    reasons: list[str] = Field(default_factory=list)

class TradeProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str
    side: Literal["buy", "sell"]
    market: Literal["spot", "futures"] = "spot"
    entry_price: float = Field(gt=0)
    stop_loss: float = Field(gt=0)
    take_profit: float = Field(gt=0)
    quantity: float = Field(gt=0)
    leverage: int = Field(default=1, ge=1, le=5)
    funding_rate: float | None = None
    next_funding_time: int | None = Field(default=None, gt=0)
    thesis: str = Field(min_length=10, max_length=2000)
    confidence: float = Field(ge=0, le=1)
    horizon_minutes: int = Field(ge=1, le=1440)

class AgentMessage(BaseModel):
    agent: str
    status: Literal["ok", "skipped", "error"]
    summary: str
    data: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class RiskDecision(BaseModel):
    approved: bool
    reasons: list[str]
    max_notional: float = 0

class PaperTrade(BaseModel):
    id: int
    symbol: str
    side: str
    quantity: float
    entry_price: float
    stop_loss: float
    take_profit: float
    status: str
    created_at: datetime


class BacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(pattern=r"^[A-Z0-9]{3,24}$")
    market: Literal["spot", "futures"] = "spot"
    strategy: Literal["sma_cross", "vwap_momentum"] = "sma_cross"
    interval: Literal["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"] = "1m"
    start_time_ms: int = Field(gt=0)
    end_time_ms: int = Field(gt=0)
    starting_balance: float = Field(default=10_000, gt=0, le=1_000_000)
    fee_rate: float | None = Field(default=None, ge=0, le=0.02)
    slippage_bps: float = Field(default=5, ge=0, le=100)
    risk_per_trade_pct: float = Field(default=0.25, gt=0, le=2)
    max_exposure_pct: float = Field(default=20, gt=0, le=100)
    stop_pct: float = Field(default=0.004, ge=0.001, le=0.05)
    take_profit_rr: float = Field(default=1.8, ge=1, le=5)
    leverage: int = Field(default=1, ge=1, le=5)
    train_fraction: float = Field(default=0.7, ge=0.5, le=0.9)


class BacktestCompareRequest(BacktestRequest):
    strategies: list[Literal["sma_cross", "vwap_momentum"]] = Field(
        default_factory=lambda: ["sma_cross", "vwap_momentum"], min_length=1, max_length=2
    )


class WalkForwardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(pattern=r"^[A-Z0-9]{3,24}$")
    market: Literal["spot", "futures"] = "spot"
    strategies: list[Literal["sma_cross", "vwap_momentum"]] = Field(
        default_factory=lambda: ["sma_cross", "vwap_momentum"], min_length=1, max_length=2
    )
    interval: Literal["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"] = "1m"
    start_time_ms: int = Field(gt=0)
    end_time_ms: int = Field(gt=0)
    starting_balance: float = Field(default=10_000, gt=0, le=1_000_000)
    fee_rate: float | None = Field(default=None, ge=0, le=0.02)
    slippage_bps: float = Field(default=5, ge=0, le=100)
    risk_per_trade_pct: float = Field(default=0.25, gt=0, le=2)
    max_exposure_pct: float = Field(default=20, gt=0, le=100)
    leverage: int = Field(default=1, ge=1, le=5)
    folds: int = Field(default=3, ge=2, le=5)
    initial_train_fraction: float = Field(default=0.5, ge=0.4, le=0.8)
    minimum_training_trades: int = Field(default=5, ge=1, le=100)
    stop_pct_grid: list[float] = Field(default_factory=lambda: [0.002, 0.003, 0.004, 0.006], min_length=2, max_length=6)
    take_profit_rr_grid: list[float] = Field(default_factory=lambda: [1.5, 1.8, 2.0, 2.5], min_length=2, max_length=6)


class KillSwitchResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: str = Field(min_length=1, max_length=40)

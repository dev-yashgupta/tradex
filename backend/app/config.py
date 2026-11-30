from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env",env_file_encoding="utf-8",extra="ignore")
    app_name: str = "ORBIT"
    environment: str = "development"
    database_url: str = "sqlite+aiosqlite:///./orbit.db"
    cors_origins: str = "http://localhost:5173"
    trading_mode: str = "paper"
    live_trading_enabled: bool = False
    autonomous_paper_enabled: bool = True
    autonomous_interval_seconds: int = 180
    paper_monitor_interval_seconds: int = 3
    binance_http_base: str = "https://api.binance.com"
    binance_futures_http_base: str = "https://fapi.binance.com"
    binance_spot_ws_base: str = "wss://stream.binance.com:9443"
    binance_futures_ws_public_base: str = "wss://fstream.binance.com/public"
    binance_futures_ws_market_base: str = "wss://fstream.binance.com/market"
    market_streaming_enabled: bool = True
    max_live_stream_symbols: int = 20
    market_watchlist_refresh_seconds: int = 300
    market_stale_after_seconds: int = 90
    websocket_rotate_after_seconds: int = 82_800
    quote_asset: str = "USDT"
    min_quote_volume_24h: float = 5_000_000
    max_scan_symbols: int = 40
    max_proposal_price_deviation_pct: float = 0.20
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    paper_starting_balance: float = 10_000
    paper_fee_rate: float = 0.001
    paper_slippage_bps: float = 5
    paper_execution_latency_ms: float = Field(default=100, ge=0, le=5000)
    paper_max_depth_age_seconds: float = Field(default=2, gt=0, le=10)
    paper_max_depth_impact_bps: float = Field(default=8, ge=0, le=100)
    paper_futures_fee_rate: float = 0.0005
    paper_futures_max_leverage: int = 5
    paper_futures_maintenance_margin_rate: float = 0.005
    paper_futures_liquidation_fee_rate: float = 0.001
    max_position_risk_pct: float = 0.25
    max_portfolio_exposure_pct: float = 20
    max_daily_loss_pct: float = 2
    max_open_positions: int = 3
    min_risk_reward: float = 1.5
    min_agent_confidence: float = 0.65
    exchange_rules_cache_seconds: int = 3600
    min_scalp_signal_score: int = 70
    max_scalp_spread_bps: float = 8
    max_scalp_signal_age_seconds: int = 20
    max_scalp_candle_age_seconds: int = 150
    max_futures_mark_age_seconds: int = 20
    portfolio_snapshot_interval_seconds: int = 60
    ai_provider_timeout_seconds: int = 30
    ai_cycle_timeout_seconds: int = 90
    ai_max_agent_calls_per_cycle: int = 3
    ai_max_concurrent_calls: int = 2
    ai_max_prompt_chars: int = 12_000
    ai_specialist_max_output_tokens: int = 700
    ai_orchestrator_max_output_tokens: int = 1_800
    ai_max_tool_calls_per_cycle: int = 6
    ai_gemini_input_usd_per_million: float = 0.0
    ai_gemini_output_usd_per_million: float = 0.0
    ai_deepseek_input_usd_per_million: float = 0.0
    ai_deepseek_output_usd_per_million: float = 0.0
    ai_anthropic_input_usd_per_million: float = 0.0
    ai_anthropic_output_usd_per_million: float = 0.0

settings = Settings()

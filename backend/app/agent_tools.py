"""Allow-listed Gemini tools. No exchange credentials and no live-order functions exist here."""
import re
import httpx
from app.config import settings
from app.schemas import TradeProposal

SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,24}$")

def build_tools(pending_proposals: list[dict]):
    def scan_market_tool(limit: int = 12) -> dict:
        """Scan Binance public Spot tickers and return liquid USDT candidates."""
        limit=max(1,min(int(limit),20))
        response=httpx.get(f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/24hr",timeout=10)
        response.raise_for_status()
        ranked=[]
        for row in response.json():
            symbol=str(row.get("symbol",""))
            if not symbol.endswith("USDT") or not symbol.isalnum(): continue
            try:
                volume=float(row["quoteVolume"]); price=float(row["lastPrice"]); change=float(row["priceChangePercent"])
            except (KeyError,TypeError,ValueError): continue
            if volume<settings.min_quote_volume_24h or price<=0: continue
            score=min(volume/50_000_000,5)+min(abs(change),10)*0.25
            ranked.append({"symbol":symbol,"price":price,"change_pct":change,"quote_volume":volume,"score":round(score,3)})
        ranked.sort(key=lambda x:x["score"],reverse=True)
        return {"source":"Binance public Spot ticker","items":ranked[:limit]}

    def scan_futures_market_tool(limit: int = 10) -> dict:
        """Scan Binance USD-M perpetual contracts and return liquidity, price change and current funding-rate context. Research only."""
        limit=max(1,min(int(limit),15))
        base=settings.binance_futures_http_base.rstrip("/")
        with httpx.Client(timeout=10) as client:
            tickers=client.get(f"{base}/fapi/v1/ticker/24hr"); tickers.raise_for_status()
            funding=client.get(f"{base}/fapi/v1/premiumIndex"); funding.raise_for_status()
        rates=funding.json()
        if isinstance(rates,dict): rates=[rates]
        by_symbol={x.get("symbol"):x for x in rates}
        ranked=[]
        for row in tickers.json():
            symbol=str(row.get("symbol",""))
            if not symbol.endswith("USDT") or not symbol.isalnum(): continue
            try:
                volume=float(row["quoteVolume"]); price=float(row["lastPrice"]); change=float(row["priceChangePercent"])
                rate=float(by_symbol.get(symbol,{}).get("lastFundingRate",0))
            except (KeyError,TypeError,ValueError): continue
            if volume<settings.min_quote_volume_24h or price<=0: continue
            score=min(volume/50_000_000,5)+min(abs(change),10)*0.25
            ranked.append({"symbol":symbol,"price":price,"change_pct":change,"quote_volume":volume,"funding_rate":rate,"score":round(score,3)})
        ranked.sort(key=lambda x:x["score"],reverse=True)
        return {"source":"Binance USD-M public endpoints","research_only":True,"items":ranked[:limit]}

    def inspect_symbol_tool(symbol: str, interval: str = "1m", limit: int = 40) -> dict:
        """Inspect a Binance Spot symbol using current ticker and recent candles; symbol must be like BTCUSDT."""
        symbol=symbol.upper().strip()
        if not SYMBOL_RE.fullmatch(symbol) or not symbol.endswith("USDT"):
            return {"error":"Only valid uppercase USDT symbols are supported."}
        if interval not in {"1m","3m","5m","15m"}:
            return {"error":"Unsupported interval. Use 1m, 3m, 5m or 15m."}
        limit=max(20,min(int(limit),100))
        base=settings.binance_http_base.rstrip("/")
        with httpx.Client(timeout=10) as client:
            ticker=client.get(f"{base}/api/v3/ticker/price",params={"symbol":symbol}); ticker.raise_for_status()
            candles=client.get(f"{base}/api/v3/klines",params={"symbol":symbol,"interval":interval,"limit":limit}); candles.raise_for_status()
        klines=candles.json(); closes=[float(k[4]) for k in klines]; volumes=[float(k[5]) for k in klines]
        if len(closes)<21: return {"symbol":symbol,"error":"Insufficient candle history."}
        fast=sum(closes[-9:])/9; slow=sum(closes[-21:])/21
        momentum=(closes[-1]/closes[-6]-1)*100
        average_volume=sum(volumes[-21:-1])/20
        volume_ratio=volumes[-1]/average_volume if average_volume else 0
        return {"symbol":symbol,"last_price":float(ticker.json()["price"]),"interval":interval,
            "fast_sma_9":fast,"slow_sma_21":slow,"momentum_5_bars_pct":round(momentum,4),
            "latest_volume_ratio":round(volume_ratio,3),"trend":"bullish" if fast>slow else "bearish",
            "candle_count":len(closes),"note":"Simple moving-average and volume features; not a predictive model."}

    def get_risk_policy_tool() -> dict:
        """Read the hard-coded paper-trading risk constraints. These limits cannot be changed by the agent."""
        return {"mode":"paper_only","live_trading_enabled":False,"position_risk_pct":settings.max_position_risk_pct,
            "max_portfolio_exposure_pct":settings.max_portfolio_exposure_pct,"max_daily_loss_pct":settings.max_daily_loss_pct,
            "max_open_positions":settings.max_open_positions,"minimum_risk_reward":settings.min_risk_reward,
            "minimum_confidence":settings.min_agent_confidence,"futures":"research_only"}

    def submit_paper_trade_proposal_tool(symbol: str, side: str, entry_price: float, stop_loss: float,
            take_profit: float, quantity: float, thesis: str, confidence: float,
            horizon_minutes: int=5, market: str="spot") -> dict:
        """Submit one proposed Spot paper buy for independent risk validation. This never places a live exchange order."""
        symbol=symbol.upper().strip()
        if not SYMBOL_RE.fullmatch(symbol) or not symbol.endswith("USDT"):
            return {"accepted":False,"reason":"Invalid USDT symbol."}
        if market!="spot" or side!="buy":
            return {"accepted":False,"reason":"Only Spot buy/long paper proposals are enabled. Futures are research-only."}
        try:
            with httpx.Client(timeout=8) as client:
                quote=client.get(f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/price",params={"symbol":symbol})
                quote.raise_for_status(); current_price=float(quote.json()["price"])
        except Exception as exc:
            return {"accepted":False,"reason":f"Fresh market quote unavailable: {type(exc).__name__}"}
        deviation=abs(float(entry_price)-current_price)/current_price*100
        if deviation>settings.max_proposal_price_deviation_pct:
            return {"accepted":False,"reason":"Proposed entry is stale versus current market quote.",
                    "current_price":current_price,"deviation_pct":round(deviation,4)}
        try:
            proposal=TradeProposal(symbol=symbol,side="buy",market="spot",entry_price=current_price,
                stop_loss=stop_loss,take_profit=take_profit,quantity=quantity,thesis=thesis,
                confidence=confidence,horizon_minutes=horizon_minutes)
        except Exception as exc:
            return {"accepted":False,"reason":f"Invalid proposal: {type(exc).__name__}"}
        if pending_proposals:
            return {"accepted":False,"reason":"Only one proposal per agent cycle is allowed."}
        pending_proposals.append(proposal.model_dump())
        return {"accepted":True,"status":"awaiting_deterministic_risk_validation","symbol":symbol,
                "current_price":current_price,"market":"spot","message":"No exchange order was placed."}

    return [scan_market_tool,scan_futures_market_tool,inspect_symbol_tool,get_risk_policy_tool,
            submit_paper_trade_proposal_tool]

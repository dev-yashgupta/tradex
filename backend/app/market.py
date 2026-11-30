import httpx
from app.config import settings
from app.schemas import MarketCandidate

class BinancePublicMarket:
    """Public Spot market data; deliberately has no authenticated order methods."""
    async def scan(self, limit: int | None = None) -> list[MarketCandidate]:
        url = f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/24hr"
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.get(url)
            response.raise_for_status()
            rows = response.json()
        candidates = []
        for row in rows:
            symbol = row.get("symbol", "")
            if not symbol.endswith(settings.quote_asset) or not symbol.isalnum():
                continue
            try:
                volume = float(row.get("quoteVolume", 0))
                price = float(row.get("lastPrice", 0))
                change = float(row.get("priceChangePercent", 0))
                count = int(row.get("count", 0))
            except (TypeError, ValueError):
                continue
            if volume < settings.min_quote_volume_24h or price <= 0:
                continue
            score = min(volume / 50_000_000, 5) + min(abs(change), 10) * 0.25
            candidates.append(MarketCandidate(symbol=symbol,last_price=price,change_pct=change,
                quote_volume=volume,trade_count=count,score=round(score,3),
                reasons=["24h quote-volume filter passed","Binance public Spot ticker"]))
        candidates.sort(key=lambda x:x.score, reverse=True)
        return candidates[:limit or settings.max_scan_symbols]

    async def get_last_price(self, symbol: str) -> float:
        symbol = symbol.upper().strip()
        if not symbol.endswith(settings.quote_asset) or not symbol.isalnum():
            raise ValueError("Only valid configured quote-asset symbols are supported.")
        url = f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/price"
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(url, params={"symbol": symbol})
            response.raise_for_status()
            payload = response.json()
        price = float(payload.get("price", 0))
        if price <= 0:
            raise ValueError("Exchange returned an invalid Spot price.")
        return price

    async def get_book_ticker(self, symbol: str) -> dict[str, float]:
        symbol = symbol.upper().strip()
        if not symbol.endswith(settings.quote_asset) or not symbol.isalnum():
            raise ValueError("Only valid configured quote-asset symbols are supported.")
        url = f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/bookTicker"
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(url, params={"symbol": symbol})
            response.raise_for_status()
            payload = response.json()
        bid, ask = float(payload.get("bidPrice", 0)), float(payload.get("askPrice", 0))
        if bid <= 0 or ask <= 0 or ask < bid:
            raise ValueError("Exchange returned an invalid Spot book ticker.")
        return {"bid": bid, "ask": ask}

    async def last_prices(self) -> dict[str, float]:
        url = f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/price"
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(url)
            response.raise_for_status()
            rows = response.json()
        return {str(row["symbol"]):float(row["price"]) for row in rows if row.get("symbol") and row.get("price")}

class BinancePublicFuturesMarket:
    """Public USD-M perpetual market research; no account or order endpoints."""
    async def scan(self, limit: int | None = None) -> list[dict]:
        base = settings.binance_futures_http_base.rstrip("/")
        async with httpx.AsyncClient(timeout=12) as client:
            tickers_response = await client.get(f"{base}/fapi/v1/ticker/24hr")
            tickers_response.raise_for_status()
            funding_response = await client.get(f"{base}/fapi/v1/premiumIndex")
            funding_response.raise_for_status()
        funding_rows = funding_response.json()
        if isinstance(funding_rows, dict):
            funding_rows = [funding_rows]
        funding = {row.get("symbol"):row for row in funding_rows}
        ranked = []
        for row in tickers_response.json():
            symbol = str(row.get("symbol",""))
            if not symbol.endswith(settings.quote_asset) or not symbol.isalnum():
                continue
            try:
                volume=float(row.get("quoteVolume",0)); price=float(row.get("lastPrice",0))
                change=float(row.get("priceChangePercent",0))
            except (TypeError,ValueError):
                continue
            if volume < settings.min_quote_volume_24h or price <= 0:
                continue
            premium=funding.get(symbol,{})
            try:
                rate=float(premium.get("lastFundingRate",0))
            except (TypeError,ValueError):
                rate=0.0
            score=min(volume/50_000_000,5)+min(abs(change),10)*0.25
            ranked.append({"symbol":symbol,"last_price":price,"change_pct":change,"quote_volume":volume,
                "funding_rate":rate,"next_funding_time":premium.get("nextFundingTime"),
                "mark_price":float(premium.get("markPrice",price) or price),"score":round(score,3)})
        ranked.sort(key=lambda x:x["score"],reverse=True)
        return ranked[:limit or settings.max_scan_symbols]


    async def get_mark_data(self, symbol: str) -> dict:
        symbol = symbol.upper().strip()
        if not symbol.endswith(settings.quote_asset) or not symbol.isalnum():
            raise ValueError("Only valid configured quote-asset perpetual symbols are supported.")
        url = f"{settings.binance_futures_http_base.rstrip('/')}/fapi/v1/premiumIndex"
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(url, params={"symbol": symbol})
            response.raise_for_status()
            payload = response.json()
        price = float(payload.get("markPrice", 0))
        if price <= 0:
            raise ValueError("Exchange returned an invalid Futures mark price.")
        payload["mark_price"] = price
        payload["funding_rate"] = float(payload.get("lastFundingRate") or 0)
        payload["next_funding_time"] = int(payload.get("nextFundingTime") or 0) or None
        return payload

    async def get_mark_price(self, symbol: str) -> float:
        payload = await self.get_mark_data(symbol)
        return float(payload["markPrice"])

    async def get_book_ticker(self, symbol: str) -> dict[str, float]:
        symbol = symbol.upper().strip()
        if not symbol.endswith(settings.quote_asset) or not symbol.isalnum():
            raise ValueError("Only valid configured quote-asset perpetual symbols are supported.")
        url = f"{settings.binance_futures_http_base.rstrip('/')}/fapi/v1/ticker/bookTicker"
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(url, params={"symbol": symbol})
            response.raise_for_status()
            payload = response.json()
        bid, ask = float(payload.get("bidPrice", 0)), float(payload.get("askPrice", 0))
        if bid <= 0 or ask <= 0 or ask < bid:
            raise ValueError("Exchange returned an invalid Futures book ticker.")
        return {"bid": bid, "ask": ask}

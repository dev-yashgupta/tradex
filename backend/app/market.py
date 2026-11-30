import httpx
from app.config import settings
from app.schemas import MarketCandidate

class BinancePublicMarket:
    """Public market-data client. Intentionally contains no authenticated order methods."""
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

    async def last_prices(self) -> dict[str, float]:
        url = f"{settings.binance_http_base.rstrip('/')}/api/v3/ticker/price"
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(url)
            response.raise_for_status()
            rows = response.json()
        return {str(row["symbol"]):float(row["price"]) for row in rows if row.get("symbol") and row.get("price")}

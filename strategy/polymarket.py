"""Polymarket public-data helpers for the Harborline Event Momentum desk.

No API key is needed: Gamma lists the markets, the CLOB order book gives the
best bid/ask and the data-api serves each contract's price history.

predicted.gg builds its symbol for one side of a Polymarket market from the
market's slug and a short digest of the token id; the same function here lets
us map a predicted.gg symbol back to its Polymarket token so we can read the
price of the exact contract we are trading.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
import json
import re
import urllib.request
from typing import Any

USER_AGENT = "harborline-event-momentum/1.0"
GAMMA_MARKETS = "https://gamma-api.polymarket.com/markets"
CLOB_BOOKS = "https://clob.polymarket.com/books"
CLOB_BOOK = "https://clob.polymarket.com/book"
DATA_HISTORY = "https://data-api.polymarket.com/v2/prices-history"
MARKETS_READ = 500


def fetch_json(url: str, payload: Any = None) -> Any:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Accept": "application/json", "Content-Type": "application/json",
                                                           "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def contract_symbol(slug: str, side: str, token: str) -> str:
    """The predicted.gg symbol for one side of a Polymarket market (same rule
    predicted.gg uses: upper-case slug with non-alphanumerics collapsed to
    underscores, truncated with a digest of the token when over 64 chars)."""
    suffix = f"_{side}.POLYMARKET"
    name = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_")
    room = 64 - len(suffix)
    if len(name) > room:
        digest = hashlib.sha256(f"{name}:{token}".encode("utf-8")).hexdigest()[:8].upper()
        name = f"{name[: room - 9].rstrip('_')}_{digest}"
    return name + suffix


def contract_symbol_fx(slug: str, side: str, tokens: list[str]) -> str:
    """Like contract_symbol, picking the token that belongs to ``side``."""
    return contract_symbol(slug, side, tokens[1] if side == "NO" else tokens[0])


def find_contracts(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Look up predicted.gg prediction symbols among Polymarket's active markets,
    most-traded first.  Returns symbol -> {token, volume, ends_at, question}."""
    wanted = set(symbols)
    found: dict[str, dict[str, Any]] = {}
    for offset in range(0, MARKETS_READ, 100):
        markets = fetch_json(
            GAMMA_MARKETS + f"?active=true&closed=false&order=volume24hr&ascending=false&limit=100&offset={offset}")
        for market in markets:
            tokens = market.get("positionIds" if market.get("version") == "v2" else "clobTokenIds") or []
            if isinstance(tokens, str):
                tokens = json.loads(tokens)
            if not market.get("slug") or len(tokens) != 2:
                continue
            for side, token in zip(("YES", "NO"), tokens):
                symbol = contract_symbol(market["slug"], side, token)
                if symbol in wanted:
                    ends_at = 0.0
                    if market.get("endDate"):
                        try:
                            ends_at = datetime.fromisoformat(market["endDate"].replace("Z", "+00:00")).timestamp()
                        except ValueError:
                            ends_at = 0.0
                    found[symbol] = {"token": token, "volume": float(market.get("volume24hr") or 0.0),
                                      "ends_at": ends_at, "question": market.get("question") or ""}
        if len(markets) < 100 or len(found) == len(wanted):
            break
    return found


def fetch_books(tokens: list[str]) -> dict[str, tuple[float, float]]:
    """Best bid and ask for each token in one call; tokens missing a side are left out."""
    if not tokens:
        return {}
    books: dict[str, tuple[float, float]] = {}
    docs = fetch_json(CLOB_BOOKS, [{"token_id": t} for t in tokens])
    for doc in docs:
        bids = [float(level["price"]) for level in doc.get("bids") or []]
        asks = [float(level["price"]) for level in doc.get("asks") or []]
        if bids and asks:
            books[doc["asset_id"]] = (max(bids), min(asks))
    return books


def fetch_price_history(token: str, interval: str = "1w", bucket_seconds: int = 3600) -> list[float]:
    """Hourly price history (oldest first) for one token from Polymarket's data-api."""
    url = f"{DATA_HISTORY}?token_id={token}&interval={interval}&bucketSeconds={bucket_seconds}"
    doc = fetch_json(url)
    rows = doc.get("data") or []
    return [float(r["price"]) for r in rows if isinstance(r.get("price"), (int, float)) and float(r["price"]) > 0.0]

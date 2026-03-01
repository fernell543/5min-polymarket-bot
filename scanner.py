"""
scanner.py — Fetches active Polymarket markets that expire within the
             configured window and have enough liquidity to trade.
"""

import logging
import requests
from datetime import datetime, timezone
from typing import Optional

from config import (
    GAMMA_HOST,
    POLYMARKET_HOST,
    MIN_EXPIRY_SEC,
    MAX_EXPIRY_SEC,
    MIN_LIQUIDITY,
)

log = logging.getLogger(__name__)


class MarketScanner:
    """Polls Polymarket for tradeable short-duration markets."""

    def __init__(self):
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "polymarket-bot/1.0"})

    # ── Public API ────────────────────────────────────────────────────────────

    def get_active_5min_markets(self) -> list[dict]:
        """
        Return a list of market dicts that:
          • are active and not closed
          • expire within [MIN_EXPIRY_SEC, MAX_EXPIRY_SEC] from now
          • have combined top-of-book liquidity >= MIN_LIQUIDITY
        """
        raw = self._fetch_markets()
        now = datetime.now(timezone.utc)
        qualified = []

        for m in raw:
            try:
                if not self._is_tradeable(m, now):
                    continue

                enriched = self._enrich_with_orderbook(m)
                if enriched is None:
                    continue

                qualified.append(enriched)
            except Exception as e:
                log.debug("Skipping market %s: %s", m.get("condition_id", "?"), e)

        log.info("Scanner: %d/%d markets qualify", len(qualified), len(raw))
        return qualified

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _fetch_markets(self) -> list[dict]:
        """Pull the full market list from Polymarket's Gamma API."""
        try:
            # Gamma API returns richer metadata than the CLOB /markets endpoint
            resp = self._session.get(
                f"{GAMMA_HOST}/markets",
                params={"active": "true", "closed": "false", "limit": 500},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            # Gamma wraps results in {"markets": [...]} or returns a list
            if isinstance(data, list):
                return data
            return data.get("markets", data.get("data", []))
        except Exception as e:
            log.error("Failed to fetch markets: %s", e)
            return []

    def _is_tradeable(self, market: dict, now: datetime) -> bool:
        """Check expiry window and basic market state."""
        if market.get("closed") or not market.get("active", True):
            return False

        end_iso = market.get("end_date_iso") or market.get("endDateIso")
        if not end_iso:
            return False

        end_dt = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        seconds_left = (end_dt - now).total_seconds()

        return MIN_EXPIRY_SEC <= seconds_left <= MAX_EXPIRY_SEC

    def _enrich_with_orderbook(self, market: dict) -> Optional[dict]:
        """
        Attach live order-book data to the market dict.
        Returns None if the market lacks sufficient liquidity.
        """
        tokens = market.get("tokens", [])
        if not tokens:
            # Some markets store token ids differently
            yes_id = market.get("clobTokenIds", [None])[0]
            no_id  = market.get("clobTokenIds", [None, None])[1]
            if not yes_id:
                return None
            tokens = [
                {"token_id": yes_id, "outcome": "Yes"},
                {"token_id": no_id,  "outcome": "No"} if no_id else {},
            ]

        yes_token = next((t for t in tokens if t.get("outcome", "").lower() == "yes"), None)
        no_token  = next((t for t in tokens if t.get("outcome", "").lower() == "no"),  None)

        if not yes_token:
            return None

        yes_book = self._get_book(yes_token["token_id"])
        if yes_book is None:
            return None

        best_bid, best_ask = self._best_prices(yes_book)
        if best_bid is None or best_ask is None:
            return None

        liquidity = self._top_of_book_liquidity(yes_book)
        if liquidity < MIN_LIQUIDITY:
            log.debug(
                "Market %s: liquidity $%.1f < threshold",
                market.get("condition_id"), liquidity,
            )
            return None

        mid = (best_bid + best_ask) / 2.0

        market["_yes_token_id"] = yes_token["token_id"]
        market["_no_token_id"]  = no_token["token_id"] if no_token else None
        market["_best_bid"]     = best_bid
        market["_best_ask"]     = best_ask
        market["_mid_price"]    = mid
        market["_liquidity"]    = liquidity
        return market

    def _get_book(self, token_id: str) -> Optional[dict]:
        try:
            resp = self._session.get(
                f"{POLYMARKET_HOST}/book",
                params={"token_id": token_id},
                timeout=8,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            log.debug("Order book fetch failed for %s: %s", token_id, e)
            return None

    @staticmethod
    def _best_prices(book: dict) -> tuple[Optional[float], Optional[float]]:
        bids = book.get("bids", [])
        asks = book.get("asks", [])
        best_bid = max((float(b["price"]) for b in bids), default=None)
        best_ask = min((float(a["price"]) for a in asks), default=None)
        return best_bid, best_ask

    @staticmethod
    def _top_of_book_liquidity(book: dict) -> float:
        """Sum the $ value of the top-3 levels on each side."""
        def level_value(levels: list, top_n: int = 3) -> float:
            total = 0.0
            for lvl in sorted(levels, key=lambda x: float(x["price"]), reverse=True)[:top_n]:
                total += float(lvl["price"]) * float(lvl["size"])
            return total

        return level_value(book.get("bids", [])) + level_value(book.get("asks", []))

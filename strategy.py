"""
strategy.py — Momentum strategy for Polymarket 5-min binary markets.

Logic
-----
We maintain a rolling price history (mid-price snapshots) per market.
On each cycle we compute:

  momentum = (current_mid - oldest_mid) / oldest_mid

  • momentum >  MOMENTUM_BUY_THR  → buy YES (price rising)
  • momentum < MOMENTUM_SELL_THR  → buy NO  (price falling)
  • otherwise                     → no trade

Additional filters:
  - Spread must be < 10 % (ensures we're not paying huge crossing cost)
  - Price must not be extreme (< 0.05 or > 0.95) — near-resolved markets
    are too binary to momentum-trade safely
"""

import logging
from collections import defaultdict, deque
from typing import Optional

from config import (
    PRICE_HISTORY_LEN,
    MOMENTUM_BUY_THR,
    MOMENTUM_SELL_THR,
)

log = logging.getLogger(__name__)

# Returned by evaluate(); consumed by executor
class Signal:
    __slots__ = ("market", "side", "token_id", "price", "momentum")

    def __init__(self, market: dict, side: str, token_id: str, price: float, momentum: float):
        self.market    = market
        self.side      = side        # "YES" or "NO"
        self.token_id  = token_id
        self.price     = price       # limit price to submit
        self.momentum  = momentum


class MomentumStrategy:
    """Tracks per-market price history and emits buy signals."""

    MAX_SPREAD_PCT  = 0.10   # ignore markets with spread > 10 %
    MIN_PRICE       = 0.05   # don't trade near-certain NO outcomes
    MAX_PRICE       = 0.95   # don't trade near-certain YES outcomes

    def __init__(self):
        # condition_id → deque of mid prices
        self._history: dict[str, deque] = defaultdict(
            lambda: deque(maxlen=PRICE_HISTORY_LEN)
        )

    # ── Public API ────────────────────────────────────────────────────────────

    def update(self, market: dict) -> None:
        """Record latest mid-price for a market (call every scan cycle)."""
        cid = market["condition_id"]
        mid = market["_mid_price"]
        self._history[cid].append(mid)

    def evaluate(self, market: dict) -> Optional[Signal]:
        """
        Update history and return a Signal if momentum threshold is crossed,
        or None if we should not trade this market right now.
        """
        self.update(market)

        cid     = market["condition_id"]
        history = self._history[cid]

        if len(history) < 2:
            log.debug("%s: not enough history yet (%d pts)", cid[:8], len(history))
            return None

        best_bid = market["_best_bid"]
        best_ask = market["_best_ask"]
        mid      = market["_mid_price"]

        # ── Sanity filters ────────────────────────────────────────────────────
        spread_pct = (best_ask - best_bid) / max(best_ask, 1e-9)
        if spread_pct > self.MAX_SPREAD_PCT:
            log.debug("%s: spread %.1f%% too wide", cid[:8], spread_pct * 100)
            return None

        if mid < self.MIN_PRICE or mid > self.MAX_PRICE:
            log.debug("%s: mid price %.3f near boundary", cid[:8], mid)
            return None

        # ── Momentum calculation ──────────────────────────────────────────────
        oldest   = history[0]
        current  = history[-1]
        momentum = (current - oldest) / max(oldest, 1e-9)

        log.debug(
            "%s: momentum %.4f  (oldest=%.3f current=%.3f)",
            cid[:8], momentum, oldest, current,
        )

        # ── Signal emission ───────────────────────────────────────────────────
        if momentum >= MOMENTUM_BUY_THR:
            # YES price rising → buy YES, limit at ask (aggressive fill)
            return Signal(
                market   = market,
                side     = "YES",
                token_id = market["_yes_token_id"],
                price    = round(min(best_ask + 0.01, 0.99), 3),
                momentum = momentum,
            )

        if momentum <= MOMENTUM_SELL_THR:
            # YES price falling → buy NO, limit at ask price of NO
            # NO price = 1 - YES price (approx)
            no_ask = round(1.0 - best_bid, 3)   # approximate NO ask
            no_id  = market.get("_no_token_id")
            if not no_id:
                log.debug("%s: no NO token id available", cid[:8])
                return None
            return Signal(
                market   = market,
                side     = "NO",
                token_id = no_id,
                price    = min(no_ask + 0.01, 0.99),
                momentum = momentum,
            )

        return None

    def purge_expired(self, active_condition_ids: set[str]) -> None:
        """Remove history for markets that are no longer active."""
        stale = [k for k in self._history if k not in active_condition_ids]
        for k in stale:
            del self._history[k]
        if stale:
            log.debug("Purged history for %d expired markets", len(stale))

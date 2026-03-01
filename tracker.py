"""
tracker.py — Tracks open positions, evaluates TP/SL, and maintains a
             running P&L log.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

import requests

from config import POLYMARKET_HOST, TAKE_PROFIT_PCT, STOP_LOSS_PCT
from executor import Position

log = logging.getLogger(__name__)


class PositionTracker:
    """Maintains the set of live positions and decides when to exit."""

    def __init__(self):
        self._open:   list[Position] = []
        self._closed: list[dict]     = []
        self._session = requests.Session()

    # ── Position list management ──────────────────────────────────────────────

    @property
    def open_positions(self) -> list[Position]:
        return list(self._open)

    def add(self, pos: Position) -> None:
        self._open.append(pos)
        log.info("Position added: %s", pos)

    def is_in_market(self, condition_id: str) -> bool:
        return any(p.condition_id == condition_id for p in self._open)

    def count(self) -> int:
        return len(self._open)

    # ── Price fetching ────────────────────────────────────────────────────────

    def current_price(self, pos: Position) -> Optional[float]:
        """Fetch the latest mid-price for the position's token."""
        try:
            resp = self._session.get(
                f"{POLYMARKET_HOST}/book",
                params={"token_id": pos.token_id},
                timeout=8,
            )
            resp.raise_for_status()
            book = resp.json()
            bids = book.get("bids", [])
            asks = book.get("asks", [])
            if not bids or not asks:
                return None
            best_bid = max(float(b["price"]) for b in bids)
            best_ask = min(float(a["price"]) for a in asks)
            return (best_bid + best_ask) / 2.0
        except Exception as e:
            log.debug("Price fetch failed for %s: %s", pos.token_id[:8], e)
            return None

    # ── Exit logic ────────────────────────────────────────────────────────────

    def check_exits(self, executor) -> list[tuple[Position, str]]:
        """
        Evaluate all open positions against TP, SL, and expiry.
        Returns a list of (Position, reason) pairs to be closed.
        """
        to_close = []
        now      = datetime.now(timezone.utc)

        for pos in self._open:
            price = self.current_price(pos)

            # ── Expiry: market resolved or almost resolved ─────────────────
            try:
                end_dt = datetime.fromisoformat(
                    pos.market_end_iso.replace("Z", "+00:00")
                )
                secs_left = (end_dt - now).total_seconds()
                if secs_left <= 15:
                    to_close.append((pos, "expiry"))
                    continue
            except Exception:
                pass

            if price is None:
                continue

            # ── Take-profit ────────────────────────────────────────────────
            if price >= pos.take_profit:
                to_close.append((pos, "take_profit"))
                continue

            # ── Stop-loss ──────────────────────────────────────────────────
            if price <= pos.stop_loss:
                to_close.append((pos, "stop_loss"))
                continue

        return to_close

    def mark_closed(self, pos: Position, reason: str, exit_price: Optional[float] = None) -> None:
        self._open.remove(pos)
        pnl = pos.pnl_at(exit_price) if exit_price else None
        self._closed.append({
            "condition_id": pos.condition_id,
            "side":         pos.side,
            "entry_price":  pos.entry_price,
            "exit_price":   exit_price,
            "size_shares":  pos.size_shares,
            "pnl":          pnl,
            "reason":       reason,
        })
        log.info(
            "Position closed | %s %s | reason=%s | pnl=%s",
            pos.side,
            pos.condition_id[:8],
            reason,
            f"${pnl:.3f}" if pnl is not None else "unknown",
        )

    # ── Reporting ─────────────────────────────────────────────────────────────

    def print_summary(self) -> None:
        realized = sum(c["pnl"] for c in self._closed if c["pnl"] is not None)
        log.info(
            "── Portfolio: %d open | %d closed | realized PnL: $%.3f ──",
            len(self._open),
            len(self._closed),
            realized,
        )
        for pos in self._open:
            price = self.current_price(pos)
            if price:
                log.info(
                    "  [OPEN] %s %-8s entry=%.3f now=%.3f pnl=$%.3f",
                    pos.side,
                    pos.condition_id[:8] + "…",
                    pos.entry_price,
                    price,
                    pos.pnl_at(price),
                )
        for c in self._closed[-5:]:
            log.info(
                "  [DONE] %s %-8s entry=%.3f exit=%s pnl=%s reason=%s",
                c["side"],
                c["condition_id"][:8] + "…",
                c["entry_price"],
                f"{c['exit_price']:.3f}" if c["exit_price"] else "?",
                f"${c['pnl']:.3f}" if c["pnl"] is not None else "?",
                c["reason"],
            )

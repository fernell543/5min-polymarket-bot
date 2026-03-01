"""
executor.py — Handles all order placement and cancellation via the
              Polymarket CLOB API (py-clob-client).
"""

import logging
from typing import Optional

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import OrderArgs, OrderType
from py_clob_client.constants import POLYGON
from py_clob_client.order_builder.constants import BUY

from config import (
    PRIVATE_KEY,
    POLYMARKET_HOST,
    ORDER_SIZE_USDC,
    TAKE_PROFIT_PCT,
    STOP_LOSS_PCT,
)
from strategy import Signal

log = logging.getLogger(__name__)


class Position:
    """Represents a live position."""

    __slots__ = (
        "order_id", "condition_id", "side", "token_id",
        "entry_price", "size_shares", "cost_usdc",
        "take_profit", "stop_loss", "market_end_iso",
        "open_order_ids",
    )

    def __init__(
        self,
        order_id: str,
        condition_id: str,
        side: str,
        token_id: str,
        entry_price: float,
        size_shares: float,
        cost_usdc: float,
        market_end_iso: str,
    ):
        self.order_id       = order_id
        self.condition_id   = condition_id
        self.side           = side
        self.token_id       = token_id
        self.entry_price    = entry_price
        self.size_shares    = size_shares
        self.cost_usdc      = cost_usdc
        self.market_end_iso = market_end_iso
        self.take_profit    = round(entry_price * (1 + TAKE_PROFIT_PCT), 4)
        self.stop_loss      = round(entry_price * (1 - STOP_LOSS_PCT),  4)
        self.open_order_ids: list[str] = []

    def pnl_at(self, current_price: float) -> float:
        return (current_price - self.entry_price) * self.size_shares

    def __repr__(self) -> str:
        return (
            f"Position({self.side} {self.condition_id[:8]}… "
            f"entry={self.entry_price:.3f} TP={self.take_profit:.3f} SL={self.stop_loss:.3f})"
        )


class OrderExecutor:
    """Wraps py-clob-client to place, monitor, and close orders."""

    def __init__(self):
        self.client = ClobClient(
            host     = POLYMARKET_HOST,
            key      = PRIVATE_KEY,
            chain_id = POLYGON,
        )
        self._authenticate()

    # ── Auth ──────────────────────────────────────────────────────────────────

    def _authenticate(self) -> None:
        try:
            creds = self.client.create_or_derive_api_creds()
            self.client.set_api_creds(creds)
            log.info("Authenticated with Polymarket CLOB (address=%s)", self.client.get_address())
        except Exception as e:
            log.error("Auth failed: %s", e)
            raise

    # ── Balance ───────────────────────────────────────────────────────────────

    def get_usdc_balance(self) -> float:
        try:
            bal = self.client.get_balance()
            return float(bal)
        except Exception as e:
            log.warning("Could not fetch balance: %s", e)
            return 0.0

    # ── Order placement ───────────────────────────────────────────────────────

    def place_entry(self, signal: Signal) -> Optional[Position]:
        """
        Place a limit GTC order based on a momentum signal.
        Returns a Position object if the order was accepted, else None.
        """
        market    = signal.market
        price     = signal.price
        size_usdc = ORDER_SIZE_USDC

        # shares = USDC / price
        size_shares = round(size_usdc / price, 2)

        log.info(
            "Placing %s order | market=%s | price=%.3f | shares=%.2f | cost=~$%.2f",
            signal.side,
            market.get("question", market["condition_id"])[:60],
            price,
            size_shares,
            size_usdc,
        )

        try:
            order_args = OrderArgs(
                token_id = signal.token_id,
                price    = price,
                size     = size_shares,
                side     = BUY,
            )
            signed = self.client.create_order(order_args)
            resp   = self.client.post_order(signed, OrderType.GTC)

            order_id = resp.get("orderID") or resp.get("order_id") or resp.get("id")
            if not order_id:
                log.warning("Order placement response missing ID: %s", resp)
                return None

            log.info("Order accepted | id=%s", order_id)

            return Position(
                order_id       = order_id,
                condition_id   = market["condition_id"],
                side           = signal.side,
                token_id       = signal.token_id,
                entry_price    = price,
                size_shares    = size_shares,
                cost_usdc      = size_usdc,
                market_end_iso = market.get("end_date_iso") or market.get("endDateIso", ""),
            )

        except Exception as e:
            log.error("Order placement failed: %s", e)
            return None

    # ── Exit / take-profit / stop-loss ────────────────────────────────────────

    def close_position(self, pos: Position, current_price: float, reason: str = "manual") -> bool:
        """
        Sell the position at market (FOK limit at best bid) to lock in PnL.
        Returns True if the close order was accepted.
        """
        from py_clob_client.order_builder.constants import SELL

        # Sell at a small discount from current price to ensure fill
        sell_price = round(max(current_price - 0.02, 0.01), 4)

        log.info(
            "Closing %s [%s] | entry=%.3f current=%.3f reason=%s pnl=$%.2f",
            pos.side,
            pos.condition_id[:8],
            pos.entry_price,
            current_price,
            reason,
            pos.pnl_at(current_price),
        )

        try:
            order_args = OrderArgs(
                token_id = pos.token_id,
                price    = sell_price,
                size     = pos.size_shares,
                side     = SELL,
            )
            signed = self.client.create_order(order_args)
            resp   = self.client.post_order(signed, OrderType.FOK)
            log.info("Close order response: %s", resp)
            return True
        except Exception as e:
            log.error("Failed to close position %s: %s", pos.order_id, e)
            return False

    def cancel_order(self, order_id: str) -> None:
        try:
            self.client.cancel(order_id)
            log.info("Cancelled order %s", order_id)
        except Exception as e:
            log.warning("Cancel failed for %s: %s", order_id, e)

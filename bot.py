"""
bot.py — Polymarket 5-minute momentum trading bot
─────────────────────────────────────────────────
Cycle (every POLL_INTERVAL seconds):
  1. Scan for 5-min markets with sufficient liquidity
  2. Update momentum price history for every qualified market
  3. Close any open positions at TP / SL / expiry
  4. Open new positions where momentum signal fires (up to MAX_OPEN_POSITIONS)
  5. Print portfolio summary

Run:
    python bot.py
"""

import logging
import sys
import time
from datetime import datetime

from config import (
    POLL_INTERVAL,
    MAX_OPEN_POSITIONS,
    WALLET_ADDRESS,
)
from scanner  import MarketScanner
from strategy import MomentumStrategy
from executor import OrderExecutor
from tracker  import PositionTracker

# ── Logging setup ─────────────────────────────────────────────────────────────
logging.basicConfig(
    level   = logging.INFO,
    format  = "%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt = "%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("bot.log", mode="a"),
    ],
)
log = logging.getLogger("bot")

# Quieten noisy third-party libs
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("web3").setLevel(logging.WARNING)


# ── Main loop ─────────────────────────────────────────────────────────────────

def main() -> None:
    log.info("=" * 60)
    log.info("Polymarket 5-min Momentum Bot starting")
    log.info("Wallet : %s", WALLET_ADDRESS)
    log.info("=" * 60)

    scanner  = MarketScanner()
    strategy = MomentumStrategy()
    executor = OrderExecutor()
    tracker  = PositionTracker()

    balance = executor.get_usdc_balance()
    log.info("USDC balance: $%.2f", balance)

    cycle = 0

    while True:
        cycle += 1
        t0 = time.monotonic()
        log.info("── Cycle %d at %s ──", cycle, datetime.now().strftime("%H:%M:%S"))

        try:
            _run_cycle(scanner, strategy, executor, tracker)
        except KeyboardInterrupt:
            log.info("Interrupted — shutting down")
            break
        except Exception as e:
            log.error("Unhandled cycle error: %s", e, exc_info=True)

        elapsed = time.monotonic() - t0
        sleep   = max(0.0, POLL_INTERVAL - elapsed)
        log.debug("Cycle took %.1fs, sleeping %.1fs", elapsed, sleep)
        time.sleep(sleep)


def _run_cycle(
    scanner:  MarketScanner,
    strategy: MomentumStrategy,
    executor: OrderExecutor,
    tracker:  PositionTracker,
) -> None:

    # ── 1. Fetch qualifying markets ───────────────────────────────────────────
    markets = scanner.get_active_5min_markets()
    active_ids = {m["condition_id"] for m in markets}
    strategy.purge_expired(active_ids)

    # ── 2. Always feed price history (even if we won't trade) ─────────────────
    for market in markets:
        strategy.update(market)

    # ── 3. Evaluate exits on existing positions ───────────────────────────────
    to_close = tracker.check_exits(executor)
    for pos, reason in to_close:
        price = tracker.current_price(pos)
        success = executor.close_position(pos, current_price=price or pos.entry_price, reason=reason)
        if success:
            tracker.mark_closed(pos, reason=reason, exit_price=price)

    # ── 4. Consider new entries ───────────────────────────────────────────────
    open_count = tracker.count()

    if open_count < MAX_OPEN_POSITIONS:
        for market in markets:
            if open_count >= MAX_OPEN_POSITIONS:
                break

            cid = market["condition_id"]
            if tracker.is_in_market(cid):
                continue

            signal = strategy.evaluate(market)
            if signal is None:
                continue

            log.info(
                "Signal: %s %s | momentum=%.3f | price=%.3f",
                signal.side,
                market.get("question", cid)[:55],
                signal.momentum,
                signal.price,
            )

            position = executor.place_entry(signal)
            if position:
                tracker.add(position)
                open_count += 1

    # ── 5. Summary ────────────────────────────────────────────────────────────
    tracker.print_summary()


if __name__ == "__main__":
    main()

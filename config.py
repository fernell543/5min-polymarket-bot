import os
from dotenv import load_dotenv

load_dotenv()

# ── Credentials ──────────────────────────────────────────────────────────────
PRIVATE_KEY      = os.getenv("PRIVATE_KEY")
WALLET_ADDRESS   = os.getenv("WALLET_ADDRESS")

# ── Polymarket CLOB ───────────────────────────────────────────────────────────
POLYMARKET_HOST  = "https://clob.polymarket.com"
GAMMA_HOST       = "https://gamma-api.polymarket.com"   # market metadata
CHAIN_ID         = 137                                  # Polygon mainnet

# ── Market filter ─────────────────────────────────────────────────────────────
# Only trade markets resolving within this window (seconds from now)
MIN_EXPIRY_SEC   = 60       # don't enter if less than 1 min left
MAX_EXPIRY_SEC   = 600      # 10-minute outer bound (covers "5-min" markets)
MIN_LIQUIDITY    = 50.0     # minimum $ on best bid+ask combined

# ── Momentum signal ───────────────────────────────────────────────────────────
PRICE_HISTORY_LEN  = 6      # keep last N mid-price snapshots
MOMENTUM_BUY_THR   = 0.025  # +2.5% rise → buy YES
MOMENTUM_SELL_THR  = -0.025 # -2.5% drop → buy NO

# ── Position sizing & risk ────────────────────────────────────────────────────
ORDER_SIZE_USDC    = 15.0   # $ per trade
MAX_OPEN_POSITIONS = 4
TAKE_PROFIT_PCT    = 0.08   # close when up 8 %
STOP_LOSS_PCT      = 0.04   # close when down 4 %

# ── Bot timing ────────────────────────────────────────────────────────────────
POLL_INTERVAL      = 30     # seconds between scan cycles

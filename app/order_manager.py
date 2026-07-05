"""
order_manager.py
Manages order state transitions and persistence using SQLite.
FIX order lifecycle: New -> PendingNew -> Filled / PartialFill / Rejected / Cancelled
"""

import logging
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

DB_PATH = Path("./store/orders.db")


class OrderStatus(str, Enum):
    PENDING_SUBMIT = "PENDING_SUBMIT"   # Created in UI, not yet sent
    PENDING_NEW    = "PENDING_NEW"      # Sent to broker, awaiting ack
    NEW            = "NEW"              # Acknowledged by broker (ExecType=0)
    PARTIAL_FILL   = "PARTIAL_FILL"     # Partially filled (ExecType=1)
    FILLED         = "FILLED"           # Fully filled (ExecType=2)
    REJECTED       = "REJECTED"         # Rejected by broker (ExecType=8)
    CANCELLED      = "CANCELLED"        # Cancelled (ExecType=4)
    EXPIRED        = "EXPIRED"          # Expired (ExecType=C)
    ERROR          = "ERROR"            # Internal error


class OrderSide(str, Enum):
    BUY  = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET         = "MARKET"
    LIMIT          = "LIMIT"
    MARKET_ON_OPEN = "MARKET_ON_OPEN"
    LIMIT_ON_OPEN  = "LIMIT_ON_OPEN"


@dataclass
class Order:
    symbol: str
    side: OrderSide
    quantity: float
    country: str
    currency: str
    order_type: OrderType = OrderType.MARKET_ON_OPEN
    limit_price: Optional[float] = None
    status: OrderStatus = OrderStatus.PENDING_SUBMIT
    cl_ord_id: str = field(default_factory=lambda: f"ORD-{uuid.uuid4().hex[:8].upper()}")
    broker_order_id: Optional[str] = None
    filled_qty: float = 0.0
    avg_fill_price: Optional[float] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    error_msg: Optional[str] = None
    fix_messages: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "cl_ord_id": self.cl_ord_id,
            "symbol": self.symbol,
            "side": self.side.value,
            "quantity": self.quantity,
            "country": self.country,
            "currency": self.currency,
            "order_type": self.order_type.value,
            "limit_price": self.limit_price,
            "status": self.status.value,
            "broker_order_id": self.broker_order_id,
            "filled_qty": self.filled_qty,
            "avg_fill_price": self.avg_fill_price,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "error_msg": self.error_msg,
        }


class OrderManager:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self._orders: dict[str, Order] = {}

    def _init_db(self):
        """Initialise SQLite schema."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS orders (
                    cl_ord_id       TEXT PRIMARY KEY,
                    symbol          TEXT NOT NULL,
                    side            TEXT NOT NULL,
                    quantity        REAL NOT NULL,
                    country         TEXT NOT NULL,
                    currency        TEXT NOT NULL,
                    order_type      TEXT NOT NULL,
                    limit_price     REAL,
                    status          TEXT NOT NULL,
                    broker_order_id TEXT,
                    filled_qty      REAL DEFAULT 0,
                    avg_fill_price  REAL,
                    created_at      TEXT NOT NULL,
                    updated_at      TEXT NOT NULL,
                    error_msg       TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS fix_messages (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    cl_ord_id   TEXT NOT NULL,
                    direction   TEXT NOT NULL,
                    msg_type    TEXT,
                    raw_message TEXT NOT NULL,
                    timestamp   TEXT NOT NULL
                )
            """)
            conn.commit()

    def create_order(self, order: Order) -> Order:
        """Persist a new order to the database."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT INTO orders VALUES (
                    :cl_ord_id, :symbol, :side, :quantity, :country, :currency,
                    :order_type, :limit_price, :status, :broker_order_id,
                    :filled_qty, :avg_fill_price, :created_at, :updated_at, :error_msg
                )
            """, order.to_dict())
            conn.commit()
        self._orders[order.cl_ord_id] = order
        logger.info(f"Order created: {order.cl_ord_id} {order.side} {order.quantity} {order.symbol}")
        return order

    def update_status(self, cl_ord_id: str, status: OrderStatus,
                      broker_order_id: Optional[str] = None,
                      filled_qty: float = 0.0,
                      avg_fill_price: Optional[float] = None,
                      error_msg: Optional[str] = None):
        """Update order status after FIX execution report."""
        now = datetime.utcnow().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE orders SET
                    status = ?, broker_order_id = ?, filled_qty = ?,
                    avg_fill_price = ?, updated_at = ?, error_msg = ?
                WHERE cl_ord_id = ?
            """, (status.value, broker_order_id, filled_qty,
                  avg_fill_price, now, error_msg, cl_ord_id))
            conn.commit()

        if cl_ord_id in self._orders:
            o = self._orders[cl_ord_id]
            o.status = status
            if broker_order_id:
                o.broker_order_id = broker_order_id
            o.filled_qty = filled_qty
            o.avg_fill_price = avg_fill_price
            o.updated_at = datetime.utcnow()
            o.error_msg = error_msg

        logger.info(f"Order {cl_ord_id} -> {status.value} (filled: {filled_qty})")

    def log_fix_message(self, cl_ord_id: str, direction: str,
                        msg_type: str, raw_message: str):
        """Persist raw FIX message to the audit journal."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT INTO fix_messages (cl_ord_id, direction, msg_type, raw_message, timestamp)
                VALUES (?, ?, ?, ?, ?)
            """, (cl_ord_id, direction, msg_type, raw_message,
                  datetime.utcnow().isoformat()))
            conn.commit()

    def get_all_orders(self) -> List[dict]:
        """Retrieve all orders for display in the UI."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM orders ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_order(self, cl_ord_id: str) -> Optional[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM orders WHERE cl_ord_id = ?", (cl_ord_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_fix_messages(self, cl_ord_id: str) -> List[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM fix_messages WHERE cl_ord_id = ? ORDER BY timestamp",
                (cl_ord_id,)
            ).fetchall()
        return [dict(r) for r in rows]

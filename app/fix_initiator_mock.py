"""
fix_initiator_mock.py
Drop-in mock for OrderRoutingInitiator used in local dev mode (NO_FIX=1).
Simulates the FIX session lifecycle without requiring quickfix to be installed.
Automatically progresses orders through realistic state transitions with a delay.
"""

import logging
import random
import threading
import time
import uuid
from typing import Optional

from app.order_manager import Order, OrderManager, OrderSide, OrderStatus, OrderType

logger = logging.getLogger(__name__)


class MockOrderRoutingInitiator:
    """
    Simulates a connected FIX initiator for local development.
    Sends no real network traffic. Progresses order state automatically
    to allow full UI/scheduler testing without a broker.
    """

    def __init__(self, order_manager: OrderManager):
        self.order_manager = order_manager
        self._connected = True
        logger.info("[MOCK] FIX initiator initialised — no real broker connection")

    @property
    def is_connected(self) -> bool:
        return self._connected

    def send_new_order(self, order: Order) -> bool:
        logger.info(
            f"[MOCK] NewOrderSingle: {order.cl_ord_id} "
            f"{order.side} {order.quantity} {order.symbol} "
            f"@ {order.order_type}"
        )
        self.order_manager.update_status(order.cl_ord_id, OrderStatus.PENDING_NEW)
        self.order_manager.log_fix_message(
            cl_ord_id=order.cl_ord_id,
            direction="OUTBOUND",
            msg_type="NewOrderSingle [MOCK]",
            raw_message=(
                f"8=FIX.4.4|35=D|11={order.cl_ord_id}|55={order.symbol}"
                f"|54={'1' if order.side == OrderSide.BUY else '2'}"
                f"|38={order.quantity}|40=1|59=2|15={order.currency}|"
            ),
        )

        # Simulate async broker response on a background thread
        thread = threading.Thread(
            target=self._simulate_execution,
            args=(order,),
            daemon=True,
        )
        thread.start()
        return True

    def _simulate_execution(self, order: Order):
        """Simulate the broker ExecReport sequence with realistic delays."""
        time.sleep(1.5)

        # Ack (ExecType=New)
        self.order_manager.update_status(
            order.cl_ord_id,
            OrderStatus.NEW,
            broker_order_id=f"MOCK-{uuid.uuid4().hex[:6].upper()}",
        )
        self.order_manager.log_fix_message(
            cl_ord_id=order.cl_ord_id,
            direction="INBOUND",
            msg_type="ExecutionReport [MOCK] ExecType=New",
            raw_message=f"8=FIX.4.4|35=8|150=0|39=0|11={order.cl_ord_id}|",
        )
        logger.info(f"[MOCK] ExecReport New: {order.cl_ord_id}")

        time.sleep(2.0)

        # 90% fill, 10% reject
        if random.random() < 0.9:
            fill_price = round(random.uniform(95.0, 105.0), 4)
            self.order_manager.update_status(
                order.cl_ord_id,
                OrderStatus.FILLED,
                filled_qty=order.quantity,
                avg_fill_price=fill_price,
            )
            self.order_manager.log_fix_message(
                cl_ord_id=order.cl_ord_id,
                direction="INBOUND",
                msg_type="ExecutionReport [MOCK] ExecType=Fill",
                raw_message=(
                    f"8=FIX.4.4|35=8|150=2|39=2|11={order.cl_ord_id}"
                    f"|14={order.quantity}|6={fill_price}|"
                ),
            )
            logger.info(
                f"[MOCK] ExecReport Fill: {order.cl_ord_id} "
                f"qty={order.quantity} px={fill_price}"
            )
        else:
            self.order_manager.update_status(
                order.cl_ord_id,
                OrderStatus.REJECTED,
                error_msg="[MOCK] Simulated broker reject",
            )
            self.order_manager.log_fix_message(
                cl_ord_id=order.cl_ord_id,
                direction="INBOUND",
                msg_type="ExecutionReport [MOCK] ExecType=Rejected",
                raw_message=f"8=FIX.4.4|35=8|150=8|39=8|11={order.cl_ord_id}|58=Simulated reject|",
            )
            logger.info(f"[MOCK] ExecReport Rejected: {order.cl_ord_id}")

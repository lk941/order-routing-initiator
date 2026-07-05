"""
fix_initiator.py
QuickFIX Application subclass — manages session lifecycle and
constructs/receives FIX 4.4 messages.

Supported message types:
  Outbound: NewOrderSingle (D)
  Inbound:  ExecutionReport (8), OrderCancelReject (9), BusinessMessageReject (j)
"""

import logging
import threading
from datetime import datetime
from typing import Optional

import quickfix as fix

from app.order_manager import Order, OrderManager, OrderSide, OrderStatus, OrderType

logger = logging.getLogger(__name__)

# FIX 4.4 OrdType values
ORD_TYPE_MARKET = fix.OrdType_MARKET          # '1'
ORD_TYPE_LIMIT  = fix.OrdType_LIMIT           # '2'

# TimeInForce values
TIF_DAY = fix.TimeInForce_DAY                 # '0'
TIF_OPG = '2'                                 # At the Opening (MOO / LOO)

# ExecType values (FIX 4.4 tag 150)
EXEC_TYPE_NEW          = '0'
EXEC_TYPE_PARTIAL_FILL = '1'
EXEC_TYPE_FILL         = '2'
EXEC_TYPE_CANCELLED    = '4'
EXEC_TYPE_REPLACED     = '5'
EXEC_TYPE_REJECTED     = '8'
EXEC_TYPE_EXPIRED      = 'C'


class OrderRoutingInitiator(fix.Application):
    """
    QuickFIX Application implementing the Initiator (buy-side) role.
    Thread-safe: session callbacks run on the QuickFIX engine thread;
    sendOrder() can be called from any thread.
    """

    def __init__(self, order_manager: OrderManager):
        super().__init__()
        self.order_manager = order_manager
        self._session_id: Optional[fix.SessionID] = None
        self._session_lock = threading.Lock()
        self._connected = threading.Event()

    # ------------------------------------------------------------------ #
    # QuickFIX Application interface                                       #
    # ------------------------------------------------------------------ #

    def onCreate(self, session_id: fix.SessionID):
        logger.info(f"FIX session created: {session_id}")
        with self._session_lock:
            self._session_id = session_id

    def onLogon(self, session_id: fix.SessionID):
        logger.info(f"FIX Logon: {session_id}")
        self._connected.set()

    def onLogout(self, session_id: fix.SessionID):
        logger.info(f"FIX Logout: {session_id}")
        self._connected.clear()

    def toAdmin(self, message: fix.Message, session_id: fix.SessionID):
        """Called for outbound admin messages (Logon, Heartbeat, etc.)."""
        msg_type = message.getHeader().getField(fix.MsgType().getField())
        logger.debug(f"→ Admin [{msg_type}]: {message}")

    def fromAdmin(self, message: fix.Message, session_id: fix.SessionID):
        """Called for inbound admin messages."""
        msg_type = message.getHeader().getField(fix.MsgType().getField())
        logger.debug(f"← Admin [{msg_type}]: {message}")

    def toApp(self, message: fix.Message, session_id: fix.SessionID):
        """Called just before an application message is sent."""
        logger.debug(f"→ App: {message}")

    def fromApp(self, message: fix.Message, session_id: fix.SessionID):
        """Route inbound application messages to handlers."""
        try:
            msg_type_field = fix.MsgType()
            message.getHeader().getField(msg_type_field)
            msg_type = msg_type_field.getValue()

            if msg_type == fix.MsgType_ExecutionReport:
                self._handle_execution_report(message)
            elif msg_type == fix.MsgType_OrderCancelReject:
                self._handle_cancel_reject(message)
            else:
                logger.debug(f"← Unhandled msg type [{msg_type}]: {message}")
        except Exception as e:
            logger.error(f"Error processing inbound message: {e}", exc_info=True)

    # ------------------------------------------------------------------ #
    # Inbound message handlers                                            #
    # ------------------------------------------------------------------ #

    def _handle_execution_report(self, message: fix.Message):
        """Process ExecutionReport (35=8)."""
        try:
            cl_ord_id_field  = fix.ClOrdID()
            exec_type_field  = fix.ExecType()
            order_id_field   = fix.OrderID()
            cum_qty_field    = fix.CumQty()
            avg_px_field     = fix.AvgPx()
            text_field       = fix.Text()

            message.getField(cl_ord_id_field)
            message.getField(exec_type_field)

            cl_ord_id = cl_ord_id_field.getValue()
            exec_type = exec_type_field.getValue()

            broker_order_id = None
            if message.isSetField(order_id_field.getField()):
                message.getField(order_id_field)
                broker_order_id = order_id_field.getValue()

            cum_qty = 0.0
            if message.isSetField(cum_qty_field.getField()):
                message.getField(cum_qty_field)
                cum_qty = float(cum_qty_field.getValue())

            avg_px = None
            if message.isSetField(avg_px_field.getField()):
                message.getField(avg_px_field)
                avg_px = float(avg_px_field.getValue())

            error_text = None
            if message.isSetField(text_field.getField()):
                message.getField(text_field)
                error_text = text_field.getValue()

            status_map = {
                EXEC_TYPE_NEW:          OrderStatus.NEW,
                EXEC_TYPE_PARTIAL_FILL: OrderStatus.PARTIAL_FILL,
                EXEC_TYPE_FILL:         OrderStatus.FILLED,
                EXEC_TYPE_CANCELLED:    OrderStatus.CANCELLED,
                EXEC_TYPE_REJECTED:     OrderStatus.REJECTED,
                EXEC_TYPE_EXPIRED:      OrderStatus.EXPIRED,
            }
            new_status = status_map.get(exec_type, OrderStatus.NEW)

            self.order_manager.update_status(
                cl_ord_id=cl_ord_id,
                status=new_status,
                broker_order_id=broker_order_id,
                filled_qty=cum_qty,
                avg_fill_price=avg_px,
                error_msg=error_text if new_status == OrderStatus.REJECTED else None,
            )
            self.order_manager.log_fix_message(
                cl_ord_id=cl_ord_id,
                direction="INBOUND",
                msg_type="ExecutionReport",
                raw_message=str(message),
            )
            logger.info(f"ExecReport: {cl_ord_id} ExecType={exec_type} CumQty={cum_qty} AvgPx={avg_px}")

        except Exception as e:
            logger.error(f"Error handling ExecutionReport: {e}", exc_info=True)

    def _handle_cancel_reject(self, message: fix.Message):
        cl_ord_id_field = fix.ClOrdID()
        text_field      = fix.Text()
        message.getField(cl_ord_id_field)
        error_text = ""
        if message.isSetField(text_field.getField()):
            message.getField(text_field)
            error_text = text_field.getValue()
        cl_ord_id = cl_ord_id_field.getValue()
        self.order_manager.update_status(cl_ord_id, OrderStatus.REJECTED, error_msg=error_text)
        logger.warning(f"CancelReject for {cl_ord_id}: {error_text}")

    # ------------------------------------------------------------------ #
    # Outbound order construction                                         #
    # ------------------------------------------------------------------ #

    def send_new_order(self, order: Order) -> bool:
        """
        Construct and send a NewOrderSingle (35=D).
        Returns True if the message was queued successfully.
        """
        if not self._connected.is_set():
            logger.error("Cannot send order: FIX session not connected")
            self.order_manager.update_status(
                order.cl_ord_id, OrderStatus.ERROR,
                error_msg="FIX session not connected"
            )
            return False

        try:
            message = fix.Message()
            header  = message.getHeader()

            # Header
            header.setField(fix.BeginString(fix.BeginString_FIX44))
            header.setField(fix.MsgType(fix.MsgType_NewOrderSingle))

            # Required fields
            message.setField(fix.ClOrdID(order.cl_ord_id))
            message.setField(fix.Symbol(order.symbol))
            message.setField(fix.Side(
                fix.Side_BUY if order.side == OrderSide.BUY else fix.Side_SELL
            ))
            message.setField(fix.OrderQty(order.quantity))
            message.setField(fix.Currency(order.currency))
            message.setField(fix.TransactTime())

            # Order type and price
            if order.order_type in (OrderType.MARKET, OrderType.MARKET_ON_OPEN):
                message.setField(fix.OrdType(ORD_TYPE_MARKET))
            else:
                message.setField(fix.OrdType(ORD_TYPE_LIMIT))
                if order.limit_price:
                    message.setField(fix.Price(order.limit_price))

            # TimeInForce: OPG (At the Opening) for market-open orders
            if order.order_type in (OrderType.MARKET_ON_OPEN, OrderType.LIMIT_ON_OPEN):
                message.setField(fix.TimeInForce(TIF_OPG))
            else:
                message.setField(fix.TimeInForce(TIF_DAY))

            with self._session_lock:
                session_id = self._session_id

            fix.Session.sendToTarget(message, session_id)

            self.order_manager.update_status(order.cl_ord_id, OrderStatus.PENDING_NEW)
            self.order_manager.log_fix_message(
                cl_ord_id=order.cl_ord_id,
                direction="OUTBOUND",
                msg_type="NewOrderSingle",
                raw_message=str(message),
            )
            logger.info(f"NewOrderSingle sent: {order.cl_ord_id} {order.side} "
                        f"{order.quantity} {order.symbol} @ {order.order_type}")
            return True

        except Exception as e:
            logger.error(f"Error sending NewOrderSingle: {e}", exc_info=True)
            self.order_manager.update_status(
                order.cl_ord_id, OrderStatus.ERROR, error_msg=str(e)
            )
            return False

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

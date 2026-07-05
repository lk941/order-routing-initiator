"""
ui.py
Streamlit interface for the Order Routing Initiator.
Allows users to specify country, currency, stock code, quantity,
and order type, then schedules submission at market open.
"""

import json
import logging
import threading
from pathlib import Path

import streamlit as st

from app.order_manager import Order, OrderManager, OrderSide, OrderStatus, OrderType
from app.price_oracle import get_optimal_limit_price, get_ticker_info
from app.scheduler import MarketOpenScheduler, load_exchanges

logger = logging.getLogger(__name__)

EXCHANGES = load_exchanges()
COUNTRY_OPTIONS = {
    code: f"{info['exchange']} ({code})"
    for code, info in EXCHANGES.items()
}

STATUS_COLOURS = {
    OrderStatus.PENDING_SUBMIT.value: "🟡",
    OrderStatus.PENDING_NEW.value:    "🟡",
    OrderStatus.NEW.value:            "🔵",
    OrderStatus.PARTIAL_FILL.value:   "🟠",
    OrderStatus.FILLED.value:         "🟢",
    OrderStatus.REJECTED.value:       "🔴",
    OrderStatus.CANCELLED.value:      "⚫",
    OrderStatus.EXPIRED.value:        "⚫",
    OrderStatus.ERROR.value:          "🔴",
}


def get_app_components():
    """Retrieve shared singleton components from session state."""
    if "order_manager" not in st.session_state:
        st.session_state.order_manager = OrderManager()
    if "fix_app" not in st.session_state:
        st.session_state.fix_app = None   # set by main.py after FIX engine starts
    if "scheduler" not in st.session_state:
        st.session_state.scheduler = None
    return (
        st.session_state.order_manager,
        st.session_state.fix_app,
        st.session_state.scheduler,
    )


def render_order_form(order_manager: OrderManager, scheduler: MarketOpenScheduler):
    st.subheader("New order")

    col1, col2 = st.columns(2)

    with col1:
        country = st.selectbox(
            "Target market",
            options=list(COUNTRY_OPTIONS.keys()),
            format_func=lambda c: COUNTRY_OPTIONS[c],
        )
        exchange_info = EXCHANGES[country]
        st.caption(
            f"Opens at **{exchange_info['open_time_utc']} UTC** · "
            f"Default currency: {exchange_info['currency']}"
        )

    with col2:
        symbol = st.text_input(
            "Stock code (ticker)",
            placeholder="e.g. AAPL, 9984.T, 0700.HK",
        ).upper().strip()

    col3, col4 = st.columns(2)

    with col3:
        side = st.radio("Side", ["BUY", "SELL"], horizontal=True)
        quantity = st.number_input("Quantity (shares)", min_value=1, value=100, step=1)

    with col4:
        order_type = st.selectbox(
            "Order type",
            options=[
                OrderType.MARKET_ON_OPEN.value,
                OrderType.LIMIT_ON_OPEN.value,
                OrderType.MARKET.value,
                OrderType.LIMIT.value,
            ],
        )
        currency = st.text_input(
            "Currency",
            value=exchange_info["currency"],
        ).upper().strip()

    # Limit price section
    limit_price = None
    if "LIMIT" in order_type:
        col5, col6 = st.columns([3, 1])
        with col5:
            limit_price = st.number_input(
                "Limit price", min_value=0.0001, value=0.0, format="%.4f"
            )
        with col6:
            if symbol and st.button("Fetch optimal", use_container_width=True):
                with st.spinner("Fetching price..."):
                    optimal = get_optimal_limit_price(symbol, side)
                if optimal:
                    st.success(f"Suggested: {optimal:.4f} {currency}")
                else:
                    st.warning("Could not fetch price — check ticker symbol.")

    # Ticker preview
    if symbol:
        with st.expander("Ticker preview", expanded=False):
            with st.spinner(f"Loading {symbol}..."):
                info = get_ticker_info(symbol)
            if "error" not in info:
                c1, c2, c3 = st.columns(3)
                c1.metric("Name", info.get("name", "—"))
                c2.metric("Last price", f"{info.get('current_price', '—')} {info.get('currency','')}")
                c3.metric("Prior close", f"{info.get('prior_close', '—')}")
            else:
                st.warning(f"Could not load ticker info: {info['error']}")

    st.divider()

    submit_disabled = not symbol or scheduler is None
    if st.button(
        "Schedule order at market open",
        type="primary",
        disabled=submit_disabled,
        use_container_width=True,
    ):
        if scheduler is None:
            st.error("Scheduler not initialised — check FIX session status.")
        else:
            order = Order(
                symbol=symbol,
                side=OrderSide(side),
                quantity=float(quantity),
                country=country,
                currency=currency,
                order_type=OrderType(order_type),
                limit_price=limit_price if limit_price and limit_price > 0 else None,
            )
            order_manager.create_order(order)
            job_id = scheduler.schedule_order(order)
            if job_id:
                exchange_open = EXCHANGES[country]["open_time_utc"]
                st.success(
                    f"Order **{order.cl_ord_id}** scheduled for {EXCHANGES[country]['exchange']} "
                    f"open ({exchange_open} UTC). Job: `{job_id}`"
                )
            else:
                st.error("Failed to schedule order — check logs.")


def render_order_blotter(order_manager: OrderManager, scheduler: MarketOpenScheduler):
    st.subheader("Order blotter")

    orders = order_manager.get_all_orders()
    if not orders:
        st.info("No orders yet. Submit your first order above.")
        return

    if st.button("Refresh", key="refresh_blotter"):
        st.rerun()

    for o in orders:
        status_icon = STATUS_COLOURS.get(o["status"], "⚪")
        with st.expander(
            f"{status_icon} {o['cl_ord_id']} — {o['side']} {o['quantity']} "
            f"{o['symbol']} ({o['order_type']}) — {o['status']}",
            expanded=False,
        ):
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Symbol", o["symbol"])
            c2.metric("Side", o["side"])
            c3.metric("Qty", o["quantity"])
            c4.metric("Status", o["status"])

            c5, c6, c7, c8 = st.columns(4)
            c5.metric("Filled qty", o.get("filled_qty", 0))
            c6.metric("Avg fill px", o.get("avg_fill_price") or "—")
            c7.metric("Currency", o["currency"])
            c8.metric("Country", o["country"])

            if o.get("broker_order_id"):
                st.caption(f"Broker order ID: `{o['broker_order_id']}`")
            if o.get("error_msg"):
                st.error(f"Error: {o['error_msg']}")
            st.caption(f"Created: {o['created_at']}  ·  Updated: {o['updated_at']}")

            # Cancel button for pending orders
            if o["status"] in (
                OrderStatus.PENDING_SUBMIT.value, OrderStatus.PENDING_NEW.value
            ):
                if st.button(f"Cancel {o['cl_ord_id']}", key=f"cancel_{o['cl_ord_id']}"):
                    if scheduler:
                        scheduler.cancel_scheduled_order(o["cl_ord_id"])
                    else:
                        order_manager.update_status(o["cl_ord_id"], OrderStatus.CANCELLED)
                    st.rerun()


def render_session_status(fix_app):
    st.subheader("FIX session")
    if fix_app is None:
        st.warning("FIX engine not started.")
    elif st.session_state.get("no_fix"):
        st.info("🧪 Local dev mode — mock FIX active\nOrders simulate fill in ~4s")
    elif fix_app.is_connected:
        st.success("Connected to broker")
    else:
        st.error("Disconnected — attempting reconnect...")


def render_scheduled_jobs(scheduler: MarketOpenScheduler):
    if scheduler is None:
        return
    jobs = scheduler.get_scheduled_jobs()
    if jobs:
        st.subheader("Pending scheduled jobs")
        for j in jobs:
            st.caption(f"🕐 `{j['job_id']}` — fires at **{j['next_run']}**")


def run_ui():
    st.set_page_config(
        page_title="Order Routing Initiator",
        page_icon="📈",
        layout="wide",
    )

    st.title("Order Routing Initiator")
    st.caption("FIX 4.4 · Market-on-open scheduling · Railway hosted")

    order_manager, fix_app, scheduler = get_app_components()

    # Sidebar: session status + scheduled jobs
    with st.sidebar:
        render_session_status(fix_app)
        st.divider()
        render_scheduled_jobs(scheduler)

    # Main content
    tab1, tab2 = st.tabs(["New order", "Order blotter"])

    with tab1:
        render_order_form(order_manager, scheduler)

    with tab2:
        render_order_blotter(order_manager, scheduler)


if __name__ == "__main__":
    run_ui()

"""
scheduler.py
APScheduler-based market open trigger.
Schedules order submission based on exchange open times per country.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, TYPE_CHECKING, Union

import pytz
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

if TYPE_CHECKING:
    # Only imported for type hints — never evaluated at runtime, so this
    # never pulls in quickfix when running in NO_FIX=1 mock mode.
    from app.fix_initiator import OrderRoutingInitiator
    from app.fix_initiator_mock import MockOrderRoutingInitiator

from app.order_manager import Order, OrderManager, OrderSide, OrderStatus, OrderType
from app.price_oracle import get_optimal_limit_price

logger = logging.getLogger(__name__)

EXCHANGES_PATH = Path("./config/exchanges.json")

# How many minutes before open to fetch the optimal price
PRE_OPEN_FETCH_MINUTES = 5


def load_exchanges() -> dict:
    with open(EXCHANGES_PATH) as f:
        return json.load(f)


class MarketOpenScheduler:
    """
    Manages scheduled order submissions timed to exchange open.
    Each pending order is registered as a one-shot APScheduler job.
    """

    def __init__(self, fix_app: Union["OrderRoutingInitiator", "MockOrderRoutingInitiator"], order_manager: OrderManager):
        self.fix_app = fix_app
        self.order_manager = order_manager
        self.exchanges = load_exchanges()
        self._scheduler = BackgroundScheduler(timezone="UTC")
        self._scheduler.start()
        self._pending_jobs: dict[str, str] = {}  # cl_ord_id -> job_id
        self._lock = threading.Lock()

    def schedule_order(self, order: Order) -> Optional[str]:
        """
        Schedule an order to be submitted at the next market open
        for the given country. Returns the job ID or None on failure.
        """
        exchange_info = self.exchanges.get(order.country)
        if not exchange_info:
            logger.error(f"Unknown country code: {order.country}")
            return None

        open_time_utc = exchange_info["open_time_utc"]  # e.g. "14:30"
        hour, minute = map(int, open_time_utc.split(":"))

        # Determine the next open datetime
        now_utc = datetime.utcnow().replace(tzinfo=pytz.UTC)
        next_open = self._next_market_open(hour, minute, now_utc)

        logger.info(
            f"Scheduling {order.cl_ord_id} for {exchange_info['exchange']} "
            f"open at {next_open.isoformat()}"
        )

        job = self._scheduler.add_job(
            func=self._submit_order_at_open,
            trigger="date",
            run_date=next_open,
            args=[order],
            id=f"order_{order.cl_ord_id}",
            name=f"MOO {order.symbol} {order.side}",
            misfire_grace_time=120,
            replace_existing=True,
        )

        with self._lock:
            self._pending_jobs[order.cl_ord_id] = job.id

        logger.info(f"Job registered: {job.id} fires at {next_open}")
        return job.id

    def cancel_scheduled_order(self, cl_ord_id: str) -> bool:
        """Remove a pending job without sending the order."""
        with self._lock:
            job_id = self._pending_jobs.pop(cl_ord_id, None)
        if job_id:
            try:
                self._scheduler.remove_job(job_id)
                self.order_manager.update_status(cl_ord_id, OrderStatus.CANCELLED)
                logger.info(f"Cancelled scheduled job {job_id} for {cl_ord_id}")
                return True
            except Exception as e:
                logger.error(f"Error cancelling job {job_id}: {e}")
        return False

    def get_scheduled_jobs(self) -> list:
        """Return summary of all pending scheduled jobs."""
        jobs = []
        for job in self._scheduler.get_jobs():
            jobs.append({
                "job_id": job.id,
                "name": job.name,
                "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
            })
        return jobs

    def shutdown(self):
        self._scheduler.shutdown(wait=False)

    # ------------------------------------------------------------------ #
    # Internal                                                            #
    # ------------------------------------------------------------------ #

    def _next_market_open(self, hour: int, minute: int, now: datetime) -> datetime:
        """
        Return the next UTC datetime when the exchange opens.
        If today's open is in the past, schedule for tomorrow.
        Adds a small buffer (2 seconds) to avoid submitting exactly at open.
        """
        today_open = now.replace(hour=hour, minute=minute, second=2, microsecond=0)
        if today_open <= now:
            today_open += timedelta(days=1)
        return today_open

    def _submit_order_at_open(self, order: Order):
        """
        Callback executed at market open time.
        Optionally refreshes the limit price, then sends the FIX order.
        """
        logger.info(f"Market open trigger firing for {order.cl_ord_id}")

        # Refresh limit price if order is a limit-on-open type
        if order.order_type == OrderType.LIMIT_ON_OPEN:
            fresh_price = get_optimal_limit_price(order.symbol, order.side.value)
            if fresh_price:
                order.limit_price = fresh_price
                logger.info(f"Refreshed limit price for {order.cl_ord_id}: {fresh_price}")

        success = self.fix_app.send_new_order(order)
        if not success:
            logger.error(f"Failed to send order {order.cl_ord_id} at market open")

        with self._lock:
            self._pending_jobs.pop(order.cl_ord_id, None)

"""
main.py
Application entrypoint.

Modes:
  Production (Railway):  NO_FIX unset  — real QuickFIX engine + broker connection
  Local dev (Windows):   NO_FIX=1      — mock FIX initiator, no C++ dependency

Run locally:
  NO_FIX=1 streamlit run main.py          (Linux/Mac)
  set NO_FIX=1 && streamlit run main.py   (Windows CMD)
  $env:NO_FIX=1; streamlit run main.py    (Windows PowerShell)
"""

import logging
import os
import sys
import threading
import time
from pathlib import Path

from dotenv import load_dotenv
import streamlit as st

load_dotenv()  # must run before NO_FIX is read below, so .env is picked up

from app.order_manager import OrderManager
from app.scheduler import MarketOpenScheduler
from app.ui import run_ui

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("./logs/app.log"),
    ],
)
logger = logging.getLogger(__name__)

NO_FIX = os.environ.get("NO_FIX", "0") == "1"
FIX_CONFIG_PATH = os.environ.get("FIX_CONFIG_PATH", "./config/settings.cfg")


def _start_real_fix_engine(fix_app):
    """Start QuickFIX socket initiator (production only)."""
    import quickfix as fix
    settings  = fix.SessionSettings(FIX_CONFIG_PATH)
    store     = fix.FileStoreFactory(settings)
    log       = fix.FileLogFactory(settings)
    initiator = fix.SocketInitiator(fix_app, store, log, settings)
    initiator.start()
    logger.info("QuickFIX initiator started")
    while True:
        time.sleep(1)


def initialise_components():
    """
    Create singletons once and store in st.session_state.
    Streamlit reruns this file on every interaction — the guard
    ensures the FIX engine and scheduler threads start only once.
    """
    if "initialised" in st.session_state:
        return

    logger.info("Initialising application components...")

    order_manager = OrderManager()

    if NO_FIX:
        from app.fix_initiator_mock import MockOrderRoutingInitiator
        fix_app = MockOrderRoutingInitiator(order_manager)
        logger.info("Running in LOCAL DEV mode — mock FIX initiator active")
    else:
        from app.fix_initiator import OrderRoutingInitiator
        fix_app = OrderRoutingInitiator(order_manager)
        engine_thread = threading.Thread(
            target=_start_real_fix_engine,
            args=(fix_app,),
            daemon=True,
            name="fix-engine",
        )
        engine_thread.start()
        logger.info("FIX engine thread started")
        time.sleep(2)  # Allow session establishment

    scheduler = MarketOpenScheduler(fix_app, order_manager)

    st.session_state.order_manager = order_manager
    st.session_state.fix_app       = fix_app
    st.session_state.scheduler     = scheduler
    st.session_state.initialised   = True
    st.session_state.no_fix        = NO_FIX

    logger.info("Components initialised")


if __name__ == "__main__":
    for d in ["./store", "./logs", "./config"]:
        Path(d).mkdir(parents=True, exist_ok=True)

    initialise_components()
    run_ui()

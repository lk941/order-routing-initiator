# Order Routing Initiator

FIX 4.4 market-on-open order routing system with a Streamlit UI, deployed on Railway.

## Features

- Target any supported exchange by country code
- Automatically schedules order submission at market open (UTC-aware)
- Optimal limit price via VWAP calculation (yfinance)
- Full FIX 4.4 session management via QuickFIX/n
- SQLite audit log of all orders and raw FIX messages
- Streamlit blotter showing real-time order status

## Supported exchanges

| Country | Exchange | Open (UTC) |
|---------|----------|-----------|
| US | NYSE / NASDAQ | 14:30 |
| GB | London Stock Exchange | 08:00 |
| JP | Tokyo Stock Exchange | 00:00 |
| HK | Hong Kong Stock Exchange | 01:30 |
| SG | Singapore Exchange | 01:00 |
| DE | Frankfurt / XETRA | 07:00 |
| AU | ASX | 23:00 |
| CN | Shanghai Stock Exchange | 01:30 |

## Local development

```bash
pip install -r requirements.txt
streamlit run main.py
```

The FIX engine requires a running acceptor (broker gateway).
For local testing, start a QuickFIX acceptor or use IBKR TWS paper trading.

### IBKR TWS configuration

1. Open TWS → Configure → API → Settings
2. Enable "ActiveX and Socket Clients"
3. Set socket port to 4002 (paper) or 7497 (live)
4. Update `config/settings.cfg` with your SenderCompID

## Railway deployment

1. Push to a GitHub repository
2. Create a new Railway project from the repo
3. Railway detects the Dockerfile and deploys automatically
4. Set environment variables if needed:

```
FIX_CONFIG_PATH=./config/settings.cfg
```

The service exposes port 8501 (Streamlit). Railway provides a public URL.

## FIX session configuration

Edit `config/settings.cfg`:

```ini
[SESSION]
SenderCompID=YOUR_COMP_ID      # Your firm identifier
TargetCompID=BROKER            # Broker's CompID
SocketConnectHost=<broker_ip>  # Broker FIX gateway host
SocketConnectPort=4002         # Broker FIX gateway port
```

## Order types

| Type | FIX OrdType | TimeInForce | Description |
|------|-------------|-------------|-------------|
| MARKET_ON_OPEN | 1 (Market) | 2 (OPG) | Executes at auction open price |
| LIMIT_ON_OPEN | 2 (Limit) | 2 (OPG) | Limit order at opening auction |
| MARKET | 1 (Market) | 0 (Day) | Standard day market order |
| LIMIT | 2 (Limit) | 0 (Day) | Standard day limit order |

## Project structure

```
order-routing-initiator/
├── app/
│   ├── fix_initiator.py    # QuickFIX Application subclass
│   ├── order_manager.py    # Order state machine + SQLite persistence
│   ├── price_oracle.py     # yfinance VWAP / prior close fetch
│   ├── scheduler.py        # APScheduler market-open trigger
│   └── ui.py               # Streamlit interface
├── config/
│   ├── exchanges.json      # Country → exchange → UTC open map
│   └── settings.cfg        # QuickFIX session configuration
├── main.py                 # Application entrypoint
├── Dockerfile
├── railway.json
└── requirements.txt
```

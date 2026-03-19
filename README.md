# TCDD Ticket Tracker

Monitors the TCDD (Turkish State Railways) API for seat availability on a selected trip. Useful for catching cancelled tickets that become available again.

## Setup

```bash
pip install -r requirements.txt
```

## Getting your Bearer token

1. Go to [ebilet.tcddtasimacilik.gov.tr](https://ebilet.tcddtasimacilik.gov.tr)
2. Open browser DevTools (F12) → **Network** tab
3. Search for any trip on the website
4. Find a request to `train-availability` in the network log
5. Copy the `Authorization` header value (the long string after `Bearer `)
6. Paste it into the `.env` file:

```
TCDD_TOKEN=eyJhbGciOi...
```

## Usage

```bash
python tcdd_tracker.py
```

The app will:

1. Load your **Bearer token** from `.env`
2. Let you **search** stations by keyword in stations.json (e.g. "ankara", "istanbul") and use their ids for departure and arrival station
3. Ask for one or more **travel dates** (comma-separated, e.g. `2026-04-15, 2026-04-16`)
4. For each date, show all trips and let you **select multiple trips** (comma-separated or `all`)
5. **Poll the API every 20–50 seconds** for all selected date/trip combinations
6. Sound an alarm when seats open up on **any** monitored trip

Press `Ctrl+C` to stop.

## How it works

When passengers cancel their tickets, seats briefly reappear in the TCDD system. This tool catches those openings by continuously checking the API and alerting you with an audible alarm so you can quickly book.

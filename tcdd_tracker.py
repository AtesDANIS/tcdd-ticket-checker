#!/usr/bin/env python3
"""
TCDD Ticket Tracker — monitors cancelled tickets on Turkish Railways.

Usage:
    python tcdd_tracker.py

Walks you through selecting stations, travel dates, and trips to monitor.
Supports multiple dates and multiple trips per date — all monitored in a
single polling loop.

Polls the new TCDD API and sounds an alarm the moment seats become
available (typically from other passengers' cancellations).

You need a Bearer token from ebilet.tcddtasimacilik.gov.tr — grab it from
your browser's DevTools (Network tab → any XHR request → Authorization header).
"""

import json
import os
import platform
import random
import subprocess
import sys
import time
from datetime import datetime, timezone

from curl_cffi import requests
from dotenv import load_dotenv

load_dotenv()

# ── Config ───────────────────────────────────────────────────────────────────

BASE_URL = "https://web-api-prod-ytp.tcddtasimacilik.gov.tr"
AVAILABILITY_ENDPOINT = "/tms/train/train-availability"
STATIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stations.json")

CHECK_INTERVAL_MIN = 20
CHECK_INTERVAL_MAX = 50

TURKEY_UTC_OFFSET = 3 * 3600  # UTC+3


# ── Station helpers ──────────────────────────────────────────────────────────

def load_stations() -> dict[str, int]:
    with open(STATIONS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


# ── API ──────────────────────────────────────────────────────────────────────

WEBSITE_URL = "https://ebilet.tcddtasimacilik.gov.tr"

_session: requests.Session | None = None


def get_session() -> requests.Session:
    """Return a shared session with Chrome TLS fingerprint and warm cookies."""
    global _session
    if _session is None:
        _session = requests.Session(impersonate="chrome")
        _session.get(WEBSITE_URL, timeout=15)
    return _session


def build_headers(token: str) -> dict:
    return {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "Origin": WEBSITE_URL,
        "Referer": f"{WEBSITE_URL}/",
        "unit-id": "3895",
    }


def fetch_availability(
    token: str,
    dep_name: str,
    dep_id: int,
    arr_name: str,
    arr_id: int,
    date_str: str,
) -> dict:
    """Fetch train availability for the given route and date.

    *date_str* should be ``YYYY-MM-DD`` (local Turkey date).
    The API expects ``DD-MM-YYYY HH:MM:SS`` in **UTC**.
    """
    dt_local = datetime.strptime(date_str, "%Y-%m-%d")
    dt_utc = datetime(
        dt_local.year, dt_local.month, dt_local.day,
        tzinfo=timezone.utc,
    )
    formatted = dt_utc.strftime("%d-%m-%Y %H:%M:%S")

    session = get_session()
    headers = build_headers(token)
    params = {"environment": "dev", "userId": "1"}
    body = {
        "searchRoutes": [
            {
                "departureStationId": dep_id,
                "departureStationName": dep_name,
                "arrivalStationId": arr_id,
                "arrivalStationName": arr_name,
                "departureDate": formatted,
            }
        ],
        "passengerTypeCounts": [{"id": 0, "count": 1}],
        "searchReservation": False,
    }

    resp = session.post(
        f"{BASE_URL}{AVAILABILITY_ENDPOINT}",
        headers=headers,
        params=params,
        json=body,
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


# ── Parsing ──────────────────────────────────────────────────────────────────

def parse_trains(data: dict) -> list[dict]:
    """Extract a flat list of trains with departure time, seats, etc."""
    results = []
    try:
        train_leg = data["trainLegs"][0]
    except (KeyError, IndexError):
        return results

    for avail in train_leg.get("trainAvailabilities", []):
        for train in avail.get("trains", []):
            segments = train.get("segments", [])
            if not segments:
                continue
            dep_seg = segments[0]
            arr_seg = segments[-1]

            dep_ts = dep_seg.get("departureTime", 0)
            arr_ts = arr_seg.get("arrivalTime", dep_seg.get("arrivalTime", 0))
            dep_dt = datetime.fromtimestamp(dep_ts / 1000, tz=timezone.utc)
            arr_dt = datetime.fromtimestamp(arr_ts / 1000, tz=timezone.utc)

            # Turkey is UTC+3
            dep_hour = (dep_dt.hour + 3) % 24
            dep_min = dep_dt.minute
            arr_hour = (arr_dt.hour + 3) % 24
            arr_min = arr_dt.minute

            seats_by_class = {}
            for fare in train.get("availableFareInfo", []):
                for cabin in fare.get("cabinClasses", []):
                    cls_name = cabin.get("cabinClass", {}).get("name", "?")
                    count = cabin.get("availabilityCount", 0)
                    seats_by_class[cls_name] = seats_by_class.get(cls_name, 0) + count

            results.append({
                "dep_ts": dep_ts,
                "arr_ts": arr_ts,
                "dep_time": f"{dep_hour:02d}:{dep_min:02d}",
                "arr_time": f"{arr_hour:02d}:{arr_min:02d}",
                "train_name": dep_seg.get("trainName", ""),
                "seats": seats_by_class,
            })

    results.sort(key=lambda t: t["dep_ts"])
    return results


# ── Alarm ────────────────────────────────────────────────────────────────────

def play_alarm():
    system = platform.system()
    try:
        if system == "Darwin":
            for _ in range(3):
                subprocess.Popen(
                    ["afplay", "/System/Library/Sounds/Glass.aiff"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                time.sleep(0.6)
        elif system == "Linux":
            subprocess.Popen(
                ["paplay", "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif system == "Windows":
            import winsound
            winsound.Beep(1000, 500)
    except Exception:
        pass
    for _ in range(5):
        print("\a", end="", flush=True)
        time.sleep(0.12)


# ── Interactive prompts ──────────────────────────────────────────────────────

def prompt_station(stations: dict[str, int], label: str) -> tuple[str, int]:
    id_to_name = {sid: name for name, sid in stations.items()}
    while True:
        raw = input(f"\n🔍  Enter {label} station ID: ").strip()
        if not raw:
            print("  Enter a station ID (e.g. 1184 for ANKARA YHT GARI).")
            continue
        try:
            sid = int(raw)
        except ValueError:
            print("  Invalid ID. Please enter a number.")
            continue
        if sid not in id_to_name:
            print(f"  No station found with ID {sid}. Try again.")
            continue
        name = id_to_name[sid]
        print(f"  ✓ {name} (ID: {sid})")
        return name, sid


def prompt_dates() -> list[str]:
    """Ask for one or more travel dates (comma-separated)."""
    while True:
        raw = input("\n📅  Travel date(s), comma-separated (YYYY-MM-DD): ").strip()
        if not raw:
            print("  Enter at least one date. Example: 2026-04-15, 2026-04-16")
            continue
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        dates = []
        bad = False
        for p in parts:
            try:
                datetime.strptime(p, "%Y-%m-%d")
                dates.append(p)
            except ValueError:
                print(f"  Bad format: '{p}'. Expected YYYY-MM-DD.")
                bad = True
                break
        if bad:
            continue
        dates = list(dict.fromkeys(dates))  # deduplicate, preserve order
        print(f"  ✓ {len(dates)} date(s): {', '.join(dates)}")
        return dates


def load_token() -> str:
    token = os.environ.get("TCDD_TOKEN", "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:]
    if not token:
        print("\n  ✗ TCDD_TOKEN not found in .env file.")
        print("    Create a .env file with:")
        print('    TCDD_TOKEN=eyJhbGciOi...\n')
        print("    To get the token:")
        print("    → Go to ebilet.tcddtasimacilik.gov.tr")
        print("    → Open DevTools (F12) → Network tab")
        print("    → Search any trip, find a request to train-availability")
        print("    → Copy the Authorization header value (without 'Bearer ')")
        sys.exit(1)
    return token


def select_trains(trains: list[dict]) -> list[dict]:
    """Display available trains and let the user pick one or more."""
    print(f"\n  {'#':>3}  {'Dep':>6}  {'Arr':>6}  {'Train':<20}  Seats")
    print("  " + "─" * 65)

    for i, t in enumerate(trains, 1):
        seat_parts = []
        for cls, cnt in sorted(t["seats"].items()):
            seat_parts.append(f"{cls}: {cnt}")
        seats_str = ", ".join(seat_parts) if seat_parts else "—"
        print(f"  {i:>3}  {t['dep_time']:>6}  {t['arr_time']:>6}  {t['train_name']:<20}  {seats_str}")

    while True:
        raw = input(
            f"\n  Select trip(s) to monitor [1-{len(trains)}], comma-separated or 'all': "
        ).strip().lower()

        if raw == "all":
            return list(trains)

        parts = [p.strip() for p in raw.split(",") if p.strip()]
        selected = []
        bad = False
        for p in parts:
            try:
                idx = int(p) - 1
                if 0 <= idx < len(trains):
                    selected.append(trains[idx])
                else:
                    raise ValueError
            except ValueError:
                print(f"  Invalid choice: '{p}'")
                bad = True
                break
        if bad or not selected:
            if not bad:
                print("  Select at least one trip.")
            continue

        seen = set()
        deduped = []
        for s in selected:
            if s["dep_ts"] not in seen:
                seen.add(s["dep_ts"])
                deduped.append(s)
        return deduped


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("  TCDD Ticket Tracker — find cancelled tickets")
    print("=" * 60)

    stations = load_stations()
    print(f"  {len(stations)} stations loaded.")

    token = load_token()
    print(f"  ✓ Token loaded from .env")

    dep_name, dep_id = prompt_station(stations, "departure")
    arr_name, arr_id = prompt_station(stations, "arrival")
    dates = prompt_dates()

    # targets: list of (date_str, train_dict) to monitor
    targets: list[tuple[str, dict]] = []

    for date_str in dates:
        print(f"\n  Searching trips for {date_str} …")
        try:
            data = fetch_availability(token, dep_name, dep_id, arr_name, arr_id, date_str)
        except Exception as exc:
            print(f"  API error for {date_str}: {exc}")
            continue

        trains = parse_trains(data)
        if not trains:
            print(f"  No trips found for {date_str}.")
            continue

        print(f"\n  ── {date_str} ──")
        selected = select_trains(trains)
        for s in selected:
            targets.append((date_str, s))

    if not targets:
        print("\n  Nothing to monitor.")
        sys.exit(0)

    # Build a lookup: date_str → set of dep_ts we care about
    watch: dict[str, set[int]] = {}
    for date_str, t in targets:
        watch.setdefault(date_str, set()).add(t["dep_ts"])

    print(f"\n  ── Monitoring {len(targets)} trip(s) ──")
    for date_str, t in targets:
        print(f"    • {date_str}  {t['train_name']}  {t['dep_time']} → {t['arr_time']}")
    print(f"  {dep_name} → {arr_name}")
    print(f"  Checking every {CHECK_INTERVAL_MIN}–{CHECK_INTERVAL_MAX}s … (Ctrl+C to stop)\n")

    check_count = 0
    while True:
        check_count += 1
        now = datetime.now().strftime("%H:%M:%S")
        found_any = False

        for date_str in watch:
            try:
                data = fetch_availability(token, dep_name, dep_id, arr_name, arr_id, date_str)
            except Exception as exc:
                print(f"  [{now}] ⚠  Request error ({date_str}): {exc}")
                continue

            trains = parse_trains(data)
            ts_set = watch[date_str]

            for t in trains:
                if t["dep_ts"] not in ts_set:
                    continue

                TRACKED_CLASSES = {"BUSİNESS", "EKONOMİ"}
                tracked_seats = {
                    cls: cnt for cls, cnt in t["seats"].items() if cls in TRACKED_CLASSES
                }
                total_seats = sum(tracked_seats.values())

                if total_seats > 0:
                    found_any = True
                    seat_lines = "  │  ".join(
                        f"{cls}: {cnt}"
                        for cls, cnt in sorted(tracked_seats.items())
                        if cnt > 0
                    )
                    print(f"\n  [{now}] 🎉  SEATS AVAILABLE!  (check #{check_count})")
                    print(f"  ┌───────────────────────────────────────────────┐")
                    print(f"  │  {date_str}  {t['train_name']}  {t['dep_time']} → {t['arr_time']:<10}│")
                    print(f"  │  {seat_lines:<46}│")
                    print(f"  └───────────────────────────────────────────────┘")

        if found_any:
            play_alarm()
            time.sleep(2)
            play_alarm()
        else:
            print(f"  [{now}] #{check_count} — no seats yet", end="\r")

        wait = random.randint(CHECK_INTERVAL_MIN, CHECK_INTERVAL_MAX)
        time.sleep(wait)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nStopped. Goodbye!")
        sys.exit(0)

"""Monitor eastbound Tiger Boulevard in Clemson with HERE Routing v8."""

import argparse
from bisect import bisect_left
from datetime import datetime, timedelta
from getpass import getpass
from http.client import HTTPException
import json
import os
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

CLEMSON = ZoneInfo("America/New_York")
# Minutes since local midnight. End times belong to the next window.
SCAN_MINUTES = (
    *range(7 * 60, 12 * 60, 15),
    *range(12 * 60, 21 * 60, 5),
    *range(21 * 60, 24 * 60, 10),
)

# Eastbound US 123, latitude,longitude. See the route map in the README.
BRIDGE_END = "34.692737,-82.849344"
MID_TIGER = "34.692254,-82.843265"
COLLEGE_APPROACH = "34.690978,-82.834345"  # Eastbound side of the divided road
COLLEGE_AVE = "34.690965,-82.833806"
ANDERSON_HWY = "34.689875,-82.827276"


class ScanError(Exception):
    """A single reading is unavailable; the next scheduled scan can proceed."""


def travel_times(response):
    """Combine HERE sections before clamping negative delay to zero."""
    try:
        route = response["routes"][0]
        sections = route["sections"]
        if not sections:
            raise ScanError("HERE returned an empty route.")
        current = baseline = 0
        for section in sections:
            summary = section["summary"]
            duration = summary["duration"]
            base = summary["baseDuration"]
            if any(type(n) is not int or n < 0 for n in (duration, base)):
                raise ScanError("HERE returned an invalid duration.")
            current += duration
            baseline += base
    except (KeyError, IndexError, TypeError) as error:
        raise ScanError("HERE returned no usable route summary.") from error

    return {
        "travel_time_seconds": current,
        "delay_seconds": max(0, current - baseline),
    }


def check_route(api_key):
    """One request, departing now (HERE's traffic-aware default)."""
    query = urlencode(
        {
            "transportMode": "car",
            "origin": BRIDGE_END + ";course=93",
            "via": [
                point + "!passThrough=true" for point in (MID_TIGER, COLLEGE_APPROACH, COLLEGE_AVE)
            ],
            "destination": ANDERSON_HWY,
            "return": "summary",
            "apiKey": api_key,
        },
        doseq=True,
    )
    try:
        with urlopen("https://router.hereapi.com/v8/routes?" + query, timeout=10) as response:
            return travel_times(json.load(response))
    except HTTPError as error:
        # Never log the request URL: it contains the key.
        if error.code in (400, 401, 403):
            raise ValueError(
                f"HERE HTTP {error.code}: check the route, HERE_API_KEY and Routing v8 access."
            ) from None
        if error.code == 429:
            raise ScanError("HERE HTTP 429: rate limit or quota reached.") from None
        raise ScanError(f"HERE HTTP {error.code}: route unavailable.") from None
    except (OSError, HTTPException):
        raise ScanError("Could not reach HERE or read its response.") from None
    except ValueError:
        raise ScanError("HERE returned invalid JSON.") from None


def next_scan(now):
    """First scheduled minute at or after the current Clemson minute."""
    local = now.astimezone(CLEMSON)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    index = bisect_left(SCAN_MINUTES, local.hour * 60 + local.minute)
    if index == len(SCAN_MINUTES):
        return midnight + timedelta(days=1, minutes=SCAN_MINUTES[0])
    return midnight + timedelta(minutes=SCAN_MINUTES[index])


def watch(api_key):
    due = next_scan(datetime.now(CLEMSON))
    print(f"First scan: {due.isoformat()}. Press Ctrl+C to stop.", file=sys.stderr)
    while True:
        now = datetime.now(CLEMSON)
        # Subtract timestamps, not wall times: an overnight wait can cross DST.
        wait = due.timestamp() - now.timestamp()
        if wait > 0:
            time.sleep(wait)
            continue
        if wait <= -60:
            # The computer woke late. Never backfill old slots with current traffic.
            due = next_scan(now)
            continue

        timestamp = now.isoformat(timespec="seconds")
        try:
            result = check_route(api_key)
        except ScanError as error:
            print(f"{timestamp}: {error}", file=sys.stderr)
        else:
            print(json.dumps({"checked_at": timestamp, **result}), flush=True)
        due = next_scan(due + timedelta(minutes=1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--watch", action="store_true", help="Follow the daily Clemson schedule")
    mode.add_argument("--once", action="store_true", help="Check now during active hours")
    mode.add_argument("--sample", action="store_true", help="Try fictional times offline")
    args = parser.parse_args()

    if args.sample:
        print("Offline sample using fictional times", file=sys.stderr)
        summary = {"duration": 1920, "baseDuration": 1440}
        print(json.dumps(travel_times({"routes": [{"sections": [{"summary": summary}]}]})))
        return

    key = os.environ.get("HERE_API_KEY", "").strip()
    if not key and sys.stdin.isatty():
        key = getpass("HERE API key (hidden): ").strip()
    if not key:
        sys.exit("Set HERE_API_KEY or run from an interactive terminal.")

    if args.watch:
        watch(key)
    else:
        if datetime.now(CLEMSON).hour < 7:
            sys.exit("No overnight checks. Scans resume at 7:00 a.m. Clemson time.")
        print(json.dumps(check_route(key)))


if __name__ == "__main__":
    try:
        main()
    except (ScanError, ValueError) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        pass

"""Check congestion on Tiger Boulevard between the bridge and College Avenue."""

import argparse
from bisect import bisect_left
from contextlib import closing
from datetime import datetime, timedelta, timezone
from getpass import getpass
from http.client import HTTPException
import json
import os
from pathlib import Path
import sqlite3
import ssl
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from tiger_blvd import BBOX, BOUNDARIES, congestion


CLEMSON = ZoneInfo("America/New_York")
FLOW_URL = "https://data.traffic.hereapi.com/v7/flow"
MONTHLY_LIMIT = 4800  # Leave 200 of the 5,000 transactions for other usage.
SCAN_MINUTES = (
    *range(0, 2 * 60, 15),
    *range(5 * 60, 11 * 60, 15),
    *range(11 * 60, 16 * 60, 10),
    *range(16 * 60, 21 * 60, 5),
    *range(21 * 60, 24 * 60, 15),
)


class ScanError(Exception):
    """One check failed. A watcher can continue at the next scheduled time."""


class LimitReached(Exception):
    """No more requests until the next UTC month."""


def next_scan(now):
    """Include the current minute, but run each local slot only once on fall-back days."""
    local = now.astimezone(CLEMSON)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    index = bisect_left(SCAN_MINUTES, local.hour * 60 + local.minute)
    for minute in SCAN_MINUTES[index:]:
        slot = midnight + timedelta(minutes=minute)
        if slot.timestamp() + 60 > local.timestamp():
            return slot
    return midnight + timedelta(days=1)


def usage_path():
    default = Path.home() / ".local" / "state" / "tiger-blvd" / "usage.sqlite3"
    return Path(os.environ.get("TRAFFIC_USAGE_DB") or default).expanduser()


def monthly_usage(now, *, reserve=False, scheduled=False):
    """Reserve before sending, including failed attempts. One shared DB per server."""
    path = usage_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    month = now.astimezone(timezone.utc).strftime("%Y-%m")
    slot = now.astimezone(CLEMSON).strftime("%Y-%m-%d %H:%M") if scheduled else None
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS usage (
            month TEXT PRIMARY KEY, requests INTEGER NOT NULL, last_slot TEXT
        )""")
        row = db.execute("SELECT requests, last_slot FROM usage WHERE month=?", (month,)).fetchone()
        used, last = row or (0, None)
        if reserve:
            if used >= MONTHLY_LIMIT:
                raise LimitReached(f"Stopped at {MONTHLY_LIMIT} requests for {month} UTC.")
            if slot and last and slot <= last:
                return None  # A previous process already claimed this scheduled minute.
            used += 1
            db.execute("INSERT OR REPLACE INTO usage VALUES (?, ?, ?)", (month, used, slot or last))
    return {"month_utc": month, "requests": used, "limit": MONTHLY_LIMIT}


def fetch_flow(api_key):
    """One standard area query for both directions. Never log the URL or key."""
    query = urlencode({"in": BBOX, "locationReferencing": "shape", "apiKey": api_key}, safe=",:")
    try:
        context = ssl.create_default_context()
        # Some python.org macOS installations start with an empty CA store.
        if sys.platform == "darwin" and not context.get_ca_certs() and not os.getenv("SSL_CERT_FILE"):
            context.load_verify_locations(cafile="/etc/ssl/cert.pem")
        with urlopen(f"{FLOW_URL}?{query}", timeout=10, context=context) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code in (400, 401, 403):
            raise ValueError(
                f"HERE HTTP {error.code}. Check HERE_API_KEY and Traffic API v7 access."
            ) from None
        if error.code == 429:
            raise ScanError("HERE HTTP 429. Rate limit or quota reached.") from None
        raise ScanError(f"HERE HTTP {error.code}. Traffic is unavailable.") from None
    except (OSError, HTTPException):
        raise ScanError("Could not reach HERE. Check the connection and TLS certificates.") from None
    except ValueError:
        raise ScanError("HERE returned invalid JSON.") from None


def scan(api_key, now, *, scheduled=False):
    local = now.astimezone(CLEMSON)
    if 2 <= local.hour < 5:
        raise ScanError("Checks are paused from 02:00 to 05:00 Clemson time.")
    usage = monthly_usage(now, reserve=True, scheduled=scheduled)
    if usage is None:
        return None
    response = fetch_flow(api_key)
    try:
        sections = congestion(response)
    except ValueError as error:
        raise ScanError(str(error)) from None
    missing = [f"{d}/{s}" for d, group in sections.items() for s, data in group.items()
               if data is None]
    if not any(any(group.values()) for group in sections.values()):
        raise ScanError("No matching Tiger Blvd flow data. Check HERE coverage and geometry.")
    if missing:
        print("No coverage for " + ", ".join(missing), file=sys.stderr)
    return {
        "checked_at": local.isoformat(timespec="seconds"),
        "source_updated": response.get("sourceUpdated"),
        "usage": usage,
        **sections,
    }


def emit(result, latest=None):
    """Keep stdout pipe-friendly. Optional readers see a whole old or new snapshot."""
    line = json.dumps(result, allow_nan=False) + "\n"
    if latest is not None:
        temp = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=latest.parent, prefix=".traffic-", delete=False
        )
        try:
            with temp:
                temp.write(line)
            os.replace(temp.name, latest)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    print(line, end="", flush=True)


def watch(api_key, latest=None):
    due = next_scan(datetime.now(CLEMSON))
    print(f"First scheduled check at {due.isoformat()}. Press Ctrl+C to stop.", file=sys.stderr)
    while True:
        now = datetime.now(CLEMSON)
        wait = due.timestamp() - now.timestamp()
        if wait > 0:
            time.sleep(wait)
            continue
        if wait <= -60:
            # Skip missed slots after a sleep or clock change.
            due = next_scan(now)
            continue
        try:
            result = scan(api_key, now, scheduled=True)
        except LimitReached as error:
            utc = now.astimezone(timezone.utc)
            reset = (utc.replace(day=1) + timedelta(days=32)).replace(
                day=1, hour=0, minute=0, second=0, microsecond=0
            )
            due = next_scan(reset)
            print(f"{error} Resuming at {due.isoformat()}.", file=sys.stderr)
            continue
        except ScanError as error:
            print(f"{now.isoformat()} {error}", file=sys.stderr)
        else:
            if result is not None:
                emit(result, latest)
        due = next_scan(due + timedelta(minutes=1))


def sample():
    """Run fictional HERE-shaped observations through the real matching code."""
    results = []
    for points, jams in [(BOUNDARIES, (1.2, 5.1, 8.7)), (BOUNDARIES[::-1], (2.5, 1.3, 0.6))]:
        for a, b, jam in zip(points, points[1:], jams):
            link = {"points": [{"lng": x, "lat": y} for x, y in (a, b)]}
            results.append({
                "location": {"shape": {"links": [link]}},
                "currentFlow": {"jamFactor": jam, "confidence": 0.94,
                                "speed": 15 - jam * 1.35, "freeFlow": 15},
            })
    return {"sample": True, **congestion({"results": results})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--watch", action="store_true", help="Follow the Clemson schedule")
    mode.add_argument("--once", action="store_true", help="Check now outside 02:00–05:00")
    mode.add_argument("--sample", action="store_true", help="Run fictional data offline")
    mode.add_argument("--status", action="store_true", help="Show local usage and schedule offline")
    parser.add_argument("--latest", type=Path, metavar="FILE",
                        help="Replace FILE with the last successful JSON reading")
    args = parser.parse_args()
    if args.sample:
        emit(sample(), args.latest)
        return
    if args.status:
        if args.latest is not None:
            parser.error("--status cannot write a traffic snapshot")
        now = datetime.now(CLEMSON)
        print(json.dumps({
            "usage": monthly_usage(now), "database": str(usage_path()),
            "scheduled_per_day": len(SCAN_MINUTES), "next_slot": next_scan(now).isoformat(),
        }))
        return
    key = os.environ.get("HERE_API_KEY", "").strip()
    if not key and sys.stdin.isatty():
        key = getpass("HERE API key (hidden): ").strip()
    if not key:
        sys.exit("Set HERE_API_KEY or run from an interactive terminal.")
    if args.watch:
        watch(key, args.latest)
    else:
        emit(scan(key, datetime.now(CLEMSON)), args.latest)


if __name__ == "__main__":
    try:
        main()
    except (ScanError, LimitReached, ValueError) as error:
        sys.exit(str(error))
    except (sqlite3.Error, OSError) as error:
        sys.exit(f"Unable to use local request counter or output. {error}")
    except KeyboardInterrupt:
        pass

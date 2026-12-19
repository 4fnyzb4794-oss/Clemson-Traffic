"""Get one traffic-aware driving estimate from Google Maps as JSON."""

import argparse
from getpass import getpass
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def seconds(duration):
    """Google returns durations as strings such as '945s' or '945.5s'."""
    if not isinstance(duration, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?s", duration):
        raise ValueError("Google Maps did not return a valid duration.")
    return float(duration[:-1])


def travel_times(route):
    current = seconds(route.get("duration"))
    baseline = seconds(route.get("staticDuration"))
    return {
        "travel_time_seconds": round(current),
        "delay_seconds": max(0, round(current - baseline)),
    }


def check_route(origin, destination, *, api_key, via=()):
    """Check one drive leaving now, optionally passing through specific addresses."""
    body = {
        "origin": {"address": origin},
        "destination": {"address": destination},
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_AWARE",
    }
    if via:
        body["intermediates"] = [{"address": point, "via": True} for point in via]

    request = Request(
        "https://routes.googleapis.com/directions/v2:computeRoutes",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Goog-FieldMask": "routes.duration,routes.staticDuration",
        },
    )
    request.add_unredirected_header("X-Goog-Api-Key", api_key)
    with urlopen(request, timeout=10) as response:
        routes = json.load(response).get("routes")

    if not routes:
        raise ValueError("No driving route found. Check the addresses and any via points.")
    return travel_times(routes[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", nargs="?", help="Starting address, including city")
    parser.add_argument("destination", nargs="?", help="Destination address, including city")
    parser.add_argument("--via", action="append", default=[], help="Pass through this address (repeatable)")
    parser.add_argument("--sample", action="store_true", help="Try fictional times offline")
    args = parser.parse_args()

    if args.sample:
        if args.origin or args.destination or args.via:
            parser.error("Use --sample on its own.")
        print("Offline sample using fictional times", file=sys.stderr)
        return travel_times({"duration": "1920s", "staticDuration": "1440s"})

    if not args.origin or not args.destination:
        parser.error("Supply an origin and destination in quotes or use --sample.")
    key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if not key and sys.stdin.isatty():
        key = getpass("Google Maps API key (hidden): ").strip()
    if not key:
        sys.exit("Set GOOGLE_MAPS_API_KEY or run from an interactive terminal.")
    return check_route(args.origin, args.destination, api_key=key, via=args.via)


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except HTTPError as error:
        hint = {
            400: "Check your addresses and API key.",
            403: "Check the key's Routes API access and server restrictions.",
            429: "Quota or rate limit reached. Wait before checking again.",
        }.get(error.code, "Try again later.")
        sys.exit(f"Google Maps returned HTTP {error.code}. {hint}")
    except OSError:
        sys.exit("Could not reach Google Maps. Check your connection and try again.")
    except ValueError as error:
        sys.exit(str(error))

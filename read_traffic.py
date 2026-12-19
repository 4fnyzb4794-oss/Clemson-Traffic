"""Print a text summary from a traffic.py JSON file or stream. No API calls."""

import json
import sys


def describe(section):
    if section is None:
        return "no data"
    score = section["jam_factor"]
    speed = section["speed_mph"]
    mph = f"{speed:4.1f} mph" if speed is not None else "  -- mph"
    mark = "*" if section["shared_reading"] else ""
    rating = "closed" if score == 10 else f"{score:.2f}".rstrip("0").rstrip(".") + "/10"
    return f"{rating:>7}  {mph}  {section['live_pct']:5.1f}% live{mark}"


def show(data):
    print("Offline sample" if data.get("sample") else data["checked_at"])
    print(f"{'Tiger Blvd section':<25}{'Eastbound':<35}Westbound")
    for name, east in data["eastbound"].items():
        start, end = name.split("_to_")
        west = data["westbound"][f"{end}_to_{start}"]
        label = f"{start} / {end}".replace("_", " ").title().replace("Wendys", "Wendy's")
        print(f"{label:<25}{describe(east):<35}{describe(west)}")
    if any(s and s["shared_reading"] for d in ("eastbound", "westbound") for s in data[d].values()):
        print("* A HERE reading spans more than one section.")
    print(flush=True)


if __name__ == "__main__":
    try:
        for line in sys.stdin:
            if line.strip():
                show(json.loads(line))
    except (KeyError, TypeError, ValueError, AttributeError):
        sys.exit("Expected one traffic.py reading per line.")
    except KeyboardInterrupt:
        pass

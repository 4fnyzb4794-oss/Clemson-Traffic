"""Match directional HERE flow shapes to the three sections of Tiger Boulevard."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import hypot, isfinite
from statistics import mean
from typing import Optional


# Longitude, latitude on US 123. Geometry © OpenStreetMap contributors (ODbL).
# The two businesses mark cross sections of the road, not their driveways.
BRIDGE = (-82.849344, 34.692737)
WELLS_FARGO = (-82.844857, 34.692453)
WENDYS = (-82.839127, 34.691665)
COLLEGE = (-82.833598, 34.690936)  # Just across the signal
CENTERLINE = (
    BRIDGE, (-82.848023, 34.692700), (-82.846213, 34.692586), WELLS_FARGO,
    (-82.843265, 34.692254), (-82.840030, 34.691788), WENDYS,
    (-82.835717, 34.691206), (-82.834346, 34.691026), COLLEGE,
)
LANDMARKS = ("bridge", "wells_fargo", "wendys", "college_ave")
BOUNDARIES = (BRIDGE, WELLS_FARGO, WENDYS, COLLEGE)
BBOX = "bbox:-82.8500,34.6904,-82.8331,34.6933"
LON_M = 91600  # Approximate metres per degree at Clemson
LAT_M = 110940
ROAD_MARGIN_M = 20
SPACING_M = 5


def _road_samples():
    """Evenly spaced samples give each metre one vote, including on overlapping links."""
    xs = [point[0] for point in CENTERLINE]
    for section, (left, right) in enumerate(zip(BOUNDARIES, BOUNDARIES[1:])):
        count = round((right[0] - left[0]) * LON_M / SPACING_M)
        for i in range(count):
            x = left[0] + (right[0] - left[0]) * (i + 0.5) / count
            j = bisect_right(xs, x)
            (x0, y0), (x1, y1) = CENTERLINE[j - 1:j + 1]
            yield x, y0 + (y1 - y0) * (x - x0) / (x1 - x0), section


SAMPLES = tuple(_road_samples())
LONGITUDES = tuple(s[0] for s in SAMPLES)


def _number(value, maximum=float("inf")):
    return type(value) in (int, float) and isfinite(value) and 0 <= value <= maximum


def _edges(links):
    """Walk each link independently. Gaps between links are not drivable edges."""
    for link in links:
        points = [(p["lng"], p["lat"]) for p in link["points"]]
        if not all(_number(abs(x), 180) and _number(abs(y), 90) for x, y in points):
            raise ValueError("Invalid shape coordinates")
        edges = []
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            length = hypot((x1 - x0) * LON_M, (y1 - y0) * LAT_M)
            if length:
                edges.append((x0, y0, x1, y1, length))
        total = sum(edge[4] for edge in edges)
        if total:
            reported = link.get("length", total)
            scale = reported / total if _number(reported) and reported else 1
            for x0, y0, x1, y1, length in edges:
                yield x0, y0, x1, y1, length * scale


@dataclass(frozen=True)
class Reading:
    jam: float
    speed: Optional[float]
    free_flow: Optional[float]
    confidence: Optional[float]
    source: tuple


def _reading(flow, source):
    jam = flow.get("jamFactor")
    speed = flow.get("speed")
    if flow.get("traversability") == "closed" or jam == 10:
        jam, speed = 10, 0
    if not _number(jam, 10):
        return None
    free_flow = flow.get("freeFlow")
    confidence = flow.get("confidence")
    return Reading(jam, speed if _number(speed) else None,
                   free_flow if _number(free_flow) else None,
                   confidence if _number(confidence, 1) else None, source)


def _matches(item, index):
    edges = list(_edges(item["location"]["shape"]["links"]))
    total = sum(edge[4] for edge in edges)
    if not total:
        return
    flow = item["currentFlow"]
    parts = flow.get("subSegments") or []
    # HERE orders sub-segments by travel distance along the full shape.
    # Scale to the sum of their lengths to absorb link rounding differences.
    if not parts or not all(_number(p.get("length")) and p["length"] > 0 for p in parts):
        parts = [flow]
    ends = []
    readings = []
    offset = 0
    for i, part in enumerate(parts):
        offset += part["length"] if part is not flow else total
        ends.append(offset)
        readings.append(_reading(part, (index, i)))
    travelled = 0
    for x0, y0, x1, y1, length in edges:
        dx, dy = x1 - x0, y1 - y0
        start = travelled
        travelled += length
        # This reach of Tiger Blvd runs almost east-west. Reject crossing streets.
        if not dx or abs(dy * LAT_M) > 0.55 * abs(dx * LON_M):
            continue
        first = bisect_left(LONGITUDES, min(x0, x1))
        last = bisect_right(LONGITUDES, max(x0, x1))
        for j in range(first, last):
            x, y, _ = SAMPLES[j]
            fraction = (x - x0) / dx
            if abs(y0 + dy * fraction - y) * LAT_M > ROAD_MARGIN_M:
                continue
            distance = (start + fraction * length) * ends[-1] / total
            part = min(bisect_right(ends, distance), len(readings) - 1)
            if readings[part] is not None:
                yield ("eastbound" if dx > 0 else "westbound"), j, readings[part]


def _mph(values):
    speeds = [speed for speed in values if speed is not None]
    return round(mean(speeds) * 2.236936, 1) if speeds else None


def _summarize(samples, shared):
    valid = [r for r in samples if r is not None]
    if not valid:
        return None
    closed = any(r.jam == 10 for r in valid)
    # Do not round a moving section up to HERE's reserved closure code.
    jam = 10 if closed else min(9.99, round(mean(r.jam for r in valid), 2))
    confidence = [r.confidence for r in valid]
    live = sum((value or 0) > 0.70 for value in confidence)
    return {
        "jam_factor": jam,
        "speed_mph": _mph(r.speed for r in valid),
        "free_flow_mph": _mph(r.free_flow for r in valid),
        "confidence": min(confidence) if None not in confidence else None,
        "coverage_pct": round(100 * len(valid) / len(samples), 1),
        "live_pct": round(100 * live / len(samples), 1),
        "shared_reading": any(r.source in shared for r in valid),
    }


def congestion(response):
    """Report both directions. Missing coverage must never imply zero congestion."""
    if not isinstance(response, dict) or not isinstance(response.get("results"), list):
        raise ValueError("HERE returned an invalid flow response.")
    matches = {direction: [None] * len(SAMPLES) for direction in ("eastbound", "westbound")}
    for index, item in enumerate(response["results"]):
        try:
            hits = list(_matches(item, index))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            continue  # An unusable item should not hide other usable road segments.
        for direction, j, reading in hits:
            old = matches[direction][j]
            if old is None or (reading.confidence or 0) > (old.confidence or 0):
                matches[direction][j] = reading

    output = {}
    for direction, readings in matches.items():
        groups = [[] for _ in LANDMARKS[1:]]
        sources = {}
        for (_, _, section), reading in zip(SAMPLES, readings):
            groups[section].append(reading)
            if reading:
                sources.setdefault(reading.source, set()).add(section)
        shared = {key for key, sections in sources.items() if len(sections) > 1}
        names = LANDMARKS
        if direction == "westbound":
            names = LANDMARKS[::-1]
            groups.reverse()
        output[direction] = {
            f"{a}_to_{b}": _summarize(group, shared)
            for a, b, group in zip(names, names[1:], groups)
        }
    return output

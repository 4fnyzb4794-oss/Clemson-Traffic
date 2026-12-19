# Tiger Boulevard traffic monitor

Measure the **eastbound drive on US 123 in Clemson, SC**, from the east end of the Lake Hartwell bridge coming from Seneca, through College Avenue, to Anderson Highway. One [HERE Routing v8 request](https://docs.here.com/routing/reference/routing-api-v8-calculateroutes) per scan covers the entire drive, about 1.3 miles. It estimates travel time and delay, not vehicle counts.

![Eastbound route from the bridge through College Avenue to Anderson Highway](tiger-blvd.svg)

The map shows the intended route, not live traffic. [traffic.py](traffic.py) supplies the coordinates and an eastbound heading directly. Pass-through points on Tiger Boulevard, including the eastbound approach to College Avenue and the intersection itself, guide HERE without adding stops or geocoding requests. HERE can still route around closures between points. Map and coordinates © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

## Daily schedule

All times are local to Clemson (`America/New_York`), including daylight saving time. The server can run on UTC.

| First scan | Last scan | Interval | Requests |
| --- | --- | ---: | ---: |
| 7:00 am | 11:45 am | 15 minutes | 20 |
| 12:00 pm | 8:55 pm | 5 minutes | 108 |
| 9:00 pm | 11:50 pm | 10 minutes | 18 |
| Midnight to before 7:00 am | No scans | — | 0 |

That's **146 requests per full day**, 4,380 in 30 days or 4,526 in 31 days for one running monitor. Manual checks are extra. Check the transaction and rate limits for your HERE plan.

## Run it

Use Python 3.9+ with a time zone database. No packages are needed in this Codespace. On systems without IANA time zones, install `tzdata` with `python3 -m pip install tzdata`.

1. Try the original fictional example offline, without a key:

   ```sh
   python3 traffic.py --sample
   ```

2. Get an API key with **HERE Routing API v8** access from the [HERE platform](https://platform.here.com/). Enter it at the hidden prompt, or set `HERE_API_KEY` as a secret in your server or Codespace environment. Don't put the key in source code, command arguments, or logs.

3. Start the monitor and leave it running:

   ```sh
   python3 traffic.py --watch
   ```

   The first scheduled time appears on standard error. The monitor runs once in each scheduled minute, waits overnight, and skips missed slots instead of trying to reconstruct past traffic. Stop with Ctrl+C. A suspended Codespace won't collect readings; for continuous monitoring, run one instance on an always-on host.

For a single check right now, use `python3 traffic.py --once`. It refuses to make a request between midnight and 7:00 am.

## Read the results

`--watch` writes one JSON line per successful scan to standard output. Example with fictional values:

```json
{"checked_at": "2026-12-19T15:05:00-05:00", "travel_time_seconds": 225, "delay_seconds": 75}
```

That means a **3 minute 45 second** trip, including **1 minute 15 seconds** of delay. HERE's [duration](https://docs.here.com/routing/docs/routing-v8-duration) uses available traffic information for a departure now. Delay is the total duration minus the same route's free-flow `baseDuration`, floored at zero. The values cover the full drive, not just the wait at College Avenue.

`--once` and `--sample` print the same two time fields without a timestamp. Diagnostics go to standard error. A failed check doesn't produce a fake reading. The monitor waits for the next slot after transient failures; invalid requests and authorization errors (HTTP 400, 401, 403) stop it.

No history is stored by default. If your HERE terms permit retention, append the timestamped output to a local file with `python3 traffic.py --watch >> traffic.jsonl` **instead of** starting a second monitor.

## Test offline

```sh
python3 -m unittest -v
```

The tests simulate HERE and the clock, including the overnight waits when daylight saving time changes.

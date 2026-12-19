# Tiger Boulevard traffic monitor

One [HERE Traffic API v7 flow request](https://docs.here.com/traffic-api/docs/how-to-request-flow-data) checks **both directions** of US 123 in Clemson, South Carolina. The monitor reports three congestion readings per direction, from the Clemson end of the bridge through the College Avenue light.

![Three sections of Tiger Boulevard in both directions](tiger-blvd.svg)

## Try it without a key

From this folder, run the fictional example through the terminal reader.

```sh
python3 traffic.py --sample | python3 read_traffic.py
```

The reader shows eastbound and westbound traffic side by side. The **Wendy’s / College Ave** row covers the intersection approach. Check the Wells Fargo / Wendy’s row to see whether traffic is also slow farther back. Traffic flow alone cannot pinpoint the last car in a queue.

Use Python 3.9+ with SQLite and an IANA time zone database. Most Mac and Linux systems have both. If Python reports that it cannot find `America/New_York`, install `tzdata` with `python3 -m pip install tzdata`.

## Check live coverage

Use a [HERE API key with Traffic API v7 access](https://docs.here.com/traffic-api/docs/send-request-readme). Run one check and enter the key at the hidden prompt. For unattended use, supply `HERE_API_KEY` through your server's secret settings. Keep it out of the source, logs, and command arguments.

```sh
python3 traffic.py --once --latest latest.json
python3 read_traffic.py < latest.json
```

The first command uses one request. The second reads the local file for free. A useful first test is during the afternoon rush. Check that both directions have data, that the section nearest College Ave has live coverage, and whether the reader marks any shared measurements with an asterisk. Confirm the timestamp of the reading, particularly after a failed check.

## Run on a server

Start one watcher on an always-on host. It follows the schedule below until stopped with Ctrl+C. If you want a file your server can read, use a dedicated filename in a writable directory.

```sh
python3 traffic.py --watch --latest latest.json
```

Each successful scan prints one JSON object on a single line to standard output. Messages and errors go to standard error. The optional `--latest` file is replaced atomically so a reader always sees a complete snapshot. No traffic history is kept by the monitor. For a scrolling terminal display, run `python3 traffic.py --watch | python3 read_traffic.py` in place of the command above.

## Read the numbers

To read just the eastbound approach from another Python program, open the latest file afresh on each check.

```python
import json
from pathlib import Path

data = json.loads(Path("latest.json").read_text())
approach = data["eastbound"]["wendys_to_college_ave"]
print(data["checked_at"], approach["jam_factor"] if approach else None)
```

| Road section | Key under `eastbound` | Key under `westbound` |
| --- | --- | --- |
| Bridge / Wells Fargo | `bridge_to_wells_fargo` | `wells_fargo_to_bridge` |
| Wells Fargo / Wendy’s | `wells_fargo_to_wendys` | `wendys_to_wells_fargo` |
| Wendy’s / College Ave | `wendys_to_college_ave` | `college_ave_to_wendys` |

| Field | Meaning |
| --- | --- |
| `jam_factor` | Average congestion score over covered road. 0 means free flow. Higher means worse. A reported closure anywhere in the section sets it to 10. |
| `speed_mph`, `free_flow_mph` | Average reported speed and uncongested reference speed, converted to miles per hour. Missing speeds are `null`. |
| `coverage_pct` | Percentage of the section with a usable congestion score. |
| `live_pct` | Percentage of the entire section with real-time speed data. [HERE defines real-time confidence](https://docs.here.com/traffic-api/docs/flow) as above 0.70. A lower-confidence estimate can be based on history or the speed limit. |
| `confidence` | Lowest reported confidence on the covered part, or `null` if unknown. |
| `shared_reading` | True if a single HERE measurement contributes to multiple sections. These sections may have identical values. |

A missing section is `null`. **Zero is an actual congestion reading.** If a direction is missing, the monitor still reports the available direction. A total failure leaves the last good file untouched. Check `checked_at` (local scan time) and `source_updated` (HERE's timestamp when supplied) before treating a snapshot as current. The first file appears only after a successful scan.

### How readings are assigned

The standard query requests road shapes around the bridge and College Avenue. [tiger_blvd.py](tiger_blvd.py) matches those shapes to the road at roughly 5 m intervals, allowing 20 m on either side of the centerline. It excludes steep crossing roads and ignores points beyond the endpoints. On this nearly east-west stretch, travel toward increasing longitude indicates eastbound traffic. The code follows [HERE's sub-segments](https://docs.here.com/traffic-api/docs/flow) in travel order, preferring the higher-confidence reading at overlapping points. The intervals weight longer portions of road more heavily. Actual resolution depends on HERE coverage. A narrow parallel road or an imprecise shape can affect the match.

The business names mark positions along US 123. The road geometry and landmarks come from [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) under the [Open Database License](https://opendatacommons.org/licenses/odbl/1-0/).

## Schedule and request limit

All times follow Clemson local time (`America/New_York`), even on a UTC server.

| First check | Last check | Interval | Requests |
| --- | --- | --- | ---: |
| 00:00 | 01:45 | 15 minutes | 8 |
| 02:00 | 04:59 | Paused | 0 |
| 05:00 | 10:45 | 15 minutes | 24 |
| 11:00 | 15:50 | 10 minutes | 30 |
| 16:00 | 20:55 | 5 minutes | 60 |
| 21:00 | 23:45 | 15 minutes | 12 |
| **Daily total** | | | **134** |

The watcher skips missed checks and runs the repeated fall-back hour once. Manual checks also respect the 02:00–05:00 pause. A continuous run covers 4,020 scheduled requests in 30 local days or 4,154 in 31.

```sh
python3 traffic.py --status
python3 -m unittest -v
```

Both commands work offline. Status reports the local counter, its database path and the next scheduled slot. Each manual or scheduled attempt counts before it is sent, even if the request fails. The watcher pauses at **4,800 requests** until the next [UTC billing month](https://docs.here.com/usage/docs/cost-management-usage-service). A manual check at the limit exits with an error.

Keep `~/.local/state/tiger-blvd/usage.sqlite3` across restarts. To choose another persistent location, set `TRAFFIC_USAGE_DB` to an absolute file path for every process. The database contains the monthly count and last scheduled minute, never the API key. Copies sharing the file cannot claim the same scheduled minute twice. Usage from other servers, deleted databases, or other HERE clients is outside this local limit. Check the account's remaining allowance before starting.

The watcher skips to the next slot after network failures, rate limits or unusable readings. HTTP 400, 401 and 403 stop it so you can correct configuration or access issues.

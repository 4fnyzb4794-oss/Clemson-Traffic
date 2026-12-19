# Route travel time

Run `traffic.py` with Python 3. It uses the standard library and checks one driving route per run.

## Try it offline

```sh
python3 traffic.py --sample
```

The fictional example is a 32-minute drive with 8 minutes of delay already included.

```json
{"travel_time_seconds": 1920, "delay_seconds": 480}
```

## Check a route

Replace the two addresses below with your start and destination. Enter your key at the hidden terminal prompt.

```sh
python3 traffic.py "Penn Station, New York, NY" "JFK Airport, Queens, NY"
```

Google selects a route for a departure now. To guide it through a particular intersection, append `--via "Queens Blvd & Woodhaven Blvd, Queens, NY"`. You can repeat [pass-through points](https://developers.google.com/maps/documentation/routes/pass-through) in order. The roads between points may change.

The script asks [Google Maps Compute Routes](https://developers.google.com/maps/documentation/routes/config_trade_offs) for two times. It reports the traffic-aware estimate as `travel_time_seconds`. The delay is the amount by which that estimate exceeds the same route's baseline without current traffic. Both values are rounded to whole seconds. Faster trips have zero delay.

## Call it from your server

Supply `GOOGLE_MAPS_API_KEY` through the server's environment. Keep the key out of source code and command arguments. Read one JSON object from standard output on exit code 0. A nonzero exit means the estimate is unavailable. Diagnostics go to standard error.

Each live check uses one request. The [Maps Demo Key](https://developers.google.com/maps/demo-key) supports Compute Routes for testing with 100 requests per API per day. One route every 20 minutes uses 72 requests in 24 hours. A return trip is a separate route. The script does no background polling or storage.

For production, switch to a [restricted server key](https://developers.google.com/maps/api-security-best-practices) with billing enabled. Traffic-aware requests use [Compute Routes Pro](https://developers.google.com/maps/documentation/routes/usage-and-billing). Review [Google Maps attribution and storage rules](https://developers.google.com/maps/documentation/routes/policies) before displaying or saving results.

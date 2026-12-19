"""Offline tests: no HERE key or live requests needed."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import traffic


def local(day, hour, minute=0):
    return datetime(2026, 3, day, hour, minute, tzinfo=traffic.CLEMSON)


class ScheduleTests(unittest.TestCase):
    def test_every_minute_of_a_day(self):
        expected = (
            [local(7, h, m) for h in range(7, 12) for m in (0, 15, 30, 45)]
            + [local(7, h, m) for h in range(12, 21) for m in range(0, 60, 5)]
            + [local(7, h, m) for h in range(21, 24) for m in range(0, 60, 10)]
        )
        self.assertEqual(len(expected), 146)
        expected.append(local(8, 7))
        for minute in range(1440):
            now = local(7, 0) + timedelta(minutes=minute)
            due = next(t for t in expected if t >= now)
            self.assertEqual(traffic.next_scan(now.astimezone(timezone.utc)), due)

    def test_watch_over_daylight_saving_boundaries(self):
        for date, hours in [("2026-03-07", 6), ("2026-10-31", 8)]:
            start = datetime.fromisoformat(date).replace(hour=23, minute=50, tzinfo=traffic.CLEMSON)
            with (
                self.subTest(date=date),
                patch("traffic.datetime") as clock,
                patch("traffic.time.sleep", side_effect=KeyboardInterrupt) as sleep,
                patch("traffic.check_route", return_value={}) as check,
                redirect_stderr(StringIO()),
                redirect_stdout(StringIO()),
            ):
                clock.now.return_value = start
                with self.assertRaises(KeyboardInterrupt):
                    traffic.watch("test")
                check.assert_called_once_with("test")
                sleep.assert_called_once_with(hours * 3600 + 600)

    def test_watch_skips_missed_slots_and_recovers_from_failure(self):
        # Start between scans, fail at noon, suspend past 12:05, resume at 12:09.
        moments = [
            local(7, 11, 59),
            local(7, 11, 59),
            local(7, 12),
            local(7, 12),
            local(7, 12, 9),
            local(7, 12, 9),
            local(7, 12, 10),
            KeyboardInterrupt,
        ]
        result = {"travel_time_seconds": 205, "delay_seconds": 25}
        with (
            patch("traffic.datetime") as clock,
            patch("traffic.time.sleep") as sleep,
            patch(
                "traffic.check_route", side_effect=[traffic.ScanError("offline"), result]
            ) as check,
            redirect_stderr(StringIO()) as errors,
            redirect_stdout(StringIO()) as output,
        ):
            clock.now.side_effect = moments
            with self.assertRaises(KeyboardInterrupt):
                traffic.watch("test")
            self.assertEqual(check.call_count, 2)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [60, 300, 60])
            self.assertIn("offline", errors.getvalue())
            self.assertEqual(
                json.loads(output.getvalue()),
                {
                    "checked_at": "2026-03-07T12:10:00-05:00",
                    **result,
                },
            )

    def test_manual_check_cannot_run_overnight(self):
        with (
            patch("sys.argv", ["traffic.py", "--once"]),
            patch("traffic.datetime") as clock,
            patch.dict("os.environ", HERE_API_KEY="test"),
            patch("traffic.urlopen") as request,
        ):
            clock.now.return_value = local(7, 0)
            with self.assertRaisesRegex(SystemExit, "overnight"):
                traffic.main()
            request.assert_not_called()


class RoutingTests(unittest.TestCase):
    @patch("traffic.urlopen")
    def test_one_request_for_the_whole_eastbound_drive(self, request):
        request.return_value = BytesIO(b"""{"routes":[{"sections":[
            {"summary":{"duration":110,"baseDuration":90}},
            {"summary":{"duration":35,"baseDuration":40}}
        ]}]}""")
        self.assertEqual(
            traffic.check_route("test+key"),
            {
                "travel_time_seconds": 145,
                "delay_seconds": 15,
            },
        )
        request.assert_called_once()
        url = urlsplit(request.call_args.args[0])
        self.assertEqual(
            (url.scheme, url.netloc, url.path), ("https", "router.hereapi.com", "/v8/routes")
        )
        params = parse_qs(url.query)
        self.assertEqual(params["apiKey"], ["test+key"])
        self.assertEqual(params["transportMode"], ["car"])
        self.assertEqual(params["return"], ["summary"])
        self.assertNotIn("departureTime", params)  # HERE defaults to now.
        self.assertEqual(params["origin"], ["34.692737,-82.849344;course=93"])
        self.assertEqual(
            params["via"],
            [
                "34.692254,-82.843265!passThrough=true",
                "34.690978,-82.834345!passThrough=true",
                "34.690965,-82.833806!passThrough=true",
            ],
        )
        self.assertEqual(params["destination"], ["34.689875,-82.827276"])

    def test_faster_than_baseline(self):
        section = {"summary": {"duration": 100, "baseDuration": 120}}
        times = traffic.travel_times({"routes": [{"sections": [section]}]})
        self.assertEqual(times["delay_seconds"], 0)

    def test_bad_data_is_not_counted_as_zero_delay(self):
        for response in [
            {"routes": []},
            {"routes": [{"sections": []}]},
            {"routes": [{"sections": [{"summary": {"duration": 123}}]}]},
            {"routes": [{"sections": [{"summary": {"duration": -1, "baseDuration": 80}}]}]},
        ]:
            with self.subTest(response=response), self.assertRaises(traffic.ScanError):
                traffic.travel_times(response)

    @patch("traffic.urlopen")
    def test_errors_do_not_expose_key(self, request):
        for code, exception in [
            (401, ValueError),
            (429, traffic.ScanError),
            (503, traffic.ScanError),
        ]:
            request.side_effect = HTTPError(
                "https://example.com/?apiKey=secret", code, "secret", {}, None
            )
            with self.subTest(code=code), self.assertRaises(exception) as caught:
                traffic.check_route("secret")
            self.assertIn(str(code), str(caught.exception))
            self.assertNotIn("secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

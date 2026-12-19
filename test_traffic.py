"""Offline acceptance tests for the Clemson monitor and its JSON reader."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import traffic
from tiger_blvd import BRIDGE, WELLS_FARGO, WENDYS, COLLEGE, CENTERLINE, congestion


def local(hour, minute=0, day="2026-12-19"):
    return datetime.fromisoformat(day).replace(hour=hour, minute=minute, tzinfo=traffic.CLEMSON)


def link(*points):
    return {"points": [{"lng": x, "lat": y} for x, y in points]}


def item(*points, **values):
    return {
        "location": {"shape": {"links": [link(*points)]}},
        "currentFlow": {"jamFactor": 6.5, "speed": 5, "freeFlow": 15, "confidence": 0.9, **values},
    }


def response():
    return {
        "sourceUpdated": "2026-12-19T21:00:00Z",
        "results": [item(*CENTERLINE), item(*CENTERLINE[::-1], jamFactor=0)],
    }


class SectionTests(unittest.TestCase):
    def test_sample_has_different_values_for_each_direction_and_section(self):
        data = traffic.sample()
        self.assertTrue(data["sample"])
        self.assertEqual(list(data["eastbound"]),
                         ["bridge_to_wells_fargo", "wells_fargo_to_wendys", "wendys_to_college_ave"])
        self.assertEqual(list(data["westbound"]),
                         ["college_ave_to_wendys", "wendys_to_wells_fargo", "wells_fargo_to_bridge"])
        for d, scores in [("eastbound", [1.2, 5.1, 8.7]), ("westbound", [2.5, 1.3, 0.6])]:
            self.assertEqual([s["jam_factor"] for s in data[d].values()], scores)
            for s in data[d].values():
                self.assertEqual(s["live_pct"], 100)
                self.assertFalse(s["shared_reading"])

    def test_one_reading_covering_all_sections_is_flagged(self):
        data = congestion(response())
        for d, score in [("eastbound", 6.5), ("westbound", 0)]:
            for s in data[d].values():
                self.assertEqual(s["jam_factor"], score)
                self.assertEqual(s["coverage_pct"], 100)
                self.assertEqual(s["speed_mph"], 11.2)
                self.assertEqual(s["free_flow_mph"], 33.6)
                self.assertTrue(s["shared_reading"])

    def test_subsegments_are_applied_along_shape_in_travel_order(self):
        entry = item(subSegments=[
            {"length": 100, "jamFactor": 8, "confidence": 0.7},
            {"length": 150, "jamFactor": 2, "confidence": 0.71},
        ])
        entry["location"]["shape"]["links"] = [
            dict(link(COLLEGE, WENDYS), length=100),
            dict(link(WENDYS, WELLS_FARGO), length=150),
        ]
        data = congestion({"results": [entry]})["westbound"]
        first, second, third = data.values()
        self.assertEqual((first["jam_factor"], first["live_pct"]), (8, 0))
        self.assertEqual((second["jam_factor"], second["live_pct"]), (2, 100))
        self.assertIsNone(third)
        self.assertIsNone(first["speed_mph"])
        self.assertFalse(first["shared_reading"])

    def test_mixed_traffic_is_weighted_by_road_coverage(self):
        entry = item(WENDYS, COLLEGE, subSegments=[
            {"length": 75, "jamFactor": 2, "confidence": 0.88},
            {"length": 25, "jamFactor": 8, "confidence": 0.5},
        ])
        data = congestion({"results": [entry]})["eastbound"]["wendys_to_college_ave"]
        self.assertAlmostEqual(data["jam_factor"], 3.5, delta=0.05)
        self.assertAlmostEqual(data["live_pct"], 75, delta=1)
        self.assertEqual(data["confidence"], 0.5)

    def test_cross_street_parallel_road_and_anderson_are_excluded(self):
        entries = [
            item((-82.8341, 34.6901), (-82.8336, 34.6916)),
            item((BRIDGE[0], BRIDGE[1] + .0006), (WELLS_FARGO[0], WELLS_FARGO[1] + .0006)),
            item(COLLEGE, (-82.827276, 34.689875)),
            item((-82.852, 34.692843), BRIDGE),
        ]
        for group in congestion({"results": entries}).values():
            self.assertEqual(list(group.values()), [None, None, None])

    def test_disconnected_links_do_not_fill_in_missing_road(self):
        entry = item()
        entry["location"]["shape"]["links"] = [link(BRIDGE, WELLS_FARGO), link(WENDYS, COLLEGE)]
        data = congestion({"results": [entry]})
        self.assertIsNone(data["eastbound"]["wells_fargo_to_wendys"])
        self.assertIsNone(data["westbound"]["college_ave_to_wendys"])

    def test_partial_coverage_and_duplicate_readings(self):
        mid = tuple((x + y) / 2 for x, y in zip(WENDYS, COLLEGE))
        entries = [
            item(WENDYS, mid, confidence=0.7, jamFactor=9),
            item(WENDYS, mid, confidence=0.99, jamFactor=0),
        ]
        section = congestion({"results": entries})["eastbound"]["wendys_to_college_ave"]
        self.assertEqual(section["jam_factor"], 0)
        self.assertAlmostEqual(section["coverage_pct"], 50, delta=1)
        self.assertEqual(section["confidence"], 0.99)

    def test_bad_items_are_not_reported_as_open_traffic(self):
        entries = [None, {}, item(WENDYS, COLLEGE, jamFactor=False),
                   item(WENDYS, COLLEGE, jamFactor=12), item(WENDYS, COLLEGE, jamFactor=None),
                   item(BRIDGE, WELLS_FARGO, traversability="closed", speed=None)]
        data = congestion({"results": entries})["eastbound"]
        self.assertIsNone(data["wendys_to_college_ave"])
        self.assertEqual(data["bridge_to_wells_fargo"]["jam_factor"], 10)
        self.assertEqual(data["bridge_to_wells_fargo"]["speed_mph"], 0)


class ScheduleTests(unittest.TestCase):
    def test_every_minute_of_normal_day(self):
        expected = []
        for h in range(24):
            if 2 <= h < 5:
                continue
            interval = 5 if 16 <= h < 21 else 10 if 11 <= h < 16 else 15
            expected.extend(local(h, m) for m in range(0, 60, interval))
        self.assertEqual(len(expected), 134)
        self.assertEqual(len(traffic.SCAN_MINUTES), 134)
        expected.append(local(0) + timedelta(days=1))
        for m in range(1440):
            now = local(0) + timedelta(minutes=m, seconds=20)
            due = next(s for s in expected if s >= now.replace(second=0))
            self.assertEqual(traffic.next_scan(now.astimezone(timezone.utc)), due)

    def test_pause_and_repeated_hour_on_dst_changes(self):
        for day, hours in [("2026-03-08", 2.25), ("2026-11-01", 4.25)]:
            start = local(1, 45, day=day)
            due = traffic.next_scan(start + timedelta(minutes=1))
            self.assertEqual(due, local(5, day=day))
            self.assertEqual(due.timestamp() - start.timestamp(), hours * 3600)
        repeated = local(1, 15, "2026-11-01").replace(fold=1)
        self.assertEqual(traffic.next_scan(repeated), local(5, day="2026-11-01"))

    def test_watch_recovers_and_skips_missed_slots(self):
        with patch("traffic.datetime") as clock, patch("traffic.time.sleep") as sleep, \
                patch("traffic.scan", side_effect=[traffic.ScanError("offline"), {"ok": True}]) as scan, \
                redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors:
            clock.now.side_effect = [
                local(15, 59), local(15, 59), local(16), local(16, 9), local(16, 9),
                local(16, 10), KeyboardInterrupt,
            ]
            with self.assertRaises(KeyboardInterrupt):
                traffic.watch("test")
            self.assertEqual(scan.call_count, 2)
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [60, 60])
            self.assertIn("offline", errors.getvalue())
            self.assertEqual(json.loads(output.getvalue()), {"ok": True})


class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.db = self.work / "usage.sqlite3"
        settings = patch.dict(os.environ, TRAFFIC_USAGE_DB=str(self.db), HERE_API_KEY="test")
        settings.start()
        self.addCleanup(settings.stop)
        request = patch("traffic.urlopen")
        self.request = request.start()
        self.addCleanup(request.stop)
        self.request.return_value = BytesIO(json.dumps(response()).encode())

    def test_single_area_request_and_timestamp(self):
        data = traffic.scan("test+key", local(16))
        self.request.assert_called_once()
        url = urlsplit(self.request.call_args.args[0])
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ("https", "data.traffic.hereapi.com", "/v7/flow"))
        params = parse_qs(url.query)
        self.assertEqual(set(params), {"apiKey", "in", "locationReferencing"})
        self.assertEqual(params["apiKey"], ["test+key"])
        self.assertEqual(params["locationReferencing"], ["shape"])
        west, south, east, north = map(float, params["in"][0].split("bbox:")[1].split(","))
        self.assertTrue(all(west < x < east and south < y < north for x, y in CENTERLINE))
        self.assertEqual(data["checked_at"], "2026-12-19T16:00:00-05:00")
        self.assertEqual(data["source_updated"], "2026-12-19T21:00:00Z")
        self.assertEqual(data["usage"]["requests"], 1)
        self.assertNotIn("test+key", json.dumps(data))

    def test_manual_checks_obey_pause_without_spending(self):
        for now in [local(2), local(4, 59)]:
            with self.assertRaises(traffic.ScanError):
                traffic.scan("test", now)
        self.request.assert_not_called()
        self.assertFalse(self.db.exists())

    def test_count_failures_cap_and_reset_on_utc_month(self):
        self.request.side_effect = TimeoutError()
        with patch("traffic.MONTHLY_LIMIT", 2):
            for scheduled in (True, False):
                with self.assertRaises(traffic.ScanError):
                    traffic.scan("test", local(18, 55, "2026-12-31"), scheduled=scheduled)
            with self.assertRaises(traffic.LimitReached):
                traffic.scan("test", local(18, 59, "2026-12-31"))
            self.assertEqual(self.request.call_count, 2)
            with self.assertRaises(traffic.ScanError):
                traffic.scan("test", local(19, 0, "2026-12-31"))
            self.assertEqual(self.request.call_count, 3)

    def test_concurrent_watchers_only_claim_a_slot_once(self):
        def claim(_):
            return traffic.monthly_usage(local(16), reserve=True, scheduled=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(claim, range(8)))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertIsNone(traffic.scan("test", local(16), scheduled=True))
        self.request.assert_not_called()
        self.assertEqual(traffic.monthly_usage(local(16))["requests"], 1)

    def test_errors_do_not_expose_secrets(self):
        for code in (400, 401, 403, 429, 503):
            self.request.side_effect = HTTPError("https://example.com/?apiKey=secret",
                                                 code, "secret", {}, None)
            expected = ValueError if code < 429 else traffic.ScanError
            with self.assertRaises(expected) as caught:
                traffic.fetch_flow("secret")
            self.assertIn(str(code), str(caught.exception))
            self.assertNotIn("secret", str(caught.exception))

    def test_empty_bad_or_unrelated_data_cannot_replace_good_snapshot(self):
        path = self.work / "latest.json"
        with redirect_stdout(StringIO()) as output:
            traffic.emit(traffic.sample(), path)
            for payload in (b"{", b"[]", b'{"results":[]}', b'{"results":[{}]}'):
                self.request.return_value = BytesIO(payload)
                with self.assertRaises(traffic.ScanError):
                    traffic.emit(traffic.scan("test", local(10)), path)
            self.assertEqual(path.read_text(), output.getvalue())
            self.assertEqual(json.loads(path.read_text()), traffic.sample())

    def test_once_snapshot_can_be_read_many_times_without_new_requests(self):
        path = self.work / "latest.json"
        with patch("sys.argv", ["traffic.py", "--once", "--latest", str(path)]), \
                patch("traffic.datetime") as clock, redirect_stdout(StringIO()) as output:
            clock.now.return_value = local(16)
            traffic.main()
        self.assertEqual(json.loads(output.getvalue()), json.loads(path.read_text()))
        self.assertEqual(json.loads(path.read_text())["eastbound"]["wendys_to_college_ave"]["jam_factor"], 6.5)
        reader = Path(__file__).with_name("read_traffic.py")
        with path.open("rb") as source:
            report = subprocess.check_output([sys.executable, "-B", str(reader)], stdin=source)
        self.assertIn(b"6.5/10", report)
        self.assertIn(b"spans more than one section", report)
        self.request.assert_called_once()

    def test_partial_coverage_preserves_other_direction(self):
        payload = response()
        payload["results"].pop()
        self.request.return_value = BytesIO(json.dumps(payload).encode())
        with redirect_stderr(StringIO()) as errors:
            data = traffic.scan("test", local(16))
        self.assertTrue(all(data["eastbound"].values()))
        self.assertFalse(any(data["westbound"].values()))
        self.assertIn("westbound/college_ave_to_wendys", errors.getvalue())

    def test_watcher_sleeps_until_monthly_reset(self):
        before = local(18, 55, "2026-12-31")
        with patch("traffic.datetime") as clock, patch("traffic.time.sleep", side_effect=KeyboardInterrupt) as sleep, \
                patch("traffic.MONTHLY_LIMIT", 0), redirect_stderr(StringIO()):
            clock.now.return_value = before
            with self.assertRaises(KeyboardInterrupt):
                traffic.watch("test")
        sleep.assert_called_once_with(300)
        self.request.assert_not_called()

    def test_offline_sample_and_reader_as_a_server_pipeline(self):
        root = Path(__file__).resolve().parent
        sample = subprocess.check_output([sys.executable, "-B", "traffic.py", "--sample"], cwd=root)
        self.assertEqual(len(sample.splitlines()), 1)
        report = subprocess.check_output([sys.executable, "-B", "read_traffic.py"],
                                         input=sample, cwd=root).decode()
        self.assertIn("Wendy's / College Ave", report)
        self.assertIn("8.7/10", report)
        self.assertIn("2.5/10", report)
        self.assertFalse(self.db.exists())

    def test_offline_status_needs_no_key_and_costs_nothing(self):
        with patch("sys.argv", ["traffic.py", "--status"]), redirect_stdout(StringIO()) as out:
            del os.environ["HERE_API_KEY"]
            traffic.main()
        status = json.loads(out.getvalue())
        self.assertEqual(status["usage"]["requests"], 0)
        self.assertEqual(status["usage"]["limit"], 4800)
        self.assertEqual(status["scheduled_per_day"], 134)
        self.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()

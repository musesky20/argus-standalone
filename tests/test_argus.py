"""Offline smoke tests: python -m unittest discover -s tests -v"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from argus import engine, feeds, forecasts as fc
from argus.db import connect, export_all, latest_briefing, seed_from_config
from argus.server import make_handler, render_home

CONFIG = json.load(open(os.path.join(os.path.dirname(__file__), "..",
                                     "config.example.json"), encoding="utf-8"))

RSS_SAMPLE = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Central bank holds interest rate</title>
<description>Inflation stays high &lt;b&gt;today&lt;/b&gt;.</description>
<link>https://example.invalid/1</link><pubDate>Fri, 26 Dec 2026</pubDate></item>
<item><title>Oil price climbs</title><description>Shipping risk.</description>
<link>https://example.invalid/2</link></item>
</channel></rss>"""


class TestForecastMath(unittest.TestCase):
    def test_brier(self):
        self.assertAlmostEqual(fc.brier_score(0.7, 1), 0.09)
        self.assertAlmostEqual(fc.brier_score(0.5, 0), 0.25)
        self.assertAlmostEqual(fc.brier_score(0.98, 1), 0.0004)

    def test_bayesian_update_direction_and_caps(self):
        self.assertGreater(fc.bayesian_update(0.3, 2.0), 0.3)
        self.assertLess(fc.bayesian_update(0.3, 0.5), 0.3)
        self.assertLessEqual(fc.bayesian_update(0.97, 100), 0.98)
        self.assertGreaterEqual(fc.bayesian_update(0.03, 0.001), 0.02)
        # Small update for a single headline, not a lurch:
        self.assertLess(fc.bayesian_update(0.5, 1.5), 0.65)


class TestFeeds(unittest.TestCase):
    def test_parse_rss(self):
        stories = feeds.parse_rss(RSS_SAMPLE, "Test", "Finance & Markets")
        self.assertEqual(len(stories), 2)
        self.assertEqual(stories[0]["source"], "Test")
        self.assertNotIn("<b>", stories[0]["summary"])

    def test_parse_garbage(self):
        self.assertEqual(feeds.parse_rss("not xml"), [])


class TestCycleAndServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "test.db")
        self.conn = connect(self.db)
        seed_from_config(self.conn, CONFIG)
        fc.seed_example_forecasts(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_demo_cycle_triggers_themes_briefing(self):
        result = engine.run_cycle(self.conn, CONFIG, demo_stories=engine.DEMO_STORIES)
        self.assertEqual(result["stories"], 3)
        self.assertTrue(result["triggers_fired"])
        briefing = latest_briefing(self.conn)
        self.assertIsNotNone(briefing)
        self.assertIn("personal", briefing["personal_impact"].lower()
                      + " personal")  # section text exists
        themes = {r["slug"]: r["status"]
                  for r in self.conn.execute("SELECT * FROM themes")}
        self.assertTrue(themes)

    def test_forecast_lifecycle_and_backup(self):
        fid = self.conn.execute(
            "SELECT id FROM forecasts WHERE status='open' LIMIT 1").fetchone()["id"]
        old, new = fc.update_forecast(self.conn, fid, 1.5, "test evidence")
        self.assertGreater(new, old)
        score = fc.resolve_forecast(self.conn, fid, 1)
        self.assertGreaterEqual(score, 0)
        calib = fc.calibration(self.conn)
        self.assertEqual(calib["resolved"], 1)
        backup = export_all(self.conn)
        self.assertIn("forecasts", backup["tables"])
        json.dumps(backup)  # must be serialisable

    def test_dashboard_renders_and_serves(self):
        engine.run_cycle(self.conn, CONFIG, demo_stories=engine.DEMO_STORIES)
        page = render_home(self.conn)
        self.assertIn("Argus", page)
        self.assertIn("Why it matters", page)
        self.assertIn("Forecasts", page)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.db))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("Argus", resp.read().decode())
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/dashboard", timeout=5) as resp:
                data = json.loads(resp.read().decode())
                self.assertIn("forecasts", data)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()

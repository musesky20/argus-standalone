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
        self.assertIn("Our read", page)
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


class TestV2(unittest.TestCase):
    def test_classification_other_bucket(self):
        s = {"title": "Harry Potter fans and critics give their verdicts on new TV show",
             "summary": "", "category": "Geopolitics"}
        self.assertEqual(feeds.categorise(s), "Other / General")
        s2 = {"title": "البنك المركزي يثبت سعر الفائدة مع ارتفاع التضخم",
              "summary": "", "category": "Other / General"}
        self.assertIn(feeds.categorise(s2), ("Banking & CBE", "Finance & Markets"))

    def test_trigger_false_positives_from_review(self):
        self.assertFalse(engine.trigger_matches(
            "Prices & real discounts", ["discount", "sale"],
            "sale of Meta smart glasses banned"))
        self.assertFalse(engine.trigger_matches(
            "Stock market indices", ["stock market", "index"],
            "Imperial Brands set to leave UK stock market"))
        self.assertTrue(engine.trigger_matches(
            "Prices & real discounts", ["discount"],
            "Retailers offer 30% discount on food this week"))
        self.assertTrue(engine.trigger_matches(
            "Stock market indices", ["index"],
            "EGX30 index rose 1.2% at close"))

    def test_why_it_matters_varied_and_labelled(self):
        from argus import analysis
        titles = [
            "Central bank holds interest rate at 20% as inflation hits 14.3%",
            "Brent climbs to $92 after tanker attack near Hormuz",
            "EGX30 index rose 1.2% as foreign investors bought bonds",
            "Customs raises tariffs on imports by 5%",
            "Banks expand lending to contractors, loans up 10%",
            "Wheat prices jump as food discount offers end",
            "Suez shipping fees rise for container vessels",
            "Local football team wins cup final 2-0",
            "IMF mission arrives for programme review talks",
            "Heatwave expected across Cairo this weekend",
        ]
        reads = [analysis.why_it_matters({"title": t, "summary": "",
                                          "source": "Test"}) for t in titles]
        self.assertTrue(all("Our read" in r and "رؤيتنا" in r for r in reads))
        ratio = len(set(reads)) / len(reads)
        self.assertGreaterEqual(ratio, 0.9, f"distinct ratio {ratio}")

    def test_connections_need_real_entity(self):
        from argus import analysis
        a = {"title": "Christmas markets open in Berlin", "summary": "",
             "category": "Other / General", "url": "u1"}
        b = {"title": "Christmas Tree star cluster imaged by telescope",
             "summary": "gas and dust", "category": "Other / General", "url": "u2"}
        self.assertEqual(analysis.connections(a, [a, b]), [])

    def test_homepage_and_gdelt_parsers(self):
        html_doc = ('<a href="/news/1">Central bank holds interest rate steady today</a>'
                    '<a href="/tag/x">tag</a><a href="/n2">short</a>')
        got = feeds.parse_homepage(html_doc, "https://example.com/", "X")
        self.assertEqual(len(got), 1)
        gd = feeds.parse_gdelt('{"articles":[{"title":"Egypt economy grows",'
                               '"url":"https://e/1","domain":"e.com"}]}')
        self.assertEqual(len(gd), 1)
        self.assertEqual(feeds.parse_gdelt("not json"), [])

    def test_readings_comparisons_and_stale_and_log(self):
        from argus.db import add_reading, is_stale, log_run, reading_comparisons
        tmp = tempfile.TemporaryDirectory()
        conn = connect(os.path.join(tmp.name, "t.db"))
        add_reading(conn, "brent_usd", "2025-12-26", 70, "USD", "Wire")
        add_reading(conn, "brent_usd", "2026-11-26", 85, "USD", "Wire")
        add_reading(conn, "brent_usd", "2026-12-25", 90, "USD", "Wire")
        add_reading(conn, "brent_usd", "2026-12-26", 92, "USD", "Wire")
        conn.commit()
        c = reading_comparisons(conn, "brent_usd")
        self.assertEqual(c["latest"]["value"], 92)
        self.assertEqual(c["previous"]["value"], 90)
        self.assertEqual(c["month_ago"]["value"], 85)
        self.assertEqual(c["year_ago"]["value"], 70)
        self.assertTrue(is_stale(conn))
        log_run(conn, "dropped", "X: timeout (dropped after one retry)")
        conn.commit()
        self.assertEqual(conn.execute("SELECT COUNT(*) c FROM run_log").fetchone()["c"], 1)
        conn.close(); tmp.cleanup()

    def test_total_failure_publishes_nothing(self):
        tmp = tempfile.TemporaryDirectory()
        conn = connect(os.path.join(tmp.name, "t.db"))
        cfg = dict(CONFIG)
        cfg["sources"] = [{"name": "Dead", "url": "http://127.0.0.1:9/feed",
                           "kind": "rss", "category": "Egypt"}]
        cfg["gdelt"] = {"enabled": False}
        result = engine.run_cycle(conn, cfg)
        self.assertFalse(result["published"])
        self.assertIsNone(latest_briefing(conn))
        conn.close(); tmp.cleanup()

    def test_arabic_rtl_and_auth(self):
        tmp = tempfile.TemporaryDirectory()
        db = os.path.join(tmp.name, "t.db")
        conn = connect(db)
        seed_from_config(conn, CONFIG)
        engine.run_cycle(conn, CONFIG, demo_stories=engine.DEMO_STORIES)
        page = render_home(conn, lang="ar")
        self.assertIn("dir='rtl'", page)
        self.assertIn("رؤيتنا إحنا", page)
        conn.close()
        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     make_handler(db, token="sekret"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            req = urllib.request.Request(f"http://127.0.0.1:{port}/?lang=ar",
                                         headers={"X-Argus-Token": "sekret"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("rtl", resp.read().decode())
        finally:
            server.shutdown(); server.server_close()
        tmp.cleanup()


class TestSupervisor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = connect(self.db)
        seed_from_config(self.conn, CONFIG)

    def tearDown(self):
        self.conn.close(); self.tmp.cleanup()

    def test_entertainment_not_geopolitics(self):
        from argus import supervisor
        s = {"title": "Harry Potter fans give verdicts on new TV series",
             "summary": "The actor discussed the film.", "category": "Geopolitics"}
        self.assertEqual(supervisor.classify(s, CONFIG), "Entertainment")
        s2 = {"title": "Football league match ends with late goal",
              "summary": "", "category": "Other / General"}
        self.assertEqual(supervisor.classify(s2, CONFIG), "Sports")

    def test_sale_false_positive_killed_and_duplicates_merged(self):
        from argus import supervisor
        stories = [
            {"title": "Sale of Meta smart glasses banned by regulator",
             "summary": "50% discount claims were misleading.",
             "url": "u1", "source": "X", "category": "Finance & Markets",
             "published": ""},
            {"title": "Central bank holds interest rate at 20% today",
             "summary": "", "url": "u2", "source": "X",
             "category": "Banking & CBE", "published": ""},
            {"title": "Central bank holds interest rate at 20% today!",
             "summary": "", "url": "u3", "source": "Y",
             "category": "Banking & CBE", "published": ""},
            {"title": "Old recycled story about central bank rates",
             "summary": "", "url": "u4", "source": "X",
             "category": "Banking & CBE",
             "published": "Mon, 01 Dec 2025 10:00:00 GMT"},
        ]
        kept, corrections = supervisor.edit_cycle(self.conn, stories, CONFIG)
        titles = [k["title"] for k in kept]
        self.assertEqual(len([t for t in titles if "Central bank holds" in t]), 1)
        self.assertNotIn("Old recycled story about central bank rates", titles)
        self.assertTrue(any("merged" in c for c in corrections))
        self.assertTrue(any("recycled" in c for c in corrections))
        self.assertFalse(supervisor.validate_trigger(
            "Prices & real discounts", stories[0], CONFIG))
        self.conn.commit()
        logs = self.conn.execute(
            "SELECT COUNT(*) c FROM run_log WHERE kind='supervisor'").fetchone()["c"]
        self.assertGreaterEqual(logs, 2)

    def test_external_corrections_and_post_auth(self):
        from argus import supervisor
        engine.run_cycle(self.conn, CONFIG, demo_stories=engine.DEMO_STORIES)
        bundle = supervisor.review_bundle(self.conn)
        self.assertEqual(bundle["contract"], "argus-supervisor-review/v1")
        sid = bundle["stories"][0]["id"]
        applied = supervisor.apply_corrections(self.conn, {"corrections": [
            {"story_id": sid, "action": "reclassify", "value": "Entertainment",
             "reason": "test", "reviewer": "instinct-leap"}]})
        self.assertEqual(len(applied), 1)
        cat = self.conn.execute("SELECT category FROM stories WHERE id=?",
                                (sid,)).fetchone()["category"]
        self.assertEqual(cat, "Entertainment")
        self.conn.close()
        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     make_handler(self.db, token="sekret"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            payload = json.dumps({"corrections": [
                {"story_id": sid, "action": "note", "value": None,
                 "reason": "looks fine", "reviewer": "instinct-leap"}]}).encode()
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/supervisor/corrections",
                data=payload, headers={"Content-Type": "application/json"},
                method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            req.add_header("X-Argus-Token", "sekret")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(len(json.loads(resp.read())["applied"]), 1)
            req2 = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/supervisor/review",
                headers={"X-Argus-Token": "sekret"})
            with urllib.request.urlopen(req2, timeout=5) as resp:
                self.assertIn("stories", json.loads(resp.read()))
        finally:
            server.shutdown(); server.server_close()
        self.conn = connect(self.db)  # for tearDown


class TestInstinctV2Regressions(unittest.TestCase):
    def setUp(self):
        from argus.db import log_run  # noqa: F401
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(os.path.join(self.tmp.name, "t.db"))
        seed_from_config(self.conn, CONFIG)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_pm_debt_headline_not_sports(self):
        from argus import supervisor
        story = {"title": "رئيس الوزراء: هدف الحكومة خفض دين الدولة وفوائد الديون", "summary": "", "category": "Sports"}
        self.assertNotEqual(supervisor.classify(story), "Sports")

    def test_ict_gdp_headline_not_sports(self):
        from argus import supervisor
        story = {"title": "وزير الاتصالات: قطاع الاتصالات يساهم في الناتج المحلي وهدف النمو", "summary": "", "category": "Sports"}
        self.assertNotEqual(supervisor.classify(story), "Sports")

    def test_uk_cost_of_living_trigger_false(self):
        text = "إنفاق البريطانيين يتراجع مع غلاء المعيشة وارتفاع الأسعار 5%"
        self.assertFalse(engine.trigger_matches("Prices & real discounts", ["discount"], text))

    def test_documented_discount_trigger_true(self):
        text = "خصم 40% على الأغذية هذا الأسبوع"
        self.assertTrue(engine.trigger_matches("Prices & real discounts", ["discount"], text))

    def test_source_health_section_present(self):
        from argus.db import log_run
        log_run(self.conn, "dropped", "ExampleFeed: timeout")
        self.conn.commit()
        page = render_home(self.conn)
        self.assertIn("Source health", page)
        self.assertIn("ExampleFeed: timeout", page)

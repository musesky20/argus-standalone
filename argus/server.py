"""Local web dashboard using http.server only — no dependencies."""
import html
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import forecasts as fc, supervisor
from .db import briefing_stories, connect, is_stale, latest_briefing, reading_comparisons

CSS = """
body{font-family:system-ui,sans-serif;margin:0;background:#0f1420;color:#e8ecf4}
header{padding:20px 28px;background:#161e30}h1{margin:0;font-size:26px}
.sub{color:#9fb0cc}main{max-width:980px;margin:0 auto;padding:20px}
section{background:#182238;border:1px solid #263354;border-radius:12px;
padding:16px 20px;margin:16px 0}h2{margin-top:0;font-size:19px}
.story{border-top:1px solid #263354;padding:10px 0}.story:first-of-type{border:0}
.meta{color:#9fb0cc;font-size:13px}.why{color:#bcd3ff}
a{color:#8fc1ff}.prob{font-size:22px;font-weight:700;color:#ffd479}
table{width:100%;border-collapse:collapse}td,th{padding:6px 8px;text-align:left;
border-top:1px solid #263354}.tag{background:#263354;border-radius:8px;
padding:2px 8px;font-size:12px}
"""


def esc(value):
    return html.escape(str(value or ""))


LABELS = {
 "en": {"dir": "ltr", "lang": "en", "briefing": "Latest briefing",
        "why": "Our read", "connected": "How it connects",
        "stands": "Stands alone this cycle — no real link forced.",
        "forecasts": "Forecasts — probabilities, kept honest",
        "themes": "Theme memory", "watch": "Watchlist & triggers",
        "prices": "Prices & deals (sourced only)", "readings": "Dated readings",
        "stale": "STALE — last edition is over 3 hours old.",
        "edition": "Edition", "means": "What this means for you"},
 "ar": {"dir": "rtl", "lang": "ar", "briefing": "آخر نشرة",
        "why": "رؤيتنا إحنا", "connected": "بيتربط بإيه",
        "stands": "واقف لوحده الدورة دي — مش هنفرض ربط مش حقيقي.",
        "forecasts": "التوقعات — احتمالات بتتحاسب",
        "themes": "ذاكرة المواضيع", "watch": "قائمة المتابعة والتنبيهات",
        "prices": "الأسعار والعروض (بالمصادر بس)", "readings": "قراءات مؤرخة",
        "stale": "قديمة — آخر عدد عدى عليه أكتر من 3 ساعات.",
        "edition": "العدد", "means": "ده معناه إيه ليك"},
}


def render_home(conn, lang="en"):
    L = LABELS.get(lang, LABELS["en"])
    briefing = latest_briefing(conn)
    stories = briefing_stories(conn, briefing["id"]) if briefing else []
    themes = [dict(r) for r in conn.execute("SELECT * FROM themes ORDER BY title")]
    watch = [dict(r) for r in conn.execute("SELECT * FROM watchlist ORDER BY label")]
    triggers = [dict(r) for r in conn.execute(
        "SELECT * FROM trigger_events ORDER BY id DESC LIMIT 10")]
    open_fc = [dict(r) for r in conn.execute(
        "SELECT * FROM forecasts WHERE status='open' ORDER BY resolve_by, id")]
    calib = fc.calibration(conn)
    prices = [dict(r) for r in conn.execute(
        "SELECT * FROM price_observations ORDER BY product, country")]; dropped = [dict(r) for r in conn.execute("SELECT * FROM run_log WHERE kind IN ('dropped','failure','rejected') ORDER BY id DESC LIMIT 20")]

    parts = [f"<!doctype html><html lang='{L['lang']}' dir='{L['dir']}'><head>"
             f"<meta charset='utf-8'>"
             f"<title>Argus</title><style>{CSS}</style></head><body>",
             "<header><h1>👁️ Argus</h1><div class='sub'>Plain-English intelligence: "
             "what happened, why it matters, how it connects.</div></header><main>"]

    parts.append(f"<section><h2>{L['briefing']}</h2>")
    if is_stale(conn):
        parts.append(f"<p class='why'><strong>{L['stale']}</strong></p>")
    if briefing:
        parts.append(f"<p><strong>{esc(briefing['headline'])}</strong></p>"
                     f"<p>{esc(briefing['big_picture'])}</p>"
                     f"<p class='meta'>{L['edition']} {esc(briefing.get('edition') or briefing['id'])} · "
                     f"{esc(briefing['created_at'])} · {len(stories)} stories · "
                     f"supervisor: {esc(briefing.get('supervisor_mode') or 'rules')}"
                     f"{' (AI editor)' if briefing.get('supervisor_mode')=='ai' else ' (rules editor)'}</p>")
        for s in stories:
            conns = json.loads(s["connections"] or "[]")
            conn_html = "".join(
                f"<div class='meta'>{L['connected']}: {esc(c['title'])} "
                f"({esc(c['note'])})</div>" for c in conns) or \
                f"<div class='meta'>{L['stands']}</div>"
            parts.append(
                f"<div class='story'><span class='tag'>{esc(s['category'])}</span> "
                f"<a href='{esc(s['url'])}'>{esc(s['title'])}</a>"
                f"<div class='meta'>{esc(s['source'])} {esc(s['published'])}</div>"
                f"<div>{esc(s['summary'])}</div>"
                f"<div class='why'><strong>{L['why']}:</strong> "
                f"{esc(s['why_it_matters'])}</div>{conn_html}</div>")
        parts.append(f"<h3>{L['means']}</h3>"
                     f"<p>{esc(briefing['personal_impact'])}</p>")
    else:
        parts.append("<p>No briefing yet. Run <code>python -m argus fetch</code> "
                     "(or <code>--demo</code> offline).</p>")
    parts.append("</section>")

    parts.append(f"<section><h2>{L['forecasts']}</h2>")
    for f in open_fc:
        parts.append(
            f"<div class='story'><span class='prob'>{round(f['probability']*100)}%</span> "
            f"{esc(f['question'])}<div class='meta'>Base rate: "
            f"{esc(round(f['base_rate']*100) if f['base_rate'] is not None else '—')}% · "
            f"resolve by {esc(f['resolve_by'])} · {esc(f['resolution_criteria'])}</div>"
            f"<div>{esc(f['base_rate_note'])}</div>"
            f"<div class='meta'>What would change this: "
            f"{esc(f['what_would_change'])}</div></div>")
    parts.append(f"<p class='meta'>Calibration: {calib['open']} open, "
                 f"{calib['resolved']} resolved"
                 + (f", average Brier {calib['avg_brier']:.3f}" if calib['avg_brier'] is not None else "")
                 + f". {esc(calib['note'])}</p></section>")

    parts.append(f"<section><h2>{L['themes']}</h2><table>"
                 "<tr><th>Theme</th><th>Status</th><th>Intensity</th></tr>")
    for t in themes:
        parts.append(f"<tr><td>{esc(t['title'])}</td><td>{esc(t['status'])}</td>"
                     f"<td>{esc(t['intensity'])}/5</td></tr>")
    parts.append("</table></section>")

    parts.append(f"<section><h2>{L['watch']}</h2>")
    for w in watch:
        parts.append(f"<div class='story'><strong>{esc(w['label'])}</strong>"
                     f"<div class='meta'>{esc(w['trigger_rule'])}</div></div>")
    for tr in triggers:
        parts.append(f"<div class='story'>🔔 <strong>{esc(tr['watch_label'])}</strong>: "
                     f"{esc(tr['title'])}<div class='meta'>{esc(tr['fired_at'])}</div></div>")
    parts.append("</section>")

    parts.append(f"<section><h2>{L['prices']}</h2>")
    series = [r["series"] for r in conn.execute(
        "SELECT DISTINCT series FROM readings ORDER BY series")]
    if series:
        parts.append(f"<h3>{L['readings']}</h3><table><tr><th>Series</th>"
                     "<th>Latest</th><th>Previous</th><th>Month ago</th>"
                     "<th>Year ago</th><th>Source</th></tr>")
        for name in series:
            c = reading_comparisons(conn, name)
            def cell(r):
                return f"{r['value']} {esc(r['unit'])} ({r['reading_date']})" if r else "—"
            parts.append(f"<tr><td>{esc(name)}</td><td>{cell(c['latest'])}</td>"
                         f"<td>{cell(c['previous'])}</td><td>{cell(c['month_ago'])}</td>"
                         f"<td>{cell(c['year_ago'])}</td>"
                         f"<td>{esc(c['latest']['source'])}</td></tr>")
        parts.append("</table>")
    if prices:
        parts.append("<table><tr><th>Product</th><th>Country</th><th>Price</th>"
                     "<th>Source</th><th>Date</th></tr>")
        for p in prices:
            parts.append(f"<tr><td>{esc(p['product'])}</td><td>{esc(p['country'])}</td>"
                         f"<td>{esc(p['price'])} {esc(p['currency'])}</td>"
                         f"<td>{esc(p['source'])}</td><td>{esc(p['observed_on'])}</td></tr>")
        parts.append("</table>")
    else:
        parts.append("<p>No sourced price observations yet. Argus never invents "
                     "prices or discounts — add real observations with "
                     "<code>python -m argus add-price</code> and missing country "
                     "legs stay visibly missing.</p>")
    parts.append("</section><section><h2>Source health — dropped sources</h2>" + "".join(f"<div class='story'><span class='meta'>{esc(r['logged_at'])}</span> {esc(r['kind'])}: {esc(r['detail'])}</div>" for r in dropped) + "</section></main></body></html>")
    return "".join(parts)


def make_handler(db_path, token=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if token:
                given = (self.headers.get("X-Argus-Token") or
                         (self.headers.get("Authorization") or "")
                         .removeprefix("Bearer ").strip() or
                         urllib.parse.parse_qs(
                             urllib.parse.urlparse(self.path).query)
                         .get("token", [""])[0])
                if given != token:
                    body = b"Unauthorized: Argus token required."
                    self.send_response(401)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
            conn = connect(db_path)
            try:
                if self.path.startswith("/api/supervisor/review"):
                    body = json.dumps(supervisor.review_bundle(conn)).encode()
                    content_type = "application/json"
                elif self.path.startswith("/api/dashboard"):
                    briefing = latest_briefing(conn)
                    payload = {
                        "briefing": briefing,
                        "stories": briefing_stories(conn, briefing["id"]) if briefing else [],
                        "forecasts": [dict(r) for r in conn.execute(
                            "SELECT * FROM forecasts WHERE status='open'")],
                        "calibration": fc.calibration(conn),
                        "themes": [dict(r) for r in conn.execute("SELECT * FROM themes")],
                        "triggers": [dict(r) for r in conn.execute(
                            "SELECT * FROM trigger_events ORDER BY id DESC LIMIT 20")],
                        "stale": is_stale(conn),
                        "readings": {r["series"]: reading_comparisons(conn, r["series"])
                                     for r in conn.execute(
                                         "SELECT DISTINCT series FROM readings")},
                        "source_health": {"dropped": [dict(r) for r in conn.execute("SELECT * FROM run_log WHERE kind IN ('dropped','failure','rejected') ORDER BY id DESC LIMIT 20")]}, "run_log": [dict(r) for r in conn.execute(
                            "SELECT * FROM run_log ORDER BY id DESC LIMIT 20")],
                    }
                    body = json.dumps(payload).encode()
                    content_type = "application/json"
                else:
                    lang = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get(
                        "lang", ["en"])[0]
                    body = render_home(conn, lang).encode()
                    content_type = "text/html; charset=utf-8"
            finally:
                conn.close()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self.path.startswith("/api/supervisor/corrections"):
                self.send_response(404); self.end_headers(); return
            if not token:
                body = b"Corrections disabled: set ARGUS_TOKEN to enable external supervision."
                self.send_response(403)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            given = (self.headers.get("X-Argus-Token") or
                     (self.headers.get("Authorization") or "")
                     .removeprefix("Bearer ").strip())
            if given != token:
                body = b"Unauthorized: Argus token required."
                self.send_response(401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length).decode() or "{}")
            except ValueError:
                payload = {}
            conn = connect(db_path)
            try:
                applied = supervisor.apply_corrections(conn, payload)
            finally:
                conn.close()
            body = json.dumps({"applied": applied}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def serve(db_path="argus.db", host="127.0.0.1", port=8765, token=None):
    token = token or os.environ.get("ARGUS_TOKEN")
    if host not in LOCAL_HOSTS and not token:
        print("REFUSING TO START: binding a non-localhost address without "
              "an auth token would expose your profile and data. Set "
              "ARGUS_TOKEN (or pass --token) first.", file=sys.stderr)
        raise SystemExit(2)
    if not token:
        print("WARNING: no ARGUS_TOKEN set. Localhost-only is fine; do NOT "
              "expose this port without a token.", file=sys.stderr)
    server = ThreadingHTTPServer((host, port), make_handler(db_path, token))
    print(f"Argus dashboard at http://{host}:{port}  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

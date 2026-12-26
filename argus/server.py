"""Local web dashboard using http.server only — no dependencies."""
import html
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import forecasts as fc
from .db import briefing_stories, connect, latest_briefing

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


def render_home(conn):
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
        "SELECT * FROM price_observations ORDER BY product, country")]

    parts = [f"<!doctype html><html><head><meta charset='utf-8'>"
             f"<title>Argus</title><style>{CSS}</style></head><body>",
             "<header><h1>👁️ Argus</h1><div class='sub'>Plain-English intelligence: "
             "what happened, why it matters, how it connects.</div></header><main>"]

    parts.append("<section><h2>Latest briefing</h2>")
    if briefing:
        parts.append(f"<p><strong>{esc(briefing['headline'])}</strong></p>"
                     f"<p>{esc(briefing['big_picture'])}</p>"
                     f"<p class='meta'>{esc(briefing['created_at'])} · "
                     f"{len(stories)} stories</p>")
        for s in stories:
            conns = json.loads(s["connections"] or "[]")
            conn_html = "".join(
                f"<div class='meta'>Connected to: {esc(c['title'])} "
                f"({esc(c['note'])})</div>" for c in conns)
            parts.append(
                f"<div class='story'><span class='tag'>{esc(s['category'])}</span> "
                f"<a href='{esc(s['url'])}'>{esc(s['title'])}</a>"
                f"<div class='meta'>{esc(s['source'])} {esc(s['published'])}</div>"
                f"<div>{esc(s['summary'])}</div>"
                f"<div class='why'><strong>Why it matters:</strong> "
                f"{esc(s['why_it_matters'])}</div>{conn_html}</div>")
        parts.append(f"<h3>What this means for you</h3>"
                     f"<p>{esc(briefing['personal_impact'])}</p>")
    else:
        parts.append("<p>No briefing yet. Run <code>python -m argus fetch</code> "
                     "(or <code>--demo</code> offline).</p>")
    parts.append("</section>")

    parts.append("<section><h2>Forecasts — probabilities, kept honest</h2>")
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

    parts.append("<section><h2>Theme memory</h2><table>"
                 "<tr><th>Theme</th><th>Status</th><th>Intensity</th></tr>")
    for t in themes:
        parts.append(f"<tr><td>{esc(t['title'])}</td><td>{esc(t['status'])}</td>"
                     f"<td>{esc(t['intensity'])}/5</td></tr>")
    parts.append("</table></section>")

    parts.append("<section><h2>Watchlist &amp; triggers</h2>")
    for w in watch:
        parts.append(f"<div class='story'><strong>{esc(w['label'])}</strong>"
                     f"<div class='meta'>{esc(w['trigger_rule'])}</div></div>")
    for tr in triggers:
        parts.append(f"<div class='story'>🔔 <strong>{esc(tr['watch_label'])}</strong>: "
                     f"{esc(tr['title'])}<div class='meta'>{esc(tr['fired_at'])}</div></div>")
    parts.append("</section>")

    parts.append("<section><h2>Prices &amp; deals (sourced only)</h2>")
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
    parts.append("</section></main></body></html>")
    return "".join(parts)


def make_handler(db_path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            conn = connect(db_path)
            try:
                if self.path.startswith("/api/dashboard"):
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
                    }
                    body = json.dumps(payload).encode()
                    content_type = "application/json"
                else:
                    body = render_home(conn).encode()
                    content_type = "text/html; charset=utf-8"
            finally:
                conn.close()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def serve(db_path="argus.db", host="127.0.0.1", port=8765):
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"Argus dashboard at http://{host}:{port}  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

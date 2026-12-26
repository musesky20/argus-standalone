"""The refresh cycle: collect -> edit (dedupe/blocklist) -> analyse ->
publish an immutable numbered edition, update theme memory, fire genuine
triggers, record dated readings, append to the run log."""
import json
import re
from datetime import date

from . import analysis, feeds, supervisor
from .db import add_reading, is_stale, log_run, now_iso, seed_from_config


def _phrase_hit(phrase, text):
    phrase = phrase.lower()
    if re.search(r"[؀-ۿ]", phrase):
        return phrase in text
    return re.search(r"\b" + re.escape(phrase) + r"\b", text) is not None


def trigger_matches(label, keywords, text):
    """Word-boundary matching with context requirements. Two measured v1
    false positives must never fire again:
      - "sale of Meta smart glasses banned" -> Prices & real discounts
      - "Imperial Brands set to leave UK stock market" -> Stock indices
    """
    text = text.lower()
    label_l = label.lower()
    if "discount" in label_l or "prices" in label_l:
        if any(w in text for w in ["غلاء المعيشة", "cost of living", "cost-of-living", "إنفاق البريطانيين"]):
                        return False
                          
        return bool(re.search(r"(خصم|تخفيض|discount|price cut)[^0-9%]{0,20}\d+\s?[%٪]|\d+\s?[%٪][^0-9%]{0,20}(خصم|تخفيض|discount)", text))
         
    if "stock" in label_l or "index" in label_l or "indices" in label_l:
        has_market = any(_phrase_hit(w, text) for w in
                         ["stock market", "egx30", "egx 30", "egx70", "egx100",
                          "index", "indices", "بورصة", "البورصة", "مؤشر"])
        has_move = bool(re.search(r"\d+(\.\d+)?\s?%", text)) or any(
            _phrase_hit(w, text) for w in
            ["rose", "fell", "climbed", "dropped", "closed", "record",
             "points", "ارتفع", "انخفض", "أغلق", "نقطة"])
        title_part = text.split(" || ")[0]
        title_market = any(_phrase_hit(w, title_part) for w in
                           ["stock market", "egx30", "egx 30", "index",
                            "بورصة", "البورصة", "مؤشر"])
        return has_market and has_move and title_market
    return any(_phrase_hit(k, text) for k in keywords)


def _norm_title(title):
    return re.sub(r"[^a-z0-9؀-ۿ ]", "", title.lower()).strip()


READING_PATTERNS = [
    ("brent_usd", r"brent[^.]{0,40}\$\s?(\d+(?:\.\d+)?)", "USD"),
    ("egypt_inflation_pct", r"inflation[^.]{0,40}?(\d+(?:\.\d+)?)\s?%", "%"),
    ("cbe_rate_pct", r"(?:interest rate|key rate)[^.]{0,40}?(\d+(?:\.\d+)?)\s?%", "%"),
]


def _record_readings(conn, stories):
    n = 0
    for story in stories:
        text = (story["title"] + " " + (story.get("summary") or "")).lower()
        for series, pattern, unit in READING_PATTERNS:
            m = re.search(pattern, text)
            if m:
                add_reading(conn, series, date.today().isoformat(),
                            float(m.group(1)), unit,
                            story.get("source") or "feed", story.get("url", ""))
                n += 1
    return n


def run_cycle(conn, config, fetch=True, demo_stories=None):
    seed_from_config(conn, config)
    stories, errors, by_source = [], [], {}
    if demo_stories is not None:
        stories = list(demo_stories)
    elif fetch:
        from concurrent.futures import ThreadPoolExecutor
        sources = config.get("sources") or config.get("feeds", [])
        blocklist = {b.lower() for b in config.get("source_blocklist", [])}
        active = []
        for s in sources:
            if (s.get("name") or "").lower() in blocklist:
                log_run(conn, "rejected", f"{s.get('name')}: on source blocklist")
            else:
                active.append(s)
        if config.get("gdelt", {}).get("enabled"):
            active.append({"name": "GDELT", "kind": "gdelt",
                           "query": config["gdelt"].get("query", "Egypt economy"),
                           "category": "Other / General"})
        if active:
            with ThreadPoolExecutor(max_workers=min(4, len(active))) as pool:
                for src, (got, err) in zip(active, pool.map(feeds.fetch_source, active)):
                    by_source[src.get("name", "?")] = len(got)
                    stories.extend(got)
                    if err:
                        errors.append(err)
                        log_run(conn, "dropped", err)
        if not stories:
            # Total collection failure: publish nothing, mark stale, log it.
            log_run(conn, "failure",
                    "Total collection failure; nothing published. " +
                    "; ".join(errors[:5]))
            conn.commit()
            return {"briefing_id": None, "edition": None, "stories": 0,
                    "triggers_fired": [], "theme_hits": {}, "errors": errors,
                    "by_source": by_source, "stale": is_stale(conn),
                    "published": False}

    # Edit: dedupe within cycle and against everything already carried —
    # never a second version of the same story.
    carried = {_norm_title(r["title"]) for r in
               conn.execute("SELECT title FROM stories")}
    seen, unique, rejected = set(), [], 0
    for story in stories:
        key = story.get("url") or _norm_title(story["title"])
        if key in seen or _norm_title(story["title"]) in carried:
            rejected += 1
            continue
        seen.add(key)
        story["category"] = feeds.categorise(story)
        unique.append(story)
    # Round-robin across sources so one prolific homepage cannot fill
    # the whole edition; cap 32.
    by_src = {}
    for st in unique:
        by_src.setdefault(st.get("source", ""), []).append(st)
    interleaved = []
    while len(interleaved) < 32 and any(by_src.values()):
        for src in list(by_src):
            if by_src[src] and len(interleaved) < 32:
                interleaved.append(by_src[src].pop(0))
    unique = interleaved
    # Supervisor/editor pass: reclassify, dedupe, drop old, write analysis.
    unique, corrections = supervisor.edit_cycle(conn, unique, config)

    headline = unique[0]["title"] if unique else "No new stories this cycle"
    cats = {}
    for s in unique:
        cats[s["category"]] = cats.get(s["category"], 0) + 1
    big_picture = (
        f"{len(unique)} stories across {len(cats)} sections. Top story: {headline}"
        if unique else "Little changed: no genuinely new stories this cycle.")
    cur = conn.execute(
        "INSERT INTO briefings(created_at, headline, big_picture, personal_impact)"
        " VALUES (?,?,?,?)",
        (now_iso(), headline, big_picture, analysis.personal_impact(unique, config)))
    conn.execute("UPDATE briefings SET supervisor_mode=? WHERE id=?",
                 (supervisor.mode(config), cur.lastrowid))
    briefing_id = cur.lastrowid
    conn.execute("UPDATE briefings SET edition=? WHERE id=?",
                 (briefing_id, briefing_id))  # immutable numbered edition
    for story in unique:
        conn.execute(
            """INSERT OR IGNORE INTO stories(briefing_id, title, summary, url, source,
               category, published, why_it_matters, connections)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (briefing_id, story["title"], story.get("summary", ""),
             story.get("url", ""), story.get("source", ""), story["category"],
             story.get("published", ""), story["why_it_matters"],
             json.dumps(story["connections"])))
    log_run(conn, "added",
            f"Edition {briefing_id}: {len(unique)} stories {cats}; "
            f"{rejected} duplicates rejected", edition=briefing_id)
    readings = _record_readings(conn, unique)

    theme_hits = {}
    for theme in conn.execute("SELECT * FROM themes").fetchall():
        keywords = json.loads(theme["keywords"] or "[]")
        hits = [s for s in unique if any(
            _phrase_hit(k, (s["title"] + " " + s.get("summary", "")).lower())
            for k in keywords)]
        theme_hits[theme["slug"]] = len(hits)
        for story in hits[:3]:
            conn.execute(
                "INSERT INTO theme_events(theme_slug, happened_at, title, note)"
                " VALUES (?,?,?,?)",
                (theme["slug"], now_iso(), story["title"],
                 f"Seen in edition {briefing_id} via {story.get('source', 'feed')}"))
        status = "heating up" if len(hits) >= 3 else "steady" if hits else "cooling"
        conn.execute("UPDATE themes SET status=?, intensity=?, updated_at=?"
                     " WHERE slug=?",
                     (status, max(1, min(5, 1 + len(hits))), now_iso(), theme["slug"]))

    fired = []
    for item in conn.execute("SELECT * FROM watchlist WHERE enabled=1").fetchall():
        keywords = json.loads(item["keywords"] or "[]")
        for story in unique:
            if trigger_matches(item["label"], keywords,
                               story["title"] + " || " + story.get("summary", "")) \
                    and supervisor.validate_trigger(item["label"], story, config):
                conn.execute(
                    "INSERT INTO trigger_events(watch_label, fired_at, title,"
                    " source_url, why_it_matters) VALUES (?,?,?,?,?)",
                    (item["label"], now_iso(), story["title"], story.get("url", ""),
                     story["why_it_matters"]))
                fired.append({"watch": item["label"], "title": story["title"]})
                break
    conn.commit()
    return {"briefing_id": briefing_id, "edition": briefing_id,
            "stories": len(unique), "by_category": cats, "by_source": by_source,
            "triggers_fired": fired, "theme_hits": theme_hits,
            "errors": errors, "rejected_duplicates": rejected,
            "readings_recorded": readings, "stale": False, "published": True,
            "supervisor_mode": supervisor.mode(config),
            "supervisor_corrections": corrections}


DEMO_STORIES = [
    {"title": "DEMO: Central bank holds interest rate at 20% as inflation stays at 14.3%",
     "summary": "Demo story for offline testing. Borrowing costs stay high.",
     "url": "https://example.invalid/demo-1", "source": "Demo",
     "category": "Finance & Markets", "published": ""},
    {"title": "DEMO: Brent oil price rises to $92 as tanker shipping risk grows in Hormuz strait",
     "summary": "Demo story for offline testing. Energy import bills may rise.",
     "url": "https://example.invalid/demo-2", "source": "Demo",
     "category": "Geopolitics", "published": ""},
    {"title": "DEMO: Company announces expansion financing and capital raise",
     "summary": "Demo story for offline testing. A firm needs funds to expand.",
     "url": "https://example.invalid/demo-3", "source": "Demo",
     "category": "Finance & Markets", "published": ""},
]

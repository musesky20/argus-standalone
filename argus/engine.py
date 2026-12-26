"""The refresh cycle: fetch -> categorise -> analyse -> store briefing,
update theme memory, fire genuine watchlist triggers."""
import json

from . import analysis, feeds
from .db import now_iso, seed_from_config


def _matches(text, keywords):
    text = text.lower()
    return [k for k in keywords if k.lower() in text]


def run_cycle(conn, config, fetch=True, demo_stories=None):
    """One Argus cycle. Returns a summary dict. With fetch=False and
    demo_stories given, runs fully offline (used by tests and --demo)."""
    seed_from_config(conn, config)
    stories, errors = [], []
    if demo_stories is not None:
        stories = list(demo_stories)
    elif fetch:
        # Fetch feeds in parallel so one slow feed cannot stall the cycle.
        from concurrent.futures import ThreadPoolExecutor
        feed_list = config.get("feeds", [])
        if feed_list:
            with ThreadPoolExecutor(max_workers=min(8, len(feed_list))) as pool:
                for got, err in pool.map(feeds.fetch_feed, feed_list):
                    stories.extend(got)
                    if err:
                        errors.append(err)
    # De-duplicate by URL/title, categorise, analyse.
    seen, unique = set(), []
    for story in stories:
        key = story.get("url") or story["title"]
        if key in seen:
            continue
        seen.add(key)
        story["category"] = feeds.categorise(story)
        unique.append(story)
    for story in unique:
        story["why_it_matters"] = analysis.why_it_matters(story, config)
        story["connections"] = analysis.connections(story, unique)

    headline = unique[0]["title"] if unique else "No new stories this cycle"
    big_picture = (
        f"{len(unique)} stories across "
        f"{len({s['category'] for s in unique})} sections. "
        "Top story: " + headline
    ) if unique else "No stories were fetched this cycle; check feed errors."
    cur = conn.execute(
        "INSERT INTO briefings(created_at, headline, big_picture, personal_impact)"
        " VALUES (?,?,?,?)",
        (now_iso(), headline, big_picture, analysis.personal_impact(unique, config)),
    )
    briefing_id = cur.lastrowid
    for story in unique:
        conn.execute(
            """INSERT OR IGNORE INTO stories(briefing_id, title, summary, url, source,
               category, published, why_it_matters, connections)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (briefing_id, story["title"], story.get("summary", ""), story.get("url", ""),
             story.get("source", ""), story["category"], story.get("published", ""),
             story["why_it_matters"], json.dumps(story["connections"])),
        )

    # Theme memory: record turning points, set status/intensity from recent hits.
    theme_hits = {}
    for theme in conn.execute("SELECT * FROM themes").fetchall():
        keywords = json.loads(theme["keywords"] or "[]")
        hits = [s for s in unique
                if _matches(s["title"] + " " + s.get("summary", ""), keywords)]
        theme_hits[theme["slug"]] = len(hits)
        for story in hits[:3]:
            conn.execute(
                "INSERT INTO theme_events(theme_slug, happened_at, title, note) VALUES (?,?,?,?)",
                (theme["slug"], now_iso(), story["title"], "Seen in briefing "
                 f"#{briefing_id} via {story.get('source', 'feed')}"),
            )
        status = "heating up" if len(hits) >= 3 else "steady" if hits else "cooling"
        conn.execute(
            "UPDATE themes SET status=?, intensity=?, updated_at=? WHERE slug=?",
            (status, max(1, min(5, 1 + len(hits))), now_iso(), theme["slug"]),
        )

    # Watchlist triggers: fire only on keyword matches in real stories.
    fired = []
    for item in conn.execute("SELECT * FROM watchlist WHERE enabled=1").fetchall():
        keywords = json.loads(item["keywords"] or "[]")
        for story in unique:
            if _matches(story["title"] + " " + story.get("summary", ""), keywords):
                conn.execute(
                    "INSERT INTO trigger_events(watch_label, fired_at, title, source_url, why_it_matters)"
                    " VALUES (?,?,?,?,?)",
                    (item["label"], now_iso(), story["title"], story.get("url", ""),
                     story["why_it_matters"]),
                )
                fired.append({"watch": item["label"], "title": story["title"]})
                break  # one trigger per watch item per cycle
    conn.commit()
    return {"briefing_id": briefing_id, "stories": len(unique),
            "triggers_fired": fired, "theme_hits": theme_hits, "errors": errors}


DEMO_STORIES = [
    {"title": "DEMO: Central bank holds interest rate as inflation stays high",
     "summary": "Demo story for offline testing. Borrowing costs stay high.",
     "url": "https://example.invalid/demo-1", "source": "Demo",
     "category": "Finance & Markets", "published": ""},
    {"title": "DEMO: Oil price rises as tanker shipping risk grows in strait",
     "summary": "Demo story for offline testing. Energy import bills may rise.",
     "url": "https://example.invalid/demo-2", "source": "Demo",
     "category": "Geopolitics", "published": ""},
    {"title": "DEMO: Company announces expansion financing and capital raise",
     "summary": "Demo story for offline testing. A firm needs funds to expand.",
     "url": "https://example.invalid/demo-3", "source": "Demo",
     "category": "Finance & Markets", "published": ""},
]

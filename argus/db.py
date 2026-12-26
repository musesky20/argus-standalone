"""SQLite storage for Argus: briefings, stories, themes, watchlist,
triggers, forecasts and sourced price observations."""
import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS briefings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    headline TEXT NOT NULL,
    big_picture TEXT DEFAULT '',
    personal_impact TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    briefing_id INTEGER REFERENCES briefings(id),
    title TEXT NOT NULL,
    summary TEXT DEFAULT '',
    url TEXT DEFAULT '',
    source TEXT DEFAULT '',
    category TEXT DEFAULT 'Geopolitics',
    published TEXT DEFAULT '',
    why_it_matters TEXT DEFAULT '',
    connections TEXT DEFAULT '[]',
    UNIQUE(url, title)
);
CREATE TABLE IF NOT EXISTS themes (
    slug TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    keywords TEXT DEFAULT '[]',
    status TEXT DEFAULT 'steady',
    intensity INTEGER DEFAULT 1,
    updated_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS theme_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    theme_slug TEXT NOT NULL,
    happened_at TEXT NOT NULL,
    title TEXT NOT NULL,
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT UNIQUE NOT NULL,
    keywords TEXT DEFAULT '[]',
    trigger_rule TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS trigger_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    watch_label TEXT NOT NULL,
    fired_at TEXT NOT NULL,
    title TEXT NOT NULL,
    source_url TEXT DEFAULT '',
    why_it_matters TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS forecasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT UNIQUE NOT NULL,
    probability REAL NOT NULL,
    base_rate REAL,
    base_rate_note TEXT DEFAULT '',
    drivers_for TEXT DEFAULT '[]',
    drivers_against TEXT DEFAULT '[]',
    what_would_change TEXT DEFAULT '',
    resolve_by TEXT DEFAULT '',
    resolution_criteria TEXT DEFAULT '',
    status TEXT DEFAULT 'open',
    outcome INTEGER,
    brier REAL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS forecast_updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    forecast_id INTEGER NOT NULL REFERENCES forecasts(id),
    updated_at TEXT NOT NULL,
    old_probability REAL NOT NULL,
    new_probability REAL NOT NULL,
    evidence TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS price_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product TEXT NOT NULL,
    country TEXT NOT NULL,
    price REAL NOT NULL,
    currency TEXT NOT NULL,
    source TEXT NOT NULL,
    observed_on TEXT NOT NULL,
    note TEXT DEFAULT ''
);
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path="argus.db"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def seed_from_config(conn, config):
    """Insert watchlist items and themes from config (idempotent)."""
    for item in config.get("watchlist", []):
        conn.execute(
            "INSERT OR IGNORE INTO watchlist(label, keywords, trigger_rule) VALUES (?,?,?)",
            (item["label"], json.dumps(item.get("keywords", [])), item.get("trigger_rule", "")),
        )
    for theme in config.get("themes", []):
        conn.execute(
            "INSERT OR IGNORE INTO themes(slug, title, keywords, updated_at) VALUES (?,?,?,?)",
            (theme["slug"], theme["title"], json.dumps(theme.get("keywords", [])), now_iso()),
        )
    conn.commit()


def latest_briefing(conn):
    row = conn.execute("SELECT * FROM briefings ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def briefing_stories(conn, briefing_id):
    rows = conn.execute(
        "SELECT * FROM stories WHERE briefing_id=? ORDER BY id", (briefing_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def export_all(conn):
    """Full JSON-serialisable backup of every table."""
    tables = ["briefings", "stories", "themes", "theme_events", "watchlist",
              "trigger_events", "forecasts", "forecast_updates", "price_observations"]
    return {
        "exported_at": now_iso(),
        "tables": {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables},
    }

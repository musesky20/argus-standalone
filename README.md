# 👁️ Argus — standalone

A portable, self-owned copy of Argus: a geopolitical/financial intelligence
dashboard that turns news into plain English — what happened, why it matters,
and how events connect — with a watchlist, theme memory, and structured
probabilistic forecasts that keep score.

**Standard library only.** No pip installs, no build step. If you have
Python 3.10+, you can run it anywhere: your laptop, a VPS, a Raspberry Pi.

> This repository ships **no personal data**. Your profile, holdings,
> companies and keys live only in your local `config.json` / database,
> which are git-ignored.

## Quick start

```bash
git clone <your-repo-url> argus-standalone
cd argus-standalone
cp config.example.json config.json   # edit feeds, watchlist, themes, profile
python -m argus init                 # create argus.db, seed examples
python -m argus fetch                # one live news cycle from free RSS feeds
python -m argus serve                # dashboard at http://127.0.0.1:8765
```

Offline demo (no network needed):

```bash
python -m argus init
python -m argus fetch --demo
python -m argus serve
```

## What it does

- **Briefings** — fetches free RSS feeds (BBC, Al Jazeera, NYT, Egypt
  Independent by default; edit in `config.json`), categorises stories
  (Egypt / Finance & Markets / Geopolitics / Weather & Disasters /
  Banking & CBE), and writes a plain-English **"Why it matters"** line plus
  **connections** to related stories in the same briefing.
- **Watchlist & triggers** — keyword watch items with trigger rules; a
  trigger fires only when a real story matches, once per item per cycle.
- **Theme memory** — each theme keeps a timeline of turning points and a
  heating-up / steady / cooling status with intensity 1–5.
- **Forecasts** — resolvable questions with base rates, drivers for/against,
  "what would change this number", small **Bayesian updates** as evidence
  arrives, and **Brier-score calibration** once they resolve. Probabilities
  are capped away from 0% and 100%: no fake certainty.
- **Personal impact** — a "What this means for you" section driven by the
  profile in your local config (role, sectors, focus companies). It is
  honest when nothing touches you, and it is never investment advice.
- **Prices & deals (sourced only)** — record real price observations
  (e.g. Egypt vs China vs USA) with source and date. Argus never invents a
  price or a discount; missing country legs stay visibly missing.
- **Backup** — `python -m argus backup` exports every table to JSON.

## Commands

```bash
python -m argus init
python -m argus fetch [--demo]
python -m argus serve [--host 0.0.0.0] [--port 8765]
python -m argus forecasts
python -m argus update-forecast ID LIKELIHOOD_RATIO "evidence that moved it"
python -m argus resolve ID yes|no
python -m argus add-price "Product" Egypt 123 EGP "Source name" 2026-12-26
python -m argus backup [path.json]
```

JSON API: `GET /api/dashboard` returns the latest briefing, stories,
forecasts, calibration, themes and triggers.

## Optional: LLM analysis

Without a key, analysis uses a transparent keyword template and degrades
gracefully — everything still runs. To use an LLM for richer plain-English
analysis, set an OpenAI-compatible key:

```bash
export ARGUS_LLM_API_KEY="sk-..."        # never commit this
# optional: point llm.base_url / llm.model in config.json at any
# OpenAI-compatible endpoint
python -m argus fetch
```

The key is read from the environment variable named in
`config.json → llm.api_key_env`. It is never stored in the database or repo.

## Run it every 2 hours

Argus itself is one cycle per `fetch`. Schedule it with cron, e.g.:

```cron
0 */2 * * * cd /path/to/argus-standalone && python3 -m argus fetch >> argus.log 2>&1
```

Keep `python -m argus serve` running (or behind your own reverse proxy) for
the dashboard. The server binds to `127.0.0.1` by default; only expose it
publicly behind authentication you control — it contains your profile.

## Configuration

`config.json` (copy from `config.example.json`):

| Key | Meaning |
|---|---|
| `database` | SQLite file path |
| `feeds` | RSS feeds: name, url, default category |
| `watchlist` | label, keywords, trigger rule |
| `themes` | slug, title, keywords for theme memory |
| `profile` | role, sectors, focus companies, notes (personal impact) |
| `llm` | env var name for the key, base URL, model |

## Tests

```bash
python -m unittest discover -s tests -v
```

Covers Brier/Bayesian math, RSS parsing, a full offline demo cycle
(briefing + triggers + themes), forecast lifecycle, backup export, and
serving the dashboard homepage + JSON API.

## Layout

```
argus/
  cli.py        commands
  engine.py     one refresh cycle: fetch → analyse → store → triggers
  feeds.py      RSS fetching/parsing, categorisation
  analysis.py   plain-English why-it-matters, connections, personal impact
  forecasts.py  base rates, Bayesian updates, Brier scoring, calibration
  db.py         SQLite schema + backup export
  server.py     local dashboard (http.server) + /api/dashboard
tests/test_argus.py
config.example.json
```

## Honesty rules built in

- No invented prices, discounts, numbers or quotes.
- Forecasts start rough and earn accuracy by being scored.
- Analysis without an LLM is labelled by its method (keyword template).
- Personal-impact output is context, never a bank decision or investment advice.

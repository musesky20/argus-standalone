# 👁️ Argus — standalone (v2)

A portable, self-owned intelligence dashboard: Egyptian + global news turned
into plain language — what happened, **our read** on why it matters (labelled
as view/expectation, never confirmed fact), and how events connect — with a
watchlist, theme memory, and structured probabilistic forecasts that keep
score. **Standard library only** (Python 3.10+), no personal data ships with
the code; your profile/keys live in local `config.json` / database (git-ignored).

## Quick start

```bash
cp config.example.json config.json   # edit sources, watchlist, profile
python -m argus init
python -m argus fetch                # one live cycle (or --demo offline)
python -m argus serve                # http://127.0.0.1:8765  (?lang=ar for Arabic RTL)
```

## What's new in v2

- **Egyptian financial press**: Al Mal, Alborsaanews, Hapi Journal, Amwal Al
  Ghad, Enterprise, Bnok24, Arab Finance, Daily News Egypt, Egypt Today,
  Ahram — RSS where it exists, homepage fallback where it doesn't — plus BBC /
  Al Jazeera context and optional **GDELT** discovery. Every source in config
  carries name, URL, what it's used for, and its failure behavior: **one
  retry, then drop, log it, cycle continues**. Total failure publishes
  nothing and marks the edition **stale** (>3h banner).
- **Arabic + RTL**: `?lang=ar` dashboard, Arabic labels, Western digits kept.
- **Honest analysis**: no repeated template sentence. Without an LLM, each
  "Our read (رؤيتنا)" is built from that story's entities/numbers/sector;
  connections only on a real shared entity/theme, otherwise it says the
  story stands alone.
- **Classification**: scored with thresholds and Arabic keywords; sections
  include Egypt, Banking & CBE, Finance & Markets, Geopolitics, Weather,
  Entertainment, Sports, Health, Technology — and **Other / General**.
  Nothing defaults to Geopolitics.
- **Triggers with context**: word-boundary matching plus semantic rules —
  "sale" alone never fires discounts (needs a real offer with a % size);
  stock-index triggers need index context *and* a move.
- **Honesty layer**: append-only **run log** (added/dropped/rejected + why),
  **dated readings** table (series, date, value, source, URL; previous /
  month-ago / year-ago comparisons computed from stored readings only),
  immutable numbered **editions**, source **blocklist**, dedupe (never a
  second version of a story), stale flag.
- **Server auth**: set `ARGUS_TOKEN` (or `--token`). Required when binding
  non-localhost — the server refuses to start exposed without one, and warns
  loudly otherwise. Send it as `X-Argus-Token` or `Authorization: Bearer`.

## The supervisor (editor layer)

Every cycle passes through an editor — a copy of the supervising analyst
inside Argus — that re-classifies stories into proper sections, validates
triggers semantically and kills false positives, merges near-duplicates,
drops recycled/old items, writes the varied story-specific "Our read", and
**logs every correction** in the run log. The dashboard labels which mode ran:

- **AI editor**: set `ARGUS_LLM_API_KEY` (any OpenAI-compatible endpoint via
  `llm.base_url` / `llm.model` in config). The supervisor uses the model with
  structured prompts for classification, trigger validation and analysis.
- **Rules editor** (default, no key): the same jobs done transparently by
  rules. Everything still runs offline-capable.

## External supervision (Instinct)

An outside reviewer — Instinct, another AI, or a human — can supervise each
edition without touching the code:

```bash
python -m argus review-export review.json     # audit bundle for GitHub review
python -m argus apply-corrections fixes.json  # apply returned corrections
```

Or over HTTP (token-protected):

- `GET /api/supervisor/review` — latest edition, stories with
  classifications, triggers fired, supervisor corrections, run log (JSON).
- `POST /api/supervisor/corrections` — body:
  `{"corrections":[{"story_id":12,"action":"reclassify|drop|merge|kill_trigger|note","value":"Entertainment","reason":"...","reviewer":"instinct-leap"}]}`
  Corrections are applied and logged with reviewer + reason. Without a token
  configured, POST is disabled (403); with a wrong token, 401.

Internal and external supervision compose: the internal editor fixes what it
can each cycle; the external reviewer audits and corrects what remains.

## Commands

```bash
python -m argus init
python -m argus fetch [--demo]
python -m argus serve [--host H] [--port P] [--token T]
python -m argus forecasts
python -m argus update-forecast ID LIKELIHOOD_RATIO "evidence"
python -m argus resolve ID yes|no
python -m argus add-price "Product" Egypt 123 EGP "Source" 2026-12-26
python -m argus add-reading brent_usd 2026-12-26 92 USD "Wire name" [URL]
python -m argus readings
python -m argus review-export [path.json]
python -m argus apply-corrections file.json
python -m argus backup [path.json]
```

JSON API: `GET /api/dashboard`, `GET /api/supervisor/review`.

## Sources (default config)

| Source | Used for | On failure |
|---|---|---|
| Al Mal | Fiscal detail, CBE/banking, EGX, ministry statements | 1 retry → drop + log |
| Alborsaanews | Exchange data, flows, company news | 1 retry → drop + log |
| Hapi Journal | Tax, customs, fiscal policy | 1 retry → drop + log |
| Amwal Al Ghad | EGX closes, market summaries | 1 retry → drop + log |
| Enterprise | English digest: funding, deals, macro | 1 retry → drop + log |
| Bnok24 | Banking sector, CBE circulars | 1 retry → drop + log |
| Arab Finance | Company/market news (English) | 1 retry → drop + log |
| Daily News Egypt / Egypt Today / Ahram | State confirmation (English) | 1 retry → drop + log |
| BBC World/Business, Al Jazeera | Global/regional context | 1 retry → drop + log |
| GDELT DOC 2.0 (optional) | Broad discovery; times out often | Cycle runs without it |

Note: some outlets block datacenter IPs (403) — they are logged and dropped,
never replaced with a guess. From a home connection they usually work.

## Forecasts, themes, prices

Resolvable questions with base rates, drivers, "what would change this",
small Bayesian updates, Brier-score calibration. Theme memory with
heating/steady/cooling status. Sourced-only price observations (Egypt vs
China vs USA legs stay visibly missing when absent). Personal-impact section
from your local profile — context, never investment advice.

## Schedule it

```cron
0 */2 * * * cd /path/to/argus-standalone && python3 -m argus fetch >> argus.log 2>&1
```

## Tests

```bash
python -m unittest discover -s tests -v   # 23 tests, offline
```

Covers forecast math, classification (incl. entertainment ≠ geopolitics),
trigger false positives from the v1 review, varied-analysis ratio, supervisor
merge/drop/log, external corrections + POST auth, readings comparisons,
total-failure behavior, Arabic RTL, and serving. Includes Instinct v2 review fixes: Source health section + source_health API for dropped sources, economy guard so Arabic هدف (target) headlines are not Sports, and documented-offer discount trigger.

## Honesty rules built in

No invented prices, discounts, numbers or quotes. Facts carry sources;
analysis is labelled "Our read". Forecasts earn accuracy by being scored.

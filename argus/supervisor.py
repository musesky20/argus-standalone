"""The supervisor/editor layer — "a copy of Sky inside Argus".

Every cycle passes through an editor that re-classifies stories into proper
sections, kills false-positive triggers, merges near-duplicates, drops
recycled/old items, and writes the "Our read" analysis. With an LLM key
(ARGUS_LLM_API_KEY) it uses the model with structured prompts; without one,
a transparent rules-based editor does the same jobs. Every correction is
logged in the append-only run log. The dashboard labels which mode ran.

External supervision: any outside reviewer (Instinct, another AI, a human)
can audit an edition via GET /api/supervisor/review or `review-export`,
and send structured corrections back via POST /api/supervisor/corrections
(token-protected) or `apply-corrections file.json`.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import analysis, feeds
from .db import log_run

SECTIONS = {
    "Entertainment": ["film", "movie", "series", "tv show", "actor", "actress",
                      "singer", "album", "concert", "celebrity", "harry potter",
                      "netflix", "فيلم", "مسلسل", "ممثل", "مطرب", "حفلة",
                      "سينما", "أغنية"],
    "Sports": ["football", "match", "league", "cup", "goal", "player",
               "olympic", "tennis", "squash champion", "كرة", "مباراة",
               "الدوري", "لاعب", "منتخب", "بطولة", "كأس", "الأهلي", "الزمالك", "هدف الفوز", "أهداف المباراة"],
    "Health": ["hospital", "vaccine", "disease", "doctor", "cancer",
               "مستشفى", "لقاح", "مرض", "دواء", "الأدوية"],
    "Technology": ["ai", "chip", "software", "app", "smartphone", "robot",
                   "ذكاء اصطناعي", "تكنولوجيا", "هاتف"],
}
ALL_SECTIONS = list(feeds.CATEGORY_KEYWORDS) + list(SECTIONS) + ["Other / General"]


def mode(config):
    return "ai" if analysis.llm_available(config or {}) else "rules"


def classify(story, config=None):
    if mode(config) == "ai":
        text = analysis._llm_complete(config,
            "Classify this news story into exactly one section from: " +
            ", ".join(ALL_SECTIONS) + ". Reply with the section name only.\n"
            f"Headline: {story['title']}\nSummary: {story.get('summary','')}")
        if text and text.strip() in ALL_SECTIONS:
            return text.strip()
    title, summary = story["title"].lower(), (story.get("summary") or "").lower()
    _econ = ["دين", "ديون", "فوائد", "إيرادات", "الناتج المحلي", "gdp", "debt interest", "revenue", "قطاع الاتصالات", "وزير الاتصالات", "رئيس الوزراء", "موازنة", "تضخم"]
    if any(w in title + " " + summary for w in _econ): return feeds.categorise(story) if feeds.categorise(story) != "Sports" else "Egypt"
    base, best, best_score = feeds.categorise(story), feeds.categorise(story), 0
    for section, words in SECTIONS.items():
        score = sum(2 for w in words if feeds._hit(w, title)) + \
            sum(1 for w in words if feeds._hit(w, summary))
        if score > best_score:
            best, best_score = section, score
    return best if best_score >= 2 else base


def _tokens(title):
    stop = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "with",
            "after", "over", "says", "will", "new", "from", "في", "من", "إلى"}
    return {w for w in re.findall(r"[a-z0-9؀-ۿ]+", title.lower())
            if w not in stop and len(w) > 2}


def _parse_date(value):
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def validate_trigger(label, story, config=None):
    """Semantic check: would a human editor let this trigger fire?"""
    text = (story["title"] + " " + (story.get("summary") or "")).lower()
    if mode(config) == "ai":
        verdict = analysis._llm_complete(config,
            f"A watchlist trigger '{label}' matched this story. Answer YES "
            "only if the story genuinely is what the trigger is for (a real "
            "discount offer, a real index move, a real rate decision...), "
            "NO if it is a false positive (e.g. the word 'sale' in a story "
            "about a product being banned). Reply YES or NO only.\n"
            f"Headline: {story['title']}\nSummary: {story.get('summary','')}")
        if verdict:
            return verdict.strip().upper().startswith("YES")
    # Rules editor: prohibition/negative contexts kill offer-like triggers.
    if any(w in text for w in ["banned", "ban on", "prohibit", "حظر", "منع"]):
        if "discount" in label.lower() or "prices" in label.lower():
            return False
    if "discount" in label.lower() or "prices" in label.lower():
        if any(w in text for w in ["غلاء المعيشة", "cost of living", "cost-of-living", "إنفاق"]): return False
        return bool(re.search(r"(خصم|تخفيض|discount)[^0-9%]{0,20}\d+\s?[%٪]|\d+\s?[%٪][^0-9%]{0,20}(خصم|تخفيض|discount)", text))
    return True


def edit_cycle(conn, stories, config, edition=None):
    """Editor pass. Returns (kept_stories, corrections[list of str])."""
    corrections = []
    max_age = timedelta(days=(config or {}).get("max_story_age_days", 2))
    now = datetime.now(timezone.utc)
    kept = []
    for story in stories:
        published = _parse_date(story.get("published"))
        if published and now - published > max_age:
            corrections.append(
                f"dropped recycled/old item ({story.get('published')}): "
                f"{story['title'][:80]}")
            continue
        new_cat = classify(story, config)
        if new_cat != story.get("category"):
            corrections.append(
                f"reclassified '{story['title'][:60]}' "
                f"{story.get('category')} -> {new_cat}")
            story["category"] = new_cat
        kept.append(story)
    # Near-duplicate merge (token Jaccard >= 0.7).
    merged, seen_tokens = [], []
    for story in kept:
        toks = _tokens(story["title"])
        dup = None
        for prev_toks, prev in seen_tokens:
            union = toks | prev_toks
            if len(toks) >= 4 and len(prev_toks) >= 4 and union and \
                    len(toks & prev_toks) / len(union) >= 0.7:
                dup = prev
                break
        if dup:
            corrections.append(
                f"merged near-duplicate '{story['title'][:60]}' into "
                f"'{dup['title'][:60]}'")
            continue
        seen_tokens.append((toks, story))
        merged.append(story)
    for story in merged:
        story["why_it_matters"] = analysis.why_it_matters(story, config)
        story["connections"] = analysis.connections(story, merged)
    for note in corrections:
        log_run(conn, "supervisor", f"[{mode(config)}] {note}", edition=edition)
    return merged, corrections


# --- External supervision contract -------------------------------------------
def review_bundle(conn):
    from .db import briefing_stories, is_stale, latest_briefing
    briefing = latest_briefing(conn)
    return {
        "contract": "argus-supervisor-review/v1",
        "instructions": ("Audit this edition. Send corrections as "
                         "{corrections:[{story_id, action: reclassify|drop|"
                         "merge|kill_trigger|note, value, reason, reviewer}]} "
                         "to POST /api/supervisor/corrections (token) or "
                         "`python -m argus apply-corrections file.json`."),
        "edition": briefing,
        "stale": is_stale(conn),
        "stories": briefing_stories(conn, briefing["id"]) if briefing else [],
        "triggers": [dict(r) for r in conn.execute(
            "SELECT * FROM trigger_events ORDER BY id DESC LIMIT 20")],
        "supervisor_corrections": [dict(r) for r in conn.execute(
            "SELECT * FROM run_log WHERE kind='supervisor' "
            "ORDER BY id DESC LIMIT 50")],
        "run_log": [dict(r) for r in conn.execute(
            "SELECT * FROM run_log ORDER BY id DESC LIMIT 50")],
    }


def apply_corrections(conn, payload):
    """Apply structured external corrections; log reviewer + reason each."""
    applied = []
    for c in payload.get("corrections", []):
        action, sid = c.get("action"), c.get("story_id")
        reviewer = c.get("reviewer") or "external"
        reason = c.get("reason") or ""
        value = c.get("value")
        if action == "reclassify" and sid and value in ALL_SECTIONS:
            conn.execute("UPDATE stories SET category=? WHERE id=?", (value, sid))
        elif action == "drop" and sid:
            conn.execute("DELETE FROM stories WHERE id=?", (sid,))
        elif action == "merge" and sid and value:
            conn.execute("DELETE FROM stories WHERE id=?", (sid,))
        elif action == "kill_trigger":
            if sid:
                conn.execute("DELETE FROM trigger_events WHERE id=?", (sid,))
            elif value:
                conn.execute("DELETE FROM trigger_events WHERE watch_label=?",
                             (value,))
        elif action == "note":
            pass
        else:
            log_run(conn, "supervisor",
                    f"[{reviewer}] REJECTED correction {action} story={sid}: "
                    f"invalid action/value ({value}) — {reason}")
            continue
        note = (f"[{reviewer}] {action} story={sid} value={value} — {reason}")
        log_run(conn, "supervisor", note)
        applied.append(note)
    conn.commit()
    return applied

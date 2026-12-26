"""Analysis. LLM if a key is provided; otherwise story-specific analysis
built from extracted entities/numbers/sector — never one repeated template
sentence. Every read is labelled "Our read" (رؤيتنا): our view/expectation,
explicitly not a confirmed fact. Numbers are only ever quoted from the story.
"""
import hashlib
import json
import os
import re
import urllib.request

SECTORS = {
    "rates & borrowing": ["interest rate", "central bank", "inflation",
                          "الفائدة", "البنك المركزي", "التضخم"],
    "energy": ["oil", "gas", "brent", "tanker", "strait", "النفط", "برنت"],
    "markets": ["stocks", "shares", "egx", "investors", "bonds", "البورصة",
                "الأسهم", "المستثمرين"],
    "trade": ["tariff", "exports", "imports", "customs", "الجمارك", "الصادرات"],
    "banking": ["bank", "lending", "credit", "loans", "deposits", "البنوك",
                "القروض"],
    "food & prices": ["food", "wheat", "prices", "discount", "الأسعار", "القمح"],
    "shipping": ["suez", "shipping", "port", "السويس", "الموانئ"],
}
KNOWN_ENTITIES = ["Central Bank of Egypt", "CBE", "EGX", "IMF", "Federal Reserve",
                  "Fed", "Brent", "Hormuz", "Suez", "OPEC", "CAPMAS",
                  "البنك المركزي", "البورصة المصرية", "صندوق النقد"]


def llm_available(config):
    env_name = (config.get("llm") or {}).get("api_key_env", "ARGUS_LLM_API_KEY")
    return bool(os.environ.get(env_name))


def _llm_complete(config, prompt, timeout=30):
    llm = config.get("llm") or {}
    key = os.environ.get(llm.get("api_key_env", "ARGUS_LLM_API_KEY"))
    if not key:
        return None
    body = json.dumps({"model": llm.get("model", "gpt-4o-mini"),
                       "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.2}).encode()
    req = urllib.request.Request(
        llm.get("base_url", "https://api.openai.com/v1").rstrip("/") +
        "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def extract_entities(story):
    text = story["title"] + " " + (story.get("summary") or "")
    found = [e for e in KNOWN_ENTITIES if e.lower() in text.lower()]
    for phrase in re.findall(r"\b(?:[A-Z][a-z]+)(?:\s+(?:[A-Z][a-z]+|of|the))+\b",
                             story["title"]):
        if phrase not in found and len(phrase) > 4:
            found.append(phrase)
    return found[:4]


def extract_numbers(story):
    text = story["title"] + " " + (story.get("summary") or "")
    return re.findall(r"\$?\d[\d,]*(?:\.\d+)?\s?(?:%|bn|billion|million|EGP|"
                      r"جنيه|مليار|مليون)?", text)[:3]


def detect_sector(story):
    text = (story["title"] + " " + (story.get("summary") or "")).lower()
    for sector, words in SECTORS.items():
        if any(w in text for w in words):
            return sector
    return None


_OPENINGS = [
    "Our read (رؤيتنا) — our view, not a confirmed fact: {core}",
    "Our read (رؤيتنا), and this is expectation rather than fact: {core}",
    "Our read (رؤيتنا) on this one — a judgement, not a certainty: {core}",
    "Our read (رؤيتنا): {core} That is how we see it; it is not confirmed.",
]
_SECTOR_LINES = {
    "rates & borrowing": "for {who}, the channel is the price of borrowing — "
        "if {num} holds, loan pricing and deposit returns move with it",
    "energy": "for {who}, this runs through fuel and import costs; a move "
        "around {num} would show up in transport and food prices with a lag",
    "markets": "for {who}, the question is whether money follows the headline; "
        "{num} is the figure to check against the next session, not today",
    "trade": "for {who}, this changes landed costs first and shelf prices "
        "later; {num} tells us the size of the push, not its timing",
    "banking": "for {who}, lending appetite is the transmission belt — "
        "{num} matters only if credit actually reaches companies",
    "food & prices": "for {who}, this is a household-budget story before it "
        "is a macro one; {num} is worth watching against official inflation",
    "shipping": "for {who}, route risk reprices freight and insurance fast; "
        "{num} is the number that would confirm real disruption",
}


def why_it_matters(story, config=None):
    if config and llm_available(config):
        text = _llm_complete(config,
            "Write 1-2 short plain-English sentences starting 'Our read:' — "
            "your view/expectation, explicitly not confirmed fact — on why "
            "this matters and what it connects to. Never invent numbers.\n"
            f"Headline: {story['title']}\nSummary: {story.get('summary', '')}")
        if text:
            return text
    entities = extract_entities(story)
    numbers = extract_numbers(story)
    sector = detect_sector(story)
    who = entities[0] if entities else (story["title"][:45].rstrip() + "…" if sector else (story.get("source") or "readers"))
    num = numbers[0].strip() if numbers else "the reported figure"
    if sector:
        core = _SECTOR_LINES[sector].format(who=who, num=num) + "."
    elif entities:
        core = (f"what {who} does next matters more than the announcement "
                f"itself; we would watch for a dated, sourced follow-up "
                f"before treating {num} as settled.")
    else:
        snippet = story["title"][:70].rstrip()
        core = (f"\"{snippet}…\" stands on its own for now — no clear channel "
                f"into prices, borrowing or markets yet, and we would not "
                f"force one; it earns attention only if "
                f"{story.get('source') or 'the source'} or others add hard "
                f"figures beyond {num}.")
    pick = int(hashlib.md5(story["title"].encode()).hexdigest(), 16)
    return _OPENINGS[pick % len(_OPENINGS)].format(core=core)


def connections(story, others, limit=3):
    """Link only on a real shared entity or sector — never shared filler words."""
    mine_e = {e.lower() for e in extract_entities(story)}
    my_sector = detect_sector(story)
    linked = []
    for other in others:
        if other is story or other["title"] == story["title"]:
            continue
        shared = mine_e & {e.lower() for e in extract_entities(other)}
        if shared:
            note = "Shared entity: " + ", ".join(sorted(shared)[:3])
        elif my_sector and detect_sector(other) == my_sector and \
                story.get("category") == other.get("category") and \
                my_sector in ("rates & borrowing", "energy", "shipping"):
            note = f"Same {my_sector} thread this cycle"
        else:
            continue
        linked.append({"title": other["title"], "url": other.get("url", ""),
                       "note": note})
        if len(linked) >= limit:
            break
    return linked


def personal_impact(briefing_stories, config):
    profile = config.get("profile") or {}
    sectors = [s.lower() for s in profile.get("sectors", [])]
    companies = [c.lower() for c in profile.get("focus_companies", [])]
    hits = []
    for story in briefing_stories:
        text = (story["title"] + " " + story.get("summary", "")).lower()
        matched = [c for c in companies if c and c in text] + \
                  [s for s in sectors if s and s in text]
        if matched:
            hits.append(f"{story['title']} (touches: {', '.join(matched)})")
    if not hits:
        return ("Nothing in this cycle directly names your focus companies or "
                "sectors. The bigger picture above is the context to carry into "
                "your work; no action is suggested by this cycle alone.")
    return "Directly relevant to you this cycle: " + " | ".join(hits[:5])

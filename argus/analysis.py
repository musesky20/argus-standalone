"""Plain-English analysis. Uses an LLM if you provide a key; otherwise falls
back to a transparent keyword template. Analysis must never invent numbers:
without a source, it says what to watch instead."""
import json
import os
import urllib.request


def llm_available(config):
    env_name = (config.get("llm") or {}).get("api_key_env", "ARGUS_LLM_API_KEY")
    return bool(os.environ.get(env_name))


def _llm_complete(config, prompt, timeout=30):
    """OpenAI-compatible chat completions call. Returns text or None."""
    llm = config.get("llm") or {}
    key = os.environ.get(llm.get("api_key_env", "ARGUS_LLM_API_KEY"))
    if not key:
        return None
    body = json.dumps({
        "model": llm.get("model", "gpt-4o-mini"),
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
    }).encode()
    req = urllib.request.Request(
        llm.get("base_url", "https://api.openai.com/v1").rstrip("/") + "/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


_WHY_TEMPLATES = [
    (["interest rate", "central bank", "inflation"],
     "Rates set the price of borrowing. Moves here change loan costs for "
     "companies and households, and shift where investors park money."),
    (["oil", "gas", "energy", "tanker", "strait"],
     "Energy prices feed into transport, food and import bills, so this can "
     "raise costs across the economy if it lasts."),
    (["stocks", "shares", "market", "investors"],
     "Market moves show what investors expect next; sustained moves change "
     "the cost of raising money for companies."),
    (["tariff", "trade", "exports", "imports"],
     "Trade rules change prices and supply chains; exporters and importers "
     "feel this first, consumers later."),
    (["bank", "lending", "credit", "loans"],
     "Bank lending decides how easily companies can finance projects and "
     "working capital."),
]


def why_it_matters(story, config=None):
    """One plain-English line. LLM if configured, template otherwise."""
    if config and llm_available(config):
        text = _llm_complete(config,
            "In 1-2 short plain-English sentences, explain why this news matters "
            "and what it connects to. Do not invent numbers.\n"
            f"Headline: {story['title']}\nSummary: {story.get('summary', '')}")
        if text:
            return text
    text = (story["title"] + " " + story.get("summary", "")).lower()
    for keywords, line in _WHY_TEMPLATES:
        if any(k in text for k in keywords):
            return line
    return ("Watch whether this develops into a policy, price or supply change; "
            "on its own it does not yet move markets or costs.")


def connections(story, others, limit=3):
    """Link stories sharing meaningful title words — simple and explainable."""
    stop = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "with",
            "after", "over", "says", "will", "new", "from"}
    words = {w.strip(".,:;!?()\"'").lower() for w in story["title"].split()} - stop
    linked = []
    for other in others:
        if other is story or other["title"] == story["title"]:
            continue
        other_words = {w.strip(".,:;!?()\"'").lower() for w in other["title"].split()} - stop
        shared = words & other_words
        if len(shared) >= 2:
            linked.append({"title": other["title"], "url": other.get("url", ""),
                           "note": "Shares: " + ", ".join(sorted(shared)[:4])})
        if len(linked) >= limit:
            break
    return linked


def personal_impact(briefing_stories, config):
    """'What this means for you' from your local profile. Template-based;
    honest when nothing touches your sectors."""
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

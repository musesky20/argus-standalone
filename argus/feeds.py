"""Free RSS ingestion using only the standard library."""
import re
import urllib.request
import xml.etree.ElementTree as ET
from html import unescape

USER_AGENT = "ArgusStandalone/1.0 (+local dashboard)"


def _clean(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", unescape(text)).strip()


def parse_rss(xml_text, source_name="", category="Geopolitics", limit=20):
    """Parse RSS 2.0 or Atom into a list of story dicts. Pure function: testable offline."""
    stories = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return stories
    # RSS 2.0
    for item in root.iter("item"):
        def text(tag):
            el = item.find(tag)
            return _clean(el.text) if el is not None and el.text else ""
        title = text("title")
        if not title:
            continue
        stories.append({
            "title": title, "summary": text("description")[:600],
            "url": text("link"), "source": source_name, "category": category,
            "published": text("pubDate"),
        })
        if len(stories) >= limit:
            return stories
    # Atom fallback
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//a:entry", ns):
        def atext(tag):
            el = entry.find(f"a:{tag}", ns)
            return _clean(el.text) if el is not None and el.text else ""
        link_el = entry.find("a:link", ns)
        title = atext("title")
        if not title:
            continue
        stories.append({
            "title": title, "summary": (atext("summary") or atext("content"))[:600],
            "url": link_el.get("href", "") if link_el is not None else "",
            "source": source_name, "category": category,
            "published": atext("updated") or atext("published"),
        })
        if len(stories) >= limit:
            break
    return stories


def fetch_feed(feed, timeout=15):
    """Fetch one feed. Returns (stories, error_or_None); never raises."""
    try:
        req = urllib.request.Request(feed["url"], headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            xml_text = resp.read().decode("utf-8", errors="replace")
        return parse_rss(xml_text, feed.get("name", ""), feed.get("category", "Geopolitics")), None
    except Exception as exc:  # network, HTTP, parse — degrade, don't crash the cycle
        return [], f"{feed.get('name', feed.get('url'))}: {exc}"


CATEGORY_KEYWORDS = {
    "Egypt": ["egypt", "cairo", "egp", "pound", "suez", "nile"],
    "Finance & Markets": ["stocks", "shares", "market", "investors", "bonds",
                          "inflation", "interest rate", "central bank", "oil price"],
    "Weather & Disasters": ["storm", "flood", "earthquake", "hurricane", "wildfire", "heatwave"],
    "Banking & CBE": ["bank", "lending", "credit", "deposits", "loans"],
}


def categorise(story):
    text = (story["title"] + " " + story.get("summary", "")).lower()
    best, best_hits = story.get("category", "Geopolitics"), 0
    for category, words in CATEGORY_KEYWORDS.items():
        hits = sum(1 for w in words if w in text)
        if hits > best_hits:
            best, best_hits = category, hits
    return best

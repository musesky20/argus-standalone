"""Source ingestion (stdlib only): RSS/Atom, homepage fallback, GDELT.

Every source carries name/url/kind/category/used_for/on_failure in config.
Failure policy (handover spec): one retry, then drop that source, log it,
and let the cycle continue with fewer items. Never substitute a guess.
"""
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html import unescape

USER_AGENT = "ArgusStandalone/2.0 (+local dashboard)"


def _clean(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", unescape(text)).strip()


def parse_rss(xml_text, source_name="", category="Other / General", limit=20):
    stories = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return stories
    for item in root.iter("item"):
        def text(tag):
            el = item.find(tag)
            return _clean(el.text) if el is not None and el.text else ""
        title = text("title")
        if not title:
            continue
        stories.append({"title": title, "summary": text("description")[:600],
                        "url": text("link"), "source": source_name,
                        "category": category, "published": text("pubDate")})
        if len(stories) >= limit:
            return stories
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//a:entry", ns):
        def atext(tag):
            el = entry.find(f"a:{tag}", ns)
            return _clean(el.text) if el is not None and el.text else ""
        link_el = entry.find("a:link", ns)
        title = atext("title")
        if not title:
            continue
        stories.append({"title": title,
                        "summary": (atext("summary") or atext("content"))[:600],
                        "url": link_el.get("href", "") if link_el is not None else "",
                        "source": source_name, "category": category,
                        "published": atext("updated") or atext("published")})
        if len(stories) >= limit:
            break
    return stories


def parse_homepage(html_text, base_url, source_name="", category="Other / General",
                   limit=20):
    """Extract headline-like links from a homepage (fallback when no RSS)."""
    html_text = re.sub(r"<(style|script|svg)[^>]*>.*?</\1>", " ",
                       html_text or "", flags=re.I | re.S)
    stories, seen = [], set()
    for href, inner in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                                  html_text or "", re.I | re.S):
        title = _clean(inner).replace("اقرأ المزيد", "").strip()
        if len(title) < 25 or len(title) > 220 or title in seen or \
                any(j in title for j in ("{", "}", ".svg", "fill:", "اقرأ المزيد")) and len(title) < 40:
            continue
        if any(x in href for x in ("javascript:", "mailto:", "#", "/tag/",
                                   "/category/", "/author/")):
            continue
        seen.add(title)
        stories.append({"title": title, "summary": "",
                        "url": urllib.parse.urljoin(base_url, href),
                        "source": source_name, "category": category,
                        "published": ""})
        if len(stories) >= limit:
            break
    return stories


def parse_gdelt(json_text, source_name="GDELT", category="Other / General", limit=25):
    try:
        articles = json.loads(json_text).get("articles", [])
    except (ValueError, AttributeError):
        return []
    out = []
    for a in articles[:limit]:
        if a.get("title"):
            out.append({"title": _clean(a["title"]), "summary": "",
                        "url": a.get("url", ""),
                        "source": a.get("domain") or source_name,
                        "category": category,
                        "published": a.get("seendate", "")})
    return out


def _get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_source(source, timeout=20):
    """One retry, then drop. Returns (stories, error_or_None); never raises."""
    name = source.get("name", source.get("url", "source"))
    kind = source.get("kind", "rss")
    category = source.get("category", "Other / General")
    last_err = None
    for _attempt in range(2):  # initial try + exactly one retry
        try:
            if kind == "gdelt":
                q = urllib.parse.quote(source.get("query", "Egypt economy"))
                url = ("https://api.gdeltproject.org/api/v2/doc/doc?query=" + q +
                       "&mode=ArtList&format=json&maxrecords=25&timespan=2d")
                stories = parse_gdelt(_get(url, timeout), name, category)
            elif kind == "homepage":
                stories = parse_homepage(_get(source["url"], timeout),
                                         source["url"], name, category)
            else:
                stories = parse_rss(_get(source["url"], timeout), name, category)
                if not stories and source.get("fallback_url"):
                    stories = parse_homepage(
                        _get(source["fallback_url"], timeout),
                        source["fallback_url"], name, category)
            if stories:
                return stories, None
            last_err = "no items parsed"
        except Exception as exc:
            last_err = str(exc)
            if kind == "rss" and source.get("fallback_url"):
                try:  # feed URL dead (404 etc.) -> homepage fallback
                    stories = parse_homepage(
                        _get(source["fallback_url"], timeout),
                        source["fallback_url"], name, category)
                    if stories:
                        return stories, None
                except Exception as exc2:
                    last_err = f"{exc}; fallback: {exc2}"
    return [], f"{name}: {last_err} (dropped after one retry; cycle continues)"


def fetch_feed(feed, timeout=12):  # v1 name kept for compatibility
    return fetch_source(feed, timeout)


# --- Classification: scored, thresholded, Arabic-aware. Nothing defaults
# to Geopolitics; weak/no signal lands in "Other / General". ---
CATEGORY_KEYWORDS = {
    "Egypt": ["egypt", "egyptian", "cairo", "egp", "suez", "nile", "مصر",
              "القاهرة", "الجنيه", "السويس", "النيل", "الحكومة المصرية"],
    "Banking & CBE": ["central bank", "cbe", "bank", "banks", "lending",
                      "credit", "deposits", "loans", "البنك المركزي", "البنوك",
                      "بنوك", "القروض", "الودائع", "الفائدة", "سعر الفائدة"],
    "Finance & Markets": ["stocks", "shares", "stock market", "investors",
                          "bonds", "inflation", "interest rate", "egx", "oil price",
                          "brent", "بورصة", "البورصة", "الأسهم", "التضخم",
                          "المستثمرين", "السندات", "النفط", "برنت"],
    "Geopolitics": ["war", "military", "missile", "ceasefire", "invasion",
                    "sanctions", "nato", "troops", "airstrike", "hormuz",
                    "حرب", "عسكري", "صواريخ", "هدنة", "عقوبات", "هرمز"],
    "Weather & Disasters": ["storm", "flood", "earthquake", "hurricane",
                            "wildfire", "heatwave", "عاصفة", "فيضان", "زلزال",
                            "موجة حر"],
}
THRESHOLD = 2  # title hit = 2, summary hit = 1


def _hit(word, text):
    if re.search(r"[؀-ۿ]", word):
        return word in text
    return re.search(r"\b" + re.escape(word) + r"\b", text) is not None


def categorise(story):
    title = story["title"].lower()
    summary = (story.get("summary") or "").lower()
    best, best_score = "Other / General", 0
    for category, words in CATEGORY_KEYWORDS.items():
        score = sum(2 for w in words if _hit(w, title)) + \
            sum(1 for w in words if _hit(w, summary))
        if score > best_score:
            best, best_score = category, score
    return best if best_score >= THRESHOLD else "Other / General"

import json
import urllib.parse
import feedparser
import requests
import logging
from typing import List, Dict, Any
from datetime import datetime, timezone
from src.config import settings
from src.storage import store_raw_entry_artifact

logger = logging.getLogger(__name__)

# TODO: tune - see PRD Section 9
# Maximum volume cap per run to avoid flooding the corpus with low-tier noise
TIER_VOLUME_CAPS = {
    "S": 100,  # Regulators & Law Enforcement (high cap)
    "A": 50,   # Threat Intel Labs & Vendors
    "B": 25,   # Mainstream News & Academic
    "C": 10,   # Community forums (Reddit, Telegram, blogs) strictly capped
}

SERPER_SEARCH_URL = "https://google.serper.dev/search"


def _normalize_search_query(query: str, domain: str = "") -> str:
    """Convert raw URLs in search_query into site-scoped fraud queries."""
    q = (query or "").strip()
    if q.startswith("http://") or q.startswith("https://"):
        parsed_host = urllib.parse.urlparse(q).netloc or domain
        host = parsed_host.replace("www.", "")
        return f'site:{host} ("fraud" OR "scam" OR "financial crime")'
    return q or (f'site:{domain} fraud' if domain else "financial fraud advisory")


def _build_search_item(
    url: str,
    title: str,
    abstract: str,
    pub_date: str,
    publisher: str,
    country: str,
    raw_payload: Any,
    save_raw: bool,
    ext: str,
    content_type: str,
) -> Dict[str, Any]:
    raw_ref = (
        store_raw_entry_artifact("search", title, raw_payload, ext=ext, content_type=content_type)
        if save_raw and url
        else None
    )
    return {
        "url": url,
        "title": title,
        "abstract": abstract,
        "published_date": pub_date,
        "publisher": publisher,
        "document_type": "news_article",
        "country": country,
        "raw_content": raw_ref,
    }


def _fetch_via_serper(query: str, cap: int, country: str, publisher_name: str, save_raw: bool) -> List[Dict[str, Any]]:
    """Query Serper Google Search API with per-tier result cap."""
    headers = {"X-API-KEY": settings.serper_api_key, "Content-Type": "application/json"}
    payload = {"q": query, "num": min(cap, 20)}
    if country and country != "GLOBAL" and len(country) == 2:
        payload["gl"] = country.lower()

    resp = requests.post(SERPER_SEARCH_URL, headers=headers, json=payload, timeout=15)
    resp.raise_for_status()
    organic = resp.json().get("organic", [])

    items = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for entry in organic[:cap]:
        items.append(
            _build_search_item(
                url=entry.get("link", ""),
                title=entry.get("title", ""),
                abstract=entry.get("snippet", ""),
                pub_date=entry.get("date") or now_iso,
                publisher=publisher_name or urllib.parse.urlparse(entry.get("link", "")).netloc or "Serper Web",
                country=country,
                raw_payload=json.dumps(entry),
                save_raw=save_raw,
                ext="json",
                content_type="application/json",
            )
        )
    return items


def fetch_search_news(
    query: str,
    source_tier: str = "B",
    country: str = "GLOBAL",
    domain: str = "",
    publisher_name: str = "News Outlet",
    save_raw: bool = True,
    max_items: int = 0,
) -> List[Dict[str, Any]]:
    """
    Search-based news collector with per-tier volume caps.
    Uses Serper API when SERPER_API_KEY is configured, falling back to Google News RSS search.
    """
    tier_cap = TIER_VOLUME_CAPS.get(source_tier.upper(), 25)
    if max_items > 0:
        tier_cap = min(tier_cap, max_items)
    normalized_query = _normalize_search_query(query, domain=domain)
    logger.info(f"Querying search news: '{normalized_query}' (Tier {source_tier}, Volume Cap: {tier_cap})")

    if settings.serper_api_key:
        try:
            items = _fetch_via_serper(normalized_query, tier_cap, country, publisher_name, save_raw)
            logger.info(f"Serper collected {len(items)} items under volume cap {tier_cap}")
            return items
        except Exception as e:
            logger.warning(f"Serper search failed ({e}); falling back to Google News RSS.")

    encoded_query = urllib.parse.quote_plus(normalized_query)
    search_feed_url = f"https://news.google.com/rss/search?q={encoded_query}&hl=en-US&gl=US&ceid=US:en"
    parsed = feedparser.parse(search_feed_url)

    items = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for entry in parsed.entries[:tier_cap]:
        items.append(
            _build_search_item(
                url=entry.get("link", ""),
                title=entry.get("title", ""),
                abstract=entry.get("summary") or "",
                pub_date=entry.get("published") or now_iso,
                publisher=entry.get("source", {}).get("title", publisher_name),
                country=country,
                raw_payload=entry,
                save_raw=save_raw,
                ext="xml",
                content_type="application/xml",
            )
        )

    logger.info(f"RSS search fallback collected {len(items)} items under volume cap {tier_cap}")
    return items

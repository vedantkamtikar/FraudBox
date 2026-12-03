import feedparser
import logging
from typing import List, Dict, Any
from datetime import datetime, timezone
from src.storage import store_raw_entry_artifact

logger = logging.getLogger(__name__)


def fetch_rss_feed(
    feed_url: str,
    publisher_name: str = "RSS Source",
    country: str = "GLOBAL",
    max_items: int = 15,
    save_raw: bool = True,
) -> List[Dict[str, Any]]:
    """Fetch articles from an RSS/Atom feed URL and return standardized raw document items."""
    logger.info(f"Fetching RSS feed from: {feed_url}")
    parsed = feedparser.parse(feed_url)

    items = []
    for entry in parsed.entries[:max_items]:
        url = entry.get("link", "")
        title = entry.get("title", "")
        summary = entry.get("summary") or entry.get("description") or ""
        pub_date = entry.get("published") or entry.get("updated") or datetime.now(timezone.utc).isoformat()

        raw_artifact_ref = (
            store_raw_entry_artifact("rss", title, entry, ext="xml", content_type="application/xml")
            if save_raw and url
            else None
        )

        items.append({
            "url": url,
            "title": title,
            "abstract": summary,
            "published_date": pub_date,
            "publisher": publisher_name,
            "document_type": "rss_article",
            "country": country,
            "raw_content": raw_artifact_ref,
        })

    logger.info(f"Retrieved {len(items)} items from RSS feed '{publisher_name}'")
    return items

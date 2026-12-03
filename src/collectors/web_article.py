import logging
import threading
import time
import urllib.parse
from typing import Any, Dict, Optional

import requests
from bs4 import BeautifulSoup

from src.storage import store_raw_entry_artifact

logger = logging.getLogger(__name__)

_DOMAIN_LOCK = threading.Lock()
_DOMAIN_LAST_FETCH: Dict[str, float] = {}
MIN_DOMAIN_INTERVAL_SEC = 1.0
MIN_ARTICLE_CHARS = 160
MAX_ARTICLE_CHARS = 15000


def _throttle_domain(url: str):
    """Apply polite per-domain rate limiting before fetching web HTML."""
    host = urllib.parse.urlparse(url).netloc.lower()
    if not host:
        return
    with _DOMAIN_LOCK:
        now = time.monotonic()
        elapsed = now - _DOMAIN_LAST_FETCH.get(host, 0.0)
        if elapsed < MIN_DOMAIN_INTERVAL_SEC:
            time.sleep(MIN_DOMAIN_INTERVAL_SEC - elapsed)
        _DOMAIN_LAST_FETCH[host] = time.monotonic()


def _extract_meta_date(soup: BeautifulSoup) -> Optional[str]:
    """Extract publication date from standard HTML article meta or time tags."""
    meta_selectors = [
        ("meta", {"property": "article:published_time"}),
        ("meta", {"name": "pubdate"}),
        ("meta", {"name": "publishdate"}),
        ("meta", {"name": "date"}),
        ("meta", {"property": "og:updated_time"}),
        ("meta", {"itemprop": "datePublished"}),
    ]
    for tag_name, attrs in meta_selectors:
        tag = soup.find(tag_name, attrs=attrs)
        if tag and tag.get("content"):
            return str(tag["content"]).strip()
    time_tag = soup.find("time")
    if time_tag and time_tag.get("datetime"):
        return str(time_tag["datetime"]).strip()
    return None


def extract_clean_article_from_html(html_text: str) -> Dict[str, Any]:
    """Extract readable article body and optional publication date from raw HTML."""
    if not html_text or not html_text.strip():
        return {"text": "", "published_date": None}

    soup = BeautifulSoup(html_text, "lxml")
    pub_date = _extract_meta_date(soup)

    for noisy in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "svg", "form"]):
        noisy.decompose()

    container = soup.find("article") or soup.find("main") or soup.body or soup
    paragraphs = [p.get_text(" ", strip=True) for p in container.find_all(["p", "li", "h2", "h3"])]
    joined = "\n".join(line for line in paragraphs if len(line) >= 25).strip()

    if len(joined) < MIN_ARTICLE_CHARS:
        fallback = container.get_text(" ", strip=True) if container else ""
        joined = fallback.strip()

    if len(joined) > MAX_ARTICLE_CHARS:
        joined = joined[:MAX_ARTICLE_CHARS]

    return {"text": joined, "published_date": pub_date}


def fetch_article_text(url: str, title: str = "", timeout: int = 12, save_raw: bool = True) -> Dict[str, Any]:
    """
    Fetch an HTML article URL with domain throttling, extract readable body text,
    and optionally archive the raw HTML payload. Returns empty dict on error/non-HTML.
    """
    if not url or not url.lower().startswith(("http://", "https://")):
        return {}

    try:
        _throttle_domain(url)
        resp = requests.get(
            url,
            timeout=timeout,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; FraudBox/1.0; +https://github.com/vedantkamtikar/FraudBox)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        resp.raise_for_status()
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if "html" not in content_type and "xml" not in content_type and "text" not in content_type:
            return {}

        parsed = extract_clean_article_from_html(resp.text)
        text = parsed.get("text", "")
        if len(text) < MIN_ARTICLE_CHARS:
            return {}

        raw_ref = (
            store_raw_entry_artifact("html", title or url, resp.text, ext="html", content_type="text/html")
            if save_raw
            else None
        )
        return {
            "text": text,
            "published_date": parsed.get("published_date"),
            "raw_ref": raw_ref,
        }
    except Exception as e:
        logger.debug(f"HTML article fetch skipped for {url}: {e}")
        return {}

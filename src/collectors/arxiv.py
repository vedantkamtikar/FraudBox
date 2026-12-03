import json
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from typing import List, Dict, Any
from datetime import datetime, timezone
import feedparser
import requests
import logging
from src.storage import store_artifact, store_raw_entry_artifact

logger = logging.getLogger(__name__)

ARXIV_API_URL = "https://export.arxiv.org/api/query"
ARXIV_RSS_URL = "https://rss.arxiv.org/rss/cs.CR"
OPENALEX_WORKS_URL = "https://api.openalex.org/works"
OPENALEX_ARXIV_SOURCE_ID = "S4306400194"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _reconstruct_inverted_abstract(inv_index: Dict[str, List[int]]) -> str:
    """Reconstruct plain-text abstract from an OpenAlex abstract_inverted_index dict."""
    if not inv_index:
        return ""
    max_pos = max((pos for positions in inv_index.values() for pos in positions), default=-1)
    if max_pos < 0:
        return ""
    words = [""] * (max_pos + 1)
    for token, positions in inv_index.items():
        for pos in positions:
            words[pos] = token
    return " ".join(w for w in words if w).strip()


def _parse_arxiv_atom_xml(xml_text: str, save_raw_to_minio: bool) -> List[Dict[str, Any]]:
    root = ET.fromstring(xml_text)
    papers = []
    for entry in root.findall("atom:entry", ATOM_NS):
        raw_id = entry.find("atom:id", ATOM_NS)
        arxiv_url = raw_id.text.strip() if raw_id is not None else ""
        arxiv_id = arxiv_url.split("/abs/")[-1] if "/abs/" in arxiv_url else arxiv_url

        title_elem = entry.find("atom:title", ATOM_NS)
        title = " ".join(title_elem.text.split()) if title_elem is not None else ""

        summary_elem = entry.find("atom:summary", ATOM_NS)
        summary = " ".join(summary_elem.text.split()) if summary_elem is not None else ""

        pub_elem = entry.find("atom:published", ATOM_NS)
        published_date = pub_elem.text.strip() if pub_elem is not None else datetime.now(timezone.utc).isoformat()

        pdf_url = ""
        for link in entry.findall("atom:link", ATOM_NS):
            if link.attrib.get("title") == "pdf" or link.attrib.get("type") == "application/pdf":
                pdf_url = link.attrib.get("href", "")
                break
        if not pdf_url and arxiv_url:
            pdf_url = arxiv_url.replace("/abs/", "/pdf/") + ".pdf"

        authors = [
            a.find("atom:name", ATOM_NS).text.strip()
            for a in entry.findall("atom:author", ATOM_NS)
            if a.find("atom:name", ATOM_NS) is not None
        ]

        raw_artifact_ref = None
        if save_raw_to_minio and arxiv_id:
            try:
                entry_xml = ET.tostring(entry, encoding="utf-8")
                raw_artifact_ref = store_artifact(f"arxiv/{arxiv_id}.xml", entry_xml, content_type="application/xml")
            except Exception as e:
                logger.warning(f"Could not save raw artifact for {arxiv_id}: {e}")
                raw_artifact_ref = f"local://arxiv/{arxiv_id}"

        papers.append({
            "arxiv_id": arxiv_id,
            "url": arxiv_url,
            "pdf_url": pdf_url,
            "title": title,
            "abstract": summary,
            "published_date": published_date,
            "publisher": "arXiv",
            "document_type": "academic_paper",
            "country": "GLOBAL",
            "authors": authors,
            "raw_content": raw_artifact_ref,
        })
    return papers


def _fetch_arxiv_via_openalex(max_results: int, save_raw: bool) -> List[Dict[str, Any]]:
    """Fetch arXiv fraud-related preprints via OpenAlex public API when export.arxiv.org is restricted."""
    resp = requests.get(
        OPENALEX_WORKS_URL,
        params={
            "filter": f"locations.source.id:{OPENALEX_ARXIV_SOURCE_ID},title.search:fraud",
            "sort": "publication_date:desc",
            "per-page": max_results,
        },
        timeout=15,
        headers={"User-Agent": "FraudBox/1.0"},
    )
    resp.raise_for_status()
    results = resp.json().get("results", [])

    papers = []
    for work in results[:max_results]:
        title = work.get("title") or ""
        abstract = _reconstruct_inverted_abstract(work.get("abstract_inverted_index") or {})
        if not abstract:
            continue

        arxiv_url = ""
        pdf_url = ""
        for loc in work.get("locations", []):
            landing = loc.get("landing_page_url") or ""
            if "arxiv.org" in landing:
                arxiv_url = landing
                pdf_url = loc.get("pdf_url") or landing.replace("/abs/", "/pdf/") + ".pdf"
                break
        if not arxiv_url:
            arxiv_url = work.get("primary_location", {}).get("landing_page_url") or work.get("id", "")

        arxiv_id = arxiv_url.split("/abs/")[-1] if "/abs/" in arxiv_url else (work.get("id", "").split("/")[-1])
        pub_date = work.get("publication_date") or datetime.now(timezone.utc).isoformat()
        authors = [a.get("author", {}).get("display_name", "") for a in work.get("authorships", []) if a.get("author")]

        raw_ref = (
            store_raw_entry_artifact("arxiv", arxiv_id or title, json.dumps(work), ext="json", content_type="application/json")
            if save_raw
            else None
        )
        papers.append({
            "arxiv_id": arxiv_id,
            "url": arxiv_url,
            "pdf_url": pdf_url,
            "title": title,
            "abstract": abstract,
            "published_date": pub_date,
            "publisher": "arXiv",
            "document_type": "academic_paper",
            "country": "GLOBAL",
            "authors": authors,
            "raw_content": raw_ref,
        })
    return papers


def _fetch_arxiv_via_rss(max_results: int, save_raw: bool) -> List[Dict[str, Any]]:
    """Fetch recent cs.CR papers from official arXiv RSS feed."""
    resp = requests.get(ARXIV_RSS_URL, timeout=15, headers={"User-Agent": "FraudBox/1.0"})
    resp.raise_for_status()
    parsed = feedparser.parse(resp.content)

    kw = ("fraud", "scam", "phish", "spoof", "money laundering", "financial", "payment")
    matched = [
        e for e in parsed.entries
        if any(k in (e.get("title", "") + " " + e.get("summary", "")).lower() for k in kw)
    ]
    chosen = matched[:max_results] if matched else parsed.entries[:max_results]

    papers = []
    for entry in chosen:
        url = entry.get("link", "")
        title = entry.get("title", "")
        summary = entry.get("summary") or ""
        arxiv_id = url.split("/abs/")[-1] if "/abs/" in url else url
        pub_date = entry.get("published") or datetime.now(timezone.utc).isoformat()
        raw_ref = store_raw_entry_artifact("arxiv", arxiv_id or title, entry, ext="xml", content_type="application/xml") if save_raw else None
        papers.append({
            "arxiv_id": arxiv_id,
            "url": url,
            "pdf_url": url.replace("/abs/", "/pdf/") + ".pdf" if "/abs/" in url else "",
            "title": title,
            "abstract": summary,
            "published_date": pub_date,
            "publisher": "arXiv",
            "document_type": "academic_paper",
            "country": "GLOBAL",
            "authors": [],
            "raw_content": raw_ref,
        })
    return papers


def fetch_arxiv_papers(
    query: str = "cat:cs.CR AND all:fraud",
    start: int = 0,
    max_results: int = 5,
    save_raw_to_minio: bool = True,
) -> List[Dict[str, Any]]:
    """
    Fetch arXiv fraud papers. Tries export.arxiv.org API first, then falls back cleanly
    to OpenAlex (arXiv index) and official arXiv cs.CR RSS feed if export.arxiv.org returns 403.
    """
    clean_query = query.strip()
    if "(" in clean_query or '"' in clean_query:
        clean_query = "cat:cs.CR AND all:fraud"
    url = f"{ARXIV_API_URL}?search_query={urllib.parse.quote_plus(clean_query)}&start={start}&max_results={max_results}&sortBy=submittedDate&sortOrder=descending"

    try:
        xml_text = subprocess.check_output(["curl.exe", "-s", url], timeout=15).decode("utf-8")
        if xml_text.strip().startswith("<?xml") or "<feed" in xml_text:
            return _parse_arxiv_atom_xml(xml_text, save_raw_to_minio)
        logger.info("export.arxiv.org did not return Atom XML; falling back to OpenAlex/RSS.")
    except Exception as e:
        logger.warning(f"export.arxiv.org API fetch failed ({e}); falling back to OpenAlex/RSS.")

    try:
        oa_papers = _fetch_arxiv_via_openalex(max_results=max_results, save_raw=save_raw_to_minio)
        if oa_papers:
            logger.info(f"Retrieved {len(oa_papers)} arXiv fraud papers via OpenAlex fallback.")
            return oa_papers
    except Exception as oa_err:
        logger.warning(f"OpenAlex arXiv fallback failed ({oa_err}); trying official arXiv RSS.")

    return _fetch_arxiv_via_rss(max_results=max_results, save_raw=save_raw_to_minio)

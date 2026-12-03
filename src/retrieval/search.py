import json
import re
import logging
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional, Tuple
import numpy as np
from src.db import get_db_cursor, is_postgres_available
from src.embeddings import generate_embedding
from src.dedup.signals import cosine_similarity, parse_date

logger = logging.getLogger(__name__)

GEO_ALIASES = {
    "india": ("india", "mumbai", "delhi", "bangalore", "bengaluru", "chennai"),
    "uk": ("uk", "britain", "united kingdom", "london"),
    "us": ("us", "usa", "united states", "texas", "houston", "new york"),
    "europe": ("europe", "eu", "sepa"),
    "australia": ("australia", "sydney", "melbourne"),
    "singapore": ("singapore", "sg"),
}

PAYMENT_HINTS = {
    "upi": "upi",
    "wire": "wire",
    "swift": "wire",
    "atm": "atm",
    "ach": "ach",
    "card": "card",
    "brokerage": "brokerage",
    "trading": "trading",
    "forex": "forex",
    "demat": "demat",
    "crypto": "crypto",
    "options": "options",
    "futures": "futures",
}


def parse_natural_language_query(query: str) -> Tuple[str, Dict[str, Any]]:
    """
    Parse a natural language search query into semantic text + structured filters.
    e.g. 'UPI QR fraud reported in India in the last 3 months, tier S or A'
    -> semantic: 'UPI QR fraud'
    -> filters: {'geography': 'india', 'tiers': ['S', 'A'], 'days': 93, 'months': 3}
    """
    filters: Dict[str, Any] = {}
    lower = query.lower()

    # Detect tiers (supports e.g. "tier S or A", "tier S", "tier A", "tier B", "tier C")
    tier_multi = re.search(r"tier\s+([sabc])\s+or\s+([sabc])", lower)
    if tier_multi:
        filters["tiers"] = [tier_multi.group(1).upper(), tier_multi.group(2).upper()]
    else:
        single_tiers = re.findall(r"\btier\s+([sabc])\b", lower)
        if single_tiers:
            filters["tiers"] = list(dict.fromkeys(t.upper() for t in single_tiers))

    # Detect timeframe ("last N months|weeks|days")
    tf_match = re.search(r"last\s+(\d+)\s+(month|week|day)s?", lower)
    if tf_match:
        qty = int(tf_match.group(1))
        unit = tf_match.group(2)
        if unit == "month":
            filters["months"] = qty
            filters["days"] = qty * 31
        elif unit == "week":
            filters["days"] = qty * 7
        else:
            filters["days"] = qty

    # Detect geography uniformly
    for canonical_geo, tokens in GEO_ALIASES.items():
        if any(re.search(r"\b" + re.escape(tok) + r"\b", lower) for tok in tokens):
            filters["geography"] = canonical_geo
            break

    # Detect optional payment channel hint (only as metadata hint, not rigid exclusion unless explicit)
    for token, canonical_pay in PAYMENT_HINTS.items():
        if re.search(r"\b" + re.escape(token) + r"\b", lower):
            filters["payment_hint"] = canonical_pay
            break

    # Extract clean semantic search core by stripping structured filter phrases
    clean_semantic = query
    for phrase in [
        r",?\s*tier\s+[a-z](\s+or\s+[a-z])?",
        r"in the last\s+\d+\s+(?:months?|weeks?|days?)",
        r"reported in\s+[a-z]+",
        r"\bin\s+[a-z]+",
    ]:
        clean_semantic = re.sub(phrase, "", clean_semantic, flags=re.IGNORECASE)

    clean_semantic = " ".join(clean_semantic.split()).strip(" ,.-")
    return clean_semantic or query, filters


def _fetch_case_rows(query_vector: List[float]) -> List[Dict[str, Any]]:
    """Fetch joined fraud_cases + evidence links, using native pgvector distance when Postgres is active."""
    if is_postgres_available() and query_vector:
        sql = """
            SELECT fc.*,
                   (1 - (fc.embedding <=> %s::vector)) AS pg_similarity,
                   fcl.link_id, fcl.document_id, fcl.evidence_span, fcl.extraction_timestamp,
                   d.title as doc_title, d.url as doc_url, d.publisher, d.source_tier, d.publication_date, d.country as doc_country
            FROM fraud_cases fc
            JOIN fraud_case_links fcl ON fc.case_id = fcl.case_id
            JOIN documents d ON fcl.document_id = d.document_id
            ORDER BY pg_similarity DESC NULLS LAST, fc.created_at DESC;
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute(sql, (query_vector,))
            return [dict(r) for r in cur.fetchall()]

    sql = """
        SELECT fc.*,
               fcl.link_id, fcl.document_id, fcl.evidence_span, fcl.extraction_timestamp,
               d.title as doc_title, d.url as doc_url, d.publisher, d.source_tier, d.publication_date, d.country as doc_country
        FROM fraud_cases fc
        JOIN fraud_case_links fcl ON fc.case_id = fcl.case_id
        JOIN documents d ON fcl.document_id = d.document_id
        ORDER BY fc.created_at DESC;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql)
        return [dict(r) for r in cur.fetchall()]


def _case_matches_filters(case: Dict[str, Any], filters: Dict[str, Any], now: datetime) -> bool:
    """Apply structured metadata filters (geography, tiers, fraud_type, payment_method, timeframe)."""
    if "geography" in filters:
        geo_term = filters["geography"].lower()
        accepted_tokens = GEO_ALIASES.get(geo_term, (geo_term,))
        geo_haystack = " ".join([case.get("geography") or ""] + case.get("doc_countries", [])).lower()
        if not any(tok in geo_haystack for tok in accepted_tokens):
            return False

    if "tiers" in filters:
        req_tiers = {t.upper() for t in filters["tiers"]}
        if not (case["source_tiers"] & req_tiers):
            return False

    if "fraud_type" in filters:
        ft_term = filters["fraud_type"].lower()
        if ft_term not in (case.get("fraud_type") or "").lower():
            return False

    if "payment_method" in filters:
        pm_term = filters["payment_method"].lower()
        if pm_term not in (case.get("payment_method") or "").lower():
            return False

    lookback_days = filters.get("days") or (filters["months"] * 31 if "months" in filters else None)
    if lookback_days is not None:
        cutoff = now - timedelta(days=lookback_days)
        dates_to_check = case["dates"] + ([str(case["occurred_date"])] if case.get("occurred_date") else [])
        valid_date = any((dt := parse_date(d_str)) is not None and dt >= cutoff for d_str in dates_to_check)
        if dates_to_check and not valid_date:
            return False

    return True


def hybrid_search_fraud_cases(
    query_text: str,
    explicit_filters: Optional[Dict[str, Any]] = None,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """Perform hybrid (semantic + structured) search over fraud_cases and linked evidence."""
    semantic_query, extracted_filters = parse_natural_language_query(query_text)
    filters = {**extracted_filters, **(explicit_filters or {})}

    logger.info(f"Hybrid query: semantic='{semantic_query}', filters={filters}")
    query_vector = generate_embedding(semantic_query)
    rows = _fetch_case_rows(query_vector)

    cases_map: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        case_id = str(r["case_id"])
        if case_id not in cases_map:
            cases_map[case_id] = {
                "case_id": case_id,
                "fraud_type": r["fraud_type"],
                "mechanism": r["mechanism"],
                "target": r["target"],
                "payment_method": r["payment_method"],
                "indicators": r["indicators"],
                "geography": r["geography"],
                "occurred_date": r["occurred_date"],
                "created_at": r.get("created_at"),
                "extraction_confidence": r["extraction_confidence"],
                "needs_review": r["needs_review"],
                "embedding": r["embedding"],
                "pg_similarity": r.get("pg_similarity"),
                "evidence_links": [],
                "source_tiers": set(),
                "doc_countries": [],
                "dates": [],
            }

        cases_map[case_id]["evidence_links"].append({
            "link_id": str(r["link_id"]),
            "document_id": str(r["document_id"]),
            "evidence_span": r["evidence_span"],
            "doc_title": r["doc_title"],
            "doc_url": r["doc_url"],
            "publisher": r["publisher"],
            "source_tier": r["source_tier"],
            "publication_date": r.get("publication_date"),
        })
        if r.get("source_tier"):
            cases_map[case_id]["source_tiers"].add(r["source_tier"].upper())
        if r.get("doc_country"):
            cases_map[case_id]["doc_countries"].append(str(r["doc_country"]))
        if r.get("publication_date"):
            cases_map[case_id]["dates"].append(str(r["publication_date"]))

    scored_results = []
    now = datetime.now(timezone.utc)
    filtered_cases: List[Dict[str, Any]] = []
    sqlite_embs: List[List[float]] = []
    sqlite_emb_indices: List[int] = []

    for case in cases_map.values():
        if not _case_matches_filters(case, filters, now):
            continue
        idx = len(filtered_cases)
        filtered_cases.append(case)
        if case.get("pg_similarity") is None and query_vector:
            case_emb = case.get("embedding")
            if isinstance(case_emb, str):
                try:
                    case_emb = json.loads(case_emb)
                except Exception:
                    case_emb = None
            if isinstance(case_emb, list) and len(case_emb) == len(query_vector):
                sqlite_embs.append(case_emb)
                sqlite_emb_indices.append(idx)

    sqlite_sims: Dict[int, float] = {}
    if sqlite_embs and query_vector:
        mat = np.asarray(sqlite_embs, dtype=np.float32)
        q = np.asarray(query_vector, dtype=np.float32)
        q_norm = float(np.linalg.norm(q))
        if q_norm > 0.0:
            norms = np.linalg.norm(mat, axis=1)
            denom = np.where(norms == 0.0, 1.0, norms * q_norm)
            sims = (mat @ q) / denom
            for pos, orig_idx in enumerate(sqlite_emb_indices):
                sqlite_sims[orig_idx] = float(sims[pos])

    for idx, case in enumerate(filtered_cases):
        if case.get("pg_similarity") is not None:
            sim = float(case["pg_similarity"])
        elif idx in sqlite_sims:
            sim = sqlite_sims[idx]
        else:
            sim = 0.50

        case_result = dict(case)
        case_result["similarity_score"] = round(sim, 4)
        case_result["source_tiers"] = sorted(list(case["source_tiers"]))
        case_result["corroboration_count"] = len(case["evidence_links"])
        case_result["latest_published_at"] = max(case["dates"]) if case["dates"] else None
        case_result["display_date"] = case.get("occurred_date") or case_result["latest_published_at"] or case.get("created_at")
        case_result.pop("embedding", None)
        case_result.pop("pg_similarity", None)
        case_result.pop("doc_countries", None)
        case_result.pop("dates", None)
        scored_results.append(case_result)

    scored_results.sort(key=lambda x: x["similarity_score"], reverse=True)
    return scored_results[:limit]

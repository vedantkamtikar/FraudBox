import uuid
import json
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional, Tuple, List
from src.db import get_db_cursor
from src.extraction.extractor import extract_fraud_case
from src.extraction.confidence import calculate_confidence_score
from src.extraction.taxonomy import classify_canonical_category, extract_iocs
from src.alerts import evaluate_and_dispatch_alerts
from src.embeddings import generate_embedding
from src.dedup.signals import parse_date

logger = logging.getLogger(__name__)


def _resolve_case_date(extracted_date: Optional[str], doc_pub_date: Optional[Any]) -> str:
    """Resolve an ISO YYYY-MM-DD incident/reported date from extraction or document publication date."""
    for candidate in (extracted_date, doc_pub_date):
        if not candidate:
            continue
        dt = parse_date(str(candidate))
        if dt:
            return dt.date().isoformat()
    return datetime.now(timezone.utc).date().isoformat()


def find_existing_case_for_group(group_id: str) -> Optional[Dict[str, Any]]:
    """
    Find existing fraud_cases record linked to any document in the given duplicate group.
    """
    sql = """
        SELECT fc.*
        FROM fraud_cases fc
        JOIN fraud_case_links fcl ON fc.case_id = fcl.case_id
        JOIN duplicate_groups dg ON fcl.document_id = dg.document_id
        WHERE dg.group_id = %s
        LIMIT 1;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (group_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def count_case_corroborations(case_id: str) -> int:
    """Return total number of distinct evidence links for a fraud case."""
    sql = "SELECT COUNT(DISTINCT document_id) as cnt FROM fraud_case_links WHERE case_id = %s;"
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (case_id,))
        row = cur.fetchone()
        return row["cnt"] if row else 1


def add_evidence_link(case_id: str, document_id: str, evidence_span: str) -> str:
    """Add a verbatim evidence span link between a case and a document (idempotent)."""
    link_id = str(uuid.uuid4())
    sql = """
        INSERT INTO fraud_case_links (link_id, case_id, document_id, evidence_span)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (case_id, document_id, evidence_span) DO NOTHING;
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute(sql, (link_id, case_id, document_id, evidence_span))
    return link_id


def process_document_into_knowledge_base(
    document: Dict[str, Any],
    group_id: str,
    source_tier: str = "B",
    is_borderline_dedup: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """
    Core Milestone 4 Pipeline Function:
    Extracts structured fraud pattern, links verbatim evidence, applies confidence rubric,
    and merges with existing cases if the document is a corroborating report.
    """
    doc_id = str(document["document_id"])
    extracted = extract_fraud_case(document)

    existing_case = find_existing_case_for_group(group_id)

    if existing_case:
        # Case already exists -> Update pattern with corroborating evidence
        case_id = str(existing_case["case_id"])
        add_evidence_link(case_id, doc_id, extracted.evidence_span)
        corroboration_count = count_case_corroborations(case_id)

        # Merge indicators
        old_indicators = existing_case.get("indicators")
        if isinstance(old_indicators, str):
            try:
                old_indicators = json.loads(old_indicators)
            except Exception:
                old_indicators = []
        old_indicators = old_indicators or []
        combined_indicators = list(dict.fromkeys(old_indicators + extracted.indicators))

        confidence, needs_review = calculate_confidence_score(
            source_tier=source_tier,
            corroboration_count=corroboration_count,
            has_indicators=bool(combined_indicators),
            is_borderline_dedup=is_borderline_dedup,
        )

        resolved_date = _resolve_case_date(extracted.occurred_date, document.get("publication_date"))

        old_iocs = existing_case.get("iocs")
        if isinstance(old_iocs, str):
            try:
                old_iocs = json.loads(old_iocs)
            except Exception:
                old_iocs = {}
        new_iocs = extract_iocs(document.get("clean_text", ""), combined_indicators)
        merged_iocs = {}
        for key in ("urls", "domains", "upi_handles", "crypto_wallets", "malware_families", "impersonated_brands"):
            merged_iocs[key] = sorted(set((old_iocs or {}).get(key, []) + new_iocs.get(key, [])))[:15]

        canonical_cat = existing_case.get("canonical_category") or classify_canonical_category(
            existing_case.get("fraud_type"),
            existing_case.get("mechanism"),
            existing_case.get("payment_method"),
            combined_indicators,
        )

        update_sql = """
            UPDATE fraud_cases
            SET extraction_confidence = %s,
                needs_review = %s,
                indicators = %s,
                canonical_category = %s,
                iocs = %s,
                occurred_date = COALESCE(occurred_date, %s),
                updated_at = CURRENT_TIMESTAMP
            WHERE case_id = %s;
        """
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                update_sql,
                (
                    confidence,
                    needs_review,
                    json.dumps(combined_indicators),
                    canonical_cat,
                    json.dumps(merged_iocs),
                    resolved_date,
                    case_id,
                ),
            )

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (case_id,))
            updated_case = dict(cur.fetchone())

        evaluate_and_dispatch_alerts(
            case_id=case_id,
            case_data=updated_case,
            source_tier=source_tier,
            corroboration_count=corroboration_count,
            is_new_case=False,
        )
        logger.info(f"Updated existing case {case_id}: corroboration_count={corroboration_count}, confidence={confidence}")
        return case_id, updated_case

    else:
        # New pattern -> Create fresh fraud_cases row
        case_id = str(uuid.uuid4())
        confidence, needs_review = calculate_confidence_score(
            source_tier=source_tier,
            corroboration_count=1,
            has_indicators=bool(extracted.indicators),
            is_borderline_dedup=is_borderline_dedup,
        )

        # Generate embedding for the case description
        case_text = f"{extracted.fraud_type}: {extracted.mechanism} Target: {extracted.target}"
        case_emb = generate_embedding(case_text)

        # Preserve document country context if LLM returned city-only geography (e.g. "Mumbai" -> "India - Mumbai")
        normalized_geo = extracted.geography or document.get("country") or "GLOBAL"
        doc_country = (document.get("country") or "").strip()
        if doc_country and doc_country.upper() != "GLOBAL" and doc_country.lower() != normalized_geo.lower() and doc_country.lower() not in normalized_geo.lower():
            normalized_geo = f"{doc_country} - {normalized_geo}"

        resolved_date = _resolve_case_date(extracted.occurred_date, document.get("publication_date"))
        canonical_cat = classify_canonical_category(
            extracted.fraud_type,
            extracted.mechanism,
            extracted.payment_method,
            extracted.indicators,
        )
        iocs = extract_iocs(document.get("clean_text", ""), extracted.indicators)

        insert_sql = """
            INSERT INTO fraud_cases (
                case_id, fraud_type, mechanism, target,
                payment_method, indicators, canonical_category, iocs, geography, occurred_date,
                extraction_confidence, needs_review, schema_version, embedding
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '1.0', %s);
        """
        with get_db_cursor(commit=True) as cur:
            cur.execute(
                insert_sql,
                (
                    case_id,
                    extracted.fraud_type,
                    extracted.mechanism,
                    extracted.target,
                    extracted.payment_method,
                    json.dumps(extracted.indicators),
                    canonical_cat,
                    json.dumps(iocs),
                    normalized_geo,
                    resolved_date,
                    confidence,
                    needs_review,
                    case_emb,
                ),
            )

        # Add primary evidence link (mandatory PRD integrity constraint)
        add_evidence_link(case_id, doc_id, extracted.evidence_span)

        with get_db_cursor(commit=False) as cur:
            cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (case_id,))
            new_case = dict(cur.fetchone())

        evaluate_and_dispatch_alerts(
            case_id=case_id,
            case_data=new_case,
            source_tier=source_tier,
            corroboration_count=1,
            is_new_case=True,
        )
        logger.info(f"Created new fraud case {case_id}: confidence={confidence}")
        return case_id, new_case

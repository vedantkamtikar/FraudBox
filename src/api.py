import os
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from src.db import get_db_cursor, is_postgres_available
from src.retrieval.search import hybrid_search_fraud_cases, parse_natural_language_query
from src.pipeline.runner import run_source_pipeline

app = FastAPI(
    title="FraudBox Intelligence Terminal API",
    description="High-density B2B API for Fraud Intelligence Corpus & Knowledge Base",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SearchRequest(BaseModel):
    query: str
    limit: Optional[int] = 10
    tier: Optional[str] = None
    geography: Optional[str] = None


class ReviewUpdateRequest(BaseModel):
    needs_review: bool
    notes: Optional[str] = None


class SweepRequest(BaseModel):
    tier: Optional[str] = None
    limit: int = 3
    query: Optional[str] = None


class CaseUpdateRequest(BaseModel):
    fraud_type: Optional[str] = None
    canonical_category: Optional[str] = None
    mechanism: Optional[str] = None
    target: Optional[str] = None
    payment_method: Optional[str] = None
    geography: Optional[str] = None
    occurred_date: Optional[str] = None
    indicators: Optional[List[str]] = None
    needs_review: Optional[bool] = None


class SourceCreateRequest(BaseModel):
    name: str
    category: str = "news"
    tier: str = "B"
    collection_method: str = "rss"
    domain: Optional[str] = None
    country: Optional[str] = "GLOBAL"
    search_query: str
    frequency: str = "24h"
    enabled: bool = True


class SourceUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    tier: Optional[str] = None
    frequency: Optional[str] = None
    search_query: Optional[str] = None


class ScenarioGenerateRequest(BaseModel):
    case_id: str
    difficulty: str = "medium"


@app.get("/api/health")
def health_check():
    pg_active = is_postgres_available()
    return {
        "status": "HEALTHY",
        "system": "FraudBox Enterprise Terminal",
        "env": "POSTGRES-PGVECTOR" if pg_active else "LOCAL-STANDALONE",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "db": "PostgreSQL + pgvector" if pg_active else "fraudbox.db (SQLite WAL Mode)",
    }


@app.get("/api/stats")
def get_system_stats():
    """Return high-density operational telemetry for the dashboard."""
    stats = {}
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT COUNT(*) as count FROM documents;")
        stats["total_documents"] = cur.fetchone()["count"]

        cur.execute("SELECT COUNT(*) as count, AVG(extraction_confidence) as avg_conf FROM fraud_cases;")
        case_agg = cur.fetchone()
        stats["total_cases"] = case_agg["count"]
        avg_conf = case_agg["avg_conf"]
        stats["confidence_avg"] = round(float(avg_conf), 3) if avg_conf is not None else 0.0

        cur.execute("SELECT COUNT(*) as count FROM fraud_cases WHERE needs_review = 1 OR needs_review = TRUE;")
        stats["needs_review_count"] = cur.fetchone()["count"]

        cur.execute("SELECT COUNT(*) as count FROM sources;")
        stats["total_sources"] = cur.fetchone()["count"]

        cur.execute("SELECT COUNT(*) as count FROM sources WHERE enabled = 1 OR enabled = TRUE;")
        stats["active_sources"] = cur.fetchone()["count"]

        cur.execute("SELECT COUNT(*) as count FROM fraud_case_links;")
        stats["total_evidence_links"] = cur.fetchone()["count"]

        cur.execute("SELECT COUNT(DISTINCT group_id) as count FROM duplicate_groups;")
        stats["duplicate_groups"] = cur.fetchone()["count"]

        cur.execute("""
            SELECT status, COUNT(*) as count
            FROM collection_runs
            GROUP BY status;
        """)
        runs_status = {r["status"]: r["count"] for r in cur.fetchall()}
        stats["runs_status"] = runs_status

        cur.execute("""
            SELECT COALESCE(canonical_category, 'Unclassified') as category, COUNT(*) as count
            FROM fraud_cases
            GROUP BY COALESCE(canonical_category, 'Unclassified')
            ORDER BY count DESC;
        """)
        stats["category_breakdown"] = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT substr(COALESCE(occurred_date, created_at), 1, 10) as date_bucket, COUNT(*) as count
            FROM fraud_cases
            GROUP BY substr(COALESCE(occurred_date, created_at), 1, 10)
            ORDER BY date_bucket DESC
            LIMIT 14;
        """)
        stats["timeline"] = list(reversed([dict(r) for r in cur.fetchall()]))

        cur.execute("SELECT COUNT(*) as count FROM alert_events;")
        stats["alerts_count"] = cur.fetchone()["count"]

        cur.execute("SELECT COUNT(*) as count FROM synthetic_scenarios;")
        stats["scenarios_count"] = cur.fetchone()["count"]

    cases_cnt = stats["total_cases"] or 1
    stats["corroboration_ratio"] = round(stats["total_evidence_links"] / cases_cnt, 2)
    stats["needs_review_threshold"] = 0.60
    return stats


@app.get("/api/cases")
def list_cases(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    needs_review: Optional[bool] = None,
    fraud_type: Optional[str] = None,
    category: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
):
    """Return list of structured fraud cases with evidence count and source tiers."""
    offset = (page - 1) * limit
    where_clauses = []
    params = []

    if needs_review is not None:
        where_clauses.append("fc.needs_review = %s")
        params.append(1 if needs_review else 0)

    if fraud_type:
        where_clauses.append("fc.fraud_type LIKE %s")
        params.append(f"%{fraud_type}%")

    if category:
        where_clauses.append("fc.canonical_category = %s")
        params.append(category)

    if date_from:
        where_clauses.append("substr(COALESCE(fc.occurred_date, fc.created_at), 1, 10) >= %s")
        params.append(date_from[:10])

    if date_to:
        where_clauses.append("substr(COALESCE(fc.occurred_date, fc.created_at), 1, 10) <= %s")
        params.append(date_to[:10])

    if search:
        where_clauses.append("(fc.fraud_type LIKE %s OR fc.mechanism LIKE %s OR fc.target LIKE %s OR fc.geography LIKE %s)")
        params.extend([f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%"])

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    sql = f"""
        SELECT 
            fc.case_id, fc.fraud_type, fc.canonical_category, fc.mechanism, fc.target,
            fc.payment_method, fc.indicators, fc.iocs, fc.geography, fc.occurred_date,
            fc.extraction_confidence, fc.needs_review, fc.schema_version, fc.created_at,
            COUNT(fcl.link_id) as corroboration_count,
            MAX(d.publication_date) as latest_published_at
        FROM fraud_cases fc
        LEFT JOIN fraud_case_links fcl ON fc.case_id = fcl.case_id
        LEFT JOIN documents d ON fcl.document_id = d.document_id
        {where_sql}
        GROUP BY fc.case_id
        ORDER BY fc.created_at DESC
        LIMIT %s OFFSET %s;
    """
    params.extend([limit, offset])

    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, tuple(params))
        rows = cur.fetchall()

        # Get all distinct tiers for each case
        case_ids = [r["case_id"] for r in rows]
        tiers_by_case = {}
        if case_ids:
            cur.execute("""
                SELECT fcl.case_id, d.source_tier
                FROM fraud_case_links fcl
                JOIN documents d ON fcl.document_id = d.document_id
            """)
            for tr in cur.fetchall():
                c_id = tr["case_id"]
                if c_id not in tiers_by_case:
                    tiers_by_case[c_id] = set()
                if tr.get("source_tier"):
                    tiers_by_case[c_id].add(tr["source_tier"].upper())

    results = []
    for r in rows:
        c_dict = dict(r)
        for json_col, default_val in (("indicators", []), ("iocs", {})):
            if isinstance(c_dict.get(json_col), str):
                try:
                    c_dict[json_col] = json.loads(c_dict[json_col])
                except Exception:
                    c_dict[json_col] = default_val
        c_dict["source_tiers"] = sorted(list(tiers_by_case.get(c_dict["case_id"], [])))
        c_dict["display_date"] = c_dict.get("occurred_date") or c_dict.get("latest_published_at") or c_dict.get("created_at")
        results.append(c_dict)

    return {
        "items": results,
        "page": page,
        "limit": limit,
        "total": len(results),
    }


@app.get("/api/cases/{case_id}")
def get_case_detail(case_id: str):
    """Return comprehensive case details, all linked documents, and verbatim evidence spans."""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (case_id,))
        case_row = cur.fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Fraud case not found")

        case = dict(case_row)
        for json_col, default_val in (("indicators", []), ("iocs", {})):
            if isinstance(case.get(json_col), str):
                try:
                    case[json_col] = json.loads(case[json_col])
                except Exception:
                    case[json_col] = default_val

        # Fetch evidence links with document details
        links_sql = """
            SELECT 
                fcl.link_id, fcl.document_id, fcl.evidence_span, fcl.extraction_timestamp,
                d.url as doc_url, d.title as doc_title, d.publisher, d.source_tier,
                d.publication_date, d.content_hash, d.country, d.clean_text
            FROM fraud_case_links fcl
            JOIN documents d ON fcl.document_id = d.document_id
            WHERE fcl.case_id = %s
            ORDER BY fcl.extraction_timestamp DESC;
        """
        cur.execute(links_sql, (case_id,))
        links = [dict(r) for r in cur.fetchall()]

    case["evidence_links"] = links
    case["corroboration_count"] = len(links)
    case["source_tiers"] = sorted(list(set(l["source_tier"] for l in links if l.get("source_tier"))))
    pub_dates = [str(l["publication_date"]) for l in links if l.get("publication_date")]
    case["latest_published_at"] = max(pub_dates) if pub_dates else None
    case["display_date"] = case.get("occurred_date") or case["latest_published_at"] or case.get("created_at")
    return case


@app.post("/api/cases/{case_id}/review")
def update_case_review(case_id: str, req: ReviewUpdateRequest):
    """Mark a case as reviewed or update needs_review flag."""
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            "UPDATE fraud_cases SET needs_review = %s, updated_at = CURRENT_TIMESTAMP WHERE case_id = %s;",
            (1 if req.needs_review else 0, case_id),
        )
    return {"status": "SUCCESS", "case_id": case_id, "needs_review": req.needs_review}


@app.patch("/api/cases/{case_id}")
def edit_case(case_id: str, req: CaseUpdateRequest):
    """Analyst curation endpoint to edit extracted fields and refresh embeddings."""
    from src.extraction.taxonomy import classify_canonical_category
    from src.embeddings import generate_embedding

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (case_id,))
        existing = cur.fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Fraud case not found")

    merged = dict(existing)
    updates = req.model_dump(exclude_none=True)
    if not updates:
        return get_case_detail(case_id)

    for k, v in updates.items():
        merged[k] = v

    if "canonical_category" not in updates:
        inds = merged.get("indicators")
        if isinstance(inds, str):
            try:
                inds = json.loads(inds)
            except Exception:
                inds = []
        merged["canonical_category"] = classify_canonical_category(
            merged.get("fraud_type"), merged.get("mechanism"), merged.get("payment_method"), inds
        )

    set_clauses = []
    params = []
    for field in ("fraud_type", "canonical_category", "mechanism", "target", "payment_method", "geography", "occurred_date"):
        if field in updates or field == "canonical_category":
            set_clauses.append(f"{field} = %s")
            params.append(merged.get(field))
    if "indicators" in updates:
        set_clauses.append("indicators = %s")
        params.append(json.dumps(updates["indicators"]))
    if "needs_review" in updates:
        set_clauses.append("needs_review = %s")
        params.append(1 if updates["needs_review"] else 0)
    if any(k in updates for k in ("fraud_type", "mechanism", "target")):
        case_text = f"{merged.get('fraud_type', '')}: {merged.get('mechanism', '')} Target: {merged.get('target', '')}"
        set_clauses.append("embedding = %s")
        params.append(generate_embedding(case_text))

    set_clauses.append("updated_at = CURRENT_TIMESTAMP")
    params.append(case_id)

    with get_db_cursor(commit=True) as cur:
        cur.execute(f"UPDATE fraud_cases SET {', '.join(set_clauses)} WHERE case_id = %s;", tuple(params))

    return get_case_detail(case_id)


@app.post("/api/cases/{source_case_id}/merge/{target_case_id}")
def merge_cases(source_case_id: str, target_case_id: str):
    """Merge a duplicate case into target_case_id, transferring all verbatim evidence links."""
    if source_case_id == target_case_id:
        raise HTTPException(status_code=400, detail="Cannot merge a case into itself")

    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (source_case_id,))
        src_case = cur.fetchone()
        cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (target_case_id,))
        tgt_case = cur.fetchone()
        if not src_case or not tgt_case:
            raise HTTPException(status_code=404, detail="Source or target fraud case not found")

        cur.execute("SELECT link_id, document_id, evidence_span FROM fraud_case_links WHERE case_id = %s;", (source_case_id,))
        src_links = cur.fetchall()
        for lnk in src_links:
            cur.execute(
                """
                INSERT INTO fraud_case_links (link_id, case_id, document_id, evidence_span)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (case_id, document_id, evidence_span) DO NOTHING;
                """,
                (lnk["link_id"], target_case_id, lnk["document_id"], lnk["evidence_span"]),
            )
        cur.execute("DELETE FROM fraud_case_links WHERE case_id = %s;", (source_case_id,))
        cur.execute("DELETE FROM alert_events WHERE case_id = %s;", (source_case_id,))
        cur.execute("DELETE FROM synthetic_scenarios WHERE case_id = %s;", (source_case_id,))
        cur.execute("DELETE FROM fraud_cases WHERE case_id = %s;", (source_case_id,))
        cur.execute("UPDATE fraud_cases SET updated_at = CURRENT_TIMESTAMP WHERE case_id = %s;", (target_case_id,))

    return {"status": "MERGED", "deleted_case_id": source_case_id, "target_case": get_case_detail(target_case_id)}


@app.delete("/api/cases/{case_id}")
def delete_case(case_id: str):
    """Dismiss and delete a false-positive fraud case and its links."""
    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT case_id FROM fraud_cases WHERE case_id = %s;", (case_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Fraud case not found")
        cur.execute("DELETE FROM fraud_case_links WHERE case_id = %s;", (case_id,))
        cur.execute("DELETE FROM alert_events WHERE case_id = %s;", (case_id,))
        cur.execute("DELETE FROM synthetic_scenarios WHERE case_id = %s;", (case_id,))
        cur.execute("DELETE FROM fraud_cases WHERE case_id = %s;", (case_id,))
    return {"status": "DELETED", "case_id": case_id}


@app.post("/api/search")
def search_cases(req: SearchRequest):
    """Execute hybrid semantic + structured retrieval query."""
    explicit_filters = {}
    if req.tier:
        explicit_filters["tiers"] = [req.tier.upper()]
    if req.geography:
        explicit_filters["geography"] = req.geography

    results = hybrid_search_fraud_cases(
        query_text=req.query,
        explicit_filters=explicit_filters,
        limit=req.limit or 10,
    )
    parsed_semantic, parsed_filters = parse_natural_language_query(req.query)

    return {
        "query": req.query,
        "parsed_semantic_core": parsed_semantic,
        "extracted_filters": parsed_filters,
        "results_count": len(results),
        "results": results,
    }


@app.get("/api/sources")
def list_sources(category: Optional[str] = None, tier: Optional[str] = None):
    """Return all 73 configured sources from registry."""
    where_clauses = []
    params = []

    if category:
        where_clauses.append("category = %s")
        params.append(category)
    if tier:
        where_clauses.append("tier = %s")
        params.append(tier.upper())

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    sql = f"""
        SELECT 
            source_id, name, domain, category, tier, country,
            collection_method, frequency, enabled, status,
            last_success_at, last_attempt_at, last_error
        FROM sources
        {where_sql}
        ORDER BY tier ASC, name ASC;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, tuple(params))
        sources = [dict(r) for r in cur.fetchall()]

    return {"total": len(sources), "sources": sources}


@app.post("/api/sources")
def create_source(req: SourceCreateRequest):
    """Register a custom ingestion source in the registry."""
    from src.registry import register_source
    created = register_source(
        name=req.name,
        category=req.category,
        tier=req.tier.upper(),
        collection_method=req.collection_method.lower(),
        domain=req.domain,
        country=req.country,
        search_query=req.search_query,
        frequency=req.frequency,
        enabled=req.enabled,
    )
    return {"status": "CREATED", "source": created}


@app.patch("/api/sources/{source_id}")
def update_source_config(source_id: str, req: SourceUpdateRequest):
    """Update source enabled status, tier, frequency, or search query."""
    updates = req.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No update fields supplied")
    clauses = []
    params = []
    if "enabled" in updates:
        clauses.append("enabled = %s")
        params.append(1 if updates["enabled"] else 0)
    if "tier" in updates:
        clauses.append("tier = %s")
        params.append(updates["tier"].upper())
    if "frequency" in updates:
        clauses.append("frequency = %s")
        params.append(updates["frequency"])
    if "search_query" in updates:
        clauses.append("search_query = %s")
        params.append(updates["search_query"])
    clauses.append("updated_at = CURRENT_TIMESTAMP")
    params.append(source_id)

    with get_db_cursor(commit=True) as cur:
        cur.execute(f"UPDATE sources SET {', '.join(clauses)} WHERE source_id = %s;", tuple(params))
        cur.execute("SELECT * FROM sources WHERE source_id = %s;", (source_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Source not found")
    return {"status": "UPDATED", "source": dict(row)}


@app.get("/api/alerts")
def list_alerts(limit: int = Query(30, ge=1, le=200)):
    """Return high-priority fraud alerts triggered by Tier S advisories or corroboration spikes."""
    sql = """
        SELECT ae.*, fc.fraud_type, fc.canonical_category, fc.geography, fc.occurred_date
        FROM alert_events ae
        LEFT JOIN fraud_cases fc ON ae.case_id = fc.case_id
        ORDER BY ae.created_at DESC
        LIMIT %s;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (limit,))
        alerts = [dict(r) for r in cur.fetchall()]
    return {"total": len(alerts), "alerts": alerts}


@app.post("/api/scenarios/generate")
def create_scenario(req: ScenarioGenerateRequest):
    """Phase 3 Entry Point: Synthesize an adversarial evaluation scenario for a fraud case."""
    from src.scenarios.generator import generate_scenario_for_case
    try:
        return generate_scenario_for_case(req.case_id, difficulty=req.difficulty)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/scenarios")
def get_scenarios(case_id: Optional[str] = None, limit: int = Query(20, ge=1, le=100)):
    """List synthesized adversarial fraud scenarios."""
    from src.scenarios.generator import list_scenarios
    items = list_scenarios(case_id=case_id, limit=limit)
    return {"total": len(items), "scenarios": items}


@app.get("/api/runs")
def list_collection_runs(limit: int = Query(30, ge=1, le=200)):
    """Return recent collection_runs audit records joined with source metadata."""
    sql = """
        SELECT
            cr.run_id, cr.source_id, cr.started_at, cr.ended_at,
            cr.discovered, cr.retrieved, cr.relevant, cr.duplicates,
            cr.new, cr.failures, cr.errors, cr.status,
            s.name as source_name, s.tier as source_tier, s.collection_method
        FROM collection_runs cr
        LEFT JOIN sources s ON cr.source_id = s.source_id
        ORDER BY cr.started_at DESC
        LIMIT %s;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (limit,))
        runs = [dict(r) for r in cur.fetchall()]
    return {"total": len(runs), "runs": runs}


def _get_or_create_web_scan_source(query: str, tier: str = "B") -> str:
    """Return an active search source record configured with the ad-hoc web scan query."""
    import uuid
    name = "Live Web Scan"
    with get_db_cursor(commit=True) as cur:
        cur.execute("SELECT source_id FROM sources WHERE name = %s LIMIT 1;", (name,))
        row = cur.fetchone()
        if row:
            source_id = str(row["source_id"])
            cur.execute(
                "UPDATE sources SET search_query = %s, tier = %s, enabled = 1, updated_at = CURRENT_TIMESTAMP WHERE source_id = %s;",
                (query, tier.upper(), source_id),
            )
            return source_id

        source_id = str(uuid.uuid4())
        cur.execute(
            """
            INSERT INTO sources (
                source_id, name, domain, category, tier, country,
                collection_method, search_query, frequency, enabled, status
            )
            VALUES (%s, %s, 'google.serper.dev', 'news', %s, 'GLOBAL', 'search', %s, '24h', 1, 'IDLE');
            """,
            (source_id, name, tier.upper(), query),
        )
        return source_id


_SCAN_DEFAULTS: Dict[str, Any] = {
    "job_id": None,
    "status": "IDLE",
    "mode": None,
    "query": None,
    "tier": None,
    "sources_scanned": 0,
    "discovered": 0,
    "relevant": 0,
    "new": 0,
    "extracted_cases": 0,
    "errors": [],
}


def _load_latest_scan_state() -> Dict[str, Any]:
    """Load the most recent scan_jobs row from DB so status survives restarts."""
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM scan_jobs ORDER BY started_at DESC LIMIT 1;")
        row = cur.fetchone()
    if not row:
        return dict(_SCAN_DEFAULTS)
    data = dict(row)
    errs = data.get("errors")
    if isinstance(errs, str):
        try:
            data["errors"] = json.loads(errs)
        except Exception:
            data["errors"] = []
    elif errs is None:
        data["errors"] = []
    return data


def _save_scan_state(job_id: str, fields: Dict[str, Any], create: bool = False):
    """Create or update a persistent scan_jobs record."""
    if create:
        sql = """
            INSERT INTO scan_jobs (
                job_id, mode, query, tier, status,
                sources_scanned, discovered, relevant, new, extracted_cases, errors, started_at, ended_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
        """
        params = (
            job_id,
            fields.get("mode") or "registry_sweep",
            fields.get("query"),
            fields.get("tier"),
            fields.get("status", "RUNNING"),
            fields.get("sources_scanned", 0),
            fields.get("discovered", 0),
            fields.get("relevant", 0),
            fields.get("new", 0),
            fields.get("extracted_cases", 0),
            json.dumps(fields.get("errors", [])),
            fields.get("started_at") or datetime.now(timezone.utc).isoformat(),
            fields.get("ended_at"),
        )
    else:
        sql = """
            UPDATE scan_jobs
            SET status = %s,
                mode = %s,
                query = %s,
                tier = %s,
                sources_scanned = %s,
                discovered = %s,
                relevant = %s,
                new = %s,
                extracted_cases = %s,
                errors = %s,
                ended_at = %s
            WHERE job_id = %s;
        """
        params = (
            fields.get("status", "COMPLETED"),
            fields.get("mode") or "registry_sweep",
            fields.get("query"),
            fields.get("tier"),
            fields.get("sources_scanned", 0),
            fields.get("discovered", 0),
            fields.get("relevant", 0),
            fields.get("new", 0),
            fields.get("extracted_cases", 0),
            json.dumps(fields.get("errors", [])),
            fields.get("ended_at") or datetime.now(timezone.utc).isoformat(),
            job_id,
        )
    with get_db_cursor(commit=True) as cur:
        cur.execute(sql, params)


def _execute_sweep_worker(job_id: str, tier: Optional[str], limit: int, query: Optional[str]):
    """Run web scan or multi-source sweep in background and persist scan_jobs telemetry."""
    from src.scheduler import FraudBoxScheduler

    try:
        if query:
            src_id = _get_or_create_web_scan_source(query, tier=tier or "B")
            state = run_source_pipeline(src_id)
            stats = state.get("stats", {})
            errors = state.get("errors", [])
            _save_scan_state(job_id, {
                "status": "COMPLETED" if not errors else "FAILED",
                "mode": "web_query",
                "query": query,
                "tier": tier or "ALL",
                "sources_scanned": 1,
                "discovered": stats.get("discovered", 0),
                "relevant": stats.get("relevant", 0),
                "new": stats.get("new", 0),
                "extracted_cases": len(state.get("extracted_cases", [])),
                "errors": errors,
                "ended_at": datetime.now(timezone.utc).isoformat(),
            })
        else:
            sched = FraudBoxScheduler()
            results = sched.run_once(tier=tier, limit=max(1, min(limit, 15)))
            errors = [err for r in results for err in r.get("errors", [])]
            _save_scan_state(job_id, {
                "status": "COMPLETED" if not errors else "PARTIAL",
                "mode": "registry_sweep",
                "query": None,
                "tier": tier or "ALL",
                "sources_scanned": len(results),
                "discovered": sum(r.get("stats", {}).get("discovered", 0) for r in results),
                "relevant": sum(r.get("stats", {}).get("relevant", 0) for r in results),
                "new": sum(r.get("stats", {}).get("new", 0) for r in results),
                "extracted_cases": sum(r.get("stats", {}).get("extracted", 0) for r in results),
                "errors": errors[:5],
                "ended_at": datetime.now(timezone.utc).isoformat(),
            })
    except Exception as e:
        _save_scan_state(job_id, {
            "status": "FAILED",
            "mode": "web_query" if query else "registry_sweep",
            "query": query,
            "tier": tier or "ALL",
            "errors": [str(e)],
            "ended_at": datetime.now(timezone.utc).isoformat(),
        })


@app.get("/api/collect/status")
def get_scan_status():
    """Return persisted status and telemetry of the active or most recent web scan."""
    return _load_latest_scan_state()


@app.post("/api/collect/sweep")
def trigger_web_sweep(req: SweepRequest, background_tasks: BackgroundTasks):
    """Launch an ad-hoc live web scan or multi-source sweep asynchronously."""
    import uuid

    latest = _load_latest_scan_state()
    if latest.get("status") == "RUNNING":
        return latest

    tier = req.tier.upper() if req.tier and req.tier.upper() in ("S", "A", "B", "C") else None
    clean_query = req.query.strip() if req.query and req.query.strip() else None
    job_id = str(uuid.uuid4())
    payload = {
        "job_id": job_id,
        "status": "RUNNING",
        "mode": "web_query" if clean_query else "registry_sweep",
        "query": clean_query,
        "tier": tier or "ALL",
        "sources_scanned": 0,
        "discovered": 0,
        "relevant": 0,
        "new": 0,
        "extracted_cases": 0,
        "errors": [],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "ended_at": None,
    }
    _save_scan_state(job_id, payload, create=True)
    background_tasks.add_task(_execute_sweep_worker, job_id, tier, req.limit, clean_query)
    return payload


@app.post("/api/collect/{source_id}")
def trigger_collection(source_id: str):
    """Trigger the full LangGraph collection/dedup/extraction pipeline for one source."""
    try:
        state = run_source_pipeline(source_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {
        "status": "COMPLETED" if not state.get("errors") else "FAILED",
        "run_id": state.get("run_id"),
        "stats": state.get("stats", {}),
        "extracted_count": len(state.get("extracted_cases", [])),
        "errors": state.get("errors", []),
    }


# Mount static files for the dashboard frontend if directory exists
static_dir = Path(__file__).resolve().parent.parent / "static"
static_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/")
def serve_dashboard():
    """Serve the single page application HTML."""
    from fastapi.responses import FileResponse
    index_file = static_dir / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {
        "app": "FraudBox Enterprise API",
        "docs": "/docs",
        "status": "Dashboard frontend is being compiled to /static/index.html",
    }

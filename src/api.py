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

    if search:
        where_clauses.append("(fc.fraud_type LIKE %s OR fc.mechanism LIKE %s OR fc.target LIKE %s OR fc.geography LIKE %s)")
        params.extend([f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%"])

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    sql = f"""
        SELECT 
            fc.case_id, fc.fraud_type, fc.mechanism, fc.target,
            fc.payment_method, fc.indicators, fc.geography, fc.occurred_date,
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
        # Parse indicators JSON
        if isinstance(c_dict.get("indicators"), str):
            try:
                c_dict["indicators"] = json.loads(c_dict["indicators"])
            except Exception:
                c_dict["indicators"] = []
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
        if isinstance(case.get("indicators"), str):
            try:
                case["indicators"] = json.loads(case["indicators"])
            except Exception:
                case["indicators"] = []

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


_LAST_SCAN_STATE: Dict[str, Any] = {
    "status": "IDLE",
    "mode": None,
    "sources_scanned": 0,
    "discovered": 0,
    "relevant": 0,
    "new": 0,
    "extracted_cases": 0,
    "errors": [],
}


def _execute_sweep_worker(tier: Optional[str], limit: int, query: Optional[str]):
    """Run web scan or multi-source sweep in background and update _LAST_SCAN_STATE."""
    from src.scheduler import FraudBoxScheduler

    try:
        if query:
            src_id = _get_or_create_web_scan_source(query, tier=tier or "B")
            state = run_source_pipeline(src_id)
            stats = state.get("stats", {})
            errors = state.get("errors", [])
            _LAST_SCAN_STATE.update({
                "status": "COMPLETED" if not errors else "FAILED",
                "mode": "web_query",
                "query": query,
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
            _LAST_SCAN_STATE.update({
                "status": "COMPLETED" if not errors else "PARTIAL",
                "mode": "registry_sweep",
                "tier": tier or "ALL",
                "sources_scanned": len(results),
                "discovered": sum(r.get("stats", {}).get("discovered", 0) for r in results),
                "relevant": sum(r.get("stats", {}).get("relevant", 0) for r in results),
                "new": sum(r.get("stats", {}).get("new", 0) for r in results),
                "extracted_cases": sum(r.get("stats", {}).get("relevant", 0) for r in results),
                "errors": errors[:5],
                "ended_at": datetime.now(timezone.utc).isoformat(),
            })
    except Exception as e:
        _LAST_SCAN_STATE.update({
            "status": "FAILED",
            "errors": [str(e)],
            "ended_at": datetime.now(timezone.utc).isoformat(),
        })


@app.get("/api/collect/status")
def get_scan_status():
    """Return status and telemetry of the active or most recent web scan."""
    return _LAST_SCAN_STATE


@app.post("/api/collect/sweep")
def trigger_web_sweep(req: SweepRequest, background_tasks: BackgroundTasks):
    """Launch an ad-hoc live web scan or multi-source sweep asynchronously."""
    if _LAST_SCAN_STATE.get("status") == "RUNNING":
        return _LAST_SCAN_STATE

    tier = req.tier.upper() if req.tier and req.tier.upper() in ("S", "A", "B", "C") else None
    clean_query = req.query.strip() if req.query and req.query.strip() else None

    _LAST_SCAN_STATE.update({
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
    })
    background_tasks.add_task(_execute_sweep_worker, tier, req.limit, clean_query)
    return _LAST_SCAN_STATE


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

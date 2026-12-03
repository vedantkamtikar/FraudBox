import io
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from src.api import app
from src.db import get_db_cursor
from src.registry import register_source
from src.pipeline.runner import run_source_pipeline
from src.collectors.search import fetch_search_news, _normalize_search_query
from src.collectors.ocr import extract_text_from_pdf
from src.scheduler import FraudBoxScheduler
from src.retrieval.search import parse_natural_language_query


def test_e2e_pipeline():
    print("=" * 70)
    print("RUNNING E2E INTEGRATION TEST: FULL DAG, SERPER, OCR, SCHEDULER, API")
    print("=" * 70)

    # 1. Verify Search Query Normalization & Live Serper Collector
    print("\n[Step 1] Testing Serper search normalization and live API collection...")
    norm_q = _normalize_search_query("https://www.ftc.gov/", domain="ftc.gov")
    assert norm_q.startswith("site:ftc.gov"), f"Unexpected normalized query: {norm_q}"
    serper_items = fetch_search_news(
        query="UPI QR fraud India advisory",
        source_tier="S",
        country="IN",
        domain="rbi.org.in",
        publisher_name="Serper Verification",
        save_raw=True,
    )
    print(f"  -> Live Serper collector returned {len(serper_items)} item(s)")
    assert len(serper_items) > 0, "Expected live Serper search items!"

    # 2. Verify Full End-to-End LangGraph Pipeline (Fetch -> Clean -> Filter -> Embed -> Store -> Dedup -> Extract -> Finalize)
    print("\n[Step 2] Running unified run_source_pipeline() with deterministic RSS/Search payload...")
    unique_slug = uuid.uuid4().hex[:8]
    src = register_source(
        name=f"E2E Test Regulator {unique_slug}",
        domain="example-regulator.org",
        category="regulator",
        tier="S",
        country="IN",
        collection_method="rss",
        search_query="https://example-regulator.org/rss.xml",
        frequency="12h",
        enabled=True,
    )
    mock_items = [
        {
            "url": f"https://example-regulator.org/advisory-{unique_slug}",
            "title": f"Advisory: Real-Time UPI Mandate Scam Targeting Retail Consumers ({unique_slug})",
            "abstract": (
                f"MUMBAI - Financial fraud investigators warned customers today about a new UPI mandate "
                f"phishing scam ({unique_slug}) where attackers trick victims into approving unauthorized collect requests."
            ),
            "published_date": "2026-11-30T10:00:00Z",
            "publisher": "E2E Test Regulator",
            "document_type": "rss_article",
            "country": "IN",
            "raw_content": None,
        }
    ]
    with patch("src.pipeline.graph.fetch_rss_feed", return_value=mock_items):
        state = run_source_pipeline(str(src["source_id"]))

    assert not state.get("errors"), f"Pipeline returned errors: {state.get('errors')}"
    assert len(state.get("extracted_cases", [])) >= 1, "extract_node did not produce extracted_cases!"
    case_id = state["extracted_cases"][0]["case_id"]
    print(f"  -> Full DAG completed: run_id={state['run_id']}, case_id={case_id}")

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM collection_runs WHERE run_id = %s;", (state["run_id"],))
        run_row = cur.fetchone()
        assert run_row and run_row["status"] == "COMPLETED"
        cur.execute("SELECT COUNT(*) as cnt FROM fraud_case_links WHERE case_id = %s;", (case_id,))
        assert cur.fetchone()["cnt"] >= 1, "Extracted case lacks fraud_case_links row!"

    # 3. Verify PDF Extraction (no fake placeholder returned on invalid/empty PDF)
    print("\n[Step 3] Testing OCR safety fallback...")
    assert extract_text_from_pdf(b"") == ""
    with patch("src.collectors.ocr._ocr_with_gemini_pdf", return_value=""):
        res_empty = extract_text_from_pdf(b"%PDF-1.4\n%%EOF")
        assert "Scanned PDF circular text extracted via OCR." not in res_empty

    # 4. Verify Scheduler wires run_source_pipeline (not stub)
    print("\n[Step 4] Testing FraudBoxScheduler job registration...")
    sched = FraudBoxScheduler()
    sched.schedule_source_jobs(tier="S")
    jobs = sched.scheduler.get_jobs()
    assert len(jobs) > 0, "Expected Tier S scheduled jobs!"
    assert jobs[0].func == run_source_pipeline, f"Expected run_source_pipeline, got {jobs[0].func}"
    print(f"  -> Verified {len(jobs)} scheduled Tier S job(s) mapped to run_source_pipeline")

    # 5. Verify Query Parser Enhancements
    print("\n[Step 5] Testing upgraded natural-language query parser...")
    core, filters = parse_natural_language_query("wire fraud attacks in UK in the last 14 days, tier A or B")
    assert filters.get("geography") == "uk"
    assert filters.get("days") == 14
    assert filters.get("tiers") == ["A", "B"]

    # 6. Verify Live FastAPI Endpoints & Detail Hydration
    print("\n[Step 6] Verifying FastAPI endpoints via TestClient...")
    client = TestClient(app)
    r_health = client.get("/api/health")
    assert r_health.status_code == 200 and r_health.json()["status"] == "HEALTHY"

    r_stats = client.get("/api/stats")
    assert r_stats.status_code == 200
    stats_json = r_stats.json()
    assert stats_json["total_cases"] >= 1
    assert stats_json["needs_review_threshold"] == 0.60

    r_detail = client.get(f"/api/cases/{case_id}")
    assert r_detail.status_code == 200
    assert len(r_detail.json()["evidence_links"]) >= 1

    r_runs = client.get("/api/runs?limit=5")
    assert r_runs.status_code == 200 and r_runs.json()["total"] >= 1
    print("  -> All FastAPI endpoints verified with live DB data.")

    print("\n" + "=" * 70)
    print("SUCCESS: ALL E2E INTEGRATION CHECKS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    test_e2e_pipeline()

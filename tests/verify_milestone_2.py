import sys
import uuid
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import get_db_cursor
from src.registry import register_source, list_sources
from src.pipeline.graph import pipeline_graph


def test_milestone_2():
    print("=" * 65)
    print("RUNNING MILESTONE 2 VERIFICATION TEST: arXiv VERTICAL SLICE")
    print("=" * 65)

    # 1. Identify or register the arXiv source
    print("\n[Step 1] Locating arXiv source in registry...")
    sources = list_sources()
    arxiv_source = next((s for s in sources if "arxiv" in s["name"].lower()), None)
    
    if not arxiv_source:
        print("  -> Registering arXiv source...")
        arxiv_source = register_source(
            name="arXiv CS & Stats (Fraud Detection)",
            domain="arxiv.org",
            category="research",
            tier="B",
            country="GLOBAL",
            collection_method="api",
            search_query='cat:cs.CR AND (ti:fraud OR abs:"fraud detection" OR abs:"financial fraud")',
            frequency="24h",
            enabled=True,
        )
    print(f"  -> Using arXiv source [{arxiv_source['source_id']}]: {arxiv_source['name']}")

    # 2. Run LangGraph pipeline against arXiv
    print("\n[Step 2] Executing LangGraph pipeline DAG against arXiv...")
    initial_state = {
        "source": arxiv_source,
        "raw_items": [],
        "clean_items": [],
        "relevant_items": [],
        "embedded_items": [],
        "stored_items": [],
        "stats": {},
        "errors": [],
    }

    final_state = pipeline_graph.invoke(initial_state)
    run_id = final_state.get("run_id")
    stats = final_state.get("stats", {})
    stored_items = final_state.get("stored_items", [])
    errors = final_state.get("errors", [])

    print(f"\n[Step 3] Pipeline execution completed with run_id: {run_id}")
    print(f"  -> Errors encountered: {len(errors)}")
    if errors:
        for err in errors:
            print(f"     ! {err}")
    print(f"  -> Stats: {stats}")

    assert not errors, f"Pipeline completed with errors: {errors}"
    assert len(stored_items) > 0, "No documents were stored into the database!"

    # 4. Verify documents in database
    import json
    print("\n[Step 4] Verifying stored rows in 'documents' table...")
    with get_db_cursor(commit=False) as cur:
        cur.execute(
            """
            SELECT document_id, url, title, content_hash, relevance_score, 
                   embedding, clean_text
            FROM documents
            WHERE source_id = %s
            ORDER BY retrieval_date DESC
            LIMIT 3;
            """,
            (arxiv_source["source_id"],),
        )
        rows = cur.fetchall()

    assert len(rows) > 0, "No rows found in 'documents' table for this source!"
    print(f"  -> Found {len(rows)} verified document(s):")
    for r in rows:
        emb = r["embedding"]
        emb_dim = len(emb) if isinstance(emb, list) else len(json.loads(emb))
        print(f"     * Title: {r['title'][:70]}...")
        print(f"       Hash:  {r['content_hash']}")
        print(f"       Score: {r['relevance_score']}")
        print(f"       Embedding Dimension: {emb_dim} (expected 1024)")
        assert emb_dim == 1024, f"Expected embedding dim 1024, got {emb_dim}"
        assert r["content_hash"] is not None, "content_hash is NULL"
        assert r["clean_text"] is not None, "clean_text is NULL"
        assert r["relevance_score"] >= 0.60, f"Expected score >= 0.60, got {r['relevance_score']}"

    # 5. Verify collection_runs entry
    print("\n[Step 5] Verifying 'collection_runs' audit row...")
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM collection_runs WHERE run_id = %s;", (run_id,))
        run_record = cur.fetchone()

    assert run_record is not None, f"Run {run_id} not found in collection_runs!"
    assert run_record["status"] == "COMPLETED", f"Expected COMPLETED, got {run_record['status']}"
    assert run_record["retrieved"] > 0, "retrieved count must be > 0"
    assert run_record["relevant"] > 0, "relevant count must be > 0"
    assert run_record["started_at"] is not None
    assert run_record["ended_at"] is not None

    print(f"  -> Run status: {run_record['status']}")
    print(f"  -> Retrieved: {run_record['retrieved']}, Relevant: {run_record['relevant']}, New: {run_record['new']}")

    print("\n" + "=" * 65)
    print("SUCCESS: MILESTONE 2 'DONE WHEN' CRITERION FULLY MET!")
    print("=" * 65)


if __name__ == "__main__":
    test_milestone_2()

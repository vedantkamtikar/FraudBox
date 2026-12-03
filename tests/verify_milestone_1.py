import sys
import uuid
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import get_connection, get_db_cursor
from src.storage import ensure_bucket_exists, store_artifact, get_artifact
from src.registry import register_source, get_source
from src.pipeline.runner import execute_stub_collection_run


def test_milestone_1():
    print("=" * 60)
    print("RUNNING MILESTONE 1 VERIFICATION TEST")
    print("=" * 60)

    # 1. Verify Database & Tables
    print("\n[Step 1] Verifying Database schema & tables...")
    required_tables = [
        "sources",
        "documents",
        "fraud_cases",
        "fraud_case_links",
        "duplicate_groups",
        "collection_runs",
    ]
    with get_db_cursor(commit=False) as cur:
        for tbl in required_tables:
            cur.execute(f"SELECT COUNT(*) FROM {tbl};")
            print(f"  -> Table verified: {tbl}")

    # 2. Verify MinIO Object Storage
    print("\n[Step 2] Verifying MinIO Object Storage...")
    ensure_bucket_exists()
    test_key = f"verification_tests/{uuid.uuid4()}.txt"
    test_data = b"FraudBox Milestone 1 Artifact Storage Verification"
    s3_uri = store_artifact(test_key, test_data, content_type="text/plain")
    print(f"  -> Stored test artifact: {s3_uri}")

    retrieved_data = get_artifact(test_key)
    assert retrieved_data == test_data, "Artifact retrieved from MinIO does not match uploaded data!"
    print("  -> Artifact read-back verified successfully.")

    # 3. Insert a Source into Registry
    print("\n[Step 3] Inserting test source into registry...")
    test_source_name = f"Verification Source {uuid.uuid4().hex[:6]}"
    source = register_source(
        name=test_source_name,
        domain="example.org",
        category="research",
        tier="B",
        country="US",
        collection_method="api",
        search_query="test fraud query",
        frequency="24h",
        enabled=True,
    )
    source_id = str(source["source_id"])
    print(f"  -> Registered source '{test_source_name}' with ID: {source_id}")

    # 4. Execute Stubbed Collection Run
    print("\n[Step 4] Executing stubbed collection run...")
    run_record = execute_stub_collection_run(source_id)
    run_id = str(run_record["run_id"])
    print(f"  -> Run completed with run_id: {run_id}")

    # 5. Verify Collection Run in DB
    print("\n[Step 5] Verifying run logging in collection_runs...")
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM collection_runs WHERE run_id = %s;", (run_id,))
        logged_run = cur.fetchone()

        assert logged_run is not None, f"Run {run_id} was not found in collection_runs table!"
        assert str(logged_run["source_id"]) == source_id, "Logged run source_id mismatch!"
        assert logged_run["status"] == "COMPLETED", f"Expected COMPLETED, got {logged_run['status']}"
        assert logged_run["started_at"] is not None, "started_at is NULL!"
        assert logged_run["ended_at"] is not None, "ended_at is NULL!"
        print(f"  -> Found logged run in collection_runs:")
        print(f"     Status: {logged_run['status']}")
        print(f"     Started: {logged_run['started_at']}")
        print(f"     Ended:   {logged_run['ended_at']}")
        print(f"     Discovered: {logged_run['discovered']}, Retrieved: {logged_run['retrieved']}")

    # 6. Verify Source Status in DB
    print("\n[Step 6] Verifying updated source status...")
    updated_source = get_source(source_id)
    assert updated_source is not None
    assert updated_source["status"] == "SUCCESS", f"Expected SUCCESS, got {updated_source['status']}"
    assert updated_source["last_success_at"] is not None, "last_success_at is NULL!"
    assert updated_source["last_attempt_at"] is not None, "last_attempt_at is NULL!"
    print(f"  -> Source status: {updated_source['status']}")
    print(f"  -> Source last_attempt_at: {updated_source['last_attempt_at']}")
    print(f"  -> Source last_success_at: {updated_source['last_success_at']}")

    print("\n" + "=" * 60)
    print("SUCCESS: MILESTONE 1 'DONE WHEN' CRITERION FULLY MET!")
    print("=" * 60)


if __name__ == "__main__":
    test_milestone_1()

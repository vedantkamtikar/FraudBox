from typing import Dict, Any, Optional, List
from datetime import datetime, timezone
import json
from src.db import get_db_cursor
from src.registry import get_source, update_source_status


def start_collection_run(source_id: str) -> str:
    """Initialize a collection run audit record in 'RUNNING' status."""
    import uuid
    run_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    sql = """
        INSERT INTO collection_runs (run_id, source_id, started_at, status)
        VALUES (%s, %s, %s, 'RUNNING');
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute(sql, (run_id, source_id, now))

    # Mark source as actively running
    update_source_status(source_id, status="RUNNING")
    return run_id


def finish_collection_run(
    run_id: str,
    source_id: str,
    stats: Optional[Dict[str, int]] = None,
    errors: Optional[List[str]] = None,
    status: str = "COMPLETED",
) -> Dict[str, Any]:
    """Complete a collection run audit record with metrics and status."""
    now = datetime.now(timezone.utc)
    stats = stats or {}
    errors = errors or []

    discovered = stats.get("discovered", 0)
    retrieved = stats.get("retrieved", 0)
    relevant = stats.get("relevant", 0)
    duplicates = stats.get("duplicates", 0)
    new_docs = stats.get("new", 0)
    failures = stats.get("failures", len(errors))

    sql = """
        UPDATE collection_runs
        SET ended_at = %s,
            discovered = %s,
            retrieved = %s,
            relevant = %s,
            duplicates = %s,
            new = %s,
            failures = %s,
            errors = %s::jsonb,
            status = %s
        WHERE run_id = %s;
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            sql,
            (
                now,
                discovered,
                retrieved,
                relevant,
                duplicates,
                new_docs,
                failures,
                json.dumps(errors),
                status,
                run_id,
            ),
        )

    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM collection_runs WHERE run_id = %s;", (run_id,))
        completed_run = dict(cur.fetchone())

    # Update source health
    is_success = status == "COMPLETED" and failures == 0
    last_err = errors[0] if errors else None
    update_source_status(
        source_id=source_id,
        status="SUCCESS" if is_success else "FAILED",
        last_error=last_err,
        success=is_success,
    )

    return completed_run


def execute_stub_collection_run(source_id: str) -> Dict[str, Any]:
    """
    Milestone 1 skeleton runner.
    Validates that the source exists and produces a recorded run without fraud extraction logic yet.
    """
    source = get_source(source_id)
    if not source:
        raise ValueError(f"Source with ID '{source_id}' does not exist.")

    run_id = start_collection_run(source_id)

    # In Milestone 1, no real collection logic exists yet.
    # We record a stub execution that proves the audit logger operates properly.
    stub_stats = {
        "discovered": 0,
        "retrieved": 0,
        "relevant": 0,
        "duplicates": 0,
        "new": 0,
        "failures": 0,
    }

    return finish_collection_run(
        run_id=run_id,
        source_id=source_id,
        stats=stub_stats,
        status="COMPLETED",
    )


def run_source_pipeline(source_id: str) -> Dict[str, Any]:
    """Execute the full LangGraph collection, dedup, and extraction DAG for a registered source."""
    source = get_source(source_id)
    if not source:
        raise ValueError(f"Source with ID '{source_id}' does not exist.")

    from src.pipeline.graph import pipeline_graph

    initial_state = {
        "source": source,
        "raw_items": [],
        "clean_items": [],
        "relevant_items": [],
        "embedded_items": [],
        "stored_items": [],
        "grouped_items": [],
        "extracted_cases": [],
        "stats": {},
        "errors": [],
    }
    return pipeline_graph.invoke(initial_state)

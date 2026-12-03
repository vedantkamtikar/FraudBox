from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
import uuid
from src.db import get_db_cursor


def register_source(
    name: str,
    category: str,
    tier: str,
    collection_method: str,
    domain: Optional[str] = None,
    country: Optional[str] = None,
    search_query: Optional[str] = None,
    frequency: str = "24h",
    enabled: bool = True,
) -> Dict[str, Any]:
    """Register a new source in the source registry or return existing if duplicate by name/domain."""
    source_id = str(uuid.uuid4())
    sql = """
        INSERT INTO sources (
            source_id, name, domain, category, tier, country,
            collection_method, search_query, frequency, enabled, status
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'IDLE')
        RETURNING *;
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            sql,
            (source_id, name, domain, category, tier, country, collection_method, search_query, frequency, enabled),
        )
        row = cur.fetchone()
        if row:
            result = dict(row)
        else:
            result = {
                "source_id": source_id,
                "name": name,
                "domain": domain,
                "category": category,
                "tier": tier,
                "country": country,
                "collection_method": collection_method,
                "search_query": search_query,
                "frequency": frequency,
                "enabled": enabled,
                "status": "IDLE",
            }
    return result


def get_source(source_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve a single source record by ID."""
    sql = "SELECT * FROM sources WHERE source_id = %s;"
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (source_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def list_sources(enabled_only: bool = False) -> List[Dict[str, Any]]:
    """List all sources, optionally filtering for only enabled sources."""
    sql = "SELECT * FROM sources WHERE (%s = FALSE OR enabled = TRUE) ORDER BY created_at ASC;"
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (enabled_only,))
        return [dict(row) for row in cur.fetchall()]


def update_source_status(
    source_id: str,
    status: str,
    last_error: Optional[str] = None,
    success: bool = False,
):
    """Update status, timestamps, and error state for a source."""
    now = datetime.now(timezone.utc)
    if success:
        sql = """
            UPDATE sources
            SET status = %s,
                last_attempt_at = %s,
                last_success_at = %s,
                last_error = NULL,
                updated_at = %s
            WHERE source_id = %s;
        """
        params = (status, now, now, now, source_id)
    else:
        sql = """
            UPDATE sources
            SET status = %s,
                last_attempt_at = %s,
                last_error = %s,
                updated_at = %s
            WHERE source_id = %s;
        """
        params = (status, now, last_error, now, source_id)

    with get_db_cursor(commit=True) as cur:
        cur.execute(sql, params)

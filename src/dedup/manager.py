import uuid
import json
from typing import List, Dict, Any, Optional, Tuple
from src.db import get_db_cursor


def create_duplicate_group(document_id: str, duplicate_type: str = "primary") -> str:
    """Create a new duplicate group and add the initial document."""
    group_id = str(uuid.uuid4())
    link_id = str(uuid.uuid4())
    sql = """
        INSERT INTO duplicate_groups (id, group_id, document_id, duplicate_type)
        VALUES (%s, %s, %s, %s);
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute(sql, (link_id, group_id, document_id, duplicate_type))
    return group_id


def add_document_to_group(group_id: str, document_id: str, duplicate_type: str) -> str:
    """Add a document to an existing duplicate group."""
    link_id = str(uuid.uuid4())
    sql = """
        INSERT INTO duplicate_groups (id, group_id, document_id, duplicate_type)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (group_id, document_id) DO UPDATE
        SET duplicate_type = EXCLUDED.duplicate_type;
    """
    with get_db_cursor(commit=True) as cur:
        cur.execute(sql, (link_id, group_id, document_id, duplicate_type))
    return group_id


def get_document_group(document_id: str) -> Optional[str]:
    """Retrieve the group_id for a given document if already grouped."""
    sql = "SELECT group_id FROM duplicate_groups WHERE document_id = %s LIMIT 1;"
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (document_id,))
        row = cur.fetchone()
        return row["group_id"] if row else None


def get_group_members(group_id: str) -> List[Dict[str, Any]]:
    """Retrieve all document members and duplicate types for a group."""
    sql = """
        SELECT dg.group_id, dg.document_id, dg.duplicate_type, d.title, d.url, d.publication_date
        FROM duplicate_groups dg
        JOIN documents d ON dg.document_id = d.document_id
        WHERE dg.group_id = %s;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (group_id,))
        return [dict(r) for r in cur.fetchall()]


def fetch_candidate_documents_with_groups(limit: int = 100) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Fetch existing documents with embeddings and their mapped group_ids for comparison.
    """
    sql = """
        SELECT d.document_id, d.url, d.title, d.clean_text, d.content_hash,
               d.embedding, d.publication_date, d.country, dg.group_id
        FROM documents d
        LEFT JOIN duplicate_groups dg ON d.document_id = dg.document_id
        WHERE d.embedding IS NOT NULL
        ORDER BY d.retrieval_date DESC
        LIMIT %s;
    """
    candidate_docs = []
    doc_group_map = {}

    with get_db_cursor(commit=False) as cur:
        cur.execute(sql, (limit,))
        rows = cur.fetchall()

    for r in rows:
        emb = r["embedding"]
        if isinstance(emb, str):
            try:
                emb = json.loads(emb)
            except Exception:
                emb = None

        doc_dict = {
            "document_id": r["document_id"],
            "url": r["url"],
            "title": r["title"],
            "clean_text": r["clean_text"],
            "content_hash": r["content_hash"],
            "embedding": emb,
            "publication_date": r["publication_date"],
            "country": r["country"],
        }
        candidate_docs.append(doc_dict)
        if r.get("group_id"):
            doc_group_map[r["document_id"]] = r["group_id"]

    return candidate_docs, doc_group_map

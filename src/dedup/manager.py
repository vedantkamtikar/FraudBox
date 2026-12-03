import uuid
import json
from typing import List, Dict, Any, Optional, Tuple
import numpy as np
from src.db import get_db_cursor, is_postgres_available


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


def find_top_k_similar_documents(
    target_doc: Dict[str, Any],
    exclude_doc_id: Optional[str] = None,
    k: int = 25,
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Retrieve exact URL/hash matches plus top-k semantically similar candidate documents
    across the full corpus (using pgvector HNSW on Postgres or NumPy matrix scoring on SQLite).
    """
    target_url = target_doc.get("url")
    target_hash = target_doc.get("content_hash")
    target_emb = target_doc.get("embedding")
    if isinstance(target_emb, str):
        try:
            target_emb = json.loads(target_emb)
        except Exception:
            target_emb = None

    exact_candidates: List[Dict[str, Any]] = []
    doc_group_map: Dict[str, str] = {}

    def _row_to_doc(r: Dict[str, Any]) -> Dict[str, Any]:
        emb = r.get("embedding")
        if isinstance(emb, str):
            try:
                emb = json.loads(emb)
            except Exception:
                emb = None
        if r.get("group_id"):
            doc_group_map[str(r["document_id"])] = str(r["group_id"])
        return {
            "document_id": str(r["document_id"]),
            "url": r.get("url"),
            "title": r.get("title"),
            "clean_text": r.get("clean_text"),
            "content_hash": r.get("content_hash"),
            "embedding": emb,
            "publication_date": r.get("publication_date"),
            "country": r.get("country"),
        }

    # 1. Exact URL / hash SQL lookup across entire corpus
    with get_db_cursor(commit=False) as cur:
        if target_url or target_hash:
            clauses = []
            params: List[Any] = []
            if target_url:
                clauses.append("d.url = %s")
                params.append(target_url)
            if target_hash:
                clauses.append("d.content_hash = %s")
                params.append(target_hash)
            sql_exact = f"""
                SELECT d.document_id, d.url, d.title, d.clean_text, d.content_hash,
                       d.embedding, d.publication_date, d.country, dg.group_id
                FROM documents d
                LEFT JOIN duplicate_groups dg ON d.document_id = dg.document_id
                WHERE ({' OR '.join(clauses)});
            """
            cur.execute(sql_exact, tuple(params))
            for r in cur.fetchall():
                if exclude_doc_id and str(r["document_id"]) == str(exclude_doc_id):
                    continue
                exact_candidates.append(_row_to_doc(r))

    if exact_candidates:
        return exact_candidates, doc_group_map

    if not target_emb:
        return [], doc_group_map

    # 2. Vector similarity lookup across entire corpus
    if is_postgres_available():
        sql_vec = """
            SELECT d.document_id, d.url, d.title, d.clean_text, d.content_hash,
                   d.embedding, d.publication_date, d.country, dg.group_id
            FROM documents d
            LEFT JOIN duplicate_groups dg ON d.document_id = dg.document_id
            WHERE d.embedding IS NOT NULL
              AND (%s IS NULL OR d.document_id::text != %s)
            ORDER BY d.embedding <=> %s::vector ASC
            LIMIT %s;
        """
        with get_db_cursor(commit=False) as cur:
            cur.execute(sql_vec, (exclude_doc_id, exclude_doc_id, target_emb, k))
            return [_row_to_doc(r) for r in cur.fetchall()], doc_group_map

    # SQLite vectorized NumPy scan across all embedded docs (no fixed 200-doc cutoff)
    sql_all = """
        SELECT d.document_id, d.url, d.title, d.clean_text, d.content_hash,
               d.embedding, d.publication_date, d.country, dg.group_id
        FROM documents d
        LEFT JOIN duplicate_groups dg ON d.document_id = dg.document_id
        WHERE d.embedding IS NOT NULL;
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute(sql_all)
        rows = cur.fetchall()

    docs: List[Dict[str, Any]] = []
    vecs: List[List[float]] = []
    for r in rows:
        if exclude_doc_id and str(r["document_id"]) == str(exclude_doc_id):
            continue
        doc = _row_to_doc(r)
        if isinstance(doc["embedding"], list) and len(doc["embedding"]) == len(target_emb):
            docs.append(doc)
            vecs.append(doc["embedding"])

    if not docs:
        return [], doc_group_map

    mat = np.asarray(vecs, dtype=np.float32)
    q = np.asarray(target_emb, dtype=np.float32)
    q_norm = float(np.linalg.norm(q))
    if q_norm == 0.0:
        return docs[:k], doc_group_map
    mat_norms = np.linalg.norm(mat, axis=1)
    denom = np.where(mat_norms == 0.0, 1.0, mat_norms * q_norm)
    sims = (mat @ q) / denom
    top_idx = np.argsort(sims)[::-1][:k]
    return [docs[int(i)] for i in top_idx], doc_group_map

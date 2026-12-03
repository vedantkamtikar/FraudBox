import uuid
import logging
from typing import Dict, Any
import psycopg2
from src.db import get_db_cursor

logger = logging.getLogger(__name__)


def store_documents_node(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Storage Node.
    Persists embedded documents into the documents table and attaches DB document_ids
    for downstream deduplication and extraction nodes.
    """
    source = state.get("source", {})
    source_id = str(source.get("source_id")) if source.get("source_id") else None
    embedded_items = state.get("embedded_items", [])
    raw_items = state.get("raw_items", [])
    relevant_items = state.get("relevant_items", [])
    stats = dict(state.get("stats", {}))
    errors = list(state.get("errors", []))

    new_count = 0
    dup_count = 0
    stored_docs = []

    sql = """
        INSERT INTO documents (
            document_id, source_id, url, title, publisher,
            publication_date, document_type, country,
            raw_content, clean_text, content_hash,
            embedding, relevance_score, source_tier
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (url) DO UPDATE
        SET clean_text = EXCLUDED.clean_text,
            content_hash = EXCLUDED.content_hash,
            embedding = EXCLUDED.embedding,
            relevance_score = EXCLUDED.relevance_score,
            retrieval_date = CURRENT_TIMESTAMP
        RETURNING document_id, url, title, content_hash, relevance_score;
    """

    for item in embedded_items:
        doc_id = str(uuid.uuid4())
        try:
            with get_db_cursor(commit=True) as cur:
                cur.execute(
                    sql,
                    (
                        doc_id,
                        source_id,
                        item.get("url"),
                        item.get("title"),
                        item.get("publisher", source.get("name", "Unknown")),
                        item.get("published_date"),
                        item.get("document_type", "article"),
                        item.get("country", source.get("country", "GLOBAL")),
                        item.get("raw_content"),
                        item.get("clean_text"),
                        item.get("content_hash"),
                        item.get("embedding"),
                        item.get("relevance_score"),
                        source.get("tier", "B"),
                    ),
                )
                row = cur.fetchone()

            resolved_id = str(row["document_id"]) if row else doc_id
            enriched = dict(item)
            enriched["document_id"] = resolved_id
            enriched["source_tier"] = source.get("tier", "B")
            enriched["publication_date"] = item.get("published_date")
            enriched["was_existing_url"] = (resolved_id != doc_id)
            stored_docs.append(enriched)

            if resolved_id == doc_id:
                new_count += 1
            else:
                dup_count += 1
        except psycopg2.IntegrityError:
            dup_count += 1
        except Exception as e:
            logger.error(f"Failed to insert document '{item.get('title')}': {e}")
            errors.append(f"Storage error: {e}")

    stats["discovered"] = len(raw_items)
    stats["retrieved"] = len(raw_items)
    stats["relevant"] = len(relevant_items)
    stats["duplicates"] = dup_count
    stats["new"] = new_count

    return {
        **state,
        "stored_items": stored_docs,
        "stats": stats,
        "errors": errors,
    }

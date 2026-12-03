import logging
from typing import Dict, Any, List
from langgraph.graph import StateGraph, START, END

from src.pipeline.state import PipelineState
from src.collectors.arxiv import fetch_arxiv_papers
from src.collectors.rss import fetch_rss_feed
from src.collectors.search import fetch_search_news
from src.collectors.ocr import fetch_and_extract_pdf
from src.collectors.web_article import fetch_article_text
from src.pipeline.nodes.cleaner import clean_document_node
from src.pipeline.nodes.filter import filter_relevance_node
from src.embeddings import generate_embeddings_batch
from src.pipeline.nodes.storage import store_documents_node
from src.pipeline.runner import start_collection_run, finish_collection_run
from src.dedup.engine import DeduplicationEngine
from src.dedup.manager import (
    find_top_k_similar_documents,
    get_document_group,
    create_duplicate_group,
    add_document_to_group,
)
from src.extraction.manager import process_document_into_knowledge_base

logger = logging.getLogger(__name__)


def _collect_for_source(source: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Dispatch document collection uniformly based on source collection_method."""
    method = (source.get("collection_method") or "api").lower()
    name = source.get("name", "Unknown")
    domain = source.get("domain", "")
    country = source.get("country") or "GLOBAL"
    tier = source.get("tier") or "B"
    query = source.get("search_query") or 'cat:cs.CR AND all:fraud'

    if method == "api":
        if "arxiv" in name.lower() or "arxiv" in domain.lower():
            return fetch_arxiv_papers(query=query, max_results=5)
        return fetch_search_news(query=query, source_tier=tier, country=country, domain=domain, publisher_name=name)

    if method == "rss":
        return fetch_rss_feed(feed_url=query, publisher_name=name, country=country, max_items=15)

    if method == "search":
        max_items = int(source.get("max_items") or (5 if name == "Live Web Scan" else 0))
        return fetch_search_news(
            query=query,
            source_tier=tier,
            country=country,
            domain=domain,
            publisher_name=name,
            max_items=max_items,
        )

    logger.warning(f"Unknown collection_method '{method}' for source '{name}', defaulting to search.")
    return fetch_search_news(query=query, source_tier=tier, country=country, domain=domain, publisher_name=name)


# --- Node Definitions ---

def fetch_node(state: PipelineState) -> PipelineState:
    """Fetch raw documents from the configured source and enrich PDFs via OCR if needed."""
    source = state.get("source", {})
    source_id = str(source.get("source_id")) if source.get("source_id") else ""
    errors = list(state.get("errors", []))

    run_id = state.get("run_id")
    if not run_id and source_id:
        try:
            run_id = start_collection_run(source_id)
        except Exception as e:
            logger.warning(f"Could not record start in DB: {e}")
            run_id = "local-run"

    try:
        raw_items = _collect_for_source(source)
        # Enrich direct PDF links via OCR and short RSS/Search HTML links with full article text
        for item in raw_items:
            url = (item.get("url") or "").strip()
            url_lower = url.lower()
            abstract = (item.get("abstract") or "").strip()
            doc_type = item.get("document_type")
            if url_lower.endswith(".pdf") and len(abstract) < 60 and doc_type != "academic_paper":
                try:
                    pdf_text = fetch_and_extract_pdf(url)
                    if pdf_text:
                        item["abstract"] = pdf_text
                        item["document_type"] = "pdf"
                except Exception as pdf_err:
                    logger.warning(f"PDF extraction failed for {url}: {pdf_err}")
            elif url_lower.startswith(("http://", "https://")) and not url_lower.endswith(".pdf") and doc_type != "academic_paper" and len(abstract) < 400:
                article = fetch_article_text(url, title=item.get("title", ""))
                if article.get("text"):
                    item["abstract"] = article["text"]
                    item["document_type"] = "html"
                    if article.get("raw_ref"):
                        item["raw_content"] = article["raw_ref"]
                    if article.get("published_date"):
                        item["published_date"] = article["published_date"]
    except Exception as e:
        logger.error(f"Error fetching from source '{source.get('name')}': {e}")
        raw_items = []
        errors.append(f"Fetch error: {e}")

    return {
        **state,
        "run_id": run_id,
        "raw_items": raw_items,
        "errors": errors,
    }


def clean_node(state: PipelineState) -> PipelineState:
    """Clean and normalize raw documents, computing SHA-256 content hashes."""
    raw_items = state.get("raw_items", [])
    clean_items = [clean_document_node(item) for item in raw_items]
    return {
        **state,
        "clean_items": clean_items,
    }


def filter_node(state: PipelineState) -> PipelineState:
    """Filter documents based on fraud relevance scoring."""
    clean_items = state.get("clean_items", [])
    relevant_items = []

    for item in clean_items:
        filtered = filter_relevance_node(item)
        if filtered.get("is_relevant", False):
            relevant_items.append(filtered)
        else:
            logger.info(
                f"Discarding non-relevant document: '{item.get('title')}' (Score: {filtered.get('relevance_score')})"
            )

    return {
        **state,
        "relevant_items": relevant_items,
    }


def embed_node(state: PipelineState) -> PipelineState:
    """Generate BGE-M3 1024-dimensional dense embeddings for relevant documents."""
    relevant_items = state.get("relevant_items", [])
    if not relevant_items:
        return {**state, "embedded_items": []}

    texts = [item["clean_text"] for item in relevant_items]
    embeddings = generate_embeddings_batch(texts)

    embedded_items = []
    for item, emb in zip(relevant_items, embeddings):
        item_copy = dict(item)
        item_copy["embedding"] = emb
        embedded_items.append(item_copy)

    return {
        **state,
        "embedded_items": embedded_items,
    }


def storage_node(state: PipelineState) -> PipelineState:
    """Persist embedded documents into the documents table."""
    return store_documents_node(state)


def dedup_node(state: PipelineState) -> PipelineState:
    """Run 3-level deduplication on stored documents and assign duplicate_groups."""
    stored_items = state.get("stored_items", [])
    stats = dict(state.get("stats", {}))
    errors = list(state.get("errors", []))
    dup_count = stats.get("duplicates", 0)

    if not stored_items:
        return {**state, "grouped_items": [], "stats": stats, "errors": errors}

    engine = DeduplicationEngine()
    batch_candidates: List[Dict[str, Any]] = []
    batch_group_map: Dict[str, str] = {}
    grouped_items = []

    for doc in stored_items:
        doc_id = str(doc["document_id"])
        existing_group = get_document_group(doc_id)
        if existing_group:
            grouped_items.append({
                "document": doc,
                "group_id": existing_group,
                "duplicate_type": "exact",
                "is_borderline_dedup": False,
                "skip_extraction": True,
            })
            continue

        db_candidates, db_group_map = find_top_k_similar_documents(doc, exclude_doc_id=doc_id, k=25)
        merged_group_map = {**db_group_map, **batch_group_map}
        seen_ids = {str(c["document_id"]) for c in db_candidates}
        filtered_candidates = list(db_candidates) + [
            c for c in batch_candidates if str(c["document_id"]) != doc_id and str(c["document_id"]) not in seen_ids
        ]
        classification = engine.classify(doc, filtered_candidates, doc_group_map=merged_group_map)
        dup_type = classification.duplicate_type
        matched_doc_id = classification.matched_document_id
        group_id = classification.matched_group_id
        sim = classification.similarity_score

        if dup_type in ("exact", "near"):
            if not group_id and matched_doc_id:
                group_id = create_duplicate_group(matched_doc_id, duplicate_type="primary")
                batch_group_map[matched_doc_id] = group_id
            if group_id:
                add_document_to_group(group_id, doc_id, duplicate_type=dup_type)
            dup_count += 1
            skip_extraction = True
        elif dup_type == "same_event":
            if not group_id and matched_doc_id:
                group_id = create_duplicate_group(matched_doc_id, duplicate_type="primary")
                batch_group_map[matched_doc_id] = group_id
            if group_id:
                add_document_to_group(group_id, doc_id, duplicate_type="same_event")
            else:
                group_id = create_duplicate_group(doc_id, duplicate_type="primary")
            dup_count += 1
            skip_extraction = False
        else:
            group_id = create_duplicate_group(doc_id, duplicate_type="primary")
            skip_extraction = False

        batch_group_map[doc_id] = group_id
        batch_candidates.append(doc)
        grouped_items.append({
            "document": doc,
            "group_id": group_id,
            "duplicate_type": dup_type,
            "is_borderline_dedup": (dup_type == "same_event" and sim < 0.85),
            "skip_extraction": skip_extraction,
        })

    stats["duplicates"] = dup_count
    return {
        **state,
        "grouped_items": grouped_items,
        "stats": stats,
        "errors": errors,
    }


def extract_node(state: PipelineState) -> PipelineState:
    """Extract structured fraud cases with verbatim evidence links for grouped documents."""
    grouped_items = state.get("grouped_items", [])
    source = state.get("source", {})
    source_tier = source.get("tier", "B")
    errors = list(state.get("errors", []))
    extracted_cases = []

    for entry in grouped_items:
        if entry.get("skip_extraction"):
            continue
        doc = entry["document"]
        group_id = entry["group_id"]
        try:
            case_id, case_data = process_document_into_knowledge_base(
                document=doc,
                group_id=group_id,
                source_tier=doc.get("source_tier", source_tier),
                is_borderline_dedup=entry.get("is_borderline_dedup", False),
            )
            extracted_cases.append({"case_id": case_id, **case_data})
        except Exception as e:
            logger.error(f"Extraction error for doc {doc.get('document_id')}: {e}")
            errors.append(f"Extraction error: {e}")

    return {
        **state,
        "extracted_cases": extracted_cases,
        "errors": errors,
    }


def finalize_node(state: PipelineState) -> PipelineState:
    """Finalize the collection_runs audit log and update source status."""
    source = state.get("source", {})
    source_id = str(source.get("source_id")) if source.get("source_id") else ""
    run_id = state.get("run_id")
    raw_items = state.get("raw_items", [])
    relevant_items = state.get("relevant_items", [])
    errors = list(state.get("errors", []))

    stats = dict(state.get("stats", {}))
    stats.setdefault("discovered", len(raw_items))
    stats.setdefault("retrieved", len(raw_items))
    stats.setdefault("relevant", len(relevant_items))
    stats.setdefault("duplicates", 0)
    stats.setdefault("new", 0)
    stats["extracted"] = len(state.get("extracted_cases", []))
    stats["failures"] = len(errors)

    if run_id and run_id != "local-run" and source_id:
        try:
            finish_collection_run(
                run_id=run_id,
                source_id=source_id,
                stats=stats,
                errors=errors,
                status="COMPLETED" if not errors else "FAILED",
            )
        except Exception as e:
            logger.error(f"Failed to finalize collection_run {run_id}: {e}")
            errors.append(f"Finalize error: {e}")

    return {
        **state,
        "stats": stats,
        "errors": errors,
    }


# --- Conditional Routing ---

def should_embed(state: PipelineState) -> str:
    """Route to embed_node if relevant items exist, otherwise finalize the run cleanly."""
    relevant_items = state.get("relevant_items", [])
    if relevant_items:
        return "embed_node"
    return "finalize_node"


# --- Graph Construction ---

def build_pipeline_graph():
    """Build and compile the full LangGraph collection, dedup, and extraction DAG."""
    workflow = StateGraph(PipelineState)

    workflow.add_node("fetch_node", fetch_node)
    workflow.add_node("clean_node", clean_node)
    workflow.add_node("filter_node", filter_node)
    workflow.add_node("embed_node", embed_node)
    workflow.add_node("storage_node", storage_node)
    workflow.add_node("dedup_node", dedup_node)
    workflow.add_node("extract_node", extract_node)
    workflow.add_node("finalize_node", finalize_node)

    workflow.add_edge(START, "fetch_node")
    workflow.add_edge("fetch_node", "clean_node")
    workflow.add_edge("clean_node", "filter_node")

    workflow.add_conditional_edges(
        "filter_node",
        should_embed,
        {
            "embed_node": "embed_node",
            "finalize_node": "finalize_node",
        },
    )
    workflow.add_edge("embed_node", "storage_node")
    workflow.add_edge("storage_node", "dedup_node")
    workflow.add_edge("dedup_node", "extract_node")
    workflow.add_edge("extract_node", "finalize_node")
    workflow.add_edge("finalize_node", END)

    return workflow.compile()


pipeline_graph = build_pipeline_graph()

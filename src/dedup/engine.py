import logging
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass
from src.dedup.signals import (
    cosine_similarity,
    calculate_date_proximity_days,
    compute_signal_overlap,
)

logger = logging.getLogger(__name__)

# TODO: tune - see PRD Section 9
# Concrete thresholds for Milestone 3 deduplication
EXACT_HASH_THRESHOLD = 1.0
NEAR_DUPLICATE_SIMILARITY_THRESHOLD = 0.92
SAME_EVENT_SIMILARITY_THRESHOLD = 0.82
MAX_SAME_EVENT_DATE_DIFFERENCE_DAYS = 14.0
MIN_DISTINCT_DATE_DIFFERENCE_DAYS = 30.0


@dataclass
class DedupClassification:
    duplicate_type: str  # 'exact' | 'near' | 'same_event' | 'distinct'
    matched_document_id: Optional[str]
    matched_group_id: Optional[str]
    similarity_score: float
    reason: str


class DeduplicationEngine:
    """
    3-Level Deduplication Engine:
    - Level 1: URL matching
    - Level 2: SHA-256 Content Hash matching
    - Level 3: BGE-M3 Dense Embedding Semantic Similarity + Secondary Metadata Signals
    """

    def __init__(
        self,
        near_threshold: float = NEAR_DUPLICATE_SIMILARITY_THRESHOLD,
        same_event_threshold: float = SAME_EVENT_SIMILARITY_THRESHOLD,
        max_date_diff_days: float = MAX_SAME_EVENT_DATE_DIFFERENCE_DAYS,
    ):
        self.near_threshold = near_threshold
        self.same_event_threshold = same_event_threshold
        self.max_date_diff_days = max_date_diff_days

    def classify(
        self,
        target_doc: Dict[str, Any],
        candidate_docs: List[Dict[str, Any]],
        doc_group_map: Optional[Dict[str, str]] = None,
    ) -> DedupClassification:
        """
        Classify a target document against a pool of existing candidate documents.
        """
        doc_group_map = doc_group_map or {}
        target_url = target_doc.get("url")
        target_hash = target_doc.get("content_hash")
        target_emb = target_doc.get("embedding")
        target_date = target_doc.get("publication_date")
        target_country = target_doc.get("country", "GLOBAL")
        target_text = target_doc.get("clean_text", "")

        # --- Level 1: URL Deduplication ---
        if target_url:
            for cand in candidate_docs:
                if cand.get("url") and cand["url"] == target_url:
                    cand_id = cand.get("document_id")
                    group_id = doc_group_map.get(cand_id)
                    return DedupClassification(
                        duplicate_type="exact",
                        matched_document_id=cand_id,
                        matched_group_id=group_id,
                        similarity_score=1.0,
                        reason=f"Level 1: Exact URL match with document {cand_id}",
                    )

        # --- Level 2: SHA-256 Content Hash Deduplication ---
        if target_hash:
            for cand in candidate_docs:
                if cand.get("content_hash") and cand["content_hash"] == target_hash:
                    cand_id = cand.get("document_id")
                    group_id = doc_group_map.get(cand_id)
                    return DedupClassification(
                        duplicate_type="exact",
                        matched_document_id=cand_id,
                        matched_group_id=group_id,
                        similarity_score=1.0,
                        reason=f"Level 2: Exact content hash match with document {cand_id}",
                    )

        # --- Level 3: Semantic Similarity (BGE-M3) + Secondary Signals ---
        if not target_emb:
            return DedupClassification(
                duplicate_type="distinct",
                matched_document_id=None,
                matched_group_id=None,
                similarity_score=0.0,
                reason="No embedding available for Level 3 comparison",
            )

        best_match = None
        best_sim = -1.0

        for cand in candidate_docs:
            cand_emb = cand.get("embedding")
            if not cand_emb:
                continue

            sim = cosine_similarity(target_emb, cand_emb)
            if sim > best_sim:
                best_sim = sim
                best_match = cand

        if not best_match:
            return DedupClassification(
                duplicate_type="distinct",
                matched_document_id=None,
                matched_group_id=None,
                similarity_score=0.0,
                reason="No candidate documents with embeddings found",
            )

        cand_id = best_match.get("document_id")
        group_id = doc_group_map.get(cand_id)
        cand_date = best_match.get("publication_date")
        cand_country = best_match.get("country", "GLOBAL")
        cand_text = best_match.get("clean_text", "")

        # 3a. Near duplicate check (very high similarity, nearly identical prose)
        if best_sim >= self.near_threshold:
            return DedupClassification(
                duplicate_type="near",
                matched_document_id=cand_id,
                matched_group_id=group_id,
                similarity_score=round(best_sim, 4),
                reason=f"Level 3: High semantic similarity ({best_sim:.3f} >= {self.near_threshold}) indicating near-duplicate text",
            )

        # 3b. Same-event check (corroborating reports of the same real-world incident)
        if best_sim >= self.same_event_threshold:
            date_diff = calculate_date_proximity_days(target_date, cand_date)
            signal_overlap = compute_signal_overlap(target_text, cand_text)

            country_compatible = (
                not target_country
                or not cand_country
                or target_country == "GLOBAL"
                or cand_country == "GLOBAL"
                or target_country == cand_country
            )

            # If date diff is within proximity window and locations don't conflict
            date_str = f"{date_diff:.1f}d" if date_diff is not None else "unknown"
            if (date_diff is None or date_diff <= self.max_date_diff_days) and country_compatible:
                return DedupClassification(
                    duplicate_type="same_event",
                    matched_document_id=cand_id,
                    matched_group_id=group_id,
                    similarity_score=round(best_sim, 4),
                    reason=(
                        f"Level 3: Same event report (sim={best_sim:.3f}, "
                        f"date_diff={date_str}, entity_overlap={signal_overlap:.2f})"
                    ),
                )
            else:
                return DedupClassification(
                    duplicate_type="distinct",
                    matched_document_id=cand_id,
                    matched_group_id=None,
                    similarity_score=round(best_sim, 4),
                    reason=(
                        f"Level 3: Similar mechanism but distinct occurrence "
                        f"(date_diff={date_diff}d, country_compat={country_compatible})"
                    ),
                )

        # 3c. Distinct event
        return DedupClassification(
            duplicate_type="distinct",
            matched_document_id=cand_id,
            matched_group_id=None,
            similarity_score=round(best_sim, 4),
            reason=f"Level 3: Distinct event (sim={best_sim:.3f} < {self.same_event_threshold})",
        )

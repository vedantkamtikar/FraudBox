import json
import os
import sys
from pathlib import Path
from typing import Dict, Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.nodes.filter import filter_relevance_node, DEFAULT_RELEVANCE_THRESHOLD
from src.dedup.engine import (
    DeduplicationEngine,
    NEAR_DUPLICATE_SIMILARITY_THRESHOLD,
    SAME_EVENT_SIMILARITY_THRESHOLD,
)
from src.extraction.extractor import extract_fallback_verbatim, validate_verbatim_evidence


def run_evaluation_benchmark(use_embeddings: bool = True) -> Dict[str, Any]:
    """Evaluate filter F1, dedup accuracy, and verbatim span hit rate against labeled dataset."""
    dataset_path = Path(__file__).resolve().parent / "eval_dataset.json"
    with open(dataset_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    samples = data["filter_samples"]
    tp = fp = tn = fn = 0
    verbatim_hits = 0
    relevant_total = 0

    for item in samples:
        res = filter_relevance_node({"title": item["title"], "clean_text": item["clean_text"]})
        pred = bool(res.get("is_relevant", False))
        gold = bool(item["expected_relevant"])
        if pred and gold:
            tp += 1
        elif pred and not gold:
            fp += 1
        elif not pred and not gold:
            tn += 1
        else:
            fn += 1

        if gold:
            relevant_total += 1
            extracted = extract_fallback_verbatim(item["clean_text"])
            if validate_verbatim_evidence(extracted.evidence_span, item["clean_text"]):
                verbatim_hits += 1

    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    f1 = (2 * precision * recall) / max(1e-9, precision + recall)

    dedup_correct = 0
    dedup_total = 0
    engine = DeduplicationEngine()

    if use_embeddings:
        from src.embeddings import generate_embedding

        d1_text = "Attackers compromised PayNova admin credentials and siphoned $20M via fraudulent SWIFT wire transfers."
        d2_text = "Hackers hijacked PayNova admin access and diverted $20 million via unauthorized SWIFT wire transfers."
        d3_text = "FBI warns of romance crypto investment pig-butchering scams draining retail brokerage wallets."

        e1 = generate_embedding(d1_text)
        e2 = generate_embedding(d2_text)
        e3 = generate_embedding(d3_text)

        base_doc = {
            "document_id": "d1",
            "url": "https://example.com/1",
            "content_hash": "hash1",
            "clean_text": d1_text,
            "embedding": e1,
            "publication_date": "2026-11-20",
            "country": "UK",
        }
        same_event_doc = {
            "document_id": "d2",
            "url": "https://other.com/2",
            "content_hash": "hash2",
            "clean_text": d2_text,
            "embedding": e2,
            "publication_date": "2026-11-21",
            "country": "UK",
        }
        distinct_doc = {
            "document_id": "d3",
            "url": "https://other.com/3",
            "content_hash": "hash3",
            "clean_text": d3_text,
            "embedding": e3,
            "publication_date": "2026-11-21",
            "country": "US",
        }

        c_same = engine.classify(same_event_doc, [base_doc], doc_group_map={"d1": "g1"})
        c_dist = engine.classify(distinct_doc, [base_doc], doc_group_map={"d1": "g1"})
        c_exact = engine.classify(base_doc, [base_doc], doc_group_map={"d1": "g1"})

        checks = [
            c_exact.duplicate_type == "exact",
            c_same.duplicate_type in ("same_event", "near"),
            c_dist.duplicate_type == "distinct",
        ]
        dedup_total = len(checks)
        dedup_correct = sum(1 for ok in checks if ok)

    return {
        "thresholds": {
            "relevance": DEFAULT_RELEVANCE_THRESHOLD,
            "near_duplicate": NEAR_DUPLICATE_SIMILARITY_THRESHOLD,
            "same_event": SAME_EVENT_SIMILARITY_THRESHOLD,
        },
        "filter_precision": round(precision, 4),
        "filter_recall": round(recall, 4),
        "filter_f1": round(f1, 4),
        "verbatim_hit_rate": round(verbatim_hits / max(1, relevant_total), 4),
        "dedup_accuracy": round(dedup_correct / max(1, dedup_total), 4) if dedup_total else None,
    }


if __name__ == "__main__":
    os.environ.setdefault("MOCK_LLM", "true")
    report = run_evaluation_benchmark(use_embeddings=True)
    print(json.dumps(report, indent=2))

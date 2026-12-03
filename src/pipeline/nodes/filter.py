import os
import json
import re
import logging
from typing import Dict, Any, Tuple
from src.config import settings

logger = logging.getLogger(__name__)

# TODO: tune - see PRD Section 9
# Initial keyword list for fast pre-filtering fraud detection and financial crime literature
FRAUD_KEYWORDS = [
    "fraud",
    "scam",
    "phishing",
    "credit card fraud",
    "identity theft",
    "anti-money laundering",
    "aml",
    "transaction fraud",
    "financial crime",
    "cyber fraud",
    "unauthorized transaction",
    "spoofing",
    "sybil",
    "account takeover",
    "ato",
    "synthetic identity",
    "chargeback fraud",
    "trading fraud",
    "securities fraud",
    "market manipulation",
    "insider trading",
    "wash trading",
    "pump and dump",
    "front running",
    "forex scam",
    "fake trading app",
    "investment fraud",
    "boiler room",
    "ponzi",
    "crypto scam",
    "options fraud",
]

# TODO: tune - see PRD Section 9
DEFAULT_RELEVANCE_THRESHOLD = 0.60


# High-signal composite phrases that strongly indicate fraud literature
HIGH_SIGNAL_FRAUD_PHRASES = [
    "fraud detection",
    "financial fraud",
    "credit card fraud",
    "transaction fraud",
    "fraud prevention",
    "fraud risk",
    "fraudulent",
    "anti-money laundering",
    "account takeover",
    "synthetic identity",
    "chargeback fraud",
    "trading fraud",
    "securities fraud",
    "market manipulation",
    "insider trading",
    "wash trading",
    "pump and dump",
    "front running",
    "investment fraud",
    "fake trading app",
    "forex scam",
]


def keyword_relevance_score(text: str) -> float:
    """Rule-based keyword relevance scoring with high-signal phrase detection."""
    lower_text = text.lower()
    score = 0.0

    # High signal phrases set a strong baseline
    for phrase in HIGH_SIGNAL_FRAUD_PHRASES:
        if phrase in lower_text:
            score = max(score, 0.70)
            break

    # Additional core keyword matches boost confidence
    matches = sum(1 for kw in FRAUD_KEYWORDS if re.search(r"\b" + re.escape(kw) + r"\b", lower_text))
    score = min(1.0, score + (matches * 0.10))
    return round(score, 3)


_FRAUD_PROTOTYPE_VEC = None
_FRAUD_PROTOTYPE_TEXT = (
    "Financial fraud scheme, payment scam, wire fraud, UPI QR tampering, account takeover, "
    "synthetic identity theft, anti-money laundering, credit card fraud detection, unauthorized transaction, "
    "securities fraud, insider trading, wash trading, market manipulation, pump and dump, fake trading app, forex scam."
)


def semantic_relevance_score(text: str) -> float:
    """Compute BGE-M3 cosine similarity against a fraud intelligence prototype description."""
    global _FRAUD_PROTOTYPE_VEC
    if not text or not text.strip():
        return 0.0
    try:
        from src.embeddings import generate_embedding
        from src.dedup.signals import cosine_similarity

        if _FRAUD_PROTOTYPE_VEC is None:
            _FRAUD_PROTOTYPE_VEC = generate_embedding(_FRAUD_PROTOTYPE_TEXT)
        doc_vec = generate_embedding(text[:2000])
        return round(max(0.0, cosine_similarity(doc_vec, _FRAUD_PROTOTYPE_VEC)), 3)
    except Exception as e:
        logger.warning(f"Semantic relevance fallback failed: {e}")
        return 0.0


def call_gemini_filter(text: str, title: str) -> Tuple[float, str]:
    """
    Score fraud relevance using Gemini Flash (or keyword + semantic fallback if offline/mocked).
    Returns (relevance_score, reason).
    """
    api_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY")
    if settings.mock_llm or not api_key:
        kw_score = keyword_relevance_score(text)
        sem_score = semantic_relevance_score(text)
        combined = round(max(kw_score, sem_score), 3)
        return combined, f"Offline/mock relevance score (kw={kw_score:.2f}, sem={sem_score:.2f})"

    try:
        from src.llm import generate_gemini_content

        prompt = f"""
You are an expert fraud intelligence classifier evaluating documents for inclusion in a fraud detection knowledge base.
Evaluate whether the following document is specifically relevant to fraud mechanisms, fraud detection methods, financial crimes, payment scams, transaction abuse, or securities/trading fraud (e.g., insider trading, wash trading, market manipulation, pump-and-dump, fake trading apps, forex/investment scams).

Document Title: {title}
Document Text:
{text[:3000]}

Respond ONLY with a JSON object in this exact format:
{{
  "relevance_score": <float between 0.0 and 1.0>,
  "reason": "<1-2 sentence explanation of why this document is or is not relevant to fraud intelligence>"
}}
"""
        raw_text = generate_gemini_content(
            contents=prompt,
            model=settings.filter_model,
            response_mime_type="application/json",
            temperature=0.1,
        )
        data = json.loads(raw_text)
        if isinstance(data, list) and data:
            data = data[0]
        score = float(data.get("relevance_score", 0.0))
        reason = data.get("reason", "")
        return score, reason
    except Exception as e:
        logger.error(f"Gemini relevance filtering failed: {e}. Falling back to keyword + semantic scoring.")
        kw_score = keyword_relevance_score(text)
        sem_score = semantic_relevance_score(text)
        return round(max(kw_score, sem_score), 3), f"Fallback due to error: {e}"


def filter_relevance_node(
    document: Dict[str, Any],
    threshold: float = DEFAULT_RELEVANCE_THRESHOLD,
) -> Dict[str, Any]:
    """
    Relevance Filter Pipeline Node.
    Combines keyword pre-filter, BGE-M3 semantic check, and Gemini Flash classification.
    """
    clean_text = document.get("clean_text", "")
    title = document.get("title", "")

    kw_score = keyword_relevance_score(clean_text)
    sem_score = semantic_relevance_score(clean_text) if kw_score == 0.0 else 0.0

    if kw_score == 0.0 and sem_score < 0.50:
        score = max(kw_score, sem_score)
        reason = "No fraud keywords or sufficient semantic fraud similarity matched"
    else:
        score, reason = call_gemini_filter(clean_text, title)

    doc_copy = dict(document)
    doc_copy["relevance_score"] = round(score, 3)
    doc_copy["relevance_reason"] = reason
    doc_copy["is_relevant"] = score >= threshold
    return doc_copy

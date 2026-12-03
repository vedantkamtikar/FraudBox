from typing import Tuple, Dict, Any, List

# TODO: tune - see PRD Section 9
# Base confidence scores by source tier
TIER_BASE_CONFIDENCE = {
    "S": 0.85,  # Regulators, Law Enforcement (RBI, FBI, FTC, FinCEN)
    "A": 0.75,  # Cybersecurity & Vendor Threat Labs (Mandiant, CrowdStrike, BioCatch)
    "B": 0.65,  # Financial News, Academic Research (Reuters, BBC, arXiv)
    "C": 0.50,  # Community forums, blogs, unverified outlets
}

CORROBORATION_BOOST_PER_SOURCE = 0.10
NEEDS_REVIEW_CONFIDENCE_THRESHOLD = 0.60


def calculate_confidence_score(
    source_tier: str,
    corroboration_count: int = 1,
    has_indicators: bool = True,
    is_borderline_dedup: bool = False,
) -> Tuple[float, bool]:
    """
    Calculate confidence score based on Source Tier + Corroboration Count - Penalties.
    Returns (confidence_score, needs_review).
    """
    tier = source_tier.upper() if source_tier else "B"
    base = TIER_BASE_CONFIDENCE.get(tier, 0.65)

    # Corroboration boost (+0.10 for each additional corroborating outlet)
    boost = max(0, corroboration_count - 1) * CORROBORATION_BOOST_PER_SOURCE

    # Missing indicator penalty
    penalty = 0.0
    if not has_indicators:
        penalty += 0.10
    if is_borderline_dedup:
        penalty += 0.10

    final_score = round(min(1.0, max(0.10, base + boost - penalty)), 3)
    needs_review = (final_score < NEEDS_REVIEW_CONFIDENCE_THRESHOLD) or is_borderline_dedup

    return final_score, needs_review

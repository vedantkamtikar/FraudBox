import re
import numpy as np
from datetime import datetime, timezone
from typing import Optional, Dict, Set, Tuple


def cosine_similarity(vec_a: list, vec_b: list) -> float:
    """Compute cosine similarity between two dense embedding vectors."""
    a = np.array(vec_a, dtype=np.float32)
    b = np.array(vec_b, dtype=np.float32)
    norm_a = np.linalg.norm(a)
    norm_b = np.linalg.norm(b)
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


def parse_date(date_val: Optional[str]) -> Optional[datetime]:
    """Parse various datetime string formats into UTC datetime."""
    if not date_val:
        return None
    if isinstance(date_val, datetime):
        return date_val.replace(tzinfo=timezone.utc) if date_val.tzinfo is None else date_val

    # Try fromisoformat first (handles standard ISO 8601 strings)
    try:
        clean_val = str(date_val).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_val)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except Exception:
        pass

    # Fallback to common explicit formats
    clean_val = str(date_val).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%B %d, %Y",
        "%b %d, %Y",
    ):
        try:
            dt = datetime.strptime(clean_val[:19], fmt)
            return dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def calculate_date_proximity_days(
    date_a: Optional[str],
    date_b: Optional[str],
) -> Optional[float]:
    """Calculate the absolute difference in days between two publication dates."""
    dt_a = parse_date(date_a)
    dt_b = parse_date(date_b)
    if not dt_a or not dt_b:
        return None
    return abs((dt_a - dt_b).total_seconds()) / 86400.0


def extract_key_signals(text: str) -> Dict[str, Set[str]]:
    """Extract secondary signals (monetary amounts, organizations, locations)."""
    text_lower = text.lower()

    # Extract monetary figures (e.g. $50M, ₹100 crore, $20 million)
    money_patterns = re.findall(
        r"(\$|₹|rs\.?|inr|usd|eur|€)\s?(\d+(?:\.\d+)?)\s?(billion|million|crore|lakh|k|m|b)?",
        text_lower,
    )
    currencies = {f"{m[0]}{m[1]}{m[2]}" for m in money_patterns}

    # Extract common entity keywords
    org_pattern = re.findall(
        r"\b(bank|paypal|revolut|binance|coinbase|stripe|upi|visa|mastercard|fbi|rbi|sec)\b",
        text_lower,
    )
    orgs = set(org_pattern)

    return {
        "currencies": currencies,
        "orgs": orgs,
    }


def compute_signal_overlap(text_a: str, text_b: str) -> float:
    """Compute secondary entity and monetary overlap score between two texts."""
    sig_a = extract_key_signals(text_a)
    sig_b = extract_key_signals(text_b)

    all_a = sig_a["currencies"] | sig_a["orgs"]
    all_b = sig_b["currencies"] | sig_b["orgs"]

    if not all_a or not all_b:
        return 0.5  # Neutral if insufficient signals

    intersection = all_a & all_b
    union = all_a | all_b
    return len(intersection) / len(union)

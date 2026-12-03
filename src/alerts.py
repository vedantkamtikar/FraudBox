import json
import logging
import uuid
from typing import Dict, Any, Optional

import requests

from src.config import settings
from src.db import get_db_cursor

logger = logging.getLogger(__name__)


def _alert_exists(case_id: str, rule_name: str) -> bool:
    """Return True if an alert for the same (case_id, rule_name) already exists."""
    with get_db_cursor(commit=False) as cur:
        cur.execute(
            "SELECT 1 FROM alert_events WHERE case_id = %s AND rule_name = %s LIMIT 1;",
            (case_id, rule_name),
        )
        return cur.fetchone() is not None


def _dispatch_webhook(payload: Dict[str, Any]) -> bool:
    """Send alert payload to configured ALERT_WEBHOOK_URL if present."""
    webhook_url = getattr(settings, "alert_webhook_url", "") or ""
    if not webhook_url.strip():
        return False
    try:
        resp = requests.post(webhook_url.strip(), json=payload, timeout=8)
        resp.raise_for_status()
        return True
    except Exception as e:
        logger.warning(f"Alert webhook dispatch failed: {e}")
        return False


def evaluate_and_dispatch_alerts(
    case_id: str,
    case_data: Dict[str, Any],
    source_tier: str,
    corroboration_count: int = 1,
    is_new_case: bool = True,
) -> Optional[Dict[str, Any]]:
    """
    Evaluate high-priority fraud alert rules (Tier S novel threat or 3+ corroborations),
    persist alert_events rows idempotently, and dispatch optional webhook notification.
    """
    tier = (source_tier or "B").upper()
    rule_name: Optional[str] = None
    severity = "MEDIUM"

    if tier == "S" and is_new_case:
        rule_name = "TIER_S_NOVEL_THREAT"
        severity = "HIGH"
    elif corroboration_count >= 3:
        rule_name = "HIGH_CORROBORATION_SPIKE"
        severity = "HIGH"

    if not rule_name or _alert_exists(case_id, rule_name):
        return None

    fraud_type = case_data.get("fraud_type", "Fraud Pattern")
    category = case_data.get("canonical_category", "Financial Cybercrime / Other")
    geo = case_data.get("geography", "GLOBAL")
    message = (
        f"[{severity}] {rule_name}: {fraud_type} ({category}) in {geo} | "
        f"Tier {tier}, corroborations={corroboration_count}"
    )

    dispatched = _dispatch_webhook({
        "rule": rule_name,
        "severity": severity,
        "case_id": case_id,
        "fraud_type": fraud_type,
        "canonical_category": category,
        "geography": geo,
        "occurred_date": case_data.get("occurred_date"),
        "corroboration_count": corroboration_count,
        "message": message,
    })

    alert_id = str(uuid.uuid4())
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO alert_events (alert_id, case_id, rule_name, severity, message, dispatched)
            VALUES (%s, %s, %s, %s, %s, %s);
            """,
            (alert_id, case_id, rule_name, severity, message, 1 if dispatched else 0),
        )

    return {
        "alert_id": alert_id,
        "case_id": case_id,
        "rule_name": rule_name,
        "severity": severity,
        "message": message,
        "dispatched": dispatched,
    }

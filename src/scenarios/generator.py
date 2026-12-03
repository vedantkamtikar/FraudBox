import json
import os
import uuid
import logging
from typing import Dict, Any, List, Optional

from src.config import settings
from src.db import get_db_cursor

logger = logging.getLogger(__name__)


def _deterministic_scenario(case: Dict[str, Any], difficulty: str) -> Dict[str, Any]:
    """Generate a deterministic adversarial fraud test scenario from case metadata."""
    fraud_type = case.get("fraud_type", "Financial Fraud")
    payment = case.get("payment_method") or "Electronic Transfer"
    geo = case.get("geography") or "GLOBAL"
    indicators = case.get("indicators") or []
    if isinstance(indicators, str):
        try:
            indicators = json.loads(indicators)
        except Exception:
            indicators = []

    return {
        "title": f"{fraud_type} Adversarial Scenario ({difficulty.upper()})",
        "attack_vector": case.get("mechanism") or fraud_type,
        "payment_rail": payment,
        "region": geo,
        "difficulty": difficulty,
        "simulated_steps": [
            f"1. Reconnaissance & lure targeting {case.get('target') or 'retail customers'} in {geo}.",
            f"2. Execution over {payment} exploiting: {', '.join(indicators[:3]) or fraud_type}.",
            "3. Rapid fund dispersion into mule accounts within <15 minutes to evade static velocity rules.",
        ],
        "expected_detection_signals": indicators[:5] or [fraud_type, payment],
        "recommended_control": f"Trigger step-up challenge & device/entity graph check on {payment} anomaly.",
    }


def generate_scenario_for_case(case_id: str, difficulty: str = "medium") -> Dict[str, Any]:
    """
    Phase 3 Entry Point: Generate a structured adversarial synthetic fraud scenario linked
    back to its provenance fraud_case without mutating knowledge-base cases.
    """
    with get_db_cursor(commit=False) as cur:
        cur.execute("SELECT * FROM fraud_cases WHERE case_id = %s;", (case_id,))
        row = cur.fetchone()
    if not row:
        raise ValueError(f"Fraud case not found: {case_id}")

    case = dict(row)
    payload = _deterministic_scenario(case, difficulty)

    api_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY")
    if api_key and not settings.mock_llm:
        try:
            from src.llm import generate_gemini_content

            prompt = (
                "Generate a concise synthetic fraud evaluation test scenario JSON with keys "
                "`title`, `attack_vector`, `payment_rail`, `region`, `simulated_steps` (list of 3 strings), "
                "`expected_detection_signals` (list of strings), and `recommended_control`.\n"
                f"Difficulty: {difficulty}\n"
                f"Fraud Type: {case.get('fraud_type')}\n"
                f"Mechanism: {case.get('mechanism')}\n"
                f"Target: {case.get('target')}\n"
                f"Payment Method: {case.get('payment_method')}\n"
                f"Geography: {case.get('geography')}\n"
                f"Indicators: {case.get('indicators')}\n"
            )
            raw = generate_gemini_content(
                contents=prompt,
                model=settings.extract_model,
                response_mime_type="application/json",
            )
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("simulated_steps"):
                parsed["difficulty"] = difficulty
                payload = parsed
        except Exception as e:
            logger.warning(f"Gemini scenario synthesis fallback used: {e}")

    scenario_id = str(uuid.uuid4())
    with get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO synthetic_scenarios (scenario_id, case_id, title, difficulty, scenario_payload)
            VALUES (%s, %s, %s, %s, %s);
            """,
            (scenario_id, case_id, payload.get("title", "Fraud Scenario"), difficulty, json.dumps(payload)),
        )

    return {
        "scenario_id": scenario_id,
        "case_id": case_id,
        "title": payload.get("title"),
        "difficulty": difficulty,
        "scenario_payload": payload,
    }


def list_scenarios(case_id: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
    """List generated synthetic scenarios optionally filtered by case_id."""
    with get_db_cursor(commit=False) as cur:
        if case_id:
            cur.execute(
                "SELECT * FROM synthetic_scenarios WHERE case_id = %s ORDER BY created_at DESC LIMIT %s;",
                (case_id, limit),
            )
        else:
            cur.execute("SELECT * FROM synthetic_scenarios ORDER BY created_at DESC LIMIT %s;", (limit,))
        rows = [dict(r) for r in cur.fetchall()]

    for r in rows:
        if isinstance(r.get("scenario_payload"), str):
            try:
                r["scenario_payload"] = json.loads(r["scenario_payload"])
            except Exception:
                pass
    return rows

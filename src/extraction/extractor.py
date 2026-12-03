import os
import re
import json
import logging
from typing import Dict, Any, Optional
from src.config import settings
from src.extraction.schema import ExtractedFraudCase

logger = logging.getLogger(__name__)


def validate_verbatim_evidence(evidence_span: str, source_text: str) -> bool:
    """Ensure evidence quote exists character-for-character in the source text."""
    if not evidence_span or not source_text:
        return False
    return evidence_span.strip() in source_text


def extract_fallback_verbatim(text: str) -> ExtractedFraudCase:
    """
    Deterministic rule-based extractor with guaranteed verbatim evidence span extraction.
    Used when Gemini API is offline.
    """
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]

    # Find the most informative sentence containing fraud mechanisms and amounts
    best_sentence = ""
    for s in sentences:
        s_lower = s.lower()
        if any(
            w in s_lower
            for w in [
                "fraud", "breached", "compromised", "stolen", "scam", "jackpotting",
                "wire", "qr", "insider trading", "wash trading", "manipulation",
                "pump and dump", "trading app", "securities",
            ]
        ):
            best_sentence = s
            break
    if not best_sentence and sentences:
        best_sentence = sentences[0]

    text_lower = text.lower()

    # Determine fraud type
    if any(k in text_lower for k in ("insider trading", "wash trading", "pump and dump", "market manipulation", "front running", "securities fraud")):
        fraud_type = "Securities & Trading Fraud"
        payment_method = "Brokerage / Trading Account"
    elif any(k in text_lower for k in ("fake trading app", "forex scam", "trading scam", "trading fraud")):
        fraud_type = "Fake Trading App / Investment Scam"
        payment_method = "Brokerage / Bank Transfer"
    elif "wire" in text_lower or "swift" in text_lower:
        fraud_type = "Wire Fraud"
        payment_method = "Wire Transfer"
    elif "qr" in text_lower or "upi" in text_lower:
        fraud_type = "UPI QR Code Phishing"
        payment_method = "UPI Payment"
    elif "atm" in text_lower or "jackpot" in text_lower:
        fraud_type = "ATM Malware Jackpotting"
        payment_method = "Cash / ATM"
    elif "phish" in text_lower:
        fraud_type = "Phishing Scam"
        payment_method = "Online Banking"
    else:
        fraud_type = "Financial Fraud"
        payment_method = "Electronic Funds"

    # Target
    target = "Financial Institution / Customers"
    if "paynova" in text_lower or "payment gateway" in text_lower:
        target = "PayNova Payment Gateway Infrastructure"
    elif "merchant" in text_lower or "shop" in text_lower:
        target = "Retail Merchants & UPI Consumers"
    elif "atm" in text_lower or "diebold" in text_lower:
        target = "Standalone ATM Kiosks"

    # Mechanism
    mechanism = best_sentence

    # Indicators
    indicators = []
    if "credentials" in text_lower or "admin" in text_lower:
        indicators.append("Compromised administrative credentials")
    if "counterfeit" in text_lower or "sticker" in text_lower:
        indicators.append("Counterfeit QR sticker overlay")
    if "malware" in text_lower or "cerebro" in text_lower:
        indicators.append("Malware deployment on hardware")
    if "mule" in text_lower:
        indicators.append("Mule bank account routing")
    if not indicators:
        indicators.append("Unauthorized fraudulent transaction routing")

    # Geography
    geography = "GLOBAL"
    if any(k in text_lower for k in ["mumbai", "india", "delhi", "bangalore", "rbi"]):
        geography = "India - Mumbai"
    elif any(k in text_lower for k in ["london", "european", "britain"]) or re.search(r"\b(uk)\b", text_lower):
        geography = "Europe / UK"
    elif any(k in text_lower for k in ["houston", "texas", "united states"]) or re.search(r"\b(us|usa)\b", text_lower):
        geography = "US - Texas"

    # Occurred date (only accept strict ISO YYYY-MM-DD in deterministic fallback)
    date_match = re.search(r"\b(202\d-[01]\d-[0-3]\d)\b", text_lower)
    occurred_date = date_match.group(1) if date_match else None

    return ExtractedFraudCase(
        fraud_type=fraud_type,
        mechanism=mechanism,
        target=target,
        payment_method=payment_method,
        indicators=indicators,
        geography=geography,
        occurred_date=occurred_date,
        evidence_span=best_sentence,
    )


def extract_fraud_case(document: Dict[str, Any]) -> ExtractedFraudCase:
    """
    Extract structured fraud pattern from document with verbatim evidence enforcement.
    """
    clean_text = document.get("clean_text", "")
    api_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY")

    if settings.mock_llm or not api_key:
        return extract_fallback_verbatim(clean_text)

    try:
        from src.llm import generate_gemini_content

        prompt = f"""
You are an expert fraud analyst extracting structured fraud intelligence from source documents.
Extract the structured fraud pattern from this document.

IMPORTANT RULE: The 'evidence_span' field MUST be an EXACT, VERBATIM quote copied directly from the text below. Do NOT alter, summarize, or paraphrase the quote.

Document Title: {document.get('title', '')}
Document Text:
{clean_text[:4000]}

Respond ONLY with a JSON object conforming to this schema:
{{
  "fraud_type": "<categorical fraud type>",
  "mechanism": "<description of the operational fraud mechanism>",
  "target": "<target entity or infrastructure>",
  "payment_method": "<payment method or channel exploited>",
  "indicators": ["<indicator 1>", "<indicator 2>"],
  "geography": "<geographic region/country>",
  "occurred_date": "<reported date or timeframe, or null>",
  "evidence_span": "<EXACT VERBATIM QUOTE FROM DOCUMENT TEXT>"
}}
"""
        raw_text = generate_gemini_content(
            contents=prompt,
            model=settings.extract_model,
            response_mime_type="application/json",
            temperature=0.1,
        )
        data = json.loads(raw_text)
        if isinstance(data, list) and data:
            data = data[0]
        evidence = (data.get("evidence_span") or "").strip()

        # Enforce verbatim quote check
        if not validate_verbatim_evidence(evidence, clean_text):
            logger.warning("Gemini evidence quote was not verbatim in text. Selecting exact matching passage.")
            fallback = extract_fallback_verbatim(clean_text)
            data["evidence_span"] = fallback.evidence_span

        return ExtractedFraudCase(**data)

    except Exception as e:
        logger.error(f"Gemini extraction error ({e}), falling back to deterministic extractor.")
        return extract_fallback_verbatim(clean_text)

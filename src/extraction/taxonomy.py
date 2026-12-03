import re
from typing import Dict, Any, List, Optional


CANONICAL_CATEGORIES = [
    "Authorized Push Payment / QR Fraud",
    "Account Takeover & Credential Hijack",
    "Synthetic Identity & Loan Stacking",
    "Wire / BEC Fraud",
    "Card / ATM / POS Malware",
    "Securities & Market Manipulation",
    "Investment / Crypto / Pig Butchering",
    "Money Laundering / Mule Networks",
    "Phishing & Social Engineering",
    "Financial Cybercrime / Other",
]

_CATEGORY_RULES = [
    ("Authorized Push Payment / QR Fraud", ("qr", "upi", "collect request", "mandate", "authorized push", "app scam", "pix")),
    ("Account Takeover & Credential Hijack", ("account takeover", "ato", "credential hijack", "session hijack", "sim swap", "otp bypass")),
    ("Synthetic Identity & Loan Stacking", ("synthetic identity", "loan stacking", "fabricated ssn", "kyc bypass", "mule identity")),
    ("Wire / BEC Fraud", ("wire fraud", "swift", "sepa", "business email compromise", "bec", "ach", "vendor impersonation")),
    ("Card / ATM / POS Malware", ("atm", "jackpotting", "skimming", "carding", "bin attack", "pos malware", "chargeback")),
    ("Securities & Market Manipulation", ("insider trading", "wash trading", "pump and dump", "front running", "market manipulation", "securities fraud", "trading fraud", "fake trading app", "forex scam", "brokerage")),
    ("Investment / Crypto / Pig Butchering", ("crypto", "pig butchering", "advance-fee", "investment scam", "ponzi", "rug pull", "wallet drain")),
    ("Money Laundering / Mule Networks", ("laundering", "aml", "mule", "smurfing", "shell company", "layering")),
    ("Phishing & Social Engineering", ("phish", "smishing", "vishing", "spoof", "impersonat", "deepfake", "social engineering")),
]

_KNOWN_MALWARE = (
    "cerebro", "anydesk", "teamviewer", "ngrok", "cobalt strike", "dridex", "trickbot",
    "qakbot", "lumma", "redline", "spyware", "rat", "skimmer",
)

_KNOWN_BRANDS = (
    "rbi", "npci", "sebi", "fbi", "ftc", "fincen", "sec", "cftc", "finra", "mas", "fca", "asic",
    "paynova", "paypal", "stripe", "zerodha", "robinhood", "binance", "coinbase", "metatrader",
    "whatsapp", "telegram", "google pay", "phonepe", "paytm", "visa", "mastercard", "swift",
)


def classify_canonical_category(
    fraud_type: Optional[str] = "",
    mechanism: Optional[str] = "",
    payment_method: Optional[str] = "",
    indicators: Optional[List[str]] = None,
) -> str:
    """Map free-form fraud extractions into a controlled canonical taxonomy category."""
    haystack = " ".join(
        [
            fraud_type or "",
            mechanism or "",
            payment_method or "",
            " ".join(indicators or []),
        ]
    ).lower()

    for category, keywords in _CATEGORY_RULES:
        if any(kw in haystack for kw in keywords):
            return category
    return "Financial Cybercrime / Other"


def extract_iocs(text: str, indicators: Optional[List[str]] = None) -> Dict[str, List[str]]:
    """Extract structured technical and behavioral IOCs from text and indicator strings."""
    combined = "\n".join([text or "", " ".join(indicators or [])])
    lower = combined.lower()

    urls = sorted(set(re.findall(r"https?://[^\s\"'<>)\]]+", combined)))[:10]
    domains = sorted(
        set(
            m.lower()
            for m in re.findall(r"\b(?:[a-zA-Z0-9-]+\.)+(?:com|org|net|in|gov|io|xyz|top|tk|co)\b", combined)
        )
    )[:10]
    upi_handles = sorted(
        set(
            re.findall(
                r"\b[a-zA-Z0-9._-]+@(?:ok[a-z]+|ybl|paytm|upi|ibl|axl|sbi|icici|hdfcbank|kotak)\b",
                lower,
            )
        )
    )[:10]
    crypto_wallets = sorted(
        set(re.findall(r"\b(?:0x[a-fA-F0-9]{40}|bc1[a-zA-HJ-NP-Z0-9]{25,39})\b", combined))
    )[:10]
    malware_families = [m for m in _KNOWN_MALWARE if re.search(r"\b" + re.escape(m) + r"\b", lower)]
    impersonated_brands = [b.upper() for b in _KNOWN_BRANDS if re.search(r"\b" + re.escape(b) + r"\b", lower)]

    return {
        "urls": urls,
        "domains": domains,
        "upi_handles": upi_handles,
        "crypto_wallets": crypto_wallets,
        "malware_families": malware_families,
        "impersonated_brands": impersonated_brands,
    }

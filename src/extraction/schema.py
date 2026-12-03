from typing import List, Optional
from pydantic import BaseModel, Field, field_validator


class ExtractedFraudCase(BaseModel):
    """Structured fraud intelligence pattern extracted from source document."""
    fraud_type: str = Field(description="Categorical fraud type, e.g. Wire Fraud, UPI Scam, ATM Jackpotting")
    mechanism: str = Field(description="Operational mechanism detailing how the fraud was committed")
    target: str = Field(default="Unspecified", description="Victim or entity targeted (e.g. Retail bank, Payment Gateway, Merchant QR)")
    payment_method: str = Field(default="Unspecified", description="Payment channel exploited (e.g. Wire Transfer, UPI, Credit Card, Cash)")
    indicators: List[str] = Field(default_factory=list, description="List of indicators, tactics, or compromised assets")
    geography: Optional[str] = Field(default=None, description="Country or regional geography (e.g. UK, US - Texas, India)")
    occurred_date: Optional[str] = Field(default=None, description="Reported date or timeframe when the fraud occurred")
    evidence_span: str = Field(description="VERBATIM passage quoted directly from the source text supporting the claim")

    @field_validator("target", "payment_method", mode="before")
    @classmethod
    def _coerce_null_str(cls, v):
        return v if isinstance(v, str) and v.strip() else "Unspecified"

    @field_validator("indicators", mode="before")
    @classmethod
    def _coerce_null_list(cls, v):
        return v if isinstance(v, list) else []

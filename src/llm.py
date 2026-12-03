import os
import logging
from typing import Any, Optional
from src.config import settings

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def generate_gemini_content(
    contents: Any,
    model: Optional[str] = None,
    response_mime_type: Optional[str] = None,
    temperature: Optional[float] = None,
) -> str:
    """Call Gemini API using gemini-3.5-flash-lite with bounded timeout and retries."""
    api_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY")
    if settings.mock_llm or not api_key:
        raise RuntimeError("Gemini API disabled or unconfigured")

    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=20000,
            retry_options=types.HttpRetryOptions(attempts=2),
        ),
    )

    cfg_kwargs = {}
    if response_mime_type:
        cfg_kwargs["response_mime_type"] = response_mime_type
    if temperature is not None:
        cfg_kwargs["temperature"] = temperature
    config = types.GenerateContentConfig(**cfg_kwargs) if cfg_kwargs else None

    target_model = model or settings.gemini_model or DEFAULT_GEMINI_MODEL
    models_to_try = [target_model] if target_model == DEFAULT_GEMINI_MODEL else [target_model, DEFAULT_GEMINI_MODEL]

    last_err = None
    for m_name in models_to_try:
        try:
            resp = client.models.generate_content(model=m_name, contents=contents, config=config)
            return (resp.text or "").strip()
        except Exception as e:
            last_err = e
            logger.warning(f"Gemini call failed on '{m_name}': {e}")

    raise RuntimeError(f"All Gemini model attempts failed: {last_err}")

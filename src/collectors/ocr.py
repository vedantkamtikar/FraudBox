import io
import os
import logging
import requests
from src.config import settings

logger = logging.getLogger(__name__)

MIN_TEXT_LAYER_CHARS = 60


def _ocr_with_local_tesseract(pdf_bytes: bytes) -> str:
    """Render PDF pages with PyMuPDF and run pytesseract OCR if both are installed."""
    import fitz  # type: ignore
    import pytesseract  # type: ignore
    from PIL import Image

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    page_texts = []
    for page in doc:
        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        page_texts.append(pytesseract.image_to_string(img) or "")
    return "\n".join(page_texts).strip()


def _ocr_with_gemini_pdf(pdf_bytes: bytes) -> str:
    """Transcribe scanned PDF document text using Gemini multimodal PDF input."""
    api_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY")
    if not api_key or settings.mock_llm:
        return ""

    from google.genai import types
    from src.llm import generate_gemini_content

    return generate_gemini_content(
        contents=[
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            "Extract and transcribe the full readable text from this PDF document verbatim. Return only the extracted text.",
        ],
        model=settings.filter_model,
    )


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """
    Extract text from PDF bytes with automatic fallback for scanned image PDFs.
    Uses pypdf text layer first; falls back to local Tesseract OCR or Gemini multimodal PDF OCR.
    """
    if not pdf_bytes:
        return ""

    combined_text = ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes))
        extracted_pages = [page.extract_text() or "" for page in reader.pages]
        combined_text = "\n".join(extracted_pages).strip()
        if len(combined_text) >= MIN_TEXT_LAYER_CHARS:
            return combined_text
        logger.info("PDF text layer < %d chars; attempting OCR fallback.", MIN_TEXT_LAYER_CHARS)
    except Exception as e:
        logger.warning(f"pypdf text extraction failed ({e}); attempting OCR fallback.")

    try:
        ocr_text = _ocr_with_local_tesseract(pdf_bytes)
        if ocr_text:
            return ocr_text
    except ImportError:
        logger.debug("Local PyMuPDF/pytesseract not installed; trying Gemini multimodal PDF OCR.")
    except Exception as e:
        logger.warning(f"Local Tesseract OCR failed: {e}")

    try:
        gemini_text = _ocr_with_gemini_pdf(pdf_bytes)
        if gemini_text:
            return gemini_text
    except Exception as e:
        logger.warning(f"Gemini PDF OCR failed: {e}")

    return combined_text


def fetch_and_extract_pdf(pdf_url: str, timeout: int = 20) -> str:
    """Download a PDF URL and return extracted text (via text layer or OCR fallback)."""
    resp = requests.get(pdf_url, timeout=timeout, headers={"User-Agent": "FraudBox/1.0"})
    resp.raise_for_status()
    return extract_text_from_pdf(resp.content)

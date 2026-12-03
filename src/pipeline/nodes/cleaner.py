import hashlib
import re
import unicodedata
from typing import Dict, Any


def normalize_whitespace(text: str) -> str:
    """Normalize internal spaces and newlines."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    # Remove excessive newlines and whitespace
    text = re.sub(r"\r\n|\r", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def compute_content_hash(text: str) -> str:
    """Generate SHA-256 hash from cleaned text for Level 2 deduplication."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean_document_node(raw_item: Dict[str, Any]) -> Dict[str, Any]:
    """
    Cleaner pipeline node.
    Cleans metadata and abstract, formats clean_text, and computes content_hash.
    """
    clean_title = normalize_whitespace(raw_item.get("title", ""))
    clean_abstract = normalize_whitespace(raw_item.get("abstract", ""))

    clean_text = f"{clean_title}\n\nAbstract:\n{clean_abstract}".strip()
    content_hash = compute_content_hash(clean_text)

    cleaned = dict(raw_item)
    cleaned["title"] = clean_title
    cleaned["clean_text"] = clean_text
    cleaned["content_hash"] = content_hash
    return cleaned

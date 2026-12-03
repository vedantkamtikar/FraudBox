import os
import logging
from typing import List
import numpy as np

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
logger = logging.getLogger(__name__)

_MODEL_INSTANCE = None
MODEL_NAME = "BAAI/bge-m3"
EMBEDDING_DIM = 1024


def get_embedding_model():
    """Lazy load and return the BGE-M3 SentenceTransformer singleton model."""
    global _MODEL_INSTANCE
    if _MODEL_INSTANCE is None:
        from sentence_transformers import SentenceTransformer
        import torch

        device = "cuda" if torch.cuda.is_available() else "cpu"
        logger.info(f"Loading embedding model '{MODEL_NAME}' on device: {device}")
        try:
            # Prefer local cached snapshot for instant offline/fast startup
            _MODEL_INSTANCE = SentenceTransformer(
                MODEL_NAME,
                model_kwargs={"use_safetensors": True},
                device=device,
                local_files_only=True,
            )
        except Exception:
            _MODEL_INSTANCE = SentenceTransformer(
                MODEL_NAME,
                model_kwargs={"use_safetensors": True},
                device=device,
            )
    return _MODEL_INSTANCE


def generate_embedding(text: str) -> List[float]:
    """Generate a single 1024-dim dense embedding vector for the given text."""
    model = get_embedding_model()
    vector = model.encode(text, normalize_embeddings=True)
    if isinstance(vector, np.ndarray):
        vector = vector.tolist()
    return vector


def generate_embeddings_batch(texts: List[str], batch_size: int = 16) -> List[List[float]]:
    """Batch generate 1024-dim dense embedding vectors."""
    if not texts:
        return []
    model = get_embedding_model()
    vectors = model.encode(texts, batch_size=batch_size, normalize_embeddings=True)
    if isinstance(vectors, np.ndarray):
        vectors = vectors.tolist()
    return vectors

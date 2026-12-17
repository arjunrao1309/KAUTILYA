"""Text embeddings (Phase 2).

Two back-ends, one interface:

* **neural** — a real ``sentence-transformers`` model (default
  ``all-MiniLM-L6-v2``, 384-dim) when the package is installed and the model is
  available offline. This is genuine semantic similarity.
* **hash** — the deterministic ``kautilya-hash-v1`` feature-hashing vector, kept
  as the guaranteed fallback. It needs no download, is stable across runs and
  processes, and is what the correlation engine uses when no model is present.

:func:`active_model` reports which back-end is in force so the API and UI can
distinguish a real neural embedding from the deterministic stand-in. Both paths
return the same dimensionality (``settings.embedding_dim``) and are
L2-normalised, so a corpus never mixes lengths.
"""
from __future__ import annotations

import hashlib
import math
import re
import threading

from app.core.config import settings

HASH_MODEL = "kautilya-hash-v1"
# Back-compat alias: existing code imports EMBEDDING_MODEL for storage metadata.
EMBEDDING_MODEL = HASH_MODEL

_TOKEN_RE = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)

_lock = threading.Lock()
_model = None
_model_loaded = False


def _neural_model():
    """Load the sentence-transformers model once, or return ``None``."""
    global _model, _model_loaded
    if settings.embedding_backend == "hash":
        return None
    if _model_loaded:
        return _model
    with _lock:
        if _model_loaded:
            return _model
        _model_loaded = True
        if settings.embedding_backend == "auto" or settings.embedding_backend == "neural":
            try:  # pragma: no cover - only when the heavy dependency exists
                from sentence_transformers import SentenceTransformer

                _model = SentenceTransformer(settings.embedding_model)
            except Exception:
                _model = None
    return _model


def backend() -> str:
    """``"neural"`` or ``"hash"`` — which embedding path is actually in force."""
    return "neural" if _neural_model() is not None else "hash"


def active_model() -> str:
    """The model identifier stored alongside every vector."""
    return settings.embedding_model if _neural_model() is not None else HASH_MODEL


def _tokens(text: str) -> list[str]:
    words = _TOKEN_RE.findall((text or "").lower())
    grams = list(words)
    grams.extend(f"{a}\u0001{b}" for a, b in zip(words, words[1:]))
    return grams


def _bucket(token: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    sign = 1.0 if digest[0] & 1 else -1.0
    return int.from_bytes(digest, "big") % dim, sign


def _hash_vector(text: str, dim: int) -> list[float]:
    vector = [0.0] * dim
    for token in _tokens(text):
        index, sign = _bucket(token, dim)
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return vector
    return [value / norm for value in vector]


def _fit(values: list[float], dim: int) -> list[float]:
    """Pad or truncate to the platform-wide dimension and L2-normalise."""
    if len(values) == dim:
        vector = list(values)
    elif len(values) > dim:
        vector = list(values[:dim])
    else:
        vector = list(values) + [0.0] * (dim - len(values))
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return vector
    return [value / norm for value in vector]


def embed(text: str, dim: int | None = None) -> list[float]:
    """Return an L2-normalised embedding for ``text`` using the active back-end."""
    dim = dim or settings.embedding_dim
    model = _neural_model()
    if model is not None:
        try:  # pragma: no cover - requires sentence-transformers
            vector = model.encode(text or "", normalize_embeddings=True)
            return _fit([float(x) for x in vector], dim)
        except Exception:
            pass
    return _hash_vector(text, dim)


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity in [-1, 1]; 0.0 when either vector is empty or mismatched."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / math.sqrt(na * nb)))


def validate_dimension(vector: list[float] | None, dim: int | None = None) -> bool:
    """True when ``vector`` has the platform-wide dimensionality.

    Guards against comparing vectors of different lengths (which :func:`cosine`
    refuses anyway) and lets indexing report a malformed vector instead of
    silently storing one.
    """
    dim = dim or settings.embedding_dim
    return bool(vector) and len(vector) == dim


def describe() -> dict:
    back = backend()
    lexical = back == "hash"
    return {
        "backend": back,
        "model": active_model(),
        "dim": settings.embedding_dim,
        "fallback_model": HASH_MODEL,
        "lexical": lexical,
        "semantic": not lexical,
        "notice": (
            "Deterministic feature-hashing embeddings — lexical overlap only, not neural "
            "semantics. Install sentence-transformers and set KAUTILYA_EMBEDDING_BACKEND=neural "
            "for genuine semantic similarity."
            if lexical
            else f"Neural semantic embeddings from '{settings.embedding_model}'."
        ),
    }

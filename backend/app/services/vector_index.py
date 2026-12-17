"""ChromaDB vector index (Phase 2).

The platform's semantic index lives in the ChromaDB service that already runs in
the compose stack. Rather than depend on the (heavy) ``chromadb`` Python client,
this module speaks Chroma's v2 REST API over ``httpx`` — which is already a
dependency — so the *real* vector store is used whenever the container is up.

Every method degrades gracefully: when Chroma is unreachable the caller falls
back to the cosine search over the same vectors stored inline on
``evidence_chunks`` in PostgreSQL, so retrieval never breaks.
"""
from __future__ import annotations

import threading
import time

import httpx

from app.core.config import settings

TENANT = "default_tenant"
DATABASE = "default_database"

_lock = threading.Lock()
_collection_id: str | None = None
_space = "cosine"
_probe_at = 0.0
_probe_value = False


def _base() -> str:
    return f"http://{settings.chroma_host}:{settings.chroma_port}/api/v2/tenants/{TENANT}/databases/{DATABASE}"


def available() -> bool:
    """True when the Chroma service answers, cached for a few seconds."""
    global _probe_at, _probe_value
    now = time.time()
    if now - _probe_at < 10.0:
        return _probe_value
    try:
        httpx.get(f"http://{settings.chroma_host}:{settings.chroma_port}/api/v2/heartbeat", timeout=1.5).raise_for_status()
        value = True
    except Exception:
        value = False
    _probe_at, _probe_value = now, value
    return value


def _client() -> httpx.Client:
    return httpx.Client(timeout=8.0)


def collection_id(*, create: bool = True) -> str | None:
    """Resolve (and cache) the collection id, creating the collection if asked."""
    global _collection_id, _space
    if _collection_id is not None:
        return _collection_id
    if not available():
        return None
    with _lock:
        if _collection_id is not None:
            return _collection_id
        name = settings.chroma_collection
        try:
            with _client() as client:
                response = client.get(f"{_base()}/collections")
                if response.status_code < 400:
                    for row in response.json() or []:
                        if row.get("name") == name:
                            _collection_id = row.get("id")
                            _space = ((row.get("configuration_json") or {}).get("hnsw") or {}).get("space", "l2")
                            return _collection_id
                if not create:
                    return None
                # Prefer cosine space; fall back to the server default if rejected.
                payload = {"name": name, "get_or_create": True, "configuration": {"hnsw": {"space": "cosine"}}}
                created = client.post(f"{_base()}/collections", json=payload)
                if created.status_code >= 400:
                    created = client.post(f"{_base()}/collections", json={"name": name, "get_or_create": True})
                    _space = "l2"
                created.raise_for_status()
                body = created.json()
                _collection_id = body.get("id")
                return _collection_id
        except Exception:
            return None


def upsert(items: list[dict]) -> bool:
    """Add or replace vectors. ``items`` are ``{id, embedding, document, metadata}``."""
    cid = collection_id()
    if cid is None or not items:
        return False
    payload = {
        "ids": [item["id"] for item in items],
        "embeddings": [item["embedding"] for item in items],
        "documents": [item.get("document", "") for item in items],
        "metadatas": [item.get("metadata", {}) for item in items],
    }
    try:
        with _client() as client:
            response = client.post(f"{_base()}/collections/{cid}/upsert", json=payload)
            return response.status_code < 400
    except Exception:
        return False


def delete(ids: list[str]) -> bool:
    cid = collection_id(create=False)
    if cid is None or not ids:
        return False
    try:
        with _client() as client:
            response = client.post(f"{_base()}/collections/{cid}/delete", json={"ids": ids})
            return response.status_code < 400
    except Exception:
        return False


def query(embedding: list[float], *, n_results: int = 10, where: dict | None = None) -> list[tuple[str, float]]:
    """Return ``[(id, similarity)]`` most similar to ``embedding``, best first."""
    cid = collection_id(create=False)
    if cid is None:
        return []
    payload: dict = {
        "query_embeddings": [embedding],
        "n_results": max(1, n_results),
        "include": ["distances"],
    }
    if where:
        payload["where"] = where
    try:
        with _client() as client:
            response = client.post(f"{_base()}/collections/{cid}/query", json=payload)
            if response.status_code >= 400:
                return []
            body = response.json()
        ids = (body.get("ids") or [[]])[0]
        distances = (body.get("distances") or [[]])[0]
        rows: list[tuple[str, float]] = []
        for index, identifier in enumerate(ids):
            distance = float(distances[index]) if index < len(distances) else 1.0
            rows.append((identifier, _similarity(distance)))
        return rows
    except Exception:
        return []


def _similarity(distance: float) -> float:
    """Convert a Chroma distance to a similarity in [0, 1] for the active space."""
    distance = max(0.0, distance)
    if _space == "cosine":
        return max(0.0, min(1.0, 1.0 - distance))
    if _space == "ip":
        return max(0.0, min(1.0, 1.0 - distance))
    # l2 on L2-normalised vectors: cos = 1 - d^2 / 2.
    return max(0.0, min(1.0, 1.0 - (distance * distance) / 2.0))


def describe() -> dict:
    return {
        "backend": "chroma" if available() else "postgres-cosine",
        "collection": settings.chroma_collection,
        "collection_id": collection_id(create=False),
        "space": _space,
        "endpoint": f"http://{settings.chroma_host}:{settings.chroma_port}",
    }

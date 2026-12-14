import logging

import httpx
import redis
from fastapi import FastAPI
from sqlalchemy import text

from app.core.config import settings
from app.db.session import engine

logger = logging.getLogger("kautilya")

app = FastAPI(
    title="KAUTILYA API",
    version="0.1.0",
    description="Multi-agent intelligence analysis and decision-support platform.",
)


def check_postgres() -> dict:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok"}
    except Exception:
        logger.exception("PostgreSQL health check failed")
        return {"status": "error"}


def check_redis() -> dict:
    try:
        client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password,
            socket_connect_timeout=2,
        )
        client.ping()
        return {"status": "ok"}
    except Exception:
        logger.exception("Redis health check failed")
        return {"status": "error"}


def check_chroma() -> dict:
    try:
        url = f"http://{settings.chroma_host}:{settings.chroma_port}/api/v2/heartbeat"
        httpx.get(url, timeout=2.0).raise_for_status()
        return {"status": "ok"}
    except Exception:
        logger.exception("ChromaDB health check failed")
        return {"status": "error"}


@app.get("/health", tags=["system"])
def health() -> dict:
    services = {
        "postgres": check_postgres(),
        "redis": check_redis(),
        "chroma": check_chroma(),
    }
    overall = "ok" if all(s["status"] == "ok" for s in services.values()) else "degraded"
    return {"status": overall, "services": services}

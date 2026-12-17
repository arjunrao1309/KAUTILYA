import logging

from fastapi import FastAPI, Response

from app.observability import health, metrics

logger = logging.getLogger("kautilya")

app = FastAPI(
    title="KAUTILYA API",
    version="0.1.0",
    description="Multi-agent intelligence analysis and decision-support platform.",
)


@app.get("/health", tags=["system"])
def health_check() -> dict:
    """Liveness/readiness for the backing services (Postgres, Redis, Chroma, S3)."""
    services = health.service_summary()
    overall = "ok" if all(s["status"] == "ok" for s in services.values()) else "degraded"
    return {"status": overall, "services": services}


@app.get("/metrics", tags=["system"], include_in_schema=False)
def prometheus_metrics() -> Response:
    """Prometheus scrape endpoint (Phase 7 §26). Live gauges refresh on scrape."""
    body, content_type = metrics.render()
    return Response(content=body, media_type=content_type)


# --- citizen portal API (Step 5) ---
from app.api.setup import install_portal_api  # noqa: E402

install_portal_api(app)

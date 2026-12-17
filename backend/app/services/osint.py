"""Open-source intelligence (OSINT) collection from public feeds.

Only openly published, citable material is collected: a public news search feed
is queried and each hit keeps its title, outlet and URL so an analyst can trace
it back. Collection is treated as a normal submission on the ``open_source``
channel, so the same pipeline, audit trail and citation rules apply.
"""
from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import CollectorRun, Submission

# Public, openly accessible feeds. No authenticated or private sources.
SOURCES: tuple[dict[str, str], ...] = (
    {
        "name": "Google News (public search)",
        "kind": "rss",
        "url_template": "https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en",
    },
    {
        "name": "Bing News (public search)",
        "kind": "rss",
        "url_template": "https://www.bing.com/news/search?q={query}&format=RSS",
    },
)


def _parse_rss(content: bytes) -> list[dict]:
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return []
    items: list[dict] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if not title or not link:
            continue
        source_el = item.find("source")
        items.append(
            {
                "title": title,
                "url": link,
                "published": (item.findtext("pubDate") or "").strip(),
                "source": (source_el.text or "").strip() if source_el is not None else "",
            }
        )
    return items


def collect(db: Session, query: str, *, limit: int | None = None) -> dict:
    """Search the public feeds for ``query``. Returns a serialisable result dict."""
    limit = limit or settings.osint_max_results
    run = CollectorRun(
        id=uuid.uuid4(),
        collector="public_news_rss",
        schedule=None,
        status="running",
        items_fetched=0,
        duplicates=0,
        failures=0,
        source_terms_ref=query,
    )
    db.add(run)
    db.flush()

    if not settings.osint_enabled:
        run.status = "failed"
        run.finished_at = run.started_at
        db.flush()
        return {"enabled": False, "run_id": str(run.id), "query": query, "items": [],
                "notice": "Open-source collection is disabled."}

    seen: set[str] = set()
    items: list[dict] = []
    failures = 0
    notice = None
    with httpx.Client(timeout=settings.osint_timeout_seconds, follow_redirects=True,
                      headers={"User-Agent": "KAUTILYA-OSINT/1.0 (public research)"}) as client:
        for source in SOURCES:
            if len(items) >= limit:
                break
            url = source["url_template"].format(query=httpx.QueryParams({"q": query}).get("q"))
            try:
                response = client.get(url)
                response.raise_for_status()
            except httpx.HTTPError:
                failures += 1
                continue
            for entry in _parse_rss(response.content):
                if entry["url"] in seen:
                    run.duplicates += 1
                    continue
                seen.add(entry["url"])
                entry["source_name"] = source["name"]
                items.append(entry)
                if len(items) >= limit:
                    break

    if not items and failures:
        notice = "Open-source collection could not reach the public feeds (network unavailable)."

    run.items_fetched = len(items)
    run.failures = failures
    run.finished_at = run.started_at
    run.status = "completed" if items or not failures else "failed"

    submission = None
    if items:
        body = "\n".join(f"- {entry['title']} ({entry['source'] or 'unknown outlet'}) {entry['url']}" for entry in items)
        submission = Submission(
            id=uuid.uuid4(),
            channel="open_source",
            status="received",
            title=f"OSINT: {query}",
            category="other",
            text_body=body,
            integrity={"query": query, "citations": items},
            collector_run_id=run.id,
        )
        db.add(submission)

    db.flush()
    return {
        "enabled": True,
        "run_id": str(run.id),
        "query": query,
        "items": items,
        "count": len(items),
        "submission_id": str(submission.id) if submission else None,
        "notice": notice,
    }

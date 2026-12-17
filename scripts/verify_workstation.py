"""Phase 4 verification — the Analyst Workstation backend (§17–§19).

Exercises the new workstation endpoints against the live database, using a
dossier that already carries media from an earlier ingestion:

* §17 the relationship graph: dossier/report/evidence/claim nodes and typed
  edges, with machine proposals kept distinct from human-confirmed links;
* §18 the dossier workspace: the timeline carrying all four clocks, analyst
  notes, human decisions, activity history and provenance links;
* §19 the server-side PDF briefing (real bytes, not a JSON blob);
* a regression check that the existing dossier detail and laboratory paths
  still answer after the additions.

Run from the repo root:  python scripts/verify_workstation.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.api.routes import dossiers as work  # noqa: E402
from app.db.models import Dossier, MediaObservation, Submission, User  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.schemas.analyst import NoteCreate  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def _dossier_with_media(db) -> Dossier | None:
    best: tuple[int, Dossier] | None = None
    for dossier in db.scalars(select(Dossier)).all():
        sub_ids = [s.id for s in db.scalars(select(Submission).where(Submission.dossier_id == dossier.id)).all()]
        if not sub_ids:
            continue
        count = len(db.scalars(select(MediaObservation).where(MediaObservation.submission_id.in_(sub_ids))).all())
        if count and (best is None or count > best[0]):
            best = (count, dossier)
    return best[1] if best else None


def main() -> int:
    print("Phase 4 — Analyst Workstation backend verification (§17-§19)\n")
    db = SessionLocal()

    analyst = db.scalars(select(User).where(User.is_active.is_(True))).first()
    check("an active analyst account exists", analyst is not None)
    dossier = _dossier_with_media(db)
    check("a dossier with media observations exists", dossier is not None)
    if dossier is None or analyst is None:
        print("\nRESULT: cannot continue without a dossier; run verify_multimodal.py / seed_demo.py first.")
        return 1
    print(f"  using dossier '{dossier.title}' ({dossier.id})\n")

    # ---- §17 relationship graph ----
    print("[§17 relationship graph]")
    graph = work.dossier_graph(dossier.id, analyst, db)
    node_ids = {n.id for n in graph.nodes}
    kinds = {n.kind for n in graph.nodes}
    check("graph has a dossier node", f"dossier:{dossier.id}" in node_ids, str(sorted(kinds)))
    check("graph includes report nodes", "report" in kinds)
    check("graph includes evidence nodes", "evidence" in kinds)
    check("graph includes claim nodes", "claim" in kinds, str(sorted(kinds)))
    check("every edge endpoint is a known node",
          all(e.source in node_ids and e.target in node_ids for e in graph.edges),
          str([e.id for e in graph.edges if e.source not in node_ids or e.target not in node_ids][:3]))
    check("membership edges link the dossier to its reports",
          any(e.kind == "membership" and e.source == f"dossier:{dossier.id}" for e in graph.edges))
    check("evidence edges link reports to originals",
          any(e.kind == "evidence" for e in graph.edges))
    check("claim edges are marked as machine proposals",
          all(e.machine_proposed for e in graph.edges if e.kind == "claim"))
    check("correlation edges carry an explanation",
          all(e.explanation for e in graph.edges if e.kind == "correlation"))
    check("a machine proposal is never also human-confirmed",
          not any(e.machine_proposed and e.human_confirmed for e in graph.edges))
    check("graph counts are reported", isinstance(graph.counts, dict) and "reports" in graph.counts)
    print(f"  {graph.counts}")

    # ---- §18 workspace ----
    print("\n[§18 dossier workspace]")
    workspace = work.dossier_workspace(dossier.id, analyst, db)
    check("timeline covers every report", len(workspace.timeline) == graph.counts["reports"])
    check("timeline exposes all four clocks",
          all(hasattr(row, "event_reported_at") and hasattr(row, "source_published_at")
              and hasattr(row, "submitted_at") and hasattr(row, "processed_at") for row in workspace.timeline))
    check("timeline reports carry a reference code", all(r.reference_code for r in workspace.timeline))
    check("provenance links are provided", len(workspace.provenance) >= 1)
    check("notes list is present", isinstance(workspace.notes, list))
    check("decisions list is present", isinstance(workspace.decisions, list))
    check("activity list is present", isinstance(workspace.activity, list))

    # ---- §18 analyst note write path ----
    body = f"verify_workstation note {uuid.uuid4().hex[:8]}"
    created = work.add_note(dossier.id, NoteCreate(body=body), analyst, db)
    check("a note was written", created.body == body)
    check("the note is attributed", created.author_name == analyst.display_name)
    check("the note is timestamped", created.created_at is not None)
    workspace2 = work.dossier_workspace(dossier.id, analyst, db)
    check("the note appears in the workspace", any(n.id == created.id for n in workspace2.notes))
    check("the note write is audited",
          any(a.action == "analyst.note_added" for a in workspace2.activity),
          str([a.action for a in workspace2.activity][:6]))

    # ---- §19 PDF export ----
    print("\n[§19 PDF briefing export]")
    response = work.export_pdf(dossier.id, analyst, db)
    pdf = bytes(response.body)
    check("export returns a PDF content type",
          response.headers.get("content-type") == "application/pdf", str(response.headers.get("content-type")))
    check("export is real PDF bytes", pdf[:5] == b"%PDF-", f"head={pdf[:8]!r}")
    check("export ends with an EOF marker", pdf.rstrip()[-5:] == b"%%EOF", f"tail={pdf[-8:]!r}")
    check("export is a non-trivial document", len(pdf) > 1500, f"{len(pdf)} bytes")
    check("export sets a download filename",
          "attachment" in (response.headers.get("content-disposition") or ""))

    # ---- regression: older paths still answer ----
    print("\n[regression]")
    detail = work.get_dossier(dossier.id, analyst, db)
    check("dossier detail still builds", detail.id == dossier.id)
    lab = work.dossier_laboratory(dossier.id, analyst, db)
    check("laboratory still builds", lab.counts["observations"] > 0)
    check("laboratory evidence now carries processing history",
          all(isinstance(row.processing_history, list) for row in lab.evidence))
    check("laboratory evidence carries a full sha256",
          all(row.full_sha256 and len(row.full_sha256) == 64 for row in lab.evidence), "")

    db.close()
    print(f"\nRESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

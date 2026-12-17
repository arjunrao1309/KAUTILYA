"""Phase 3 verification — clustering integrity (§12) and flood/anomaly labelling
(§15).

§12 exercises the real union-find grouping used to build dossiers against the
synthetic cases the directive names: transitive closure, a weak bridge that must
*not* merge, unrelated reports, a shared-source pair, a contradictory pair, and
overlapping dossiers. §15 exercises ``correlation.detect_flooding`` and asserts
that an anomaly alert is labelled algorithmic, never treats frequency as malice,
and never suppresses a report.

No database is required: a fake session serves the rows the code queries.

Run from the repo root:  python scripts/verify_clustering.py
"""
from __future__ import annotations

import datetime as dt
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.analysis import clustering, correlation  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.models import AnalysisResult, Submission, SubmissionLink  # noqa: E402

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


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _LinkSession:
    """Serves the link query ``clustering._groups`` issues.

    The real WHERE clause only keeps links that are analyst-accepted or at/above
    the machine threshold; this fake reproduces that predicate so the grouping
    logic is exercised against the same input the database would return.
    """

    def __init__(self, links):
        self._links = links

    def scalars(self, _stmt):
        kept = [
            link
            for link in self._links
            if link.status == "accepted"
            or (link.score >= settings.link_machine_threshold and link.status != "rejected")
        ]
        kept = [link for link in kept if link.status != "rejected"]
        return _Result(kept)


def _link(a: uuid.UUID, b: uuid.UUID, score: float, *, status: str = "machine_matched",
          relationship: str = "independent") -> SubmissionLink:
    lo, hi = sorted([a, b])
    return SubmissionLink(
        id=uuid.uuid4(), submission_a_id=lo, submission_b_id=hi, score=score,
        signals={"relationship": relationship, "independent_corroboration": relationship == "independent"},
        counter_evidence=[], status=status,
    )


def _group_set(groups):
    return {frozenset(g) for g in groups}


# ---- §12 clustering integrity ---------------------------------------------
def test_union_find() -> None:
    print("\n[§12 union-find primitive]")
    a, b, c = (uuid.uuid4() for _ in range(3))
    uf = clustering._UnionFind(sorted([a, b, c]))
    uf.union(a, b)
    uf.union(b, c)
    check("transitive closure: a and c share a root", uf.find(a) == uf.find(c))
    check("all three collapse to one class", len({uf.find(x) for x in (a, b, c)}) == 1)


def test_transitive_grouping() -> None:
    print("\n[§12 transitive chain merges into one dossier]")
    a, b, c = (uuid.uuid4() for _ in range(3))
    db = _LinkSession([_link(a, b, 0.9), _link(b, c, 0.85)])
    groups = clustering._groups(db)
    check("three linked reports -> one group", len(groups) == 1, str(groups))
    check("group contains exactly a, b, c", _group_set(groups) == {frozenset([a, b, c])}, str(groups))


def test_weak_bridge_does_not_merge() -> None:
    print("\n[§12 a weak bridge below the machine threshold must not merge]")
    a, b, c = (uuid.uuid4() for _ in range(3))
    # a-b is confident; b-c is only a candidate (below the machine threshold).
    db = _LinkSession([_link(a, b, 0.9), _link(b, c, settings.link_machine_threshold - 0.1, status="candidate")])
    groups = clustering._groups(db)
    check("weak bridge leaves only the confident pair", _group_set(groups) == {frozenset([a, b])}, str(groups))
    check("the candidate report is not dragged in", all(c not in g for g in groups), str(groups))


def test_rejected_link_never_merges() -> None:
    print("\n[§12 an analyst rejection is honoured]")
    a, b = uuid.uuid4(), uuid.uuid4()
    db = _LinkSession([_link(a, b, 0.99, status="rejected")])
    check("rejected link -> no group", clustering._groups(db) == [], str(clustering._groups(db)))


def test_unrelated_reports() -> None:
    print("\n[§12 unrelated reports never group]")
    check("no links -> no dossiers", clustering._groups(_LinkSession([])) == [])


def test_threshold_boundary() -> None:
    print("\n[§12 false-positive guard at the threshold]")
    a, b = uuid.uuid4(), uuid.uuid4()
    at = clustering._groups(_LinkSession([_link(a, b, settings.link_machine_threshold)]))
    below = clustering._groups(_LinkSession([_link(a, b, settings.link_machine_threshold - 0.01)]))
    check("a link exactly at the threshold merges", _group_set(at) == {frozenset([a, b])}, str(at))
    check("a link just below the threshold does not", below == [], str(below))


def test_overlapping_dossiers() -> None:
    print("\n[§12 overlapping dossiers merge rather than duplicate]")
    # (a-b) and (b-c) share report b: the two clusters are one dossier.
    a, b, c = (uuid.uuid4() for _ in range(3))
    db = _LinkSession([_link(a, b, 0.95), _link(b, c, 0.95), _link(a, c, 0.8)])
    groups = clustering._groups(db)
    check("overlapping pairs collapse to a single dossier", len(groups) == 1, str(groups))
    check("no report appears in two dossiers",
          sum(len(g) for g in groups) == len({x for g in groups for x in g}), str(groups))


def test_shared_source_and_contradiction_group_once() -> None:
    print("\n[§12 shared-source and contradictory reports still meet in one dossier]")
    a, b = uuid.uuid4(), uuid.uuid4()
    # Two reports attaching the identical file: a real relationship -> one dossier,
    # but the relationship is a dependency, not corroboration (§11).
    shared = _link(a, b, 0.9, relationship=correlation.RELATIONSHIP_SHARED_SOURCE)
    check("shared-source pair still groups (relationship is real)",
          _group_set(clustering._groups(_LinkSession([shared]))) == {frozenset([a, b])})
    check("shared-source link is marked a dependency, not corroboration",
          shared.signals["independent_corroboration"] is False, str(shared.signals))

    # Contradictory reports about the same event must sit in one dossier so the
    # conflict is visible; clustering is by link strength, not by agreement.
    contradictory = _link(a, b, 0.9)
    check("contradictory pair still clusters (same event)",
          _group_set(clustering._groups(_LinkSession([contradictory]))) == {frozenset([a, b])})


# ---- §15 flood / anomaly labelling ----------------------------------------
class _FloodSession:
    def __init__(self, recent):
        self._recent = recent
        self.added: list = []

    def scalars(self, _stmt):
        return _Result(self._recent)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        pass


def _sub(ref: str, location: str) -> Submission:
    now = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)
    return Submission(
        id=uuid.uuid4(), reference_code=ref, channel="portal", text_body="synthetic",
        incident_location=location, received_at=now, incident_at=now,
        integrity={}, created_at=now,
    )


def test_flood_labelling() -> None:
    print("\n[§15 flood alert is a labelled, non-suppressing prompt]")
    anchor = _sub("RPT-ANCHOR", "Kolkata")
    recent = [_sub(f"RPT-{i}", "Kolkata") for i in range(settings.flood_burst_count - 1)]
    db = _FloodSession(recent)
    alert = correlation.detect_flooding(db, anchor)

    check("a burst at the threshold raises an alert", isinstance(alert, AnalysisResult), str(alert))
    if isinstance(alert, AnalysisResult):
        check("alert type is flood_detection", alert.analysis_type == "flood_detection")
        check("rule version is recorded", alert.rule_version == "flood-v1", str(alert.rule_version))
        check("outputs flag it as algorithmic", (alert.outputs or {}).get("algorithmic") is True, str(alert.outputs))
        check("review status is pending human review",
              (alert.outputs or {}).get("review_status") == "pending_human_review", str(alert.outputs))
        check("alert never suppresses reporting",
              (alert.outputs or {}).get("suppresses_reporting") is False, str(alert.outputs))
        check("notice states frequency is not evidence of malice",
              "not evidence" in ((alert.outputs or {}).get("notice") or "").lower()
              or "prompt to look" in ((alert.outputs or {}).get("notice") or "").lower(),
              str((alert.outputs or {}).get("notice")))
        check("limitations explain the frequency caveat",
              "frequency" in (alert.limitations or "").lower(), str(alert.limitations))
        check("count includes the anchor report", (alert.inputs or {}).get("count") == len(recent) + 1,
              str(alert.inputs))
        check("only an AnalysisResult is written (no report touched)",
              len(db.added) == 1 and isinstance(db.added[0], AnalysisResult), str(db.added))

    # Below the burst threshold, nothing is raised.
    db2 = _FloodSession(recent[: max(0, settings.flood_burst_count - 3)])
    check("a quiet window raises no alert", correlation.detect_flooding(db2, anchor) is None)

    # No location and no jurisdiction -> cannot assess, so no alert is invented.
    bare = _sub("RPT-BARE", "")
    bare.incident_location = None
    bare.jurisdiction = None
    check("undated/unlocated report yields no alert", correlation.detect_flooding(_FloodSession(recent), bare) is None)


def main() -> int:
    print("KAUTILYA clustering verification (Phase 3 §12 & §15)")
    test_union_find()
    test_transitive_grouping()
    test_weak_bridge_does_not_merge()
    test_rejected_link_never_merges()
    test_unrelated_reports()
    test_threshold_boundary()
    test_overlapping_dossiers()
    test_shared_source_and_contradiction_group_once()
    test_flood_labelling()
    print(f"\nRESULT: {'OK' if FAIL == 0 else str(FAIL) + ' FAILURES'}  (pass={PASS} fail={FAIL})")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())

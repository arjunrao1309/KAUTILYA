"""Operational observability (Phase 7 §26).

Two complementary views over the same probes:

* :mod:`app.observability.metrics` — Prometheus series served at ``GET /metrics``
  and scraped by Prometheus/Grafana;
* :mod:`app.observability.health` — a human-readable JSON snapshot served to the
  administrator console at ``GET /api/v1/operations/snapshot``.

Importing this package has no side effects beyond registering metric families.
"""

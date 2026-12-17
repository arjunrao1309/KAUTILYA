# KAUTILYA

**An open-source-intelligence (OSINT) platform for counter-terrorism reporting, correlation and
analyst decision support.**

<img width="1897" height="862" alt="image" src="https://github.com/user-attachments/assets/cba5bf20-1b90-4715-b31c-daeeb3153567" />

<img width="1877" height="782" alt="image" src="https://github.com/user-attachments/assets/55f35502-7634-4b43-af87-60257fe8cfc1" />

<img width="1892" height="777" alt="image" src="https://github.com/user-attachments/assets/4a86d353-ead8-4a17-8075-1b655059358a" />

<img width="1877" height="846" alt="image" src="https://github.com/user-attachments/assets/1aa675ce-f660-4d41-beb3-7ec7aaae230c" />

<img width="1887" height="835" alt="image" src="https://github.com/user-attachments/assets/5a06aace-c0df-44a8-a6b4-084dda57f44a" />

<img width="1896" height="847" alt="image" src="https://github.com/user-attachments/assets/d2160319-2115-476e-ae26-cfed28d60000" />

KAUTILYA is a three-layer system. A citizen submits a report about something they saw; a hidden
correlation engine — *the Grinder* — compares every report against every other report and against
everything already known, and fuses the ones that belong together into a single **unified report**;
an officer then opens that unified report in a locked-down **analyst workstation** and is briefed by
an AI assistant that can read the evidence, cite it, and answer questions about it.

It is deliberately built to operate on **open, public sources and citizen-supplied evidence only**.
It never touches private, classified or legacy government databases. Where an identification would
normally require such a database, the platform uses a **mock gallery** built from publicly published
material and clearly-labelled AI-generated stand-ins.

> The officer keeps the steering wheel. The machine proposes; the human disposes. Every automated
> judgement is recorded as a *proposal* with its signals and its counter-evidence, and nothing is
> promoted to fact without a named human decision in the append-only audit log.

---

## 1. The three layers

| Layer | App | Port | Audience |
| --- | --- | --- | --- |
| Citizen intake portal | `apps/citizen-portal` | 5173 | Public |
| The Grinder + API (hidden middleware) | `backend` | 8000 | Internal |
| Analyst workstation | `apps/analyst-workstation` | 5174 | Cleared officers |
| Administrator console | `apps/analyst-workstation` (`/admin/*`) | 5174 | System administrators |

```
                       ┌───────────────────────────────────────────────┐
  citizen ──────────▶  │  CITIZEN INTAKE PORTAL  (apps/citizen-portal) │
  (text / image /      │  register → verify identity → submit report   │
   audio / video /     └───────────────────────┬───────────────────────┘
   document)                                   │  multipart upload
                                               ▼
                       ┌───────────────────────────────────────────────┐
                       │  KAUTILYA API  (backend/app)                  │
                       │  object store (original bytes, SHA-256)       │
                       │  ─────────────────────────────────────────── │
                       │  THE GRINDER  (backend/app/analysis)          │
                       │   • media enrichment (caption / transcript)   │
                       │   • claim + entity extraction                 │
                       │   • deterministic embedding (vector)          │
                       │   • weighted pair scoring  → candidate links  │
                       │   • flooding detection  → burst alert         │
                       │   • union-find clustering → DOSSIER (unified) │
                       └───────────────────────┬───────────────────────┘
                                               │  dossiers, evidence, links
                                               ▼
                       ┌───────────────────────────────────────────────┐
                       │  ANALYST WORKSTATION (apps/analyst-workstation)│
                       │  AI debrief (ICD 203) · corridor chat          │
                       │  link decisions · flood alerts · OSINT search  │
                       │  evidence viewer · timeline · geospatial plot  │
                       │  ── administrators ──                          │
                       │  accounts · audit access · configuration       │
                       └───────────────────────────────────────────────┘
```

**Abstraction boundary.** The citizen never sees the Grinder. The analyst never sees raw correlated
scores as *conclusions* — only as *proposals with rationale*. The middleware is invisible to both
and is the only place where reports are compared to one another.

---

## 2. Founding principles and toolchain

### Backend (Python 3.12) — `backend/`

| Concern | Choice | Why |
| --- | --- | --- |
| API | **FastAPI** + **uvicorn** | typed, async-capable, OpenAPI for free |
| Validation / settings | **Pydantic v2** + `pydantic-settings` | one typed settings object; secrets from `infra/.env` |
| ORM / data | **SQLAlchemy 2.x** (typed `Mapped[...]`) + **psycopg 3** | modern typed models |
| Database | **PostgreSQL 17** | JSONB, `CHECK` constraints, append-only audit table |
| Migrations | **Alembic** (`0001`–`0009`) | reproducible schema, incl. audit-immutability trigger |
| Observability | **Prometheus** client + **Grafana** | `/metrics` exposition, admin snapshot, provisioned dashboard |
| Object storage | **SeaweedFS** (S3 API) via **boto3** | original evidence kept byte-for-byte, content-addressed by SHA-256 |
| Cache / sessions | **Redis** | session + rate-limit substrate |
| LLM | **Groq** (OpenAI-compatible REST over **httpx**) | `llama-3.3-70b-versatile` (text), `llama-4-scout` (vision), `whisper-large-v3` (audio) |
| Hashing | **Argon2id** (`argon2-cffi`) | password storage |
| Embeddings | built-in deterministic feature-hashing (`kautilya-hash-v1`, 384-d); optional **sentence-transformers** neural model | zero-dependency reproducible fallback; neural upgrade when installed |
| Vector store | **ChromaDB** (`chromadb`) | persisted ANN index for RAG; lexical hashing kept as the fallback |
| Video / audio decode | **FFmpeg** (`imageio-ffmpeg` wheel) + **OpenCV** (`opencv-python-headless`) | real metadata, keyframes, scene scores, audio demux |
| Speech recognition | **faster-whisper** (`ctranslate2`) local ASR | genuine timestamped ASR; Groq Whisper as a remote alternative |
| OCR | **Tesseract** via `pytesseract` | real OCR with word boxes, per-line confidence, engine version |
| Document parsing | **pypdf**, **python-docx**, **lxml** | PDF / DOCX / scanned-PDF text + page + table extraction |
| LLM providers | **Groq** · **Google Gemini** · **Ollama** (offline sentinel) over **httpx** | provider fallback, health checks, retries, token/latency/cost provenance |

**Design rule: the platform is fully functional with no API key.** Every LLM-dependent step
(captioning, transcription, claim extraction, debrief, chat, OSINT synthesis) has a deterministic
offline path. `llm.provider` reports the *resolved* provider (`"groq"`, `"gemini"`, `"ollama"` or
`"offline"`), and `llm.available` gates the rich paths. This keeps the prototype demonstrable,
testable and cheap, and makes a provider key an *enhancement* rather than a *requirement*.

**No synthetic output is ever presented as real.** Every multimodal observation carries an
`is_synthetic` flag and an `extraction_engine` string; if a real tool (FFmpeg, Tesseract, a Whisper
model) is not available on the host, the engine records that the capability is unavailable instead
of silently substituting a stand-in. The runtime tool inventory is exposed by
`app/services/capabilities.py`.

### Real multimodal processing (Phase 1)

Extraction is performed by the real tools, not simulated:

- **Video** — `app/services/frames.py` probes the container with FFmpeg/ffprobe (codec, resolution,
  fps, duration) and OpenCV, extracts timestamped keyframes with scene-difference scores, writes
  thumbnails, segments scenes, and demuxes a mono 16 kHz audio track. Every derivative is stored in
  the object store and keyed back to the original file's SHA-256.
- **Audio / ASR** — `app/services/asr.py` decodes the audio track to PCM with FFmpeg and runs
  **faster-whisper** locally (no `av`/PyAV dependency at inference), returning timestamped segments,
  detected language and a confidence. Groq Whisper is used when a key is configured.
- **OCR** — `app/services/ocr.py` runs **Tesseract** over uploaded images, extracted video frames and
  scanned PDF pages, preserving text, bounding-box coordinates, page/frame references, timestamps,
  the engine name + version and per-line confidence.
- **Documents** — `app/services/documents.py` extracts text, page references and tables from PDF,
  scanned PDF, DOCX, TXT, CSV and XLSX, integrating OCR when a page has no text layer.
- **Visual interpretation** — `app/services/multimodal.py` turns frames into non-identifying
  scene/object descriptions, visible-text and timestamped observations with model metadata and
  explicit confidence/limitation notes, always linking back to the exact original frame. **It never
  performs facial recognition, biometric matching or personal identification.**

### Background processing and upload reliability (Phase 5)

Heavy work (multimodal extraction, embedding, RAG indexing, clustering) is moved off the request path
onto **Redis-backed workers** (`app/services/jobs.py`, `app/worker.py`):

- **Queues & lifecycle.** One Redis hash per job holds its whole state (status, attempts, progress,
  result, target). A pending list per named queue, a delayed-retry sorted set, a dead-letter list and
  a worker-heartbeat hash complete the picture. Statuses are
  `queued → running → succeeded | failed | dead | cancelled`.
- **Run a worker.**

  ```powershell
  cd backend
  $env:PYTHONPATH = (Get-Location).Path
  ..\.venv\Scripts\python.exe -m app.worker                  # the 'ingestion' queue
  ..\.venv\Scripts\python.exe -m app.worker ingestion ocr    # several queues
  ```

- **Guarantees.** *A failed job never destroys evidence* — the handlers keep the submission and its
  files; a failure only marks the submission `failed` with a reason. `enqueue(idempotency_key=…)`
  returns the existing job so a retried request cannot double-ingest. A worker that dies leaves an
  orphaned job that the next worker returns to the queue. Cancellation is a flag checked between
  pipeline stages, so a job is never killed mid-write.
- **Inline fallback.** With `jobs_backend=auto` and Redis unreachable, or when Redis is up but no
  live worker is serving the queue, `submit()` runs the handler synchronously and records which
  path was taken — a report is still ingested into a dossier with no worker running.
- **Operations API.** Analysts inspect `/api/v1/jobs`, `/jobs/stats`, `/jobs/workers`, `/jobs/kinds`
  and `/jobs/{id}`; administrators request `/jobs/{id}/cancel`. The API process registers the
  handlers at import (`app/services/job_handlers.py`).
- **Resumable uploads (`app/services/uploads.py`).** The portal stages a large file as disk-backed
  chunks (`POST/PUT/GET/DELETE /api/v1/uploads…`); a partial upload can never be mistaken for a
  complete one because assembly verifies the declared size **and** checksum before it is accepted.
- **Shared intake funnel (`app/services/evidence_intake.py`).** Both the direct multipart path and the
  resumable path pass through the *same* content validation (`file_validation.py`: declared MIME vs the
  sniffed bytes, size) and malware scan (`antivirus.py`: a clamd client, policy `reject` or
  `quarantine`) before the bytes are stored, so a file is checked identically however it arrived.

### Security, governance and privacy (Phase 6)

Authentication, authorisation and data-governance hardening live in
`backend/app/api/routes/analyst.py`, `backend/app/security/` and migration `0009`.

- **Officer sign-in hardening (§22).** TOTP multi-factor authentication is self-enrolled per account
  (`POST /api/v1/analyst/mfa/setup` → `confirm` → `disable`). Sign-in enforces a failed-attempt
  lockout (`LOGIN_MAX_FAILURES` / `LOGIN_LOCK_MINUTES`) and records a login history. Sessions are
  revocable individually or all at once (`/analyst/sessions`, `/sessions/{id}`,
  `/sessions/revoke-all`); password change and single-use, expiring password-reset / account-recovery
  tokens round out the flow.
- **Least-privilege authorisation (§23).** Administering the application does **not** confer
  intelligence access: every evidence/dossier route depends on `current_field_analyst`, which rejects
  administrator accounts. The admin console is limited to accounts, audit and configuration.
- **Data governance (§24).** Submissions carry a retention window (`DEFAULT_RETENTION_DAYS`); a
  submission past retention may be purged **unless** a legal hold is in force. Privacy-request
  workflows cover citizen deletion/anonymisation, evidence retention and periodic access reviews, and
  every data access is audited.
- **No facial identification (§25).** The product performs **no** facial recognition, biometric
  matching or person identification. The face tables were dropped after a dependency audit
  (`migration 0009`); `app/services/multimodal.py` produces non-identifying scene/object descriptions
  only.

### Observability and operations (Phase 7)

`backend/app/observability/` provides two views over the same live probes
(`health.py`) — a Prometheus scrape and an administrator JSON snapshot.

- **Prometheus (`GET /metrics`, no auth).** Metric families cover API requests and latency, LLM
  calls/tokens/cost, OCR/ASR outcomes, job durations, service up/down, queue depth (pending /
  processing / retrying / dead), worker health, storage objects/bytes, disk free, backup status/age,
  audit-chain integrity and provider availability. Live gauges are refreshed on each scrape
  (throttled to 5 s). The standard Python/process collectors ship for free.
- **Administrator snapshot (`GET /api/v1/operations/snapshot`, administrator only).** One JSON
  document: services, jobs/workers, active LLM provider, extraction capabilities, storage capacity,
  disk, backup status and audit integrity. `probe_llm=true` adds a live provider reachability check.
- **Workers.** A worker exposes its own metrics on `WORKER_METRICS_PORT` (`0` disables it).
- **Grafana / Prometheus stack.** Optional `observability` compose profile ships a 15 s scrape config
  and a 19-panel overview dashboard:

  ```powershell
  docker compose --profile observability up -d      # Prometheus :9090 · Grafana :3000
  ```

### Backup and disaster recovery (Phase 7)

```powershell
# create an encrypted backup (passphrase from --passphrase or KAUTILYA_BACKUP_PASSPHRASE)
.\.venv\Scripts\python.exe scripts\backup.py --retain 7

# verify it — recreate it in a scratch database and compare, table by table
.\.venv\Scripts\python.exe scripts\restore.py --verify

# disaster recovery (destructive): restore the live database and re-upload evidence
.\.venv\Scripts\python.exe scripts\restore.py --restore --force
```

`scripts/backup.py` takes a plain-`pg_dump` of the database (through the `kautilya-postgres`
container, or a local client), snapshots every evidence object with its SHA-256, records exact
per-table row counts, and writes a single `backups/kautilya-backup-<stamp>.tar` — sealed with a
streaming AEAD (`app/services/backup_crypto.py`: PBKDF2-HMAC-SHA256 → AES-256-GCM, 1 MiB chunks)
when a passphrase is supplied. A JSON manifest at `backups/latest.json` records the archive, its size,
whether it is encrypted and whether it has been restore-verified.

**A backup is not verified until restoration has been tested.** `scripts/restore.py --verify`
decrypts the archive, re-hashes every object against its recorded digest, restores the dump into a
throwaway scratch database and compares every table's row count with the one captured at backup time
— touching neither the live database nor the live object store. Only on success does it stamp the
manifest `verified: true`, which is what the `/metrics` `kautilya_backup_verified` gauge and the
operations snapshot report.

### Frontend (both apps) — React 19 + Vite + Tailwind CSS v4

| Concern | Choice |
| --- | --- |
| UI | **React 19**, **TypeScript**, **Vite 8** |
| Routing | **react-router-dom 7** |
| Styling | **Tailwind CSS v4** with `@theme` design tokens (`ink`, `saffron`, `canvas`, `surface`, `line`, `fg`) |
| Icons | **lucide-react** |
| Type | Space Grotesk (display) · Plus Jakarta Sans (sans) · IBM Plex Mono (data) |

The two apps share an identical token set so the intake portal and the officer console feel like one
government platform, while the portal reads light and public and the workstation reads dark and
restricted.

### What is *used* vs. what is deliberately *not*

The Grinder is written as **explicit, auditable Python** — the scoring weights, thresholds,
time windows and clustering are visible in `app/analysis/correlation.py` and
`app/analysis/clustering.py`. For a decision-support system that proposes links between reports about
real people, an opaque framework is a liability: an officer must be able to read *why* two reports
were paired. This is the same reason the vector store is a plain JSONB column here rather than an
external ANN index — at prototype scale the whole corpus fits in memory and stays inspectable.

---

## 3. The Grinder — designing the hidden middleware

The Grinder is the whole of `backend/app/analysis/`. It runs on every submission, in one ordered
pipeline (`backend/app/services/ingestion.py → process_submission`):

1. **Enrich** — image → caption (vision model), audio → transcript (Whisper), document → text.
2. **Assemble** — one `doc_text` = title + category + location + narrative + captions + transcripts.
3. **Extract** — claims (one per sentence, typed) and entities (place / object / person / vehicle /
   organisation / event). Always merged with a deterministic gazetteer so place & object coverage
   never depends on the model.
4. **Embed** — `doc_text` → a stable 384-d unit vector stored in `submission_embeddings`.
5. **Score** — compare the new report against *every* other processed report (within a 96 h horizon)
   on six independent signals, combined into one weighted score.
6. **Flood-check** — a burst of reports around one place in a short window is recorded as a
   `flood_detection` analysis result.
7. **Cluster** — union-find over *machine-matched* links rebuilds a dossier (the unified report).

### The six signals (`app/analysis/correlation.py`)

| Signal | Weight | Computation |
| --- | --- | --- |
| Semantic | 0.30 | cosine of the two embedding vectors |
| Entities | 0.25 | Jaccard overlap of canonical entity labels |
| Location | 0.20 | `exp(−haversine_km / 40)` over gazetteer points, else token Jaccard of the location string |
| Temporal | 0.10 | `exp(−Δhours / 96)` on incident time |
| Category | 0.10 | 1.0 if the two reports share a category |
| Evidence | 0.05 | 1.0 if any evidence file hash is shared (identical file re-submitted) |

`score = Σ weightᵢ · signalᵢ`, with a floor of `0.85` whenever the *same file* appears in both
reports (an exact-evidence match is decisive).

- `score ≥ 0.72` (`link_machine_threshold`) → **machine-matched**: the engine is confident.
- `0.55 ≤ score < 0.72` (`link_candidate_threshold`) → **candidate**: shown to an officer to decide.
- below `0.55` → not linked.

### Contradiction, not just agreement

Fusing reports is only half the job — the hard half is knowing when they *conflict*. Every pair is
also checked for **counter-evidence** (`_counter_evidence`), and the notes travel with the link:

- *same entities, different narratives* → "the two narratives describe different things";
- *same place, different category* → a classification conflict;
- *near-simultaneous but otherwise unrelated* → "possible noise or diversion";
- *shared entities, conflicting category* → a threat-classification conflict.

These appear in the dossier's **open questions**, so the unified report carries its own doubts
instead of hiding them.

### Defending against information flooding

The adversary's cheapest attack is not to hide an event but to *drown* it: many low-quality reports
around one location to dilute analyst attention. `detect_flooding` watches for a burst
(`flood_burst_count = 8`) of reports sharing an exact location inside a short window
(`flood_window_minutes = 30`) and records it as an `AnalysisResult` of type `flood_detection` with a
confidence of `0.4` and an explicit limitation: *frequency alone cannot distinguish a genuine
incident from noise or a deliberate flood.* It surfaces in the workstation's **Flood alerts** page.
Note the deliberate restraint: the system flags the *pattern* and hands it to a human — it does not
suppress or delete anything on its own.

### Reproducibility as a feature

The embedding is a deterministic feature hash, not a downloaded model. Two processes, two machines
and two runs produce the same vector for the same text, so the Grinder's output is byte-for-byte
reproducible — which is exactly what you need if a link decision is ever challenged.

---

## 4. Doctrinal mapping (public sources)

KAUTILYA is organised the way open, public descriptions of intelligence work are organised. Nothing
below is classified; it is the standard public vocabulary of the discipline, and each item maps to a
concrete module.

| Public doctrine | In KAUTILYA |
| --- | --- |
| **The intelligence cycle** — direction → collection → processing → analysis/production → dissemination | intake (`reports.py`) → ingestion pipeline → correlation & clustering → analyst debrief & forwarding |
| **All-source fusion / multi-INT** | text, image, audio, video and document evidence all normalise to the same `doc_text` and the same entity graph |
| **Indications & warning (I&W)** | categories, threat keywords and the flooding detector |
| **Link analysis / association matrices** | pairwise `submission_links` with scores and signal breakdowns, rendered as the dossier's corroboration table |
| **Corroboration & deception awareness** | counter-evidence notes; candidate-vs-machine thresholds; unresolved pairs surfaced rather than resolved |
| **Structured analytic writing (ICD 203)** | the analyst assistant answers only in the six mandatory ICD 203 sections — OBSERVED INFORMATION · MACHINE-GENERATED OBSERVATIONS · ANALYTIC ASSESSMENTS · CONTRARY INFORMATION · ALTERNATIVE EXPLANATIONS · INFORMATION GAPS — and the offline engine mirrors the same schema |
| **Source-reliability grading** (the public "Admiralty" / NATO letter–digit scale: A–F for source, 1–6 for information) | `app/analysis/admiralty.py` grades every report offline: source reliability from the collection channel (well-attributed open-source = **B**, anonymous portal = **C**, replay = **F**), information credibility from corroboration and contradiction (1–6), graded **independently** and surfaced per report in the dossier |
| **Geospatial / map intelligence** | `gazetteer.geocode` resolves recognised incident locations to city-centre coordinates and the dossier carries a `map_points` scatter (rendered as an equirectangular plot); unrecognised locations are omitted rather than guessed |
| **OSINT** | `app/services/osint.py` collects public sources only, with citations |
| **Need-to-know / least privilege** | two independent sessions (citizen vs officer), officer `role` + `clearance`, and an administrator role that manages configuration, accounts and audit access but has **no automatic access to evidence** (`current_field_analyst` rejects administrator accounts on every intelligence route) |
| **Auditability** | hash-chained append-only `audit_events`; the database physically blocks UPDATE/DELETE (migration `0002`) |
| **Human oversight** | every machine judgement is a *proposal* requiring a named human accept/reject with a written rationale |

---

## 5. Repository structure

```
kautilya/
├── backend/                       # FastAPI service, the Grinder, and the data layer
│   ├── app/
│   │   ├── analysis/              # ◀ THE GRINDER
│   │   │   ├── correlation.py     #   six-signal scoring, links, flooding detection
│   │   │   ├── clustering.py      #   union-find → dossiers → unified-report content
│   │   │   ├── admiralty.py       #   NATO A–F / 1–6 source & information grading
│   │   │   ├── embeddings.py      #   deterministic 384-d feature hashing
│   │   │   ├── extraction.py      #   claims + entities (LLM-assisted, rule fallback)
│   │   │   ├── heuristics.py      #   offline classification, entities, narration
│   │   │   └── gazetteer.py       #   public place coords (+ geocode), categories, synonyms
│   │   ├── api/
│   │   │   ├── router.py          #   /api/v1 aggregation
│   │   │   ├── setup.py           #   CORS, validation handler, officer seeding on startup
│   │   │   ├── deps.py            #   sessions, roles (analyst / admin), origin enforcement
│   │   │   └── routes/            #   auth · verification · reports · analyst · dossiers · admin · jobs · uploads
│   │   ├── core/config.py         #   the one typed Settings object (reads infra/.env)
│   │   ├── db/
│   │   │   ├── models.py          #   the whole schema as typed models
│   │   │   └── session.py         #   engine + SessionLocal + Base
│   │   ├── llm/                   #   providers.py (groq·gemini·ollama·offline) · client.py (traced facade)
│   │   ├── schemas/               #   Pydantic request/response contracts
│   │   ├── security/              #   passwords · sessions · analyst sessions · audit chain · MFA
│   │   ├── observability/         #   health.py (live probes + snapshot) · metrics.py (Prometheus)
│   │   ├── services/              #   ingestion · media · frames · asr · ocr · documents · multimodal
│   │   │                          #   · observations · extraction · rag · vector_index · verification · osint · accounts
│   │   │                          #   · jobs · job_handlers (Phase 5 queues) · uploads · evidence_intake
│   │   │                          #   · file_validation · antivirus · backup_crypto (Phase 7)
│   │   ├── storage/               #   object_store.py (S3) · media.py (kind classification)
│   │   ├── worker.py              #   background worker entry point: python -m app.worker
│   │   └── main.py                #   app factory + /health + /metrics
│   ├── alembic/versions/          #   0001 schema · 0002 audit append-only · 0003 citizen sessions
│   │                              #   0004 analyst+embeddings · 0005 media · 0006 evidence chunks
│   │                              #   0007 link machine match · 0008 analyst notes · 0009 security & governance
│   ├── alembic.ini
│   └── requirements.txt
├── apps/
│   ├── citizen-portal/            # React intake portal (public)
│   │   └── src/{pages,components,layouts,lib,auth,styles}
│   └── analyst-workstation/       # React officer console (restricted) + admin console
│       └── src/{pages,components,lib,auth,styles}
├── infra/
│   ├── docker-compose.yml         # Postgres 17 · Redis · Chroma · SeaweedFS (+ observability profile)
│   ├── prometheus/prometheus.yml  # 15 s scrape of the API and worker
│   ├── grafana/                   # provisioned datasource + 19-panel overview dashboard
│   ├── .env.example               # template — copy to infra/.env and fill in
│   └── seaweedfs/s3.json          # S3 credentials for the local object store
├── scripts/
│   ├── check_infra.py             # round-trips Postgres + object storage, prints PASS/FAIL
│   ├── verify_foundation.py       # schema & foundation checks
│   ├── verify_auth.py             # citizen auth end-to-end
│   ├── verify_security.py         # §22–§25 auth hardening, authorisation, governance, no-face-ID
│   ├── verify_observability.py    # §26 metrics/snapshot + §27 backup → restore → verify
│   ├── verify_verification.py     # identity + background verification flow
│   ├── verify_multimodal.py       # real multimodal extraction end to end
│   ├── verify_rag.py              # hybrid retrieval + citation validation
│   ├── verify_rag_compat.py       # embedding model-compatibility guard + re-indexing
│   ├── verify_lab.py              # evidence laboratory
│   ├── verify_workstation.py      # analyst workstation API surface
│   ├── verify_jobs.py             # §20 job queue + worker dispatch + §21 uploads/scanning
│   ├── verify_clustering.py       # §12 clustering integrity
│   ├── verify_reconciliation.py   # §13–§14 claim reconciliation & contradiction management
│   ├── verify_grinder.py          # shared-evidence semantics + Admiralty (no DB)
│   ├── verify_llm_providers.py    # provider retry/backoff, cost, health (no DB)
│   ├── verify_e2e.py              # §29 full citizen→analyst lifecycle, end to end
│   ├── benchmark.py               # §28 synthetic benchmark framework with known ground truth
│   ├── backup.py                  # §27 automated encrypted PostgreSQL + object-store backup
│   ├── restore.py                 # §27 restore + verified restore test (scratch database)
│   ├── _phase1_smoke.py           # documents / OCR / embeddings (no DB)
│   ├── _phase1_video_smoke.py     # real video decode + local ASR (no DB)
│   └── seed_demo.py               # load a demonstrable corpus (citizens + reports + flood)
├── pyproject.toml                 # tooling config (ruff · pytest · mypy)
├── docker-compose.yml             # convenience wrapper: `docker compose up -d` from the root
└── README.md
```

---

## 6. Quickstart

### Prerequisites

- Docker (for Postgres, Redis, Chroma, SeaweedFS)
- Python **3.12**
- Node.js **20+**

### 1 — Infrastructure

```bash
cp infra/.env.example infra/.env        # then edit the secrets
docker compose up -d                    # from the repo root (wraps infra/docker-compose.yml)
```

Ports: Postgres `5432` · Redis `6379` · Chroma `8001` · SeaweedFS `8333`.
*(Chroma is mapped to 8001 on the host because 8000 is the API itself.)*

### 2 — Backend

```bash
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
```

Apply migrations and check the infrastructure (run from `backend/` so `app` is importable):

```powershell
cd backend
$env:PYTHONPATH = (Get-Location).Path
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe ..\scripts\check_infra.py
```

Start the API:

```powershell
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Health: <http://127.0.0.1:8000/health> · Metrics: <http://127.0.0.1:8000/metrics> · OpenAPI: <http://127.0.0.1:8000/docs>

### 3 — Frontends

```bash
cd apps/citizen-portal      && npm install && npm run dev    # http://localhost:5173
cd apps/analyst-workstation && npm install && npm run dev    # http://localhost:5174
```

Both dev servers proxy `/api` to `http://127.0.0.1:8000`.

### 4 — A demonstrable corpus (optional but recommended)

With the infrastructure up and migrations applied:

```powershell
cd backend
$env:PYTHONPATH = (Get-Location).Path
..\.venv\Scripts\python.exe ..\scripts\seed_demo.py
```

This creates a verified demo citizen, a set of correlated reports that cluster into dossiers, and a
burst of low-quality reports around one location that trips the flooding detector. Re-run with
`--reset` for a clean corpus.

---

## 7. Accounts and the demo flow

**Officer.** No default credential ships. Set one in `infra/.env`:

```
ANALYST_SEED_PASSWORD=<a strong password>
ANALYST_SEED_USERNAME=analyst
```

The account is created on API startup. Sign in at <http://localhost:5174>.

**Administrator.** The platform has three roles — Citizen, Analyst and **Administrator**. No
administrator credential ships either; set one in `infra/.env`:

```
ADMIN_SEED_PASSWORD=<a strong password>
ADMIN_SEED_USERNAME=administrator
```

The administrator account is created on API startup with `clearance = 0` and lands in the console at
`/admin/accounts`. It can manage accounts (create, edit role/clearance, activate/deactivate, reset
passwords), read the audit trail and verify the hash chain, and view the runtime configuration.

**Separation of duties.** Administering the application does **not** grant intelligence access. Every
route that reaches evidence or dossiers depends on `current_field_analyst`, which rejects
administrator accounts with `403`; the administrator navigation shows only Accounts, Audit and
Configuration. This is a deliberate design decision, not a limitation.

**Citizen.** Register at <http://localhost:5173/register>. Verification is a **mock provider** with
deterministic outcomes keyed off the last four digits of the ID you type (development only):

| Last 4 digits | Outcome |
| --- | --- |
| `9901`, `9902` | routed to manual **review** |
| `9990`, `9999` | **failed** |
| anything else | **passed** |

Like a public tip line, intake never refuses a report because verification is incomplete: a citizen
can submit reports at any point (only suspended accounts and accounts pending deletion are blocked).
Verification level is instead recorded as `source_vetting` on the submission and feeds the Admiralty
source grade. The console shows a notice while verification is pending so the reporter knows their
tip will carry an **unverified** source rating until identity and background checks pass.

**The end-to-end story.** Register → verify → submit a report (text plus any of image/audio/video/
document) → submit a second, similar report → watch them appear as one dossier in the workstation →
open it, read the AI debrief, ask the corridor chat a question, accept or reject the proposed link
with a rationale, and see the decision written to the audit log.

---

## 8. Configuration reference (`infra/.env`)

| Key | Default | Notes |
| --- | --- | --- |
| `POSTGRES_*`, `REDIS_*`, `S3_*` | — | infrastructure credentials |
| `CHROMA_HOST` / `CHROMA_PORT` | `localhost` / `8001` | host port 8001 (API owns 8000) |
| `LLM_PROVIDER` | `auto` | `auto` resolves groq → gemini → ollama → offline |
| `LLM_PROMPT_VERSION` | `kautilya-prompt-v2` | stamped on every generation for provenance |
| `LLM_TIMEOUT_SECONDS` | `45` | per provider call |
| `LLM_MAX_RETRIES` / `LLM_RETRY_BACKOFF_SECONDS` | `3` / `0.75` | retry on network errors, 429 and 5xx, honouring `Retry-After` |
| `GROQ_API_KEY` | *(unset)* | unset ⇒ the Groq provider is skipped |
| `GROQ_TEXT_MODEL` | `llama-3.3-70b-versatile` | debrief, chat, extraction, OSINT synthesis |
| `GROQ_VISION_MODEL` | `meta-llama/llama-4-scout-17b-16e-instruct` | image captioning |
| `GROQ_AUDIO_MODEL` | `whisper-large-v3` | audio transcription |
| `GEMINI_API_KEY` | *(unset)* | Google Gemini text + vision provider |
| `OLLAMA_BASE_URL` | *(unset)* | fully offline local LLM endpoint |
| `KAUTILYA_TESSERACT` | *(auto-detected)* | path to the Tesseract binary; set when it is not on `PATH` (e.g. `C:\Program Files\Tesseract-OCR\tesseract.exe`) |
| `KAUTILYA_FFMPEG` / `KAUTILYA_FFPROBE` | *(auto-detected)* | override the FFmpeg/ffprobe binaries; falls back to the `imageio-ffmpeg` wheel |
| `KAUTILYA_ASR_MODEL` | `base` | faster-whisper model size (`tiny`…`large-v3`) |
| `KAUTILYA_ASR_DEVICE` | `cpu` | `cpu` or `cuda` |
| `KAUTILYA_ASR_COMPUTE_TYPE` | `int8` | `int8` / `float16` / `float32` |
| `ANALYST_SEED_PASSWORD` | *(unset)* | unset ⇒ no officer account is created |
| `ADMIN_SEED_PASSWORD` | *(unset)* | unset ⇒ no administrator account is created |
| `ADMIN_ROLE` | `administrator` | the role name that unlocks `/admin/*` |
| `EVIDENCE_MAX_BYTES` | `209715200` (200 MiB) | per file |
| `EVIDENCE_MAX_FILES` | `10` | per report |
| `LINK_MACHINE_THRESHOLD` | `0.72` | auto-cluster threshold |
| `LINK_CANDIDATE_THRESHOLD` | `0.55` | surface-for-review threshold |
| `CORRELATION_TIME_WINDOW_HOURS` | `96` | comparison horizon |
| `FLOOD_BURST_COUNT` / `FLOOD_WINDOW_MINUTES` | `8` / `30` | flooding detector |
| `COOKIE_SECURE` | `false` | set `true` behind HTTPS |
| `JOBS_BACKEND` | `auto` | `auto` (queue if Redis is up, else inline) · `redis` (fail if down) · `inline` |
| `JOBS_MAX_ATTEMPTS` | `3` | attempts before a job is dead-lettered |
| `JOBS_RETRY_BACKOFF_SECONDS` | `5` | base for the exponential retry backoff |
| `JOBS_POLL_TIMEOUT_SECONDS` | `5` | `BLMOVE` blocking-claim timeout |
| `JOBS_WORKER_HEARTBEAT_SECONDS` | `15` | worker heartbeat interval |
| `JOBS_WORKER_STALE_SECONDS` | `60` | a worker with no heartbeat within this window is considered dead |
| `UPLOAD_CHUNK_BYTES` | `8388608` (8 MiB) | resumable-upload chunk size |
| `UPLOAD_SESSION_TTL_SECONDS` | `86400` | staged chunk sessions expire after this |
| `UPLOAD_TEMP_DIR` | *(system temp)* | parent directory for staged upload sessions |
| `CLAMAV_ENABLED` | `false` | set `true` to scan uploads with a clamd daemon |
| `CLAMAV_HOST` / `CLAMAV_PORT` | `localhost` / `3310` | clamd endpoint |
| `CLAMAV_TIMEOUT_SECONDS` | `30` | clamd socket timeout |
| `MALWARE_POLICY` | `reject` | `reject` (refuse the upload) or `quarantine` (store sealed, never enriched) |
| `MFA_ISSUER` | `KAUTILYA` | label shown by authenticator apps for officer TOTP |
| `PASSWORD_RESET_TTL_MINUTES` | `30` | lifetime of a single-use password-reset / recovery token |
| `PASSWORD_RESET_RETURN_TOKEN` | `false` | return the reset token in the response when no mail relay is configured (development only) |
| `DEFAULT_RETENTION_DAYS` | `365` | retention window stamped on a new submission (§24) |
| `LOGIN_MAX_FAILURES` / `LOGIN_LOCK_MINUTES` | `5` / `15` | officer sign-in lockout |
| `WORKER_METRICS_PORT` | `0` | Prometheus port a worker exposes (`0` disables it) |
| `KAUTILYA_BACKUP_PASSPHRASE` | *(unset)* | when set, `scripts/backup.py` encrypts the archive |

---

## 9. Verification

```powershell
# infrastructural round-trip (needs Docker up): run from backend/ with $env:PYTHONPATH set
..\.venv\Scripts\python.exe ..\scripts\check_infra.py         # Postgres + object storage round-trip
..\.venv\Scripts\python.exe ..\scripts\verify_foundation.py   # schema / foundation
..\.venv\Scripts\python.exe ..\scripts\verify_auth.py         # citizen auth
..\.venv\Scripts\python.exe ..\scripts\verify_verification.py # verification flow
..\.venv\Scripts\python.exe ..\scripts\verify_multimodal.py   # real video/audio/image/OCR/document extraction
..\.venv\Scripts\python.exe ..\scripts\verify_rag.py          # hybrid retrieval + citation validation
..\.venv\Scripts\python.exe ..\scripts\verify_rag_compat.py   # model-compatibility guard + re-indexing
..\.venv\Scripts\python.exe ..\scripts\verify_lab.py          # evidence laboratory
..\.venv\Scripts\python.exe ..\scripts\verify_workstation.py  # analyst workstation API surface
..\.venv\Scripts\python.exe ..\scripts\verify_jobs.py         # §20 job queue + worker dispatch + §21 uploads/scanning
..\.venv\Scripts\python.exe ..\scripts\verify_clustering.py   # §12 clustering integrity
..\.venv\Scripts\python.exe ..\scripts\verify_reconciliation.py # §13–§14 reconciliation & contradiction management
..\.venv\Scripts\python.exe ..\scripts\verify_security.py     # §22–§25 auth hardening, authorisation, governance, no-face-ID
..\.venv\Scripts\python.exe ..\scripts\verify_observability.py # §26 metrics/snapshot + §27 backup → restore → verify
..\.venv\Scripts\python.exe ..\scripts\verify_e2e.py          # §29 full citizen→analyst lifecycle, end to end
..\.venv\Scripts\python.exe ..\scripts\benchmark.py           # §28 synthetic benchmark (multimodal · Grinder · AI · infrastructure)

# backup & disaster recovery (§27):
..\.venv\Scripts\python.exe ..\scripts\backup.py --retain 7   # create an (encrypted) backup
..\.venv\Scripts\python.exe ..\scripts\restore.py --verify    # prove it restores, table by table

# self-contained (no database or Docker required):
..\.venv\Scripts\python.exe ..\scripts\verify_grinder.py      # shared-evidence semantics, Admiralty grading
..\.venv\Scripts\python.exe ..\scripts\verify_llm_providers.py # provider retry/backoff, cost, health
..\.venv\Scripts\python.exe ..\scripts\_phase1_smoke.py        # documents / OCR / embeddings offline
..\.venv\Scripts\python.exe ..\scripts\_phase1_video_smoke.py  # real video decode + local ASR

..\.venv\Scripts\python.exe -c "from app.main import app; print(len(app.openapi()['paths']), 'routes')"
```

**AI provider health.** With the API running and signed in as an analyst, `GET /api/v1/analyst/ai/health`
probes every configured provider and reports reachability and whether the configured model is
available — so a missing model is surfaced up front rather than as a failed call later.

Frontends:

```bash
npm run build   # in each of apps/citizen-portal and apps/analyst-workstation
```

---

## 10. Legal and ethical posture

- **Open sources only.** OSINT collection reads publicly available information and records citations.
- **No private or classified data.** Where an identification would require a government database,
  KAUTILYA uses a **mock gallery** of publicly published images and clearly-labelled synthetic
  stand-ins. Nothing here ingests, stores or cross-references private personal data.
- **Data minimisation.** The portal stores only the last four digits of any ID number, and only as a
  hash input for a short-lived verification check.
- **Human in the loop.** The system produces proposals with rationale; only a named officer can
  promote one to a decision, and that decision is written to a hash-chained, append-only log.
- **Evidence immutability.** Original files are content-addressed; the audit table physically refuses
  `UPDATE`, `DELETE` and `TRUNCATE`.

## 11. Status

Prototype (v0.1.0). The intake portal, the Grinder and the analyst workstation are end-to-end wired.
Runtime LLM quality depends on a configured Groq key; without one the platform runs on its
deterministic offline engine.

Phase 8 (evaluation and testing) is complete: the synthetic benchmark framework (§28) and the
end-to-end lifecycle test (§29, `scripts/verify_e2e.py` — register → verify → multi-media report →
correlate → compile dossier → analyst review → decision → audit → export, plus failures, retries,
unauthorized access and corrupted uploads) both pass on the live stack.

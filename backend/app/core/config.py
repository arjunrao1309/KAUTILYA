from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Single source of truth for secrets: infra/.env (never committed).
ENV_FILE = Path(__file__).resolve().parents[3] / "infra" / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    postgres_user: str
    postgres_password: str
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    redis_password: str
    redis_host: str = "localhost"
    redis_port: int = 6379

    chroma_host: str = "localhost"
    # ChromaDB is mapped to 8001 on the host: 8000 is the API itself.
    chroma_port: int = 8001

    # S3-compatible object storage (SeaweedFS in development) for original evidence files.
    s3_host: str = "127.0.0.1"
    s3_port: int = 8333
    s3_access_key: str
    s3_secret_key: str
    s3_bucket: str = "kautilya-evidence"
    s3_region: str = "us-east-1"

    # Citizen portal API
    api_allowed_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ]
    cookie_secure: bool = False  # set to True when served over HTTPS
    session_cookie_name: str = "kautilya_session"
    session_absolute_hours: int = 8
    session_idle_minutes: int = 60
    login_max_failures: int = 5
    login_lock_minutes: int = 15

    # ---- authentication hardening (Phase 6 §22) ---------------------------
    # Multi-factor sign-in (TOTP) for officer accounts. Enrolment is per-account
    # and self-service; ``mfa_issuer`` is the label shown by authenticator apps.
    mfa_issuer: str = "KAUTILYA"
    # Single-use password-reset / account-recovery tokens.
    password_reset_ttl_minutes: int = 30

    # ---- data governance (Phase 6 §24) ------------------------------------
    # A submission past ``retention_until`` may be purged, but never while a legal
    # hold is in force. The default retention window is applied when a submission
    # is created; administrators can extend or release it explicitly.
    default_retention_days: int = 365
    # When no mail relay is configured, a reset link is returned in the API
    # response so a deployment without email can still complete the flow. Never
    # enable this in production with public access to the portal.
    password_reset_return_token: bool = False

    # Analyst workstation (officer portal). The seed account is created on
    # startup when a password is supplied; otherwise it is skipped.
    analyst_cookie_name: str = "kautilya_analyst"
    analyst_session_hours: int = 12
    analyst_seed_username: str = "analyst"
    analyst_seed_password: str | None = None
    analyst_seed_display_name: str = "Duty Analyst"
    analyst_seed_role: str = "analyst"

    # Administrator account. Manages system configuration, accounts and audit
    # access. Per the report, an administrator does NOT automatically gain
    # unrestricted access to evidence simply by administering the application.
    admin_seed_username: str = "administrator"
    admin_seed_password: str | None = None
    admin_seed_display_name: str = "System Administrator"
    admin_role: str = "administrator"

    # Evidence intake limits.
    evidence_max_bytes: int = 200 * 1024 * 1024  # 200 MiB per file
    evidence_max_files: int = 10

    # ---- background jobs (Phase 5 §20) ------------------------------------
    # Resource-intensive work (multimodal extraction, embedding, indexing,
    # clustering) runs on Redis-backed workers, out of the request path.
    # ``auto`` uses Redis when it answers and falls back to inline execution so
    # the system still runs on a laptop with no queue; ``redis`` refuses to fall
    # back (a job that cannot be queued is an error); ``inline`` never queues.
    jobs_backend: str = "auto"  # auto | redis | inline
    jobs_max_attempts: int = 3
    jobs_retry_backoff_seconds: float = 5.0
    jobs_poll_timeout_seconds: int = 5
    jobs_worker_heartbeat_seconds: float = 15.0
    jobs_worker_stale_seconds: float = 60.0

    # ---- observability (Phase 7 §26) --------------------------------------
    # A worker has no web server, so its Prometheus metrics are exposed on a
    # small dedicated port. ``0`` disables the worker metrics server (metrics
    # are still recorded in-process and by the API's inline runs).
    worker_metrics_port: int = 0

    # ---- upload reliability (Phase 5 §21) ---------------------------------
    upload_chunk_bytes: int = 8 * 1024 * 1024  # 8 MiB chunk for resumable uploads
    upload_session_ttl_seconds: int = 24 * 3600
    upload_temp_dir: str | None = None  # defaults to the system temp directory

    # ---- malware scanning (Phase 5 §21) -----------------------------------
    # A clamd (ClamAV daemon) INSTREAM scan of every assembled upload. When the
    # daemon is not configured the scan is skipped and the result says so.
    # ``malware_policy`` decides what happens to an infected/unscannable upload:
    #   reject     -> refuse it (HTTP 422) and delete the staged bytes
    #   quarantine -> keep the bytes, mark the evidence quarantined, do not process
    clamav_enabled: bool = False
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 30.0
    malware_policy: str = "reject"  # reject | quarantine

    # ---- AI providers (Phase 2) -------------------------------------------
    # Every AI output is traceable to a provider, a model and a prompt version.
    # ``llm_provider="auto"`` resolves at call time to the first *configured*
    # provider in the order groq -> gemini -> ollama, and otherwise "offline".
    # "offline" never calls a network model: callers fall back to the
    # deterministic rule engine, and the response says so explicitly.
    llm_provider: str = "auto"  # auto | offline | ollama | groq | gemini
    llm_prompt_version: str = "kautilya-prompt-v2"
    llm_timeout_seconds: float = 45.0
    # Transient-failure handling: retry a provider call on network errors, 429
    # (rate limit) and 5xx responses, backing off exponentially and honouring a
    # ``Retry-After`` header when the provider sends one.
    llm_max_retries: int = 3
    llm_retry_backoff_seconds: float = 0.75

    # Groq (OpenAI-compatible REST API). Also serves Whisper transcription.
    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_text_model: str = "llama-3.3-70b-versatile"
    groq_vision_model: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    groq_audio_model: str = "whisper-large-v3"

    # Google Gemini (Generative Language API).
    gemini_api_key: str | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_text_model: str = "gemini-1.5-flash"
    gemini_vision_model: str = "gemini-1.5-flash"

    # Local LLM via Ollama (OpenAI-compatible endpoint). Fully offline inference.
    ollama_base_url: str = "http://localhost:11434"
    ollama_text_model: str = "llama3.1:8b"
    ollama_vision_model: str = "llava"

    # ---- Semantic retrieval (Phase 2) -------------------------------------
    # Real neural embeddings when sentence-transformers is installed; otherwise
    # the deterministic kautilya-hash-v1 feature-hashing vector is used and the
    # downgrade is surfaced in the API. ``embedding_backend`` forces one path.
    embedding_backend: str = "auto"  # auto | neural | hash
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    chroma_collection: str = "kautilya_evidence"
    rag_vector_weight: float = 0.65
    rag_keyword_weight: float = 0.35

    # Correlation engine ("meat grinder") tuning.
    embedding_dim: int = 384
    link_candidate_threshold: float = 0.55
    link_machine_threshold: float = 0.72
    correlation_time_window_hours: int = 96
    flood_window_minutes: int = 30
    flood_burst_count: int = 8

    # OSINT collection (public, open sources only).
    osint_enabled: bool = True
    osint_timeout_seconds: float = 12.0
    osint_max_results: int = 10

    @property
    def s3_endpoint_url(self) -> str:
        return f"http://{self.s3_host}:{self.s3_port}"


settings = Settings()

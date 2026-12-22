-- aporiax-triage SQLite Schema (8 Tables - SPEC.md Section 3.2)

PRAGMA foreign_keys = ON;

-- 1. services
CREATE TABLE IF NOT EXISTS services (
    service_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tier TEXT NOT NULL,
    owner_team TEXT NOT NULL,
    slo_error_rate REAL NOT NULL,
    slo_p95_ms REAL NOT NULL
);

-- 2. incidents
CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(service_id),
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    mttr_baseline_min INTEGER NOT NULL
);

-- 3. metrics_timeseries
CREATE TABLE IF NOT EXISTS metrics_timeseries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id TEXT NOT NULL REFERENCES services(service_id),
    timestamp TEXT NOT NULL,
    rps REAL NOT NULL,
    error_rate_pct REAL NOT NULL,
    p95_latency_ms REAL NOT NULL,
    db_pool_usage_pct REAL NOT NULL,
    memory_usage_pct REAL NOT NULL,
    queue_depth INTEGER NOT NULL
);

-- 4. deployments
CREATE TABLE IF NOT EXISTS deployments (
    deploy_id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(service_id),
    version TEXT NOT NULL,
    previous_version TEXT NOT NULL,
    deployed_at TEXT NOT NULL,
    author TEXT NOT NULL,
    change_summary TEXT NOT NULL,
    config_diff TEXT NOT NULL
);

-- 5. error_logs
CREATE TABLE IF NOT EXISTS error_logs (
    log_id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(service_id),
    timestamp TEXT NOT NULL,
    level TEXT NOT NULL,
    error_code TEXT NOT NULL,
    message TEXT NOT NULL,
    trace_sample TEXT NOT NULL
);

-- 6. runbook_chunks (Dual Embeddings: Ollama nomic-embed-text + Gemini gemini-embedding-001)
CREATE TABLE IF NOT EXISTS runbook_chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    title TEXT NOT NULL,
    section TEXT NOT NULL,
    content TEXT NOT NULL,
    embedding_ollama_json TEXT,
    embedding_gemini_json TEXT
);

-- 7. action_tickets (Human-in-the-loop approval state machine)
CREATE TABLE IF NOT EXISTS action_tickets (
    ticket_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(incident_id),
    action_type TEXT NOT NULL,
    proposed_payload_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    cited_ids_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING_APPROVAL', 'APPROVED', 'REJECTED')),
    reviewer_note TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);

-- 8. gateway_request_logs (Model Gateway observability)
CREATE TABLE IF NOT EXISTS gateway_request_logs (
    request_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    queue_wait_ms REAL NOT NULL,
    ttft_ms REAL NOT NULL,
    total_latency_ms REAL NOT NULL,
    tokens_per_sec REAL NOT NULL,
    tool_calls_count INTEGER NOT NULL,
    fallback_triggered INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_metrics_service_ts
    ON metrics_timeseries(service_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_deployments_service_ts
    ON deployments(service_id, deployed_at);
CREATE INDEX IF NOT EXISTS idx_error_logs_service_ts
    ON error_logs(service_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_action_tickets_incident
    ON action_tickets(incident_id, status);
CREATE INDEX IF NOT EXISTS idx_gateway_logs_created
    ON gateway_request_logs(created_at);

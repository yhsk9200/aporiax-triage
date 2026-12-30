export type AppMode = "drill" | "live";

export type PanelTab = "live" | "scenarios";

export interface ClusterComponentStatus {
  component: string;
  endpoint: string;
  available: boolean;
  status: string;
  reason?: string;
  checked_at: string;
}

export interface ClusterStatusResponse {
  overall_status: string;
  badge: string;
  available_components: number;
  total_components: number;
  checked_at: string;
  components: Record<string, ClusterComponentStatus>;
  app_mode?: AppMode;
}

export interface AnomalyFinding {
  rule: string;
  metric: string;
  observed_value: number;
  threshold: number;
  unit: string;
  message: string;
}

export interface ServiceDetectionResult {
  service_id: string;
  is_anomaly: boolean;
  max_error_rate_pct: number;
  max_p95_latency_ms: number;
  max_queue_utilization_pct: number;
  oom_restarts: number;
  findings: AnomalyFinding[];
}

export interface IncidentSummary {
  incident_id: string;
  service_id: string;
  service_name: string;
  tier: string;
  owner_team: string;
  severity: "critical" | "high" | "warning" | "info" | string;
  title: string;
  status: "open" | "monitoring" | "resolved" | string;
  detected_at: string;
  mttr_baseline_min: number;
  mttr_target_min: number;
  slo_error_rate: number;
  slo_p95_ms: number;
  related_services?: string[];
  pending_tickets_count?: number;
  detection: ServiceDetectionResult;
}

export interface MttrSummary {
  avg_baseline_min: number;
  target_min: number;
  estimated_reduction_pct: number;
}

export interface LiveAlertLog {
  log_id: string;
  service_id: string;
  timestamp: string;
  level: string;
  error_code: string;
  message: string;
  trace_sample: string;
  alertname?: string;
  severity?: string;
  namespace?: string | null;
  pod?: string | null;
  container?: string | null;
  summary?: string;
  description?: string;
}

export type LiveAlertItem = LiveAlertLog;

export interface LiveAlertsResponse {
  mode: "live";
  status: string;
  source: string;
  service_id?: string | null;
  count: number;
  watchdog_ok?: boolean;
  suppressed_meta_count?: number;
  logs: LiveAlertLog[];
  reason?: string;
}

export interface LiveAlertContext {
  alertname: string;
  service_id?: string | null;
  severity?: string | null;
  namespace?: string | null;
  pod?: string | null;
  container?: string | null;
  summary?: string | null;
  description?: string | null;
  timestamp?: string | null;
}

export interface IncidentListResponse {
  mode: AppMode;
  count: number;
  mttr_summary: MttrSummary;
  incidents: IncidentSummary[];
  cluster_status?: ClusterStatusResponse;
  live_alerts?: LiveAlertsResponse;
}

export interface MetricPoint {
  timestamp: string;
  rps: number;
  error_rate_pct: number;
  p95_latency_ms: number;
  db_pool_usage_pct: number;
  memory_usage_pct: number;
  queue_depth: number;
}

export interface DeploymentRecord {
  deploy_id: string;
  service_id: string;
  version: string;
  previous_version: string;
  deployed_at: string;
  author: string;
  change_summary: string;
  config_diff: string;
}

export interface ErrorLogRecord {
  log_id: string;
  service_id: string;
  timestamp: string;
  level: string;
  error_code: string;
  message: string;
  trace_sample: string;
}

export interface RelatedServiceBundle {
  service_id: string;
  detection: ServiceDetectionResult;
  metrics: MetricPoint[];
  deployments: DeploymentRecord[];
  error_logs: ErrorLogRecord[];
}

export type TicketStatus = "PENDING_APPROVAL" | "APPROVED" | "REJECTED";

export interface ActionTicket {
  ticket_id: string;
  incident_id: string;
  action_type: string;
  proposed_payload: Record<string, unknown>;
  rationale: string;
  cited_ids: string[];
  status: TicketStatus;
  reviewer_note: string | null;
  created_at: string;
  decided_at: string | null;
}

export interface IncidentDetailResponse {
  mode: AppMode;
  incident: IncidentSummary;
  detection: ServiceDetectionResult;
  metrics: MetricPoint[];
  deployments: DeploymentRecord[];
  error_logs: ErrorLogRecord[];
  related_services: RelatedServiceBundle[];
  tickets: ActionTicket[];
  cluster_status?: ClusterStatusResponse;
  live_alerts?: LiveAlertsResponse;
}

export interface ToolTrace {
  step: number;
  tool_name: string;
  args: Record<string, unknown>;
  result_summary: string;
  latency_ms: number;
  cited_ids: string[];
  status:
    | "ok"
    | "blocked_duplicate"
    | "blocked_unregistered"
    | "validation_error"
    | "error";
}

export interface TriageRequest {
  incident_id?: string | null;
  live_alert?: LiveAlertContext | null;
  message: string;
  mode: AppMode;
  max_steps?: number;
}

export interface TriageResponse {
  incident_id: string | null;
  mode: AppMode;
  answer: string;
  tool_traces: ToolTrace[];
  citations: string[];
  action_ticket: ActionTicket | null;
  provider: string;
  model: string;
  steps_used: number;
  stopped_reason: string;
  fallback_triggered: boolean;
  total_latency_ms: number;
}

export interface TicketsListResponse {
  tickets: ActionTicket[];
  count: number;
}

export interface GatewayStatus {
  active_provider: string;
  primary_provider: string;
  primary_model: string;
  fallback_provider: string | null;
  fallback_model: string | null;
  fallback_configured: boolean;
  circuit_state: "CLOSED" | "OPEN" | "HALF_OPEN";
  last_healthcheck_ok: boolean | null;
  last_healthcheck_at: string | null;
  consecutive_failures: number;
  last_error: string | null;
  max_concurrent: number;
  active_slots: number;
  available_slots: number;
  peak_active_slots: number;
  max_queue_size: number;
  queue_depth: number;
  peak_queue_depth: number;
  queue_timeout_ms: number;
  tcp_healthcheck_timeout_sec: number;
  queue_full_policy: "reject" | "fallback";
  total_requests: number;
  total_success: number;
  total_fallbacks: number;
  total_rejected_429: number;
  total_errors: number;
  fallback_reasons: Record<string, number>;
  avg_queue_wait_ms: number;
  avg_ttft_ms: number;
  avg_total_latency_ms: number;
  avg_tokens_per_sec: number;
}

export interface GatewayLogItem {
  request_id: string;
  provider: string;
  model: string;
  queue_wait_ms: number;
  ttft_ms: number;
  total_latency_ms: number;
  tokens_per_sec: number;
  tool_calls_count: number;
  fallback_triggered: boolean;
  status: string;
  created_at: string;
}

export interface GatewayLogsResponse {
  logs: GatewayLogItem[];
  count: number;
}

export interface LoadTestRequest {
  concurrency?: number;
  mode?: "simulate" | "live";
  max_concurrent?: number;
  max_queue_size?: number;
  queue_timeout_ms?: number;
  queue_full_policy?: "reject" | "fallback";
  simulate_unreachable?: boolean;
  simulated_primary_latency_ms?: number;
  simulated_fallback_latency_ms?: number;
}

export interface LoadTestItemResult {
  index: number;
  request_id: string;
  provider: string;
  model: string;
  status: string;
  http_status: number;
  queue_wait_ms: number;
  ttft_ms: number;
  total_latency_ms: number;
  tokens_per_sec: number;
  fallback_triggered: boolean;
  fallback_reason: string | null;
  error: string | null;
}

export interface LoadTestSummary {
  total: number;
  succeeded_primary: number;
  fallback_triggered: number;
  rejected_429: number;
  errors: number;
  peak_active_slots: number;
  peak_queue_depth: number;
  avg_queue_wait_ms: number;
  avg_ttft_ms: number;
  avg_tokens_per_sec: number;
  fallback_reasons: Record<string, number>;
}

export interface LoadTestResponse {
  mode: "simulate" | "live";
  concurrency: number;
  config: {
    max_concurrent: number;
    max_queue_size: number;
    queue_timeout_ms: number;
    queue_full_policy: "reject" | "fallback";
    simulate_unreachable: boolean;
  };
  elapsed_ms: number;
  summary: LoadTestSummary;
  results: LoadTestItemResult[];
  gateway_status: GatewayStatus;
}

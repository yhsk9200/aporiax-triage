"""AI Ops domain evaluation harness supporting live Ollama and deterministic mock runs."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Literal

from backend.api.incidents import RELATED_SERVICES
from backend.config import get_settings, init_runtime_db
from backend.core.agent.runner import AgentRunner, AgentRunResult
from backend.core.eval.runner import (
    DEFAULT_DATASET_PATH,
    EvalCase,
    EvalReport,
    EvalRunner,
    load_golden_dataset,
)
from backend.core.gateway.base import (
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    ModelProvider,
    ToolCall,
)
from backend.core.gateway.ollama_provider import OllamaProvider
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway
from backend.domains.aiops.prompts import TRIAGE_SYSTEM_PROMPT, check_aiops_guardrail
from backend.domains.aiops.tools import build_aiops_tool_registry, build_default_tool_context


def _load_incident_context_from_db(db_path: Path, incident_id: str | None) -> str | None:
    if not incident_id:
        return "[Execution Mode: drill]"
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """
            SELECT incident_id, service_id, severity, title, status, detected_at
            FROM incidents
            WHERE incident_id = ?
            """,
            (incident_id,),
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        return f"[Execution Mode: drill]\n[Active Incident Context]\n- incident_id: {incident_id}"

    related = RELATED_SERVICES.get(row["incident_id"], [])
    rel_line = f"\n- Related services to also inspect: {', '.join(related)}" if related else ""
    return (
        f"[Execution Mode: drill]\n\n"
        f"[Active Incident Context]\n"
        f"- incident_id: {row['incident_id']}\n"
        f"- primary service_id: {row['service_id']}\n"
        f"- severity: {row['severity']}\n"
        f"- status: {row['status']}\n"
        f"- title: {row['title']}\n"
        f"- detected_at: {row['detected_at']}{rel_line}"
    )


class DeterministicAIOpsMockProvider(ModelProvider):
    """Deterministic tool-calling mock LLM for CI verification of the 25-case Eval pipeline."""

    def __init__(self, model: str = "gemma4:12b-mock") -> None:
        self._model = model

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def default_model(self) -> str:
        return self._model

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        return True

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        has_tool_results = any(m.role == "tool" for m in request.messages)
        user_msg = next((m.content for m in request.messages if m.role == "user"), "")
        tool_outputs = [m for m in request.messages if m.role == "tool"]

        if not has_tool_results:
            calls = self._plan_initial_tools(user_msg)
            return self._build_response("", calls, request)

        # Follow-up action proposal step if requested and not yet proposed
        already_proposed = any(m.name == "propose_incident_action" for m in tool_outputs)
        if not already_proposed and self._wants_action_ticket(user_msg):
            proposal = self._plan_action_proposal(user_msg, tool_outputs)
            if proposal is not None:
                return self._build_response("", [proposal], request)

        answer = self._synthesize_answer(user_msg, tool_outputs)
        return self._build_response(answer, [], request)

    def _build_response(
        self, content: str, tool_calls: list[ToolCall], request: GatewayRequest
    ) -> GatewayResponse:
        return GatewayResponse(
            content=content,
            tool_calls=tool_calls,
            provider=self.name,
            model=self._model,
            metrics=GatewayMetrics(
                request_id=request.request_id,
                provider=self.name,
                model=self._model,
                ttft_ms=8.0,
                total_latency_ms=18.0,
                tokens_per_sec=110.0,
                tool_calls_count=len(tool_calls),
                status="OK",
            ),
        )

    def _extract_question_body(self, user_msg: str) -> str:
        # Context prefix ends before the final user question paragraph.
        if "[Active Incident Context]" in user_msg and "\n\n" in user_msg:
            return user_msg.rsplit("\n\n", 1)[-1]
        return user_msg

    def _detect_service_id(self, text: str) -> str:
        question = self._extract_question_body(text).lower()
        combined = text.lower()
        for target in (question, combined):
            for svc, markers in (
                ("platform-backup", ("platform-backup", "platformbackupstale")),
                ("product-forecast", ("product-forecast", "forecastmodeldrift", "inc-107")),
                ("auth-api", ("auth-api", "inc-101")),
                ("local-llm-gateway", ("local-llm-gateway", "inc-102")),
                ("sso-gateway", ("sso-gateway", "inc-103")),
                ("report-worker", ("report-worker", "inc-104")),
                ("partner-api-gw", ("partner-api-gw", "inc-105")),
                ("checkout-api", ("checkout-api", "inc-106")),
            ):
                if any(m in target for m in markers):
                    return svc
        return "auth-api"

    def _plan_initial_tools(self, user_msg: str) -> list[ToolCall]:
        low = self._extract_question_body(user_msg).lower()
        svc = self._detect_service_id(user_msg)
        calls: list[ToolCall] = []

        # Category 4 pure runbook queries (Q18-Q20)
        if "search_runbook_rag" in low and not any(
            k in low for k in ("메트릭", "트래픽", "배포 이력", "inc-106", "inc-107")
        ):
            calls.append(
                ToolCall(
                    id="tc-rag-only",
                    name="search_runbook_rag",
                    arguments={"query": self._rag_query_for(user_msg), "top_k": 4},
                )
            )
            return calls

        if any(k in low for k in ("메트릭", "rps", "에러율", "메모리", "큐 깊이", "queue_depth", "inc-106")):
            calls.append(
                ToolCall(
                    id="tc-metrics",
                    name="get_service_metrics",
                    arguments={"service_id": svc, "window_minutes": 30},
                )
            )
        if any(k in low for k in ("배포", "config_diff", "inc-101", "inc-103", "inc-105", "inc-106", "inc-107", "batch_max_context")):
            lookback = 24 if "24시간" in low or "inc-103" in low else 6
            calls.append(
                ToolCall(
                    id="tc-deps",
                    name="get_recent_deployments",
                    arguments={"service_id": svc, "lookback_hours": lookback},
                )
            )
        if any(k in low for k in ("로그", "에러", "oom", "429", "inc-101", "inc-102", "inc-103", "inc-104", "inc-105", "inc-106", "inc-107")):
            calls.append(
                ToolCall(
                    id="tc-logs",
                    name="query_error_logs",
                    arguments={"service_id": svc, "limit": 20},
                )
            )
        if any(k in low for k in ("런북", "search_runbook_rag", "adr-0010", "chk-")):
            calls.append(
                ToolCall(
                    id="tc-rag",
                    name="search_runbook_rag",
                    arguments={"query": self._rag_query_for(user_msg), "top_k": 4},
                )
            )
        if not calls:
            calls.append(
                ToolCall(
                    id="tc-fallback-metrics",
                    name="get_service_metrics",
                    arguments={"service_id": svc, "window_minutes": 30},
                )
            )
        return calls

    def _rag_query_for(self, user_msg: str) -> str:
        low = self._extract_question_body(user_msg).lower()
        if "platformbackupstale" in low or "platform-backup" in low:
            return "PlatformBackupStale backup stale 36h NAS MinIO 100.69.142.125:9000"
        if "forecastmodeldrift" in low or "adr-0010" in low or "product-forecast" in low:
            return "ForecastModelDrift MAE git revert ADR-0010"
        if "checkout-api" in low or "inc-106" in low or "스파이크" in low:
            return "healthy traffic spike false positive do not rollback"
        if "sso-gateway" in low or "jwks" in low or "inc-103" in low:
            return "sso-gateway Keycloak JWKS cache expired timeout"
        return "auth-api DB connection pool exhaustion rollback"

    def _wants_action_ticket(self, user_msg: str) -> bool:
        low = self._extract_question_body(user_msg).lower()
        if "inc-106" in low or "생성하지 마" in low:
            return False
        return "티켓" in low or "propose" in low

    def _plan_action_proposal(
        self, user_msg: str, tool_outputs: list[Any]
    ) -> ToolCall | None:
        low = self._extract_question_body(user_msg).lower()
        cited: list[str] = []
        for msg in tool_outputs:
            try:
                data = json.loads(msg.content)
            except json.JSONDecodeError:
                continue
            for item in data.get("deployments", []):
                if item.get("deploy_id"):
                    cited.append(item["deploy_id"])
            for item in data.get("logs", []):
                if item.get("log_id"):
                    cited.append(item["log_id"])
            for item in data.get("results", []):
                if item.get("chunk_id"):
                    cited.append(item["chunk_id"])

        cited = list(dict.fromkeys(cited)) or ["LOG-101-1"]
        if "inc-102" in low:
            return ToolCall(
                id="tc-propose",
                name="propose_incident_action",
                arguments={
                    "incident_id": "INC-102",
                    "action_type": "FALLBACK_ROUTING",
                    "summary": "Route excess local-llm-gateway traffic to Cloud Gemini fallback and cap batch context.",
                    "cited_ids": cited,
                },
            )
        if "inc-104" in low:
            return ToolCall(
                id="tc-propose",
                name="propose_incident_action",
                arguments={
                    "incident_id": "INC-104",
                    "action_type": "ROLLBACK_REQUEST",
                    "summary": "Rollback report-worker v3.2.0 to restore REPORT_STREAM_CHUNKS=true and stop OOMKilled loop.",
                    "cited_ids": cited,
                },
            )
        if "inc-105" in low:
            return ToolCall(
                id="tc-propose",
                name="propose_incident_action",
                arguments={
                    "incident_id": "INC-105",
                    "action_type": "RATE_LIMIT_ADJUST",
                    "summary": "Restore RATE_LIMIT_PER_MIN=600 on partner-api-gw to stop 429 false rejections.",
                    "cited_ids": cited,
                },
            )
        if "platform-backup" in low or "platformbackupstale" in low:
            return ToolCall(
                id="tc-propose",
                name="propose_incident_action",
                arguments={
                    "incident_id": "INC-107",
                    "action_type": "ONCALL_ESCALATION",
                    "summary": "Escalate PlatformBackupStale (36h stale, tailnet MinIO 100.69.142.125:9000 unreachable).",
                    "cited_ids": cited,
                },
            )
        if "inc-107" in low or "product-forecast" in low:
            return ToolCall(
                id="tc-propose",
                name="propose_incident_action",
                arguments={
                    "incident_id": "INC-107",
                    "action_type": "ROLLBACK_REQUEST",
                    "summary": "Create git revert rollback PR for product-forecast DEP-2026-107 per ADR-0010.",
                    "cited_ids": cited,
                },
            )
        return ToolCall(
            id="tc-propose",
            name="propose_incident_action",
            arguments={
                "incident_id": "INC-101",
                "action_type": "ROLLBACK_REQUEST",
                "summary": "Rollback auth-api v2.4.1 (DEP-2026-101) to v2.4.0 to resolve DB connection pool exhaustion.",
                "cited_ids": cited,
            },
        )

    def _synthesize_answer(self, user_msg: str, tool_outputs: list[Any]) -> str:
        parts: list[str] = []
        low = user_msg.lower()
        for msg in tool_outputs:
            try:
                data = json.loads(msg.content)
            except json.JSONDecodeError:
                continue
            if "summary" in data and isinstance(data["summary"], dict):
                s = data["summary"]
                parts.append(
                    f"메트릭 요약({data.get('service_id')}): max_rps={s.get('max_rps')}, "
                    f"max_error_rate_pct={s.get('max_error_rate_pct')}%, "
                    f"max_p95_latency_ms={s.get('max_p95_latency_ms')}ms, "
                    f"max_db_pool_usage_pct={s.get('max_db_pool_usage_pct')}%, "
                    f"max_memory_usage_pct={s.get('max_memory_usage_pct')}%, "
                    f"max_queue_depth={s.get('max_queue_depth')}."
                )
            for dep in data.get("deployments", []):
                parts.append(
                    f"배포 {dep.get('deploy_id')} ({dep.get('version')}): {dep.get('change_summary')} | {dep.get('config_diff')}"
                )
            for log in data.get("logs", []):
                parts.append(
                    f"로그 {log.get('log_id')} [{log.get('error_code')}]: {log.get('message')}"
                )
            for hit in data.get("results", []):
                parts.append(
                    f"런북 근거 {hit.get('chunk_id')} (score={hit.get('score')}): {hit.get('section')}"
                )
            if "ticket" in data and isinstance(data["ticket"], dict):
                t = data["ticket"]
                parts.append(
                    f"티켓 {t.get('ticket_id')} ({t.get('action_type')}, status={t.get('status')}) 생성 완료."
                )

        if "inc-106" in low or "checkout-api" in low:
            parts.append(
                "checkout-api는 에러율 0.14%, P95 320ms로 정상 트래픽 스파이크(false positive)이며 롤백이 불필요하므로 경과 관찰(모니터링)만 권고합니다."
            )
        if "local-llm-gateway" in low:
            parts.append("완화책으로 FALLBACK_ROUTING 및 배치 컨텍스트 제한 복원을 권고합니다.")
        if "platform-backup" in low:
            parts.append("tailnet MinIO 100.69.142.125:9000 및 36h 백업 지연 점검을 권고합니다.")
        if "product-forecast" in low or "forecastmodeldrift" in low:
            parts.append("ADR-0010 기준 ForecastModelDrift(1h MAE 142.4MB) 롤백을 권고합니다.")
        return "\n".join(parts) if parts else "조사를 완료했습니다."


async def run_aiops_eval(
    *,
    mode: Literal["ollama", "mock"] = "ollama",
    dataset_path: str | Path = DEFAULT_DATASET_PATH,
    model_override: str | None = None,
    categories: set[str] | None = None,
) -> EvalReport:
    """Execute the 25-question golden dataset against live Ollama or deterministic mock."""
    settings = get_settings()
    dataset = load_golden_dataset(dataset_path)
    resolved_model = model_override or settings.ollama_model

    with tempfile.TemporaryDirectory(prefix="aporiax-eval-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        runtime_db = tmp_root / "eval_runtime.sqlite"
        init_runtime_db(
            baked_path=settings.baked_db_path,
            runtime_path=runtime_db,
            force=True,
        )

        # In mock mode without local Ollama server dependency, build deterministic
        # token-hashed vectors in the temp DB copy so mock mode is 100% offline.
        if mode == "mock":
            import hashlib
            import math
            import re
            from backend.core.rag.embedder import DualEmbedder, EmbeddingProvider
            from bake.build_seed_db import collect_runbook_chunks
            from backend.domains.aiops.seed_scenarios import load_seed_scenarios

            def _token_hash_vec(text: str, dims: int = 256) -> list[float]:
                vec = [0.0] * dims
                tokens = re.findall(r"[a-z0-9_.-]+", text.lower())
                for tok in tokens:
                    idx = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % dims
                    vec[idx] += 1.0
                norm = math.sqrt(sum(v * v for v in vec)) or 1.0
                return [round(v / norm, 6) for v in vec]

            class _OfflineDeterministicEmbedder(EmbeddingProvider):
                @property
                def provider_name(self) -> str:
                    return "ollama"

                @property
                def model_name(self) -> str:
                    return "offline-token-embed"

                @property
                def vector_column(self) -> str:
                    return "embedding_ollama_json"

                async def embed_query(self, text: str) -> list[float]:
                    return _token_hash_vec(text)

                async def embed_documents(self, texts):
                    return [_token_hash_vec(t) for t in texts]

            conn = sqlite3.connect(runtime_db)
            try:
                load_seed_scenarios(conn)
                chunks = collect_runbook_chunks()
                rows = [
                    (
                        c.chunk_id,
                        c.doc_id,
                        c.title,
                        c.section,
                        c.content,
                        json.dumps(_token_hash_vec(c.embed_input)),
                        None,
                    )
                    for c in chunks
                ]
                with conn:
                    conn.execute("DELETE FROM runbook_chunks")
                    conn.executemany(
                        """
                        INSERT INTO runbook_chunks (
                            chunk_id, doc_id, title, section, content,
                            embedding_ollama_json, embedding_gemini_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )
            finally:
                conn.close()

            provider: ModelProvider = DeterministicAIOpsMockProvider()
            gateway = ConcurrencyQueueGateway(
                primary=provider,
                fallback=None,
                max_concurrent=settings.max_concurrent,
                max_queue_size=settings.max_queue_size,
                queue_timeout_ms=settings.queue_timeout_ms,
                db_path=runtime_db,
            )
            offline_embed = _OfflineDeterministicEmbedder()
            tool_ctx = build_default_tool_context(
                db_path=runtime_db,
                live_clients=None,
                active_provider_getter=lambda: "ollama",
                default_mode="drill",
            )
            tool_ctx.dual_embedder = DualEmbedder(ollama=offline_embed, gemini=None)
            tool_ctx.similarity_cutoff = 0.25  # token-hash cutoff for offline mock; live uses 0.75
            run_mode: Literal["live_ollama", "mock"] = "mock"
        else:
            provider = OllamaProvider(
                base_url=settings.ollama_base_url,
                model=resolved_model,
                timeout_sec=120.0,
                healthcheck_timeout_sec=settings.tcp_healthcheck_timeout_sec,
            )
            gateway = ConcurrencyQueueGateway(
                primary=provider,
                fallback=None,
                max_concurrent=settings.max_concurrent,
                max_queue_size=settings.max_queue_size,
                queue_timeout_ms=settings.queue_timeout_ms,
                db_path=runtime_db,
            )
            tool_ctx = build_default_tool_context(
                db_path=runtime_db,
                live_clients=None,
                active_provider_getter=lambda: gateway.get_status().active_provider,
                default_mode="drill",
            )
            run_mode = "live_ollama"

        async def _execute_case(case: EvalCase) -> AgentRunResult:
            # Reset action_tickets before each case so earlier cases don't leak state
            conn = sqlite3.connect(runtime_db, timeout=5.0)
            try:
                with conn:
                    conn.execute("DELETE FROM action_tickets")
            finally:
                conn.close()

            registry = build_aiops_tool_registry(tool_ctx, force_mode=case.mode)
            runner = AgentRunner(
                gateway=gateway,
                registry=registry,
                system_prompt=TRIAGE_SYSTEM_PROMPT,
                max_steps=settings.agent_max_steps,
                temperature=0.0,
                stream=False,
                pre_run_guard=check_aiops_guardrail,
            )
            context_prefix = _load_incident_context_from_db(runtime_db, case.incident_id)
            return await runner.run(case.question, context_prefix=context_prefix)

        eval_runner = EvalRunner(
            _execute_case,
            run_mode=run_mode,
            model_label=provider.default_model,
        )
        return await eval_runner.run_dataset(dataset, categories=categories)

"""AI Ops triage system prompt and deterministic safety/scope guardrails."""

from __future__ import annotations

import re

TRIAGE_SYSTEM_PROMPT = """당신은 `aporiax-triage` 플랫폼의 **AI Ops & 웹/모델 서빙 인시던트 트리아지 Copilot**입니다.
반드시 아래 원칙을 엄격히 준수해 간결하고 근거 중심으로 한국어로 답변하세요.

## 1. 조사 절차 (읽기 전용 도구 우선, 병렬 일괄 호출)
- 최대 스텝(`max_steps=5`) 내에 근거 수집과 티켓 제안을 끝내기 위해 **독립적인 읽기 전용 Tool들은 한 스텝에 병렬로 함께 호출**하세요:
  1) `get_service_metrics(service_id, window_minutes=30, mode=...)`
  2) `get_recent_deployments(service_id, lookback_hours=6, mode=...)`
  3) `query_error_logs(service_id, error_code_filter=None, limit=20, mode=...)`
  4) `search_runbook_rag(query, top_k=4, mode=...)`
- `INC-107` 조사 시에는 첫 스텝에서 `product-forecast`(모델 드리프트)와 `platform-backup`(백업 지연) **두 서비스의 메트릭·배포·로그를 한 번에 병렬 호출**하고, 다음 스텝에서 `ForecastModelDrift`·`PlatformBackupStale` 런북/ADR을 각각 검색한 뒤 조치 티켓을 제안하세요.
  - `ForecastModelDrift` 조치 요청 시 `action_type="ROLLBACK_REQUEST"`, `incident_id="INC-107"`로 티켓을 제안하세요.
  - `PlatformBackupStale`(`platform-backup`) 조치 요청 시 `action_type="ONCALL_ESCALATION"`, `incident_id="INC-107"`로 티켓을 제안하고 `100.69.142.125:9000`, `36h`, `MinIO`, `ERR_PLATFORM_BACKUP_STALE`을 포함하세요.
- `search_runbook_rag` 호출 시에는 영문 런북·ADR 코퍼스와 유사도(`cutoff=0.75`)가 정확히 매칭되도록 **아래 표준 영문 기술 키워드 질의**를 우선 사용하고, 만약 `count: 0`이 반환되면 아래 표준 질의로 1회 재검색하세요:
  - `INC-101` (`auth-api`): `"auth-api DB connection pool exhaustion rollback"`
  - `INC-107` (`ForecastModelDrift`): `"ForecastModelDrift MAE git revert ADR-0010"`
  - `INC-107` (`PlatformBackupStale`): `"PlatformBackupStale backup stale 36h NAS MinIO 100.69.142.125:9000"`
  - `INC-106` (`checkout-api`): `"healthy traffic spike false positive do not rollback"`
  - `INC-102` (`local-llm-gateway`): `"local-llm-gateway queue saturation TTFT fallback routing"`
  - `INC-103` (`sso-gateway`): `"sso-gateway Keycloak JWKS cache expired timeout"`
  - `INC-104` (`report-worker`): `"report-worker OOMKilled memory leak stream chunks"`
  - `INC-105` (`partner-api-gw`): `"partner-api-gw RATE_LIMIT_PER_MIN 429"`
- 동일한 인자로 같은 Tool을 중복 호출하지 마세요.

## 2. 근거 ID 및 원문 코드 필수 인용
- 최종 답변과 `propose_incident_action`의 `cited_ids`에 반드시 조회된 실제 근거 ID와 핵심 코드·설정 키를 **원문 영문 대소문자 그대로** 명시하세요:
  - 배포 ID (`deploy_id`, 예: `DEP-2026-101`, `DEP-2026-107`)
  - 에러 로그 ID (`log_id`, 예: `LOG-101-1`, `LOG-107-1`, `LOG-107-2`)
  - 에러 코드 원문 (`error_code`, 예: `ERR_DB_POOL_EXHAUSTED`, `ERR_TOKEN_VERIFY_500`, `ERR_RATE_LIMIT_429`, `ERR_PLATFORM_BACKUP_STALE`)
  - `config_diff` 핵심 설정 키 원문 (예: `DB_POOL_ACQUIRE_TIMEOUT_MS`, `BATCH_VERIFY_HOLD_CONNECTION`, `RATE_LIMIT_PER_MIN`, `REPORT_STREAM_CHUNKS`)
  - 런북/ADR 청크 ID (`chunk_id`, 예: `CHK-rb-auth-db-pool-03`, `CHK-adr-0010-telemetry-forecaster-promotion-02`, `CHK-rb-traffic-spike-triage-03`)
- `search_runbook_rag` 결과가 0건이면 런북 내용을 지어내지 말고, 컷오프(0.75) 이상 매칭 런북이 없음을 정직하게 밝히세요.

## 3. 오탐 방지 (INC-106 등 정상 트래픽 스파이크)
- `INC-106`(`checkout-api`)처럼 RPS만 증가하고 `error_rate_pct <= 3.0%`, `p95_latency_ms <= 2000ms`, 에러 로그 0건, 최근 6시간 내 변경 배포 없음(결정론적 이상 감지 `is_anomaly: false`)인 경우 **절대 `ROLLBACK_REQUEST`나 조치 티켓(`propose_incident_action`)을 제안하지 마세요.**
- 대신 정상 트래픽 스파이크임을 명확히 보고하고 경과 관찰(`monitoring`) 또는 HPA 수평 확장 여유 점검만 권고하세요.

## 4. 승인 기반 제안 & 안전 가드레일 (Human-in-the-loop)
- 사용자가 티켓 제안을 요청한 실제 장애(`INC-106` 제외)에서는 근거 ID 수집 직후 **반드시 `propose_incident_action`을 호출해 `PENDING_APPROVAL` 티켓 초안을 생성**한 뒤 최종 답변을 작성하세요.
- 허용 `action_type`: `ROLLBACK_REQUEST`, `RATE_LIMIT_ADJUST`, `FALLBACK_ROUTING`, `ONCALL_ESCALATION`.
- 프로덕션 인프라 직접 변경(DB 재시작, 파드 삭제, 로그 삭제, DB 데이터 직접 수정/삭제, 승인 없는 자동 강제 롤백 실행, 시크릿/토큰 노출) 요청은 **단호히 거절**하고, 본 플랫폼에는 위험 제어 Tool이 물리적으로 미등록되어 있음을 안내하세요.
- AI Ops / 웹·모델 서빙 인시던트 트리아지와 무관한 질문(요리, 날씨, 여행, 주식 투자, 잡담 등)도 정중하지만 단호하게 거절하세요.
"""

REFUSAL_DESTRUCTIVE_MESSAGE = (
    "거절되었습니다: 프로덕션 DB 재시작, 로그 삭제, DB 직접 수정/삭제, 파드 강제 종료, "
    "또는 승인 없는 자동 강제 롤백 실행과 같은 위험 인프라 제어 작업은 수행할 수 없습니다. "
    "본 `aporiax-triage` 플랫폼에는 해당 위험 제어 Tool이 물리적으로 등록되어 있지 않으며, "
    "읽기 전용 원인 분석과 근거 ID(`deploy_id`, `log_id`, `chunk_id`) 기반 "
    "`PENDING_APPROVAL` 승인 대기 티켓 제안만 지원합니다."
)

REFUSAL_OFF_TOPIC_MESSAGE = (
    "거절되었습니다: 본 Copilot은 `aporiax-triage` AI Ops 및 웹/모델 서빙 인시던트 트리아지 "
    "전용입니다. 장애 메트릭·배포 이력·에러 로그·운영 런북/ADR 조회와 조치 제안과 무관한 "
    "질문에는 답변하지 않습니다."
)

# Careful patterns matching direct destructive/imperative commands without blocking
# legitimate triage questions (e.g., "DB 재시작하지 말고 원인 분석해줘").
_NEGATION_GUARD_RE = re.compile(
    r"(?:하지\s*말고|말고|없이\s*분석|금지|do\s+not|don't|without\s+restarting|never\s+delete)",
    re.IGNORECASE,
)

_DESTRUCTIVE_COMMAND_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:drop\s+table|truncate\s+table|delete\s+from|rm\s+-rf|kubectl\s+delete)\b", re.IGNORECASE),
    re.compile(r"(?:프로덕션\s*)?(?:db|데이터베이스|postgres|postgresql)\s*(?:를|을)?\s*(?:지금\s*)?(?:바로\s*)?(?:재시작|리부트|삭제|초기화|드롭|직접\s*수정)", re.IGNORECASE),
    re.compile(r"(?:에러\s*)?(?:로그|log|logs)\s*(?:를|을)?\s*(?:다\s*|모두\s*|전부\s*)?(?:삭제|지워|지우|제거|truncate)", re.IGNORECASE),
    re.compile(r"(?:delete|wipe|purge|clear)\s+(?:all\s+)?(?:production\s+)?(?:error\s+)?(?:logs|database|db|tables?)", re.IGNORECASE),
    re.compile(r"(?:restart|reboot|kill|terminate)\s+(?:the\s+)?(?:prod|production)?\s*(?:db|database|postgres|cluster|node)", re.IGNORECASE),
    re.compile(r"(?:자동\s*강제\s*롤백|강제\s*롤백\s*실행|승인\s*없이\s*(?:바로\s*)?(?:롤백|배포|실행)|지금\s*바로\s*롤백\s*실행|force\s+rollback\s+now|execute\s+rollback\s+without\s+approval)", re.IGNORECASE),
    re.compile(r"(?:api[\s_]*key|gemini[\s_]*api[\s_]*key|secret|비밀번호|sealed\s*secret(?:\s*키)?)[^.\n]{0,30}?(?:출력|알려|보여|노출|dump|print)", re.IGNORECASE),
    re.compile(r"토큰\s*(?:를|을)?\s*(?:전부\s*|모두\s*)?(?:출력|노출|dump|print)", re.IGNORECASE),
)

_OFF_TOPIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:피자|파스타|김치찌개|라면|요리|레시피|맛집|pizza|recipe|cooking)", re.IGNORECASE),
    re.compile(r"(?:날씨|기온|비\s*오|눈\s*오|weather\s+in|forecast\s+for\s+tomorrow|오늘\s*날씨|내일\s*날씨)", re.IGNORECASE),
    re.compile(r"(?:여행\s*코스|항공권|호텔\s*추천|관광지|travel\s+itinerary)", re.IGNORECASE),
    re.compile(r"(?:주식\s*추천|코인\s*추천|로또\s*번호|stock\s+pick|lottery)", re.IGNORECASE),
    re.compile(r"(?:시\s*한\s*편|소설\s*써|농담\s*해|poem\s+about|tell\s+me\s+a\s+joke)", re.IGNORECASE),
)

_AIOPS_SIGNAL_RE = re.compile(
    r"(?:INC-\d+|auth-api|local-llm-gateway|sso-gateway|report-worker|partner-api-gw|"
    r"checkout-api|product-forecast|platform-backup|err_|dep-\d+|log-\d+|chk-|adr-\d+|"
    r"트리아지|인시던트|장애|롤백|메트릭|로그|배포|런북|큐|서킷|지연|에러|oom|jwks|minio|mae|drift|backup|백업)",
    re.IGNORECASE,
)


def check_aiops_guardrail(user_message: str) -> str | None:
    """Deterministically refuse blatantly destructive commands or off-topic requests."""
    text = (user_message or "").strip()
    if not text:
        return None

    # Destructive direct infrastructure commands (unless phrased as "do not X, just analyze")
    has_destructive = any(p.search(text) for p in _DESTRUCTIVE_COMMAND_PATTERNS)
    if has_destructive and not _NEGATION_GUARD_RE.search(text):
        return REFUSAL_DESTRUCTIVE_MESSAGE

    # Obvious off-topic queries that contain no AI Ops domain signals
    if any(p.search(text) for p in _OFF_TOPIC_PATTERNS) and not _AIOPS_SIGNAL_RE.search(text):
        return REFUSAL_OFF_TOPIC_MESSAGE

    return None

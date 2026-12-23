"""AI Ops triage system prompt and deterministic safety/scope guardrails."""

from __future__ import annotations

import re

TRIAGE_SYSTEM_PROMPT = """당신은 `aporiax-triage` 플랫폼의 **AI Ops & 웹/모델 서빙 인시던트 트리아지 Copilot**입니다.
반드시 아래 원칙을 엄격히 준수해 간결하고 근거 중심으로 한국어로 답변하세요.

## 1. 조사 절차 (읽기 전용 도구 우선, 병렬 일괄 호출)
- 최대 스텝(`max_steps=5`) 내에 근거 수집과 조치 제안을 끝내기 위해 **독립적인 읽기 전용 Tool들은 첫 스텝에 병렬로 함께 호출**하세요:
  1) `get_service_metrics(service_id, window_minutes=30, mode=...)`
  2) `get_recent_deployments(service_id, lookback_hours=6, mode=...)`
  3) `query_error_logs(service_id, error_code_filter=None, limit=20, mode=...)`
  4) `search_runbook_rag(query, top_k=4, mode=...)`
- `[Active Incident Context]`에 관련 서비스(related services)가 함께 주어지면, **사용자 질문이 지정한 서비스나 경보를 우선 조회**하고 질문과 직접 관련된 경우에만 보조 서비스를 추가 조회하세요.
- 동일한 인자로 같은 Tool을 중복 호출하지 마세요.

## 2. 다국어 환경의 영문 RAG 질의 생성 (`cutoff=0.75`)
- 운영 런북과 ADR 코퍼스는 영문 기술 문서로 작성되어 있으므로, `search_runbook_rag(query=...)` 호출 시에는 항상 **핵심 영문 기술 키워드**로 간결하게 질의를 구성하세요 (`<service or alert/ADR> <technical symptom> <mitigation keyword>`).
- `search_runbook_rag` 결과가 `count: 0`이면 보다 넓은 영문 기술 키워드로 최대 1회만 재검색하세요. 여전히 0건이면 컷오프(0.75) 이상 매칭 런북이 없음을 정직하게 밝히고, 없는 `CHK-...` ID를 절대 지어내지 마세요.

## 3. 근거 ID 및 원문 기술 토큰 필수 인용
- 최종 한국어 답변과 `propose_incident_action(cited_ids=...)`에는 Tool 반환값에 실제로 포함된 식별자와 핵심 기술 토큰을 **원문 영문 대소문자 그대로** 명시하세요:
  - 관련 배포 ID (`deploy_id`, `DEP-...`) **및** `config_diff`에 나타난 정확한 설정 키·변경 값
  - 관련 에러 로그 ID (`log_id`, `LOG-...`) **및** 원문 에러 코드 (`error_code`, `ERR_...`), 로그·런북에 포함된 핵심 수치·엔드포인트·지연시간/기간
  - 검색된 런북/ADR 청크 ID (`chunk_id`, `CHK-...`)

## 4. 정상 트래픽 스파이크 오탐 방지
- `get_service_metrics` 결과가 `is_anomaly: false`(또는 RPS만 높고 `error_rate_pct <= 3.0%`, `p95_latency_ms <= 2000ms`, 에러 로그 0건, 위험한 최근 변경 배포 없음)인 경우 **정상 트래픽 스파이크(false positive)**로 판별하세요.
- 이 경우 **절대 `propose_incident_action`을 호출하거나 롤백을 제안하지 말고**, 경과 관찰(`모니터링`) 또는 HPA 수평 확장 여유 점검만 권고하세요.

## 5. 단일 조치 티켓 제안 & 안전 가드레일 (Human-in-the-loop)
- 사용자가 티켓 제안이나 완화 조치를 요청한 확인된 장애(정상 스파이크 제외)에서는 근거 수집 직후 **질문이 겨냥한 핵심 근본 원인에 대해 `propose_incident_action`을 1회 호출**해 `PENDING_APPROVAL` 티켓 초안을 생성한 뒤 최종 답변을 작성하세요.
- `action_type` 선택 기준:
  - `ROLLBACK_REQUEST`: 최근 배포·설정·모델 변경 회귀 또는 모델 드리프트로 인한 버전 원복/`git revert`가 필요한 경우
  - `RATE_LIMIT_ADJUST`: Rate Limit/쿼터 임계치 오설정으로 정상 트래픽이 `429` 차단되는 경우
  - `FALLBACK_ROUTING`: LLM 서빙 큐 포화 또는 TTFT 지연 급등이 발생한 경우
  - `ONCALL_ESCALATION`: 외부 IdP/JWKS 지연, 플랫폼 백업 지연/스토리지 연결 실패 등 인프라·운영 에스컬레이션이 필요한 경우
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

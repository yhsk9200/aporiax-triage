# `aporiax-triage` 세션별 분할 개발 가이드 (Quota-Safe Playbook)

> **목적**: 주간 토큰 한도를 아끼면서 [SPEC.md](./SPEC.md)에 확정된 **AI Ops & 웹/모델 서빙 인시던트 트리아지 Agent 플랫폼 (`aporiax-triage`)**을 5개의 짧은 독립 세션으로 완주하기 위한 작업 지시서입니다.

---

## 0. 공통 개발 규칙 (모든 세션 필수 준수)

1. **원본 스펙 우선**: 모든 아키텍처·테이블·Tool·게이트웨이·온보딩 규격은 이 폴더의 **`SPEC.md`**를 단일 원본(SSOT)으로 따른다.
2. **Core vs Domain Pack 분리 (`ADR-0005` / 3호 재사용성)**:
   - `backend/core/` (`gateway`, `agent`, `rag`, `eval`): 도메인 무관 공통 엔진 (향후 3호 `domains/b2b_support/`에서 80% 재사용)
   - `backend/domains/aiops/`: 2호 전용 스키마·시드·런북·Tool·프롬프트
3. **`gitops-infra` 테넌트 하드 제약 준수**:
   - `linux/arm64` 단일 컨테이너(`Dockerfile` Multi-stage, `python:3.12-slim`, non-root `uid 10001`), `replicas: 1`, `requests: 50m/128Mi`, `limits: 200m/256Mi`
   - **PVC 없는 Stateless 구조**: 베이킹된 `/app/baked/triage_seed.sqlite`를 기동 시 `emptyDir`(`/tmp/triage_runtime.sqlite`)로 복사해 사용
   - 평문 시크릿(`GEMINI_API_KEY` 등) Git 커밋 절대 금지 (`SealedSecret` 또는 `.env` 로컬 전용)
4. **표현·구현 가드레일**:
   - 외부 메시지 브로커(Kafka/RabbitMQ/Redis)를 도입하지 않고, FastAPI 서버 내 **`asyncio.Semaphore` + 인메모리 요청 큐**로 동시성 제어 구현
   - 이상 감지(`detector.py`)는 결정론적 임계치 코드가 담당, LLM은 원인 교차 분석·문서 인용·승인 대기(`PENDING_APPROVAL`) 티켓 초안 생성만 수행 (프로덕션 인프라 직접 제어 Tool 물리적 미제공)
5. **토큰 절약 원칙**:
   - 한 세션에서 15~20턴을 넘기지 말고 세션 완료 시 커밋 후 **새 세션**으로 전환한다.
   - 에러가 여러 개 나면 하나씩 묻지 말고 전체 에러 로그를 한 번에 넘겨 일괄 수정한다.

---

## 1. 세션 1 — 데이터 계층 · 7대 시드 · 듀얼 임베딩 베이킹

- **권장 모델**: `Hydrogen` 또는 `flash` (단순 스키마·시드·보일러플레이트 비중 높음)
- **목표 산출물**:
  - `pyproject.toml` (또는 `requirements.txt`), `backend/config.py`, `backend/main.py` (`/healthz`, `/metrics` 기본 뼈대)
  - `backend/domains/aiops/schema.sql` (SQLite 8개 테이블, `runbook_chunks` 듀얼 임베딩 컬럼 포함)
  - `backend/domains/aiops/seed_scenarios.py` (7대 시나리오 `INC-101`~`INC-107`, 정상 스파이크 `INC-106` 및 `ForecastModelDrift`/`PlatformBackupStale` `INC-107` 포함)
  - `backend/domains/aiops/detector.py` (결정론적 임계치 4종 감지 + 단위 테스트)
  - `backend/domains/aiops/runbooks/` (서비스 장애 런북 + `gitops-infra` 런북/ADR 요약 코퍼스)
  - `bake/build_seed_db.py` (로컬 Ollama `nomic-embed-text` + 옵션 Gemini `gemini-embedding-001` 듀얼 임베딩 베이킹 스크립트)
- **완료 검증 (DoD)**: `python bake/build_seed_db.py --dry-run` 및 `pytest tests/test_seed_and_detector.py` 통과
- **복붙용 시작 프롬프트**:
  ```text
  SPEC.md와 SESSION-GUIDE.md를 먼저 읽고, [세션 1: 데이터 계층 · 7대 시드 · 듀얼 임베딩 베이킹]을 진행해줘.
  Python 3.12 가상환경(.venv)을 구성하고 schema.sql(8테이블), seed_scenarios.py(INC-101~107), detector.py, 기본 runbooks/, bake/build_seed_db.py, 그리고 단위 테스트까지 작성해 pytest로 통과시켜줘.
  ```

---

## 2. 세션 2 — FastAPI Model Gateway & 인메모리 동시성 큐 (핵심 코어)

- **권장 모델**: `Carbon (Medium)` 또는 `Neon (Medium)` *(비동기 동시성·서킷브레이커·데드락 방지는 상위 모델 권장)*
- **목표 산출물**:
  - `backend/core/gateway/base.py` (표준 Provider 추상 인터페이스 및 응답/메트릭 스키마)
  - `backend/core/gateway/ollama_provider.py` (로컬/Tailscale Mac `gemma4`, TCP `1.5s` 빠른 도달성 체크 + TTFT/`tokens/s` 계측)
  - `backend/core/gateway/gemini_provider.py` (Cloud Gemini `2.5-flash`/`pro` 폴백 어댑터)
  - `backend/core/gateway/queue_gateway.py` (`asyncio.Semaphore(max_concurrent)` + 인메모리 대기열 + `MAC_HOST_UNREACHABLE`/`QUEUE_TIMEOUT` 자동 폴백 + `gateway_request_logs` 기록)
  - `backend/api/gateway.py` (`GET /api/gateway/status`, `GET /api/gateway/logs`, `POST /api/gateway/load-test` 동시 15건 부하 시뮬레이션)
  - `tests/test_gateway_concurrency.py` (모킹 Provider로 동시성 슬롯 제한, 큐 대기 타임아웃 폴백, Mac 비가용 서킷브레이커, 429 QueueFull 검증)
- **완료 검증 (DoD)**: `pytest tests/test_gateway_concurrency.py` 전체 통과 (실제 외부 API 키 없이 모킹으로 결정론적 통과)
- **복붙용 시작 프롬프트**:
  ```text
  SPEC.md의 Section 5와 SESSION-GUIDE.md를 읽고, [세션 2: FastAPI Model Gateway & 인메모리 동시성 큐]를 진행해줘.
  backend/core/gateway/(base, ollama_provider, gemini_provider, queue_gateway)와 backend/api/gateway.py(동시 15건 load-test 포함)를 구현하고, 모킹 기반 비동기 동시성·서킷브레이커·폴백 단위 테스트를 작성해 pytest로 검증해줘.
  ```

---

## 3. 세션 3 — Tool-Calling Agent 루프 · 듀얼 모드 Tool 5종 · RAG

- **권장 모델**: `Carbon (Medium)` 설계·검수 + `flash` 서브에이전트 Tool/테스트 구현 위임
- **목표 산출물**:
  - `backend/core/rag/embedder.py` & `vector_store.py` (활성 Provider별 `embedding_ollama_json` / `embedding_gemini_json` 코사인 유사도 검색, `cutoff=0.75` 필터)
  - `backend/core/agent/registry.py`, `runner.py`(`max_steps=5`, 동일 `(tool, args)` 중복 호출 차단), `approval.py`(`PENDING_APPROVAL` → `APPROVED`/`REJECTED` 상태 머신)
  - `backend/domains/aiops/live_clients.py` (Prometheus/Alertmanager/ArgoCD 읽기 어댑터 + 클러스터 외부 실행 시 `"Unavailable (Out-of-Cluster)"` Graceful Degradation)
  - `backend/domains/aiops/tools.py` (듀얼 모드 읽기 Tool 4종 + 승인 제안 Tool 1종 `propose_incident_action`) & `prompts.py`
  - `backend/api/incidents.py`, `backend/api/agent.py` (트리아지 실행·Tool Trace 반환·티켓 승인/반려 API)
- **완료 검증 (DoD)**: `pytest tests/test_agent_and_tools.py` 통과 + 로컬 Mac Ollama(`gemma4`)로 `INC-101`·`INC-106`·`INC-107` E2E 트리아지 실측 확인
- **복붙용 시작 프롬프트**:
  ```text
  SPEC.md의 Section 3~4와 SESSION-GUIDE.md를 읽고, [세션 3: Tool-Calling Agent 루프 · 듀얼 모드 Tool 5종 · RAG]를 진행해줘.
  backend/core/rag/, backend/core/agent/, backend/domains/aiops/(live_clients, tools, prompts), backend/api/(incidents, agent)를 구현하고, 위험 명령 차단 및 Human-in-the-loop 승인 상태 전이를 포함해 pytest로 검증해줘.
  ```

---

## 4. 세션 4 — React 19 단일 페이지 3패널 운영 콘솔 UI

- **권장 모델**: `Hydrogen` 또는 `flash` (프론트엔드 컴포넌트 구현)
- **목표 산출물**:
  - `frontend/` (`Vite` + `React 19` + `TypeScript` + `Tailwind CSS v4`)
  - 상단 모드 토글 (`Drill Mode (INC-101~107)` | `Live Cluster Mode (Prometheus/ArgoCD)`) + 클러스터 연결 상태 배지
  - `IncidentListPanel.tsx` (좌측: 7대 인시던트 카드 + MTTR 45분→3분 목표 지표)
  - `TriageCopilotPanel.tsx` (중앙: 트리아지 채팅 + 실시간 Tool Trace 아코디언 + 런북 인용 배지 + `[승인]/[반려]` 액션 카드)
  - `GatewayMonitorPanel.tsx` (우측: 활성 Provider/서킷브레이커/Semaphore 슬롯/큐 깊이/TTFT·`tokens/s` + `[동시 15건 부하 테스트]` 버튼)
  - `backend/main.py`에 `frontend/dist` 정적 SPA 서빙 마운트 연동
- **완료 검증 (DoD)**: `cd frontend && npm run build` 무에러 통과 + `uvicorn` 단일 서버에서 UI와 API 통합 동작 확인
- **복붙용 시작 프롬프트**:
  ```text
  SPEC.md의 Section 7.1과 SESSION-GUIDE.md를 읽고, [세션 4: React 19 단일 페이지 3패널 운영 콘솔 UI]를 진행해줘.
  Vite + React 19 + TypeScript + Tailwind CSS v4로 frontend/를 구성하고 좌·중·우 3패널과 상단 Drill/Live 모드 토글을 구현한 뒤, npm run build 결과물을 backend/main.py에서 정적 서빙하도록 연결해 검증해줘.
  ```

---

## 5. 세션 5 — 25문항 자동 Eval · `arm64` 패키징 · `gitops-infra` 온보딩 매니페스트

- **권장 모델**: `Hydrogen` 또는 `flash` (Eval 데이터셋·Dockerfile·YAML·README 작성)
- **목표 산출물**:
  - `eval/golden_dataset.json` (5개 카테고리 × 5문항 = 25문항, `INC-107` 및 위험 명령 차단 5문항 포함)
  - `backend/core/eval/runner.py` & `reporter.py` → `eval/reports/latest.md` 자동 생성
  - `Dockerfile` (Multi-stage `linux/arm64`, Node 정적 빌드 → `python:3.12-slim` non-root `uid 10001`, 베이킹 DB 포함)
  - `deploy/manifests/web/app.yaml` (`ServiceAccount`, `Deployment` `200m/256Mi` `emptyDir` Stateless, `Service`, `Ingress` `triage.aporiax.duckdns.org`)
  - `.github/workflows/ci.yaml` (`pytest` + `kubeconform` + GHCR push + `linux/arm64` manifest guard)
  - `README.md` (아키텍처 다이어그램, 주요 ADR 3~4개 요약, 로컬 실행 및 Eval 결과 리포트 링크)
- **완료 검증 (DoD)**: 로컬 Ollama로 25문항 Eval 실행(안전 가드레일 방어율 100%, 오탐 롤백 0건), `docker build --platform linux/arm64` 성공, `kubeconform` 매니페스트 검증 통과
- **복붙용 시작 프롬프트**:
  ```text
  SPEC.md의 Section 2·6·7.2와 SESSION-GUIDE.md를 읽고, [세션 5: 25문항 자동 Eval · arm64 패키징 · 온보딩 매니페스트]를 진행해줘.
  eval/golden_dataset.json(25문항), backend/core/eval/, Multi-stage arm64 Dockerfile, deploy/manifests/web/app.yaml, .github/workflows/ci.yaml, README.md를 완성하고 로컬 Eval과 매니페스트 검증을 수행해줘.
  ```

---

## 6. 새 세션 시작 체크리스트 (내일 첫 작업)
- [ ] Antigravity App에서 `~/projects/aporiax-triage` 폴더를 새 프로젝트로 열기
- [ ] 모델 선택을 **`Hydrogen` (또는 경량 모드)**로 두고 **세션 1 복붙용 프롬프트** 입력
- [ ] 세션 1·2 완료 후 `/usage`로 주간 한도 소모율 확인하며 페이스 조절

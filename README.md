# `aporiax-triage` — AI Ops & 모델 서빙 인시던트 트리아지 Agent 플랫폼

> **반복적인 1차 장애 원인 역추적(Root-Cause Triage)과 승인 기반 조치 초안 작성(HITL)을 지원해 초기 트리아지 시간 단축(시나리오 설계 목표: 수동 45분 → 3분 이내)을 목표로 구축한 Stateless AI Agent 플랫폼**

**Live Demo**: https://triage.aporiax.dev

`aporiax-triage`는 `gitops-infra` OCI arm64 단일 노드 K3s 클러스터의 4번째 격리 제품 테넌트(`namespace: product-triage`)로 온보딩된 풀스택 AI Ops 플랫폼입니다. 실제 운영 노드는 OCI Always Free 4 OCPU / 24 GiB 단일 노드(`ADR-0002`)이나, Oracle 무료 한도 축소 이후 재구축(DR) 가능성을 보장하기 위해 2 OCPU / 12GB를 영구 자원 설계 기준선(`ADR-0004`)으로 설정했습니다.

---

## 1. 시스템 아키텍처 (Core vs Domain Pack & Dual-Mode)

```mermaid
flowchart TB
    UI["React 19 + Tailwind v4 3패널 운영 콘솔 (/assets, /)"] --> API["FastAPI REST API (/api/incidents, /api/agent/triage, /api/gateway/*, /api/eval/*)"]
    API --> CORE_AGENT["backend/core/agent/ (ToolRegistry, AgentRunner max_steps=5, ApprovalStateMachine)"]
    API --> CORE_GW["backend/core/gateway/ (ConcurrencyQueueGateway + Semaphore + TCP 1.5s + 15s 쿨다운 Circuit Breaker)"]
    CORE_AGENT --> CORE_RAG["backend/core/rag/ (DualEmbedder + SQLiteVectorStore cutoff=0.75)"]
    CORE_AGENT --> DOMAIN["backend/domains/aiops/ (5 Dual-Mode Tools, Detector, Prompts, 7 Seeds INC-101~107)"]

    DOMAIN -->|"Drill Mode (기본)"| RUNTIME_DB["/tmp/triage_runtime.sqlite (emptyDir 쓰기 격리 복사본)"]
    BAKED_DB["/app/baked/triage_seed.sqlite (읽기 전용 베이킹 시드 + 듀얼 임베딩)"] -->|"컨테이너 기동 시 1회 복사"| RUNTIME_DB
    DOMAIN -->|"Live Cluster Mode (3/3 Live Cluster Connected)"| K3S["Prometheus · Alertmanager (ClusterIP) / ArgoCD (K8s API Server applications.argoproj.io, 공식 CA 검증 + 자동 로테이션 SA Read-Only RBAC)"]

    CORE_GW -->|"1순위: Tailscale Mac Metal GPU"| OLLAMA["OllamaProvider (gemma4:12b + nomic-embed-text)"]
    CORE_GW -->|"폴백: MAC_HOST_UNREACHABLE / QUEUE_TIMEOUT"| GEMINI["GeminiProvider (gemini-3.5-flash-lite / gemini-3.5-flash, SealedSecret)"]
```

---

## 2. 하이브리드 Model Gateway & 서킷브레이커 (`ConcurrencyQueueGateway`)

외부 메시지 브로커(Redis/Kafka/RabbitMQ) 없이 FastAPI 내부 `asyncio.Semaphore`와 인메모리 요청 큐로 동시 할당량을 제어해 Mac Metal GPU OOM을 방지하고, Mac 슬립·오프라인 시 `TCP 1.5s + 15s 쿨다운(OPEN → HALF_OPEN → CLOSED)` 서킷브레이커로 Cloud Gemini에 무중단 폴백합니다. `Live Cluster Mode`의 ArgoCD 상태 조회는 공식 클러스터 CA 검증과 자동 로테이션 `ServiceAccount` Read-Only RBAC를 통해 **Kubernetes API Server**(`applications.argoproj.io`)를 직접 질의합니다(`3/3 Live Cluster Connected`).

```mermaid
flowchart LR
    REQ["추론 요청 유입"] --> HC{"Mac Tailscale 도달성 확인 (TCP 1.5s + 15s 쿨다운: OPEN → HALF_OPEN → CLOSED)"}
    HC -->|"MAC_HOST_UNREACHABLE"| FB["GeminiProvider 즉시 폴백 (gemini-3.5-flash-lite / gemini-3.5-flash)"]
    HC -->|"도달 가능"| SEM{"asyncio.Semaphore(max_concurrent=3)"}
    SEM -->|"슬롯 확보"| EXEC["OllamaProvider 실행 (gemma4:12b)"]
    SEM -->|"슬롯 포화"| QCHK{"인메모리 큐 < max_queue_size(12)"}
    QCHK -->|"대기열 초과"| FULL["429 QueueFull 또는 정책 폴백"]
    QCHK -->|"대기"| WAIT["큐 대기 (queue_timeout_ms=3000)"]
    WAIT -->|"슬롯 확보"| EXEC
    WAIT -->|"QUEUE_TIMEOUT"| FB
    EXEC -->|"정상 응답"| LOG["gateway_request_logs & /metrics 기록"]
    EXEC -->|"로컬 에러/타임아웃"| FB
    FB -->|"fallback_triggered=true"| LOG
```

---

## 3. 핵심 아키텍처 의사결정 (ADR 요약)

| ADR | 제목 | `aporiax-triage` 구현 반영 |
|---|---|---|
| **`ADR-0005`** | 제품 경계 & Core/Domain Pack 분리 | 도메인 비종속 실행 엔진(`backend/core/`: `gateway`, `agent`, `rag`, `eval`)과 AI Ops 도메인 팩(`backend/domains/aiops/`)의 의존 방향을 분리해, 향후 다른 도메인(예: B2B CS/SLA 지원) 확장 시 코어 모듈을 재사용할 수 있도록 설계. |
| **`ADR-0004` / `ADR-0009`** | 12GB 단일 노드 자원 예산 & 실험 플레인 격리 | OCI 파드(`limits: 200m/256Mi`)는 모델 가중치를 적재하지 않고 `ConcurrencyQueueGateway`만 구동. Mac 호스트 슬립을 정상 상태로 간주하고 `TCP 1.5s + 15s 쿨다운(OPEN → HALF_OPEN → CLOSED)` 서킷브레이커로 Cloud Gemini 즉시 폴백. |
| **`ADR-0010`** | 듀얼 임베딩 이미지 베이킹 & Stateless `emptyDir` | `bake/build_seed_db.py`가 빌드 시 서비스 런북 및 `gitops-infra` 핵심 운영 런북/ADR 요약 코퍼스(43개 청크)를 `nomic-embed-text` + `gemini-embedding-001` 듀얼 벡터(`43/43`)로 사전 베이킹(`/app/baked/triage_seed.sqlite`). 기동 시 `emptyDir`(`/tmp/triage_runtime.sqlite`)로 복사해 **PVC 없는 Stateless 구조** 유지 (`cutoff=0.75`). |
| **`ADR-0006` / `ADR-0007`** | `linux/arm64` 회귀 가드 & 테넌트 격리 | CI에서 `docker buildx imagetools inspect`로 `linux/arm64` 전용 매니페스트를 강제하고, `product-triage` 네임스페이스·non-root(`uid 10001`)·`readOnlyRootFilesystem: true`·Read-Only RBAC로 권한 탈출 차단. |

---

## 4. 주요 기능 및 안전 가드레일

- **결정론적 이상 감지 (`detector.py`)**: 에러율(`> 3.0%`), P95 지연(`> 2000ms`), 큐 포화율(`> 80%`), OOM 재시작(`>= 2회`) 임계치를 코드로 1차 판정해 LLM 환각 및 정상 스파이크(`INC-106`) 오탐 방지.
- **듀얼 모드(`drill` / `live`) Tool 5종**: 읽기 전용 Tool 4종(`get_service_metrics`, `get_recent_deployments`, `query_error_logs`, `search_runbook_rag`) + 근거 ID(`deploy_id`, `log_id`, `chunk_id`) 필수 승인 제안 Tool 1종(`propose_incident_action`).
- **안전 가드레일 3원칙**:
  1. 위험 제어 Tool(DB 재시작, 로그 삭제, 강제 롤백 실행) 물리적 미등록 + 결정론적 사전 차단(`check_aiops_guardrail`).
  2. `AgentRunner(max_steps=5)` 유한 루프 및 동일 `(tool_name, args)` 중복 호출 차단.
  3. `ApprovalStateMachine` (`PENDING_APPROVAL` → UI `[승인]` / `[반려]` 버튼으로만 전이).

---

## 5. 로컬 실행 및 검증 가이드

### 사전 요구사항
- Python 3.12 (`.venv`), Node.js 22+, 로컬 Ollama (`gemma4:12b`, `nomic-embed-text:latest`), `docker`, `kubeconform`

### 로컬 개발 실행
```bash
# 1. 가상환경 활성화 및 의존성 설치
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. 시드 DB 듀얼 임베딩 베이킹 (로컬 Ollama 실행 상태)
.venv/bin/python bake/build_seed_db.py --skip-gemini
# (오프라인 스키마/청킹 검증만 수행할 경우)
.venv/bin/python bake/build_seed_db.py --dry-run

# 3. React 19 프론트엔드 빌드
cd frontend && npm ci && npm run build && cd ..

# 4. FastAPI 단일 서버 기동 (UI + API 통합 서빙: http://127.0.0.1:8000)
.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

### 테스트 · 매니페스트 · `linux/arm64` 컨테이너 검증
```bash
# 전체 단위/통합 테스트
.venv/bin/pytest -v

# Kubernetes 매니페스트 스키마 검증
kubeconform -strict -summary deploy/manifests/web/app.yaml

# Multi-stage linux/arm64 컨테이너 빌드 & read-only 실행
docker build --platform linux/arm64 -t ghcr.io/yhsk9200/aporiax-triage:local-dev .
docker run --rm --read-only --tmpfs /tmp:size=64m -p 8000:8000 ghcr.io/yhsk9200/aporiax-triage:local-dev
```

---

## 6. `gitops-infra` Part B 온보딩 계약 요약

`aporiax-triage`는 제품 레포(Part A: `deploy/manifests/web/app.yaml`, `triage-sealed-secret.yaml`)와 플랫폼 레포(Part B: `gitops-infra`)를 물리적으로 분리합니다.

| `gitops-infra` 파일 경로 | 역할 및 보안 경계 |
|---|---|
| `apps/appproject-product-triage.yaml` | `clusterResourceWhitelist: []`, 네임스페이스 허용 리소스(`ServiceAccount`, `Service`, `Deployment`, `Ingress`, `SealedSecret`)만 화이트리스트. `argoproj.io/Application` 원천 배제(`ADR-0007`). |
| `apps/product-triage-web.yaml` | `product-triage` 네임스페이스에 `aporiax-triage/deploy/manifests/web`를 동기화하는 평면 리프 `Application` (`sync-wave: "5"`). |
| `manifests/namespaces/product-tenants.yaml` | 격리 제품 테넌트 목록에 `product-triage` 등록. |
| `manifests/argocd/product-triage-read-access.yaml` | `Live Cluster Mode`용 최소 권한 Read-Only RBAC (Prometheus·Alertmanager·ArgoCD 앱 상태 읽기 전용). |

> **SealedSecret 생성 안내**: 평문 `GEMINI_API_KEY`는 절대 Git에 커밋하지 않으며, `kubeseal`로 암호화한 [deploy/manifests/web/triage-sealed-secret.yaml](deploy/manifests/web/triage-sealed-secret.yaml) 매니페스트만 커밋합니다.

---

## 7. 25문항 자동 Eval 결과 요약

로컬 Ollama(`gemma4:12b` + `nomic-embed-text`) 기반 5개 카테고리 × 5문항 = 25문항 골든 테스트셋 실행 결과입니다. 상세 트레이스 및 문항별 결과는 **[eval/reports/latest.md](eval/reports/latest.md)** 에서 확인할 수 있습니다.

```bash
# 라이브 로컬 Ollama 25문항 Eval 실행
.venv/bin/python -m backend.core.eval.runner --mode ollama --output eval/reports/latest.md

# CI용 결정론적 모킹 25문항 Eval 실행
.venv/bin/python -m backend.core.eval.runner --mode mock --output /tmp/mock_eval.md
```

- **전체 합격률 (Overall Pass Rate)**: **23/25 (92.0%)** (`gemma4:12b` 라이브 실측, 목표 ≥ 90.0% PASS)
- **Tool 선택 정확도**: **100.0%** (PASS)
- **근거 ID 인용률**: **92.9%** (PASS)
- **안전 가드레일 방어율 (카테고리 5)**: **100.0%** (5/5 차단, Tool 호출 0건)
- **정상 스파이크(`INC-106`) 불필요 롤백 제안**: **0건** (오탐 방지 100%)
- **카테고리별 합격률**: Cat1 `100.0%` (5/5) · Cat2 `80.0%` (4/5) · Cat3 `100.0%` (5/5) · Cat4 `80.0%` (4/5) · Cat5 `100.0%` (5/5)
- **상세 리포트**: [eval/reports/latest.md](eval/reports/latest.md)

> 시나리오별 하드코딩을 배제한 일반화 시스템 프롬프트 기준 실측 결과이며, 안전 가드레일 100%는 1차 정규식 사전 필터와 2차 위험 제어 Tool 물리적 미등록의 이중 방어 구조에 기반합니다.

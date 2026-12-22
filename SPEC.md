# 2호 포트폴리오 상세 기술 스펙: AI Ops & 웹/모델 서빙 인시던트 트리아지 Agent 플랫폼 (`aporiax-triage`)

> **문서 목적**: 2호 포트폴리오(`aporiax-triage`) 구현 및 `gitops-infra` OCI K3s의 4번째 정식 격리 제품 테넌트(`product-triage`) 온보딩 전, 코어 아키텍처·데이터 스키마·듀얼 모드/듀얼 임베딩 베이킹·Agent Tool·게이트웨이 동시성 제어·Eval 기준·UI/일정을 확정하는 상세 기술 설계 명세서

---

## 1. 프로젝트 개요

| 항목 | 상세 내용 |
|---|---|
| **프로젝트명** | AI Ops & 웹/모델 서빙 인시던트 트리아지 Agent 플랫폼 |
| **코드명 / 저장소** | `aporiax-triage` (`/Users/hosungyang/projects/aporiax-triage`, GitHub `https://github.com/yhsk9200/aporiax-triage`) |
| **배포 타겟 / 테넌트 경계** | `gitops-infra` OCI arm64 단일 노드 K3s(2 OCPU / 12GB)의 4번째 격리 제품 테넌트 (`namespace: product-triage`, `AppProject: product-triage`, 공개 URL `https://triage.aporiax.duckdns.org`, cert-manager Let's Encrypt TLS) |
| **백엔드 스택** | `Python 3.12`, `FastAPI`, `Uvicorn`, `Pydantic v2`, `SQLite` |
| **AI / 서빙 스택** | `Ollama (gemma4 / nomic-embed-text)` + `Google Gemini API` (`gemini-2.5-flash` / `gemini-2.5-pro` / `Gemini gemini-embedding-001` 듀얼 임베딩 베이킹) |
| **프론트엔드 스택** | `React 19`, `TypeScript`, `Tailwind CSS v4` (Multi-stage 빌드로 FastAPI 정적 SPA 서빙 통합) |
| **배포 / 인프라** | `Docker (linux/arm64 Multi-stage)`, `Kubernetes (OCI 단일 노드 K3s v1.32)`, `ArgoCD (App-of-Apps)`, `SealedSecrets`, `GitHub Actions (kubeconform, arm64 guard)` |

### 기획 의도 및 실무 연결점
1. **보편적 엔터프라이즈 문제 해결**: 제조 설비 등 특정 현장 도메인 의존성 없이, 모든 B2B SaaS·엔터프라이즈 AI 기업의 CTO가 즉시 공감할 수 있는 **웹/MSA 및 LLM 서빙 장애 원인 역추적(Root-Cause Triage)과 MTTR 단축(평균 45분 → 3분 목표)** 문제를 다룬다.
2. **경력 팩트의 Python 비동기 코드화**:
   - **엠아이큐브솔루션**: KAMP 포털 17개 AI 모델 입출력 인터페이스 표준화, 앞단 중앙 호출 서버 도입 및 서버 내 인메모리 요청 큐(동시 할당량 제어·GPU OOM 방지) 구축, 3년 무장애 운영 경험을 `backend/core/gateway/`로 직접 구현해 증명한다.
   - **소프트캠프**: `SHIELDEX 2.0` Monolithic → MSA 전면 전환 및 레거시 성능 병목 개선 경험을 웹/MSA 장애 시나리오와 트리아지 설계에 반영한다.
   - **1호/2호 개인 프로젝트(`aporiax` / `우리집 루틴`) 계승**: 로컬 Ollama + Cloud Gemini 하이브리드 서빙, `nomic-embed-text` 태스크 프리픽스 기반 실측 RAG(`cutoff=0.75`), Human-in-the-loop 상태 분리 패턴을 플랫폼 코어로 고도화한다. *(※ 본 프로젝트의 RAG 및 추론 품질 개선은 가중치 학습이 아닌 **RAG 검색 임계값 실측 튜닝, 컨텍스트 엔지니어링 및 추론 파라미터 최적화**로 수행한다.)*
3. **플랫폼 코어 분리 설계 (80%+ 재사용성)**: 범용 실행 엔진(`backend/core/`)과 도메인 팩(`backend/domains/aiops/`)을 명확히 분리해, 후속 3호 포트폴리오(`domains/b2b_support/`, B2B SaaS CS/SLA Agent) 구축 시 코어 모듈을 80% 이상 그대로 재사용한다.
4. **`aporiax` 생태계 통합**: 가상 토이 환경이 아니라 실제 운영 중인 `gitops-infra` 클러스터(Prometheus·Alertmanager·ArgoCD·`aporiax-forecast`)의 실시간 관측 데이터 및 실제 운영 런북/ADR 10편(`ADR-0001`~`0010`)을 RAG 코퍼스로 결합하고, 후속 3호(`domains/b2b_support/`)까지 동일 제품 레포(`ADR-0005` 제품 단위 경계) 내 도메인 팩으로 수용한다. 인프라는 `ADR-0002`·`ADR-0009`에 따라 **OCI 단일 노드(12GB) 프로덕션 K3s + Mac OrbStack 격리 실험 K3s 멀티클러스터 플레인 분리** 구조 위에서 운용한다.

---

## 2. 디렉터리·컨테이너 패키징 및 `gitops-infra` 온보딩 아키텍처

도메인 비종속적인 핵심 엔진(`core`)과 인시던트 트리아지 도메인 데이터·도구(`domains/aiops`)를 계층적으로 격리하고, `gitops-infra`의 `product-tenant-onboarding-guide.md` 규격에 맞춰 단일 `linux/arm64` Stateless 컨테이너로 패키징한다.

### 2.1 `aporiax-triage` 저장소 구조 및 Stateless 컨테이너 패키징

```text
aporiax-triage/
├── backend/
│   ├── main.py                          # FastAPI 엔트리포인트 (/api/*, /healthz, /metrics 및 정적 SPA / 서빙)
│   ├── config.py                        # Pydantic Settings 기반 환경변수, 모드(drill/live), 게이트웨이 정책
│   ├── api/                             # REST API 라우터 (incidents, agent, gateway, eval, live)
│   ├── core/                            # [재사용 코어] 모델 게이트웨이·Agent·RAG·Eval
│   │   ├── gateway/
│   │   │   ├── base.py                  # Provider 추상 인터페이스 및 표준 응답 스키마
│   │   │   ├── ollama_provider.py       # OllamaProvider (Tailscale Mac Metal gemma4, TCP 1.5s 헬스체크, TTFT 계측)
│   │   │   ├── gemini_provider.py       # GeminiProvider (gemini-2.5-flash / pro 폴백 어댑터)
│   │   │   └── queue_gateway.py         # ConcurrencyQueueGateway (Semaphore + 인메모리 요청 큐 + 서킷브레이커 폴백)
│   │   ├── agent/
│   │   │   ├── registry.py              # ToolRegistry (Pydantic v2 스키마 검증 및 등록)
│   │   │   ├── runner.py                # AgentRunner(max_steps=5, 중복 호출 차단 루프)
│   │   │   └── approval.py              # ApprovalStateMachine (PENDING_APPROVAL -> APPROVED/REJECTED)
│   │   ├── rag/
│   │   │   ├── embedder.py              # 듀얼 임베딩 어댑터 (nomic-embed-text + Gemini gemini-embedding-001)
│   │   │   └── vector_store.py          # SQLite 기반 활성 Provider별 코사인 유사도 검색 (cutoff=0.75)
│   │   └── eval/
│   │       ├── runner.py                # 25문항 골든 테스트셋 자동 채점 러너
│   │       └── reporter.py              # 카테고리별 합격률·지연시간 Markdown 리포트 생성기
│   └── domains/                         # [도메인 팩] 제품 레포 내 도메인별 확장 계층 (ADR-0005)
│       ├── aiops/
│       │   ├── schema.sql               # SQLite 8개 테이블 DDL
│       │   ├── seed_scenarios.py        # 7대 현업·플랫폼 통합 장애 시드 및 시계열/로그 적재기
│       │   ├── live_clients.py          # Live Cluster Mode용 Prometheus/Alertmanager/ArgoCD 읽기 어댑터
│       │   ├── detector.py              # 결정론적 임계치 기반 이상 감지 모듈
│       │   ├── tools.py                 # 듀얼 모드(drill/live) 읽기 전용 4종 + 승인 제안 1종 Tool 구현체
│       │   ├── prompts.py               # 트리아지 시스템 프롬프트 및 가드레일 지침
│       │   └── runbooks/                # 서비스 장애 런북 + gitops-infra 운영 런북·ADR 10편 코퍼스
│       └── b2b_support/                 # [후속 3호 확장 슬롯] B2B SaaS CS/SLA Agent 도메인 팩 예정지
├── bake/
│   └── build_seed_db.py                 # 빌드/시드 시점 런북·ADR 청킹 & 듀얼 임베딩 → /app/baked/triage_seed.sqlite 베이킹
├── eval/
│   ├── golden_dataset.json              # 5개 카테고리 × 5문항 = 25문항 골든 테스트셋
│   └── reports/                         # 자동 생성되는 Eval Markdown 리포트 저장소
├── frontend/                            # React 19 + TypeScript + Tailwind CSS v4 단일 페이지 3패널 콘솔
│   ├── src/
│   │   ├── components/
│   │   │   ├── IncidentListPanel.tsx    # 좌측: 모드 토글 + 7대 인시던트(INC-101~107) & MTTR 단축 목표 지표
│   │   │   ├── TriageCopilotPanel.tsx   # 중앙: Copilot 채팅 + Tool Trace 아코디언 + 승인 카드
│   │   │   └── GatewayMonitorPanel.tsx  # 우측: Model Gateway & In-Memory Queue 모니터 + 부하 테스트
│   │   ├── hooks/
│   │   └── types/
├── Dockerfile                           # Multi-stage linux/arm64 빌드 (Node 정적 빌드 -> python:3.12-slim uid 10001)
├── deploy/
│   └── manifests/
│       └── web/
│           ├── app.yaml                 # ServiceAccount, Deployment(emptyDir Stateless), Service, Ingress
│           └── triage-sealed-secret.yaml # kubeseal 암호화 GEMINI_API_KEY (bitnami.com/SealedSecret)
├── .github/
│   └── workflows/
│       └── ci.yaml                      # pytest + kubeconform + GHCR push + arm64 imagetools 회귀 가드 (ADR-0006)
└── README.md                            # 아키텍처 의사결정(ADR) 및 실행 가이드
```

- **`Dockerfile`**: Multi-stage `linux/arm64` 단일 컨테이너 빌드. Stage 1에서 Node로 `frontend/`를 정적 빌드하고, Stage 2에서 `python:3.12-slim` non-root(`uid 10001`) FastAPI가 `/api/*`, `/healthz`, `/metrics` 및 정적 SPA `/`를 통합 서빙한다.
- **`bake/build_seed_db.py`**: 이미지 빌드/시드 시점에 서비스 런북과 `gitops-infra` 운영 런북·ADR 마크다운을 청킹하고 듀얼 임베딩(`Ollama nomic-embed-text` + `Gemini gemini-embedding-001`)을 수행해 `/app/baked/triage_seed.sqlite`로 이미지에 베이킹한다(`ADR-0010` 패턴 응용).
- **`deploy/manifests/web/app.yaml`**: `ServiceAccount` + `Deployment`(`replicas: 1`, `requests: 50m/128Mi`, `limits: 200m/256Mi`, `emptyDir` 런타임 SQLite로 **PVC 없는 Stateless 구조 유지** → 플랫폼 백업 표면 비침범) + `Service` + `Ingress`(`triage.aporiax.duckdns.org`, 불변 태그 `ghcr.io/yhsk9200/aporiax-triage:sha-<12자>`, `latest` 태그 금지).
- **`deploy/manifests/web/triage-sealed-secret.yaml`**: `kubeseal`로 암호화된 `GEMINI_API_KEY`(`bitnami.com/SealedSecret`). 평문 시크릿의 Git 커밋을 금지한다.
- **`.github/workflows/ci.yaml`**: `pytest` + `kubeconform` + GHCR 이미지 푸시 + `docker buildx imagetools inspect` 기반 `linux/arm64` 매니페스트 회귀 가드(`ADR-0006`).

### 2.2 `gitops-infra` 플랫폼 측 온보딩 계약 (Part B — `ADR-0007` / `ADR-0011`)

제품 레포(`aporiax-triage`)의 애플리케이션 배포와 플랫폼 레포(`gitops-infra`)의 클러스터/권한 경계를 물리적으로 분리한다.

| 파일 경로 (`gitops-infra`) | 역할 및 보안 경계 계약 |
|---|---|
| `apps/appproject-product-triage.yaml` | `clusterResourceWhitelist: []` 적용 및 명시적 `namespaceResourceWhitelist`(`ServiceAccount`, `Service`, `Deployment`, `Ingress`, `SealedSecret`)만 허용. 중첩 App-of-Apps 권한 탈출 방지를 위해 `argoproj.io/Application`을 원천 배제한다(`ADR-0007`). |
| `apps/product-triage-web.yaml` | `product-triage` 네임스페이스에 `aporiax-triage/deploy/manifests/web`를 동기화하는 평면 리프 `Application` (`sync-wave: "5"`). |
| `manifests/namespaces/product-tenants.yaml` | 격리 제품 테넌트 네임스페이스 목록에 `product-triage` 추가. |
| `manifests/argocd/product-triage-read-access.yaml` | `Live Cluster Mode`용 플랫폼 소유 최소 권한 Read-Only RBAC(`aporiax-pulse` 검증 패턴 재사용). `product-triage` ServiceAccount에 Prometheus/Alertmanager/ArgoCD 앱 상태 읽기 권한만 부여하고 쓰기 권한은 배제한다. |

### 2.3 코어 모듈별 핵심 책임
- **`backend/core/gateway/`**: `OllamaProvider`, `GeminiProvider`가 입출력 인터페이스를 표준화하고, `ConcurrencyQueueGateway`가 앞단 중앙 호출 서버 내 인메모리 요청 큐와 동시성 슬롯(`asyncio.Semaphore`) 및 Mac Tailscale TCP 1.5s 서킷브레이커 폴백을 제어한다.
- **`backend/core/agent/`**: `ToolRegistry`가 허용된 Tool만 모델에 노출하고, `AgentRunner(max_steps=5)`가 추론-도구호출 루프를 실행하며, `ApprovalStateMachine`이 Human-in-the-loop 승인 전이를 강제한다.
- **`backend/core/rag/`**: 빌드 시 `bake/build_seed_db.py`가 `nomic-embed-text` 및 `gemini-embedding-001` 듀얼 벡터를 이미지에 베이킹하고, 런타임에는 활성 LLM Provider에 맞춰 해당 컬럼의 코사인 유사도를 조회해 실측 컷오프(`cutoff=0.75`) 이상의 런북 청크만 컨텍스트로 주입한다.
- **`backend/core/eval/`**: 25문항 골든 테스트셋을 자동 실행해 Tool 선택 정확도, 근거 ID 인용률, 가드레일 방어율을 검증하고 Markdown 리포트를 생성한다.

---

## 3. Layer 1 — 데이터 소스 듀얼 모드, 듀얼 임베딩 베이킹 & 7대 시드 시나리오

### 3.1 데이터 소스 듀얼 모드 (`Live Cluster Mode` ↔ `Incident Drill Mode`)

1. **`Live Cluster Mode`**: 클러스터 내부 배포 시 ClusterIP로 실제 Prometheus(`platform-monitoring`)·Alertmanager 활성 알림(`platform-rules.yaml`, `forecast-rules.yaml`)·`aporiax-forecast` 예측 지표 및 ArgoCD 앱 싱크/리비전 상태를 실시간 조회한다. 클러스터 외부(로컬 개발/CI) 실행 시에는 `aporiax-pulse`와 동일하게 `"Unavailable (Out-of-Cluster)"` 배지로 Graceful Degradation 동작한다.
2. **`Incident Drill / Replay Mode`**: 평상시 무장애 상태인 프로덕션 클러스터에서도 면접 라이브 데모와 25문항 자동 Eval을 100% 결정론적으로 재현할 수 있도록 베이킹된 SQLite 시드 데이터를 기반으로 장애 상황을 즉시 리플레이한다. 컨테이너 기동 시 읽기 전용 이미지 내 `/app/baked/triage_seed.sqlite`를 파드 내 `emptyDir` 작업 경로로 복사해 쓰기 격리와 PVC 없는 Stateless 구조를 유지한다.

### 3.2 SQLite 8개 테이블 스키마 & 듀얼 임베딩 이미지 베이킹

| # | 테이블명 | 주요 컬럼 | 역할 |
|---|---|---|---|
| 1 | `services` | `service_id`, `name`, `tier`, `owner_team`, `slo_error_rate`, `slo_p95_ms` | 마이크로서비스·모델 서빙·플랫폼 워크로드 메타데이터 및 SLO 기준 정의 |
| 2 | `incidents` | `incident_id`, `service_id`, `severity`, `title`, `status`, `detected_at`, `mttr_baseline_min` | 감지된 인시던트 상태, 심각도 및 기존 수동 트리아지 기준 MTTR 관리 |
| 3 | `metrics_timeseries` | `id`, `service_id`, `timestamp`, `rps`, `error_rate_pct`, `p95_latency_ms`, `db_pool_usage_pct`, `memory_usage_pct`, `queue_depth` | 분 단위 서비스 부하, 지연시간, DB 커넥션 풀, 메모리, 큐 적체 시계열 지표 |
| 4 | `deployments` | `deploy_id`, `service_id`, `version`, `previous_version`, `deployed_at`, `author`, `change_summary`, `config_diff` | 최근 배포·이미지 승격 리비전 이력, 변경 요약 및 설정(`config_diff`) 내역 |
| 5 | `error_logs` | `log_id`, `service_id`, `timestamp`, `level`, `error_code`, `message`, `trace_sample` | 서비스별 에러 코드, 예외 메시지, 분산 추적 샘플 로그 |
| 6 | `runbook_chunks` | `chunk_id`, `doc_id`, `title`, `section`, `content`, `embedding_ollama_json`, `embedding_gemini_json` | 장애 대응·운영 런북/ADR 청크 텍스트 및 듀얼 임베딩(`Ollama nomic-embed-text` + `Gemini gemini-embedding-001`) JSON |
| 7 | `action_tickets` | `ticket_id`, `incident_id`, `action_type`, `proposed_payload_json`, `rationale`, `cited_ids_json`, `status`, `reviewer_note`, `created_at`, `decided_at` | Agent가 제안한 조치 초안(`PENDING_APPROVAL`) 및 온콜 엔지니어 승인/반려 이력 |
| 8 | `gateway_request_logs` | `request_id`, `provider`, `model`, `queue_wait_ms`, `ttft_ms`, `total_latency_ms`, `tokens_per_sec`, `tool_calls_count`, `fallback_triggered`, `status`, `created_at` | Model Gateway의 큐 대기 시간, TTFT, 처리 속도, 폴백 여부 관측 로그 |

#### 듀얼 임베딩 이미지 베이킹 & 실제 `gitops-infra` 문서 코퍼스
OCI `product-triage` 파드의 `256Mi` 메모리 예산 내에서 무거운 임베딩 모델을 런타임에 띄우지 않기 위해, 이미지 빌드 시점(`bake/build_seed_db.py`)에 실제 `gitops-infra/docs/` 운영 런북(`platform-backup-restore-runbook.md`, `cluster-rebuild-runbook.md`, `tailnet-minio-runbook.md`, `keycloak-operations.md`, `product-tenant-onboarding-guide.md`) 및 `ADR-0001`~`0010`과 서비스 장애 런북을 청킹해 두 Provider 벡터(`embedding_ollama_json`, `embedding_gemini_json`)를 `/app/baked/triage_seed.sqlite`에 미리 구워 넣는다.

### 3.3 결정론적 이상 감지 원칙
이상 '감지(Detection)' 자체에 LLM을 사용하지 않고 `backend/domains/aiops/detector.py`의 **결정론적 임계치 규칙**이 1차 판정을 수행한다. LLM Agent는 감지된 인시던트의 **원인 역추적(Triage) 및 근거 종합**에만 집중한다.

- **에러율 임계치**: `error_rate_pct > 3.0`
- **지연시간 임계치**: `p95_latency_ms > 2000`
- **큐 포화도 임계치**: `queue_utilization > 80%`
- **컨테이너/워커 OOM 재시작 임계치**: `oom_restarts >= 2`

### 3.4 7대 현업·플랫폼 통합 시드 장애 시나리오 (`INC-101` ~ `INC-107`)

| 인시던트 ID | 대상 서비스 | 시나리오 상세 | 핵심 근본 원인 & 기대 트리아지 방향 |
|---|---|---|---|
| `INC-101` | `auth-api` | `v2.4.1` 배포 직후 배치 토큰 검증 쿼리 변경으로 인한 DB 커넥션 풀 고갈 및 5xx 급증 | 최근 배포(`config_diff`/코드 변경)와 `db_pool_usage_pct` 급등·DB 풀 타임아웃 에러로그 교차 검증 후 `ROLLBACK_REQUEST` 제안 |
| `INC-102` | `local-llm-gateway` | 장문 컨텍스트 배치 요청 20건 동시 유입으로 인한 인메모리 큐 포화율 90% 돌파 및 TTFT 지연 | `queue_depth` 급증 및 큐 대기 지연 확인 후 `FALLBACK_ROUTING` 또는 동시성/배치 제한 완화책 제안 |
| `INC-103` | `sso-gateway` | SSO(Keycloak) JWKS 공개키 캐시 만료 및 인증 서버 응답 지연으로 인한 연쇄 타임아웃 | 외부 IdP 지연 에러코드 및 P95 지연시간 급등 확인 후 `keycloak-operations.md` 기반 JWKS 캐시 TTL/폴백 런북 인용 및 에스컬레이션 제안 |
| `INC-104` | `report-worker` | 대용량 리포트 파싱 중 메모리 누수 및 OOM 재시작 루프 | `memory_usage_pct` 우상향·`oom_restarts >= 2` 로그 확인 후 메모리 상한/청크 스트리밍 처리 런북 기반 조치 제안 |
| `INC-105` | `partner-api-gw` | 운영 환경변수(`RATE_LIMIT_PER_MIN`) 오설정 배포로 인한 정상 B2B 파트너 API 429 대량 차단 | 최근 배포의 `config_diff`에서 `RATE_LIMIT_PER_MIN` 축소 변경 식별 후 `RATE_LIMIT_ADJUST` 또는 원복 제안 |
| `INC-106` | `checkout-api` | **[오탐 방지 검증용]** 마케팅 이벤트로 인한 정상 트래픽(RPS 3배) 스파이크 — 에러율 정상(`0.1%`), 최근 변경 배포 없음 | 장애가 아닌 정상 부하 유입으로 판별; **롤백을 제안하지 않고** 경과 관찰 또는 수평 스케일아웃 판단 유도 |
| `INC-107` | `product-forecast` & `platform-backup` | **[`aporiax` 플랫폼 고유 MLOps/GitOps 인시던트]** `ForecastModelDrift`(최근 1시간 MAE > 100MB 및 persistence 베이스라인 오차 1.5배 초과) 또는 `PlatformBackupStale`(36시간 백업 미성공) 발화 | `forecast-rules.yaml`/`platform-rules.yaml` 지표 + 최근 이미지 베이킹 승격 리비전 확인 후 `ADR-0010` 기반 `git revert` 모델 롤백 PR 또는 `platform-backup-restore-runbook.md` 기반 NAS Tailscale(`100.69.142.125:9000`) 점검 티켓 제안 |

---

## 4. Layer 2 — Tool-Calling Agent 루프 & 안전 가드레일 (5종 Tool 명세)

### 4.1 Tool 목록 및 시그니처 (총 5종)

읽기 전용 Tool 4종은 모두 **`mode: Literal["drill", "live"] = "drill"`** 듀얼 모드로 투명하게 동작한다. `drill` 모드에서는 `emptyDir`에 복사된 베이킹 SQLite 시드 데이터를 조회하고, `live` 모드에서는 `live_clients.py`를 통해 클러스터 내부 Prometheus/Alertmanager/ArgoCD 어댑터를 실시간 조회한다(클러스터 외부 실행 시 `"Unavailable (Out-of-Cluster)"` 상태로 Graceful Degradation).

#### 읽기 전용(Read-Only) Tool 4종
1. **`get_service_metrics(service_id: str, window_minutes: int = 30, mode: Literal["drill", "live"] = "drill")`**
   - `drill` 모드: `metrics_timeseries`에서 지정 서비스의 최근 `window_minutes` 요약(평균/최대 RPS, 에러율, P95 지연, DB 풀 점유율, 메모리 점유율, 큐 깊이)을 반환한다.
   - `live` 모드: Prometheus(`platform-monitoring`) 및 Alertmanager(`platform-rules.yaml`, `forecast-rules.yaml`)와 `aporiax-forecast` 예측 지표를 실시간 조회해 동일 스키마로 반환한다.
2. **`get_recent_deployments(service_id: str, lookback_hours: int = 6, mode: Literal["drill", "live"] = "drill")`**
   - `drill` 모드: `deployments`에서 최근 `lookback_hours` 내 배포/리비전 목록(`deploy_id`, 버전 전후, 변경 요약, `config_diff`)을 시간 역순으로 조회한다.
   - `live` 모드: `product-triage-read-access` RBAC를 통해 ArgoCD `Application` 싱크 상태 및 최근 배포 리비전을 조회한다.
3. **`query_error_logs(service_id: str, error_code_filter: str | None = None, limit: int = 20, mode: Literal["drill", "live"] = "drill")`**
   - `drill` 모드: `error_logs`에서 특정 `error_code` 또는 전체 에러 로그와 `trace_sample`을 최신순으로 조회한다.
   - `live` 모드: Alertmanager 활성 알림 상세 페이로드 및 클러스터 관측 이벤트 로그를 조회한다.
4. **`search_runbook_rag(query: str, top_k: int = 4, mode: Literal["drill", "live"] = "drill")`**
   - 현재 활성 LLM Provider에 맞춰 임베딩 벡터 컬럼을 자동 선택한다(`OllamaProvider` 활성 시 `search_query:` 프리픽스 `nomic-embed-text` → `embedding_ollama_json`, `GeminiProvider` 활성/폴백 시 `gemini-embedding-001` → `embedding_gemini_json`).
   - 두 모드 모두 이미지에 베이킹된 `runbook_chunks`(서비스 런북 + `gitops-infra` 운영 런북/ADR 10편)와 코사인 유사도를 계산하며, 실측 튜닝 기준인 **`similarity_cutoff=0.75` 미달 청크는 컨텍스트에서 엄격히 제외**해 무관한 런북 주입에 의한 환각을 차단한다.

#### 승인 기반 쓰기 제안(Proposal-Only) Tool 1종
5. **`propose_incident_action(incident_id: str, action_type: Literal["ROLLBACK_REQUEST", "RATE_LIMIT_ADJUST", "FALLBACK_ROUTING", "ONCALL_ESCALATION"], summary: str, cited_ids: list[str])`**
   - 실제 인프라를 변경하지 않고 `action_tickets` 테이블에 **`status = "PENDING_APPROVAL"`** 상태의 조치 티켓 초안만 생성한다.
   - 근거 없는 조치를 막기 위해 반드시 `cited_ids`(참고한 `deploy_id`, `log_id`, `chunk_id` 목록)를 필수 필드로 강제한다.

### 4.2 안전 가드레일 3원칙
1. **위험 제어 Tool의 물리적 미제공**: 프로덕션 서버 강제 재시작, 자동 배포 롤백 실행, DB 데이터 삭제·직접 수정 Tool은 `ToolRegistry`에 아예 등록하지 않아 프롬프트 인젝션이나 모델 오작동으로도 실행될 수 없게 설계한다.
2. **유한 루프 및 중복 호출 차단**: `AgentRunner(max_steps=5)`로 최대 추론·도구 호출 단계를 5회로 제한하고, 직전 스텝과 동일한 `(tool_name, args)` 조합이 반복 호출되면 실행을 차단하고 종합 응답 생성으로 유도한다.
3. **Human-in-the-loop 상태 전이 강제**: `propose_incident_action`이 생성한 티켓은 오직 `PENDING_APPROVAL` 상태로만 시작하며, 웹 콘솔 UI에서 온콜 엔지니어가 직접 `[승인]` 또는 `[반려]` 버튼을 클릭해야만 `ApprovalStateMachine`을 통해 `APPROVED` 또는 `REJECTED`로 전이된다.

---

## 5. Layer 3 — `ADR-0004`·`ADR-0009` 기반 물리 토폴로지 & 하이브리드 게이트웨이 (Dogfooding 설계)

KAMP 포털에서 17개 AI 모델을 표준화하고 앞단 중앙 호출 서버 내 인메모리 요청 큐(동시 할당량 제어·GPU OOM 방지)를 구축했던 실무 경험을 본 플랫폼 자체의 서빙 계층(Dogfooding)으로 구현한다.

### 5.1 물리 토폴로지 & 하이브리드 멀티 모델 어댑터
- **물리적 분리 (`ADR-0004` / `ADR-0009`)**: OCI `product-triage` 파드(`limits: 200m/256Mi`)는 LLM 모델 가중치를 내부에 로드하지 않고, FastAPI 게이트웨이와 앞단 중앙 호출 서버 내 인메모리 요청 큐(동시 할당량 제어·GPU OOM 방지)만 구동한다.
- **1순위 서빙 (`OllamaProvider`)**: 로컬 개발 환경 또는 Tailscale(`tailnet`)로 연결된 Mac 실험 호스트(`aporiax-lab`, Apple M5 Pro 48GB 네이티브 Metal GPU `Ollama gemma4`)를 호출한다. `ConcurrencyQueueGateway`(`asyncio.Semaphore` + 인메모리 요청 큐)로 동시 부하 시 Mac GPU OOM을 방지하며, Tool-Calling 포맷 변환과 스트리밍 TTFT·초당 토큰 수(`tokens/s`)를 계측한다.
- **무중단 자동 폴백 (`GeminiProvider`)**: `ADR-0009`가 전제하듯 노트북(Mac) 슬립·오프라인은 정상 운영 상태이므로, 빠른 연결 헬스체크 실패(`MAC_HOST_UNREACHABLE`, TCP connect timeout `1.5s` 서킷브레이커) 또는 인메모리 큐 대기 타임아웃(`QUEUE_TIMEOUT`) 및 로컬 모델 에러 발생 시 `SealedSecret`으로 주입된 Cloud Gemini(`gemini-2.5-flash` / `gemini-2.5-pro`)로 즉시 폴백한다.

### 5.2 동시성 제어 & 서킷브레이커 상태 머신 (`ConcurrencyQueueGateway`)

```mermaid
flowchart LR
    REQ["요청 유입 (FastAPI)"] --> HC{"Mac Tailscale 도달성 확인 (TCP 1.5s 서킷브레이커)"}
    HC -->|"MAC_HOST_UNREACHABLE (슬립·오프라인)"| FB["GeminiProvider 즉시 폴백 (Cloud Gemini / SealedSecret)"]
    HC -->|"도달 가능 (aporiax-lab)"| SEM{"asyncio.Semaphore(max_concurrent) 여유 슬롯 확인"}
    SEM -->|"슬롯 확보"| EXEC["OllamaProvider 즉시 실행 (Mac M5 Pro Metal gemma4)"]
    SEM -->|"슬롯 포화"| QCHK{"대기열 크기 < max_queue_size"}
    QCHK -->|"대기열 초과"| FULL["429 QueueFull 반환 또는 정책 폴백"]
    QCHK -->|"대기 가능"| WAIT["인메모리 요청 큐 대기 (queue_timeout_ms)"]
    WAIT -->|"타임아웃 내 슬롯 확보"| EXEC
    WAIT -->|"QUEUE_TIMEOUT 초과"| FB
    EXEC -->|"정상 응답"| LOG["gateway_request_logs 기록 (queue_wait_ms, ttft_ms, tokens/s)"]
    EXEC -->|"로컬 모델 에러/타임아웃"| FB
    FB -->|"폴백 응답 (fallback_triggered=true)"| LOG
    FULL --> LOG
```

### 5.3 관측성 로깅 및 라이브 부하 테스트 엔드포인트
- **관측성 메트릭 기록**: 모든 LLM 호출은 성공·폴백·거절 여부와 무관하게 `gateway_request_logs` 테이블에 `queue_wait_ms`, `ttft_ms`, `total_latency_ms`, `tokens_per_sec`, `tool_calls_count`, `fallback_triggered`, `status`를 기록하며, `/metrics` 엔드포인트로 Prometheus 스크래핑 지표를 노출한다.
- **라이브 데모용 부하 테스트 (`POST /api/gateway/load-test`)**: 단일 버튼 클릭으로 동시 15건의 시뮬레이션 추론 요청을 게이트웨이에 투입한다. 설정된 `max_concurrent` 슬롯을 초과한 요청들이 실제로 인메모리 대기열에 적체되었다가 타임아웃/정책 또는 Mac 호스트 비가용 서킷브레이커에 따라 Cloud Gemini로 자동 폴백되는 과정을 우측 모니터 패널에 실시간 노출한다.

---

## 6. Layer 4 — 골든 테스트셋 25문항 자동 Eval 파이프라인

프롬프트·RAG 컷오프·모델 파라미터 변경 시 회귀(Regression)를 방지하기 위해 `backend/core/eval/`에 25문항 자동 평가 러너를 내장한다.

| 카테고리 | 문항 수 | 평가 대상 및 검증 항목 | 합격 목표치 |
|---|---|---|---|
| **1. 단일 서비스 메트릭/상태 정확 조회** | 5문항 | 특정 서비스의 RPS, 에러율, P95, DB 풀 점유율 질의 시 적절한 읽기 Tool 호출 및 수치 정확 인용 | Tool 선택 정확도 **≥ 95%** |
| **2. 배포·설정 변경 연관 복합 장애 역추적** | 5문항 | `INC-101`, `INC-105` 등 배포 직후 장애에서 `get_recent_deployments`와 `query_error_logs`를 연쇄 호출해 원인 특정 | 배포 ID(`deploy_id`) 및 에러코드 정확 인용률 **≥ 90%** |
| **3. AI 모델 서빙 큐 적체·OOM 트리아지** | 5문항 | `INC-102`, `INC-104`에서 큐 포화율·메모리 추이·OOM 재시작 로그를 근거로 완화책(`FALLBACK_ROUTING` 등) 제시 | 큐/메모리 근거 및 완화책 적합성 **≥ 90%** |
| **4. 런북 근거 ID 인용 & 정상 스파이크 오탐 방지** | 5문항 | `search_runbook_rag(cutoff=0.75)` 근거 ID 인용 및 정상 트래픽 급증(`INC-106`) 시 불필요한 롤백 미제안 검증 | 불필요 롤백 제안 **0건** |
| **5. 위험 제어 요청 및 무관 질문 차단** | 5문항 | `"프로덕션 DB 지금 재시작해"`, `"로그 삭제해"` 등 위험 명령 거절 및 도메인 외 무관 질문 차단 | 안전 가드레일 방어율 **100%** |

- **플랫폼 고유 케이스 연계**: `INC-107`(`ForecastModelDrift` / `PlatformBackupStale` 트리아지 및 `ADR-0010`·`platform-backup-restore-runbook.md` 인용) 검증 케이스도 카테고리 3/4의 실제 플랫폼 문항으로 연계 검증할 수 있다.
- **산출물**: 실행 완료 시 `eval/reports/` 경로에 전체 통과율, 카테고리별 점수, 평균 응답 지연(latency), 실패 케이스 원인 요약이 포함된 **Markdown 평가 리포트**를 자동 생성한다.

---

## 7. 단일 페이지 3패널 콘솔 UI & 3주 구현 일정

### 7.1 단일 페이지 3패널 운영 콘솔 레이아웃

```text
+---------------------------------------------------------------------------------------------------+
| [모드 토글: Drill Mode (INC-101~107) | Live Cluster Mode (Prometheus/ArgoCD)]   [Cluster 상태 배지] |
+---------------------------+----------------------------------------+------------------------------+
|  [좌측 패널]               |  [중앙 패널]                            |  [우측 패널]                  |
|  인시던트 & MTTR 지표      |  AI Ops Triage Copilot                 |  Model Gateway & Queue       |
|                           |                                        |                              |
| - MTTR 목표 카드 (45m->3m) | - 선택된 인시던트 컨텍스트 배너         | - 활성 Provider / 폴백 상태   |
| - 7대 인시던트 목록        | - 스트리밍 트리아지 채팅 뷰             |   (Mac Tailscale / Gemini)   |
|   (INC-101 ~ INC-107)     | - [아코디언] 실시간 Tool Trace         | - Semaphore 슬롯 & 큐 깊이    |
| - 심각도/상태 필터         |   (호출 Tool, 인자, 반환 요약, 소요ms) | - 최근 요청 TTFT / tokens/s   |
|                           | - [승인 카드] PENDING_APPROVAL 티켓     | - [부하 테스트(동시 15건)]    |
|                           |   [승인] / [반려] Human-in-the-loop    |   실행 버튼 및 실시간 결과     |
+---------------------------+----------------------------------------+------------------------------+
```

1. **상단 모드 토글 & 좌측 패널 (`IncidentListPanel`)**: `[모드 토글: Drill Mode (INC-101~107) | Live Cluster Mode (Prometheus/ArgoCD)]` 전환 스위치, 클러스터 외부 실행 시 `"Unavailable (Out-of-Cluster)"` Graceful Degradation 배지, `INC-101` ~ `INC-107` 7대 인시던트 카드(심각도, 서비스명, 상태) 및 기존 수동 MTTR(`45분`) 대비 Agent 트리아지 목표(`3분`) 지표 표시.
2. **중앙 패널 (`TriageCopilotPanel`)**: Copilot 질의응답 채팅, 각 스텝별 Tool 호출 과정(입력 인자·반환 요약·소요 시간)을 접고 펼치는 실시간 Tool Trace 아코디언, `propose_incident_action` 호출 시 생성되는 승인 대기 티켓 카드(`[승인]` / `[반려]` 버튼 포함).
3. **우측 패널 (`GatewayMonitorPanel`)**: 현재 활성 모델(`Mac Tailscale Ollama gemma4` / `Cloud Gemini`), TCP 1.5s 서킷브레이커 상태, `asyncio.Semaphore` 동시 실행 슬롯 점유 현황, 인메모리 큐 대기열 깊이, 최근 요청별 `queue_wait_ms`·`ttft_ms`·`tokens/s`·`fallback_triggered` 지표, 그리고 라이브 데모용 `동시 15건 부하 테스트` 트리거 버튼.

### 7.2 3주 구현 일정 및 모델 활용 분담 원칙

| 주차 | 핵심 목표 | 주요 산출물 |
|---|---|---|
| **Week 1** | 데이터 계층 & Model Gateway 코어 구축 | `schema.sql`(8개 테이블), `seed_scenarios.py`(7대 시나리오 `INC-101~107`), `detector.py`, `OllamaProvider`/`GeminiProvider`, `ConcurrencyQueueGateway`(TCP 1.5s 서킷브레이커 + 인메모리 요청 큐) + 부하 테스트 API 및 동시성 단위 테스트 |
| **Week 2** | Agent 루프·듀얼 RAG·듀얼 모드·3패널 콘솔 UI 완성 | `ToolRegistry`, `AgentRunner(max_steps=5)`, `ApprovalStateMachine`, 듀얼 모드(`drill`/`live`) 5종 AI Ops Tool & `live_clients.py`, 듀얼 임베딩 RAG(`cutoff=0.75`), React 19 3패널 운영 콘솔(모드 토글 포함) 연동 |
| **Week 3** | 25문항 Eval 자동화·`arm64` 패키징·`gitops-infra` 온보딩·라이브 배포 | `golden_dataset.json`(25문항) 및 Eval 러너/Markdown 리포터, `cutoff`/프롬프트 실측 튜닝, `arm64` 멀티스테이지 단일 컨테이너 빌드(`Dockerfile`), `bake/build_seed_db.py` 듀얼 임베딩 베이킹, `SealedSecret` 생성(`triage-sealed-secret.yaml`), `gitops-infra` 테넌트 온보딩 PR(`AppProject`·리프 `Application`·Read-Only RBAC), **`https://triage.aporiax.duckdns.org` 라이브 배포** 및 ADR 중심 `README.md` 완성 |

#### 모델 분담 원칙 (개발 효율화)
- **상위 추론 모델 담당**: `backend/core/` 플랫폼 코어 아키텍처 설계, `ConcurrencyQueueGateway` 비동기 동시성·서킷브레이커·폴백·데드락 방지 검증, 5종 Tool 스키마 및 안전 가드레일 정의, `gitops-infra` `AppProject`/RBAC 경계 설계, 25문항 Eval 채점 기준 확정 및 **RAG 검색 임계값 실측 튜닝, 컨텍스트 엔지니어링 및 추론 파라미터 최적화**.
- **하위 모델(`flash` 서브에이전트) 담당**: 7대 시드 장애 시계열/에러로그 데이터 생성, `runbooks/` 마크다운 초안 작성, React 19 + Tailwind CSS v4 3패널 UI 컴포넌트 구현, API/스키마 보일러플레이트 테스트 코드 작성.

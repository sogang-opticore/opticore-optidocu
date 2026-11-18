# 백엔드와 실행기

개발 패킷을 DB 작업으로 등록하고, 별도 워커가 문서 처리와 다섯 단계를 실행한 뒤 결과를 저장한다. 기존 공통 구조 0.2와 문서 처리 모듈을 사용한다. 이 버전의 AI 단계는 모두 **고정 응답(stub)** 이며, 화면 연동과 실행·저장 흐름을 검증하기 위한 것이다.

## 실행

Python 3.11 이상에서 저장소 루트 기준으로 실행한다. 마이그레이션이 저장소에 있으므로 편집 가능 설치(`-e`)를 사용한다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[backend,test]'
python scripts/demo_backend.py
```

시연은 D01의 접수 → 회신 취합 → 제출 전을 순서대로 실행한다. 원문 한 개 업로드, 세 실행의 상태·단계 산출물 저장, 마지막 결과의 사람 수정까지 확인한다. 매번 별도 `artifacts/backend-demo/run-*/`에 DB와 산출물·`demo-report.json`이 남는다.

HTTP API를 사용할 때는 터미널을 두 개 연다.

```bash
# 터미널 1: API와 Swagger 문서 http://127.0.0.1:8000/docs
python -m optidocu.backend serve

# 터미널 2: DB에 쌓인 분석 작업을 처리하는 워커
python -m optidocu.backend worker
```

API·워커 시작 시 Alembic 변경 이력을 적용한다. 기본 DB는 `artifacts/backend/state.sqlite3`, 파일은 같은 폴더 아래에 저장한다. API가 꺼져도 queued 작업은 DB에 남는다. 워커는 다음 작업을 조건부 갱신으로 확보하고 처리하며, HTTP 요청의 백그라운드 함수에 작업 수명을 맡기지 않는다.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/runs \
  -H 'Content-Type: application/json' \
  -d '{"case_key":"D01","stage":"intake"}'

# 반환된 id로 조회
curl http://127.0.0.1:8000/api/v1/runs/RUN_ID
curl http://127.0.0.1:8000/api/v1/runs/RUN_ID/result
```

회신 취합 실행에는 성공한 접수 실행 ID, 제출 전 실행에는 성공한 회신 취합 실행 ID를 `previous_run_id`로 지정한다. 재실행은 새 실행을 생성한다.

## API

요청·성공 응답·오류 응답의 형식은 실행 서버의 `/docs`, `/openapi.json`에서 확인한다. [고정 OpenAPI 명세](openapi.json)는 기본 로컬 설정 기준이며, 토큰 설정 서버에서는 Bearer 인증 항목이 추가된다.

| 메서드·경로 | 기능 |
| --- | --- |
| `GET /health` | DB 연결 상태와 stub 모드 |
| `GET /api/v1/cases` | 실행 가능한 개발 사례·판단 시점 |
| `POST /api/v1/documents` | multipart `file` 업로드, ID·SHA256 반환 |
| `POST /api/v1/runs` | 개발 사례·시점으로 작업 등록, 202·queued 반환 |
| `GET /api/v1/runs/{id}` | 실행 상태·단계별 상태·해시·시각·오류 |
| `GET /api/v1/runs/{id}/result` | 성공한 원래 `PacketResult`와 결과 해시 |
| `GET /api/v1/runs/{id}/documents` | 해당 실행에 허용된 원문 목록 |
| `GET /api/v1/runs/{id}/documents/{document_id}` | 등록 시 고정한 원문 다운로드 |
| `GET /api/v1/runs/{id}/review` | 최신 사람 수정본과 revision |
| `PATCH /api/v1/runs/{id}/review` | 사람 수정본을 새 revision으로 저장 |

실행 요청은 `case_key`, `stage`, 선택적인 `previous_run_id`·`upload_ids`, `mode: "stub"`만 받는다. 임의 파일 경로나 평가 사례 E01–E16은 받지 않는다.

업로드는 기본 최대 10 MiB이다. 파일명은 표시용이며 저장 위치는 내용 해시로 정한다. `upload_ids`를 실행에 연결하려면 업로드 바이트가 선택한 개발 패킷의 허용 문서와 일치해야 한다. **임의 신규 RFQ를 업로드해 새 분석 사례로 만드는 기능은 이 버전의 범위에 포함하지 않는다.** 기존 계약의 사례·세계·시점 정의를 유지하기 위한 초기 입력 범위다.

사람 수정 요청 예:

```json
{"expected_revision":0,"draft_text":"검토한 응답 초안","notes":"확인할 항목"}
```

원래 단계 결과는 보존하고 사람 수정본만 따로 쌓는다. 오래된 revision으로 저장하면 409를 반환한다. 분석 실패·입력 오류 등은 `error.code`, `error.stage`, `error.message` 형식이며 내부 파일 경로나 예외 본문을 응답에 넣지 않는다.

## 데이터와 실행 기록

- `stage-input-index` → 중립 패킷·허용목록 → 등록부·업무 원문의 SHA256과 식별을 검증한다.
- 문서의 열람 가능 시각이 판단 시각보다 늦으면 거부한다. 명시적으로 허용된 과거 세계 문서는 유지하며, 효력 시각과 열람 시각을 구분한다.
- 입력·설정 스냅샷과 해시를 작업 등록 시 저장한다. 처리 전에 다시 대조하며 중간에 변경된 입력은 실패 처리한다.
- 원문 바이트는 내용 기반 저장소에 고정한다. 원문 다운로드는 이 사본을 사용하며 해당 실행에 연결된 문서 ID만 허용한다.
- 단계 산출물은 `runs/<run_id>/` 아래에 불변 파일로 저장한다. 원래 공통 구조의 계약·청크·원문 인용 검사도 적용한다.
- 실행의 `mode`, 상태, 시간, 실행 ID는 서비스 기록에 둔다. `PacketResult` 0.2의 필드를 임의로 늘리지 않는다.
- 평가 정답·작성 설명을 실행 입력으로 읽지 않는다. 고정 응답 성공은 모델 정확도 측정 결과가 아니다.

DB 테이블은 `documents`, `runs`, `run_documents`, `stage_executions`, `review_revisions`이다. 파일 바이트는 DB에 넣지 않고 경로·해시를 기록한다. 여러 문서의 바이트가 같아도 문서 식별은 별도로 유지한다.

## 실제 AI 단계 연결

`src/optidocu/pipeline/runner.py`의 `Stage(name, call)`을 사용한다. 함수는 `(PacketResult, ChunkSet) -> PacketResult`이며, `result.replace(...)`로 새 결과를 반환한다. 앞 단계의 결과나 청크 목록을 직접 수정하면 실행을 중단한다.

기본 순서는 `extraction → retrieval → assessment → draft → validation`이다. 각 단계의 시작·성공·실패 이벤트가 DB 기록과 연결된다. 단계 실패나 기록 실패 시 다음 단계를 호출하지 않는다. 연결 담당자는 문서 처리·검색·LLM의 실제 구현을 이 호출 형식에 맞춘다.

현재 서비스와 DB는 stub 모드만 허용한다. 실제 AI 실행을 서비스에 열 때는 단계 주입 설정과 모드 표시·DB 제약을 함께 갱신해야 한다. 임의 모듈 경로나 외부 실행 명령을 HTTP 요청으로 받지 않는다.

## 설정과 PostgreSQL

| 환경변수 | 기본값·의미 |
| --- | --- |
| `OPTIDOCU_REPOSITORY_ROOT` | 설치된 소스 저장소 루트 |
| `OPTIDOCU_STORAGE_ROOT` | `<repo>/artifacts/backend` |
| `OPTIDOCU_DATABASE_URL` | 저장 폴더의 SQLite 파일 URL |
| `OPTIDOCU_MAX_UPLOAD_BYTES` | 10485760 |
| `OPTIDOCU_API_TOKEN` | 설정하면 `/api/v1/` 요청에 `Authorization: Bearer ...` 필요 |

설정은 환경변수로 읽으며 `.env`를 자동 로드하지 않는다. API와 워커는 동일한 DB·저장 폴더·데이터셋을 사용해야 한다. PostgreSQL 사용 시 `pip install -e '.[backend,postgres]'`와 `postgresql+psycopg://...` URL을 지정한다.

`compose.yaml`에는 PostgreSQL·API·워커가 분리돼 있다. 처음 실행할 때 로컬용 암호를 설정한다. 아래처럼 16진수 암호를 사용하면 URL 특수문자 처리가 필요 없다.

```bash
export OPTIDOCU_POSTGRES_PASSWORD="$(openssl rand -hex 24)"
docker compose up --build
```

API 포트는 localhost에만 공개하고 DB 포트는 호스트에 공개하지 않는다. PostgreSQL에는 DB 트랜잭션 잠금, SQLite에는 파일 잠금을 적용하여 API·워커의 동시 마이그레이션을 직렬화한다. AWS 개발 서버의 배포·인증·상태 확인 절차는 [배포 안내](../deploy/aws/README.md), 팀원 개인 작업 환경은 [서버 작업 공간 안내](SERVER_WORKSPACE.md)를 따른다. 로컬 SQLite 테스트와 PostgreSQL 컨테이너 실동작은 구분해 확인한다.

워커가 중간에 종료되면 실행 중 상태를 자동 성공으로 바꾸거나 같은 ID로 재시도하지 않는다. 해당 워커가 종료된 것을 확인한 뒤 다음 명령으로 실패를 기록하고 API에서 새 실행을 요청한다.

```bash
python -m optidocu.backend recover RUN_ID
```

## 검증

기존 공통 구조·문서 처리 회귀 테스트를 포함하려면 전체 단위·통합 테스트를 실행한다.

```bash
python -m pytest -q tests/unit tests/integration
```

백엔드와 단계 실행기만 확인할 때는 다음 범위를 사용한다.

```bash
python -m pytest -q tests/unit/test_backend_*.py \
  tests/unit/test_pipeline_runner.py tests/integration/test_backend_api.py
```

새 DB 재생성, API·별도 워커·재접속, 세 판단 시점의 순서, 동시 워커 확보, 입력 변경·미래 문서·경로 탈출, 실패 이후 중단, 원문 범위, 사람 수정 충돌과 기존 산출물 보존을 확인한다. 실제 D01 시연은 `scripts/demo_backend.py`로 별도 실행한다.

### 2026-11-18 통합 검증

- Python 3.11.9의 별도 가상환경에서 `python -m pytest -q tests`를 실행해 **388개 테스트·17개 하위 검사**가 통과했다(49.82초). httpx를 사용하는 Starlette 테스트 클라이언트의 deprecation 경고 1건이 있었다.
- `python scripts/demo_backend.py`로 D01의 `intake`·`collection`·`pre_submission` 세 실행이 모두 `succeeded`인 것과 마지막 실행의 사람 수정본 `revision: 1`을 확인했다.
- 고정 `docs/openapi.json`을 현재 `create_app().openapi()`로 다시 생성하고 의미상 일치를 확인했다. 공통 구조의 `Evidence.effective_status`·`shared_with`와 설명을 반영했다.
- AWS 배포 shell 스크립트 3개의 `bash -n`과 Compose의 `config --quiet` 검사를 통과했다. 로컬 Docker 데몬이 없어 이미지 빌드·새 PostgreSQL 컨테이너 실행은 하지 않았다. 기존 AWS 배포는 변경하지 않았다.

이 검증은 고정 응답 실행·저장·계약 호환성 확인이며 실제 AI 정확도나 모델 성능평가 결과가 아니다.

### 과거 실행 기록

2026-11-17의 백엔드 개발 검증 기록은 신규 기능과 당시 공통 구조·문서 처리 회귀 테스트 226개 및 하위 검사 17개 통과다. 실제 D01 세 시점 실행과 저장된 결과의 API 조회 12건도 확인했다. 당시 테스트 클라이언트의 외부 의존성에서 deprecation 경고 1건이 발생했고, Docker 실서버와 TCP 포트 바인딩은 해당 검증 환경의 권한 제한으로 실행하지 못했다. **이 수치는 당시 실행 기록이며 현재 통합본의 테스트 수나 재실행 결과를 뜻하지 않는다.**

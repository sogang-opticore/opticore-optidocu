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
| `POST /api/v1/rfqs` | 신규 RFQ 접수. multipart `rfq`(본문 1개)·`attachments`(첨부 여러 개)와 고객·요청번호·수신 시각, 201 반환 |
| `GET /api/v1/rfqs` | 접수 목록(최신순, `limit` 1–200) |
| `GET /api/v1/rfqs/{id}` | 접수 상세: 파일 순서·역할·형식·해시 |
| `PATCH /api/v1/rfqs/{id}` | 접수의 회신 기한(`reply_due_at`)을 적거나 고치거나 비운다(`null`) |
| `GET /api/v1/rfqs/{id}/documents/{document_id}` | 해당 접수에 올린 원문 다운로드 |
| `GET /api/v1/rfqs/{id}/chunks` | 접수 파일의 조각·원본 위치(쪽·셀·줄)·파일 사이 관계·진단 |
| `GET /api/v1/rfqs/{id}/documents/{document_id}/rendered` | 조각 줄 범위가 가리키는 글: Markdown 원문 또는 PDF·Excel·Word·메일 변환본(`text/plain`) |
| `POST /api/v1/runs` | 개발 사례·시점으로 작업 등록, 202·queued 반환 |
| `GET /api/v1/runs/{id}` | 실행 상태·단계별 상태·해시·시각·오류 |
| `GET /api/v1/runs/{id}/result` | 성공한 원래 `PacketResult`와 결과 해시 |
| `GET /api/v1/runs/{id}/documents` | 해당 실행에 허용된 원문 목록 |
| `GET /api/v1/runs/{id}/documents/{document_id}` | 등록 시 고정한 원문 다운로드 |
| `GET /api/v1/runs/{id}/review` | 최신 사람 수정본과 revision |
| `PATCH /api/v1/runs/{id}/review` | 사람 수정본을 새 revision으로 저장 |

실행 요청은 `case_key`, `stage`, 선택적인 `previous_run_id`·`upload_ids`, `mode: "stub"`만 받는다. 임의 파일 경로나 평가 사례 E01–E16은 받지 않는다.

업로드는 기본 최대 10 MiB이다. 파일명은 표시용이며 저장 위치는 내용 해시로 정한다. `upload_ids`를 실행에 연결하려면 업로드 바이트가 선택한 개발 패킷의 허용 문서와 일치해야 한다. **임의 신규 RFQ를 업로드해 새 분석 사례로 만드는 기능은 이 버전의 범위에 포함하지 않는다.** 기존 계약의 사례·세계·시점 정의를 유지하기 위한 초기 입력 범위다. 신규 RFQ는 아래 접수 API로 저장만 할 수 있다.

### 신규 RFQ 접수

`POST /api/v1/rfqs`는 신규 RFQ를 **접수 기록으로만** 저장한다. `rfq`가 RFQ 본문(1번), `attachments`가 첨부이며 올린 순서대로 2번부터 번호가 붙는다. 접수로 분석 실행을 만들지 않고, 위 `upload_ids` 규칙도 바뀌지 않는다. 접수를 분석으로 잇는 일은 다형식 로더(1.1.3), 접수 시점의 입력 묶음 생성, 공통 구조의 사례·세계 ID 규칙 변경이 함께 필요하다.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/rfqs \
  -F 'rfq=@rfq.pdf' -F 'attachments=@spec.md' -F 'attachments=@drawing.svg' \
  -F 'customer=고객 B' -F 'customer_request_id=REQ-B-2026-0001' -F 'customer_request_rev=01' \
  -F 'received_at=2026-11-18T09:30:00+09:00'
```

- **형식:** 확장자와 내용 앞부분이 맞아야 저장한다. `.md`는 UTF-8 글, `.pdf`는 `%PDF-`로 시작, `.docx`는 Word 문서 zip 구조(`word/document.xml`), `.xlsx`는 통합 문서 zip 구조, `.svg`는 `<svg` 요소, `.eml`은 메일 머리글이 있어야 한다. 그 밖의 형식이나 맞지 않는 내용은 415다. 지원 형식 확정(T6) 전의 임시 목록이며 `src/optidocu/backend/formats.py` 한 곳에서 바꾼다. PDF·XLSX의 내용 읽기와 스캔 PDF 판별은 하지 않는다.
- **한 건 단위:** 파일 하나라도 거부되면 접수 전체를 저장하지 않는다. 오류 메시지는 「RFQ 본문」·「첨부 N」으로 위치를 알린다. 빈 파일과 같은 접수 안의 같은 내용은 400이다. 본문·첨부 사이에 경로를 제거한 이름이 대소문자와 유니코드 정규화를 거쳐 일치하면 400 `duplicate_filename`을 반환한다.
- **식별:** 접수 `id`(UUID)가 내부 요청 ID다. 고객이 적은 요청번호·개정은 `customer_request_id`·`customer_request_rev`에 원문 그대로 둔다(공통 구조 README의 T3-2 방침). 사람이 읽는 접수번호 형식은 아직 정하지 않았다.
- **수신 시각:** `received_at`은 시간대가 있어야 하고 현재보다 5분 넘게 늦을 수 없다. 비우면 업로드 시각이다. 응답은 다른 시각과 같이 UTC로 낸다. 이후 접수 판단 시각의 바탕이 된다.
- **회신 기한:** `reply_due_at`(선택)은 고객이 회신을 요청한 시각이다. 시간대가 있어야 하고 지난 시각도 받는다(늦은 접수). 응답은 UTC이며 없으면 `null`이다. 접수 뒤에는 `PATCH /api/v1/rfqs/{id}`에 `{"reply_due_at": "…"}` 또는 `{"reply_due_at": null}`을 보내 고친다(키를 빼면 422). 화면의 「기한이 가까운 것」과 D-day가 이 값을 쓴다. 마이그레이션 `0004_rfq_intake_reply_due`가 칸을 더하며 기존 접수는 `null`이다.
- **제한:** 파일마다 `OPTIDOCU_MAX_UPLOAD_BYTES`, 한 접수의 파일 수 `OPTIDOCU_MAX_INTAKE_FILES`, 전체 크기 `OPTIDOCU_MAX_INTAKE_BYTES`. 넘으면 400(파일 수) 또는 413(크기)이다.
- **원문:** 파일명은 경로 부분을 버린 표시용이다. 같은 바이트라도 접수마다 문서 식별을 따로 둔다. 원문 다운로드는 그 접수에 속한 문서만 `application/octet-stream`으로 낸다.

### 접수 파일의 조각과 원본 위치

`GET /api/v1/rfqs/{id}/chunks`는 접수의 파일마다 본문·표를 조각으로 나누고 원본 위치를 붙인다. 처리 규칙은 [문서 처리 안내](../src/optidocu/ingestion/README.md)의 「업로드 문서」 절이다.

- **조각:** 공통 구조 0.2의 `Chunk` 그대로다. Markdown은 원문 줄, PDF·Excel·Word는 Markdown 변환본의 줄을 `locator`로 갖고, 원본 위치는 `origins`에 있다 — PDF `{"kind":"page","page":1,"bbox":[x0,top,x1,bottom]}`, Excel `{"kind":"cells","sheet":"견적","cells":"A2:C2"}`, Word 문단 `{"kind":"paragraph","paragraph":12}`·표 행 `{"kind":"table","table":2,"row":3}`(Word는 쪽이 글꼴에 따라 달라져 본문에서 센 위치를 쓴다), Markdown `{"kind":"lines","lines":"L5"}`. 변환본은 `.../documents/{document_id}/rendered`로 본다.
- **문서 상태:** `processed`·`skipped`(SVG 도면)·`failed`(`unreadable` 손상·암호 PDF 등, `loader_unavailable` 로더 패키지 없음). 한 파일이 실패해도 나머지는 처리한다.
- **관계:** `link`(Markdown 링크)·`filename_mention`(파일 이름 언급)·`mentioned_not_uploaded`(이름은 적혔는데 접수에 없는 파일). 첨부의 `referenced`는 다른 파일이 그 첨부를 가리키는지다 — `false`면 본문에서 쓰임을 찾지 못한 첨부다.
- **진단:** 글 층이 없는 PDF 쪽, 계산값 없는 수식, 숨긴·빈 시트, 행 수 상한, 기존 분할 진단(긴 조각 등)을 원본 위치와 함께 남긴다.
- **보관:** 결과는 저장된 바이트와 로더 판(`loader_version`)만으로 정해지므로 `intakes/<id>/chunks-<판>.json`에 한 번 쓰고 다시 읽는다. 로더 패키지가 없어 실패한 결과는 보관하지 않는다.
- **범위 밖:** 스캔 PDF OCR, 이미지·차트, HWP, 도면(SVG) 글자 추출, 분석 실행 연결.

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

DB 테이블은 `documents`, `runs`, `run_documents`, `stage_executions`, `review_revisions`와 신규 RFQ 접수의 `rfq_intakes`, `rfq_intake_documents`(마이그레이션 `0002_rfq_intakes`)이다. 파일 바이트는 DB에 넣지 않고 경로·해시를 기록한다. 여러 문서의 바이트가 같아도 문서 식별은 별도로 유지한다.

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
| `OPTIDOCU_MAX_INTAKE_FILES` | 20 — 신규 RFQ 접수 한 건의 파일 수(본문 포함) |
| `OPTIDOCU_MAX_INTAKE_BYTES` | 52428800 — 신규 RFQ 접수 한 건의 전체 크기 |
| `OPTIDOCU_API_TOKEN` | 설정하면 `/api/v1/` 요청에 `Authorization: Bearer ...` 필요 |
| `OPTIDOCU_CORS_ORIGINS` | 비어 있음 — 다른 주소·포트의 화면을 허용할 출처 목록(쉼표 구분, 예: `http://localhost:5173`) |

설정은 환경변수로 읽으며 `.env`를 자동 로드하지 않는다. 로컬 화면 시연에서는 `scripts/dev_local.sh`가 `.env`를 명시적으로 읽어 환경변수로 넘긴다. API와 워커는 동일한 DB·저장 폴더·데이터셋을 사용해야 한다. PostgreSQL 사용 시 `pip install -e '.[backend,postgres]'`와 `postgresql+psycopg://...` URL을 지정한다.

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
  tests/unit/test_pipeline_runner.py tests/integration/test_backend_api.py tests/integration/test_rfq_intake_api.py \
  tests/integration/test_rfq_intake_chunks_api.py tests/unit/test_ingestion_convert.py tests/unit/test_ingestion_upload.py
```

새 DB 재생성, API·별도 워커·재접속, 세 판단 시점의 순서, 동시 워커 확보, 입력 변경·미래 문서·경로 탈출, 실패 이후 중단, 원문 범위, 사람 수정 충돌과 기존 산출물 보존을 확인한다. 신규 RFQ 접수는 형식·내용 불일치, 한 건 단위 거부, 크기·개수 제한, 수신 시각, 접수 범위 다운로드, 재시작 후 조회, 실행 미생성을 확인한다. 접수 파일의 조각은 PDF 표·문단·쪽 넘김의 원본 위치, Excel 셀 범위·병합·수식·숨김/빈 시트, Markdown 처리의 재사용, 파일 사이 관계, 손상 파일의 단독 실패, 변환본과 줄 범위의 일치, 보관 결과의 재사용을 확인한다. PDF·Excel 시험 파일은 시험 때 만든다(원본 형식 파일은 저장소에 두지 않는다). 실제 D01 시연은 `scripts/demo_backend.py`로 별도 실행한다.

### 2026-12-03 화면 연결 — 과거 이력 열람 · 회신 기한 · 한 줄 실행

- 과거 이력 열람 API 셋(`GET /api/v1/history/records` · `/cases/{case_id}` · `/document`)을 더했다. 이력 색인을 읽기만 하며 모델 · 임베딩을 부르지 않는다. 권한 · 열람 범위(기준 시각)는 질의응답과 같다. 상세는 [B 파이프라인](B_PIPELINE.md)의 「과거 이력 열람」.
- 접수에 회신 기한 `reply_due_at`을 더했다(접수 폼 칸 · `PATCH /api/v1/rfqs/{id}` · 마이그레이션 `0004_rfq_intake_reply_due`). 응답 `RfqIntakeResponse`에 같은 이름의 칸이 생겼다(없으면 `null`).
- 화면 셸 경로에 `/history`를 더했다(`OPTIDOCU_WEB_DIST`로 화면을 함께 내줄 때 새로 고침이 404가 되지 않게).
- `scripts/demo_up.sh` 한 줄로 화면과 API를 함께 띄운다(`compose.yaml` + `compose.demo.yaml`). `Dockerfile`은 다단계가 됐고 기본 대상(마지막 단계)은 지금까지와 같은 백엔드 이미지다. 화면을 든 이미지는 `--target demo`만 짓는다.
- 확인: 단위 · 통합 시험 전체, Docker 조합(PostgreSQL)에서 접수 → 요구 추출 → 배정 → 부서 회신 → 취합 → 최종 승인, 과거 이력 24건 · 사내 문서 69건 열람. LLM 단계는 키 없이 OpenAI 호환 가짜 서버(통합 시험과 같은 방식)로 확인했다.

### 2026-11-29 B 질의응답 검색 범위 세 갈래 · 검색 파라미터

- `POST /api/v1/qa/ask` 에 `scope`(`history` · `rfq` · `both`)를 더했다. 비우면 RFQ 가 없을 때 `history`, 있을 때 설정의
  `default_scope`(기본 `rfq`)다. `rfq` · `both` 에 `rfq_id` 가 없으면 422 `scope_requires_rfq`.
  **RFQ 를 고르고 `scope` 를 안 준 요청의 동작이 바뀐다** — 전에는 과거 이력에 고객 요구 인용을 섞어 찾았고, 이제는 그 RFQ 의
  원문에서만 찾는다(과거 이력까지 보려면 `both`).
- 응답에 `scope` · `scope_label` · `key_citation` · `retrieval`, 인용 · 찾은 자료에 `origin`(`current_rfq` | `history`)을 더했다.
  현재 RFQ 인용에는 `document_id` · `filename` · `chunk_id` · `origins` 가 있다. 있던 칸은 그대로다.
- `POST /api/v1/qa/retrieve`(검색만 · `params` 로 호출마다 검색 파라미터) · `GET /api/v1/qa/settings`(지금 서버 값)를 더했다.
  잘못된 `params` 는 422 `invalid_retrieval_settings`, 서버 설정 파일 · 환경 변수가 잘못됐으면 503 으로 같은 코드를 낸다.
- 검색 파라미터는 `configs/b-pipeline/retrieval.json` · 환경 변수 `OPTIDOCU_QA_<묶음>_<이름>` 으로 바꾼다. 과거 업무 이력의
  조각 수 기본값이 6 → 5 가 됐다(회의 값 · 5 · 3+3). 표와 바꾸는 법은 [B 파이프라인](B_PIPELINE.md) 「검색 파라미터」.
- 이력 색인에 조각 갈래(`piece` · 표 원자성용)와 문서 머리말의 번호(`codes` · 요청번호로 과거 사례를 부르는 질문용)를 함께
  남긴다. 검색 글(passage) · 임베딩 · 근거 ID 는 그대로라 옛 색인도 그대로 읽히고, **한 번 다시 등록하면**(`register-history` ·
  벡터는 다시 만들지 않는다) 두 가지가 듣는다. `HistoryIndex.records` · `named_cases` 를 더했고 `fusion` · `passages` 에
  `rrf_k` · `weights` · `cases` 인자가 생겼다(기본값은 지금까지의 값 — A3 · A4 의 결과는 바뀌지 않는다).
- 과거 업무 이력 검색기는 질문이 직접 부른 과거 사례(사례 번호 · 그 사례에만 나오는 요청번호) 안에서 먼저 찾는다
  (`history.case_focus`). 현재 RFQ 검색기는 문서 머리말 조각을 `rfq.header_chunks`(기본 0)개까지만 고른다.
- 팀 검색 평가 개발 150문항(`experiments/b-retrieval`)을 제품 검색기로 돌리는 `tools/product_hits.py` 를 더했다.
- 현재 RFQ 검색 조각의 벡터는 `OPTIDOCU_STORAGE_ROOT/b-qa-vectors.sqlite3` 에 저장한다(RFQ 마다 첫 질문에서만 임베딩).
- `docs/openapi.json`을 다시 생성했다. 경로 2개와 스키마 3개가 추가됐고 `Ask` · `QaAnswer` 에 칸이 늘었다.

### 2026-11-25 B 파이프라인 질의응답

- `POST /api/v1/qa/ask` · `GET /api/v1/qa/model`을 더했다(A 파이프라인과 같은 담당자 인증 · 회사/사업부 범위). 흐름 · 상태 · 편향 장치는 [B 파이프라인](B_PIPELINE.md).
- 이력 색인에 `HistoryIndex.passages`(과거 배정 · 회신 · 사내 문서 함께 · 드문 낱말 · BM25)를, 검색 모듈에 `bm25_scores`를 더했다. A3 · A4 의 `search` · `fusion` 결과는 바뀌지 않는다.
- 서버(Python 3.12.3)에서 `python -m pytest -q tests/unit tests/integration`이 **707개 통과·4개 건너뜀·17개 하위 검사**였다. A 가지의 680개에 B 단위 시험 24개 · 질의응답 HTTP 시험 3개를 더했다.
- 편향 자가 평가 묶음은 `experiments/qa-bias/`(자가 모델 실호출 · 회차별 점수). 10회차에서 13개 차원(검증용 질문 둘 포함)이 모두 합격선을 넘었다.
- `docs/openapi.json`을 다시 생성했다. 경로 2개와 스키마 3개가 추가됐고 기존 경로의 명세는 바뀌지 않았다.

### 2026-11-25 LLM 공급자 · 한글 로더 · 도면 미리보기 · 대응표 내보내기

- LLM 호출부를 `optidocu.llm`으로 옮겨 자가 모델(키 없음 · OpenAI 호환) · OpenAI 호환 외부 API · Anthropic · DeepSeek를 설정으로 고른다([LLM 공급자](LLM.md)). `DEEPSEEK_API_KEY`만 둔 기존 설정은 그대로 DeepSeek로 간다.
- 신규 RFQ 접수가 `.hwp` · `.hwpx`를 받는다. `IntakeFormat`에 `hwp` · `hwpx`를 더했고 `LOADER_VERSION`은 `upload-5`다. 기존 형식의 결과는 바뀌지 않았다.
- SVG 도면 미리보기 `GET /api/v1/rfqs/{id}/documents/{문서}/drawing` · `.../drawing.png`를 더했다. 그림은 접수 저장소에 원본 해시 · 그리기 도구 판 이름으로 한 번만 저장한다.
- A5 뒤 `POST .../a5/edit` · `GET .../a5/matrix` · `GET .../a5/export`를 더했다([A 파이프라인](A_PIPELINE.md)).
- Compose에 자가 모델 프로필 `local-llm`(Ollama `llm` · 모델 받기 `llm-pull`)을 더했다. 이미지는 `libcairo2`와 검색 런타임(`requirements-a-search.txt`)을 함께 설치한다.
- 서버(Python 3.12.3)에서 `python -m pytest -q tests/unit tests/integration`이 **680개 통과·4개 건너뜀·17개 하위 검사**였다. 기준 가지(`feature/web-frontend`)의 651개에 공급자 배선 9개 · 한글 로더 7개 · 도면 9개 · 한글/도면 HTTP 3개 · A1→A5→승인→내보내기 1개 · A2 비교의 입력 밖 ID 쌍 1개를 더했다.
- 키 없이 자가 모델(qwen2.5:3b)로 개발 RFQ D01(본문)의 A2 를 돌려 요구 13개를 추출했다(약 16분 · CPU). 처음에는 비교 응답의 입력 밖 ID 쌍 하나로 A2 전체가 멈춰, 그 쌍만 버리게 고쳤다. 이어서 돌린 A3 의 질문 묶음(고객 요구 12개를 한 번에)은 40분 상한(`OPTIDOCU_LLM_TIMEOUT=2400`)을 넘겨 멈췄다 — 이 서버 CPU 의 3B 모델로는 A3 이후를 실측하지 못했고, A3 ~ A5 는 가짜 OpenAI 호환 서버로 끝까지 도는 시험(`test_a_pipeline_end_to_end.py`)으로 확인했다.
- `docs/openapi.json`을 다시 생성했다. 경로 5개와 응답 스키마 5개가 추가됐고 기존 경로의 명세는 바뀌지 않았다(`IntakeFormat` 값 두 개 추가).

### 2026-11-23 Word(.docx) 로더

- 신규 RFQ 접수가 `.docx`를 받는다. 메일에 붙은 `.docx`도 접수 문서로 분리된다. 표준 라이브러리(zip·XML)로 읽어 새 패키지·서버 설치가 필요 없다.
- 제목 스타일은 Markdown 제목으로, 자동 번호·글머리표는 번호를 살린 목록 항목으로, 표는 Markdown 표로(가로·세로 병합 채움) 변환한다. 머리글·바닥글·각주는 읽지 않는다. 변경 추적은 지운 내용을 빼고 넣은 내용을 넣는다. 그림은 진단 `image_not_read`만 남긴다.
- 원본 위치 `origins.kind`에 `paragraph`·`table`을 더했다(`paragraph`, `table`, `row` 필드). `IntakeFormat`에 `docx`를 더했고 `LOADER_VERSION`은 `upload-4`다. 기존 형식의 결과는 바뀌지 않았다.
- 로컬(Python 3.13.7) `python -m pytest -q`가 **651개 통과·1개 xfail**이었다(Word 변환·형식 판별·HTTP 접수 시험 21개 추가). 시험용 Word 파일은 시험 때 만든다.
- `docs/openapi.json`을 다시 생성했다.

### 2026-11-22 화면용 조회·CORS 검증

- 화면 첫 진입에 필요한 조회 2개를 추가했다: 담당자 권한 `GET /api/v1/a-pipeline/me`, 담당자별 RFQ 목록 `GET /api/v1/a-pipeline/workflows`. 응답 형식은 [A 파이프라인 문서](A_PIPELINE.md#화면-첫-진입-내-권한과-작업-목록)에 있다. 단계별 명령과 RFQ별 조회는 바꾸지 않았다.
- `OPTIDOCU_CORS_ORIGINS`를 설정하면 그 출처의 화면에서 API를 호출할 수 있다. 비어 있으면 이전과 같이 CORS 헤더를 보내지 않는다.
- 로컬(Python 3.13.7)에서 `python -m pytest -q`가 **629개 통과·1개 xfail·17개 하위 검사**였다. 기준 브랜치의 625개에 권한 조회·목록 범위·CORS 시험 4개를 더했다. 서버에서는 아직 실행하지 않았다.
- `docs/openapi.json`을 다시 생성했다. 경로 2개와 응답 스키마 5개가 추가됐고 기존 경로·스키마는 바뀌지 않았다.
- 리뷰 반영(11/23): 조직 설정에 같은 회사·사업부가 두 번 있으면 `directory_invalid`(503)로 거부한다. 목록은 마지막 항목을, RFQ 조회는 첫 항목을 써서 권한이 엇갈릴 수 있었다. 회귀 시험을 더해 전체 **630개 통과·1개 xfail**이다.

### 2026-11-19 접수 파일 조각 검증

- 로컬(Python 3.13.7)과 개발 서버 개인 공간(Python 3.12.3) 모두 `python -m pytest -q tests`에서 **447개 테스트·17개 하위 검사**가 통과했다. 기존 426개에 변환·업로드 로더·조각 API 시험 21개를 더했다. 기존 문서 처리(1.1.2)·공통 구조 코드는 바꾸지 않았다.
- 서버 개인 공간에서 API를 `127.0.0.1:18200`·개인 PostgreSQL로 띄우고, 시험 때 만든 가상 PDF(2쪽, 선 그은 표)와 Excel을 HTTP로 접수했다. `GET /api/v1/rfqs/{id}/chunks`가 PDF 조각 5개(표 행 3개는 1쪽 상자, 문단은 1·2쪽)와 Excel 표 행 1개(`견적!A2:D2`), 첨부 언급(`filename_mention`)과 접수에 없는 도면 언급(`mentioned_not_uploaded`)을 돌려줬다.
- `docs/openapi.json`을 다시 생성했다. 조각·변환본 경로 2개와 응답 스키마가 추가됐고 기존 경로·스키마는 바뀌지 않았다.
- 실제 고객 PDF·스캔 PDF·복잡한 Excel 양식으로는 시험하지 않았다. 표 인식은 선을 그은 표를 기준으로 했다.

### 2026-11-19 신규 RFQ 접수 검증

- Python 3.13.7의 별도 가상환경에서 `python -m pytest -q tests`를 실행해 **426개 테스트·17개 하위 검사**가 통과했다(24.69초). 기존 388개에 접수 형식·DB·HTTP 시험 38개를 더했다. 기존과 같은 deprecation 경고 1건이 있었다.
- 마이그레이션 `0002_rfq_intakes`는 SQLite에서 반복 적용·모델 일치 시험을 통과했고 PostgreSQL용 DDL 컴파일 시험을 통과했다.
- 개발 서버의 개인 PostgreSQL 16 DB에서 0001 → 0002 적용, 반복 적용, 모델 일치를 확인했다. 그 DB에는 0001 테이블(모두 0행)이 있었으나 `alembic_version`이 비어 있어, 테이블이 0001과 같은지 대조한 뒤 `0001_backend`로 기록(stamp)하고 적용했다. 같은 DB로 접수 생성·조회·원문 다운로드·잘못된 첨부 거부(415)를 실행한 뒤 시험 데이터를 지웠다. 서버(Python 3.12.3)의 전체 테스트도 426개 통과했다.
- `docs/openapi.json`을 같은 방법으로 다시 생성했다. 접수 경로 3개와 응답 스키마가 추가됐고 기존 경로의 명세는 바뀌지 않았다.
- `python scripts/demo_backend.py`로 D01 세 시점 실행이 그대로 `succeeded`인 것을 확인했다.

### 2026-11-18 통합 검증

- Python 3.11.9의 별도 가상환경에서 `python -m pytest -q tests`를 실행해 **388개 테스트·17개 하위 검사**가 통과했다(49.82초). httpx를 사용하는 Starlette 테스트 클라이언트의 deprecation 경고 1건이 있었다.
- `python scripts/demo_backend.py`로 D01의 `intake`·`collection`·`pre_submission` 세 실행이 모두 `succeeded`인 것과 마지막 실행의 사람 수정본 `revision: 1`을 확인했다.
- 고정 `docs/openapi.json`을 현재 `create_app().openapi()`로 다시 생성하고 의미상 일치를 확인했다. 공통 구조의 `Evidence.effective_status`·`shared_with`와 설명을 반영했다.
- AWS 배포 shell 스크립트 3개의 `bash -n`과 Compose의 `config --quiet` 검사를 통과했다. 로컬 Docker 데몬이 없어 이미지 빌드·새 PostgreSQL 컨테이너 실행은 하지 않았다. 기존 AWS 배포는 변경하지 않았다.

이 검증은 고정 응답 실행·저장·계약 호환성 확인이며 실제 AI 정확도나 모델 성능평가 결과가 아니다.

### 과거 실행 기록

2026-11-17의 백엔드 개발 검증 기록은 신규 기능과 당시 공통 구조·문서 처리 회귀 테스트 226개 및 하위 검사 17개 통과다. 실제 D01 세 시점 실행과 저장된 결과의 API 조회 12건도 확인했다. 당시 테스트 클라이언트의 외부 의존성에서 deprecation 경고 1건이 발생했고, Docker 실서버와 TCP 포트 바인딩은 해당 검증 환경의 권한 제한으로 실행하지 못했다. **이 수치는 당시 실행 기록이며 현재 통합본의 테스트 수나 재실행 결과를 뜻하지 않는다.**

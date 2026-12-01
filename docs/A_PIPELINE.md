# 회사 이력 등록과 RFQ 검토

이력 등록과 검색은 서버 내에서 수행한다. 새 RFQ에서 요구를 추출하거나 배정을 제안하고, 부서 회신 초안을 만들거나 제출된 회신을 비교할 때 LLM을 호출한다. 키가 없으면 서버의 자가 모델, 키를 넣으면 그 외부 API다([LLM 공급자](LLM.md)). RFQ 주관 담당은 회사·사업부 설정에서 정한다.

## 실행 환경

저장소에서 사용하는 Python 환경에 백엔드·문서 변환 라이브러리와 로컬 검색 런타임을 설치한다.

```bash
python -m pip install -e '.[backend,formats]'
python -m pip install -r requirements-a-search.txt
```

| 환경 변수 | 용도 |
|---|---|
| `OPTIDOCU_STORAGE_ROOT` | 백엔드 저장소. 이력 등록 CLI와 API 프로세스가 같은 경로를 사용한다. |
| `OPTIDOCU_E5_DIR` | 다국어 E5-small의 양자화 ONNX 파일 `model_quantized.onnx`와 `tokenizer.json`이 있는 디렉터리. 최초 준비 후 임베딩과 BM25 검색은 오프라인에서 실행한다. |
| `OPTIDOCU_LLM_PROVIDER` · `_MODEL` · `_API_KEY` · `_BASE_URL` | 모델 공급자와 키. 모두 비우면 자가 모델(`OPTIDOCU_LOCAL_LLM_URL` · `OPTIDOCU_LOCAL_MODEL`, 기본 `qwen2.5:3b`), `DEEPSEEK_API_KEY`만 있으면 예전처럼 DeepSeek(`OPTIDOCU_CHAT_MODEL`, 기본 `deepseek-flash`). 표는 [LLM 공급자](LLM.md). |
| `OPTIDOCU_A_DIRECTORY` | 회사·사업부, 주관 담당, 부서별 담당자와 인증 토큰의 해시를 정의한 JSON 파일 경로. |
| `OPTIDOCU_API_TOKEN` | 기존 백엔드의 Bearer 토큰. 단계별 명령에는 개인별 인증 헤더도 필요하다. |

조직 설정 예시는 다음과 같다. 부서명은 각 회사에서 쓰는 명칭이다. `actor_tokens`의 키에는 실제 개인별 임의 토큰의 UTF-8 바이트에서 계산한 SHA-256 64자리 소문자 16진수 값을 넣는다. 요청 헤더에는 해시를 만들 때 사용한 토큰을 넣는다.

```json
{
  "scopes": [
    {
      "company": "예시기업", "division": "부품사업부", "owner": "owner-17",
      "departments": {"시험실": ["lab-4"], "구매": ["buyer-9"]}
    }
  ],
  "actor_tokens": {"<주관 담당 토큰 해시>": "owner-17", "<시험실 토큰 해시>": "lab-4", "<구매 토큰 해시>": "buyer-9"}
}
```

`scopes`에는 회사·사업부 조합마다 한 항목만 둔다. 같은 조합이 두 번 있으면 주관 담당·부서를 하나로 정할 수 없으므로 설정 전체를 거부하고 모든 A 파이프라인 요청이 503 `directory_invalid`로 응답한다.

여러 사람이 한 사업부를 공동 주관하려면 해당 범위의 `owners` 배열에 개인별 담당자 ID를 등록한다. 각 사람의 키 해시는 `actor_tokens`에서 그 사람의 ID에 연결한다. 공동 주관자는 같은 RFQ를 배정하거나 승인할 수 있으며 작업 이력에는 실제 요청자의 ID가 남는다. 부서 회신을 직접 제출할 사람은 해당 `departments` 목록에도 등록한다. 기존 단일 주관 설정인 `owner`도 지원한다.

## 회사 이력 등록

새 회사의 원문은 명세 파일과 상대 경로의 문서로 준비한다. 기존 RFQ 번호 형식이나 고정 부서 목록에 맞출 필요가 없다. `assignment`는 실제 배정 기록, `historical_reply`는 과거 확정 회신, `company_document`는 사내 기준 문서다.

```text
history/
  manifest.json
  archive/response-7.md
  standards/inspection.pdf
```

```json
{
  "documents": [
    {
      "source": "archive/response-7.md", "doc_id": "회신-7", "revision": "1",
      "kind": "historical_reply", "case_id": "지난견적-77", "department": "시험실",
      "available_at": "2026-03-01T09:00:00+09:00"
    },
    {
      "source": "standards/inspection.pdf", "doc_id": "검사기준", "revision": "B",
      "kind": "company_document", "scope_kind": "specific", "target": "MT-871",
      "available_at": "2026-04-01T09:00:00+09:00", "effective_from": "2026-04-01T09:00:00+09:00"
    }
  ]
}
```

```bash
python -m optidocu.a_pipeline register-history \
  --company 예시기업 --division 부품사업부 --manifest history/manifest.json
```

원문 등록은 Markdown, 텍스트를 추출할 수 있는 PDF, XLSX, EML 본문을 지원한다. 과거 배정·회신에는 `case_id`가 필요하다. `available_at`은 해당 자료를 업무에 사용할 수 있었던 시각이고, 날짜에는 시간대를 담는다. 회사 기준에는 효력 만료 시각 `effective_until`도 지정할 수 있다. 같은 회사·사업부에 동일 문서와 개정을 다시 등록하면 이번에 제공한 문서 조각으로 해당 개정을 대체한다. 원문 일부만 재등록하면 이전 조각이 빠지므로 그 개정 전체를 제공한다.

사내 기준을 등록할 때 적용 범위를 `scope_kind`에 기록한다. `company_wide`는 회사 전체에 적용됨을 확인한 운영 기준에만 지정한다. `specific`에는 원문에 명시된 적용 대상(`target`)을 함께 넣는다. 품번, 도면 개정, 사업장, 로트 등 원문 조건을 그대로 보존한다. 원문 파일 명세에서 범위를 생략하면 공식 머리말 또는 등록자가 명시한 `target`이 있는 문서는 `specific`, 나머지는 `unspecified`로 등록된다. A4가 지정 대상 기준을 이번 견적의 근거로 쓰려면 영문자와 숫자가 들어간 품번·규격 등 `target` 전체가 현재 RFQ의 관련 구간에 있어야 한다. A4는 그 구간과 사내 원문을 함께 인용한다. 범위가 없거나 대상을 대조하기 어려운 문서는 담당자가 적용 근거를 확인한다.

이미 조각과 출처를 보유했다면 `--manifest` 대신 `--records records.json`으로 배열을 읽는다. 각 레코드에 위 메타데이터와 원문 `text`, 위치 `locator`를 넣는다. 저장소의 검증용 자동차 RFQ 이력을 등록하려면 `--dataset-root datasets/automotive-rfq`를 사용한다. 이 모드는 고정된 출처 목록을 확인하며 해당 회사의 이력과 사내 자료를 읽는다. 기본 색인 파일은 `OPTIDOCU_STORAGE_ROOT/a-history.sqlite3`다. CLI에서 별도 실험용 인덱스를 만들 때는 `--index`로 경로를 지정한다. 결과 JSON의 `cases`, `documents`, `by_kind`, `embedded`로 등록 범위와 새로 임베딩한 조각 수를 확인할 수 있다.

## A1부터 A5까지 실행

`POST /api/v1/rfqs`로 본문 파일 `rfq`와 추가 파일 `attachments`를 multipart 업로드한다. A1은 EML, Markdown, PDF, XLSX, DOCX, HWP(한글 5.0), HWPX, SVG를 받는다. 기본 업로드 제한은 파일당 10 MiB, 접수당 20개·총 50 MiB다. PDF는 텍스트 레이어, SVG는 텍스트 요소를 읽는다. 한글 문서의 원본 위치는 Word와 같이 몇 번째 문단 · 몇 번째 표의 몇 번째 행이다(암호 · 배포용 문서는 `hwp_protected` 진단). 스캔 이미지나 기하 형상만 담긴 도면은 담당자가 원본을 검토해야 한다. SVG 도면은 `GET /api/v1/rfqs/{id}/documents/{문서}/drawing`(원본 SHA-256 · 크기 · 글자 노드 좌표)과 `.../drawing.png`(미리보기)로 연다. A1의 도면 글자 조각에는 노드 차례와 도면 좌표(`x` · `y`)가 붙고, 글자가 없는 도면 경고에는 미리보기 주소가 붙는다. 외부 파일 · DTD가 든 SVG는 그리지 않는다.

메일 안의 파일은 접수를 막지 않는다.
- **첨부 분리:** 지원 형식의 첨부는 별도 문서로 나눈다.
- **전달된 메일:** 첨부된 원래 메일(message/rfc822)은 `forwarded-<n>.eml` 문서가 되고, 그 안의 첨부도 같은 규칙으로 나눈다. 바깥 메일을 포함해 세 단계까지다.
- **분리하지 않는 파일:**
  - 대상: 서명 이미지 같은 미지원 형식, 빈 파일, 크기 초과, 다른 파일과 이름만 같은 파일, 접수 한도를 넘는 파일
  - 이런 파일이 있어도 접수 자체는 그대로 진행된다.
  - `GET /api/v1/rfqs/{id}/chunks`의 진단에 `attachment_not_registered`와 이유로 남는다.
- **중복 업로드:** 메일 첨부와 같은 바이트의 파일을 따로 함께 올리면 한 번만 등록한다.

A3 배정 검색과 A4 근거 검색은 질문 문장과 함께 **RFQ 원문에서 뽑은 품번·도면·규격·요청 번호**(`retrieval.identifiers`)를 별도 순위로 결합한다. 모델이 쓴 질문에 품번이 빠져도 같은 품목의 과거 사례와 기준이 위로 올라온다. 드문 번호(품번)가 흔한 번호(공통 규격)보다 무겁다. 날짜·행 번호(`L01`)·양식 번호(`B-03`)는 번호로 보지 않는다.

```bash
curl -fsS -H "Authorization: Bearer $OPTIDOCU_API_TOKEN" \
  -F 'rfq=@inbox/request.eml' -F 'attachments=@inbox/checklist.xlsx' "$API/api/v1/rfqs"
```

응답의 `id`를 아래 `RFQ_ID`로 사용한다. `API`는 실행 중인 서버 주소다. 주관 담당의 토큰으로 시작하고, 응답의 `revision`으로 다음 명령의 `expected_revision`을 채운다. 업로드된 PDF가 도면이면 최초 요청의 `drawing_ids`에 문서 ID를 지정한다.

```bash
workflow="$API/api/v1/rfqs/$RFQ_ID/a-pipeline"
curl -fsS -H "Authorization: Bearer $OPTIDOCU_API_TOKEN" -H "X-A-Actor-Key: $OWNER_TOKEN" \
  -H 'Content-Type: application/json' -d '{"company":"예시기업","division":"부품사업부"}' "$workflow"
```

| 명령 (워크플로 경로 뒤에 추가) | 실행자 | 주요 입력과 응답 |
|---|---|---|
| `POST /a2` | 주관 담당 | `requirements`에 고객 요구와 원문 인용을 저장한다. `response_required`가 참인 행이 고객 답변 항목이다. `source_requirement_ids`로 적용 조건을, `conflict_ids`로 상충 원문을 추적한다. |
| `POST /a3/propose` | 주관 담당 | 복수 과거 사례를 검색해 `questions`에 질문·부서를 제안한다. 질문의 `review_points`에는 안정적인 `point_id`, 관련 `requirement_id`, 분류 `kind`, `text`, 분류 이유 `reason`이 있다. |
| `POST /a3/confirm` | 주관 담당 | 모든 제안 질문을 `decisions`에 한 번씩 포함한다. 질문·배정 수정과 내부 항목 분류 및 항목별 담당 변경을 확정할 수 있다. |
| `POST /a4/draft` | 주관 담당 또는 배정된 부서 | `question_id`, `department`로 초안을 생성한다. 특정 항목이면 `point_id`를 추가한다. 반환된 초안의 `target_point_ids`를 확인한다. |
| `POST /a4/submit` | 배정된 부서 | 같은 질문·부서·항목 범위에 대해 `answer`를 제출한다. `status`는 `answered` 또는 `needs_clarification`, `evidence_ids`는 선택한 전체 출처 ID 목록이다. 초안의 `sources[].use_label`과 제출 기록의 `selected_sources[]`는 현재 RFQ 원문·적용 가능한 사내 기준을 ‘이번 회신의 근거’, 과거 회신·적용 미확인 자료를 ‘참고한 자료’로 표시한다. 이 표시는 출처의 용도를 나타내며 부서의 답변 확정 여부는 제출 상태에서 확인한다. 구버전 제출의 선택 출처는 ‘용도 미기록’으로 표시한다. 제출 기록의 `target_point_ids`는 서버가 저장한다. |
| `POST /a5` | 주관 담당 | `report.customer_items`에서 고객 요구별 상태와 공개할 근거 문장(`released_claims`)을, `report.review_points`에서 점검 항목별 담당자 응답 판정을 읽는다. |
| `POST /a5/requery` | 주관 담당 | 최신 A5 결과의 `requery_targets`에서 `question_id`, `point_id`, `department`를 선택하고 확인할 `message`를 지정한다. |
| `POST /a5/edit` | 주관 담당 | 결정 전 회신 초안을 `customer_draft`로 고쳐 저장한다(`report.owner_edit`). 부서 회신 · 원문에 없는 수치나 빠진 확인 문장은 `warnings`로 남고 저장은 막지 않는다. |
| `POST /a5/decision` | 주관 담당 | 중간 초안이면 `send_interim` 또는 `wait_for_replies`, 최종 검토 가능 상태이면 `approve_final`을 `decision`에 넣는다. 이 호출은 주관 담당의 선택을 기록한다. `approve_final`은 승인한 글(고친 글 우선)을 SHA-256과 함께 `report.final_reply`로 고정한다. 실제 고객 발송은 주관 담당의 별도 업무다. |
| `GET /a5/matrix` | 주관 담당 | 요구사항 대응표 — 고객 요구마다 원문 인용(파일 · 위치) · 담당 부서 · 부서 회신 · 고객 회신 문장 · 상태 · 남은 확인. |
| `GET /a5/export?format=xlsx\|docx` | 주관 담당 | 대응표와 회신 초안(승인 뒤에는 고정본)을 Excel · Word 파일로 내려받는다. |

### A2 항목별 검토 대기

`POST /a2`는 인용·분류·수량 검증을 통과한 후보를 병합하여 `requirements`에 저장한다. 검증에 걸린 후보는 같은 배치의 나머지 항목을 유지한 채 `warnings`의 `a2_pending_review` 항목으로 보존한다. 주관 담당 화면에 모델 제안, 사유, 제안 인용문과 확인 가능한 출처가 표시된다. A3는 검증된 요구를 배정하며, 대기 항목만 있으면 배정을 시작하지 않는다. 미해결 경고가 있는 A5 결과는 중간 회신 상태로 유지된다. 모델 통신 실패와 전체 응답 형식 오류는 호출 오류로 처리한다.

#### 원문 대기 판정

주관 담당자는 검토 화면에서 현재 RFQ의 원문과 판정 근거를 대조한 뒤 한 항목씩 처리한다. `POST /a2/review`는 `expected_revision`, 해당 조회 버전의 `warning_index`(0부터 시작), `decision`, `rationale`를 받는다. 주관자 조회의 `warnings[].review_options`에 가능한 판정과 원문 위치가 표시된다.

- `covered`는 `requirement_id`가 필요하다. 같은 출처의 인용, 원문 한 행 또는 구간 전체, 대기 후보의 문장이 모두 기존 회신 요구에 반영된 경우에 선택한다.
- `drawing_reference`는 독립 수치나 좌표만 있는 도면 구간에서 담당자가 고객 메일과 첨부까지 대조한 뒤 선택한다. 다른 검토 요청과의 연결이나 직접 지시가 확인되면 대기를 유지한다.
- 누락된 의무, 출처를 확인할 수 없는 후보, 스캔 판독 경고는 계속 열어 둔다. 새 의무를 추가하거나 수량·기한을 수정하는 작업은 이 명령으로 처리할 수 없다.

서버는 판정 대상과 근거를 다시 검사한다. 원래 경고·인용·담당자·사유·시각을 `a2_reviews`에 기록하고 해당 경고 한 건만 해소한다. 이전 A5 보고서는 이력에 남는다. A5를 다시 실행해 남은 원문 경고·미회신·상충을 확인하고, 준비된 회신은 담당자가 최종 승인한다. [확정 사양 및 실험 근거](A_PIPELINE_SPEC.md)

### 고객 요구와 내부 질문 확정

고객이 금형 검사에 필요한 시편 수량과 성적서 제공 가능 여부를 함께 물었다고 하자. A3는 한 질문 아래 수량(`Q001-P01`), 성적서(`Q001-P02`)를 각각 `customer`로 연결할 수 있다. 실제 ID와 질문 수는 응답에서 읽는다.

내부 확인이 특정 고객 답을 바꿀 수 있으면 `prerequisite`로 두고, 독립적인 준비 사항이면 `advisory`로 둔다. `prerequisite`가 미확정이면 연결된 고객 요구만 보류한다. 고객 원문에서 온 항목의 내용과 `customer` 분류는 보존한다. 각 항목의 기본 `responsible_departments`는 그 질문의 주관·협조 부서이며, 주관 담당이 그중 실제 확인이 필요한 부서를 선택할 수 있다.

한 질문만 제안된 경우 아래처럼 `POST /a3/confirm`을 보낸다. 세 번째 항목은 내부 질문이다.

```json
{
  "expected_revision": 2,
  "decisions": [{
    "question_id": "Q001",
    "primary_department": "시험실",
    "support_departments": ["구매"],
    "review_points": [
      {"point_id": "Q001-P01", "responsible_departments": ["시험실"]},
      {"point_id": "Q001-P02", "responsible_departments": ["시험실"]},
      {"point_id": "Q001-P03", "kind": "advisory", "reason": "구매처 연락 담당자는 검사 수량과 성적서 발행에 영향을 주지 않는다.", "responsible_departments": ["구매"]}
    ]
  }]
}
```

### 일부 회신 후 재질의

시험실이 위 두 고객 항목에 대해 `POST /a4/draft`로 부서 초안을 연 뒤, 현재 확인한 수량만 제출하는 예다.

```bash
curl -fsS -H "Authorization: Bearer $OPTIDOCU_API_TOKEN" -H "X-A-Actor-Key: $LAB_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":4,"question_id":"Q001","department":"시험실","answer":"초도 검사에는 시편 7개가 필요합니다."}' \
  "$workflow/a4/submit"
```

주관 담당이 최신 리비전으로 `POST /a5`를 실행한다. 수량이 확인되면 해당 고객 항목의 `released_claims`와 `customer_draft`에 수량을 기재한다. 답이 없는 성적서 항목은 중간 안내로 남기고 `requery_targets`에 시험실·`Q001-P02`가 표시된다. 한 번도 제출하지 않은 담당 부서는 `review_points[].missing_departments`에서 확인한다. 참고 항목에 대한 미회신은 독립적인 고객 답의 승인을 막지 않는다.

주관 담당은 성적서 대상에 대해서만 `POST /a5/requery`를 보낸다.

```json
{"expected_revision":6,"question_id":"Q001","point_id":"Q001-P02","department":"시험실","message":"이번 초도 검사 성적서를 제공할 수 있습니까?"}
```

시험실은 같은 `question_id`, `department`, `point_id`를 지정해 `POST /a4/draft`와 `POST /a4/submit`을 차례로 실행한다. 각 호출에 최신 `expected_revision`을 사용한다. 첫 제출의 수량은 계속 유효하고 새 제출 기록의 `target_point_ids`에는 `Q001-P02`만 남는다. 주관 담당이 `POST /a5`로 갱신된 초안을 확인한 뒤 `owner_options`에서 결정을 선택한다.

### 고객 원문이 상충할 때

메일과 첨부의 적용 조건이 엇갈리면 `customer_items[].status`가 `source_conflict`인 항목을 확인한다. `report.customer_clarifications`에는 영향을 받는 `affected_requirement_ids`, 상충한 `source_requirement_ids`, 양쪽 원문 인용 `citations`가 담긴다. 이 항목은 주관 담당이 어떤 원문이 유효한지 고객에게 확인할 대상이다. 부서가 같은 값으로 회신해도 원문 상충은 계속 보류되며, 독립적으로 검증된 다른 고객 항목은 중간 초안에 넣을 수 있다.

`GET`으로 워크플로 경로를 조회하면 주관 담당은 전체 상태를, 부서 담당자는 자신의 배정과 회신을 확인할 수 있다. 동일 명령을 같은 리비전에서 재전송하면 저장된 최신 상태를 돌려준다. 리비전 충돌이 발생하면 상태를 다시 조회한다.

## 화면 첫 진입: 내 권한과 작업 목록

두 조회는 RFQ 하나가 아니라 로그인한 담당자를 기준으로 한다. 인증 헤더는 단계별 명령과 같다(`Authorization`, `X-A-Actor-Key`).

| 조회 | 응답과 용도 |
|---|---|
| `GET /api/v1/a-pipeline/me` | `actor`와 `scopes[]`. 각 범위의 `company`, `division`, `is_owner`, `departments`, `my_departments`를 준다. 주관 담당의 `departments`는 그 사업부의 전체 부서명으로, A1 시작 폼과 A3 확정 폼의 선택지다. 부서 담당은 자기 부서만 받는다. 토큰 해시와 담당자 명단은 내보내지 않는다. 범위가 없는 담당자는 빈 목록을 받는다. |
| `GET /api/v1/a-pipeline/workflows` | 이 담당자의 RFQ 목록 `workflows[]`. 최근 변경 순이다. 주관 담당은 자기 사업부의 시작된 RFQ를 모두 받는다. 부서 담당은 자기 부서에 확정 배정된 질문이 있는 RFQ만 받는다. 각 행에는 `stage`, `revision`, `closed`(최종 승인 후 명령 불가), `pending_replies[]`가 있다. `pending_replies[]`는 아직 회신이 없는 확정 검토 항목으로 `question_id`, `point_id`, `kind`, `department`, `requery_open`을 담는다. 주관 담당은 모든 부서의 남은 항목을, 부서 담당은 자기 부서 것만 받는다. `report_status`·`owner_decision`은 주관 담당에게만 채워진다. |

`pending_replies`는 제출 기록의 `target_point_ids`로 회신 여부를 판정한다. 재질의로 다시 열린 항목은 `requery_open`이 참이다. 시작하지 않은 RFQ는 이 목록에 없으므로 `GET /api/v1/rfqs`의 접수 목록과 비교해 '검토 시작' 대상을 고른다.

화면을 API와 다른 주소·포트에서 띄우면 `OPTIDOCU_CORS_ORIGINS`에 화면 주소를 쉼표로 구분해 넣는다(예: `http://localhost:5173`). 설정하지 않으면 CORS 응답 헤더를 보내지 않는다. 인증은 쿠키가 아니라 헤더로 보내므로 자격 증명 쿠키는 허용하지 않는다.

## 화면 연동 시 배정 근거와 초안 인용 표시

워크플로 조회 경로는 `GET /api/v1/rfqs/{intake_id}/a-pipeline`이다. 기존 인증과 역할별 응답을 사용한다.

| 표시할 내용 | 응답에서 읽을 값 |
|---|---|
| 주관 담당자의 AI 배정 근거 | 각 `questions[]`에서 `evidence_ids` 순서대로 같은 질문의 `retrieved_cases[].evidence_id`를 찾아 `case_id`와 원문을 표시한다. 사례 수는 선택한 근거의 서로 다른 `case_id` 수다. 검색 후보 전체는 `retrieved_cases`에 별도로 들어 있다. |
| 담당자가 확정한 배정 | `status=confirmed`의 주관·협조 부서를 표시한다. 담당자가 부서를 바꿔도 기존 근거 ID는 AI 제안 당시의 근거다. 부서 담당자용 조회는 확정 질문만 반환하며 배정 이력 필드를 생략한다. |
| A4 초안 문장과 원문 | 같은 초안 안에서 `statements[].citations[].source_id`로 `sources[].source_id`를 찾아 `quote`와 `use_label`을 표시한다. 과거 자료는 제공된 `case_id`, `doc_id`, `revision`, `locator`를, 현재 RFQ는 `filename`, `origins`를 사용한다. |
| 제출자가 선택한 자료 | `submissions[].selected_sources`의 ID와 용도를 사용한다. 제출 출처는 문장별 인용과 별개다. 과거 제출에 표시되는 ‘용도 미기록’은 그대로 표시한다. |

기존 모의 예제에서 A3 검색 입력은 c1 사례의 두 문단과 c2 사례의 한 문단이다. AI가 선택한 근거는 e2와 e1이어서 표시 순서는 c2, c1이다. A4의 별도 예제에서는 hist:23을 따라가면 **참고한 자료 · case23 · 개정 B · L14**와 인용문 “12개를 검사했다.”를 표시할 수 있다. 과거 사례 ID와 위치만 있는 경우에는 인용문과 위치를 텍스트로 보여준다. 원본 열기 링크는 해당 문서를 조회할 수 있는 경로가 실제로 연결된 경우에만 제공한다.

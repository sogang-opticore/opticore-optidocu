# 회사 이력 등록과 RFQ 검토

이력 등록과 검색은 서버 내에서 수행한다. 새 RFQ에서 요구를 추출하거나 배정을 제안하고, 부서 회신 초안을 만들거나 제출된 회신을 비교할 때 DeepSeek를 호출한다. RFQ 주관 담당은 회사·사업부 설정에서 정한다.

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
| `DEEPSEEK_API_KEY`, `OPTIDOCU_CHAT_MODEL` | API 프로세스에 주입할 키와 모델 이름. 코드 기본 모델은 `deepseek-flash`다. |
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

`POST /api/v1/rfqs`로 본문 파일 `rfq`와 추가 파일 `attachments`를 multipart 업로드한다. A1은 EML, Markdown, PDF, XLSX, SVG를 받는다. 기본 업로드 제한은 파일당 10 MiB, 접수당 20개·총 50 MiB다. PDF는 텍스트 레이어, SVG는 텍스트 요소를 읽는다. 스캔 이미지나 기하 형상만 담긴 도면은 담당자가 원본을 검토해야 한다.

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

| 명령 (워크플로 경로 뒤에 추가) | 실행자 | JSON에 추가할 값과 결과 |
|---|---|---|
| `POST /a2` | 주관 담당 | 요구, 인용 원문·위치, 도면 관련 확인 사항을 확인한다. |
| `POST /a3/propose` | 주관 담당 | 검토 질문마다 과거 배정·회신을 검색해 배정안을 받는다. |
| `POST /a3/confirm` | 주관 담당 | `decisions` 배열에 각 `question_id`를 넣고 필요한 `question`, `primary_department`, `support_departments`를 수정한다. |
| `POST /a4/draft` | 주관 담당 또는 배정된 부서 | `question_id`, `department`를 지정한다. 고객 요구·사내 근거·과거 사례와 확인 질문을 검토한다. |
| `POST /a4/submit` | 배정된 부서 | 위 두 값과 담당자가 확인한 `answer`를 보낸다. `status`는 `answered` 또는 `needs_clarification`, `evidence_ids`는 담당자가 선택한 근거다. |
| `POST /a5` | 주관 담당 | 현재 제출된 회신을 취합한다. 미회신·상충·근거 미확정 항목은 내부 재질의 목록과 고객용 중간 안내에 남는다. |
| `POST /a5/decision` | 주관 담당 | 중간 회신이면 `send_interim` 또는 `wait_for_replies`, 전체 검토 완료면 `approve_final`을 `decision`에 넣는다. 고객 메일 전송은 별도 업무다. |
| `POST /a5/requery` | 주관 담당 | `question_id`, `department`, `message`로 재질의한다. 해당 부서의 초안 작성·제출 뒤 A5를 다시 실행한다. |

예를 들어 시험실 담당자는 다음처럼 자신의 인증 토큰으로 제출한다. 예시의 질문 ID·리비전·답변을 실제 확인한 값으로 바꾼다.

```bash
curl -fsS -H "Authorization: Bearer $OPTIDOCU_API_TOKEN" -H "X-A-Actor-Key: $LAB_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"expected_revision":5,"question_id":"Q-예시","department":"시험실","status":"needs_clarification","answer":"시료 수량을 확인한 뒤 시험 일정을 확정하겠습니다."}' \
  "$workflow/a4/submit"
```

`GET`으로 워크플로 경로를 조회하면 주관 담당은 전체 상태를, 부서 담당자는 자신의 배정과 회신을 확인할 수 있다. 동일 명령을 같은 리비전에서 재전송하면 저장된 최신 상태를 돌려준다. 리비전 충돌이 발생하면 상태를 다시 조회한다.

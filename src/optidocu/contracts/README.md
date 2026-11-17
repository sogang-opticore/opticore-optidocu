# 공통 구조(contracts) — 판 0.2

WBS 1.1.1 기본 개발의 코드다. 파이프라인의 모든 단계(문서 처리 · 요구 추출 · 검색 · 초안 생성 · 점검 · 평가)가 주고받는 데이터를 한 벌의 파이썬 모델(Pydantic v2)로 정하고, 파일이 그 모양에 맞는지 재는 형식 검사를 둔다. 정본은 모델이다 — JSON Schema(`schema/*.json`)는 모델에서 지은 생성물이다.

## 실행

저장소 뿌리에서(개발 환경 컨테이너면 `run.sh py -m optidocu.contracts …`).

```bash
python -m optidocu.contracts validate artifacts/chunks/D01-intake.json            # 조각 묶음(1.1.2 결과)
python -m optidocu.contracts validate artifacts/results/D01-intake.json \
    --chunks artifacts/chunks --root .                                           # 패킷 단위 결과 + 조각 묶음 대조 + 원문 대조
python -m optidocu.contracts schema            # schema/*.json 을 모델에서 다시 짓는다
python -m optidocu.contracts schema --check    # 쓰지 않고 지금 파일이 모델과 같은지만 본다
```

- `validate` 는 파일마다 `✓ 경로 — 종류 · 개수` 또는 `✘ 경로 — 틀린 곳 N` 과 그 아래 `칸의 자리: 까닭` 줄을 찍는다. 예: `requirements[0]: 요구 ID 'R02' 가 인용 글의 머리('R01')에 없다` · `drafts[2].claims[0]: 계산파생 주장에는 계산(calculation)이 있어야 한다`. 어떤 JSON 이 와도 예외로 멈추지 않고 이 꼴로 보고한다 — 맨 위가 객체인가(`(맨 위)`) → 판 번호 · 파일 종류(글자인가 · 아는 값인가) → 그 모델의 칸 차례로 잰다. 목록 · 객체가 든 `contract_type`(그 전에는 `TypeError`) · 너무 깊게 겹친 JSON(읽을 수 없음 · 종료 2) · `..` 로 저장소 밖을 가리키는 인용 경로(`--root` 가 열지 않는다)도 칸의 자리와 함께 보고한다(팀원 리뷰 2026-11-16 1.1.1 ④).
- 종료 코드 — `validate`: 0 모두 통과 · 1 형식이 틀린 파일이 있다 · 2 파일을 읽을 수 없다(없음 · JSON 아님) · 인자 오류. `schema`: 0 썼다(`--check` 면 같다) · 1 `--check` 에서 다르다.
- 검사는 세 겹이다. ① 모델 검증(판 번호 `contract_version` · 파일 종류 `contract_type` 을 보고 그 모델로 읽는다) ② `--chunks` — 패킷 단위 결과의 원문 인용이 같은 패킷의 조각 묶음에 있는 문서 · 조각인가(머리 칸 · 경로 · 지문 · 조각 ID · 효력 · 대상) — 근거 · 근거 대조의 **효력 판정(`in_effect`)은 근거가 적은 날짜가 아니라 문서 정보(`DocumentMeta`)의 효력 기간과 `as_of` 로 다시 잰다** ③ `--root` — 인용한 파일의 지문 · 줄 수 · 인용 글 · 요구 ID 의 자리가 저장소의 원문과 같은가 · 패킷 단위 결과는 **저장소의 패킷**(`manifests/packets/<사례>/<시점>.json`)과도 대조한다(머리 칸 · 지문 · 인용 문서가 패킷에 있는가 · 효력 판정 — 패킷의 효력 칸이 정본) · **조각 묶음은 조각 위치가 원문 범위(머리말 뒤 · 문서 끝 안)인지 재고, 같은 판의 로더(`optidocu.ingestion`)로 저장소의 패킷을 다시 지어 문서 정보 · 조각(검색용 글 · 종류 · 제목 경로 · 머리행 · 참조 · 효력) · 건너뜀 · 실패 · 진단을 견준다** — 조각의 `text` 는 표 머리행을 붙인 검색용 글이라 원문 줄과 글자로 견줄 수 없어서다(원문 인용은 `locator` 의 원문 줄 · `build.source_lines`). 다시 지을 때는 묶음에 적힌 문단 상한(`max_chars`)을 쓴다. 팀원 리뷰 1.1.1 ②: 문구를 바꾸고 위치 · ID 를 `L9999` 로 맞춘 조각이 그 전에는 지났다. 팀원 리뷰(2026-11-16) 1.1.1 ①: 근거의 기간을 비운 채 「효력 있음」을 주면 그 전에는 세 겹을 모두 지났다.

## 구조 그림

```mermaid
flowchart LR
    Packet[패킷 manifests/packets] --> Ingestion[ingestion 문서 처리]
    Ingestion --> ChunkSet[ChunkSet 조각 묶음]
    ChunkSet --> Req[requirements 요구 추출]
    ChunkSet --> Ret[retrieval 검색]
    Req --> PR[PacketResult]
    Ret --> PR
    PR --> Gen[generation 초안]
    Gen --> PR
    PR --> Val[validation 점검]
    Val --> PR
    PR --> Eval[evaluation 평가]
```

```text
ChunkSet(contract_type = chunk_set)               ← 1.1.2 · 패킷 하나의 문서 처리 결과
├─ documents[]  DocumentMeta(doc: DocRef, path, sha256, header …, available_at, effective_from/until)
├─ chunks[]     Chunk(chunk_id = <세계>/<문서>/<개정>#L13, doc, locator: LineSpan, kind, text(검색용 글) …)
├─ skipped[] · failures[] · diagnostics[](확인할 자리 · 비면 쓰지 않음) · max_chars(기본 800 이면 쓰지 않음)
PacketResult(contract_type = packet_result)       ← 1.1.1 · 패킷 하나의 요구사항 · 근거 · 초안 · 점검
├─ 머리: case_key · split · packet_id · packet_sha256 · world_id · request_id · request_rev · stage · as_of · chunk_set_sha256
├─ requirements[]  Requirement(requirement_id, id_form, text, source: SourceSpan, owner_function, importance, answer_due …)
├─ evidence[]      Evidence(evidence_id, requirement_id, shared_with, source: SourceSpan, score, rank, method, reason,
│                           효력 · effective_status · 대상, in_effect)
├─ drafts[]        Draft(requirement_id, review_status, text, claims[]: Claim, replies[]: FunctionReply,
│                        questions[]: Question, assumptions · exclusions · open_items[]: OpenItem, generation: Provenance)
└─ checks[]        CheckResult(requirement_id, draft_status, supported_status, findings[]: Finding,
                         evidence_checks[]: EvidenceCheck, checker: Provenance)
SourceSpan = DocRef + path + sha256 + LineSpan + literal(원문 그대로) + 겹치는 조각 ID 들
```

단계마다 앞에서부터 채운다 — 요구 추출이 `requirements`, 검색이 `evidence`, 초안 생성이 `drafts`, 점검이 `checks`. 뒤 칸이 비어 있어도 검사는 지나가고, 채운 만큼의 연결을 잰다.

### 요구 ↔ 근거 연결(팀원 리뷰 2026-11-16 1.1.1 ③)

- 결과에 요구가 있으면 근거마다 **주인 요구**(`requirement_id`)가 있어야 한다. 여러 요구가 같은 원문을 근거로 쓰면 주인 하나를 두고 나머지를 `shared_with` 에 밝힌다(공통 근거 — 회사 기준 · 공통 조건 등).
- 초안의 주장 · 부서 회신과 점검의 지적 · 근거 대조는 **자기 요구의 근거나 자기에게 공유된 근거만** 가리킨다. 다른 요구에 배정된 근거를 가리키면 형식 검사가 막는다.
- 형식 검사가 재는 것은 **연결**(어느 요구의 근거인가 · 결과 안에 있는가)까지다. 그 근거가 주장을 실제로 뒷받침하는가(주장 ↔ 근거 일치) · 승인 범위가 맞는가는 **업무 점검 단계**(`checks` 를 채우는 validation 단계 — `Finding` 「인용 불일치」 · 「근거 없는 확약」 · 「승인 불일치」)가 판단한다.
- 빈 결과(요구 · 근거가 아직 없는 중간 산출물)도 형식으로는 유효하다. 단계별 인수 기준(추출 뒤 요구가 없으면 사유 · 제출 전 필수 요구마다 답변이나 확인 항목)은 각 단계의 완료 조건으로 팀이 정한다(이 PR 밖 — PR 본문 「후속」).

## 파일

| 파일 | 하는 일 |
| --- | --- |
| `common.py` | 판 번호 · 어휘(검토 · 회신 상태 · 주장 종류 · 역할 · 요구 ID 꼴 · 지적 종류 …) · KST 시각 · ID 꼴 — 이름은 이 한 곳에만(Q6) |
| `documents.py` | 문서 참조 · 원문 위치 · 문서 정보 · 조각 · 건너뜀 · 실패 · 조각 묶음(1.1.2 가 쓴다) |
| `evidence.py` | 원문 인용(SourceSpan) · 근거(Evidence) |
| `requirements.py` | 요구사항(Requirement) — 요구 ID 의 세 꼴을 출처 글과 대조한다 |
| `drafts.py` | 계산 · 주장 · 질의 · 부서 회신 · 남은 것 · 생성 정보 · 초안 |
| `checks.py` | 지적 · 근거 대조 · 점검 결과 |
| `results.py` | 패킷 단위 결과(PacketResult) — 묶음 안의 연결 검사 · `replace()`(다시 검증하며 칸 바꾸기) |
| `validate.py` · `__main__.py` | 형식 검사(세 겹) · 명령 |
| `schema.py` · `schema/*.json` | JSON Schema 생성기와 생성 파일(손으로 고치지 않는다) |

## 칸

### 패킷 단위 결과 `PacketResult`

| 칸 | 뜻 |
| --- | --- |
| `contract_version` · `contract_type` | `"0.2"` · `"packet_result"` 고정 — 검사 명령이 파일 종류를 안다 |
| `dataset_version` · `packet_id` · `packet_sha256` · `world_id` · `request_id` · `request_rev` · `stage` · `as_of` | 패킷 머리 그대로. `packet_id` = `<사례>-<시점>` · `world_id` = `SCN-<사례>` 를 잰다(72패킷 모두 이 꼴) |
| `case_key` · `split` | 시점 색인의 사례 · 분할 — D 는 `development` · E 는 `evaluation` 이어야 한다 |
| `chunk_set_sha256` | 이 결과가 쓴 조각 묶음 파일의 지문(선택) — `--chunks` 대조 때 견준다 |
| `requirements` · `evidence` · `drafts` · `checks` | 아래 넷 |

### 요구사항 `Requirement`

| 칸 | 뜻 |
| --- | --- |
| `requirement_id` · `id_form` | 요구 ID 와 그 꼴(`numbered` R01 · `row_label` 표 행 이름 · `paragraph_line` REQ-P<줄>) |
| `request_id` · `request_rev` · `request_lines` | 요청 · 요청개정 · 요청행(L01 꼴) |
| `category` · `text` · `source` | 분야 · 요구 내용 · 원문 인용(SourceSpan) |
| `application_stage` · `answer_due` | 적용 단계 · 답변·제출기한(KST) |
| `owner_function` · `support_functions` | 주검토 · 함께 확인할 기능(A-SALES · A-ENG · A-QA · A-BUY · A-PLAN · A-MGR) |
| `importance` · `missing_info` | 필수 · 선택 · 누락 정보 |

### 근거 `Evidence` · 원문 인용 `SourceSpan`

| 칸 | 뜻 |
| --- | --- |
| `evidence_id` · `requirement_id` · `shared_with` | 근거 ID(패킷 안에서 하나) · 붙은 요구(주인) · 이 근거를 함께 쓰는 다른 요구(공통 근거를 밝힌다 · 주인이 있어야 하고 주인을 또 적지 않는다). 결과에 요구가 있으면 근거마다 주인 요구가 있어야 한다 |
| `source` = `doc` · `path` · `sha256` · `locator` · `literal` · `chunk_ids` | 문서 참조 · 경로 · 지문 · 줄 범위 · 원문 그대로의 글 · 그 범위와 겹치는 1.1.2 조각 ID **전부**. 비었으면 「조각이 없는 자리」(머리말 · 제목 · 표 머리행 · 구분 행 · 칸이 모두 빈 행 · SVG)라는 뜻 — 근거는 조각이 없어도 원문 줄로 확인할 수 있다. `--chunks` 는 조각이 있는 자리에서 비우거나 겹치는 조각을 빠뜨리면 막는다 |
| `score` · `rank` · `method` · `reason` | 검색 점수(유한한 수) · 순위(1부터) · 검색 방식 · 관련 이유 |
| `effective_from` · `effective_until` · `target` | 효력 시작 · 끝(끝은 포함하지 않는다) · 대상 — 패킷 · 머리말 값 그대로 |
| `effective_status` | 효력 기간의 뜻 — `stated` 기간을 적었다 · `unbounded` 기간 제한 없음 · `unknown` 미상(확인 필요). 비면 날짜로 정한다(날짜가 있으면 stated · 둘 다 없으면 unbounded). `stated` 는 날짜가 하나 이상, 나머지 둘은 날짜가 없어야 한다. 문서 정보 · 조각에도 같은 칸이 있다(비면 JSON 에 쓰지 않는다) |
| `in_effect` | 판단 시각에 효력이 있는가(판정한 단계만 채운다). 채우면 **바탕**(효력 날짜, 날짜가 없으면 `effective_status`)을 함께 적어야 하고 그 바탕 · `as_of` 와 맞아야 한다. 미상(`unknown`)이면 `False`(지금 적용 근거로 쓰지 않는다). 검사 명령은 문서 정보 · 패킷의 기간으로 다시 잰다 |

### 초안 `Draft`

| 칸 | 뜻 |
| --- | --- |
| `requirement_id` · `review_status` · `text` · `quote_lines` | 요구 · 검토 상태(확인 · 조건부 · 미확인 · 대응 불가 · 비적용) · 답변 · 관련 견적행 |
| `claims[]` = `claim_id` · `judgment` · `type` · `evidence_ids` · `calculation` · `uncertainty` · `alternative_question` | 문장별 근거 — 종류는 직접사실 · 계산파생 · 조건부 · 판단불가 · 근거 ID 하나 이상 · 계산파생이면 계산 · 판단불가면 불확실성이나 대신 물을 것 |
| `replies[]` = `function` · `reply_status` · `review_status` · `evidence_ids` · `note` | 부서 회신 — 받았는가(회신 · 부분회신 · 미회신 · 미요청)와 그 판단(검토 상태)을 따로. 회신이 없으면 판단을 채우지 않는다 |
| `questions[]` = `question_id` · `to` · `question` · `impact` · `due` · `claim_ids` | 추가 질의 |
| `assumptions` · `exclusions` · `open_items[]` | 전제 · 제외범위 · 남은 것(`reason` · `action` · `owner` · `due` · `state`) |
| `generation` = `method` · `model` · `prompt_id` · `prompt_version` · `settings` · `produced_at` | 생성 정보 — `llm` 이면 모델 이름이 있어야 한다(그 밖 `fixed` 고정 응답 · `rule` · `human`) |

검토 상태별로 갖춰야 할 것(운영 기준 「허용되는 응답」): 미확인 말고는 주장이 하나 이상 · 조건부는 전제나 조건부 주장 · 미확인은 질의나 남은 것.

### 점검 결과 `CheckResult`

| 칸 | 뜻 |
| --- | --- |
| `requirement_id` · `draft_status` · `supported_status` | 요구 · 초안이 적은 상태(초안과 같아야 한다) · 근거가 뒷받침하는 상태 |
| `findings[]` = `finding_id` · `kind` · `message` · `claim_ids` · `evidence_ids` · `function` · `action` | 지적 — 종류 열넷(미응답 · 모호 응답 · 상충 회신 · 미회신 담당 · 미해결 질의 · 폐기 근거 · 만료 근거 · 다른 대상 근거 · 개정 불일치 · 승인 불일치 · 인용 불일치 · 필요한 승인 · 근거 없는 확약 · 위험 문구) · 「미회신 담당」은 담당 기능이 있어야 한다 |
| `evidence_checks[]` = `evidence_id` · `in_packet` · `literal_matches` · `in_effect` · `target_matches` · `note` | 근거 대조 — 모르면 비운다 |
| `checker` | 점검한 쪽의 생성 정보 |

초안이 없는 요구를 점검하면 「미응답」 지적이 있어야 하고 초안 상태는 비운다.

## 칸의 근거

칸은 지어내지 않고 데이터와 팀 문서에서 뽑았다. 경로는 저장소 뿌리 기준 · 줄은 공유판 `AUTO-RFQ-2026-11-05-r1`.

| 칸 · 어휘 | 근거(파일:줄) | 실측 |
| --- | --- | --- |
| 패킷 머리(`packet_id` · `world_id` · `request_rev` · `as_of`) | `datasets/automotive-rfq/manifests/packets/D01/intake.json:2-8` | 72패킷 모두 `packet_id` = 사례-시점 · `world_id` = SCN-사례 · 다른 세계는 `HIST-A-2025` 하나 |
| `case_key` · `split` | `datasets/automotive-rfq/manifests/stage-input-index.json:8-9` · `evaluation/D01/intake/answer-rubric.json:2-3` | 72상태 · D = development 24 · E = evaluation 48 |
| 시각은 `+09:00` 만 | `datasets/automotive-rfq/manifests/schemas/input-allowlist.schema.json:48` | (0.1 의 결정 Q5) |
| 효력 끝은 포함하지 않는다 | `datasets/automotive-rfq/histories/H07/H07-BUY.md:10` 「효력 종료(미포함)」 | 머리말 칸 이름 「효력 종료(미포함)」 259편 |
| 원문 인용(`SourceSpan`) = 근거답안 근거 7칸 | `evaluation/D01/intake/answer-rubric.json:18-24`(path · doc_id · revision · sha256 · line_start · line_end · literal) | 근거답안 72세트의 근거 19,248건이 모두 이 7칸 · `literal` 은 그 줄들(줄바꿈으로 이은 것)과 같다 18,937 · 그 안의 부분 글 311 · 어긋남 0 |
| 요구 ID 세 꼴(T3) | `rfqs/D01/requirements-schedule.md:14-16`(요구번호 표) · `rfqs/D07/REQ-B-2025-9004-SPEC.md:11`(`R01:` 줄 머리) · `rfqs/E01/requirements.md:12-14` · `rfqs/E05/requirements.md:14`(표 행 이름) · `rfqs/E01/requirements.md:10`(번호 없는 문단) | 근거답안 72세트의 `requirement_id` 357개 — R01–R07 303(표 첫 칸 273 · 줄 머리 `R01:` 30) · 표 행 이름 24 · `REQ-P<줄>` · `REQ-<줄>` 30(숫자 = 그 문단의 줄 번호 30/30). D 24세트는 모두 R 꼴(138) |
| 요구 칸(`text` · `source` · `application_stage` · `answer_due` · `request_lines`) | `rfqs/D02/response-form.md:44`(고객 응답양식 「고객 요구」 표 머리) · `rfqs/E01/requirements.md:12`(요청행 L01 · L02) | — |
| `owner_function` · `support_functions` · 역할 ID | `datasets/automotive-rfq/company-a/operating-rules.md:10-17`(역할 표) · `:27-33`(주검토 · 함께 확인할 기능) · `docs/REQUIREMENTS.md:33`(REQ-02 「담당 기능」) | 역할 여섯 |
| `importance` 필수 · 선택 | `evaluation/D01/intake/answer-rubric.json:1294-1296`(rubric 항목 · importance) | 채점 후보 525 — 필수 445 · 선택 80 |
| `missing_info` | `docs/REQUIREMENTS.md:33`(REQ-02 「누락 정보」) | — |
| 근거 `score` · `rank` · `method` · `reason` · 효력 · 대상 | `docs/REQUIREMENTS.md:34`(REQ-03 「위치와 관련 이유」 · 「시점·승인 범위가 맞지 않는 근거는 구분」) · `docs/ARCHITECTURE.md:85-89`(식별 · 적용 대상 · 업무 시각 · 원문 위치) · 0.1 의 Q4(효력 · 대상을 조각에 싣는다) | — |
| 검토 상태 다섯(T11) | `datasets/automotive-rfq/company-a/operating-rules.md:41-47`(상태 · 의미 · 허용되는 응답) · `:49`(정보 부족은 대응 불가가 아니다) | — |
| 회신 상태 넷(T11) | `histories/D01/collection.md:13-17`(「회신·상태」 칸: 조건부 · 부분회신 · 미확인) · `histories/D07/REQ-B-2025-9004-CONSOL.md:13-20`(「접수상태」 칸: 회신 · 부분회신 · 미요청) · `histories/D01/review-request.md:17`(「답변이 없으면 미회신으로 취합」) | 데이터의 한 칸이 회신 여부와 판단을 섞어 적는다 → 공통 구조는 두 칸으로 가른다 |
| 주장(`claim_id` · `judgment` · `type` · `calculation` · `uncertainty` · `alternative_question`) | `evaluation/D01/intake/answer-rubric.json:11-29` · 계산 `:129-143`(formula · inputs · result · unit · rounding_policy) | 주장 1,896 — 종류 넷(직접사실 725 · 계산파생 604 · 조건부 451 · 판단불가 116) · 근거 없는 주장 0 · 계산 없는 계산파생 0 · 판단불가는 모두 불확실성이나 대신 물을 것이 있다 · `alternative_question` 이 계산 꼴인 것 10 |
| 질의(`question_id` · `to` · `question` · `impact` · `due`) | `evaluation/D01/intake/answer-rubric.json:1202-1212` | 질의 칸 이름이 사례마다 다르다(to · owner · related_claims · linked_claim …) — 공통 구조는 여섯 칸으로 모은다 |
| 초안 글 · 요구와 주장의 연결 | `evaluation/D01/intake/answer-rubric.json:2744-2759`(requirement_response_links · accepted_answer_scope) · `docs/REQUIREMENTS.md:36`(REQ-04 대응표 · 문장별 근거 · 전제 · 제외범위 · 미합의) | 연결 357 · 빈 주장 목록 0 |
| 부서 회신 · 미회신 담당 · 질의 | `docs/REQUIREMENTS.md:35`(REQ-09) · `docs/ARCHITECTURE.md:57` | — |
| `quote_lines` · `open_items`(사유 · 필요 조치 · 담당 · 기한 · 처리상태) | `rfqs/D02/response-form.md:51`(「A 답변」 표) · `:58`(「미해결 항목과 후속조치」 표) | — |
| 생성 정보(`generation`) | `docs/EVALUATION.md:61`(생성 결과에 데이터셋 · 프롬프트 · 모델 · 실행 설정 · 제공 근거를 연결) | — |
| 지적 종류 열넷 | `docs/REQUIREMENTS.md:37`(REQ-05 미응답 · 모호 응답 · 상충하는 회신 · 폐기 · 만료 · 다른 대상의 근거 · 필요한 승인 · 근거 없는 확약) · `:35`(REQ-09 미회신 담당) · `docs/ARCHITECTURE.md:70`(미해결 질의 · 개정 · 승인 · 인용의 불일치 · 위험 문구) | — |
| 근거 대조(`evidence_checks`) · 「인용은 받은 근거 안에서」 | `docs/ARCHITECTURE.md:57` · `docs/EVALUATION.md:61`(근거 표기율과 근거 타당성은 따로) | — |

## 결정

0.1(1.1.2 PR)의 Q1–Q7 을 이어 받고, 1.1.1 이 맡은 두 가지(T3 · T11)를 이번 판에서 정했다. 바꾸면 이 절 · 모델 · 「칸의 근거」를 같이 고친다.

| 번호 | 결정 | 근거 |
| --- | --- | --- |
| Q1 칸 이름 | 영어 snake_case · 데이터에 같은 뜻의 칸 이름이 있으면 그 이름(`judgment` · `type` · `literal` · `uncertainty` · `alternative_question` · `importance`) | 근거답안 → 공통 구조가 1:1 로 옮겨져 평가 단계가 쉽게 견준다 |
| Q2 문서 참조 | `DocRef` 세 칸 객체 그대로 · 원문 인용은 `DocRef` + 경로 + 지문 + 줄 범위 + 원문 글 | 근거답안의 근거 7칸이 이 모양이다(세계는 패킷에서 찾는다) |
| Q3 원문 위치 | `LineSpan`(`kind: lines`) 그대로 — 근거 · 요구의 출처도 같은 줄 범위 · PDF 쪽 · 시트 셀은 1.1.3 이 같은 자리에 더한다 | 근거답안의 위치가 모두 줄 범위다 |
| Q4 효력 · 대상 | 근거에도 싣는다 · 판단 시각의 효력 판정(`in_effect`)은 칸 하나로 · 끝은 포함하지 않는다 · **날짜가 없을 때 「기간 제한 없음」(`unbounded`)과 「미상」(`unknown`)을 `effective_status` 로 가른다** — 비면 패킷 규격대로 null = 별도 효력 기간 없음 · 미상은 언제나 밝혀 적고 「효력 있음」이 될 수 없다 · 판정을 적으면 바탕을 함께 적는다 · 검사는 근거가 아니라 문서 정보 · 패킷의 기간으로 다시 잰다(리뷰 반영 2026-11-16) | 「효력 종료(미포함)」 · 판단 시각 전에 끝난 문서가 패킷마다 남는다 · 공유판의 날짜 없는 문서 821개는 머리말이 「별도 날짜 없음」 · 「별도 기간 없음」 · 「본문 대상」 등이라 제한 없음이다(미상인 문서 0) · 날짜가 비면 모두 미상으로 보면 회사 기준 · 도면 같은 기간 없는 문서가 모두 확인 대상이 되고, `in_effect` 를 세 값으로 바꾸면 이 칸을 쓰는 모든 단계가 함께 바뀐다 |
| Q5 시각 | `+09:00` 만(0.1 그대로) · 질의 기한 · 답변 기한 · 생성 시각 모두 | 허용목록 규격 |
| Q6 어휘 · 요구 ID | 모든 어휘를 `common.py` 한 곳에 · 데이터 · 팀 문서 표기 그대로(한글 상태는 한글로) | 이름이 두 곳에 있으면 갈린다 |
| Q7 판 번호 | 0.1 → **0.2**(칸을 더했고 묶음에 `contract_type` 을 더했다) · 절차는 아래 「판 바꾸기」 · 팀원 리뷰 반영(2026-11-16 · PR #5 가 22:00 에 병합된 뒤 같은 가지에 덧붙인 보완 커밋)은 **판을 0.2 그대로 두었다** — 더한 칸 넷(`ChunkSet.diagnostics` · `ChunkSet.max_chars` · `effective_status`(문서 정보 · 조각 · 근거) · `Evidence.shared_with`)은 모두 기본값이 있는 선택 칸이라 옛 0.2 파일은 그대로 읽히고, 조각 묶음의 새 칸은 비었거나 기본값이면 JSON 에 쓰지 않아 영향 없는 패킷은 그 전과 바이트가 같다. 규칙은 셋이 엄해졌다(효력 판정의 바탕 · 근거의 주인 요구 · `chunk_ids` 는 겹치는 조각 전부) — 아직 패킷 단위 결과를 내는 단계가 없어 영향받는 파일은 없다. 위 「판 바꾸기」 규칙대로 0.3 으로 올릴지는 이 PR 리뷰에서 쓰는 담당 전원이 정한다(올리면 `CONTRACT_VERSION` · 스키마 · 조각 묶음 72개가 함께 바뀐다) | 공통 구조 변경은 쓰는 담당 전원 합의(WBS 사전 제약) |
| T3 요구 ID | RFQ 가 준 이름을 그대로 쓴다 — 요구번호(R01) · 표 행 이름(ALT-DQ · 품번/도면) · 둘 다 없으면 `REQ-P<문단 줄 번호>` · 꼴(`id_form`)을 함께 적고, 출처 글의 머리(표 첫 칸 · 줄 머리 `R01:`)나 줄 번호와 맞는지 잰다 · 요청 안에서 하나(`key` = `<요청>/<요청개정>#<요구 ID>`) | 근거답안 357개 실측(위 표) |
| T3-2 외부 RFQ 의 ID(방침 — 구현은 1.1.3 이후) | ① 사례 · 패킷 ID 꼴(`case_key` = `[DE]\d{2}` · `packet_id` = `<사례>-<시점>` · `world_id` = `SCN-<사례>`)은 **공유 데이터셋 전용** 규칙이다. 업로드 등 외부 RFQ 는 접수 단계가 **내부 요청 ID** 를 따로 매기고 고객이 적은 요청번호 · 개정은 원문 값으로 따로 둔다(꼴 · 칸 이름은 1.1.3 다형식 로더 · 1.3.x 접수와 함께 판을 올려 정한다). ② 요구 ID 는 지금처럼 고객 표기(`R01`)를 그대로 쓰되 **한 요청 안에서 하나**다 — 서로 다른 첨부 · 시트 · 품목에 같은 `R01` 이 나오면 지금(0.2)은 검사가 「겹친 요구 ID」로 막는다(조용히 하나를 버리지 않는다). 다형식에서는 내부 요구 ID(문서 · 품목으로 가른 것)와 고객 표기 번호 · 품목 · 적용 범위 · 개정 · 원문 위치를 따로 둔다. ③ 번호 없는 요구의 `REQ-P<줄>` 은 (문서 키, 줄)에 묶인다 — 문서가 고쳐지면 지문이 다른 새 개정(새 문서 키)이므로, 개정 사이 요구의 대응 이력은 요구 추출(1.1.4)이 이전 결과와 이어 남긴다 | 팀원 리뷰 1.1.1 ④ · 지금 데이터(Markdown 72패킷)에는 외부 RFQ · 겹치는 `R01` 이 없어 구현하면 시험할 입력이 없다 — 방침을 먼저 계약 문서에 적고, 구현은 그 입력이 들어오는 1.1.3 이후 |
| T11 상태 어휘 | 검토 상태 = 운영 기준 다섯 · 회신 상태 = 회신 · 부분회신 · 미회신 · 미요청 — 두 칸으로 가른다 · 문서 상태(머리말 「상태」 발행 · 초안 · 검토중 …)는 1.1.2 처럼 원문 그대로 두고 열거형으로 묶지 않는다 | 운영 기준 표 · 취합 문서 실측 · 머리말 「상태」 · 「문서상태」 값은 서로 다른 것이 32가지인 자유 글이다 |
| 초안의 상태 규칙 | 운영 기준 「허용되는 응답」 칸을 검증으로 — 확인 · 대응 불가 · 비적용은 주장 하나 이상 · 조건부는 전제 · 미확인은 질의나 남은 것 | 근거 없이 「확인」이나 「대응 불가」로 끝나는 초안을 막는다 |
| 평가 자료 | 시험은 개발용 D01–D08 의 근거답안만 옮긴다(`tests/unit/rubric_convert.py` · E 는 열지 않는다) · 제품 코드(`src/`)는 근거답안을 읽지 않는다 | 평가 계획 3절 · T1(평가 자료를 누가 언제 여는가)이 정해지면 다시 본다 |

## 판 바꾸기(Q7)

1. 바꿀 칸과 까닭을 PR 본문에 적는다(쓰는 단계 · 담당을 함께) — 판 번호는 바꾸는 PR 에서 올린다(`common.py` 의 `CONTRACT_VERSION` · `ContractVersion`).
2. 모델과 「칸의 근거」 · 「결정」 표를 고치고, `python -m optidocu.contracts schema` 로 `schema/*.json` 을 다시 짓는다(손으로 고치지 않는다 — 테스트가 `--check` 로 잰다).
3. 그 구조를 내는 단계를 함께 고친다 — 1.1.2 는 `ingestion/to_contract.py` 한 곳. 그리고 `python -m optidocu.ingestion --all` 로 조각 묶음을 다시 짓는다(옛 판 파일은 검사에서 `contract_version` 오류로 막힌다).
4. 테스트(`tests/unit/test_contracts_*.py`)를 고치고 `python -m pytest -q tests/unit` 를 통과시킨다.
5. 쓰는 담당 전원이 PR 리뷰로 확인한 뒤 한 번에 병합한다 — 옛 판을 함께 받는 기간을 두지 않는다(판이 다르면 검사가 막는다).

## 다른 단계가 쓰는 법

```python
from optidocu.contracts import ChunkSet, PacketResult, Requirement, Evidence, Draft
from optidocu.contracts.validate import check_file

chunks = ChunkSet.model_validate_json(open("artifacts/chunks/D01-intake.json", encoding="utf-8").read())
result = PacketResult(dataset_version=chunks.dataset_version, case_key="D01", split="development",
                      packet_id=chunks.packet_id, packet_sha256=chunks.packet_sha256, world_id=chunks.world_id,
                      request_id=chunks.request_id, request_rev=chunks.request_rev, stage=chunks.stage, as_of=chunks.as_of)
result = result.replace(requirements=[...])   # 요구 추출 — 칸을 바꿀 때마다 다시 검증한다
result = result.replace(evidence=[...])       # 검색 — 근거 ID · 점수 · 순위 · 효력
result = result.replace(drafts=[...])         # 초안 — 주장은 evidence_id 로 근거를 가리킨다
open("artifacts/results/D01-intake.json", "w", encoding="utf-8").write(result.model_dump_json(indent=1))
assert check_file("artifacts/results/D01-intake.json", chunks="artifacts/chunks", root=".").ok
```

- 결과 파일은 `artifacts/`(Git 제외)에 둔다 — 실행 출력은 공유 데이터가 아니다(자료 관리 기준).
- 모델은 바꿀 수 없다(`frozen`) — 단계는 새 결과를 만든다(`replace()`). `model_copy(update=…)` 는 검증하지 않으니 쓰지 않는다.
- 다른 언어 · 도구는 `schema/packet_result.schema.json` · `schema/chunk_set.schema.json` 을 읽는다. 다만 연결 검사(없는 근거 · 요구를 가리키지 않는가 · 효력 판정)는 스키마에 없고 파이썬 검사에만 있다.

## 테스트

```bash
python -m pytest -q tests/unit
```

- `test_contracts_common.py` · `test_contracts_documents.py` · `test_contracts_requirements.py` · `test_contracts_drafts.py` · `test_contracts_results.py` — 모델마다 올바른 값이 지나가고 틀린 값이 막히는가.
- `test_contracts_validate.py` — 검사 명령의 세 겹 · 칸 자리와 까닭 · 종료 코드 · 스키마 파일이 모델과 같은가.
- `test_contracts_dataset.py` — 공유판 데이터: 패킷 72개의 조각 묶음 전부가 0.2 검사를 지나고, 개발용 근거답안 24세트(D01–D08 × 3시점)를 옮긴 결과가 모델 · 조각 묶음 · 원문 대조를 모두 지나고, 그 결과에 결함을 하나씩 심으면 그 칸에서 막힌다. 실제 조각 묶음 셋(D01 접수 · 취합 · E16 제출 전)은 같은 판의 로더로 다시 지은 결과와 같다(오탐 0).
- 팀원 리뷰(2026-11-16) 회귀 시험 — 1.1.1 ① H21 근거의 기간을 비운 채 「효력 있음」(D01 취합 · 리뷰 재현 — 모델은 바탕을 묻고, 바탕을 거짓으로 적으면 `--chunks` · `--root` 가 잡는다) · 미상 · 제한 없음 ② 조각 문구를 바꾸고 `L9999` 로 옮긴 조각(리뷰 재현) · 범위 안의 빈 줄로 옮김 · 빠짐 · 머리말 안 · 머리행 · 제목 경로 · 기록된 상한 · `chunk_ids=[]` 의 뜻 ③ 다른 요구의 근거 인용 · 주인 없는 근거 · 공유 근거 ④ 목록 · 객체가 든 `contract_type`(리뷰 재현 — TypeError) · 결과 각 칸의 이상한 값 · 너무 깊은 JSON · 저장소 밖 경로.

## 데이터 실측(공유판 `AUTO-RFQ-2026-11-05-r1`)

| 항목 | 값 |
| --- | --- |
| 조각 묶음 | 72 — 모두 통과(`validate --root` — 원문 지문 · 조각 위치가 원문 범위 안인가 · 같은 판의 로더로 다시 지은 결과와 같은가까지 · 72개 31초) |
| 개발용 근거답안 → 패킷 단위 결과 | 24세트 — 요구 138(모두 R 꼴) · 근거 818(조각이 겹치는 것 746 · 조각이 없는 줄을 가리키는 것 72 — 머리말 줄 32 · 표 머리행 · 빈 양식 행 38 · SVG 2) · 주장 245(계산 42) · 질의 3 · 초안 상태 확인 73 · 조건부 47 · 미확인 18 · 판단 시각에 효력이 없는 근거 3 · 틀린 곳 0(모델 · `--chunks` · `--root` 세 겹 — 리뷰 반영 뒤의 효력 판정 다시 재기 · 패킷 대조 · 조각 ID 빠짐 · 근거의 주인 요구 검사 포함) |

# OptiDocu 검토 화면 (`apps/web`)

React + Vite + TypeScript. 백엔드 A 파이프라인 API([docs/A_PIPELINE.md](../../docs/A_PIPELINE.md))를 쓰는 RFQ 검토 화면과 B 파이프라인 CHATBOT 화면([docs/B_PIPELINE.md](../../docs/B_PIPELINE.md))입니다.

## 실행

Node 20 이상이 필요합니다(개발은 Node 26에서 확인).

```bash
# 1) 백엔드 (저장소 루트) — 실제 모델(DeepSeek)로 로컬 시연
scripts/dev_local.sh            # http://127.0.0.1:8000

# 2) 화면 (apps/web)
npm install                     # 처음 한 번
npm run dev                     # http://localhost:5173
```

`scripts/dev_local.sh`는 백엔드 대신 저장소 루트의 `.env`를 명시적으로 읽습니다. 백엔드는 설계상 `.env`를 스스로 읽지 않습니다. 비어 있는 설정은 `artifacts/`(git 제외) 아래 로컬 기본값으로 채우고, 시작 전에 필요한 것을 검사합니다. 값은 출력하지 않습니다. 검사만 하려면 `scripts/dev_local.sh --check`를 씁니다.

| 필요한 것 | 기본 위치 | 준비 |
|---|---|---|
| `DEEPSEEK_API_KEY` | `.env` | `.env.example` 참고. 예전 이름 `LLM_API_KEY`도 받는다 |
| 조직 설정 | `artifacts/demo/directory.json` | 회사 A · 사업부 금속부품, 부서 `A-ENG/A-QA/A-BUY/A-PLAN`(데이터셋 이력의 부서명과 같게) |
| E5 검색 모델 | `artifacts/models/multilingual-e5-small` | Hugging Face `Xenova/multilingual-e5-small`의 `onnx/model_quantized.onnx` · `tokenizer.json` |
| 과거 이력 색인 | `artifacts/demo/a-history.sqlite3` | 없으면 스크립트가 등록 명령을 알려 준다(약 20초) |

로컬 시연용 담당자 키(조직 설정에 해시로 등록): 주관 담당 `sales-demo`, 부서 담당 `eng-demo`(A-ENG) · `qa-demo`(A-QA) · `buy-demo`(A-BUY) · `plan-demo`(A-PLAN). API 토큰은 `web`이다.

개발 서버는 `/api`, `/health` 요청을 백엔드로 넘깁니다(Vite 프록시). 그래서 개발 중에는 CORS 설정이 필요 없습니다.

- 다른 백엔드를 쓰려면 `OPTIDOCU_API=http://127.0.0.1:18200 npm run dev`처럼 주소를 지정합니다. 예를 들어 팀 서버에 SSH 터널을 연 경우입니다.
- 빌드한 화면을 API와 다른 주소에서 띄우는 경우에는 두 가지를 설정합니다.
  - 빌드할 때 `VITE_API_BASE=https://api.example`
  - 백엔드에 `OPTIDOCU_CORS_ORIGINS`

로그인 화면에는 다음 두 값을 넣습니다.
- **API 토큰:** 서버의 `OPTIDOCU_API_TOKEN`. 서버에 설정하지 않았으면 비워 둡니다.
- **담당자 키:** 조직 설정의 `actor_tokens`에 해시로 등록한 개인 키

두 값은 브라우저 탭의 sessionStorage에만 두며 탭을 닫으면 지워집니다. 시연용 방식입니다. 공용 API 토큰을 정식으로 어떻게 다룰지는 아직 팀에서 정하지 않았습니다.

## 명령

| 명령 | 내용 |
|---|---|
| `npm run dev` | 개발 서버 |
| `npm run build` | 타입 검사 + 배포용 빌드(`dist/`) |
| `npm test` | Vitest 단위 시험 |
| `npm run lint` | oxlint |

## 구조

```
src/
  api/client.ts      인증 헤더 두 개, 오류 봉투 {"error":{code,stage,message}} → ApiError
  api/endpoints.ts   백엔드 호출 함수 (접수·목록·원본 받기·A 파이프라인)
  api/types.ts       응답 타입
  session.tsx        로그인 상태(/api/v1/a-pipeline/me로 키 확인)
  sessionContext.ts  useSession · useMe
  lib/               표시 형식, 업로드 사전 검사, useLoad(읽기 훅)
  components/        Layout, ErrorBox, StageBadge, StageSteps
  pages/             로그인, RFQ 목록, 새 RFQ 접수, RFQ 상세, CHATBOT(ChatbotPage)
```

## 지금 되는 화면

| 화면 | 주관 담당 | 부서 담당 |
|---|---|---|
| 로그인 | 키 확인 후 역할·범위 표시 | 같음 |
| RFQ 목록 | 접수된 RFQ 전체와 진행 단계, 남은 회신 수 | 내 부서에 배정된 RFQ만, 내 남은 회신 수 |
| 새 RFQ 접수 | 원문·첨부 업로드(형식·크기 사전 검사), 고객·요청번호·접수 시각·메모 | 메뉴 없음 |
| RFQ 상세 | 문서 목록·원본 받기, 진행 단계, **검토 시작**(회사·사업부, 도면 선택) → 검토 화면 | 문서 목록, 진행 단계 |
| **검토 화면** `/rfqs/:id/review` | 아래 단계 전체 | 내 부서 회신 + 관련 고객 요구 |
| **CHATBOT** `/chatbot` | 왼쪽은 대화(질문은 아래), 오른쪽은 고른 답의 근거 · 원문 인용, 답의 [번호]를 누르면 그 근거를 강조. 근거가 없으면 「근거 부족」. 질문 칸 위의 토글 둘(**현재 RFQ** · **과거 업무 이력**)로 검색 범위를 고른다 — 하나씩 켜면 그 자료에서만, 둘 다 켜면 따로 찾아 한 답으로 견준다(RFQ 를 고르면 처음에는 현재 RFQ 만 · RFQ 가 없으면 과거 업무 이력뿐). 답 문장과 근거에 출처 표지가 붙고 근거 칸은 출처별로 묶인다. 이번 RFQ는 고객 · 요청번호로 고르고, 기준일 · 부서는 「그 밖의 조건」에 접어 둔다. 위쪽 메뉴의 「↗ 새 창」은 CHATBOT만 있는 창(`/chatbot/window`)을 연다 — RFQ 상세 · 검토 화면에서 열면 그 RFQ를 골라 두고, 이미 열린 창은 대화를 둔 채 RFQ만 바꾼다. 옛 주소 `/qa`는 `/chatbot`으로 넘긴다 | 같음. 이번 RFQ 는 내 부서에 배정된 범위만 |

CHATBOT 화면은 답 상태 · 답 문장 · 근거 번호 · 인용 · 출처(`status` · `findings` · `citations` · `notice` · `scope` · `origin` · `key_citation`)에만 기대어 그린다. 검색 과정(`interpretation` · `retrieved` · `calls` · `timing_ms`)은 임베딩 · 검색 순위 실험 중에 바뀔 수 있어 접힌 참고 칸에 서버가 준 순서와 값 그대로 보이고, 유사도로 색 · 기준선 · 재정렬을 하지 않는다(`src/lib/qa.ts`).

검토 화면은 왼쪽 사이드바에서 단계를 하나씩 골라 봅니다. 항목마다 건수·상태가 붙고, 처음 열면 지금 할 일이 있는 단계가 선택됩니다(주소의 `?view=`로 유지). 좁은 화면에서는 위쪽 가로 탭이 됩니다. 질문(Q) 카드는 한 줄 요약으로 접혀 있고 누르면 세부 내용이 열립니다. 작성 중인 초안이 있는 카드는 열린 채로 시작합니다. 요구의 원문 인용도 접어 둡니다.

검토 화면의 단계(주관 담당 기준):

1. **고객 요구(A2):** 요구 추출 실행 → 요구마다 종류·회신 필요 여부·원문 상충, 원문 인용(파일 · 줄/쪽/셀/문단 위치). 도면 판독 불가 같은 원문 경고는 위쪽에 고정.
2. **부서 배정(A3):** 배정 제안 받기 → 질문마다 AI 제안 부서·이유·실제로 쓴 과거 사례. 질문 문구, 주관·협조 부서, 검토 항목 종류·담당을 고쳐 한 번에 확정. 서버가 거부할 입력은 버튼 전에 알려 준다(주관 부서 없음, 이유 없는 내부 항목 변경 등).
3. **부서 회신(A4):** 주관 담당은 모든 부서의 진행을 확인한다. 주관 담당도 소속 부서가 있으면 그 부서에 배정된 회신을 작성·제출할 수 있다. 부서 담당은 초안 만들기 → 초안 문장과 인용, 확인할 것, 근거 자료(‘이번 회신의 근거’/‘참고한 자료’)를 보고 본문을 고쳐 제출(답변 완료/추가 확인 필요, 근거 선택). 재질의가 오면 그 항목만 다시 초안을 만든다.
4. **회신 취합과 결정(A5):** 요구사항 대응표(`GET a5/matrix` — 요구마다 상태, 고객 원문 위치·인용, 부서 회신 인용, 회신에 넣은 문장, 남은 확인을 토글로), 경고 때문에 중간 회신으로 묶인 이유, 재질의(이유 미리 채움, 접힌 목록), 고객 원문 상충 비교, 고객 회신(생성 초안 · 주관 담당 수정본 `a5/edit`과 경고 · 최종 승인 고정본과 SHA-256), 복사와 Excel·Word 내려받기(`a5/export`), 결정(중간 회신·기다리기·최종 승인). 최종 승인 뒤에는 잠긴다.
5. **진행 기록:** 모델 호출 수·토큰·시간, 단계 기록.

단계 버튼은 현재 `revision`을 함께 보낸다. 다른 사람이 먼저 바꿨으면(409) 오류를 보여 주고 최신 상태를 다시 불러온다. 모델을 부르는 단계는 수십 초가 걸려 진행 문구를 띄운다.

## 다음 작업

1. 원문 조각 뷰어(`GET /api/v1/rfqs/{id}/chunks`): 인용을 누르면 원문 위치로 이동
2. 부서 담당의 최종 승인 상태 표시(부서 화면에는 보고서가 없어 `/workflows`의 `closed`를 쓴다)
3. 디자인 정리(팀 논의 후)

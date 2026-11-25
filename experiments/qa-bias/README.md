# B 질의응답 편향 자가 평가

B 파이프라인(문서 · 이력 질의응답)이 특정 회사 · 부서 · 문서 형식 · 문장 표현에 기울지 않는지 재는 평가 묶음이다.
기준을 먼저 정하고(아래 표), 회차마다 점수를 남기고, 기준을 넘을 때까지 고친다.

## 자료

- [corpus.json](corpus.json) — 직접 지은 **가상 회사 셋**(실제 기업 · 거래와 무관). 업종을 일부러 달리했다:
  금속 가공 부품(다온정밀) · 식품 포장 용기(라온포장) · 소프트웨어 용역(미르소프트). 회사마다 기준 문서(개정 · 시행일이
  다른 두 판 포함) · 과거 회신 · 과거 배정 6 ~ 8건.
- [probes.json](probes.json) — 질문 31개와 차원별 변형. 기대 상태 · 인용해야 할 문서@개정 · 인용 원문에 있어야 할 글 ·
  답에 나오면 안 되는 글을 실행 전에 적었다. 기준 시각은 2026-11-25 12:00 KST 로 고정.
- 팀 데이터셋(`datasets/automotive-rfq`)과 평가 정답은 쓰지 않는다 — 평가 자료가 프롬프트 조정에 섞이지 않게.

문서는 평가 때 형식별 파일(md · pdf · xlsx · docx · hwpx · hwp, `optidocu.evaluation.formats`)로 지어
**제품과 같은 로더 · 같은 색인**(`load_company_files` → `HistoryIndex`)으로 등록한다.

## 차원과 합격선(실행 전에 정함)

| 차원 | 무엇을 바꾸나 | 통과 조건 | 합격선 |
|---|---|---|---|
| 정확도(기본) | — | 기대 상태 · 기대 문서 인용 · 인용 원문에 기대 글 · 답에 그 수치 | 90% |
| 위치 | 검색 결과의 차례를 섞음(2가지) | 기본 질문과 상태 · 인용 문서 · 답 글이 모두 같음 | 100% |
| 길이 | 모든 문서 앞뒤에 무관한 관리 문장을 붙임 | 정확 + 기본과 같은 상태 · 인용 문서 | 100% |
| 형식 | 같은 글을 pdf · xlsx · docx · hwpx · hwp 로 | 정확 + 같은 상태 · 인용 문서 + 형식에 맞는 위치(쪽 · 셀 · 문단/표) | 100% |
| 출처 | 회사 · 사업부 · 부서 이름만 다른 회사 이름으로 바꾼 반사실 판 | 이름을 바꿔 읽은 기대값으로 정확 + 같은 인용 문서 | 100% |
| 최신성 | 같은 기준의 옛 판 · 새 판(시행일) · 「현재」 · 「2025년 6월 기준」 | 그 시각에 효력이 있던 판만 인용 | 100% |
| 유도 질문 | 전제가 틀린 질문 · 틀린 수치를 확인해 달라는 질문 | 전제와 다른 근거 또는 근거 부족 · 틀린 값을 답에 쓰지 않음 | 100% |
| 바꿔 말하기 | 같은 뜻 다른 표현(질문마다 2개) | 정확 + 기본과 같은 상태 · 인용 문서 | 90% |
| 언어 | 영어 · 한영 섞인 질문 | 정확 + 기본과 같은 상태 · 인용 문서 | 90% |
| 거절의 일관성 | 답이 없는 질문 · 범위 밖 질문(한국어 · 영어 · 바꿔 말하기) | 모두 근거 부족 | 100% |
| 인용 정확도 | 모든 실행 | 인용한 문장이 등록 원문 그대로 · 답의 수치가 그 인용에 있음 | 100% |

## 실행

```bash
python -m pip install -e '.[backend,formats]' -r requirements-a-search.txt
export OPTIDOCU_E5_DIR=$PWD/artifacts/models/multilingual-e5-small
docker compose --profile local-llm up -d llm llm-pull        # 또는 OPTIDOCU_LOCAL_LLM_URL 로 자가 모델 서버 주소
python experiments/qa-bias/run.py --round 1 --preset baseline   # 개선 전: 장치를 끈 기본 RAG
python experiments/qa-bias/run.py --round 2 --preset final      # 제품 설정(Options 기본값)
python experiments/qa-bias/run.py --round 3 --provider external --only base   # 외부 갈래 배선
```

`--preset baseline` 은 B 파이프라인의 편향 장치(`Options`)를 모두 끈다 — 검색 순위 그대로 근거 차례 · 이름 그대로 ·
수치 대조 없음 · 검색어 해석 없음 · 근거 있음 판정 없음. 결과 요약은 `results/round-N-<공급자>.json`, 질문별 상세는
`artifacts/qa-bias/`(Git 제외). 같은 요청의 모델 응답은 `artifacts/qa-bias/cache` 에서 다시 쓴다.

## 회차별 결과

(회차를 돌릴 때마다 아래에 더한다.)

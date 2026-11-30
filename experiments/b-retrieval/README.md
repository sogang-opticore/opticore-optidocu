# B 챗봇 검색 평가 · 개발·검증 각 150문항

5번 담당자는 개발용 RFQ 8건의 같은 질문 150개에 통합 검색, 통합 순위의 출처별 선별, 출처별 독립 검색을 적용한다. 세 방식과 청크 길이·RRF 상수의 조합, 비교 순서와 의사결정 기준은 [5번 실험 계획](PLAN.md)에 있다.

검증셋도 RFQ 8건, 150문항이다. 이력·RFQ·인용 담당자는 각 실험에서 고른 후보와 기준 방식을 검증 질문에 적용해 비교할 수 있다. 실험별 목적과 진행 예시, 개발·검증을 전환하는 명령은 [3인 실험 실행안](NUM5_EXPERIMENTS.md)에 있다.

서버의 검증 자료는 `/home/ubuntu/team-workspaces/dev8-lab/b-retrieval-v1.2/validation`에 있다. [저장소의 검증 데이터와 파일 지문](../../datasets/automotive-rfq/evaluation/b-retrieval/v1.2/validation/)

## 실험 결과

| 범위 | 검증에서 확인한 결과 |
|---|---|
| [과거 이력 검색](NUM5_HISTORY_EXPERIMENT.md) | 과거 단독 50문항에서 기준 45건, `sparse-2` 46건을 회수했다. 12월 1일 재실행에서는 각각 44건과 46건이었다. |
| [현재 RFQ 검색](../../NUM5_RFQ_TEAM_GUIDE.md) | 혼합 50문항에서 과거 후보 3개를 고정하고 현재 후보를 3개에서 6개로 늘리자 양쪽 근거를 회수한 문항이 16건에서 20건이 됐다. |
| [화면 인용 판독](results/citation-exp4/tally.md) | 개발 표본 24문항에서 앞뒤 한 문장을 보여 준 인용은 22문항에서 만점을 받았다. |
| [답변·인용 통합 평가](results/citation-exp6/6-5/final-validation.md) | 검증 150문항에서 모든 필수 사실을 맞힌 답은 당시 제품 설정 93건, 동결한 v2 실험 설정 114건이었다. |

검색·인용 후보의 [동결 설정](configs/citation-final.json)과 [실행 기록](CITATION_LOG.md)은 2026년 11월 30일 측정 기준이다. 이후 `dev`에서 변경한 수치·식별번호 검증의 효과는 이 점수에 포함되지 않는다. 개별 검색 결과·모델 응답·판독 양식은 로컬 `artifacts/`에 생성한다.

## 파일과 버전

| 위치 | 쓰임 |
|---|---|
| [개발 질문](../../datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev/questions.jsonl) | 문항 ID, 사례, 기준시점, 검색 범위, 질문. 과거 이력·현재 RFQ·혼합이 각각 50문항이다. |
| [개발 문서 카탈로그](../../datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev/corpus.json) | 사례별 출처 소속과 허용 파일의 SHA-256·문자 수. 원문 경로는 [자동차 RFQ 데이터 디렉터리](../../datasets/automotive-rfq/)를 기준으로 한다. |
| [개발 정답](../../datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev/gold.jsonl) | 필수 사실과 대체 근거 조합, 원문 인용·허용 하위 구간, 난이도와 출제 이유. 검색 결과를 만든 뒤 채점에 사용한다. |
| [개발 매니페스트](../../datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev/MANIFEST.json) | 사용한 개발 배포 파일의 SHA-256을 대조할 기준 |
| [채점기](tools/score.py) · [채점기 회귀 테스트](tests/) | 실제로 전달된 원문 구간의 회수 여부를 Python 표준 라이브러리로 판정 |

문항별 허용 구간과 실제 개발 채점 사례는 [근거 채점 규칙](SCORING.md)에서 확인한다. Git에서는 [Markdown 계획서](PLAN.md)를 읽을 수 있다. Word판은 공유 서버의 `/home/ubuntu/team-workspaces/dev8-lab/b-retrieval-v1.2` 배포 경로와 개발용 공유 ZIP에서 제공한다.

## 검색 결과 만들기

1. `questions.jsonl`의 각 문항에 대해 `corpus.json`의 `cases[case]`에서 허용 범위를 가져온다. 실제 원문 바이트의 SHA-256을 카탈로그와 대조한다. UTF-8 원문을 읽을 때 줄바꿈이나 유니코드 정규화로 문자 좌표가 달라지지 않도록 한다.
2. `question`을 질의로 사용한다. B·C에서 사용자의 토글을 대신하는 `mode` 값은 `history`, `current`, `mixed` 중 하나다. 문항 ID는 결과를 정답과 연결할 때 사용한다.
3. 설정별로 한 줄에 한 문항을 담은 JSONL 파일을 작성한다. `hits`는 사용자에게 보낸 순서이고, 각 항목은 카탈로그의 `path`·`sha256`과 원문의 유니코드 문자 좌표 `[start, end)`를 가진다. 바이트·토큰 인덱스는 문자 좌표로 환산한다. 결과가 없는 질문도 빈 목록을 남긴다.

아래는 형식 예시다. 꺾쇠 안에는 해당 문항과 원문 값을 넣는다.

```json
{"id":"<문항 ID>","hits":[{"path":"<카탈로그의 원문 경로>","sha256":"<그 원문의 SHA-256>","start":0,"end":120}]}
```

## 채점 실행

저장소 루트에서 Python 3.10 이상으로 실행한다. 첫 명령은 채점기 회귀 테스트다. 두 번째 명령은 담당자가 만든 `predictions.jsonl`을 읽는다.

```sh
python3 -m unittest discover -s experiments/b-retrieval/tests -p 'test_*.py'

python3 experiments/b-retrieval/tools/score.py dev artifacts/b-retrieval/predictions.jsonl \
  --data-root datasets/automotive-rfq/evaluation/b-retrieval/v1.2 \
  --match reviewed --top-k 6 --output artifacts/b-retrieval/scores-at-6.json
```

- 보고서의 `summary`는 선택한 방식으로 집계한 결과다. 기본값 `reviewed`는 등록된 필수 하위 구간을 인정한다. `strict_summary`는 같은 검색 결과에 전체 인용 회수 기준을 적용한다. `items`에는 문항별 완전 회수, 사실별 충족 여부와 회수된 근거 ID가 남는다.
- 누락된 문항도 150문항 분모에 들어가므로 실행마다 `submitted`가 150인지 확인한다. 검색기가 실제로 반환한 구간으로 채점하며, 최종 생성 답변의 표현은 이 파일에 넣지 않는다.
- 2,400자 대조용 JSONL에는 순위대로 읽고 마지막 청크까지 잘라낸 실제 구간을 쓴다. 위 명령에서 입력·출력 경로를 별도로 지정하고 `--top-k 2400`으로 실행한다. 각 구간이 최소 1자이므로 2,400자 예산 안의 모든 구간이 들어간다. 글자 예산과 중복 처리는 결과 작성 단계에서 적용한다.
- 혼합 질문의 출처별 집계, RFQ별 짝 비교와 지연 측정은 계획서에 따라 각 설정의 문항별 결과와 검색 로그를 연결해 산출한다. 모델·코드 버전, 입력 파일 지문, 방식·청크 길이·겹침·RRF 상수, 실제 예산과 하드웨어를 함께 기록한다.

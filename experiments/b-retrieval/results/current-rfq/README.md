# 현재 RFQ 검색 · 실험 2 결과와 재현

B450 v1.2의 개발·검증 세트에서 현재 RFQ만 묻는 50문항과 과거 이력까지 묻는 혼합 50문항을 각각 평가했다. 입력은 접수 시점의 원문이며, 지표는 팀 채점기의 reviewed 기준으로 필수 근거를 모두 전달한 문항 수다. 답변 생성은 호출하지 않았다.

| 설정 | 표 행 보존 창 / 목표 겹침 | RRF 상수 / 현재 후보 | 검증에서 현재 근거 완전 회수 | 검증에서 양쪽 근거 완전 회수 | 평균 전달량 |
|---|---|---|---|---|---|
| reference · 현재 단독 | 400자 / 80자 | 60 / 6개 | 47/50 (사실 55/58) | 해당 없음 | 1,885.16자 |
| reference · 혼합 | 400자 / 80자 | 60 / 6개 | 42/50 | 20/50 | 2,383.14자 |
| mixed_alternative · 혼합 | 200자 / 40자 | 20 / 12개 | 43/50 | 22/50 | 2,399.72자 |

세 조건은 의미·단어·번호 순위에 같은 가중치를 주고, 현재의 겹친 원문 위치를 한 번만 담아 최종 2,400자로 제한했다. 혼합은 고정한 과거 후보 최대 3개와 현재 후보를 과거부터 교대로 읽는다. 짧은 창 후보의 검증 점수는 같은 50문항을 재사용한 결과다. 양쪽 근거 기준으로 문항 3개를 회복했고 1개를 놓쳤다. 제품 필터·최종 인용·답변 정확도·서비스 지연은 별도 평가 대상이다.

[개발 격자](dev-grid.csv)는 목표 200·400·800자, 겹침 0·20%, RRF 20·60·100, 현재 후보 3·6·12·16을 조합한 72조건의 모드별 집계다. [검증 후보 집계](validation-shortlist.csv)는 개발에서 고른 두 순위를 후보 수별로 재생한 결과다. before_budget은 글자 제한 전의 현재 근거 완전 회수 건수이고, current_complete와 all_complete는 제한 후의 현재 및 전체 근거 완전 회수 건수다. [회차별 해석](../../../../NUM5_RFQ_EXPERIMENT.md) · [팀원용 설명](../../../../NUM5_RFQ_TEAM_GUIDE.md)

## 최종 두 설정의 입력 재현

저장소 루트에서 실행한다. 단일 브랜치·얕은 복제본에서 실험 커밋이 없으면 먼저 `git fetch origin f45cd096a2fcc83859d35d212f3efb0fb3db3b6f`를 실행한다. 아래 명령은 보관한 순위로 300개 입력의 조립 범위와 글자 수를 대조하고 공식 채점기로 집계를 재생한다. 모델을 호출하지 않는다. 현재 후보를 새로 검색하려면 프로젝트의 검색 의존성을 설치하고 OPTIDOCU_E5_DIR을 tokenizer.json과 model_quantized.onnx가 있는 로컬 multilingual-e5-small 디렉터리로 지정한다. 이 모드는 당시 혼합 질문의 과거 후보만 고정한다. 원문 파일의 바이트 SHA-256을 corpus.json과 대조한 뒤 유니코드 문자 위치 [start, end)로 저장한다. 실험 4에서는 configuration과 id를 함께 사용한다. 정답과 문항별 점수는 검색 입력에서 제외한다. [검색 의존성](../../../../requirements-a-search.txt) · [창 분할과 조립 코드](../../tools/current_rfq/search.py)

```sh
mkdir -p artifacts/current-rfq/frozen
for split in dev validation
do
  git show "f45cd096a2fcc83859d35d212f3efb0fb3db3b6f:experiments/b-retrieval/results/current-rfq/${split}-inputs.jsonl" > "artifacts/current-rfq/frozen/${split}-inputs.jsonl" || exit 1
  PYTHONPATH=src python experiments/b-retrieval/tools/current_rfq/run.py --replay --split "$split" \
    --frozen-inputs "artifacts/current-rfq/frozen/${split}-inputs.jsonl" || exit 1
done
```

각 split의 reference 100행과 mixed_alternative 50행을 대조한다. 같은 명령에서 --replay를 생략하면 현재 후보를 새로 검색한 결과를 artifacts/current-rfq에 기록한다. 새로 구성한 E5 환경의 순위는 원 실험과 달라질 수 있다. current_candidates는 현재 순위, history_candidates는 고정한 과거 후보, hits는 2,400자 제한을 적용한 원문 범위다. [실험 당시 문항별 입력·채점표](https://github.com/sogang-opticore/opticore-optidocu/tree/f45cd096a2fcc83859d35d212f3efb0fb3db3b6f/experiments/b-retrieval/results/current-rfq) · [격자 실행 원본](https://github.com/sogang-opticore/opticore-optidocu/tree/f45cd096a2fcc83859d35d212f3efb0fb3db3b6f/artifacts/experiment2/final-grid)

## D05 인접 표 행 사례

```sh
PYTHONPATH=src python experiments/b-retrieval/tools/current_rfq/run.py --row-pair
```

개발 D05의 수량·주문 예외 문단과 두 사실을 인접 행에 나눈 사본에 같은 질문을 준다. 원 실험의 두 가지 분할 방식 모두 원래 문단에서는 상위 4개, 두 행 사본에서는 상위 2개까지 읽으면 두 사실을 함께 찾았다. 파생 문항 한 건에서 측정한 결과다. 이웃한 표 행이 필요한 검증 질문에서 reference는 단독 4/5, 혼합 현재 1/1이었고 주문 수량과 예외가 서로 다른 두 표 행에 놓인 검증 질문은 0건이었다.

통합 점검에서 원본 실행기와 정리한 실행기를 같은 로컬 E5 환경으로 새로 실행했다. 두 실행기의 결과는 네 조건 모두 일치했다. 두 근거를 모두 전달한 순위는 원래 문단에서 일반 창·행 보존 창 각각 1·1위, 두 행 사본에서 3·2위였다. 위의 4·4위 및 2·2위는 당시 환경의 기록이다.

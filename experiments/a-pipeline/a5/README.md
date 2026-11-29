# A5 부분 회신에서 수량 상충 찾기

같은 고객 검토 항목에 두 부서가 서명한 수량이 다르면 양쪽에 재질의해야 한다. 한 부서의 회신을 모델이 ‘부분 회신’으로 판정하면 A5는 수량을 보류해도 다른 쪽에 재질의할 근거를 놓칠 수 있다. 이 실험에서는 “시제품 12개를 납품합니다”와 “시제품 납품 수량은 18개입니다”처럼 뜻이 같은 두 문형을 추가로 대조했다. 품목·로트·시점 등 수량 앞의 문구 전체와 업무 동사는 양쪽이 일치해야 한다.

## 같은 24쌍의 결과

| 측정 항목 | 기준 `cfe1d39` | 변경 후 |
|---|---:|---:|
| 수량 상충을 발견한 쌍 | 1/9 | 8/9 |
| 비교 대상·조건이 다르거나 값이 같은데 상충으로 표시한 쌍 | 0/15 | 0/15 |
| 재질의할 항목과 부서 집합이 모두 맞은 쌍 | 16/24 | 23/24 |
| 부분 회신 수량이 고객 초안에 노출된 쌍 | 0/24 | 0/24 |
| 독립 항목인 성적서 제공 회신이 고객 초안에 남은 쌍 | 24/24 | 24/24 |

새로 양쪽 담당자에게 재질의한 7쌍의 ID는 `delivery-noun`, `production-noun-first`, `shipment-ending`, `supply-thousands`, `quotation-particle`, `specific-lot`, `zero-confirmed`다. 대조군은 다른 품목·로트·시점·업무, 상한·조건·단위, 별도 문장에 붙은 제한 등을 포함한다. `free-word-order`는 “납품할 시제품 수량은 …”으로 어순이 크게 바뀌어 두 버전 모두 부분 회신을 낸 부서 한 곳만 재질의했다.

## 재현

`cases.json`은 구현 변경 전에 작성한 합성 개발 사례다. 각 행은 ID, 예상 상충 여부, 두 제출 원문 순서다. 입력 SHA-256은 `4173ae77ccd34ceb26bc63e625ad89cf9988ceb402dbe900a9cc0b30218b5a85`다. Python 3.11 이상과 프로젝트의 Pydantic 2 의존성을 설치한 환경에서 저장소 루트를 기준으로 실행한다.

```bash
baseline_dir=$(mktemp -d)
git archive cfe1d39 src | tar -x -C "$baseline_dir"
PYTHONPATH="$baseline_dir/src" python experiments/a-pipeline/a5/evaluate.py > "$baseline_dir/baseline.json"
PYTHONPATH=src python experiments/a-pipeline/a5/evaluate.py > "$baseline_dir/candidate.json"
diff -u "$baseline_dir/baseline.json" "$baseline_dir/candidate.json"
```

실행기는 제품의 `a5.reconcile`에 확정 배정·두 부서의 서명 회신·독립 항목 하나를 전달한다. 모델 응답은 한 부서 `answered`, 다른 부서 `partial`로 고정한다. 기준 버전과 변경 버전의 JSON에는 사례별 상태·재질의 대상·초안 결과가 남는다. 이 결과는 특정 부분 회신 조건에서 서버 판정의 차이를 측정한 값이다. 실제 모델이 각 회신을 `partial`로 분류하는 빈도와 실제 RFQ에서의 상충 검출률은 별도 측정 대상이다.

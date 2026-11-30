| 조건 | 문항 | 답함 | 사실 맞음 | 사실 틀림 | 사실 빠짐 | 모든 사실 맞음 | 수치 오류 | 조건 오류 | 출처 혼동 | 근거 입력 완전 | 인용이 정답 근거 | 입력 토큰 중앙 | 응답 시간 p50 / p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| sentence | 30 | 30 | 36/46 (78%) | 3 | 7 | 23/30 (77%) | 1 | 1 | 1 | 24/30 | 54/106 | 2000.0 | 1.6 s / 3.7 s |
| chunk | 30 | 29 | 33/46 (72%) | 3 | 10 | 20/30 (67%) | 1 | 0 | 0 | 29/30 | 43/72 | 2243.0 | 1.5 s / 3.0 s |

**유형별 모든 사실 맞음** — sentence: current 9, history 8, mixed 6 · chunk: current 9, history 8, mixed 3

**사람 확인 목록**
- sentence:B-DEV-HISTORY-008/f1 LLM 맞음 · 수치 빠짐
- sentence:B-DEV-CURRENT-007/f1 LLM 맞음 · 수치 빠짐
- sentence:B-DEV-MIXED-030/f1 LLM 틀림 · 수치 있음
- sentence:B-DEV-CURRENT-032 무작위 확인
- sentence:B-DEV-MIXED-044 무작위 확인
- sentence:B-DEV-CURRENT-045 무작위 확인
- chunk:B-DEV-MIXED-030/f1 LLM 틀림 · 수치 있음
- chunk:B-DEV-CURRENT-032 무작위 확인
- chunk:B-DEV-CURRENT-045 무작위 확인
- chunk:B-DEV-CURRENT-044 무작위 확인

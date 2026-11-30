"""실험 6 · 답변 지시문 보강안 P1 — 제품 지시문(answer.INSTRUCTION · RFQ_INSTRUCTION · BOTH_INSTRUCTION) 끝에 규칙을 덧붙인다.

6-4 손실 분해(기록 #25)에서 남은 답 생성 실패를 겨냥한다.
- 답에 쓴 값이 인용하지 않은 이웃 문장에 있어 수치 대조에서 버려짐 → 값이 적힌 문장을 모두 인용
- 시각 · 수량으로 기간 · 합계를 새로 계산함(「13:10–14:02(52분)」) → 적힌 값만 그대로
- 혼합 질문의 두 번째 물음을 빠뜨림 → 물음마다 답하고, 분해한 물음(question_parts)이 있으면 칸마다 그 물음에 답
제품 코드는 바꾸지 않는다. 효과가 있으면 answer.py 지시문으로 옮긴다.
"""
from __future__ import annotations

from optidocu.b_pipeline import answer as A

EXTRA = """
- 답에 쓴 수치 · 날짜 · 시각 · 번호마다, 그 값이 적힌 근거 문장의 ID 를 모두 sentence_ids 에 넣는다(앞뒤 문장에 있으면 그 문장도).
- 근거 문장에 적힌 값만 그대로 쓴다. 시각의 차이로 기간을 구하거나, 수량을 더하고 나누어 새 값을 만들지 않는다.
- 질문이 여러 가지를 물으면(「…는? 그리고 …는?」) 물음마다 답한다. 근거가 있는 물음을 빠뜨리지 않는다."""

EXTRA_BOTH = EXTRA + """
- 입력에 question_parts 가 있으면 current_rfq 칸은 question_parts.current_rfq 물음에, history 칸은 question_parts.history
  물음에 답한다. 두 묶음 모두에 관계있는 문장이 있으면 두 칸을 모두 채운다."""

INSTRUCTION_P1 = A.INSTRUCTION + EXTRA
RFQ_INSTRUCTION_P1 = A.RFQ_INSTRUCTION + EXTRA
BOTH_INSTRUCTION_P1 = A.BOTH_INSTRUCTION + EXTRA_BOTH

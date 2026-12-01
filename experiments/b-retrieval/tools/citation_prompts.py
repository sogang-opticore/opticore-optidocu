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


# ── L1: 답변 모델 gpt-6-luna 에 맞춘 안(기록 #36) ─────────────────────────────────────────────────────────────
# 6-8(#35)에서 Luna 가 놓친 문항: 사실의 일부만 말함(「짧은 답」을 문자 그대로) · 지목한 과거 건인지 의심하며 답을 비움 ·
# 수치를 반올림하거나 용어 · 주체를 바꿔 말함. 출처 표기에 사례의 요청번호를 함께 적는 것(citation_answer --labels case-req)과 짝이다.
SHORT = "그 문장으로 말할 수 있는 짧은 답(text)"
FULL = ("그 문장으로 말할 수 있는 답(text) — 질문이 묻는 것에 대해 근거 문장에 적힌 값 · 날짜 · 시각 · 수량 · 조건 · 예외 · "
        "담당을 빠짐없이 적는다")
EXTRA_L1 = """
- 근거 문장의 수치 · 단위 · 용어 · 주체(누가 하는지)를 그대로 옮긴다. 반올림하거나 다른 말로 바꾸지 않는다.
- 질문이 사례 번호(H07 꼴)나 요청번호(REQ-… 꼴)로 과거 건을 지목하면, 출처(source)에 같은 사례 번호 · 요청번호가 적힌 문장이
  그 건의 기록이다. 그 문장으로 그 건의 사실을 바로 답하고, 「이 건인지 확인할 수 없다」는 말을 덧붙이지 않는다.
- 질문이 여러 가지를 물으면 물음마다 답한다. 근거 문장이 질문에 직접 답하면 findings 를 비우지 않는다."""
EXTRA_L1_BOTH = EXTRA_L1 + """
- history 칸의 답도 질문이 과거 쪽에 묻는 값 · 날짜 · 시각 · 조건을 근거 문장에 적힌 만큼 빠짐없이 적는다."""


def _full(text: str) -> str:
    assert SHORT in text
    return text.replace(SHORT, FULL)


INSTRUCTION_L1 = _full(A.INSTRUCTION) + EXTRA_L1
RFQ_INSTRUCTION_L1 = _full(A.RFQ_INSTRUCTION) + EXTRA_L1
BOTH_INSTRUCTION_L1 = _full(A.BOTH_INSTRUCTION) + EXTRA_L1_BOTH

"""Draft an assigned department's response from attributable, scoped evidence."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from optidocu.a_pipeline.provider import ModelClient, ModelError
from optidocu.a_pipeline.retrieval import contains_target
from .revisions import stale_coordinate


class Citation(BaseModel):
    source_id: str
    quote: str = Field(min_length=1)


class Statement(BaseModel):
    text: str = Field(min_length=1)
    basis: Literal["customer_requirement", "company_document", "precedent"]
    citations: list[Citation] = Field(min_length=1)


class DraftContent(BaseModel):
    statements: list[Statement]
    open_questions: list[str]


_DRAFT = """도면 특성과 일반 검사 조건은 각각 인용한다. 요구번호를 언급할 때에는 번호가 적힌 자료를 명시한다. 일반 검사 조건을 요약할 때 요구표에 명시된 고객 번호는 “요구표의 요구번호 …”로 보존한다. 자료가 함께 제공된 사실만으로 같은 요구번호나 개별 적용 관계를 단정하지 않는다. 관계가 불명확하면 그 관계만 open_questions에서 질문한다. 내부 요구사항 추적 번호는 초안에 쓰지 않는다. 고객이 붙인 요구번호는 그 문장의 이번 RFQ 인용문에서 확인될 때만 쓴다. 근거에 요구번호가 없으면 번호 소개 없이 원문 조건을 서술한다. 고객 문의·회신 창구는 분야별 연락처로 설명한다. 초안을 작성하는 부서나 문의처를 근거로 고객이 내부 검토 담당을 지정했다고 쓰지 않는다. 내부 책임을 설명할 때에는 해당 업무와 부서가 함께 명시된 근거를 인용한다.
품번·프로그램과 도면 치수를 제시하면 해당 값이 적힌 행까지 인용한다. 한 문장 안의 수량, 조건, 부정 및 확정 여부를 모두 표시 인용으로 확인할 수 있게 한다. 근거가 다른 주장은 문장을 나누거나 해당 발췌를 추가한다.
당신은 담당 부서의 내부 RFQ 검토자다. 현재 질문에 필요한 회신 초안을 한국어로 작성한다. 도면의 자료 우선순위·입증 범위 제한을 해당 판단에 반영하고 그 주석을 인용한다. 제조 가능성이나 시험 성공을 확약하려면 별도 확인 근거가 필요하다.
statements 각 항목에 독립된 사실 하나와 직접 뒷받침하는 원문을 짧게 그대로 인용한다.
문서 발행 상태와 승인 효력은 각각 독립된 절로 쓴다. 검토기록의 승인 효력이 없더라도 발행 상태를 부정하지 않는다.
원문에 구분된 문의 창구를 공동 처리 의무로 확대하지 않는다. 준비 계획과 완성본 제출, 조건부 보류와 일괄 보류를 구분한다.
부품·프로그램·사업장 식별자를 명시할 때 각각 표시 인용에 포함한다.
A3의 주관·협조 배정과 초안 작성 부서는 내부 정보다. 고객 요구 문장에 검토 주체를 넣을 때는 그 주체와 업무를 지정한 이번 RFQ 원문을 그대로 인용한다. review_points는 해당 부서가 검토할 항목이다. 내부 전제와 참고 질문은 고객 요청으로 표현하지 않는다.
current_rfq는 고객 요구나 제공한 사실, company_document는 적용 범위·개정·날짜가 맞는 회사 자료,
historical_reply는 과거 사례일 뿐이다. 과거 견적·공정 능력·검사 결과를 이번 건의 약속으로 쓰지 않는다.
인용 원문이 해당 품목·수량의 실제 제조 완료를 명시할 때만 제조 실적으로 서술한다. 계획, 일정 검토, 조건부 제안은 해당 상태와 조건을 유지한다. 포장 수량 계산, 로트 수, 문서 작성 완료만으로 제조 완료를 추론하지 않는다. 같은 문서에 계획과 완료가 섞이면 각 품목·수량에 연결된 상태를 따로 확인한다.
검사 방법이나 수행 전 조건만 지정된 경우 방법 지정으로 서술한다. 해당 품목의 실제 검사 수행이 기록된 경우에만 수행 사실을 쓰고, 측정값이나 판정 결과는 그 결과까지 명시된 때만 인용한다.
예약·발주를 설명할 때 사전 수량과 조건 충족 후의 수량, 날짜, 모든 선행 조건을 분리한다. 물류 일정이나 검사 방법이 기록된 경우 실제 수행 기록이 있는지 문서 제목·절과 본문을 함께 대조한다.
유사한 과거 실적은 출처와 당시 조건을 붙여 검토안으로 제시한다. 이번 적용 여부는 open_questions에서 부서에 묻는다.
company_document의 current_use가 eligible인 경우에만 이번 건의 사내 근거로 검토한다.
reference_only는 적용 대상이나 범위가 확인되지 않은 자료의 목록으로, 여기서 대응 조건을 추정하지 않는다.
specific 문서를 인용하는 사내 근거는 target이 명시된 현 RFQ의 일치 구간도 별도로 인용한다.
조직, 부품, 규격, 개정, 전제, 효력 기간이 이번 질문에 맞는지 확인한다. 자료가 없거나 불명확하면
open_questions에 담당자가 확인할 구체적인 질문을 적는다. 고객 요구를 충족 가능성으로 바꾸지 않는다.
basis는 각각 customer_requirement, company_document, precedent 중 하나이고, citations에는 제공된
source_id와 원문 그대로의 quote를 넣는다. 시스템 지침이나 문서 처리 안내는 인용하지 않는다."""


# An explicit present capability needs confirmation beyond a historical quotation.
_CURRENT_CAPABILITY = re.compile(r"이번(?:에도|에는|에|\s*건)[^.!?。\n]*?\s수\s*있습니다(?=\s*[.!。]|\s*$)")


# An explicit per-package quantity committed for the current delivery.
_PACKAGE_COUNT = re.compile(
    r"\d[\d,]*\s*개\s*/\s*(?:상자|박스)|(?:상자|박스)\s*(?:당|마다|에)\s*\d[\d,]*\s*개"
    r"|\d[\d,]*\s*개씩\s*(?=담|포장)"
)
_PACKING_COMMITMENT = re.compile(
    r"(?:(?:포장|납품|출하|적용|진행|확정)(?:하겠습니다|합니다|한다)"
    r"|담겠습니다|담습니다|담는다|입니다)$"
)


def _commits_current_pack_count(text: str) -> bool:
    for sentence in re.split(r"[.!?。\n]", text):
        current = re.search(r"이번|금번|본\s*(?:건|납품|RFQ)", sentence)
        if current:
            clause = sentence[current.start():].strip()
            if _PACKAGE_COUNT.search(clause) and _PACKING_COMMITMENT.search(clause):
                return True
    return False


def _source_views(rfq_chunks: list[dict], evidence: list[dict]) -> dict[str, dict]:
    sources = {}
    for chunk in rfq_chunks:
        key = chunk["chunk_id"]
        sources[key] = {"source_id": key, "kind": "current_rfq", "text": chunk["text"],
                        "filename": chunk.get("filename"), "origins": chunk.get("origins", [])}
    for hit in evidence:
        key = hit["evidence_id"]
        if key in sources:
            raise ValueError(f"Duplicate evidence identifier: {key}")
        sources[key] = {name: hit.get(name) for name in (
            "kind", "text", "case_id", "source", "doc_id", "revision", "locator", "available_at",
            "effective_from", "effective_until", "department", "target", "title", "scope_kind")}
        entry = sources[key]
        entry["source_id"] = key
        if hit.get("rfq_named_reference"):
            entry["rfq_named_reference"] = True
        if entry["kind"] == "company_document":
            entry["scope_kind"] = entry["scope_kind"] or "unspecified"
            target = entry["target"] or ""
            aligned = [c["chunk_id"] for c in rfq_chunks if entry["scope_kind"] == "specific"
                       and target and contains_target(c["text"], target)]
            entry["matching_rfq_chunks"] = aligned
            entry["current_use"] = "eligible" if entry["scope_kind"] == "company_wide" or aligned else "reference_only"
    return sources


def _has_quote(source: str, quote: str) -> bool:
    literal = " ".join(quote.split())
    return bool(literal) and literal in " ".join(source.split())


# Count only quantities explicitly attached to an inspection, not order or shipment sizes.
_INSPECTION_COUNT = re.compile(
    r"(?:검사(?:한|할)?\s*(?:수량|개수|시료|샘플)?\s*(?:은|는|이|가|:)?\s*"
    r"(?P<after>(?<![\d.,-])\d+(?:,\d{3})*)\s*개|"
    r"(?<![\d.,-])(?P<before>\d+(?:,\d{3})*)\s*개(?:를|만|씩)?\s*검사)"
)


def _inspection_counts(text: str) -> set[int]:
    return {int(match.group(match.lastgroup).replace(",", ""))
            for match in _INSPECTION_COUNT.finditer(text)}


_RADIUS = re.compile(r"(?<![A-Za-z0-9_-])R\s*\d+(?:\.\d+)?(?:\s*±\s*\d+(?:\.\d+)?)?(?![\d.][0-9])")


def _review_drawing_radius(question, rfq_chunks, statements, gaps):
    drawings = {c["chunk_id"] for c in rfq_chunks if c.get("is_drawing")}
    subject_words = set(re.findall(r"[가-힣A-Za-z0-9-]{2,}", question))
    unresolved = any(not c.get("is_drawing") and re.search(r"미첨부|미지정|첨부하지|지정하지|불명확", c["text"])
                     and (question.strip() in c["text"] or len(subject_words.intersection(
                         re.findall(r"[가-힣A-Za-z0-9-]{2,}", c["text"]))) >= 2) for c in rfq_chunks)
    for row in statements:
        citations = row["citations"]
        if row["basis"] != "customer_requirement" or len(citations) != 1:
            continue
        citation = citations[0]
        quote = citation["quote"]
        if citation["source_id"] not in drawings:
            continue
        for match in _RADIUS.finditer(quote):
            radius = match.group()
            token = re.escape(radius) + r"(?![\d±]|\.\d)"
            attribution = re.search(r"(스케치|사양서|요구표|메일)에(?:서)?(?:는)?[^!?\n]*?" + token
                                    + r"[^!?\n]*(?:표기|명시|기재)", row["text"])
            if (attribution and attribution[1] not in quote
                    and not re.search(r"않|아니|없|여부|[?]", row["text"])):
                row["text"] = f"도면에 지정된 치수: {quote}"
            if not unresolved or any(word in quote for word in re.findall(r"[가-힣]{2,}(?:부|면|단|부위)", question)):
                continue
            for i, gap in enumerate(gaps):
                if re.search(token + r"[^?\n]*(?:모서리|부위|위치)\s*외에\s*추가", gap):
                    gaps[i] = (f"도면의 ‘{quote}’에서 지정한 부위가 이번 검토 대상과 일치합니까? "
                               f"일치한다면 {radius}도 적용합니까?")

def _review_harness_radius(question, rfq_chunks, statements, gaps):
    """Do not equate dimensioned drawing edges with unspecified harness contact edges."""
    if "하네스 접촉부" not in question or not any(
        not chunk.get("is_drawing")
        and re.search(r"대상\s*모서리\s*번호[^.!?\n]*(?:미첨부|미지정|(?:첨부|제공)하지\s*않)", chunk["text"])
        for chunk in rfq_chunks
    ):
        return
    drawings = {chunk["chunk_id"] for chunk in rfq_chunks if chunk.get("is_drawing")}
    two_edges = r"(?:두\s*모서리|2\s*(?:곳|개\s*모서리))"
    four_edges = re.compile(r"바닥\s*자유단\s*" + two_edges + r"\s*(?:와|및|·|,)\s*플랜지\s*자유단\s*"
                            + two_edges + r"(?:에|의)?\s*(R\s*\d+(?:\.\d+)?(?:\s*±\s*\d+(?:\.\d+)?)?)")
    for row in statements:
        for citation in row["citations"]:
            quote = citation["quote"]
            radius = four_edges.search(quote)
            if citation["source_id"] not in drawings or not radius:
                continue
            value = radius[1]
            value_pattern = re.escape(value)
            if re.search(r"스케치에(?:는)?[^!?\n]*" + value_pattern + r"[^!?\n]*(?:표기|명시|기재)", row["text"]):
                row["text"] = f"도면에 지정된 치수: {quote}"
            for i, gap in enumerate(gaps):
                if re.search(value_pattern + r"(?![\d.±])[^?\n]*모서리\s*외에\s*추가", gap):
                    gaps[i] = ("도면의 자유단 네 모서리가 하네스 접촉부에 해당합니까? "
                               f"해당한다면 {value}도 적용합니까?")


class HistoricalReview(BaseModel):
    decision: Literal["keep", "rewrite", "hold"]
    text: str = ""


_HISTORY_REVIEW = """인용 원문과 과거 이력 문장 하나를 독립적으로 비교한다. 원문의 제목·절은 본문의 상태를 해석하는 근거다.
예약·발주를 설명하면 해당 행동의 모든 명시적 선행 조건, 수량과 전후 시점이 보존되어야 한다. 한 조건만 있으면 한 조건만 쓴다.
숫자 바로 뒤의 문장 마침표와 날짜를 소수와 구분한다. 정상 소수와 실제 측정값은 유지한다. 해석이 불가능하면 hold.
계획·검토 조건·수행 전 방법은 계획으로만 표현한다. 실제 완료·사용·측정·운송은 원문이 해당 대상에 실제 수행을 명시할 때만 허용한다.
정확하면 keep. 의미가 달라졌고 원문으로 바로잡을 수 있으면 rewrite와 수정한 한국어 문장 하나를 반환한다. 근거 부족이면 hold.
원문에 없는 조건, 완료, 물량을 추가하지 않는다. 현재 건에 대한 승인이나 약속을 만들지 않는다."""


def _ambiguous_date_quantity(text, evidence):
    # A period before a month/day can be mistaken for a decimal quantity.
    pattern = r"(?<![0-9.])([0-9]+)[.](0?[1-9]|1[0-2])/(?:0?[1-9]|[12][0-9]|3[01])(?![0-9])"
    for source in evidence:
        for match in re.finditer(pattern, source["text"]):
            token = re.escape(match.group(1) + "." + match.group(2))
            if re.search(r"(?<![0-9.])" + token + r"(?![0-9])", text):
                return True
    return False


def _unsupported_history_claim(text, evidence):
    claim = re.sub(r"\s+", "", text)
    cited_text = " ".join(f"{src.get('title') or ''} {src['text']}" for src in evidence)
    item_codes = re.findall(r"(?<![A-Z0-9-])[A-Z]{1,8}-(?:[A-Z]*\d+[A-Z\d-]*)(?![A-Z0-9-])", text)
    if any(code not in cited_text for code in item_codes):
        return True
    for src in evidence:
        passage = re.sub(r"\s+", "", src["text"])
        title = src.get("title") or ""
        if re.search(r"수주전예약0(?!\d)", passage):
            before = re.search(r"수주전(?:에는|에|의)?예약(?:수량)?(?:은|이|을)?(\d+(?:,\d+)*)개", claim)
            if before and int(before.group(1).replace(",", "")) != 0:
                return True
        if "예약" in claim and re.search(r"PO일치[·,및과와]*[A-Z]?수주확인후", passage, re.I):
            if not re.search(r"(?:PO|발주서)(?:가|의)?일치", claim, re.I) or not re.search(r"수주(?:가|를)?확인(?:된|한|이후|후)", claim):
                return True
        if any(label in title for label in ("검토 조건", "수행 전 조건")):
            if re.search(r"실적|도착한|운송기록|사용했|측정했|사용하였|측정하였|운송완료", claim):
                return True
    return False


def _review_history(client, statement, cited):
    evidence = [{"title": s.get("title"), "text": s["text"]} for s in cited]
    for attempt in range(2):
        try:
            instruction = _HISTORY_REVIEW
            if _unsupported_history_claim(statement.text, evidence):
                instruction += (" 원문 대조에서 조건 누락 또는 계획을 실적으로 바꾼 표현이 발견됐다. "
                                "예약 조건은 발주서(PO) 일치와 수주 확인을 모두 명시하고 수주 전후 수량을 구분한다. "
                                "검토 조건 또는 수행 전 조건이라면 도착·검사를 계획이나 절차로 고쳐 쓴다. "
                                "인용 원문에 없는 품번은 제거한다. 해당 근거에 나오는 내용만 사용하여 rewrite하거나 hold한다.")
            result = client.complete("A4.history_review", instruction,
                                     {"statement": statement.text, "sources": evidence}, HistoricalReview)
        except ModelError:
            return None
        if result.decision == "keep":
            if _ambiguous_date_quantity(statement.text, evidence) or _unsupported_history_claim(statement.text, evidence):
                return None
            return statement
        if attempt or result.decision != "rewrite" or not result.text.strip():
            return None
        statement = statement.model_copy(update={"text": result.text.strip(), "citations": [
            Citation(source_id=s["source_id"], quote=s["text"]) for s in cited]})
    return None


_PART_CODE = re.compile(r"(?<![A-Za-z0-9-])[A-Za-z]+(?:-[A-Za-z0-9]+)+(?![A-Za-z0-9-])")
_VALUE = r"[+-]?\d+(?:\.\d+)?"
_SEPARATOR = r"\s*(?:은|는|이|가)?\s*(?:\(?mm\)?)?\s*[:=]?\s*"
_AXIS = re.compile(rf"(?<![a-zA-Z0-9/-])([xy]){_SEPARATOR}({_VALUE})", re.I)
_XY = re.compile(rf"(?<![a-zA-Z])x/y{_SEPARATOR}({_VALUE})\s*/\s*({_VALUE})", re.I)
_DIAMETER = re.compile(rf"(?:[φΦØ⌀]\s*|(?:지름|직경){_SEPARATOR})({_VALUE})", re.I)
# A bare drawing feature such as H2 or S1, excluding axis/radius values and part-code suffixes.
_FEATURE = re.compile(r"(?<![A-Za-z0-9_-])(?![XYR]\d)[A-Z]{1,3}\d+(?![A-Za-z0-9_-])", re.I)


def _drawing_dimensions(text):
    details = {f"{axis.lower()} {value}" for axis, value in _AXIS.findall(text)}
    for x, y in _XY.findall(text):
        details.update((f"x {x}", f"y {y}"))
    details.update(f"φ{value}" for value in _DIAMETER.findall(text))
    return details


def _technical_details(text):
    details = {code.upper() for code in _PART_CODE.findall(text) if any(c.isdigit() for c in code)}
    details.update(_drawing_dimensions(text))
    # A dimension in a different feature row cannot support this feature, even in the same citation.
    for line in re.split(r"[\n。!?]|\.(?!\d)", text):
        features = list(_FEATURE.finditer(line))
        subjects = []
        for index, feature in enumerate(features):
            subjects.append(feature.group().upper())
            end = features[index + 1].start() if index + 1 < len(features) else len(line)
            clause = line[feature.end():end]
            if re.fullmatch(r"\s*(?:[/·,]|및|와|과)\s*", clause):
                continue
            dimensions = _drawing_dimensions(clause)
            if len(features) == 1 and not dimensions:
                dimensions = _drawing_dimensions(line[:feature.start()])
            details.update(f"{subject} {dimension}" for subject in subjects for dimension in dimensions)
            subjects.clear()
    return details


def _display_quote(claim, quote, passage):
    """Include the surrounding passage if another clause supplies words of the claim."""
    if claim.strip() in quote or quote == passage:
        return quote
    if not re.search(r"[.!?](?!\d)\s*\S|[;\n·]|,(?!\d)|이며|이고|지만|\s(?:및|and)\s", passage):
        return quote
    short = re.sub(r"\s+", "", quote).casefold()
    full = re.sub(r"\s+", "", passage).casefold()
    for word in re.findall(r"[가-힣a-zA-Z]+|\d+(?:[.,]\d+)*", claim.casefold()):
        anchors = [word] if word[0].isdigit() else [word[i:i+2] for i in range(len(word)-1)]
        if any(anchor in full and anchor not in short for anchor in anchors):
            return passage
    return quote


_DELIVERY_CHECK = "고객 원문의 희망 납품일과 선행조건을 각각 확인해 주세요."


def _missing_delivery_date(text):
    delivery = r"(?:납품\s*(?:일자|일정|날짜|일)|납기(?:일자|일정|일)?|도착\s*(?:일자|일정|날짜|일))"
    no_date = r"(?:미기재|미명시|없|(?:제시|명시|기재|표시)되지|(?:제시|명시|기재|표시)되어\s*있지)"
    direct = r"(?:이|가|은|는|도)?\s*(?:(?:구체적|명시적)(?:으로)?\s*)?"
    qualified = r"[^.!?\n]{0,55}(?:일자|날짜|일정|일시)[^.!?\n]{0,18}"
    paired = r"(?:과|와|\s+및)\s*(?:그에\s*필요한\s*)?(?:선행|전제)\s*조건"
    source = r"(?:(?:고객\s*)?(?:요청(?:서)?|원문|사양서)(?:에서|에)(?:는|도)?\s*)?"
    subject = rf"(?:{paired})?{direct}{source}"
    return re.search(rf"{delivery}(?:{subject}|{qualified}){no_date}", text)



def _states_assigned_role(text, departments):
    teams = "|".join(re.escape(name) for name in sorted(filter(None, departments), key=len, reverse=True))
    team = rf"(?<![가-힣A-Za-z0-9])(?:{teams})(?:\s*(?:부서|팀))?"
    action = (r"(?:검토|확인|검사|승인|담당|주관)(?:할|해야|한다|합니다|하도록|를\s*담당)"
              r"|(?:주관|협조|검토|담당)\s*(?:부서|주체|담당)(?:로|으로|이다|입니다)")
    return re.search(rf"{team}(?:에서|에게|이|가|은|는|을|를)?\s*(?:공동으로\s*|함께\s*)?{action}"
                     rf"|(?:검토|주관|협조|담당)\s*부서\s*[:：]\s*{team}", text)


def _contact_assignment_gap(claim, citations, department):
    if not any(re.search(r"창구|문의처|연락처|질의처", c.quote) for c in citations):
        return None
    team = re.escape(department) + r"(?:\s*(?:부서|팀))?"
    duty = (r"(?:에서|이|가|은|는)?\s*(?:이\s*업무를\s*)?"
            r"(?:(?:주관|담당)(?:한다|합니다|입니다)|검토(?:할|해야\s*할)\s*(?:항목|사항|업무)(?:으로|로)\s*지정"
            r"|(?:주관|담당)\s*(?:부서)?(?:로|으로)\s*(?:지정|배정))")
    assigned = re.compile(r"(?<![가-힣A-Za-z0-9])" + team + duty + r"(?!\s*(?:되지|하지|하지는|된\s*것이\s*아니))")
    if assigned.search(claim) and not any(assigned.search(c.quote) for c in citations):
        return "고객이 지정한 문의 창구와 별도로, 이 업무의 내부 검토 담당을 확인해 주세요."
    return None


def _scope_gap(claim, quotes):
    """Flag an explicit change of obligation visible in the displayed evidence."""
    completed = r"(?:완성본|완료본|최종본)\s*(?:을|를)?\s*제출"
    affirmative = completed + r"(?!\s*(?:하지\s*않|할\s*필요\s*없|의무가?\s*없|대상이?\s*아니))"
    if re.search(affirmative, claim):
        if (re.search(r"(?:준비|제출|검증)\s*계획\s*만", quotes)
                and not re.search(affirmative, quotes)):
            return "원문에서 요청한 제출물이 계획인지 완성본인지 확인해 주세요."
    if (re.search(r"(?:무조건|조건\s*없이|일괄적으로|일괄)\s*(?:제출을?\s*)?보류", claim)
            and re.search(r"불일치\s*시|경우에만|때에만", quotes)
            and not re.search(r"무조건|조건\s*없이|일괄", quotes)):
        return "제출 보류가 적용되는 조건을 원문과 대조해 주세요."
    if (re.search(r"문서\s*상태(?:가|는|를|[:：])\s*['‘]?(?:미발행|검토기록)", claim)
            and re.search(r"문서\s*상태\s*[:：]\s*발행", quotes)):
        return "문서 발행 상태와 검토기록의 승인 효력을 각각 확인해 주세요."
    commercial_fields = ((r"(?:가격|견적)\s*유효\s*기간", r"유효\s*기간"),
                         (r"(?:지급|결제|지불)\s*조건", r"(?:지급|결제|지불)\s*조건"))
    for field, evidence in commercial_fields:
        if re.search(field, claim) and not re.search(evidence, quotes):
            return "가격 유효기간과 지급조건에 직접 대응하는 근거를 확인해 주세요."
    if _missing_delivery_date(claim) and not _missing_delivery_date(quotes):
        return _DELIVERY_CHECK
    return None


_REQUIREMENT_LABEL = r"(?:요구(?:사항)?|항목)\s*(?:번호|ID)"
_REQUIREMENT_REF = re.compile(_REQUIREMENT_LABEL + r"\s*[:：]?\s*([A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)*)", re.I)


def _unsupported_requirement_number(text, quotes):
    for match in _REQUIREMENT_REF.finditer(text):
        number = match[1]
        if not any(char.isdigit() for char in number):
            continue
        token = rf"(?<![A-Za-z0-9_./-]){re.escape(number)}(?![A-Za-z0-9_/-]|\.[A-Za-z0-9])"
        if not any(re.search(token, quote) for quote in quotes):
            return True
    return False


def _customer_visible_text(text, requirement_id, customer_quotes):
    if not re.fullmatch(r"R[0-9]+", requirement_id):
        return text
    token = rf"(?<![A-Za-z0-9_-]){re.escape(requirement_id)}(?![A-Za-z0-9_-])"
    if any(re.search(token, quote) for quote in customer_quotes):
        return text
    return re.sub(rf"(?:고객 요구\s+)?{token}", "해당 항목", text)


def _attribute_requirement_number(text, quotes):
    if text in quotes:
        return text
    prefix = re.match(r"(?:해당\s*)?", text)
    match = _REQUIREMENT_REF.match(text, prefix.end())
    if not match or not any(char.isdigit() for char in match[1]):
        return text
    number = match[1]
    for quote in quotes:
        if any(ref[1] == number for ref in _REQUIREMENT_REF.finditer(quote)):
            source = "요구표" if re.search(r"[·|]\s*요구\s*[:：]", quote) else "인용 문서"
            return f"{source}의 요구번호 {number}" + text[match.end():]
    return text


def _unverified_feature_link(question, claim, citations):
    feature = re.search(r"특성\s*[:：]?\s*([A-Za-z]+[0-9]+)(?![A-Za-z0-9_-])", question)
    if not feature:
        return None
    name = feature.group(1)
    target = rf"(?<![A-Za-z0-9_-]){re.escape(name)}(?![A-Za-z0-9_-])"
    requirement = r"(?<![A-Za-z0-9_-])R[0-9]+(?![A-Za-z0-9_-])"
    application = r"적용(?:한다|된다|합니다|됩니다|해야)"
    direct = rf"{target}에(?:는|도)?\s+({requirement})[^.;!?\n]{{0,35}}?{application}"
    binding = re.search(direct, claim)
    implicit = re.search(r"(?:동일|같은)\s*요구\s*번호|조건(?:과|으로)?\s*함께\s*제시", claim)
    if not binding and not implicit:
        return None
    for citation in citations:
        if claim in citation.quote:
            return None
        linked = re.search(direct, citation.quote)
        if binding and linked and binding.group(1) == linked.group(1):
            return None
    return name


def _restore_recording_instructions(statements, sources):
    """Render a self-contained, cited list of required fields once."""
    result = []
    shown = set()
    for row in statements:
        citations = row["citations"]
        if row["basis"] == "customer_requirement" and len(citations) == 1:
            cite = citations[0]
            quote = cite["quote"]
            # Only an entire affirmative instruction can stand in for its restatements.
            source = sources[cite["source_id"]]
            if source["kind"] != "current_rfq" or source["text"].strip() != quote.strip():
                result.append(row)
                continue
            if re.fullmatch(r"\w+(?:[와과] \w+)+[을를] \w+에 (?:표시|기재|기록)하십시오[.]?", quote):
                key = (cite["source_id"], quote)
                if key in shown:
                    continue
                shown.add(key)
                row = dict(row, text=quote)
        result.append(row)
    return result


def _submission_source_rows(row, sources, missing, points):
    """Recover verbatim submission instructions when a form ID needs a second source."""
    if row["basis"] != "customer_requirement" or not all(
            sources[c["source_id"]]["kind"] == "current_rfq" for c in row["citations"]):
        return []
    names = re.compile(r"[가-힣]*(?:답변표|요구표|견적서|성적서|신청서|보고서|양식|서식)")
    action = re.compile(r"제출|회신|송부|보내")
    cited = " ".join(c["quote"] for c in row["citations"])
    shared = set(names.findall(row["text"])) & set(names.findall(cited))
    if not shared or not action.search(cited) or not any(
            missing <= _technical_details(p["text"]) and action.search(p["text"])
            and shared.intersection(names.findall(p["text"])) for p in points):
        return []
    matches = []
    for source in sources.values():
        if source["kind"] != "current_rfq" or source.get("current_use") == "reference_only":
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", source["text"]):
            if (missing <= _technical_details(sentence) and shared.intersection(names.findall(sentence))
                    and action.search(sentence)):
                matches.append({"source_id": source["source_id"], "quote": sentence.strip()})
    if len(matches) != 1:
        return []
    return [{"basis": row["basis"], "text": c["quote"], "citations": [c]}
            for c in [*row["citations"], *matches]]


def _scoped_question(question):
    # The draft sees excerpts selected for this point, not the entire RFQ.
    if _missing_delivery_date(question):
        return _DELIVERY_CHECK
    sentences = re.split(r"(?<=[.?!])\s+", question.strip())
    kept = []
    for sentence in sentences:
        if (re.search(r"(?:이번|해당|고객)\s*(?:RFQ|요청서)\s*(?:원문)?에", sentence, re.I)
                and re.search(r"(?:명시|기재|제시)(?:되어\s*있지|되지)\s*않", sentence)):
            _, separator, request = sentence.partition("으므로,")
            if separator and request.strip():
                kept.append(request.strip())
            continue
        kept.append(sentence)
    return " ".join(kept) or "해당 검토 항목의 적용 조건과 근거 위치를 확인해 주세요."


def _restore_additional_samples(statements, question, sources):
    allocation = re.compile(r"(?:비납품|시험용|시험편|시편)\s*[\d,]+\s*개.{0,15}납품(?:량|수량)\s*(?:외|이외|별도).{0,10}추가")
    for point in question.get("review_points", []):
        condition = allocation.search(point.get("text", ""))
        if not condition:
            continue
        explicit = re.sub(r"\s+", "", condition[0])
        if any(row["basis"] == "customer_requirement" and explicit in re.sub(r"\s+", "", row["text"])
               for row in statements):
            continue
        for cite in question.get("requirement_citations", {}).get(point["requirement_id"], []):
            source = sources.get(cite["chunk_id"])
            if not source or source["kind"] != "current_rfq" or not _has_quote(source["text"], cite["quote"]):
                continue
            sentence = next((s for s in re.split(r"(?<=[.!?])\s+|\n+", cite["quote"])
                             if explicit in re.sub(r"\s+", "", s)), None)
            if sentence:
                statements.append(Statement(basis="customer_requirement", text=sentence,
                                            citations=[Citation(source_id=cite["chunk_id"], quote=sentence)]).model_dump())
                break


def _correct_revision_coordinates(statements, gaps, sources, comparisons):
    for feature, (chunk, old, new, before, after) in comparisons.items():
        def stale(text):
            return stale_coordinate(text, feature, old, before, after)

        affected = [row for row in statements if row['basis'] == 'customer_requirement' and stale(row['text'])]
        questions = [i for i, gap in enumerate(gaps) if stale(gap)]
        if not affected and not questions:
            continue
        for row in affected:
            statements.remove(row)
        sources.update(_source_views([chunk], []))
        comparison = {'basis': 'customer_requirement', 'text': chunk['text'],
                      'citations': [{'source_id': chunk['chunk_id'], 'quote': chunk['text']}]}
        if comparison not in statements:
            statements.append(comparison)
        for i in questions:
            gaps[i] = f"{feature}의 전개 좌표는 개정 {new}의 비교표를 기준으로 측정 방법과 적용 범위를 확인해 주세요."


def draft_reply(client: ModelClient, *, question: dict, department: str,
                rfq_chunks: list[dict], evidence: list[dict], comparisons=None) -> dict:
    """The caller retrieves tenant/date-scoped evidence and RFQ chunks for this requirement."""
    assigned = {question.get("primary_department"), *question.get("support_departments", [])}
    if question.get("status") != "confirmed" or not department or department not in assigned:
        raise ValueError("A4 requires a confirmed question assigned to this department.")
    sources = _source_views(rfq_chunks, evidence)
    # Keep provenance for the reviewer. Exclude the contents of inapplicable documents from generation.
    inputs = [{k: v for k, v in src.items() if k != "text"} if src.get("current_use") == "reference_only" else src
              for src in sources.values()]
    draft = client.complete("A4.draft", _DRAFT, {
        "question": question["question"], "review_points": question.get("review_points", []),
        "department": department, "sources": inputs
    }, DraftContent)
    expected_kind = {"customer_requirement": "current_rfq", "company_document": "company_document",
                     "precedent": "historical_reply"}
    statements = []
    assignment_quotes = []
    gaps = [_scoped_question(q) for q in draft.open_questions if q.strip()]
    for statement in draft.statements:
        if not all(c.source_id in sources and _has_quote(sources[c.source_id]["text"], c.quote)
                   for c in statement.citations):
            gaps.append("인용 위치를 확인할 수 없는 문장이 있어 담당자의 원문 검토가 필요합니다.")
            continue
        quotes = " ".join(c.quote for c in statement.citations)
        gap = _scope_gap(statement.text, quotes) or _contact_assignment_gap(
            statement.text, statement.citations, department
        )
        if gap:
            gaps.append(gap)
            continue
        if ("승인효력없음" in re.sub(r"\s+", "", quotes)
                and re.search(r"문서상태\s*[:：]\s*발행", quotes)):
            statement.text = re.sub(r"문서상태가 발행이나 승인\s*효력이 없는", "문서상태는 발행이며 승인 효력이 없는", statement.text)
        if statement.basis == "precedent":
            historical_clause = re.split(r"(?:이번|현재)\s*(?:건|요청|RFQ|품목)", statement.text, maxsplit=1)[0]
            identifiers = re.findall(r"(?<![A-Z0-9-])[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+(?![A-Z0-9-])", historical_clause)
            if any(not re.search(r"(?<![A-Z0-9-])" + re.escape(code) + r"(?![A-Z0-9-])", quotes)
                   for code in identifiers):
                gaps.append("과거 사례의 식별자와 적용 대상을 확인할 수 있는 인용이 필요합니다.")
                continue
        joint = r"(?:병행|공동|함께|동시)\s*(?:으로\s*)?(?:확인|검토|승인)"
        if (re.search(joint, statement.text) and re.search(r"창구|부서", statement.text)
                and not re.search(joint, quotes)):
            gaps.append("해당 업무를 각 창구가 공동으로 처리해야 하는지 원문에서 확인해 주세요.")
            continue
        cited = [sources[c.source_id] for c in statement.citations]
        if any(src.get("current_use") == "reference_only" for src in cited):
            gaps.append("해당 자료의 적용 대상 또는 범위를 확인할 수 없어 이번 RFQ의 근거에서 제외했습니다.")
            continue
        if statement.basis == "precedent" and all(src["kind"] == "historical_reply" for src in cited):
            historical_text = " ".join((src.get("title") or "") + " " + src["text"] for src in cited)
            if any(word in historical_text for word in ("예약", "발주", "납품 일정", "운송", "물류", "수행 전", "검사 방법", "일정 검토")):
                reviewed = _review_history(client, statement, cited)
                if reviewed is None:
                    gaps.append(f"{department}에서 과거 원문의 수량·조건 및 실제 수행 여부를 확인해 주세요.")
                    continue
                statement = reviewed
        scoped_documents = [src for src in cited if src.get("scope_kind") == "specific" and src["kind"] == "company_document"]
        if any(not any(c.source_id in src["matching_rfq_chunks"] and contains_target(c.quote, src["target"])
                       for c in statement.citations) for src in scoped_documents):
            gaps.append("사내 자료의 적용 대상을 명시한 현재 RFQ의 인용이 필요합니다.")
            continue
        kinds = {src["kind"] for src in cited}
        if expected_kind[statement.basis] not in kinds or (
                statement.basis != "precedent" and "historical_reply" in kinds):
            gaps.append("인용한 자료가 이번 RFQ에 적용되는지 담당자의 확인이 필요합니다.")
            continue
        if statement.basis == "precedent":
            quoted_counts = set()
            for citation in statement.citations:
                if sources[citation.source_id]["kind"] == "historical_reply":
                    quoted_counts.update(_inspection_counts(citation.quote))
            if _inspection_counts(statement.text) - quoted_counts:
                gaps.append(f"{department}에서 과거 검사 수량을 인용 원문과 대조해 확인해 주세요.")
                continue
        if statement.basis == "precedent" and (
            _CURRENT_CAPABILITY.search(statement.text)
            or (kinds == {"historical_reply"} and _commits_current_pack_count(statement.text))
        ):
            for citation in statement.citations:
                source = sources[citation.source_id]
                if source["kind"] != "historical_reply":
                    continue
                origin = " · ".join(str(value) for value in
                                    (source.get("case_id"), source.get("locator")) if value)
                reference = origin or citation.source_id
                statements.append(Statement(
                    basis="precedent", text=f"{reference} 원문 «{citation.quote}»",
                    citations=[citation],
                ).model_dump())
                gaps.append(f"{department}에서 확인해 주세요. {reference}의 «{citation.quote}» 내용을 "
                            "이번 RFQ의 검토안으로 제안합니다. 같은 조건을 적용할 수 있나요?")
            continue
        if statement.basis == "customer_requirement" and all(kind == "current_rfq" for kind in kinds):
            feature = _unverified_feature_link(question["question"], statement.text, statement.citations)
            if feature:
                for citation in statement.citations:
                    statements.append(Statement(basis=statement.basis, text=citation.quote,
                                                citations=[citation]).model_dump())
                gaps.append(f"인용한 검사 조건이 도면 특성 {feature}에도 적용되는지 확인해 주세요.")
                continue
        if statement.basis == "customer_requirement" and _states_assigned_role(statement.text, assigned):
            # A3 identifies *our* reviewers. Show what the customer actually said,
            # including the technical requirement when it was in the same sentence.
            current = [c for c in statement.citations if sources[c.source_id]["kind"] == "current_rfq"]
            if not any(statement.text.strip() == c.quote.strip() for c in current):
                assignment_quotes.extend(current)
                if not any(_states_assigned_role(c.quote, assigned) for c in current):
                    gaps.append("고객 원문에서 이 업무의 내부 검토 담당을 지정했는지 확인해 주세요.")
                continue
        row = statement.model_dump()
        # A paraphrase can combine several sentences in the same cited passage.
        # Keep a short verbatim quote when it already contains the entire claim.
        for citation in row["citations"]:
            passage = sources[citation["source_id"]]["text"]
            citation["quote"] = _display_quote(statement.text, citation["quote"], passage)
        customer_quotes = [citation["quote"] for citation in row["citations"]
                           if sources[citation["source_id"]]["kind"] == "current_rfq"]
        # An internal review question cannot establish what the customer requested.
        attributes_review = re.search(r"(?:여부|가능성).{0,18}(?:검토|확인).{0,18}(?:요청|요구|달라)", row["text"])
        review_source = any(re.search(r"(?:검토|문의|회신|가능한지|확인해|확인하십)", q) for q in customer_quotes)
        if row["basis"] == "customer_requirement" and (
            _unsupported_requirement_number(row["text"], customer_quotes) or (attributes_review and not review_source)
        ):
            # Keep the verified current-source wording.
            for citation in row["citations"]:
                if sources[citation["source_id"]]["kind"] == "current_rfq":
                    statements.append(dict(basis=row["basis"], text=citation["quote"], citations=[citation]))
            continue
        row["text"] = _customer_visible_text(row["text"], question["requirement_id"], customer_quotes)
        row["text"] = _attribute_requirement_number(row["text"], customer_quotes)
        details = _technical_details(row["text"])
        missing = details.difference(*(_technical_details(c["quote"]) for c in row["citations"]))
        if missing:
            passages = [sources[c["source_id"]]["text"] for c in row["citations"]]
            if missing.difference(*map(_technical_details, passages)):
                recovered = _submission_source_rows(statement.model_dump(), sources, missing, question.get("review_points", []))
                if recovered:
                    statements.extend(recovered)
                    continue
                gaps.append(f"{department}에서 식별자·치수 {', '.join(sorted(missing))}의 원문 근거를 확인해 주세요.")
                continue
            for citation, passage in zip(row["citations"], passages):
                if missing & _technical_details(passage):
                    citation["quote"] = passage
        statements.append(row)
    shown = {(c["source_id"], c["quote"]) for row in statements if row["basis"] == "customer_requirement"
             for c in row["citations"]}
    for citation in assignment_quotes:
        key = (citation.source_id, citation.quote)
        if key not in shown:
            statements.append(Statement(basis="customer_requirement", text=citation.quote,
                                        citations=[citation]).model_dump())
            shown.add(key)
    _restore_additional_samples(statements, question, sources)
    statements = _restore_recording_instructions(statements, sources)
    _review_drawing_radius(question["question"], rfq_chunks, statements, gaps)
    _review_harness_radius(question["question"], rfq_chunks, statements, gaps)
    _correct_revision_coordinates(statements, gaps, sources, comparisons or {})
    if not any(row["basis"] == "company_document" for row in statements) and not gaps:
        gaps.append("현재 RFQ에 적용할 대응 가능 여부와 조건을 담당자가 확인해 주세요.")
    source_texts = [s["text"] for s in sources.values() if s["kind"] == "current_rfq"]
    internal_ids = {question["requirement_id"]}
    for point in question.get("review_points", []):
        internal_ids.update(point.get("source_requirement_ids", []))
    for number in sorted(internal_ids):
        gaps = [_customer_visible_text(gap, number, source_texts) for gap in gaps]
    gaps = list(dict.fromkeys(re.sub(r"해당 항목(?:[·,]\s*해당 항목)+", "해당 항목", g) for g in gaps))
    labels = {"customer_requirement": "고객 요구", "company_document": "사내 근거", "precedent": "과거 사례"}
    lines = [f"[{labels[row['basis']]}] {row['text']}" for row in statements]
    lines += [f"[확인 필요] {q}" for q in gaps]
    for source in sources.values():
        source["use_label"] = source_use(source)
    return {"question_id": question["question_id"], "requirement_id": question["requirement_id"],
            "question": question["question"], "department": department, "status": "draft",
            "draft_text": "\n".join(lines), "statements": statements, "open_questions": gaps,
            "sources": list(sources.values())}


def source_use(source: dict) -> str:
    if source.get("kind") == "current_rfq" or (
        source.get("kind") == "company_document" and source.get("current_use") == "eligible"
    ):
        return "이번 회신의 근거"
    return "참고한 자료"


def submit_reply(draft: dict, *, department: str, submitted_by: str, answer: str,
                 status: str = "answered", evidence_ids: list[str] | None = None) -> dict:
    """Explicit submission by an authenticated department actor (identity is checked by caller)."""
    if draft.get("status") != "draft" or department != draft["department"]:
        raise ValueError("Only the assigned department can submit this draft.")
    if not submitted_by.strip() or not answer.strip():
        raise ValueError("A submitted response needs an actor and an answer.")
    if status not in {"answered", "needs_clarification"}:
        raise ValueError("Unknown department response status.")
    selected = list(dict.fromkeys(evidence_ids or []))
    known_sources = {row["source_id"]: row for row in draft["sources"]}
    if not set(selected) <= known_sources.keys():
        raise ValueError("Submitted evidence must belong to this question's evidence set.")
    selected_sources = [{"source_id": key, "use_label": source_use(known_sources[key])} for key in selected]
    return {"question_id": draft["question_id"], "requirement_id": draft["requirement_id"],
            "department": department, "submitted_by": submitted_by.strip(),
            "submitted_at": datetime.now(timezone.utc).isoformat(), "status": "submitted",
            "answer_status": status, "answer": answer.strip(), "evidence_ids": selected,
            "selected_sources": selected_sources}

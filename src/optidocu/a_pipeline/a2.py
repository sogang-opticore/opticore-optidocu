"""Extract a sourced RFQ checklist and consolidate equivalent requirements across documents."""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from .revisions import compatible_revision_notes, drawing_headers
from itertools import combinations_with_replacement
from typing import Annotated, Literal

from pydantic import BaseModel, Field, SkipValidation

from .delivery import check_delivery_summary, delivery_merge_key
from .provider import ModelClient, ModelError

LOG = logging.getLogger(__name__)

Text = Annotated[str, Field(min_length=1)]
Kind = Literal["requirement", "drawing_identity", "drawing_review", "source_condition"]
_CONTEXT_KINDS = {"source_condition", "drawing_identity"}


class _Quote(BaseModel):
    source_id: Text
    quote: Text


class _Item(BaseModel):
    text: Text
    kind: Kind
    citation: _Quote
    review_request: _Quote | None = None


class _TextItem(_Item):
    supporting_citations: list[_Quote] = Field(default_factory=list)


class _Extraction(BaseModel):
    # Keep the advertised item schema. Validate each candidate separately so a
    # malformed sibling cannot erase otherwise attributable requirements.
    items: list[SkipValidation[_Item]]


class _TextExtraction(BaseModel):
    items: list[SkipValidation[_TextItem]]


class _Pair(BaseModel):
    left: Text
    right: Text


class _Dependency(BaseModel):
    requirement_id: Text
    condition_id: Text


class _Comparison(BaseModel):
    equivalent: list[_Pair]
    conflicting: list[_Pair]
    dependencies: list[_Dependency] = Field(default_factory=list)


_EXTRACT = """고객 RFQ 요구의 원자적 체크리스트를 한국어로 추출한다. 표 한 행에 납품 대상과 식별 정보·측정값·증빙 문서가 열거되면 각 조건과 제출 시점을 본문에 보존한다. 기한과 함께 제출 경로·수신처·지정 산출물이나 서식이 있으면 각각 요구 본문에 남긴다. 이미 다른 요구 본문과 원문 인용에 있는 동일 조건은 반복하지 않는다. 견적·전망·주문을 나눠 제시한 수량표는 각 수량의 용도를 요약에 남긴다. 명시된 0도 값이므로 단위와 주문 상태를 보존하고, 미기재나 미확정에서 0을 추정하지 않는다. 메일 본문, 표의 각 행과 첨부에서
고객이 실제로 요청한 모든 독립된 행동·산출물·회신 조건을 분리한다. 품번, 수치, 단위, 조건, 기한을
정확히 보존하고 현재 조직이나 정답을 추측하지 않는다. 같은 문장에서 수량과 성적서처럼 독립적으로
답할 수 있는 요청은 각각 항목으로 만든다. 제출·납품 요청과 제출·납품 가능 여부 문의를 구분한다.
한 의무에 명시된 한정 조건은 그 의무와 함께 기록한다. 대상마다 검사·판정 시점이 다르면 각 대상과
시점의 대응을 보존한다. 없는 시점은 추측하지 않는다. 별도 행이나 문장에 개정, 적용 대상, 검사 조건
등 중요한 적용 기준만 명시되고 그 자체에 대한 회신 요청이 없으면 source_condition으로 분리한다.
단순 인사·목차·파일명·내부 설명은 제외한다. text는 자립적인 요구 문장, citation.quote는 이를
뒷받침하는 source_id 한 개의 연속된 원문 그대로다(요약, 줄임표, 따옴표 추가 금지).
도면은 품번·개정(drawing_identity), 고객이 명시적으로 검토를 요청한 치수·검사 조건(drawing_review), 도면 사용 제한(source_condition)만
허용한다. 도면의 모든 단순 기재 치수를 요구로 해석하지 않는다. drawing_review라면 review_request에
명시적 요청 문구의 source_id와 연속 인용을 반드시 제시한다. 다른 항목의 review_request는 null.
context는 앞선 메일·첨부에 실제로 등장한 요청 인용이다. context만으로 새 항목을 만들지 말고
해당 sources에서만 citation을 선택한다. 근거가 없으면 items 빈 목록이 가능하다."""

_MAINTAINED_DRAWING_CONDITIONS = """이번 sources는 도면뿐이다. 일반 도면 항목은 drawing_identity 또는 drawing_review로 기록한다. 도면을 읽을 때 따를 자료 우선순위와 이 도면으로 입증할 수 없는 사항은 source_condition으로 빠짐없이 기록한다. 같은 주석 안에 두 제한이 있으면 양쪽을 함께 인용한다. 독립 회신 요구를 생성하지 않는다. context의 유지 요청마다 대응하는 도면 조건을 찾아 kind=drawing_review로 기록하고 review_request에 그 요청의 source_id와 quote를 넣는다. 고객이 소재·형상·치수 등 특정 대상을 유지하도록 명시한 경우 해당 요청과 도면을 대조한다.
요청 대상에 직접 대응하는 기준값·공차·적용 시점이 도면에 있으면 drawing_review의 text에 함께 기록한다.
citation에는 대응을 보여주는 도면 원문을, review_request에는 고객이 확인·유지·회신 등을 요청하는 구절을 인용한다. 도면 자체의 주석을 요청으로 인용할 때는 검토할 행동까지 포함한다. 좌표·공차·형상 표기만 있는 행은 요청을 입증하지 못한다.
도면 인용 한 곳에서 확인되는 사실만 한 항목에 쓴다. 개별 형상 행의 위치와 명목치는 단위가 좌표 앞에 적힌 경우를 포함해 도면 행의 표기를 그대로 복사한다. 명시된 각 형상의 위치·명목치를 유지 요청의 조건으로 남기고, 별도 행의 공차는 그 행에 적힌 대상 명칭 그대로 별도 조건으로 추출한다. 다른 대상의 조건을 옮기거나 관련 요청이 없는 치수를 새 요구로 만들지 않는다."""

_SUPPORTING_QUOTES = """일반 요구의 같은 납품·행동에 속한 조건이 서로 다른 원문에 있으면 주된 요청을 citation에, 추가 사실을 직접 뒷받침하는 현재 sources의 원문을 supporting_citations에 넣는다. 수량을 함께 쓰면 같은 출하의 수량 근거도 인용한다. 숫자만 같은 다른 대상이나 전망을 연결하지 않는다. 별도 근거가 필요 없으면 빈 목록이다.
고객이 도착을 희망하면 물량별 날짜와 목적지를 연결해 고객의 희망이라고 명시한다. 희망을 해당 날짜의 납품 지시나 공급자의 확약으로 바꾸지 않는다. 일자 회신을 별도로 요구한 경우에만 회신할 주체를 주어로 써서 ‘누가 어떤 일자를 회신해야 한다’고 적는다. 회신자가 명시된 축약형 표에서도 회신자와 수신자를 구별한다. 회신할 일자의 종류는 원문 명칭 그대로 보존하고 원문에 없는 대체 일자를 선택지로 덧붙이지 않는다.
고객이 지정한 사양서가 같은 품번·개정·공정의 요구를 구체화하면 그 원문에 명시된 상세 공정명, 종류·등급·색상, 수치·공차와 예외를 해당 요구의 text에 그대로 보존하고 사양서 구절을 인용한다. requirement를 작성할 때 ‘사양서에 따라 처리’로 끝내지 말고, 그 자리에서 어떤 사양으로 무엇을 해야 하는지 써라. source_condition을 별도로 출력하더라도 requirement.text 자체에 지정 사양을 넣는다. 다른 품목·개정의 조건이나 지정되지 않은 선택안은 옮기지 않는다. 재견적·변경 요청에서 현재 수량이 선행 요청과 별도의 추가분인지, 기존 수량을 포함한 총량인지 원문에 명시하면 대상 물량 요구의 text에 그 관계, 선행 요청 식별자, 수량과 용도를 보존한다. 발행구분이나 표 밖의 설명에 있더라도 그 문장을 직접 인용한다. 다른 요청행의 전망·총량·추가분으로 옮기지 않는다. 숫자 일치만으로 선행 관계를 추정하지 않는다."""

_COMPARE = """같은 고객 RFQ에서 추출한 후보를 비교한다. 품번·개정·대상·수량·단위·기한·적용 조건·산출물
모두가 같고 표현 또는 문서만 다른 중복 쌍을 equivalent에 넣는다. 도면 사용 제한(source_condition)은 그 도면을 근거로 치수·공정·시험을 판단하는 요구에 dependencies로 연결하고 무관한 요구에는 연결하지 않는다. 후보를 양방향으로 대조한다. 한쪽에만 있는 기재 항목이나 추가 행동이 있으면 두 행을 유지한다. 서로 다른 산출물 또는 조건을
한 항목으로 합치지 않는다. 동일 대상·속성·시점에 양립할 수 없는 조건을 지시하면 conflicting에
넣는다. 메일과 첨부 중 우선순위를 임의로 정하지 않는다. 서로 다른 기준이 같은 대상의 동일한 검토에
적용될 수 없으면 conflicting에 두 원문 항목을 모두 연결한다. dependencies에는 고객 회신 요구의
requirement_id와 이에 실제 영향을 주는 별도 source_condition 또는 drawing_identity의 condition_id를
기록한다. 같은 파일·품번에 있다는 이유로 무관한 납기나 산출물에 연결하지 않는다.
사용 공정·검사 결과를 보고하도록 한 요구와 그 대상 도면의 공정·검사 기준 식별자가 대응하면 dependencies에 연결한다. 도면 기준과 실제 수행 결과를 구분하고, 같은 품번만으로 실제 사용이나 승인을 추정하지 않는다. 확실하지 않은 쌍은 생략한다. ID는 이번 입력에 있는 값을 사용한다."""


def _batches(rows: Iterable[dict], budget: int):
    batch, size = [], 0
    for row in rows:
        cost = len(json.dumps(row, ensure_ascii=False))
        if batch and size + cost > budget:
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += cost
    if batch:
        yield batch


def _model_rows(sources: dict) -> list[dict]:
    rows = []
    for key, source in sources.items():
        # Long individual customer table rows or parsed email paragraphs can exceed the chunk target.
        content = source["text"]
        for start in range(0, len(content), 7000):
            rows.append({
                "id": key, "filename": source.get("filename", ""), "section": source.get("section", []),
                "drawing": bool(source.get("is_drawing")), "text": content[max(start - 300, 0):start + 7000],
            })
    return rows


def _citation(cite: _Quote, allowed: dict[str, list[str]], sources: dict) -> dict:
    text = cite.quote.strip()
    # Name the offending id: the message is both the error and the model's retry feedback.
    if cite.source_id not in allowed:
        raise ValueError(f"인용한 {cite.source_id}는 이번 입력의 sources에 없다. sources의 id만 인용한다")
    if not text:
        raise ValueError(f"{cite.source_id}의 인용문이 비어 있다")
    pattern = r"\s+".join(re.escape(part) for part in text.split())
    for excerpt in allowed[cite.source_id]:
        if match := re.search(pattern, excerpt):
            source = sources[cite.source_id]
            return {"chunk_id": source["chunk_id"], "quote": match.group(), "filename": source.get("filename", ""),
                    "section": source.get("section", []), "origins": source.get("origins", [])}
    raise ValueError(f"{cite.source_id}에서 quote의 연속 원문을 찾을 수 없다")


# Check explicit item counts; a part number or a duration such as "13개월" is not a count.
_ITEM_COUNT = re.compile(r"(?<![0-9A-Za-z_.,+-])([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*개"
    r"(?=$|[^\w]|(?=\d+(?:회|로트|상자))|입니다|이다|이며|이고|까지|씩|만|로|가|를|는|의|와|에|당)")
_FEASIBILITY = re.compile(r"가능\s*여부|할\s*수\s*있는지")
_ASSERTED_ACTION = re.compile(
    r"(?:제공|제출|납품|검사|측정)(?:을|를)?\s*"
    r"(?:확약|완료|가능합니다|가능하다|할\s*수\s*(?:있습니다|있다)|하겠습니다|합니다|한다|완료했습니다)"
    r"(?=\s*(?:[.!?。]|$))"
)


def _item_counts(text):
    return {Decimal(value.replace(",", "")) for value in _ITEM_COUNT.findall(text)}


# A bare zero in an explicitly labelled order count can carry 개 in prose.
_BARE_ORDER_ZERO = re.compile(r"확정\s*주문\s*(?:은|이|수량은|수량)?\s*0(?=\s*(?:$|[.,](?!\d)|[;\n]))")
_ORDER_ZERO_WITH_UNIT = re.compile(r"확정\s*주문\s*(?:은|이|수량은|수량)?\s*0\s*개(?=$|[^\w]|입니다|이며|이고|이다)")


# Compare explicit, affirmative order statements with role-specific evidence.
_COUNT_VALUE = r"(?<![\d.,+-])(\d+(?:,\d{3})*)\s*개"
_ORDER_ROLE = r"(확정\s*주문|신규\s*발주)"
_ORDER_ASSERTIONS = (
    re.compile(_COUNT_VALUE + r"(?:는|은|가|이)?\s*" + _ORDER_ROLE + r"\s*(?:입니다|이다)(?=[.!\s]|$)"),
    re.compile(_ORDER_ROLE + r"(?:은|는|이|가)?\s*" + _COUNT_VALUE + r"\s*(?:입니다|이다)(?=[.!\s]|$)"),
)


def _check_order_summary(text, quote):
    for index, pattern in enumerate(_ORDER_ASSERTIONS):
        for match in pattern.finditer(text):
            count, role = match.groups() if index == 0 else match.groups()[::-1]
            number = int(count.replace(",", ""))
            value = rf"(?<![\d.,])(?:{number}|{number:,})\s*개"
            if role.replace(" ", "") == "확정주문":
                confirmed = r"확정\s*주문(?:은|는|이|가)?\s*" + value
                if number and _BARE_ORDER_ZERO.search(quote) and not re.search(confirmed, quote):
                    raise ValueError("확정 주문 수량과 견적 수량을 구분해 주세요.")
                denied = value + r"(?:는|은)?\s*(?:구매\s*)?전망이며\s*확정\s*주문(?:/[\w]+)?[이가]?\s*아"
            else:
                denied = value + r"\s*신규\s*발주(?:라는\s*뜻)?[이가은는]?\s*아"
            if re.search(denied, quote):
                raise ValueError("전망 또는 견적 수량을 확정 주문이나 신규 발주로 바꾸지 마세요.")


# Infer an omitted piece unit only for the same labelled quantity in both
# sentences. A drawing ID, date or bare dimension is never quantity evidence.
_LABELLED_COUNT = re.compile(
    r"(?<![가-힣A-Za-z0-9])(?P<role>샘플|시제품|양산|연간|연)\s*(?:수량)?\s*[:：]?\s*"
    r"(?P<number>\d{1,3}(?:,\d{3})+|\d+)"
)
_COUNT_END = re.compile(r"(?:\s*(?:$|[,;·]|[.](?!\d)|/로트|예상|전망))")


def _allow_labelled_counts(claim, evidence):
    supported = {(m['role'], int(m['number'].replace(',', '')))
                 for m in _LABELLED_COUNT.finditer(evidence)
                 if _COUNT_END.match(evidence, m.end())}

    def normalize(match):
        role_value = (match['role'], int(match['number'].replace(',', '')))
        return match[0].removesuffix('개') if role_value in supported else match[0]

    return re.sub(_LABELLED_COUNT.pattern + r"\s*개", normalize, claim)


_LABELLED_UNIT_COUNT = re.compile(
    r"(?<![가-힣A-Za-z0-9])(?P<role>상자|박스|팔레트|파렛트|포대|양품|제품)\s*(?:수량|수)?\s*[:：]?\s*"
    r"(?P<number>\d+(?:,\d{3})*)(?!\d|[,.]\d)(?:\s*개(?!월|입)|(?=\s*(?:$|[·;|,]|\.(?!\d))))"
)


_NUMBER_THEN_PACKAGE = re.compile(
    r"(?<![\d.,+-])(?P<number>\d+(?:,\d{3})*)\s*(?P<role>상자|박스|팔레트|파렛트|포대)"
)


def _check_package_counts(claim, evidence):
    by_role = {}
    aliases = {"박스": "상자", "파렛트": "팔레트"}
    for pattern in (_LABELLED_UNIT_COUNT, _NUMBER_THEN_PACKAGE):
        for match in pattern.finditer(evidence):
            role = aliases.get(match['role'], match['role'])
            by_role.setdefault(role, set()).add(match['number'].replace(',', ''))

    def normalize(match):
        role = aliases.get(match['role'], match['role'])
        value = match['number'].replace(',', '')
        values = by_role.get(role)
        if values is None:
            piece_roles = {"제품", "양품"}
            if any(value in counts and (role in piece_roles) != (other in piece_roles)
                   for other, counts in by_role.items()):
                raise ValueError("인용 근거에서 해당 수량에 연결된 단위가 다릅니다.")
            return match[0]
        if value not in values:
            raise ValueError("포장 단위별 수량이 인용 근거와 다릅니다.")
        return match[0].removesuffix('개')

    return _LABELLED_UNIT_COUNT.sub(normalize, claim)


class _UnsupportedItemCount(ValueError):
    pass


def _check_summary(text, citations):
    evidence = "\n".join(citation["quote"] for citation in citations)
    check_delivery_summary(text, citations)
    _check_order_summary(text, citations[0]["quote"])
    count_text = text
    if _BARE_ORDER_ZERO.search(evidence):
        count_text = _ORDER_ZERO_WITH_UNIT.sub("", text)
    count_text = _check_package_counts(count_text, evidence)
    count_text = _allow_labelled_counts(count_text, evidence)
    unsupported = _item_counts(count_text) - _item_counts(evidence)
    if unsupported:
        raise _UnsupportedItemCount("요구 문장에 인용 근거에 없는 개수가 있습니다: " + ", ".join(str(value) for value in sorted(unsupported)))
    if _FEASIBILITY.search(evidence) and _ASSERTED_ACTION.search(text) and not _ASSERTED_ACTION.search(evidence):
        raise ValueError("원문은 가능 여부를 묻습니다. 확약이나 완료 사실로 바꾸지 마세요.")


# Either side of a metric dimension may carry the shared unit, e.g. "8.4±0.03 mm".
_NUMBER = r"[0-9]+(?:\.[0-9]+)?"
_MM = r"mm(?![A-Za-z])"
_MM_MEASURE = re.compile(
    rf"(?<![0-9A-Za-z_.,])(?:"
    rf"(?P<nominal>[+-]?{_NUMBER})\s*(?:{_MM}\s*±\s*(?P<tol>{_NUMBER})(?:\s*{_MM})?"
    rf"|±\s*(?P<shared_tol>{_NUMBER})\s*{_MM})"
    rf"|(?:(?P<sign>±)\s*)?(?P<single>[+-]?{_NUMBER})\s*{_MM})",
    re.IGNORECASE,
)


# A comma-separated dimensional series can declare mm once at the end.
# Only parallel nominal±tolerance pairs participate. Do not inherit a unit
# across sentences, explicit units, table cells or other numeric clauses.
_DIM_PAIR = rf"[+-]?{_NUMBER}[ \t]*±[ \t]*{_NUMBER}"
_AXIS_LABEL = r"(?:[가-힣A-Za-z ]|[xyzXYZ]\s*=\s*[+-]?\d+)*"
_MM_SERIES = re.compile(
    rf"(?<![\w.,+-])(?:{_DIM_PAIR},[ ]*{_AXIS_LABEL})+{_DIM_PAIR}[ ]*{_MM}",
    re.IGNORECASE,
)


def _mm_measures(text):
    values = set()
    pairs = defaultdict(set)
    standalone = set()
    text = _MM_SERIES.sub(lambda series: re.sub(
        rf"({_DIM_PAIR})(?=,)", r"\1 mm", series[0]), text)
    for match in _MM_MEASURE.finditer(text):
        if match["nominal"] is None:
            role = "tolerance" if match["sign"] else "nominal"
            value = Decimal(match["single"])
            values.add((role, value))
            if role == "nominal":
                standalone.add(value)
        else:
            nominal = Decimal(match["nominal"])
            tolerance = Decimal(match["tol"] or match["shared_tol"])
            values.update({("nominal", nominal), ("tolerance", tolerance)})
            # A line or cell boundary doesn't establish a dimension/tolerance pair.
            if re.search(r"[\r\n\t]", match.group()):
                standalone.add(nominal)
            else:
                pairs[nominal].add(tolerance)
    return values, pairs, standalone


_MOVE_DIRECTION = re.compile(
    r"(?P<axis>[+−-]\s*[xyz])(?:\s*\(\s*(?P<label>[상하]부)\s*자유단\s*쪽\s*\))?"
    r"|(?P<edge>[상하]부)\s*자유단\s*쪽", re.I)


def _explicit_hole_moves(text):
    # Compare a direction only when it modifies an affirmative move of one identified hole.
    for sentence in re.split(r"(?<!\d)[.!?。]|[.!?。](?!\d)|\n", text):
        holes = list(re.finditer(r"(?<![A-Za-z0-9])H\d+(?![A-Za-z0-9])", sentence, re.I))
        if len(holes) != 1:
            continue
        body = sentence[holes[0].end():]
        directions = list(_MOVE_DIRECTION.finditer(body))
        if len(directions) != 1:
            continue
        direction = directions[0]
        if not re.fullmatch(r"\s*(?:으?로)?\s*(?:\d+(?:\.\d+)?\s*mm\s*)?"
                            r"(?:이동(?:합니다|한다)|옮깁니다)\s*", body[direction.end():]):
            continue
        axis = re.sub(r"\s+", "", direction["axis"] or "").lower().replace("−", "-")
        yield holes[0][0].upper(), axis, direction["edge"] or direction["label"]


def _check_drawing_summary(text, quote):
    cited_moves = defaultdict(set)
    for hole, axis, edge in _explicit_hole_moves(quote):
        cited_moves[hole].add((axis, edge))
    for hole, axis, edge in _explicit_hole_moves(text):
        if len(cited_moves[hole]) == 1:
            source_axis, source_edge = next(iter(cited_moves[hole]))
            if ((axis and source_axis and axis != source_axis)
                    or (edge and source_edge and edge != source_edge)):
                raise ValueError("도면에 명시된 홀 이동 방향이 요약과 다릅니다.")
    sentences = re.split(r"[.。]\s+|\n+", quote)
    for move, exclusion in zip(sentences, sentences[1:]):
        holes = re.findall(r"\bH\d+", move)
        if (len(holes) == 1 and "장착면" in move and "이동" in move
                and re.match(r"(?:\w+에\s*)?수직한\s*두께\s*방향\s*이동은\s*아닙니다", exclusion)):
            feature = re.escape(holes[0])
            if re.search(rf"\b{feature}(?!\d)(?:(?!\bH\d+)[^.!?。\n])*?두께\s*방향으로\s+"
                         rf"(?:{_NUMBER}\s*mm\s*)?이동(?:합니다|한다)(?=[.!。\s]|$)", text):
                raise ValueError("도면의 장착면 내 이동을 두께 방향 이동으로 바꾸지 마세요.")
    # A drawing label may omit the unit after its tolerance.
    tolerance_pattern = rf"±[ 	]*({_NUMBER})"
    stated_tolerances = {Decimal(n) for n in re.findall(tolerance_pattern, text)}
    quoted_tolerances = {Decimal(n) for n in re.findall(tolerance_pattern, quote)}
    if stated_tolerances - quoted_tolerances:
        raise ValueError("도면 요약의 공차가 인용 원문에 없습니다.")
    claimed, claimed_pairs, _ = _mm_measures(text)
    cited, cited_pairs, standalone = _mm_measures(quote)
    if claimed - cited:
        raise ValueError("도면 요약의 mm 치수 또는 공차가 인용 원문과 다릅니다.")
    for nominal, tolerances in claimed_pairs.items():
        if nominal in cited_pairs and nominal not in standalone and tolerances - cited_pairs[nominal]:
            raise ValueError("도면 요약의 치수와 공차의 조합이 인용 원문과 다릅니다.")


_MATERIAL_NAME = r"(?:대상\s*)?모서리\s*번호|허용\s*수치|[가-힣A-Za-z0-9-]*(?:견본|성적서|사양서|보고서|도면|목록)"
_MATERIAL_LIST = rf"(?:{_MATERIAL_NAME})(?:(?:\s*[,·]\s*|\s*(?:와|과|및)\s*)(?:{_MATERIAL_NAME}))*"
_STATUS_END = (r"(?P<negative>하지\s*(?:않는다|않았다|않습니다|않았습니다))"
               r"|(?P<positive>한다|했다|합니다|했습니다|하였다|하였습니다)")
_TEST_STATUS = re.compile(r"(?P<subject>[가-힣A-Za-z0-9-]+(?:\s+[가-힣A-Za-z0-9-]+)?\s*시험)(?:을|은|이|는)?\s*"
                          r"(?:(?:별도(?:로)?|따로)\s*)?(?:지정|요청)(?:" + _STATUS_END + r")$")
_MATERIAL_STATUS = re.compile(rf"(?P<subject>{_MATERIAL_LIST})(?:을|를|은|는)?\s*"
                              r"(?:첨부|제공)(?:" + _STATUS_END + r")$")


def _explicit_statuses(text):
    statuses = defaultdict(set)
    for sentence in re.findall(r"[^.!?。？\n]+(?:[.!?。？]|$)", text):
        if sentence.endswith(("?", "？")):
            continue
        statement = sentence.strip().rstrip(".!。").strip()
        statement = re.sub(r"^(?:R\d+:\s*)?(?:이번\s*(?:요청|RFQ)(?:에는|에서|에선)?\s*)?"
                           r"(?:고객(?:이|은|사에서)\s*)?(?:별도의?\s+)?", "", statement, count=1, flags=re.I)
        if re.match(r"(?:이전|과거|공급사|당사|지난)", statement):
            continue
        for pattern in (_TEST_STATUS, _MATERIAL_STATUS):
            match = pattern.fullmatch(statement)
            if match:
                subjects = ([match["subject"]] if pattern is _TEST_STATUS else
                            re.findall(_MATERIAL_NAME, match["subject"]))
                for subject in subjects:
                    name = re.sub(r"\s+", "", subject).removeprefix("대상")
                    statuses[name].add(bool(match["positive"]))
    return statuses


_TIMING_PAIR = re.compile(r"(?<![가-힣])([가-힣]+?)(?:은|는)\s+([가-힣]+)\s+(이전|이후|전|후)(?=\s|[,，.]|$)")


def _timing_conditions(text):
    # Use explicit parallel clauses in a single affirmative inspection sentence.
    for sentence in re.split(r"(?<=[.!?。])\s*|\n", text):
        pairs = _TIMING_PAIR.findall(sentence)
        if (len({p[0] for p in pairs}) >= 2 and len({p[1:] for p in pairs}) >= 2
                and re.search(r"판정|측정|검사", sentence)
                and not re.search(r"않|아니|제외|여부|\?", sentence)):
            yield sentence.strip(), pairs


def _mentions_timing(text, subject, step, when):
    direction = "(?:이전|전)" if when.endswith("전") else "(?:이후|후)"
    timing = rf"(?<![가-힣]){re.escape(step)}\s*{direction}(?=\s|에|[,，.]|$)"
    target = rf"(?<![가-힣]){re.escape(subject)}(?:은|는|을|를|이|가)?"
    return re.search(rf"{target}\s+{timing}|{timing}(?:에)?\s+(?:도면\s+)?{target}(?![가-힣])", text)


def _record_submission_gap(pending, sid, src, clause, detail):
    if pending is None:
        raise ModelError(detail + " " + clause)
    if not any(p.get("chunk_id") == src["chunk_id"] and p.get("text") == clause for p in pending):
        pending.append({"reason": "a2_pending_review", "status": "pending_review",
                        "text": clause, "detail": detail, "chunk_id": src["chunk_id"],
                        "document_id": src.get("document_id"), "filename": src.get("filename"),
                        "origins": src.get("origins", []),
                        "proposed_citation": {"source_id": sid, "quote": clause}})


def _listed_submission_gap(line, grounded):
    fields = {}
    for cell in re.split(r'\s+·\s+', line):
        key, sep, value = cell.partition(':')
        if sep:
            fields[key.strip()] = value.strip()
    if not fields.get('제출 시점'):
        return []
    parts = re.split(r'(?<![0-9]),|,(?![0-9])|\s+및\s+', fields.get('내용', ''))
    if len(parts) < 2:
        return []
    summaries = [''.join(body.split()).casefold() for body, quote in grounded
                 if line in quote or quote in line]
    return [part for part in parts if part and not any(
        ''.join(part.split()).casefold() in body for body in summaries)]


def _review_submission_coverage(rows, sources, pending):
    """Check listed deliverables, dispatch instructions and required forms after consolidation."""
    for sid, src in sources.items():
        if src.get("is_drawing"):
            continue
        grounded = [(row["text"], citation["quote"]) for row in rows if row["kind"] == "requirement"
                    for citation in row["citations"] if citation["chunk_id"] == src["chunk_id"]]
        bodies = [body for body, _ in grounded]
        for line in src["text"].splitlines():
            missing = _listed_submission_gap(line, grounded)
            if missing:
                detail = "열거된 항목의 본문 보존 여부를 확인해 주세요. 확인 대상: " + ", ".join(missing)
                _record_submission_gap(pending, sid, src, line, detail)
            if not re.search(r"(?:제출|회신|응답|송부)\s*(?:기한|마감)", line):
                continue
            for clause in re.split(r"(?<=[.。])\s+|;\s*", line):
                clause = clause.strip()
                route = re.fullmatch(r"(이메일|전자우편|메일|등기우편|팩스)(?:으)?로\s+"
                                     r"([\w@.-]+?)에(?:게)?\s*(?:송부|발송|제출)[.。]?", clause)
                form = re.fullmatch(r"([^:：;?!。]+?)\s+(?:형식|양식)[.。]?", clause)
                if route:
                    channel, recipient = route.groups()
                    channels = ("메일", "전자우편") if channel in {"메일", "이메일", "전자우편"} else (channel,)
                    recipient_pattern = r"(?<![A-Za-z0-9_.-])" + re.escape(recipient) + r"(?![A-Za-z0-9_.-])"
                    covered = any(any(c in body for c in channels) and re.search(recipient_pattern, body)
                                  and re.search(r"송부|발송|제출|전송|보내", body) for body in bodies)
                elif form and re.search(r"견적서|제안서|답변표|회신서|명세서|보고서|신청서|계획서", form[1]):
                    names = re.split(r"(?:와|과)\s+|\s+및\s+|,\s*", form[1])
                    covered = all(any(name.strip() in body for body in bodies) for name in names)
                else:
                    continue
                if covered:
                    continue
                detail = "제출 조건이 요구 본문에 보존됐는지 확인해 주세요."
                _record_submission_gap(pending, sid, src, clause, detail)


def _review_timing_coverage(rows, sources, pending):
    drawings = {s.get("document_id") or s.get("filename") for s in sources.values() if s.get("is_drawing")}
    for sid, src in sources.items():
        for sentence, pairs in _timing_conditions(src["text"]):
            related, missing, cross_document = set(), [], []
            for subject, step, when in pairs:
                covered = False
                reference = False
                for row in rows:
                    if not _mentions_timing(row["text"], subject, step, when):
                        continue
                    for cite in row["citations"]:
                        same_source = cite["chunk_id"] == src["chunk_id"]
                        drawing_ref = src.get("is_drawing") and "도면" in cite["quote"]
                        if (same_source or drawing_ref) and _mentions_timing(cite["quote"], subject, step, when):
                            related.add(row["requirement_id"])
                            reference = True
                            covered |= same_source or len(drawings) == 1
                if not covered:
                    (cross_document if reference else missing).append(f"{subject}({step} {when})")
            if not missing and not cross_document:
                continue
            detail = "대상별 판정 시점 대조"
            if missing:
                detail += ". 통과 요약에서 확인 필요: " + ", ".join(missing)
            if cross_document:
                detail += ". 다른 자료에서 같은 표현 확인, 적용 도면 확인 필요: " + ", ".join(cross_document)
            if related:
                detail += ". 대조할 통과 항목: " + ", ".join(sorted(related))
            if src.get("is_drawing") and related:
                # Preserve the source for review without changing the accepted requirement.
                reference = {"chunk_id": src["chunk_id"], "document_id": src.get("document_id"),
                             "filename": src.get("filename"), "origins": src.get("origins", []),
                             "quote": sentence, "detail": detail}
                for row in rows:
                    if row["requirement_id"] in related:
                        refs = row.setdefault("drawing_review_references", [])
                        if reference not in refs:
                            refs.append(reference)
            if pending is None:
                raise ModelError(detail)
            warning = next((w for w in pending if w.get("chunk_id") == src["chunk_id"]
                            and sentence.rstrip(".。") in w.get("proposed_citation", {}).get("quote", "")), None)
            if warning is None:
                pending.append({"reason": "a2_pending_review", "status": "pending_review",
                                "text": sentence, "detail": detail, "chunk_id": src["chunk_id"],
                                "document_id": src.get("document_id"), "filename": src.get("filename"),
                                "origins": src.get("origins", []),
                                "proposed_citation": {"source_id": sid, "quote": sentence}})
            elif detail not in warning["detail"]:
                warning["detail"] += ". " + detail


_DRAWING_USE = re.compile(r"(?:표|도면|사양서|규격서|목록)(?:를|을|가|이)? *우선|(?:입증|증명|보증|의미)하지 *않|(?:결과|근거|증빙)(?:가|이)? *(?:아님|아닙)")
_QUOTE_QUANTITY = r"(?:추가\s*)?견적(?:\s*(?:총량|수량|량))?"
_QUOTE_ORDER_PAIR = re.compile(
    r"(?:^|(?<=[.!?])\s+)" + _QUOTE_QUANTITY + r"\s*([0-9]+(?:,[0-9]{3})*)\s*개\s*[,;]\s*"
    r"(?P<role>(?:확정|샘플|시료|시제품)\s*(?:주문|발주))"
    r"(?:\s*수량)?\s*[:：]?\s*0(?:\s*개)?(?=\s*(?:$|[.;](?!\d)))"
)


def _restore_explicit_exclusions(rows, by_chunk):
    """Keep negative declarations with the requirement quoting the same paragraph."""
    for row in rows:
        if row["kind"] != "requirement":
            continue
        cite = row["citations"][0]
        source = by_chunk[cite["chunk_id"]]
        if source.get("is_drawing"):
            continue
        words = set(re.findall(r"[가-힣A-Za-z0-9]{2,}", row["text"]))
        for paragraph in source["text"].splitlines():
            sentences = re.split(r"(?<=[.!?])\s+", paragraph.strip())
            opening = sentences[0]
            if not (opening in cite["quote"] or cite["quote"] in opening):
                continue
            if len(words.intersection(re.findall(r"[가-힣A-Za-z0-9]{2,}", opening))) < 2:
                continue
            for sentence in sentences[1:]:
                statuses = _explicit_statuses(sentence)
                if not statuses or not all(values == {False} for values in statuses.values()):
                    continue
                if all(subject in re.sub(r"\s+", "", row["text"]) for subject in statuses):
                    continue
                row["text"] += " " + sentence
                if not any(sentence in c["quote"] and c["chunk_id"] == cite["chunk_id"] for c in row["citations"]):
                    row["citations"].append({**cite, "quote": sentence})


def _separate_quantity_stages(left, right):
    def stage(row):
        quote = row["citations"][0]["quote"]
        meaning = re.search(r"수량의 뜻\s*:\s*([^·|\n]+)", quote)
        if not meaning:
            return None
        value = re.sub(r"\s+", "", meaning[1])
        if "시제품" in value and "양산" not in value:
            return "prototype"
        if "양산" in value and "전망" in value and "시제품" not in value:
            return "production_forecast"
        return None
    first, second = left["citations"][0], right["citations"][0]
    return (first["filename"] == second["filename"] and first["chunk_id"] != second["chunk_id"]
            and {stage(left), stage(right)} == {"prototype", "production_forecast"})


def _restore_quoted_zero_orders(row):
    if row["kind"] != "requirement":
        return
    for cite in row["citations"]:
        for pair in _QUOTE_ORDER_PAIR.finditer(cite["quote"]):
            role = pair["role"]
            amount = pair[1].replace(",", "")
            compact = re.sub(r"[\s,]", "", row["text"])
            label = _QUOTE_QUANTITY
            if pair.group().lstrip().startswith("추가"):
                label = rf"(?:{label}|추가(?:수량|량)?)"
            if not re.search(label + r"(?:은|는|이|가)?" + amount + r"개", compact):
                continue
            if re.sub(r"\s", "", role) in compact:
                continue
            row["text"] = row["text"].rstrip() + f" {role} 수량은 0개입니다."


def _review_explicit_fields(rows, sources, pending, *, restore=False):
    """Preserve explicit source facts without inferring a new customer obligation."""
    for sid, src in sources.items():
        for line in src["text"].splitlines():
            feature = re.match(r"^특성\s*:\s*([\w.-]+)\s*·\s*(.+)", line.strip())
            fields = []
            if feature and src.get("is_drawing"):
                fields.append(feature[1])
                for cell in feature[2].split(" · "):
                    label, sep, value = cell.partition(":")
                    if sep and re.search(r"좌표|전개|공칭|치수|요구|^[xy]\b", label, re.I):
                        fields.extend(re.findall(r"[φΦØ±]?[+-]?\d+(?:\.\d+)?", value))
            codes = re.findall(r"(?:공정|검사|표면사양)\s*[:：]?\s+([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)", line)
            if not fields and not codes:
                continue
            bodies = [row["text"] for row in rows if any(
                c["chunk_id"] == src["chunk_id"] for c in row["citations"])]
            def mentions(body, token):
                prefix = "" if token[0] in "±φΦØ+-" else r"(?<![A-Za-z0-9.])"
                return re.search(prefix + re.escape(token) + r"(?![A-Za-z0-9]|\.\d|-[A-Za-z0-9])", body, re.I)
            missing = [code for code in codes if not any(mentions(b, code) for b in bodies)]
            if fields and not any(all(mentions(b, token) for token in fields) for b in bodies):
                missing.append(feature[1] + " 치수")
            if not missing:
                continue
            # Only verbatim structured rows and standalone specification lists are safe to restore.
            code_list = re.fullmatch(
                r"(?:\s*(?:공정|검사|표면사양)\s*[:：]?\s+[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+\s*[,·;.]?)+\s*", line)
            if restore and ((feature and fields and len(fields) > 1) or code_list):
                cite = _citation(_Quote(source_id=sid, quote=line), {sid: [src["text"]]}, sources)
                rows.append({"text": line, "kind": "source_condition",
                             "citations": [cite], "drawing_conditions": []})
                continue
            detail = "원문 조건이 해당 위치를 인용한 요구 본문에 반영됐는지 확인: " + ", ".join(missing)
            if restore:
                continue
            if pending is None:
                raise ModelError(detail)
            existing = next((w for w in pending if w.get("chunk_id") == src["chunk_id"]
                             and w.get("proposed_citation", {}).get("quote") == line), None)
            if existing:
                if detail not in existing["detail"]:
                    existing["detail"] += ". " + detail
                continue
            pending.append({"reason": "a2_pending_review", "status": "pending_review",
                            "text": line, "detail": detail, "chunk_id": src["chunk_id"],
                            "document_id": src.get("document_id"), "filename": src.get("filename"),
                            "origins": src.get("origins", []),
                            "proposed_citation": {"source_id": sid, "quote": line}})


# A supplier instruction on a drawing can qualify a review. A dimension,
# inspection label, or record of a completed check cannot establish that duty.
_REVIEW_VERB = r"(?:review|confirm|verify|inspect|measure|maintain|report|record|submit|check)"
_DRAWING_DIRECTIVE = re.compile(
    r"(?:검토|확인|검사|측정|점검|대조|유지|회신|보고|제출|기록|기재|명시|제시|통보|답변)"
    r"(?:을|를)?\s*(?:해\s*|하여\s*|하시기\s*)?"
    r"(?:요청|부탁|바람|바랍니다|주세요|주십시오|주시기|하십시오|하시오|하세요|하라|할\s*것|해야|필수)"
    r"|(?:공급사|공급자|협력사)의?\s*검토\s*대상(?:이다|입니다)"
    r"|(?:성적서|검사보고서|측정보고서)에\s*(?:기록|기재)한다"
    rf"|\b(?:please|must|shall)\s+{_REVIEW_VERB}\b"
    rf"|^\s*{_REVIEW_VERB}\s+(?:the\b|this\b|each\b|all\b|H\d+\b)", re.I)
_NO_DRAWING_DIRECTIVE = re.compile(
    r"(?:요청|필요|의무)(?:이|가|는)?\s*(?:없|아[님니])|불필요|요청하지\s*않"
    r"|\b(?:not required|no need to|do not|must not|shall not)\b", re.I)


def _drawing_requests_review(quote):
    clauses = re.split(r"[\n;。!?]|[.]\s+|,\s+", quote)
    return any(_DRAWING_DIRECTIVE.search(clause) and not _NO_DRAWING_DIRECTIVE.search(clause)
               for clause in clauses)


def _validated_item(item, body, requests, context_only, sources):
    if not item.text.strip():
        raise ValueError("요구 본문이 비어 있다")
    # The drawing pass sees earlier requests only as context. A non-drawing item resting on one repeats
    # what the text pass already extracted; skip it instead of failing the drawing review.
    if item.citation.source_id in context_only and item.kind not in {"drawing_identity", "drawing_review"}:
        return None
    main = _citation(item.citation, body, sources)
    if sources[item.citation.source_id].get("is_drawing") and item.kind not in {"drawing_identity", "drawing_review"}:
        # Only explicit instructions on using evidence qualify as drawing context.
        quote = main["quote"]
        if item.kind == "requirement" and item.text.strip() == quote and _REPORT_RECORD.search(quote):
            # The drawing pass restores the whole statement with its original qualifiers.
            return None
        if item.kind == "source_condition" and _DRAWING_USE.search(quote):
            return {"text": quote, "kind": item.kind, "citations": [main], "drawing_conditions": []}
        raise ValueError("도면에는 drawing_identity 또는 drawing_review만 허용된다")
    citations = [main]
    for ref in (item.supporting_citations if isinstance(item, _TextItem) else ()):
        extra = _citation(ref, body, sources)
        if sources[ref.source_id].get("is_drawing"):
            raise ValueError("일반 요구의 보조 근거는 현재 입력의 비도면 원문이어야 합니다.")
        _check_order_summary(item.text, extra["quote"])
        if extra not in citations:
            citations.append(extra)
    if item.kind == "drawing_review":
        if not item.review_request:
            raise ValueError("drawing_review는 고객의 명시적 검토 요청 원문이 필요하다")
        explicit = _citation(item.review_request, requests, sources)
        if sources[item.review_request.source_id].get("is_drawing") and not _drawing_requests_review(explicit["quote"]):
            raise ValueError("도면 인용에서 고객의 명시적 검토 요청을 확인할 수 없습니다. 요청한 행동의 원문을 인용하세요.")
        if explicit != main:
            citations.append(explicit)
    try:
        _check_summary(item.text, citations)
    except _UnsupportedItemCount:
        # A complete, explicitly labelled requirement row can stand on its own.
        quote = main["quote"]
        if (item.kind != "requirement" or len(citations) != 1
                or quote != sources[item.citation.source_id]["text"].strip()
                or not re.search(r"(?:^|·)\s*요구\s*내용\s*:\s*[^·\s]", quote)
                or item.text == quote):
            raise
        item = item.model_copy(update={"text": quote})
        _check_summary(item.text, citations)
    for sentence, pairs in _timing_conditions(sources[item.citation.source_id]["text"]):
        for subject, step, when in pairs:
            opposite = "후" if when.endswith("전") else "전"
            if ((sentence in main["quote"] or main["quote"] in sentence)
                    and not _mentions_timing(sentence, subject, step, opposite)
                    and _mentions_timing(item.text, subject, step, opposite)):
                raise ValueError(f"{subject}의 {step} 전후 판정 시점이 원문과 다릅니다.")
    claims = _explicit_statuses(item.text)
    if claims:
        cited = _explicit_statuses(main["quote"])
        for subject, values in claims.items():
            if len(cited[subject]) == 1 and values - cited[subject]:
                raise ValueError(f"{subject}에 대한 요약이 인용 원문의 명시적 진술과 반대입니다.")
    # A drawing quote contains the applicable value/tolerance; the email often only names the feature.
    details = [main] if item.kind == "drawing_review" and sources[item.citation.source_id].get("is_drawing") else []
    if details:
        _check_drawing_summary(item.text, main["quote"])
    return {"text": item.text.strip(), "kind": item.kind, "citations": citations,
            "drawing_conditions": details}


_REPORT_RECORD = re.compile(r"(?:성적서|검사보고서|측정보고서)에\s*(?:기록|기재)(?:한다|할 것|해야 한다|하십시오|하라)[.!]?$")
_REFERENCE_LABEL = re.compile(r"예시|예제|참고용|(?:폐기|철회|폐지)된\s*(?:개정|지시|요구|버전|Rev\b)|구버전", re.I)


def _drawing_report_rows(batch, sources, body):
    for row in batch:
        source = sources[row["id"]]
        if any(_REFERENCE_LABEL.search(title) for title in source.get("section", [])):
            continue
        # Read complete sentences from the source. A model or a batch window can omit a preceding label.
        reference_only = False
        for sentence in re.split(r"(?<=[.!])\s+|\n+", source["text"]):
            quote = sentence.strip()
            label = re.match(r"^([^:：]+)[:：]", quote)
            if label:
                is_reference = bool(_REFERENCE_LABEL.search(label[1]))
                if not quote[label.end():].strip():
                    reference_only = is_reference
                    continue
                if is_reference:
                    continue
                reference_only = False
            if not reference_only and quote in row["text"] and _REPORT_RECORD.search(quote):
                ref = _citation(_Quote(source_id=row["id"], quote=quote), body, sources)
                yield {"text": quote, "kind": "requirement", "citations": [ref], "drawing_conditions": []}


def _extract_batch(client, batch, context, sources, pending):
    body = {}
    for row in batch:
        body.setdefault(row["id"], []).append(row["text"])
    requests = {k: list(v) for k, v in body.items()}
    for ref in context:
        requests.setdefault(ref["source_id"], []).append(ref["quote"])
    context_only = {ref["source_id"] for ref in context} - body.keys()
    drawing = batch[0]["drawing"]
    schema = _Extraction if drawing else _TextExtraction
    item_type = _Item if drawing else _TextItem
    instruction = _EXTRACT + "\n" + (_MAINTAINED_DRAWING_CONDITIONS if drawing else _SUPPORTING_QUOTES)
    payload = {"sources": batch, "context": context}
    for attempt in range(2):
        output = client.complete("A2.extract", instruction, payload, schema)
        rows = []
        for candidate in output.items:
            try:
                item = item_type.model_validate(candidate)
                row = _validated_item(item, body, requests, context_only, sources)
            except ValueError as exc:
                if pending is None:
                    if attempt:
                        raise ModelError(f"A2 추출 원문 검증 실패: {exc}") from None
                    payload = {**payload, "validation_feedback": str(exc)}
                    break
                raw = candidate if isinstance(candidate, dict) else {}
                citation = raw.get("citation")
                citation = citation if isinstance(citation, dict) else {}
                source_id = citation.get("source_id")
                source = sources.get(source_id, {}) if isinstance(source_id, str) else {}
                quote = citation.get("quote")
                warning = {
                    "reason": "a2_pending_review", "status": "pending_review",
                    "text": raw.get("text") if isinstance(raw.get("text"), str) else "",
                    "proposed_kind": raw.get("kind"),
                    "detail": str(exc), "proposed_citation": {
                        "source_id": source_id, "quote": quote if isinstance(quote, str) else ""},
                    "review_request": raw.get("review_request"),
                    "document_id": source.get("document_id"), "chunk_id": source.get("chunk_id"),
                    "filename": source.get("filename"), "origins": source.get("origins", []),
                }
                if warning not in pending:
                    pending.append(warning)
                continue
            if row is not None:
                rows.append(row)
        else:
            if drawing:
                for report in _drawing_report_rows(batch, sources, body):
                    ref = report["citations"][0]
                    rows = [row for row in rows if not (row["text"] == report["text"] and ref in row["citations"])]
                    rows.append(report)
            return rows


def _table_row_keys(sources):
    """Index requirement and schedule identifiers within their source table."""
    keys = {}
    table = None
    previous = None
    for source in sources:
        chunk = source["chunk_id"]
        if source.get("kind") == "table_row":
            span = source.get("locator") or {}
            start = span.get("start")
            signature = (source.get("document_id"), tuple(source.get("table_header") or ()))
            if not start or not signature[0] or not signature[1]:
                previous = None
                continue
            if previous != (signature, start - 1):
                table = (chunk, 0)
            previous = (signature, span["end"])
            first = source["text"].partition(" · ")[0]
            match = re.fullmatch(re.escape(signature[1][0]) + r":\s*(R[0-9]+|[A-Z]+-[0-9]+)", first)
            if match:
                keys[chunk] = [(source["text"], table, match[1])]
            continue
        previous = None
        block = 0
        for line in source["text"].splitlines():
            if not line.lstrip().startswith("|"):
                block += 1
                continue
            match = re.match(r"^\s*\|\s*(R[0-9]+|[A-Z]+-[0-9]+)\s*\|", line)
            if match:
                keys.setdefault(chunk, []).append((line, (chunk, block), match[1]))
    return keys


_DELIVERY_SCOPE = re.compile(r"(?:[A-Z]+\d+(?:\s*[/,·]\s*[A-Z]+\d+)*|전체|공통)")
_DELIVERY_REPLY = re.compile(r"(?:확약일|확정일|가능일)(?:은|는|을|를)?\s+"
                             r"(?:[A-Z](?:-[A-Z]+)?|공급사|공급자)(?:가|이)?\s+회신\s*요청")


def _restore_delivery_requirements(candidates, sources):
    """Retain a customer's explicit desired-arrival row when extraction omitted its terms."""
    for sid, source in sources.items():
        headers = source.get("table_header") or []
        if (source.get("kind") != "table_row" or source.get("role") not in {"rfq", "attachment"}
                or source.get("is_drawing") or len(headers) < 2
                or headers[0] != "요구ID" or headers[1] not in {"요구", "요구 내용", "요구사항"}
                or any(_REFERENCE_LABEL.search(section) for section in source.get("section", []))):
            continue
        line = source["text"]
        cells = line.split(" · ")
        if len(cells) != len(headers) or not all(cell.startswith(f"{header}: ") for cell, header in zip(cells, headers)):
            continue
        values = [cell.partition(": ")[2].strip() for cell in cells]
        if any(not (_DELIVERY_SCOPE.fullmatch(v) or _DELIVERY_REPLY.fullmatch(v)) for v in values[2:]):
            continue  # A free-form applicability note may withdraw or qualify the apparent request.
        value = values[1]
        if (not re.fullmatch(r"요구ID: R\d+", cells[0])
                or not re.search(r"(?:도착|입고)(?:을|를)?\s*(?:희망|목표)(?:합니다|한다)?[.]?$", value)
                or re.search(r"참고|예시|철회|취소|과거|폐기|이전\s*(?:요구|일정)|구버전", line)):
            continue
        dates, reply_types, responders = delivery_merge_key(line)
        if not dates or not all(date.desired and date.event == "arrival" for date in dates):
            continue
        # Two separately cited model items may cover the sample and first production lot.
        covered = [delivery_merge_key(row["text"]) for row in candidates
                   if row["kind"] == "requirement"
                   and any(c["chunk_id"] == source["chunk_id"] for c in row["citations"])]
        if (dates.issubset(fact for found, _, _ in covered for fact in found)
                and (not reply_types or any(reply_types <= kinds and responders <= parties
                                            for _, kinds, parties in covered))):
            continue
        citation = _citation(_Quote(source_id=sid, quote=line), {sid: [line]}, sources)
        candidates.append({"kind": "requirement", "text": line, "citations": [citation], "drawing_conditions": []})


def extract(client: ModelClient, sources: list[dict], *, pending: list[dict] | None = None) -> list[dict]:
    """Each source has chunk_id, text, optional filename, origins, section and is_drawing."""
    if len({s["chunk_id"] for s in sources}) != len(sources):
        raise ValueError("A2 입력의 chunk_id가 겹친다")
    known = {f"S{i}": s for i, s in enumerate(sources, 1) if s["text"].strip()}
    rows = _model_rows(known)
    candidates = []
    for batch in _batches((r for r in rows if not r["drawing"]), 14000):
        candidates.extend(_extract_batch(client, batch, [], known, pending))
    by_chunk = {s["chunk_id"]: k for k, s in known.items()}
    request_context = [{"source_id": by_chunk[c["chunk_id"]], "quote": c["quote"]}
                       for item in candidates for c in item["citations"]]
    for batch in _batches((r for r in rows if r["drawing"]), 12000):
        # Every explicit request remains eligible to qualify a drawing review, including across batches.
        for context in list(_batches(request_context, 8000)) or [[]]:
            candidates.extend(_extract_batch(client, batch, context, known, pending))
    # Keep explicit drawing-use statements even if the model omits a caption.
    for sid, source in known.items():
        if not source.get("is_drawing"):
            continue
        for sentence in re.split(r"(?<=[.!?]) +|[\r\n]+", source["text"]):
            if not _DRAWING_USE.search(sentence):
                continue
            if any(r["kind"] == "source_condition" and any(c["chunk_id"] == source["chunk_id"] and sentence in c["quote"] for c in r["citations"]) for r in candidates):
                continue
            note = _citation(_Quote(source_id=sid, quote=sentence), {sid: [source["text"]]}, known)
            candidates.append({"kind": "source_condition", "text": note["quote"], "citations": [note], "drawing_conditions": []})
    # A standalone customer instruction may enumerate multiple fields in either order.
    for sid, src in known.items():
        if src.get("is_drawing"):
            continue
        for sentence in re.split(r"(?<=[.!?。])\s+|[\r\n]+", src["text"]):
            sentence = sentence.strip()
            if not re.fullmatch(r"[^|:：!?]+(?:기재|표시|기록|표기|명시)(?:하십시오|해\s*주십시오|해\s*주세요|해야\s*합니다)[.。]?", sentence):
                continue
            if not re.search(r"(?:에|에는)\s", sentence) or not re.search(r"(?:와|과|및|하고|,)\s", sentence):
                continue
            related = [r for r in candidates if r["kind"] == "requirement" and any(
                c["chunk_id"] == src["chunk_id"] and sentence in c["quote"] for c in r["citations"])]
            instruction = re.split(r"(?:하십시오|해\s*주십시오|해\s*주세요|해야\s*합니다)[.。]?$", sentence)[0]
            if any(instruction in r["text"] for r in related):
                continue
            if len(related) == 1:
                related[0]["text"] += " " + sentence
            else:
                cite = _citation(_Quote(source_id=sid, quote=sentence), {sid: [src["text"]]}, known)
                candidates.append({"kind": "requirement", "text": sentence, "citations": [cite], "drawing_conditions": []})
    _review_explicit_fields(candidates, known, pending, restore=True)
    _restore_delivery_requirements(candidates, known)
    result = _consolidate(client, candidates, _table_row_keys(known.values()), pending, sources=known.values())
    by_chunk = {s["chunk_id"]: s for s in known.values()}
    use_notes = defaultdict(set)
    for row in result:
        if row["kind"] == "source_condition":
            for cite in row["citations"]:
                source = by_chunk[cite["chunk_id"]]
                if source.get("document_id") and source.get("is_drawing") and _DRAWING_USE.search(cite["quote"]):
                    use_notes[source["document_id"]].add(row["requirement_id"])
    for row in result:
        if row["response_required"]:
            for cite in row["citations"]:
                source = by_chunk[cite["chunk_id"]]
                for doc in [source.get("document_id"), *source.get("embedded_drawing_ids", [])]:
                    for rid in sorted(use_notes.get(doc, ())):
                        if rid not in row["source_requirement_ids"]:
                            row["source_requirement_ids"].append(rid)
    for row in result:
        _restore_quoted_zero_orders(row)
    _restore_explicit_exclusions(result, by_chunk)
    _review_submission_coverage(result, known, pending)
    _review_timing_coverage(result, known, pending)
    _review_explicit_fields(result, known, pending)
    return result


def _consolidate(client, candidates, table_rows, pending=None, *, sources=()):
    # Repeated input windows and drawing contexts may produce exact copies.
    unique = {}
    for row in candidates:
        key = (row["kind"], row["text"], row["citations"][0]["chunk_id"], row["citations"][0]["quote"])
        if key in unique:
            _extend_citations(unique[key]["citations"], row["citations"])
            _extend_citations(unique[key]["drawing_conditions"], row["drawing_conditions"])
        else:
            unique[key] = row
    rows = {f"R{i:03d}": item for i, item in enumerate(unique.values(), 1)}
    # Compare bounded blocks pairwise so candidates in distant attachments can still meet.
    compact = [{"id": k, "text": r["text"], "kind": r["kind"],
                "source": r["citations"][0]["filename"], "section": r["citations"][0]["section"],
                "quote": r["citations"][0]["quote"]} for k, r in rows.items()]
    blocks = list(_batches(compact, 6500))
    parents = {key: key for key in rows}
    def root(key):
        while parents[key] != key:
            key = parents[key]
        return key

    # A partial quote can still identify its row if it occurs in just one labelled row.
    labels = {}
    for key, row in rows.items():
        cite = row["citations"][0]
        matches = {(table, label) for line, table, label in table_rows.get(cite["chunk_id"], ())
                   if cite["quote"] in line}
        labels[key] = dict(matches) if len(matches) == 1 else {}

    # A requested delivery date alone does not contain the duty to confirm a feasible date.
    def requests_date_reply(text):
        return bool(re.search(r"(?:확약|가능|확정)\s*(?:가능)?\s*(?:일자?|날짜|일정|납기).{0,32}(?:회신|답변|알려|제시)", text))

    date_reply = {key: requests_date_reply(row["text"]) for key, row in rows.items()}

    # Unequal enumerated fields or a separation instruction can add scope.
    def condition_signature(text):
        lists = re.findall(r"[가-힣A-Za-z0-9]+(?:[/·][가-힣A-Za-z0-9]+)+", text)
        members = frozenset(part.strip() for group in lists for part in re.split(r"[/·]", group))
        separation = bool(re.search(r"분리|구분|나누어|나눠|별도로", text))
        return members, separation

    condition_signatures = {key: (condition_signature(row["text"]), delivery_merge_key(row["text"]))
                            for key, row in rows.items() if row["kind"] == "requirement"}

    def merge(left, right):
        if rows[left]["kind"] == rows[right]["kind"] == "requirement":
            if condition_signatures[left] != condition_signatures[right]:
                return
        if date_reply[left] != date_reply[right]:
            return
        if any(table in labels[left] and labels[left][table] != label
               for table, label in labels[right].items()):
            return
        parents[right] = left
        labels[left].update(labels[right])

    chunks = {c["chunk_id"]: c for c in sources}
    headers = drawing_headers(chunks.values())
    conflicts, dependencies = [], []
    for first, second in combinations_with_replacement(blocks, 2):
        items = first if first is second else first + second
        if len(items) < 2:
            continue
        ids = {r["id"] for r in items}
        output = client.complete("A2.consolidate", _COMPARE, {"items": items}, _Comparison)
        # 이번 입력에 없는 ID 나 같은 ID 끼리의 쌍은 해석할 정보가 없다 — 그 쌍만 버리고 나머지 비교는 살린다
        # (아래 dependencies 와 같은 처리 · 작은 자가 모델이 가끔 이런 쌍을 낸다). 버린 쌍은 경고로 남긴다.
        def valid(pair):
            ok = pair.left != pair.right and pair.left in ids and pair.right in ids
            if not ok:
                LOG.warning("A2 dropped a comparison pair outside this input: %s / %s", pair.left, pair.right)
            return ok
        output.equivalent = [p for p in output.equivalent if valid(p)]
        output.conflicting = [p for p in output.conflicting if valid(p)]
        for pair in output.equivalent:
            if (rows[pair.left]["kind"] in _CONTEXT_KINDS) != (rows[pair.right]["kind"] in _CONTEXT_KINDS):
                continue  # An applicability condition cannot replace the requested customer deliverable.
            lroot, rroot = root(pair.left), root(pair.right)
            first_id, second_id = sorted((lroot, rroot), key=lambda k: int(k[1:]))
            merge(first_id, second_id)
        conflicts.extend((p.left, p.right) for p in output.conflicting
                         if not _separate_quantity_stages(rows[p.left], rows[p.right])
                         and not compatible_revision_notes(rows[p.left], rows[p.right], chunks, headers))
        for link in output.dependencies:
            demand, condition = link.requirement_id, link.condition_id
            # A link written the other way round still names one demand and one condition.
            if (demand in ids and condition in ids and rows[demand]["kind"] in _CONTEXT_KINDS
                    and rows[condition]["kind"] not in _CONTEXT_KINDS):
                demand, condition = condition, demand
            if (demand not in ids or condition not in ids or rows[demand]["kind"] in _CONTEXT_KINDS
                    or rows[condition]["kind"] not in _CONTEXT_KINDS):
                # Links are optional and the prompt asks to omit uncertain ones; keep the rest of the comparison.
                LOG.warning("A2 dropped a dependency that is not a demand-condition pair: %s -> %s",
                            link.requirement_id, link.condition_id)
                continue
            dependencies.append((demand, condition))

    # A drawing review can repeat the exact mail action while adding a drawing value.
    # The semantic comparison may correctly hesitate because the short request lacks that value.
    groups = defaultdict(list)
    for key, row in rows.items():
        groups[root(key)].append(row)
    explicit_reviews = defaultdict(set)
    for gid, members in groups.items():
        for row in members:
            if row["kind"] != "drawing_review" or not row["drawing_conditions"]:
                continue
            request_refs = [c for c in row["citations"] if c not in row["drawing_conditions"]]
            if len(request_refs) == 1:
                explicit_reviews[_action_anchor(row, request_refs[0])].add(gid)
    incompatible = {frozenset((root(a), root(b))) for a, b in conflicts}
    for gid, members in groups.items():
        if len(members) != 1:
            continue
        generic = members[0]
        if generic["kind"] != "requirement" or len(generic["citations"]) != 1:
            continue
        matches = explicit_reviews.get(_action_anchor(generic, generic["citations"][0]), set())
        if len(matches) == 1:
            enriched, = matches
            if frozenset((gid, enriched)) not in incompatible:
                merge(root(enriched), root(gid))

    blocked = _merged_count_errors(rows, root)
    for left, right in conflicts:
        if root(left) == root(right):
            blocked[root(left)] = "A2 중복과 상충 판정이 양립하지 않는다"
    if blocked and pending is None:
        raise ModelError(next(iter(blocked.values())))
    result = {}
    for key, row in rows.items():
        canonical = root(key)
        if canonical in blocked:
            cite = row["citations"][0]
            pending.append({"reason": "a2_pending_review", "status": "pending_review",
                            "detail": blocked[canonical], "text": row["text"],
                            "proposed_kind": row["kind"], "filename": cite["filename"],
                            "chunk_id": cite["chunk_id"], "origins": cite["origins"],
                            "proposed_citation": cite})
            continue
        if canonical not in result:
            result[canonical] = {**rows[canonical], "requirement_id": canonical, "conflict_ids": []}
        _extend_citations(result[canonical]["citations"], row["citations"])
        _extend_citations(result[canonical]["drawing_conditions"], row["drawing_conditions"])
    for row in result.values():
        row["response_required"] = row["kind"] not in _CONTEXT_KINDS
        row["source_requirement_ids"] = [row["requirement_id"]]
        if row["drawing_conditions"]:
            row["kind"] = "drawing_review"
            # Preserve the explicit customer action as well as every directly cited, requested drawing condition.
            # Downstream question generation reads this text even when the earlier email is the canonical member.
            detail = list(dict.fromkeys(c["quote"] for c in row["drawing_conditions"] if c["quote"] not in row["text"]))
            if detail:
                row["text"] += "\n도면 명시 조건: " + " / ".join(detail)
    for left, right in conflicts:
        a, b = root(left), root(right)
        if a in blocked or b in blocked:
            continue
        if b not in result[a]["conflict_ids"]:
            result[a]["conflict_ids"].append(b)
            result[b]["conflict_ids"].append(a)
    for demand, condition in dependencies:
        if root(demand) in blocked or root(condition) in blocked:
            continue
        linked = result[root(demand)]["source_requirement_ids"]
        if root(condition) not in linked:
            linked.append(root(condition))
    return list(result.values())


def _merged_count_errors(rows, root):
    # Compare primary citations within the final group, including indirect merges.
    counts = {}
    blocked = {}
    for key, row in rows.items():
        quote = row["citations"][0]["quote"]
        matches = list(_ITEM_COUNT.finditer(quote))
        if len(matches) != 1:
            continue
        match = matches[0]
        # Keep all surrounding words: a lot size and a sample size are different facts.
        context = " ".join((quote[:match.start()] + "{개수}" + quote[match.end():]).split())
        group = (root(key), context)
        value = Decimal(match[1].replace(",", ""))
        if counts.setdefault(group, value) != value:
            blocked[root(key)] = "A2 중복 병합 후보의 동일 원문 조건에서 수량이 다릅니다."
    return blocked


def _action_anchor(row, citation):
    return (" ".join(row["text"].split()), citation["chunk_id"], citation["quote"])


def _extend_citations(target, citations):
    for citation in citations:
        if citation not in target:
            target.append(citation)

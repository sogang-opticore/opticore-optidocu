"""Check dated delivery claims and requests for a supplier's reply against their cited clauses."""
import re
from dataclasses import dataclass


_DATE = re.compile(r"(?<![A-Za-z0-9/-])(?:(?P<year>(?:19|20)\d{2})(?:\s*년\s*|[-./]))?"
                   r"(?P<month>0?[1-9]|1[0-2])(?:\s*월\s*|[-/]|(?(year)\.|(?!)))"
                   r"(?P<day>0?[1-9]|[12]\d|3[01])(?:\s*일)?(?!\d)")
_TIME = re.compile(r"(?<![A-Za-z0-9])(?:(오전|오후)\s*)?([01]?\d|2[0-3])"
                   r"(?::([0-5]\d)|\s*시(?:\s*([0-5]?\d)\s*분)?(?=$|\W|경|까지|부터|에|로|이며))(?!\d)")
_STAGE = re.compile(r"샘플|시제품|초도\s*양산|첫\s*양산|양산\s*(?:첫\s*회|초도|첫\s*물량)|양산")
_ARRIVAL = re.compile(r"도착|입고")
_DISPATCH = re.compile(r"발송|(?<!제)출하|출발|선적")
_DELIVERY = re.compile(r"도착|입고|발송|(?<!제)출하|출발|선적|납품|납기|인도")
_OTHER_DATE = re.compile(r"견적|제출|회신\s*기한|지정표|답변표")
_REPLY_DEADLINE = re.compile(r"까지[^.;]*?(?:희망|요청)\s*(?:납품|도착)일(?:의|에\s*대한)?\s*가능\s*여부[^.;]*?(?:회신|답변)")
_SITE = re.compile(r"\b[A-Z][A-Z0-9]*-[A-Z0-9]+(?:-[A-Z0-9]+)*(?=(?:\s*(?:으?로|에|까지|에서))?\s*(?:도착|입고))"
                   r"|(?<![A-Za-z0-9-])[A-Z][A-Z0-9-]*-RECV(?:-[A-Z0-9]+)*(?![A-Za-z0-9-])")
_DESIRED = re.compile(r"희망|목표|원하는|바라는|바란다")
_COMMITMENT = re.compile(r"(?:확정|확약)(?:된|한)?\s*(?:납기|납품|도착|일정)|"
                         r"(?:도착|납기|납품|인도)(?:일|일자|일정)?(?:을|를|이|로|는)?\s*(?:확약|확정|보장|약속)"
                         r"|(?:확약|확정|보장|약속)(?:한다|합니다|했다|했습니다)|(?:납품|공급|인도)하겠습니다")
_DIRECTIVE = re.compile(r"(?:납품|공급|배송|도착|인도)(?:을|를)?\s*(?:해\s*달|해\s*주|하여\s*주|해야|하라|하세요|요청|필수)"
                        r"|반드시\s*[^,;.]{0,30}(?:도착|납품|공급)")
_NON_AFFIRMATIVE = re.compile(r"^\s*(?:하지\s*[않못]|할\s*수\s*(?:없|있는지)|"
                              r"(?:일|일정)?(?:은|는|이|가|이란|이라는\s*(?:뜻|의미)[이가]?|한다는\s*(?:뜻|의미)[이가]?)?"
                              r"\s*아[님니닌닙]|(?:을|를)?\s*(?:여부|요청|문의))")
_REPLY_ACTION = re.compile(r"회신|답변|제시|알려")
_REPLY_DATE = re.compile(r"(?P<committed>확약\s*(?:가능(?:한)?\s*)?(?:납기일?|일자|일|날짜)|확정\s*납기일?)"
                         r"|(?P<possible>가능\s*(?:한\s*)?(?:납기일?|일자|일|날짜))")
_ACTOR = r"(?<![A-Za-z0-9-])(?:[A-Z](?:-[A-Z]+)?|공급자|공급사|협력사|고객사)(?![A-Za-z0-9-])"
_RESPONDER = re.compile(rf"({_ACTOR})(?:가|이|는|은|\s*(?:측\s*)?회신)")
_RECIPIENT = re.compile(rf"({_ACTOR})(?:으?로|에게|에)\s*(?:(?:납품\s*)?(?:확약일|확정일|가능일)(?:을|를)?\s*)?(?:회신|답변)")
# A date in a different sentence or table row cannot supply another row's destination or modality.
_SENTENCES = re.compile(r"[!?。;\n]|\.(?!\d)(?:\s+|$)")


def _affirmative(pattern, text):
    return any(text[max(match.start()-1, 0):match.start()] not in {"미", "비"}
               and not _NON_AFFIRMATIVE.match(text[match.end():]) for match in pattern.finditer(text))


@dataclass(frozen=True)
class _DateClaim:
    date: tuple
    time: tuple | None
    stage: str
    sites: frozenset
    event: str
    desired: bool
    committed: bool
    directive: bool


def _time_of_day(part):
    match = _TIME.search(part)
    if match is None:
        if "정오" in part:
            return 12, 0
        if "자정" in part:
            return 0, 0
        return None
    meridiem, hour, minutes, korean_minutes = match.groups()
    hours = int(hour)
    if meridiem:
        hours = hours % 12 + (12 if meridiem == "오후" else 0)
    return hours, int(minutes or korean_minutes or 0)


def _stage(part):
    labels = _STAGE.findall(part)
    if len(labels) != 1:
        return ""
    if labels[0] in {"샘플", "시제품"}:
        return "sample"
    return "production" if labels[0] == "양산" else "first production"


def _date_parts(sentence, dates):
    """Keep lists sharing a trailing destination/verb, but bind each date to its own item."""
    start = 0
    for left, right in zip(dates, dates[1:]):
        gap = sentence[left.end():right.start()]
        separators = list(re.finditer(r",(?!\d{3}(?:\D|$))|·(?=\s*(?:샘플|시제품|첫|양산|초도))", gap))
        stages = list(_STAGE.finditer(gap))
        cut = (left.end() + separators[-1].end() if separators else
               left.end() + stages[-1].start() if stages else right.start())
        yield sentence[start:cut]
        start = cut
    yield sentence[start:]


def _date_claims(text):
    for sentence in _SENTENCES.split(text):
        dates = list(_DATE.finditer(sentence))
        if not dates or not _DELIVERY.search(sentence):
            continue
        parts = list(_date_parts(sentence, dates))
        shipping = [p for p in parts if not _REPLY_DEADLINE.search(p)
                    and (_DELIVERY.search(p) or not _OTHER_DATE.search(p))]
        shared = " ".join(shipping)
        for match, part in zip(dates, parts):
            if part not in shipping:
                continue
            sites = frozenset(_SITE.findall(part))
            common_sites = frozenset(_SITE.findall(shared))
            if not sites and len(common_sites) == 1:
                sites = common_sites
            event_text = part if _ARRIVAL.search(part) or _DISPATCH.search(part) else shared
            event = "arrival" if _ARRIVAL.search(event_text) else "dispatch" if _DISPATCH.search(event_text) else ""
            mode_text = part if any(rx.search(part) for rx in (_DESIRED, _COMMITMENT, _DIRECTIVE)) else shared
            yield _DateClaim((match["year"], int(match["month"]), int(match["day"])), _time_of_day(part),
                             _stage(part), sites, event, _affirmative(_DESIRED, mode_text), _affirmative(_COMMITMENT, mode_text),
                             _affirmative(_DIRECTIVE, mode_text))


def _check_reply(text, quotes):
    kinds = {m.lastgroup for m in _REPLY_DATE.finditer(text)}
    if not kinds or not _REPLY_ACTION.search(text):
        return
    for quote in quotes:
        if not _REPLY_ACTION.search(quote):
            continue
        if not kinds.issubset(m.lastgroup for m in _REPLY_DATE.finditer(quote)):
            continue
        responders = set(_RESPONDER.findall(quote))
        named = {party for party in responders if party.isascii()}
        mentioned = set(re.findall(_ACTOR, text))
        explicit_subjects = {party for party in _RESPONDER.findall(text) if party.isascii()}
        # "A에게 확약일 회신을 요청" addresses the request to A; "A에게 확약일을 회신"
        # sends the reply in the opposite direction.
        recipients = {m[1] for m in _RECIPIENT.finditer(text)
                      if not re.match(r"(?:을|를)?\s*요청|하도록\s*요청|해\s*줄\s*것을\s*요청", text[m.end():])}
        if (responders.intersection(recipients) or (named and not named.intersection(mentioned))
                or (named and explicit_subjects and named.isdisjoint(explicit_subjects))):
            continue
        return
    raise ValueError("가능일·확약일 중 요청한 날짜 종류와 회신 주체를 인용에서 확인해 주세요.")


def delivery_merge_key(text):
    """Compare the schedules that would survive in the canonical requirement text."""
    reply_kinds = frozenset(m.lastgroup for m in _REPLY_DATE.finditer(text)) if _REPLY_ACTION.search(text) else frozenset()
    responders = frozenset(_RESPONDER.findall(text)) if reply_kinds else frozenset()
    return frozenset(_date_claims(text)), reply_kinds, responders


def check_delivery_summary(text, citations):
    quotes = [c["quote"] for c in citations]
    _check_reply(text, quotes)
    claims = list(_date_claims(text))
    if not claims:
        return
    evidence = [entry for quote in quotes for entry in _date_claims(quote)]
    # A separate arrival-location citation may qualify the same explicitly named shipment.
    locations = {(_stage(part), frozenset(_SITE.findall(part))) for quote in quotes
                 for part in _SENTENCES.split(quote) if not _DATE.search(part) and _ARRIVAL.search(part) and _stage(part)}
    for claim in claims:
        matches = [e for e in evidence if e.date[1:] == claim.date[1:]
                   and (not claim.date[0] or e.date[0] == claim.date[0])
                   and (claim.time is None or e.time == claim.time)
                   and e.stage == claim.stage and (claim.sites == e.sites or
                       (not e.sites and (claim.stage, claim.sites) in locations))
                   and (not claim.event or not e.event or claim.event == e.event)]
        if not matches:
            raise ValueError("납기 인용에서 같은 물량의 도착·출하 날짜와 목적지를 확인해 주세요.")
        if not any(claim.desired == e.desired
                   and (not claim.committed or e.committed) and (not claim.directive or e.directive) for e in matches):
            raise ValueError("고객 희망일, 납품 지시와 공급자 확약의 차이를 인용대로 보존해 주세요.")

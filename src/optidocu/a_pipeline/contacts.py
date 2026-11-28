"""Customer inquiry contacts explicitly designated in a drawing."""
import re

_TEAM = r"(?:[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)*|[가-힣]{2,}(?:팀|부서|실))"
_DIRECTIVE = re.compile(
    rf"(?P<subject>[가-힣A-Za-z0-9-]+(?: [가-힣A-Za-z0-9-]+)?)\s+(?:관련\s+[^.!?\n]{{1,40}}?(?:은|는)|문의는|질의는)\s*"
    rf"(?P<teams>{_TEAM}(?:\s*(?:·|,|/|및)\s*{_TEAM})*)\s*(?:으?로|에|에게)\s*"
    r"(?:질의|문의)(?:한다|합니다|하십시오|하세요)(?:[.]|(?=\s*$))"
)


def _states_subject(mention, text):
    for sentence in re.split(r"[.!?。\n]", text):
        if (mention.search(sentence)
                and not re.search(r"(?:별도|다른)\s*(?:요구|항목).{0,32}(?:함께\s*검토|참조|참고)", sentence)):
            return True
    return False


def link_inquiry_contacts(requirements, sources):
    linked = {}
    for source in sources:
        if not source.get("is_drawing"):
            continue
        for directive in _DIRECTIVE.finditer(source["text"]):
            subject = directive["subject"]
            # Resolve a short subject only when the same passage gives one qualifier.
            qualifiers = set(re.findall(rf"([가-힣A-Za-z0-9-]+ {re.escape(subject)})(?:에|의|은|는|을|를)",
                                        source["text"][:directive.start()]))
            if len(qualifiers) > 1:
                continue
            subject = next(iter(qualifiers), subject)
            mention = re.compile(rf"(?<![가-힣A-Za-z0-9-]){re.escape(subject)}(?=$|[\s,.:·]|[은는이가의를을에])")
            contact = dict(departments=re.split(r"\s*(?:·|,|/|및)\s*", directive["teams"]),
                           chunk_id=source["chunk_id"], filename=source.get("filename"),
                           origins=source.get("origins", []), quote=directive.group().strip())
            for row in requirements:
                if _states_subject(mention, row["text"]) and any(
                    _states_subject(mention, c["quote"]) for c in row.get("citations", [])
                ):
                    contacts = linked.setdefault(row["requirement_id"], [])
                    if contact not in contacts:
                        contacts.append(contact)
    return linked


def draft_contact_context(points, requirements, sources, chunk_ids):
    """Recover point-specific contacts for draft requests, including saved older assignments."""
    contacts = link_inquiry_contacts(requirements, sources)
    selected = [{**point, "customer_inquiry_contacts": contacts[point["requirement_id"]]}
                if point["requirement_id"] in contacts else point for point in points]
    excerpts = {s["chunk_id"]: s for s in sources if s["chunk_id"] in chunk_ids}
    for point in selected:
        for contact in contacts.get(point["requirement_id"], []):
            excerpts.setdefault(contact["chunk_id"], {**contact, "text": contact["quote"]})
    return selected, list(excerpts.values())

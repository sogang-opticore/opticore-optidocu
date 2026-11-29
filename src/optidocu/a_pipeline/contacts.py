"""Link explicit inquiry instructions on customer drawings to cited RFQ requirements."""
import re
from collections import defaultdict


_DEPARTMENT = r"(?:[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+|[A-Z]{2,}|[가-힣]{2,}(?:팀|부|본부|센터))"
_SEPARATOR = r"(?:\s*[·,/&]\s*|\s+및\s+)"
_DIRECTIVE = re.compile(
    r"(?P<subject>[\w-]+(?:\s+[\w-]+)*?)"
    r"(?:\s*(?:관련|에\s*(?:대한|관한))\s+[가-힣 ]+?)?(?:은|는|을|를)\s+"
    rf"(?P<recipients>{_DEPARTMENT}(?:{_SEPARATOR}{_DEPARTMENT})*)"
    r"(?:으?로|에(?:게)?)\s*(?:문의|질의)(?:한다|합니다|하세요|하십시오|해\s*주세요)[.!。]?"
)


def _drawing_directives(source):
    for paragraph in source["text"].splitlines():
        if "문의" not in paragraph and "질의" not in paragraph:
            continue
        sentences = re.findall(r"[^.!?。]+[.!?。]?", paragraph)
        for index, sentence in enumerate(sentences):
            quote = sentence.strip()
            match = _DIRECTIVE.fullmatch(quote)
            if not match:
                continue
            subject = re.sub(r"\s+(?:문의|질의)$", "", match["subject"].strip())
            # A short reference can point back to a more specific part in this paragraph.
            # Keep the qualifier so e.g. two kinds of contact surface are not conflated.
            if " " not in subject:
                earlier = " ".join(sentences[:index])
                qualifiers = set(re.findall(r"(?<![\w-])([\w-]{2,})\s+" + re.escape(subject)
                                            + r"(?=\W|$|[은는이가을를에의])", earlier))
                if len(qualifiers) > 1:
                    continue
                if qualifiers:
                    subject = f"{qualifiers.pop()} {subject}"
            if subject in {"사항", "방법", "대상", "조건", "문의", "질의", "관련 사항", "자세한 사항"}:
                continue
            pattern = re.compile(r"(?<![\w-])" + r"\s+".join(map(re.escape, subject.split()))
                                 + r"(?=\W|$|[은는이가을를에의와과도])")
            yield pattern, {"departments": re.split(_SEPARATOR, match["recipients"]),
                            "chunk_id": source["chunk_id"], "filename": source["filename"],
                            "origins": source.get("origins", []), "quote": quote}


def _states_subject(mention, text):
    for sentence in re.split(r"[.!?。\n]", text):
        if (mention.search(sentence)
                and not re.search(r"(?:별도|다른)\s*(?:요구|항목).{0,32}(?:함께\s*검토|참조|참고)", sentence)):
            return True
    return False


def link_inquiry_contacts(requirements, sources):
    """Require a named recipient, an explicit topic and a matching original citation."""
    drawings = [directive for source in sources if source.get("is_drawing")
                for directive in _drawing_directives(source)]
    if not drawings:
        return {}
    by_filename = defaultdict(list)
    for source in sources:
        by_filename[source["filename"]].append(source)

    linked = {}
    for row in requirements:
        quotes = [cite["quote"] for cite in row.get("citations", []) if cite.get("quote")
                  and any(cite["quote"] in source["text"] and
                          (not cite.get("chunk_id") or cite["chunk_id"] == source["chunk_id"])
                          for source in (by_filename[cite["filename"]] if cite.get("filename") else sources))]
        contacts = [contact for topic, contact in drawings if _states_subject(topic, row["text"])
                    and any(_states_subject(topic, quote) for quote in quotes)]
        if contacts:
            linked[row["requirement_id"]] = contacts
    return linked


def draft_contact_context(points, requirements, sources, chunk_ids):
    """Recover point-specific contacts for draft requests, including saved older assignments."""
    contacts = link_inquiry_contacts(requirements, sources)
    selected = [{**point, "customer_inquiry_contacts": contacts[point["requirement_id"]]}
                if point["requirement_id"] in contacts else point for point in points]
    quotes_by_chunk = defaultdict(set)
    for point in selected:
        for contact in contacts.get(point["requirement_id"], []):
            quotes_by_chunk[contact["chunk_id"]].add(contact["quote"])
    excerpts = [s for s in sources if s["chunk_id"] in chunk_ids]
    for source in sources:
        chunk_id = source["chunk_id"]
        quotes = quotes_by_chunk.get(chunk_id)
        if quotes and chunk_id not in chunk_ids:
            # Multiple instructions share one source ID. Preserve their original positions.
            excerpts.append(source if len(quotes) > 1 else {**source, "text": next(iter(quotes))})
    return selected, excerpts

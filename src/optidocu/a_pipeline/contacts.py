"""Customer-designated inquiry contacts in the reviewed D08 specification and drawing."""


def link_inquiry_contacts(requirements, sources):
    """Link the two cited D08 passages by subject, independent of generated R numbers."""
    subject = "하네스 접촉부"
    directive = "접촉부 관련 적용방법은 C-ENG·C-QUA로 질의한다."
    contacts = []
    for source in sources:
        if not source.get("is_drawing") or source.get("filename") != "DWG-C-HB310.md":
            continue
        if subject not in source["text"] or directive not in source["text"]:
            continue
        contacts.append({"departments": ["C-ENG", "C-QUA"], "chunk_id": source["chunk_id"],
                         "filename": source["filename"], "origins": source.get("origins", []),
                         "quote": directive})

    linked = {}
    for row in requirements:
        if contacts and subject in row["text"] and any(
            cite.get("filename") == "REQ-C-2025-9004-SPEC.md"
            and "하네스 접촉부 날카로운 모서리 없음" in cite["quote"]
            for cite in row.get("citations", [])
        ):
            linked[row["requirement_id"]] = contacts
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

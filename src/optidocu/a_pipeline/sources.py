"""Build model inputs from one immutable intake, retaining source locators."""
import xml.etree.ElementTree as ET

from optidocu.ingestion.header import parse_header


def _svg_text(data):
    if b"<!doctype" in data.lower() or b"<!entity" in data.lower():
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    return [(i, " ".join("".join(node.itertext()).split())) for i, node in enumerate(root.iter(), 1)
            if node.tag.rsplit("}", 1)[-1] in {"title", "text", "desc"}]


def collect(backend, intake_id, drawing_ids=()):
    packet = backend.intake_chunks(intake_id)
    documents = {d["document_id"]: d for d in packet["documents"]}
    if set(drawing_ids) - documents.keys():
        raise ValueError("도면 ID가 현재 접수에 없습니다.")
    sources, warnings = [], []

    def add(doc, ident, text, origins, **fields):
        sources.append({"chunk_id": ident, "document_id": doc["document_id"], "filename": doc["filename"],
                        "text": text, "origins": origins, "role": doc["role"],
                        "is_drawing": doc["document_id"] in drawing_ids or doc["file_format"] == "svg",
                        **fields})

    for record in packet["chunks"]:
        doc = documents[record["document_id"]]
        chunk = record["chunk"]
        add(doc, chunk["chunk_id"], chunk["text"], record["origins"],
            locator=chunk.get("locator"), section=chunk["section"], table_header=chunk.get("table_header"), kind=chunk["kind"])
    for ident, doc in documents.items():
        if doc["file_format"] == "svg":
            _, data = backend.intake_original(intake_id, ident)
            nodes = [(i, text) for i, text in _svg_text(data) if text]
            for i, text in nodes:
                add(doc, f"{ident}#svg-{i}", text, [{"kind": "svg_node", "ordinal": i}])
            if not nodes:
                warnings.append({"document_id": ident, "reason": "drawing_requires_manual_read"})
        elif doc["status"] != "processed" or not doc["chunk_count"]:
            warnings.append({"document_id": ident, "reason": doc.get("reason") or "no_text"})
        if doc["file_format"] == "markdown" and (doc["header"] or doc["title"]):
            _, data = backend.intake_original(intake_id, ident)
            lines = data.decode("utf-8-sig").splitlines()
            end = parse_header(lines).end_line or 1
            add(doc, f"{ident}#header", "\n".join(lines[:end]), [{"kind": "lines", "lines": f"L1-L{end}"}])
    for item in packet["diagnostics"]:
        if item["code"] in {"no_text_layer", "xlsx_limit_exceeded"}:
            warnings.append(item)
    return sources, warnings

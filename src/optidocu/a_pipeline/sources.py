"""Build model inputs from one immutable intake, retaining source locators."""
from optidocu.ingestion.drawing import text_nodes
from optidocu.ingestion.header import parse_header


def _svg_text(data):
    """(노드 차례, 글) — 도면 모듈(text_nodes)과 같은 규칙. DTD · 엔티티가 든 SVG 는 읽지 않는다."""
    return [(node["ordinal"], node["text"]) for node in text_nodes(data)]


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
            nodes = text_nodes(data)
            for node in nodes:
                # 글자 노드의 도면 좌표를 함께 남긴다 — 인용이 도면 어느 자리인지 미리보기(drawing.png)에서 되짚는다.
                origin = {"kind": "svg_node", "ordinal": node["ordinal"]}
                origin.update({k: node[k] for k in ("x", "y") if node[k] is not None})
                add(doc, f"{ident}#svg-{node['ordinal']}", node["text"], [origin])
            if not nodes:
                warnings.append({"document_id": ident, "reason": "drawing_requires_manual_read",
                                 "preview": f"/api/v1/rfqs/{intake_id}/documents/{ident}/drawing.png"})
        elif doc["status"] != "processed" or not doc["chunk_count"]:
            warnings.append({"document_id": ident, "reason": doc.get("reason") or "no_text"})
        if doc["file_format"] == "markdown" and (doc["header"] or doc["title"]):
            _, data = backend.intake_original(intake_id, ident)
            lines = data.decode("utf-8-sig").splitlines()
            if ident in drawing_ids:
                images = {line.strip().split("](", 1)[1][:-1].removeprefix("./") for line in lines
                          if line.strip().startswith("![") and "](" in line and line.strip().endswith(")")}
                for name in images:
                    matches = [key for key, d in documents.items() if d["filename"] == name and d["file_format"] == "svg"]
                    if len(matches) == 1:
                        for source in sources:
                            if source["document_id"] == ident:
                                source.setdefault("embedded_drawing_ids", []).extend(matches)
            end = parse_header(lines).end_line or 1
            add(doc, f"{ident}#header", "\n".join(lines[:end]), [{"kind": "lines", "lines": f"L1-L{end}"}])
    for item in packet["diagnostics"]:
        if item["code"] in {"no_text_layer", "xlsx_limit_exceeded"}:
            warnings.append(item)
    return sources, warnings

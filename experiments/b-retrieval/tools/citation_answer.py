"""실험 6 · 실제 답변 — 조건별 근거 입력을 만들고(prepare), 서버에서 받은 응답을 제품과 같게 후처리한다(score).

    # 동결 제품을 실제 서비스 경로로 채점(개발 전용, 응답/정답 관련 산출물은 artifacts 아래)
    python experiments/b-retrieval/tools/citation_answer.py score --condition product --product-check \\
        --out artifacts/b-retrieval/product-dev --shared-cache artifacts/b-retrieval/product-cache

    # 1) 근거 입력과 호출 목록(로컬)
    python experiments/b-retrieval/tools/citation_answer.py prepare artifacts/b-retrieval/citation/baseline-v1 \\
        --condition sentence --scope-name v1 --sample results/…/sample.json --out artifacts/b-retrieval/exp6/6-0
    # 2) 호출(서버) — citation_llm.py calls-<조건>.jsonl --out responses-<조건>.jsonl
    # 3) 후처리(로컬)
    python experiments/b-retrieval/tools/citation_answer.py score --out artifacts/b-retrieval/exp6/6-0 --condition sentence

조건
- sentence: 문장 입력 — citation_scope 의 ②(강조 문장 + 앞뒤 한 문장 · 표 이웃 행, 1,920자). 문장마다 근거 번호
- chunk: 조각 입력 — ② 필터를 통과한 검색 조각 원문을 과거 먼저 · 현재는 검색 순위대로 · 같은 구간은 한 번 · 2,400자까지
  (마지막 조각은 남은 길이만큼 자름, 실험 1 · 2 규칙). 조각마다 근거 번호
두 조건 모두 제품 답변 단계를 그대로 쓴다 — 범위별 지시문 · 응답 형식(history: Answer · rfq: ScopedAnswer · both: BothAnswer),
번호 머리(S / R / H), 후처리(both 는 칸과 근거 출처 대조 both_findings, 수치 대조 verify, 상태 decide).
제품의 답 관계 점검(인용 문장에 질문 낱말이 하나도 없으면 버림)은 score --product-check 로 켠다(기록 #34 전 결과에는 없다).
제품은 질문 낱말이 근거에 하나도 닿지 않으면 주제 판단을 먼저 하는 지시문을 쓰는데, 두 조건을 같게 견주려고 기본 지시문만 쓴다.
근거 출처 표기는 두 조건 모두 파일 경로로 만든다(현재 RFQ · 과거 회신 · 사내 문서).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(TOOLS))

import product_hits as PH  # noqa: E402
import score as SC  # noqa: E402
from citation_hits import merge_whitespace  # noqa: E402
from optidocu.b_pipeline import answer as A  # noqa: E402
from optidocu.b_pipeline import service  # noqa: E402
from optidocu.b_pipeline.interpret import interpret  # noqa: E402

STAGE = {"history": "B.answer", "rfq": "B.answer.rfq", "both": "B.answer.both"}
SPEC = {"history": ("optidocu.b_pipeline.answer:INSTRUCTION", "optidocu.b_pipeline.answer:Answer"),
        "rfq": ("optidocu.b_pipeline.answer:RFQ_INSTRUCTION", "optidocu.b_pipeline.answer:ScopedAnswer"),
        "both": ("optidocu.b_pipeline.answer:BOTH_INSTRUCTION", "optidocu.b_pipeline.answer:BothAnswer")}
SCHEMA = {"history": A.Answer, "rfq": A.ScopedAnswer, "both": A.BothAnswer}
PROMPT_P1 = {"history": "citation_prompts:INSTRUCTION_P1", "rfq": "citation_prompts:RFQ_INSTRUCTION_P1",
             "both": "citation_prompts:BOTH_INSTRUCTION_P1"}
CHUNK_BUDGET = 2400


def label(path: str, source: str) -> str:
    parts = Path(path).parts
    name = Path(path).name
    if source == "current":
        return f"현재 RFQ · {name}"
    if parts[0] == "histories" and len(parts) > 2:
        return f"과거 회신 · 사례 {parts[1]} · {name}"
    return f"사내 문서 · {name}"


def passage_of(path: str, source: str) -> dict:
    parts = Path(path).parts
    case = parts[1] if source == "history" and parts[0] == "histories" and len(parts) > 2 else ""
    return {"doc_id": Path(path).stem, "case_id": case}


def prepare(args):
    directory = args.data_root / args.split
    questions = {q["id"]: q for q in SC.read_lines(directory / "questions.jsonl")}
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    sample = json.loads(args.sample.read_text(encoding="utf-8"))
    ids = [i["id"] if isinstance(i, dict) else i for i in sample.get("items", sample)]
    raw: dict[str, str] = {}

    def text_of(path: str) -> str:
        if path not in raw:
            raw[path] = (args.dataset_root / path).read_text(encoding="utf-8")
        return raw[path]

    candidates = {r["id"]: r for r in SC.read_lines(args.folder / "candidates.jsonl")}
    scope_rows = {r["id"]: r for r in SC.read_lines(args.folder / f"scope-{args.scope_name}.jsonl")} \
        if args.condition == "sentence" else {}
    stage2 = {r["id"]: r["hits"] for r in SC.read_lines(args.folder / "stage2.jsonl")}
    calls, items = [], []
    for qid in ids:
        q = questions[qid]
        scope = PH.SCOPE[q["mode"]]
        moment = datetime.fromisoformat(q["as_of"])
        reading = interpret(q["question"], now=moment, as_of=moment, scope=scope)
        units = []                                          # (출처, 글, 원문 구간들)
        if args.condition == "sentence":
            rows = {(src, r["p"], r["s"]): r for src, rs in candidates[qid]["sources"].items() for r in rs}
            m = scope_rows[qid]["methods"][args.method]
            keys = [tuple(c["unit"]) for c in m["core"]] + [tuple(x["unit"]) for x in m["added"]]
            for key in sorted(set(keys), key=lambda k: (k[0] != "current", k[1], k[2])):
                r = rows[key]
                units.append((key[0], r["text"], r["spans"]))
        else:
            hits = sorted(stage2[qid], key=lambda h: 0 if h["source"] == "history" else 1)   # 과거 먼저, 안에서는 검색 순위
            used, seen, groups = 0, [], []
            for h in hits:
                a, b = h["start"], h["end"]
                for p, x, y in seen:
                    if p == h["path"] and x <= a < y:
                        a = y
                if a >= b or used >= CHUNK_BUDGET:
                    continue
                b = min(b, a + CHUNK_BUDGET - used)
                used += b - a
                seen.append((h["path"], a, b))
                if groups and groups[-1][0] == h["source"] and groups[-1][2][-1][0] == h["path"]:
                    groups[-1][2].append([h["path"], a, b])
                else:
                    groups.append((h["source"], None, [[h["path"], a, b]]))
            for src, _, spans in groups:
                text = "\n".join(text_of(p)[a:b].strip() for p, a, b in spans)
                units.append((src, text, spans))
        prefix = {"history": "S"} if scope == "history" else {"current": "R", "history": "H"}
        counters, by_id, grouped = {}, {}, {"current": [], "history": []}
        for src, text, spans in units:
            head = prefix.get(src)
            if head is None:
                continue
            counters[head] = counters.get(head, 0) + 1
            sid = f"{head}{counters[head]}"
            path = spans[0][0]
            row = {"id": sid, "text": text, "source": label(path, src)}
            by_id[sid] = {**row, "origin": "current_rfq" if src == "current" else "history", "spans": spans,
                          "passage": passage_of(path, src)}
            grouped[src].append(row)
        if scope == "history":
            payload = {"question": reading.question, "as_of": reading.as_of[:10], "sentences": grouped["history"]}
        else:
            payload = {"question": reading.question, "as_of": reading.as_of[:10],
                       "current_rfq": {"sentences": grouped["current"]}}
            if scope == "both":
                payload["history"] = {"sentences": grouped["history"]}
        instruction, schema = SPEC[scope]
        if args.prompt == "p1":                             # 지시문 보강안(citation_prompts) · 분해한 물음을 함께 넘김
            instruction = PROMPT_P1[scope]
            queries = candidates[qid].get("queries") if scope == "both" else None
            if queries:
                payload["question_parts"] = {"current_rfq": queries["current"]["question"],
                                             "history": queries["history"]["question"]}
        key = f"{args.name or args.condition}:{qid}"
        if by_id:
            calls.append({"key": key, "stage": STAGE[scope], "instruction": instruction, "schema": schema,
                          "preamble": "optidocu.b_pipeline.answer:PREAMBLE", "payload": payload})
        item = {"key": key, "id": qid, "mode": q["mode"], "scope": scope, "question": reading.question,
                "by_id": by_id, "chars": sum(len(r["text"]) for r in by_id.values()), "units": len(by_id),
                "gate": candidates[qid].get("gate")}
        if args.history_pass and scope == "both" and grouped["history"]:
            # 과거 칸 2단계(기록 #33) — 과거 문장만 · 질문의 과거 부분만으로 한 번 더 묻는다. 번호는 S 로 바꿔 넘긴다
            queries = candidates[qid].get("queries")
            asked = queries["history"]["question"] if queries else reading.question
            h_map = {f"S{n}": row["id"] for n, row in enumerate(grouped["history"], 1)}
            sentences = [{**row, "id": sid} for sid, row in zip(h_map, grouped["history"])]
            calls.append({"key": f"{args.name or args.condition}-h:{qid}", "stage": STAGE["history"],
                          "instruction": SPEC["history"][0], "schema": SPEC["history"][1],
                          "preamble": "optidocu.b_pipeline.answer:PREAMBLE",
                          "payload": {"question": asked, "as_of": reading.as_of[:10], "sentences": sentences}})
            item["h_pass"] = {"question": asked, "map": h_map}
        items.append(item)
    args.out.mkdir(parents=True, exist_ok=True)
    name = args.name or args.condition
    (args.out / f"calls-{name}.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in calls),
                                                           encoding="utf-8")
    (args.out / f"items-{name}.jsonl").write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items),
                                                           encoding="utf-8")
    chars = [i["chars"] for i in items]
    print(json.dumps({"condition": name, "questions": len(items), "calls": len(calls),
                      "chars_median": statistics.median(chars), "chars_max": max(chars),
                      "units_median": statistics.median(i["units"] for i in items)}, ensure_ascii=False))


def score(args):
    directory = args.data_root / args.split
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    name = args.name or args.condition
    items = {i["key"]: i for i in SC.read_lines(args.out / f"items-{name}.jsonl")}
    responses = {r["key"]: r for r in SC.read_lines(args.out / f"responses-{name}.jsonl")}
    raw: dict[str, str] = {}
    rows = []
    for key, item in items.items():
        g = gold[item["id"]]
        by_id = item["by_id"]
        hits = [{"path": p, "sha256": catalog["files"][p]["sha256"], "start": a, "end": b}
                for r in by_id.values() for p, a, b in r["spans"]]
        for h in hits:
            if h["path"] not in raw:
                raw[h["path"]] = (args.dataset_root / h["path"]).read_text(encoding="utf-8")
        hits = merge_whitespace(hits, raw)                  # 이웃 문장 사이 공백을 잇는다(기록 #7)
        evidence_complete = SC.evaluate(g, hits)["complete"] if hits else False
        response = responses.get(key)
        kept, dropped, status = [], [], "insufficient_evidence"
        if response and response["ok"]:
            result = SCHEMA[item["scope"]].model_validate(response["result"])
            if item["scope"] == "both":
                slots, misplaced = A.both_findings(result)
                dropped += misplaced
                for allowed, finding in slots:
                    within = {sid: row for sid, row in by_id.items() if sid[:1] in allowed}
                    ok, lost = A.verify([A.Finding(sentence_ids=finding.sentence_ids, text=finding.text)], within,
                                        question=item["question"])
                    kept += ok
                    dropped += lost
            else:
                kept, dropped = A.verify(list(result.findings), by_id, question=item["question"])
            status = A.decide(result, kept, question=item["question"])
        extra = responses.get(f"{name}-h:{item['id']}") if args.history_merge != "off" and item.get("h_pass") else None
        added = []
        if extra and extra["ok"]:                           # 과거 칸 2단계 답을 보탠다(기록 #33)
            h_map = item["h_pass"]["map"]
            within = {sid: row for sid, row in by_id.items() if sid.startswith("H")}
            moved = [A.Finding(sentence_ids=[h_map.get(i.strip(), i) for i in f.sentence_ids], text=f.text)
                     for f in A.Answer.model_validate(extra["result"]).findings]
            ok, lost = A.verify(moved, within, question=item["h_pass"]["question"])
            main_h = {sid for f in kept for sid in f["sentence_ids"] if sid.startswith("H")}
            if args.history_merge == "empty":
                added = ok if not main_h else []
            else:                                           # new — 본답이 인용하지 않은 과거 문장을 쓴 답만
                added = [f for f in ok if set(f["sentence_ids"]) - main_h]
            kept = kept + added
            if added and status == "insufficient_evidence":
                status = "answered"
        gate = item.get("gate")
        required_gate = {"anchored", "salient", "codes", "focused"}
        if args.product_check and (not isinstance(gate, dict) or not required_gate.issubset(gate)):
            raise ValueError(f"{item['id']}: incomplete gate; regenerate candidates before --product-check")
        if args.product_check and gate and (item["scope"] == "history" or gate["anchored"]):
            # 제품의 답 관계 점검(service.ask) — 인용 문장이 질문의 드문 낱말 · 번호를 하나도 담지 않으면 버린다.
            # 지목한 사례의 조각에서 온 문장만 인용했으면 그대로 둔다(기록 #34)
            focused = gate["focused"]
            in_case = lambda row: all(any(p == fp and a < fb and fa < b for fp, fa, fb in focused)  # noqa: E731
                                      for p, a, b in row["spans"])
            on_topic = []
            for finding in kept:
                rows_ = [by_id[sid] for sid in finding["sentence_ids"]]
                if service._on_topic(rows_, set(gate["salient"]), gate["codes"]) or all(in_case(r) for r in rows_):
                    on_topic.append(finding)
                else:
                    dropped.append({"text": finding["text"], "reason": "질문과 관계없는 근거 문장입니다."})
            kept = on_topic
            if not kept:
                status = "insufficient_evidence"
        cited = {sid for f in kept for sid in f["sentence_ids"]}
        evidence = [(e["path"], s, t) for e in g["evidence"].values()
                    for s, t in ([(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])])]
        on_gold = [sid for sid in cited if any(p == ep and a < t and s < b for p, a, b in by_id[sid]["spans"]
                                              for ep, s, t in evidence)]
        rows.append({"key": key, "id": item["id"], "mode": item["mode"], "status": status,
                     "answer": "\n".join(f["text"] for f in kept), "kept": kept, "dropped": len(dropped),
                     "evidence_complete": evidence_complete, "cited": len(cited), "cited_on_gold": len(on_gold),
                     "chars": item["chars"], "units": item["units"], "history_added": len(added),
                     "error": (response or {}).get("error") if response else "응답 없음",
                     "usage": (response or {}).get("usage", {}), "duration_ms": (response or {}).get("duration_ms")})
    name = args.save_as or name
    (args.out / f"answers-{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                                                             encoding="utf-8")
    answered = [r for r in rows if r["status"] != "insufficient_evidence"]
    durations = sorted(r["duration_ms"] for r in rows if r["duration_ms"])
    tokens = [r["usage"].get("prompt_tokens", 0) for r in rows if r["usage"]]
    print(json.dumps({"condition": name, "questions": len(rows), "answered": len(answered),
                      "evidence_complete": sum(r["evidence_complete"] for r in rows),
                      "citation_on_gold": f"{sum(r['cited_on_gold'] for r in rows)}/{sum(r['cited'] for r in rows)}",
                      "errors": sum(1 for r in rows if r["error"]),
                      "prompt_tokens_median": statistics.median(tokens) if tokens else None,
                      "duration_ms_p50": statistics.median(durations) if durations else None}, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "score"):
        p = sub.add_parser(name)
        p.add_argument("--out", type=Path, required=True)
        conditions = ("sentence", "chunk", "product") if name == "score" else ("sentence", "chunk")
        p.add_argument("--condition", choices=conditions, required=True)
        p.add_argument("--name", default="", help="결과 이름(호출 key 머리 · 파일 이름). 비우면 --condition")
        p.add_argument("--split", default="dev")
        p.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
        p.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
        if name == "prepare":
            p.add_argument("folder", type=Path)
            p.add_argument("--sample", type=Path, required=True)
            p.add_argument("--scope-name", default="v1")
            p.add_argument("--method", default="pm1", help="sentence 조건에서 쓸 citation_scope 방식")
            p.add_argument("--prompt", choices=("base", "p1"), default="base", help="p1 = citation_prompts 지시문 보강안")
            p.add_argument("--history-pass", action="store_true",
                           help="혼합 질문에 과거 칸 2단계 호출을 더한다(과거 문장만 · 질문의 과거 부분, 기록 #33)")
        else:
            p.add_argument("--inputs-only", action="store_true", help="product: API 및 정답 없이 문항별 제품 입력 지문 확인")
            p.add_argument("--shared-cache", type=Path, help="product: 조건 사이에 공유하는 색인과 동일 API 입력의 응답")
            p.add_argument("--workers", type=int, default=5, help="product: 답 생성·채점 동시 호출 수")
            p.add_argument("--limit-dev", type=int, default=0, help="product: 개발 문항 일부만 점검")
            p.add_argument("--views", action=argparse.BooleanOptionalAction, default=None)
            p.add_argument("--focused", action=argparse.BooleanOptionalAction, default=None)
            p.add_argument("--trim-per-finding", action=argparse.BooleanOptionalAction, default=None,
                           help="product: 개별 답·출처 안에서만 인용을 정리한다(끔: 답 전체의 같은 출처와 비교)")
            p.add_argument("--require-selector", help="product: 실제 선택기가 다르면 평가 중단")
            p.add_argument("--history-merge", choices=("off", "new", "empty"), default="off",
                           help="과거 칸 2단계 답 합치기 — new: 본답이 인용하지 않은 과거 문장을 쓴 답만 · "
                                "empty: 본답의 과거 칸이 비었을 때만")
            p.add_argument("--save-as", default="", help="answers-<이름>.jsonl 의 이름(비우면 --name)")
            p.add_argument("--product-check", action=argparse.BooleanOptionalAction, default=None,
                           help="제품의 답 관계 점검(질문 낱말이 닿지 않은 인용 문장의 답을 버림)까지 한다 — "
                                "citation_hits 의 gate 가 있는 결과에서만(기록 #34)")
    args = parser.parse_args(argv)
    if args.command == "score" and args.condition == "product":
        from product_dev import run
        return run(args)
    return prepare(args) if args.command == "prepare" else score(args)


if __name__ == "__main__":
    sys.exit(main())

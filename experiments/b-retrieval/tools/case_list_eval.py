"""사례 목록 질문 평가 세트 만들기 · 채점 (NUM5 기록 #40).

    # 1) 질문 세트 — 개발 시나리오마다 보이는 과거 사례의 정답 메타데이터(사례 폴더 전체의 접수 문서 · 원래 RFQ 머리말)로
    python experiments/b-retrieval/tools/case_list_eval.py make --out artifacts/b-retrieval/exp7/case-list
    # 2) 제품으로 답하고 채점 — --no-case-lists 면 사례 목록 경로를 끈 지금 제품(보통 질의응답)
    python experiments/b-retrieval/tools/case_list_eval.py run --out artifacts/b-retrieval/exp7/case-list --name list \\
        --shared-cache artifacts/b-retrieval/exp6/6-9/cache

정답: 사례마다 대표 품번 · 판(접수 문서 · 원래 RFQ 머리말의 대상 · 도면), 고객(요청번호의 머리), 접수일(접수 문서의 작성 · 발행일).
시나리오에 보이는 사례(목록에 그 사례의 과거 문서가 하나라도 있음)만 셈한다 — 시스템이 모르는 사례는 답할 수 없다.
채점: 답 글에 나온 사례 번호(H00) 집합을 정답 집합과 견준다 — 완전 일치 · 정밀도 · 재현율. 정답이 없으면 사례 번호가 없어야 맞음.
「접수일 미확인 후보」 칸(접수 문서가 보이지 않는 사례)은 건수 밖이라 채점하지 않고, 거기 든 정답 수만 따로 센다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path[:0] = [str(REPO / "src"), str(TOOLS)]

from optidocu.ingestion.header import parse_header  # noqa: E402

PART = re.compile(r"(?<![A-Za-z0-9-])([A-Z]{1,3}-[A-Z]{2}\d{3})(?:\s*(?:/\s*)?([A-Z]\d?))?(?![A-Za-z0-9])")
DWG = re.compile(r"DWG-([A-Z]{1,3}-[A-Z]{2}\d{3})\s*/?\s*([A-Z]\d?)(?![A-Za-z0-9])")
CASE_ID = re.compile(r"(?<![A-Za-z0-9])H\d{2}(?![0-9])")


def truth(root: Path) -> dict[str, dict]:
    out = {}
    for case in sorted(p.name for p in (root / "histories").iterdir() if p.is_dir() and re.fullmatch(r"H\d{2}", p.name)):
        targets, intake, request = [], "", ""
        rfq_dir = root / "rfqs" / case
        files = sorted((root / "histories" / case).glob("*.md")) + (sorted(rfq_dir.glob("*.md")) if rfq_dir.exists() else [])
        for f in files:
            lines = f.read_text(encoding="utf-8").splitlines()
            h = parse_header(lines)
            is_intake = f.parent.parent.name == "histories" and "접수" in h.title and re.search("배정|담당", h.title)
            if is_intake:
                intake = (h.fields.get("작성·발행") or h.fields.get("열람 가능") or "")[:10]
                request = re.search(r"REQ-[A-Z]+-\d{4}-\d{4}", " ".join(h.fields.values())).group(0)
            if is_intake or f.parent.parent.name == "rfqs":
                targets += [v for k, v in h.fields.items() if "대상" in k or "요청번호" in k]
                if f.parent.parent.name == "rfqs":
                    targets.append(h.title)
                targets += [line for line in lines[:40] if "DWG-" in line]
        revs = {p: r for t in targets for p, r in DWG.findall(t)}
        parts = {(m.group(1), m.group(2) or revs.get(m.group(1), "")) for t in targets for m in PART.finditer(t)
                 if t[max(0, m.start() - 4):m.start()] != "DWG-"}
        parts = {(p, r) for p, r in parts if r or not any(q == p and s for q, s in parts)}
        out[case] = {"parts": sorted(parts), "customer": request.split("-")[1], "intake": intake, "request": request}
    return out


def full_catalog(root: Path) -> dict:
    """전체 등록 — 24 과거 사례의 모든 문서를 한 시나리오(FULL)에 등록한 목록(운영처럼 접수 문서까지 있다)."""
    import hashlib
    paths = sorted(str(f.relative_to(root)) for f in (root / "histories").glob("H*/*.md"))
    return {"cases": {"FULL": {"history": paths, "current": []}},
            "files": {p: {"sha256": hashlib.sha256((root / p).read_bytes()).hexdigest()} for p in paths}}


def make(args):
    data = args.data_root / "dev"
    catalog = full_catalog(args.dataset_root) if args.full else json.loads((data / "corpus.json").read_text(encoding="utf-8"))
    facts = truth(args.dataset_root)
    seen, rows = {}, []
    for scenario, entry in catalog["cases"].items():
        visible = sorted({p.split("/")[1] for p in entry["history"] if p.startswith("histories/")})
        if tuple(visible) in seen:                    # 보이는 사례가 같은 시나리오는 한 번만
            continue
        seen[tuple(visible)] = scenario
        as_of = max(facts[c]["intake"] for c in visible) + "T23:59:00+09:00"
        cases = {c: facts[c] for c in visible}

        def add(kind, question, gold):
            rows.append({"id": f"CL-{scenario}-{len(rows) + 1:03d}", "case": scenario, "mode": "history", "kind": kind,
                         "as_of": as_of, "question": question, "gold": sorted(gold)})
        parts = sorted({p for f in cases.values() for p, _ in f["parts"]})
        for part in parts:
            add("품번", f"{part} 관련 과거 사례를 모두 나열해줘.", {c for c, f in cases.items() if any(p == part for p, _ in f["parts"])})
        for part, rev in sorted({pr for f in cases.values() for pr in f["parts"] if pr[1]}):
            add("품번·판", f"{part} {rev}판을 다룬 사례 이름 알려줘.", {c for c, f in cases.items() if (part, rev) in f["parts"]})
        for customer in sorted({f["customer"] for f in cases.values()}):
            add("고객", f"{customer} 부품을 다룬 사례 이름 나열해줘.", {c for c, f in cases.items() if f["customer"] == customer})
            add("고객", f"고객 {customer}의 과거 사례 목록을 보여줘.", {c for c, f in cases.items() if f["customer"] == customer})
        months = sorted({int(f["intake"][5:7]) for f in cases.values()})
        for month in months:
            add("접수 달", f"{month}월에 접수한 과거 사례는 어떤 것들이 있어?",
                {c for c, f in cases.items() if int(f["intake"][5:7]) == month})
        for customer in sorted({f["customer"] for f in cases.values()}):
            for month in months[:3]:
                add("고객·달", f"고객 {customer} 사례 중 {month}월에 접수한 건은?",
                    {c for c, f in cases.items() if f["customer"] == customer and int(f["intake"][5:7]) == month})
        for part in parts[:3]:
            month = int(next(f["intake"][5:7] for f in cases.values() if any(p == part for p, _ in f["parts"])))
            add("품번·달", f"{month}월에 접수한 {part} 사례를 모두 알려줘.",
                {c for c, f in cases.items() if int(f["intake"][5:7]) == month and any(p == part for p, _ in f["parts"])})
        add("없음", "12월에 접수한 과거 사례는 어떤 것들이 있어?", set())
        absent = sorted({(p, "Z") for p in parts})[:1]
        for part, rev in absent:
            add("없음", f"{part} {rev}판을 다룬 사례 이름 알려줘.", set())
    args.out.mkdir(parents=True, exist_ok=True)
    if args.full:
        (args.out / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    (args.out / "questions.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                                              encoding="utf-8")
    (args.out / "case-truth.json").write_text(json.dumps(facts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"questions": len(rows), "scenarios": list(seen.values())}, ensure_ascii=False))


def grade(answer: str, gold: list[str]) -> dict:
    listed, _, unsure = answer.partition("접수일 미확인 후보")
    said, maybe = set(CASE_ID.findall(listed)), set(CASE_ID.findall(unsure))
    want = set(gold)
    hit = len(said & want)
    return {"said": sorted(said), "unconfirmed": sorted(maybe), "exact": said == want,
            "precision": hit / len(said) if said else float(not want),
            "recall": hit / len(want) if want else float(not said), "gold_unconfirmed": len(want & maybe)}


def run(args):
    import product_dev as PD
    import product_hits as ph
    from optidocu.b_pipeline import service
    from optidocu.b_pipeline.settings import load_settings

    questions = [json.loads(line) for line in (args.out / "questions.jsonl").read_text(encoding="utf-8").splitlines() if line]
    own = args.out / "catalog.json"
    catalog = json.loads((own if own.exists() else args.data_root / "dev" / "corpus.json").read_text(encoding="utf-8"))
    cases = {q["case"] for q in questions}
    work = args.shared_cache or args.out / "cache"
    index, vectors, rfqs, _ = PD.build_inputs(catalog, args.dataset_root, work, cases)
    options = service.Options(expand_query=service.Options().expand_query, relevance_gate=True, case_lists=args.case_lists,
                              history_views=args.history_views)
    rows = []
    for q in questions:
        client = PD.CachedClient(work / "api")
        moment = datetime.fromisoformat(q["as_of"])
        result = service.ask(question=q["question"], company=ph.COMPANY, division=q["case"], index=index, client=client,
                             now=moment, as_of=moment, scope="history", options=options, settings=load_settings(),
                             cache=vectors)
        rows.append({**q, "status": result["status"], "answer": result["answer"],
                     "path": "case_list" if result["retrieval"].get("case_list") else
                     "history_view" if result["retrieval"].get("history_view") else "qa",
                     **grade(result["answer"], q["gold"])})
    (args.out / f"answers-{args.name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                                                         encoding="utf-8")
    by = {}
    for r in rows:
        by.setdefault(r["kind"], []).append(r)
    lines = ["| 묶음 | 문항 | 완전 일치 | 정밀도 | 재현율 | 후보 칸이 있는 문항 · 거기 든 정답 |", "|---|---|---|---|---|---|"]
    for kind, rs in [("전체", rows), *by.items()]:
        lines.append(f"| {kind} | {len(rs)} | {sum(r['exact'] for r in rs)} ({sum(r['exact'] for r in rs) / len(rs):.0%}) | "
                     f"{sum(r['precision'] for r in rs) / len(rs):.0%} | {sum(r['recall'] for r in rs) / len(rs):.0%} | "
                     f"{sum(bool(r['unconfirmed']) for r in rs)} · {sum(r['gold_unconfirmed'] for r in rs)} |")
    text = "\n".join(lines)
    (args.out / f"summary-{args.name}.md").write_text(text + "\n", encoding="utf-8")
    print(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("make", "run"):
        p = sub.add_parser(name)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
        p.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
        if name == "make":
            p.add_argument("--full", action="store_true", help="24 사례의 모든 문서를 등록한 한 시나리오(FULL)로")
        if name == "run":
            p.add_argument("--history-views", action=argparse.BooleanOptionalAction, default=True,
                           help="접수 문서 집계(history_views)를 먼저 쓰나 — 끄면 사례 목록 경로만 잰다")
            p.add_argument("--name", required=True)
            p.add_argument("--shared-cache", type=Path)
            p.add_argument("--case-lists", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args(argv)
    return make(args) if args.command == "make" else run(args)


if __name__ == "__main__":
    sys.exit(main())

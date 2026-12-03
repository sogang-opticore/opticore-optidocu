"""제품 질의응답 평가 · 되묻기 시뮬레이션 (NUM5 기록 #41).

    python experiments/b-retrieval/tools/clarify_eval.py --split dev --out artifacts/b-retrieval/exp8/dev-clarify \\
        --shared-cache artifacts/b-retrieval/exp6/6-9/cache
    # 다른 질문 세트(번호를 지운 세트 등): --data-root <그 세트의 상위 폴더>, 되묻기 끔: --no-clarify

product_dev 와 같은 제품 입력(시나리오 목록의 문서만 등록, 응답 캐시 공유)과 같은 채점(필수 사실 판정, 모두 맞음 = 정답)이다.
되묻기(status needs_clarification)를 받으면 사용자를 흉내 낸다 — 정답 근거가 든 과거 사례가 후보에 있으면 그 후보의 다시 묻기
문장으로 한 번 더 묻고, 없으면 「해당 없음」으로 보고 되묻기를 끄고 다시 묻는다. 마지막 답을 채점한다.
정답(gold)은 답을 다 받은 뒤 채점에만 쓴다. 후보 고르기에 쓰는 정답 사례는 사용자가 아는 「내가 물은 건」을 흉내 낸 것이다.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path[:0] = [str(REPO / "src"), str(TOOLS)]

import product_dev as PD  # noqa: E402
import product_hits as ph  # noqa: E402
from optidocu.b_pipeline import service  # noqa: E402
from optidocu.b_pipeline.settings import load_settings  # noqa: E402


class Client(PD.CachedClient):
    """product_dev 의 캐시 클라이언트에 질문 해석(B.interpret — 다른 언어 질문의 번역 · 검색 낱말) 호출을 더한다.
    제품도 그렇게 부른다. 같은 입력이면 같은 응답을 다시 쓴다(product_dev 와 같은 열쇠)."""

    def complete(self, stage, instruction, payload, schema, *, preamble=PD.DEFAULT_PREAMBLE):
        if not stage.startswith("B.interpret"):
            return super().complete(stage, instruction, payload, schema, preamble=preamble)
        key = PD.digest([self.config.base_url, self.chat_model, self.config.provider, self.config.json_mode,
                         self.config.max_tokens, stage, instruction, payload, schema.model_json_schema(), preamble])
        path = self.cache / f"{key}.json"
        if path.is_file():
            self.reused += 1
            return schema.model_validate_json(path.read_bytes())
        result = PD.ModelClient.complete(self, stage, instruction, payload, schema, preamble=preamble)
        path.write_text(result.model_dump_json(), encoding="utf-8")
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    parser.add_argument("--shared-cache", type=Path)
    parser.add_argument("--clarify", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args(argv)
    directory = args.data_root / args.split
    manifest = json.loads((directory / "MANIFEST.json").read_bytes())
    read = lambda name: PD.validated_bytes(directory / name, manifest["files"][name]["sha256"])  # noqa: E731
    questions = PD.read_jsonl(read("questions.jsonl"))
    catalog = json.loads(read("corpus.json"))
    work = args.shared_cache or args.out / "cache"
    responses = work / "api"
    responses.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    index, vectors, rfqs, _ = PD.build_inputs(catalog, args.dataset_root, work, {q["case"] for q in questions})
    settings = load_settings()
    base = {"expand_query": service.Options().expand_query, "relevance_gate": True}
    has_clarify = "clarify" in service.Options.__dataclass_fields__
    options = service.Options(**base, **({"clarify": args.clarify} if has_clarify else {}))
    plain = service.Options(**base, **({"clarify": False} if has_clarify else {}))
    gold = {g["id"]: g for g in PD.read_jsonl(read("gold.jsonl"))}

    def ask(q, text, opts):
        client = Client(responses)
        moment = datetime.fromisoformat(q["as_of"])
        scope = ph.SCOPE[q["mode"]]
        rfq = {"intake_id": q["case"], "as_of": q["as_of"], "sources": rfqs[q["case"]]}
        result = service.ask(question=text, company=ph.COMPANY, division=q["case"], index=index, client=client, now=moment,
                             as_of=moment, scope=scope, options=opts, rfq=rfq if scope != "history" else None,
                             settings=settings, cache=vectors)
        return result, client.reused

    rows = []
    for q in questions:
        result, reused = ask(q, q["question"], options)
        row = {"id": q["id"], "mode": q["mode"], "clarified": result["status"] == "needs_clarification", "turns": 1}
        if row["clarified"]:
            # 사용자 흉내 — 내가 물은 과거 건(정답 근거의 사례)이 후보에 있으면 그것을 고른다
            mine = {e["path"].split("/")[1] for e in gold[q["id"]]["evidence"].values() if e["path"].startswith("histories/")}
            picked = next((c for c in result["candidates"] if c["case_id"] in mine), None)
            row.update({"candidates": [c["case_id"] for c in result["candidates"]], "gold_in_candidates": bool(picked)})
            result, reused = ask(q, picked["question"], options) if picked else ask(q, q["question"], plain)
            row["turns"] = 2
        row.update({"status": result["status"], "answer": "\n".join(f["text"] for f in result["findings"]),
                    "reused": reused, "total_ms": result["timing_ms"]["total_ms"]})
        rows.append(row)
        if len(rows) % 25 == 0:
            print(f"answers {len(rows)}/{len(questions)}", flush=True)
    graded = []
    for row in rows:
        item = gold[row["id"]]
        facts = [{"id": f["id"], "claim": f["claim"]} for f in item["required_evidence"]["all_of"]]
        labels = {f["id"]: "빠짐" for f in facts}
        if row["answer"].strip():
            labels = PD.grade_facts(PD.CachedClient(responses), {
                "question": next(q["question"] for q in questions if q["id"] == row["id"]),
                "expected_answer": item["expected_answer"], "facts": facts, "answer": row["answer"]})
        graded.append({**row, "perfect": all(v == "맞음" for v in labels.values()), "counts": dict(Counter(labels.values()))})
    (args.out / "answers.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in graded),
                                            encoding="utf-8")
    clarified = [r for r in graded if r["clarified"]]
    times = sorted(r["total_ms"] for r in graded)
    summary = {"split": args.split, "questions": len(graded), "clarify": args.clarify and has_clarify,
               "perfect": sum(r["perfect"] for r in graded),
               "perfect_by_mode": {m: sum(r["perfect"] for r in graded if r["mode"] == m) for m in ("history", "current", "mixed")},
               "facts": dict(sum((Counter(r["counts"]) for r in graded), Counter())),
               "clarified": len(clarified), "gold_in_candidates": sum(r.get("gold_in_candidates", False) for r in clarified),
               "perfect_after_clarify": sum(r["perfect"] for r in clarified),
               "status": dict(Counter(r["status"] for r in graded)), "answer_reuses": sum(r["reused"] for r in graded),
               "ms_p50_p95": [statistics.median(times), times[max(0, int(len(times) * 0.95) - 1)]],
               "duration_s": round(time.monotonic() - started, 1)}
    (args.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

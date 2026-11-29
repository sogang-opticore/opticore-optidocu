"""공유용 가상 RFQ로 문항·사실·근거·원문좌표에 대한 회귀를 검사한다."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCORER = Path(__file__).resolve().parents[1] / "tools" / "score.py"
sys.path.insert(0, str(SCORER.parent))
from score import evaluate, summary


def evidence(quote, path="rfq.md", offset=40, required=(), source="current"):
    span = {"quote": quote, "path": path, "source": source, "sha256": "sample-v1",
            "start": offset, "end": offset + len(quote)}
    if required:
        span["required_spans"] = [
            {"quote": p, "start": offset + quote.index(p), "end": offset + quote.index(p) + len(p)}
            for p in required]
    return span


def gold(spans, options=None):
    if options is None:
        options = [[["s1"]]]
    facts = [{"id": f"f{i}", "any_of": [{"all_of": refs} for refs in choices]}
             for i, choices in enumerate(options, 1)]
    return {"id": "example", "mode": "mixed", "case": "demo", "difficulty": {"level": "기초"},
            "evidence": spans, "required_evidence": {"all_of": facts}}


def hit(span, part=None, **changes):
    if part is None:
        part = span
    return {"path": span["path"], "sha256": span["sha256"],
            "start": part["start"], "end": part["end"], **changes}


class ScoreTest(unittest.TestCase):
    def test_reviewed_copula_preserves_sign_digits_unit_and_qualifier(self):
        for predicate in ("도금 요구량은 ≤0.05 mm", "수량은 120개", "회신은 미승인", "예약은 0"):
            with self.subTest(predicate=predicate):
                span = evidence(predicate + "이다", required=[predicate])
                part = span["required_spans"][0]
                g = gold({"s1": span})
                hits = [hit(span, part)]
                r = evaluate(g, hits)
                self.assertTrue(r["complete"])
                self.assertFalse(r["strict_complete"])
                self.assertFalse(evaluate(g, hits, match="strict")["complete"])
                for position in range(part["start"], part["end"]):
                    pieces = []
                    if part["start"] < position:
                        pieces.append(hit(span, part, end=position))
                    if position + 1 < part["end"]:
                        pieces.append(hit(span, part, start=position + 1))
                    self.assertFalse(evaluate(g, pieces)["complete"])

    def test_no_general_stemming_or_completion_of_negative_predicate(self):
        for q in ("현 승인이다", "납기 확약이 아니다", "대체하지 않는다", "수치 조건 미확인"):
            with self.subTest(q=q):
                span = evidence(q)
                g = gold({"s1": span})
                self.assertFalse(evaluate(g, [hit(span, end=span["end"] - 1)])["complete"])
                self.assertTrue(evaluate(g, [hit(span)])["strict_complete"])

    def test_all_parts_same_version_and_adjacent_chunks(self):
        span = evidence("제품 [도면-A](a.md) 개정 B 적용", required=["도면-A", "개정 B 적용"])
        g = gold({"s1": span})
        a, b = span["required_spans"]
        left = hit(span, a)
        mid = b["start"] + 2
        right = [hit(span, b, end=mid), hit(span, b, start=mid)]
        self.assertTrue(evaluate(g, right + [left, left])["complete"])
        self.assertFalse(evaluate(g, [left, right[0]])["complete"])
        self.assertFalse(evaluate(g, [left, hit(span, b, path="other.md")])["complete"])
        self.assertFalse(evaluate(g, [left, hit(span, b, sha256="sample-v2")])["complete"])
        split = (span["start"] + span["end"]) // 2
        self.assertTrue(evaluate(g, [hit(span, start=split), hit(span, end=split)])["strict_complete"])

    def test_and_or_never_mixes_incomplete_alternatives(self):
        a = evidence("납품 A", offset=100)
        b = evidence("수량 20개", offset=200)
        c = evidence("납품 B 20개", offset=300)
        d = evidence("과거 납품 15개", "history.md", source="history")
        g = gold(dict(s1=a, s2=b, s3=c, s4=d), [[["s1", "s2"], ["s3"]], [["s4"]]])
        self.assertTrue(evaluate(g, [hit(a), hit(b), hit(d)])["complete"])
        self.assertTrue(evaluate(g, [hit(c), hit(d)])["complete"])
        r = evaluate(g, [hit(a), hit(c, end=c["end"] - 1), hit(d)])
        self.assertEqual([False, True], [f["found"] for f in r["facts"]])
        self.assertEqual(0.5, r["fact_recall"])
        self.assertEqual(0, summary([r])["all"]["complete_rate"])
        self.assertEqual(0.5, summary([r], strict=True)["all"]["mean_fact_recall"])

    def test_invalid_coordinates(self):
        span = evidence("제품 승인")
        for start, end in ((True, 12), (1, 1), (2, 1), (-1, 1), (1, 12.5)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                evaluate(gold({"s1": span}), [hit(span, start=start, end=end)])

    def test_cli_uses_data_root_cutoff_and_old_gold(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            split = root / "dev"
            split.mkdir()
            span = evidence("수량은 120개이다", required=["수량은 120개"])
            g = gold({"s1": span})
            old = gold({"s1": evidence("기존 규격이다")})
            old["id"] = "old"
            (split / "gold.jsonl").write_text("\n".join(map(json.dumps, (g, old))), encoding="utf-8")
            catalog = {"cases": {"demo": {"current": ["rfq.md"], "history": []}},
                       "files": {"rfq.md": {"sha256": "sample-v1", "characters": 1000}}}
            (split / "corpus.json").write_text(json.dumps(catalog), encoding="utf-8")
            pred = root / "predictions.jsonl"
            hits = [hit(span, span["required_spans"][0]), hit(span)]
            pred.write_text(json.dumps({"id": "example", "hits": hits}), encoding="utf-8")
            report = root / "out.json"
            cmd = [sys.executable, str(SCORER), "dev", str(pred), "--data-root", str(root),
                   "--top-k", "1", "--output", str(report)]
            subprocess.run(cmd, check=True, capture_output=True)
            scored = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(scored["summary"]["all"]["complete_rate"], 0.5)
            self.assertEqual(scored["strict_summary"]["all"]["complete_rate"], 0.0)
            self.assertEqual(scored["match"], "reviewed")
            subprocess.run(cmd + ["--match", "strict"], check=True, capture_output=True)
            scored = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(scored["summary"], scored["strict_summary"])
            pred.write_text(json.dumps({"id": "example", "hits": [hit(span, sha256="other")]}))
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()

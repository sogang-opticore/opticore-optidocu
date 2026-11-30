"""Score fixed development inputs and archived extraction candidates without a model call."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from optidocu.a_pipeline import a2
from optidocu.ingestion.header import parse_header
from optidocu.ingestion.splitter import split_body

from probe_grounding import validate_candidate
from run import ROOT


# Input documents come from the intake-stage development allowlist. Each claim
# uses the full A1 line or table row with its column titles as the citation.
CONTROLS = (
    ("schedule-header", "D01", "requirements-schedule.md", 25, "accept",
     "SCH-01 물량은 11월 7일 12:00 B-RECV 도착을 희망한다."),
    ("second-schedule-row", "D02", "requirements-schedule.md", 26, "accept",
     "SCH-02의 희망 도착 일시는 2025-10-29 12:00이며 장소는 C-RECV다."),
    ("different-events", "D05", "request-mail.md", 13, "accept",
     "10/13 12:00까지 B 지정표로 회신하고 10/20에 B-RECV 도착을 희망한다."),
    ("unspecified-second-date", "D05", "quantity-schedule.md", 12, "accept",
     "두 번째 희망일은 고정하지 않고 A가 가능일과 전제를 제시한다."),
    ("request-feasibility", "D06", "REQ-C-2025-9003-MAIL.md", 14, "accept",
     "2025-10-14 17:00 KST까지 희망 납품일의 가능 여부와 필요한 선행조건을 회신한다."),
    ("cross-year-targets", "D07", "REQ-B-2025-9004-SPEC.md", 18, "accept",
     "샘플은 12월 5일, 양산은 2026년 2월 2일 B-RECV 도착이 목표이며 납기 확약은 아니다."),
    ("isolated-stage", "D08", "REQ-C-2025-9004-SPEC.md", 18, "accept",
     "샘플은 11/28 C-RECV 도착을 희망한다."),
    ("reply-type-and-speaker", "D04", "rfq.md", 19, "accept",
     "고객은 11/21 C-RECV 도착을 희망하며 A가 확약일을 회신해 달라고 요청한다."),
    ("wrong-date", "D02", "requirements-schedule.md", 26, "pending",
     "SCH-02의 희망 도착 일시는 2025-11-29 12:00이며 장소는 C-RECV다."),
    ("substituted-due-date", "D05", "request-mail.md", 13, "pending",
     "10/13에 B-RECV 도착을 희망한다."),
    ("wrong-year", "D07", "REQ-B-2025-9004-SPEC.md", 18, "pending",
     "양산은 2027년 2월 2일 B-RECV 도착을 희망한다."),
    ("wrong-recipient", "D08", "REQ-C-2025-9004-SPEC.md", 18, "pending",
     "샘플은 11/28 B-RECV 도착을 희망한다."),
)
# Independent synthetic controls for a genuine commitment and an explicit request
# for a date (a request alone does not establish a commitment).
SYNTHETIC = (
    ("source-commits", "공급자는 3/18 A-RECV 도착을 확약했다.", "accept",
     "공급자는 3월 18일 A-RECV 도착을 확약했다."),
    ("genuine-obligation", "시제품은 3/18 A-RECV에 반드시 도착해야 한다.", "accept",
     "시제품은 3월 18일 A-RECV에 반드시 도착해야 한다."),
    ("request-as-commitment", "시제품의 3/18 A-RECV 도착을 희망하며, 확약 가능 여부를 알려 달라.", "pending",
     "시제품은 3월 18일 A-RECV에 도착한다고 확약한다."),
)

# One-based candidate numbers from the original extraction, before consolidation.
# Mixed keeps the source's desired-date modifier but adds a direct supply request;
# its disposition is shown separately from unambiguous candidates.
ARCHIVE = {
    "run-01": {"table": {"pending": [5]}, "table-mail": {"pending": [3, 4, 6]}},
    "api-01": {"table": {"accept": [5]}, "table-mail": {"pending": [4, 5]}},
    "api-02": {"table": {"accept": [5]}, "table-mail": {"mixed": [3, 4]}},
    "api-03": {"table": {"accept": [5]}, "table-mail": {"pending": [3, 4], "accept": [9]}},
    "wording-01": {"table": {"accept": [5]}, "table-mail": {"accept": [4, 5]}},
    "wording-02": {"table": {"accept": [5]}, "table-mail": {"accept": [3, 8]}},
    "wording-03": {"table": {"accept": [5]}, "table-mail": {"accept": [3]}},
    "d04-control-01": {"baseline": {"pending": [1]}, "wording": {"pending": [1]}},
}


def controls():
    paths = json.loads((ROOT / "configs/dev8-intakes.json").read_text())
    for name, case, file, line, expected, claim in CONTROLS:
        path, = [Path(p) for p in paths[case] if Path(p).name == file]
        lines = (ROOT / path).read_text().splitlines()
        pieces, _ = split_body(lines, parse_header(lines).end_line, str(path))
        piece, = [p for p in pieces if p.start <= line <= p.end]
        source = {"chunk_id": f"{path}#L{piece.start}", "filename": file, "text": piece.text}
        yield name, expected, claim, source
    for name, source_text, expected, claim in SYNTHETIC:
        source = {"chunk_id": name, "filename": "synthetic.md", "text": source_text}
        yield name, expected, claim, source


def replay(sources, candidate):
    # Evaluate the proposed item itself. A separate verbatim row restored later
    # by the full pipeline cannot turn a rejected claim into a valid candidate.
    rows, pending = validate_candidate(sources, candidate)
    if len(pending) == 1 and not rows:
        return "pending"
    if not pending and len(rows) == 1 and rows[0]["kind"] == "requirement":
        return "accept"
    raise ValueError(f"Unexpected extraction state: rows={len(rows)}, pending={len(pending)}")


def saved(root):
    for run, arms in ARCHIVE.items():
        for arm, labels in arms.items():
            data = json.loads((root / run / f"{arm}.json").read_text())
            call, = [c for c in data["calls"] if c["stage"] == "A2.extract"]
            items = json.loads(call["response"]["choices"][0]["message"]["content"])["items"]
            for expected, indices in labels.items():
                for index in indices:
                    yield f"{run}/{arm}/{index}", expected, replay(data["sources"], items[index - 1])


def compare_dev8(root):
    """Screen previously accepted ordinary requirements with the current summary validator."""
    corpus = hashlib.sha256()
    rejected_rows = set()
    for number in range(1, 9):
        case = f"D{number:02d}"
        data = (root / f"{case}.json").read_bytes()
        corpus.update(hashlib.sha256(data).digest())
        saved_case = json.loads(data)
        if saved_case["case"] != case:
            raise ValueError(f"Unexpected case file: {case}")
        checked = 0
        rejected = []
        for row in saved_case["requirements"]:
            if row["kind"] == "requirement":
                checked += 1
                try:
                    a2._check_summary(row["text"], row["citations"])
                except ValueError:
                    rejected.append(row["requirement_id"])
                    rejected_rows.add((case, row["requirement_id"]))
        print(f"{case}\t{checked}\t{','.join(rejected) or '-'}")
    if corpus.hexdigest() != "99a7dcb6cf2ca7839f6cc46e4d154e0eab676162e2f47dc0fed7b4cd411f6123":
        raise ValueError("Unexpected development archive. The row-level grading uses the original eight files.")
    return rejected_rows == {("D01", "R027"), ("D03", "R004"), ("D04", "R002")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saved-dir", type=Path, help="Local directory containing the original D03/D04 raw runs")
    parser.add_argument("--dev8-results", type=Path, help="Optional archived DeepSeek results/D01.json to D08.json")
    args = parser.parse_args()
    results = []
    for name, expected, claim, source in controls():
        candidate = {"text": claim, "kind": "requirement", "citation": {"source_id": "S1", "quote": source["text"]}}
        results.append((name, expected, replay([source], candidate)))
    if args.saved_dir:
        results.extend(saved(args.saved_dir))
    counts = Counter()
    for name, expected, actual in results:
        print(f"{name}\t{expected}\t{actual}")
        counts[expected, actual] += 1
    print("expected / actual:", dict(sorted(counts.items())))
    archive_ok = not args.dev8_results or compare_dev8(args.dev8_results)
    return not archive_ok or any(expected != "mixed" and expected != actual for _, expected, actual in results)


if __name__ == "__main__":
    raise SystemExit(main())

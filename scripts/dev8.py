"""Materialize a frozen development packet or run A2 on a private intake copy."""
import argparse
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from optidocu.a_pipeline import a2, sources
from optidocu.backend.config import Settings
from optidocu.backend.db import make_engine, migrate, session_factory
from optidocu.backend.inputs import BASE, STAGES, DatasetInputs
from optidocu.backend.service import Backend
from optidocu.llm import ModelClient

PROJECT = Path(__file__).resolve().parents[1]
INTAKES = json.loads((PROJECT / "configs/dev8-intakes.json").read_text())


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare(reader, case, stage, dest):
    packet = reader.load(case, stage)
    by_path = {doc["path"]: doc for doc in packet.documents}
    inbox = dest / "inbox"
    inbox.mkdir()
    for doc in packet.documents:
        path = doc["path"]
        local = dest / "documents" / Path(path).relative_to(BASE)
        local.parent.mkdir(parents=True, exist_ok=True)
        content = reader._read(path, business_document=True)
        reader._verify(content, doc)
        local.write_bytes(content)

    files = []
    for path in INTAKES[case] if stage == "intake" else []:
        doc = by_path[path]
        doc_id = doc["doc_id"]
        source = dest / "documents" / Path(doc["path"]).relative_to(BASE)
        with (inbox / source.name).open("xb") as copy:
            copy.write(source.read_bytes())
        files.append({"name": source.name, "doc_id": doc_id, "sha256": doc["sha256"],
                      "source": doc["path"], "drawing": doc_id.startswith("DWG-")})
    manifest = packet.to_dict()
    manifest["inbox"] = files
    write_json(dest / "manifest.json", manifest)
    links = [f"# {case} · {stage}", "", f"판단 시점 {packet.as_of}", ""]
    if files:
        links.extend(["## A2 입력", "", "첫 파일이 고객 메일이며, 이후 파일이 첨부입니다.", ""])
        links.extend(f"- [{f['name']}](inbox/{f['name']})" for f in files)
    links.extend(["", "## 이 사례의 업무 문서", ""])
    for doc in packet.documents:
        if doc["world_id"] == packet.world_id:
            rel = Path(doc["path"]).relative_to(BASE)
            links.append(f"- [{doc['doc_id']}](documents/{rel})")
    links.extend(["", f"허용 문서 {len(packet.documents)}개의 원본 경로·해시는 [manifest.json](manifest.json)에 있습니다."])
    (dest / "README.md").write_text("\n".join(links) + "\n")


def run_intake(case_dir, dest, *, model=True):
    meta = json.loads((case_dir / "manifest.json").read_text())
    case = meta["case_key"]
    if case not in INTAKES or meta["stage"] != "intake" or meta["split"] != "development":
        raise ValueError("개발용 접수 패킷을 선택하세요.")
    if [f["source"] for f in meta["inbox"]] != INTAKES[case]:
        raise ValueError("이 사례의 접수 메일·첨부 구성이 달라졌습니다.")
    files, hashes, drawings = [], [], set()
    for entry in meta["inbox"]:
        name = entry["name"]
        if Path(name).name != name or name in {"", ".", ".."}:
            raise ValueError("잘못된 입력 파일명입니다.")
        path = case_dir / "inbox" / name
        DatasetInputs._check_components(path)
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        hashes.append({"name": name, "sha256": digest, "modified": digest != entry["sha256"]})
        files.append((name, data))
        if entry["drawing"]:
            drawings.add(name)

    storage = dest / "storage"
    storage.mkdir()
    url = f"sqlite:///{storage}/state.sqlite3"
    migrate(url)
    engine = make_engine(url)
    try:
        backend = Backend(Settings(case_dir, storage, url), session_factory(engine))
        intake = backend.create_intake(files, customer_request_id=meta["request_id"],
                                       customer_request_rev=meta["request_rev"],
                                       received_at=datetime.fromisoformat(meta["as_of"]))
        ids = [d["id"] for d in intake["documents"] if d["filename"] in drawings]
        chunks, warnings = sources.collect(backend, intake["id"], ids)
    finally:
        engine.dispose()
    write_json(dest / "sources.json", chunks)
    result = {"case": case, "packet": meta["packet_sha256"], "files": hashes,
              "source_count": len(chunks), "source_warnings": warnings, "status": "intake"}
    if model:
        client = ModelClient()
        pending = []
        result["model"] = client.config.describe()
        requirements = a2.extract(client, chunks, pending=pending)
        if not requirements and not pending:
            raise ValueError("추출된 요구와 대기 항목이 모두 비었습니다.")
        result.update(requirements=requirements, pending_review=pending, trace=client.trace,
                      status="pending_review" if pending else "completed")
    write_json(dest / "result.json", result)
    print(case, result["status"], "입력", len(files), "원문 구간", len(chunks),
          "검증", len(result.get("requirements", [])), "대기", len(result.get("pending_review", [])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("prepare", help="시점별 허용 문서를 독립 폴더에 복사")
    pack.add_argument("--dataset-root", type=Path, default=os.getenv("OPTIDOCU_DATASET_ROOT", PROJECT))
    pack.add_argument("--case", choices=list(INTAKES))
    pack.add_argument("--stage", choices=STAGES, default="intake")
    for name in ("intake", "a2"):
        sub = commands.add_parser(name, help="원문 접수 확인" if name == "intake" else "모델로 A2 실행")
        sub.add_argument("case_dir", type=Path)
        sub.add_argument("--output", required=True, type=Path)
    pack.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    dest = args.output.resolve()
    if dest.exists():
        parser.error(f"이미 사용 중인 출력 폴더입니다. 새 경로를 지정하세요: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as temp:
        staged = Path(temp) / "output"
        staged.mkdir()
        if args.command == "prepare":
            root = Path(args.dataset_root).resolve()
            if root.parts[-2:] == tuple(BASE.split("/")):
                root = root.parents[1]
            reader = DatasetInputs(root)
            for case in ([args.case] if args.case else INTAKES):
                case_dir = staged / case
                case_dir.mkdir()
                prepare(reader, case, args.stage, case_dir)
        else:
            run_intake(args.case_dir.resolve(), staged, model=args.command == "a2")
        staged.rename(dest)
    print(dest)


if __name__ == "__main__":
    main()

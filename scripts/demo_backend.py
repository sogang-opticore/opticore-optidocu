"""Run a real development packet through storage/DB/stub pipeline without a cloud account."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from optidocu.backend.config import Settings
from optidocu.backend.db import make_engine, migrate, session_factory
from optidocu.backend.schemas import CreateRun, SaveReview
from optidocu.backend.service import Backend


def main():
    repository = Path(__file__).resolve().parents[1]
    output = repository / "artifacts/backend-demo"
    output.mkdir(parents=True, exist_ok=True)
    storage = Path(tempfile.mkdtemp(prefix="run-", dir=output)).resolve()
    settings = Settings(repository, storage, f"sqlite:///{storage / 'state.sqlite3'}")
    migrate(settings.database_url)
    engine = make_engine(settings.database_url)
    try:
        backend = Backend(settings, session_factory(engine))
        frozen = backend.inputs.load("D01", "intake")
        source = next(d for d in frozen.documents if d["world_id"] == "SCN-D01" and d["path"].endswith(".md"))
        uploaded = backend.upload(Path(source["path"]).name, (repository / source["path"]).read_bytes(), "text/markdown")
        previous = None
        runs = []
        for stage in ("intake", "collection", "pre_submission"):
            request = CreateRun(case_key="D01", stage=stage, previous_run_id=previous,
                                upload_ids=[uploaded["id"]] if stage == "intake" else [])
            run = backend.create_run(request)
            assert backend.work_once() == run["id"]
            status = backend.get_run(run["id"])
            if status["status"] != "succeeded":
                raise RuntimeError(json.dumps(status["error"], ensure_ascii=False))
            previous = run["id"]
            runs.append(status)
        backend.save_review(previous, SaveReview(expected_revision=0, draft_text="[시연] 사람이 검토한 수정 내용입니다."))
        report = {"mode": "stub", "notice": "실제 AI 분석·성능평가가 아닌 실행 기반 검증입니다.",
                  "uploaded_document": uploaded, "runs": runs, "review": backend.review(previous),
                  "artifacts": str(storage)}
        (storage / "demo-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"status": "succeeded", "stages": len(runs), "report": str(storage / "demo-report.json")}, ensure_ascii=False))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

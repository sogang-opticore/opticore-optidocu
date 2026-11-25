import json

from optidocu.a_pipeline import __main__ as cli


def test_company_import_uses_manifest_relative_documents_and_default_index(tmp_path, monkeypatch, capsys):
    source = tmp_path / "notes" / "reply.md"
    source.parent.mkdir()
    source.write_text("# 납기 회신\n\n예상 납기는 자재 입고 후 5주입니다.\n")
    doc = {"source": "notes/reply.md", "kind": "historical_reply", "case_id": "owned-237", "doc_id": "reply",
           "revision": "B", "available_at": "2026-01-02T15:00:00+09:00", "department": "구매"}
    path = tmp_path / "input.json"
    path.write_text(json.dumps({"documents": [doc]}))
    out = tmp_path / "storage"
    monkeypatch.setenv("OPTIDOCU_STORAGE_ROOT", str(out))
    captured = {}

    class Index:
        def __init__(self, index):
            captured["index"] = index

        def register(self, company, division, records):
            selected, = records
            assert "5주" in selected.text and selected.locator and selected.source == doc["source"]
            return {"records": 1}

    monkeypatch.setattr(cli, "HistoryIndex", Index)
    cli.main(["register-history", "--company", "한빛", "--division", "북부", "--manifest", str(path)])
    assert captured["index"] == out / "a-history.sqlite3"
    assert json.loads(capsys.readouterr().out) == {"company": "한빛", "division": "북부", "records": 1}

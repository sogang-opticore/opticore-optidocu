"""Operator commands for a company's local RFQ evidence index."""
import argparse
import json
from pathlib import Path

from optidocu.a_pipeline.history import HistoryIndex, load_dataset_history
from optidocu.a_pipeline.history_sources import load_company_files
from optidocu.backend.config import Settings


def _documents(path: Path, field: str) -> list[dict]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(value, dict):
        value = value.get(field)
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError(f"{path.name} must contain a JSON array or an object with a {field} array.")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m optidocu.a_pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    register = commands.add_parser("register-history", help="Index company history using the local embedding model")
    register.add_argument("--company", required=True)
    register.add_argument("--division", required=True)
    register.add_argument("--index", type=Path, help="Default: OPTIDOCU_STORAGE_ROOT/a-history.sqlite3")
    source = register.add_mutually_exclusive_group(required=True)
    source.add_argument("--dataset-root", type=Path, help="Verified automotive-rfq reference snapshot")
    source.add_argument("--manifest", type=Path, help="Company document manifest; paths are relative to this file")
    source.add_argument("--records", type=Path, help="Records already chunked with source location and availability")
    args = parser.parse_args(argv)
    try:
        if args.dataset_root is not None:
            records = load_dataset_history(args.dataset_root)
        elif args.manifest is not None:
            records = load_company_files(args.manifest.parent, _documents(args.manifest, "documents"))
        else:
            records = _documents(args.records, "records")
        index = HistoryIndex(args.index or Settings.from_env().storage_root / "a-history.sqlite3")
        result = index.register(args.company, args.division, records)
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"History registration failed: {exc}\n")
    print(json.dumps({"company": args.company, "division": args.division, **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()

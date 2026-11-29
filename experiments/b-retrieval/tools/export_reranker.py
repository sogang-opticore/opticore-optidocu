"""교차 인코더 리랭커를 ONNX 로 바꿔 제품과 같은 onnxruntime 으로 돌릴 수 있게 한다(인용 실험 3 · 5 의 정밀 선택기).

torch · transformers 가 있는 별도 환경에서 한 번만 실행한다(제품 .venv 에는 넣지 않는다).

    python -m venv artifacts/venv-rerank
    artifacts/venv-rerank/bin/pip install torch transformers onnx onnxruntime onnxscript
    artifacts/venv-rerank/bin/python experiments/b-retrieval/tools/export_reranker.py \\
        --model Dongjin-kr/ko-reranker --out artifacts/models/ko-reranker-onnx

결과: <out>/model.onnx(+ 외부 가중치 파일) · <out>/model_quantized.onnx(동적 int8) · <out>/tokenizer.json · <out>/export.json
같은 질문-문장 쌍에서 torch 점수와 두 ONNX 점수를 견줘 export.json 에 남긴다.
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

PAIRS = [("첫 출하도 상자당 50개인가요?", "양산품은 상자당 50개로 포장한다. 단, 최초 납품분은 구매팀과 별도 협의한다."),
         ("첫 출하도 상자당 50개인가요?", "도금 두께는 8±2μm로 한다."),
         ("H06에서 잡은 운송 회차와 상자수", "물류 | 4월17일15시인계→18일12시B-RECV도착 /20상자1회"),
         ("H06에서 잡은 운송 회차와 상자수", "품번 B-MP120 · 고객 B · 프로그램 PRG-B-E1 · 개정 A")]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="Dongjin-kr/ko-reranker", help="허깅페이스 이름 또는 로컬 경로")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--opset", type=int, default=17)
    args = parser.parse_args()

    import numpy as np
    import onnxruntime as ort
    import torch
    from huggingface_hub import snapshot_download
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    source = Path(args.model) if Path(args.model).exists() else Path(snapshot_download(args.model, local_files_only=True))
    args.out.mkdir(parents=True, exist_ok=True)
    tokenizer = AutoTokenizer.from_pretrained(source)
    model = AutoModelForSequenceClassification.from_pretrained(source).eval()
    batch = tokenizer([q for q, _ in PAIRS], [s for _, s in PAIRS], padding=True, truncation=True, max_length=512,
                      return_tensors="pt")
    with torch.no_grad():
        reference = model(**batch).logits.squeeze(-1).tolist()

    started = time.monotonic()
    fp32 = args.out / "model.onnx"
    torch.onnx.export(model, (batch["input_ids"], batch["attention_mask"]), str(fp32), dynamo=False,
                      input_names=["input_ids", "attention_mask"], output_names=["logits"], opset_version=args.opset,
                      dynamic_axes={"input_ids": {0: "batch", 1: "sequence"}, "attention_mask": {0: "batch", 1: "sequence"},
                                    "logits": {0: "batch"}})
    exported = time.monotonic() - started
    quantized = args.out / "model_quantized.onnx"
    quantize_dynamic(str(fp32), str(quantized), weight_type=QuantType.QInt8)
    shutil.copy(source / "tokenizer.json", args.out / "tokenizer.json")

    def onnx_scores(path: Path) -> list[float]:
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        out = session.run(None, {"input_ids": batch["input_ids"].numpy().astype(np.int64),
                                 "attention_mask": batch["attention_mask"].numpy().astype(np.int64)})[0]
        return [float(x) for x in np.asarray(out).reshape(-1)]

    report = {"model": args.model, "source": str(source), "opset": args.opset, "export_seconds": round(exported, 1),
              "pairs": [{"query": q, "sentence": s} for q, s in PAIRS], "torch": reference,
              "onnx_fp32": onnx_scores(fp32), "onnx_int8": onnx_scores(quantized),
              "files": {p.name: p.stat().st_size for p in args.out.iterdir() if p.is_file()}}
    (args.out / "export.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("torch", "onnx_fp32", "onnx_int8", "export_seconds")}, ensure_ascii=False))


if __name__ == "__main__":
    main()

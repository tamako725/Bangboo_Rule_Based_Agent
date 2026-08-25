"""Compare SeACo Paraformer FP32 and BF16 inference on identical audio."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import torch
from funasr import AutoModel

from hotword_asr_engine import _align_floating_module_inputs


def clean_text(result) -> str:
    if not result:
        return ""
    return str(result[0].get("text", "")).replace(" ", "").strip()


def gpu_memory_mb() -> dict[str, float]:
    if not torch.cuda.is_available():
        return {}
    return {
        "allocated_mb": round(torch.cuda.memory_allocated() / 1024**2, 2),
        "reserved_mb": round(torch.cuda.memory_reserved() / 1024**2, 2),
        "peak_allocated_mb": round(torch.cuda.max_memory_allocated() / 1024**2, 2),
    }


def run(model_dir: Path, audio: Path, precision: str, hotwords: str, repeats: int):
    if precision == "bf16" and not torch.cuda.is_available():
        raise RuntimeError("BF16 benchmark currently requires CUDA")
    if precision == "bf16" and not torch.cuda.is_bf16_supported():
        raise RuntimeError("This CUDA device does not report native BF16 support")

    if torch.cuda.is_available():
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
    started = time.perf_counter()
    model = AutoModel(
        model=str(model_dir),
        device="cuda" if torch.cuda.is_available() else "cpu",
        disable_update=True,
        bf16=precision == "bf16",
    )
    if precision == "bf16":
        _align_floating_module_inputs(model.model, torch.bfloat16)
    load_seconds = time.perf_counter() - started

    outputs = []
    latencies = []
    for _ in range(repeats):
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        started = time.perf_counter()
        result = model.generate(
            input=str(audio), cache={}, language="zh", use_itn=True, hotword=hotwords
        )
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        latencies.append(time.perf_counter() - started)
        outputs.append(clean_text(result))

    parameter_dtypes = sorted({str(p.dtype) for p in model.model.parameters()})
    return {
        "precision": precision,
        "model_dir": str(model_dir),
        "audio": str(audio),
        "load_seconds": round(load_seconds, 4),
        "latency_seconds": [round(value, 4) for value in latencies],
        "text": outputs,
        "parameter_dtypes": parameter_dtypes,
        "gpu_memory": gpu_memory_mb(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--precision", choices=("fp32", "bf16"), required=True)
    parser.add_argument("--hotwords", default="邦布 伊埃斯")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    print(json.dumps(run(**vars(args)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

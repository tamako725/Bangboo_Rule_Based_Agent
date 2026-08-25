"""Reusable local streaming + hotword ASR engine for the Mac audio process."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import torch
from funasr import AutoModel

try:
    from diary.keyword_normalizer import normalize_keywords
except ModuleNotFoundError:
    from keyword_normalizer import normalize_keywords

ONLINE_MODEL_ID = "iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online"
HOTWORD_MODEL_ID = "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
DEFAULT_CACHE_ROOT = Path.home() / ".cache" / "modelscope" / "hub" / "models" / "iic"
DEFAULT_ONLINE_CACHE = DEFAULT_CACHE_ROOT / ONLINE_MODEL_ID.split("/", 1)[1]
DEFAULT_HOTWORD_CACHE = DEFAULT_CACHE_ROOT / HOTWORD_MODEL_ID.split("/", 1)[1]


def _model_source(env_name: str, cached: Path, model_id: str) -> str:
    configured = os.environ.get(env_name)
    if configured:
        return configured
    return str(cached) if (cached / "model.pt").is_file() else model_id


def _clean(text) -> str:
    return str(text or "").replace(" ", "").strip()


def _align_floating_module_inputs(model, dtype):
    """Work around FunASR SeACo reduced-precision input casting."""
    def cast(value):
        if torch.is_tensor(value) and value.is_floating_point():
            return value.to(dtype=dtype)
        if isinstance(value, tuple) and hasattr(value, "_fields"):
            return type(value)(*(cast(item) for item in value))
        if isinstance(value, tuple):
            return tuple(cast(item) for item in value)
        if isinstance(value, list):
            return [cast(item) for item in value]
        if isinstance(value, dict):
            return {key: cast(item) for key, item in value.items()}
        return value

    def hook(_module, args, kwargs):
        return cast(args), cast(kwargs)

    handles = []
    for module in model.modules():
        state = (*module.parameters(recurse=False), *module.buffers(recurse=False))
        if any(tensor.is_floating_point() for tensor in state):
            handles.append(module.register_forward_pre_hook(hook, with_kwargs=True))
    return handles


class HotwordStreamingASR:
    sample_rate = 16000
    stream_chunk_samples = 9600

    def __init__(self, hotwords: str | None = None, device: str = "cpu"):
        self.hotwords = hotwords or os.environ.get("BOMBU_ASR_HOTWORDS", "邦布 伊埃斯")
        online_device = os.environ.get("BOMBU_STREAM_ASR_DEVICE", device)
        hotword_device = os.environ.get("BOMBU_HOTWORD_ASR_DEVICE", device)
        hotword_precision = os.environ.get("BOMBU_HOTWORD_ASR_PRECISION", "fp32").lower()
        if hotword_precision not in {"fp32", "bf16"}:
            raise ValueError("BOMBU_HOTWORD_ASR_PRECISION must be fp32 or bf16")
        if hotword_precision == "bf16":
            if not hotword_device.startswith("cuda"):
                raise ValueError("SeACo BF16 currently requires BOMBU_HOTWORD_ASR_DEVICE=cuda")
            if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
                raise RuntimeError("The configured CUDA device does not support BF16")
        online_source = _model_source(
            "BOMBU_STREAM_ASR_MODEL_DIR", DEFAULT_ONLINE_CACHE, ONLINE_MODEL_ID
        )
        hotword_source = _model_source(
            "BOMBU_HOTWORD_ASR_MODEL_DIR", DEFAULT_HOTWORD_CACHE, HOTWORD_MODEL_ID
        )
        self.online = AutoModel(model=online_source, device=online_device, disable_update=True)
        self.hotword = AutoModel(
            model=hotword_source, device=hotword_device, disable_update=True,
            bf16=hotword_precision == "bf16",
        )
        self._hotword_precision_handles = []
        if hotword_precision == "bf16":
            self._hotword_precision_handles = _align_floating_module_inputs(
                self.hotword.model, torch.bfloat16
            )
        self.hotword_device = hotword_device
        self.hotword_precision = hotword_precision
        self.reset_stream()

    def reset_stream(self):
        self._cache = {}
        self._buffer = np.empty(0, np.float32)
        self._partial = ""

    def feed(self, audio) -> str | None:
        self._buffer = np.concatenate((self._buffer, np.asarray(audio, np.float32)))
        changed = False
        while len(self._buffer) >= self.stream_chunk_samples:
            chunk = self._buffer[:self.stream_chunk_samples].copy()
            self._buffer = self._buffer[self.stream_chunk_samples:]
            result = self.online.generate(
                input=chunk, cache=self._cache, is_final=False,
                chunk_size=[0, 10, 5], encoder_chunk_look_back=4,
                decoder_chunk_look_back=1, language="zh",
            )
            piece = _clean(result[0].get("text", "") if result else "")
            if piece:
                self._partial += piece
                changed = True
        return self._partial if changed else None

    def transcribe(self, audio) -> tuple[str, str]:
        result = self.hotword.generate(
            input=np.asarray(audio, np.float32), cache={}, language="zh",
            use_itn=True, hotword=self.hotwords,
        )
        raw = result[0].get("text", "") if result else ""
        text, _keyword = normalize_keywords(_clean(raw))
        return text, raw

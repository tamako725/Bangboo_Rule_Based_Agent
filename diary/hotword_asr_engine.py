"""Reusable local streaming + hotword ASR engine for the Mac audio process."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from funasr import AutoModel

from diary.keyword_normalizer import normalize_keywords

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


class HotwordStreamingASR:
    sample_rate = 16000
    stream_chunk_samples = 9600

    def __init__(self, hotwords: str | None = None, device: str = "cpu"):
        self.hotwords = hotwords or os.environ.get("BOMBU_ASR_HOTWORDS", "邦布 伊埃斯")
        online_source = _model_source(
            "BOMBU_STREAM_ASR_MODEL_DIR", DEFAULT_ONLINE_CACHE, ONLINE_MODEL_ID
        )
        hotword_source = _model_source(
            "BOMBU_HOTWORD_ASR_MODEL_DIR", DEFAULT_HOTWORD_CACHE, HOTWORD_MODEL_ID
        )
        self.online = AutoModel(model=online_source, device=device, disable_update=True)
        self.hotword = AutoModel(model=hotword_source, device=device, disable_update=True)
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

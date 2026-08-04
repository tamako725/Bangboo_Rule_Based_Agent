"""Replay a real WAV through 6006 and verify the 6008 consumer contract."""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import wave
from pathlib import Path

import aiohttp
import numpy as np

RATE = 16000
BLOCK = 512


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as stream:
        if stream.getnchannels() != 1 or stream.getframerate() != RATE:
            raise ValueError("WAV must be mono 16 kHz")
        if stream.getsampwidth() != 2:
            raise ValueError("WAV must contain signed 16-bit PCM")
        return np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2").astype(np.float32) / 32768.0


async def replay(audio: np.ndarray, ws_url: str, status_url: str) -> tuple[list[str], dict, dict]:
    partials: list[str] = []
    result: dict = {}
    consumer_status: dict = {}
    silence = np.zeros(BLOCK, np.float32)
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(ws_url, heartbeat=15) as ws:
            async def sender():
                # Exercise the same initial noise calibration used by live clients.
                for _ in range(round(3.0 / (BLOCK / RATE))):
                    await ws.send_bytes(silence.tobytes())
                    await asyncio.sleep(BLOCK / RATE)
                for offset in range(0, len(audio), BLOCK):
                    await ws.send_bytes(audio[offset:offset + BLOCK].astype(np.float32).tobytes())
                    await asyncio.sleep(BLOCK / RATE)
                for _ in range(round(1.2 / (BLOCK / RATE))):
                    await ws.send_bytes(silence.tobytes())
                    await asyncio.sleep(BLOCK / RATE)

            send_task = asyncio.create_task(sender())
            async for message in ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    continue
                payload = json.loads(message.data)
                if payload.get("type") == "partial":
                    partials.append(str(payload.get("text") or ""))
                if payload.get("type") == "result":
                    result = payload
                    # Verify while the long-lived client connection is still
                    # open; disconnect intentionally resets public audio state.
                    consumer_status = await verify_consumer(
                        status_url, str(result.get("text") or ""),
                        str(result.get("keyword") or "none"),
                    )
                    break
            await send_task
    if not result:
        raise AssertionError("6006 did not return a final ASR result")
    if not partials:
        raise AssertionError("6006 did not return streaming partial text")
    return partials, result, consumer_status


async def verify_consumer(status_url: str, expected_text: str, expected_keyword: str) -> dict:
    deadline = time.monotonic() + 3.0
    last = {}
    async with aiohttp.ClientSession() as session:
        while time.monotonic() < deadline:
            async with session.get(status_url) as response:
                last = await response.json()
            if (last.get("asr_service_status") == "ready"
                    and last.get("asr_text") == expected_text
                    and last.get("keyword") == expected_keyword):
                return last
            await asyncio.sleep(0.2)
    raise AssertionError(
        f"6008 did not consume the 6006 result; expected={expected_text!r}/"
        f"{expected_keyword!r}, status={last!r}"
    )


async def run(args):
    audio = load_wav(args.wav)
    partials, result, status = await replay(audio, args.ws_url, args.status_url)
    print(json.dumps({
        "ok": True,
        "partial_count": len(partials),
        "last_partial": partials[-1],
        "final_text": result.get("text"),
        "keyword": result.get("keyword"),
        "consumer_asr_status": status.get("asr_service_status"),
    }, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("wav", type=Path)
    parser.add_argument("--ws-url", default="http://127.0.0.1:6006/ws")
    parser.add_argument("--status-url", default="http://127.0.0.1:6008/status")
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()

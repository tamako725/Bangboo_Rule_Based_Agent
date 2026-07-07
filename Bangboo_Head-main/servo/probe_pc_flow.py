#!/usr/bin/env python3
"""Replay the vendor PC tool serial flow and print complete raw RX bytes."""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from typing import Iterable

import serial


def checksum(payload: bytes) -> int:
    return (~(sum(payload) & 0xFF)) & 0xFF


def v4_packet(servo_id: int, command: int, params: bytes = b"") -> bytes:
    body = bytes([servo_id, len(params) + 2, command]) + params
    return b"\xFF\xFF" + body + bytes([checksum(body)])


def v4_write(addr: int, data: bytes, servo_id: int = 1) -> bytes:
    return v4_packet(servo_id, 0x03, bytes([addr]) + data)


def fmt(data: bytes) -> str:
    return data.hex(" ").upper() if data else "-"


def printable(data: bytes) -> str:
    out = []
    for byte in data:
        if 32 <= byte <= 126:
            out.append(chr(byte))
        elif byte == 0:
            out.append("<00>")
        else:
            out.append(f"<{byte:02X}>")
    return "".join(out) if out else "-"


def strip_prefix(prefix: bytes, data: bytes) -> bytes:
    return data[len(prefix):] if data.startswith(prefix) else data


@dataclass(frozen=True)
class Step:
    name: str
    tx: bytes
    delay_after: float = 0.02


def open_serial(port: str, baudrate: int, timeout: float) -> serial.Serial:
    deadline = time.monotonic() + 5.0
    last_exc: Exception | None = None
    while time.monotonic() < deadline:
        if not os.path.exists(port):
            time.sleep(0.05)
            continue
        try:
            return serial.Serial(port, baudrate, timeout=timeout, write_timeout=0.2)
        except serial.SerialException as exc:
            last_exc = exc
            time.sleep(0.05)
    if last_exc is not None:
        raise last_exc
    raise FileNotFoundError(port)


def read_window(ser: serial.Serial, seconds: float) -> bytes:
    deadline = time.monotonic() + seconds
    data = bytearray()
    while time.monotonic() < deadline:
        chunk = ser.read(256)
        if chunk:
            data.extend(chunk)
    return bytes(data)


def run_step(ser: serial.Serial, step: Step, read_seconds: float) -> bytes:
    ser.reset_input_buffer()
    ser.write(step.tx)
    ser.flush()
    time.sleep(step.delay_after)
    return read_window(ser, read_seconds)


def build_steps(include_broadcast_reset: bool, include_moves: bool) -> Iterable[Step]:
    yield Step("at-reset-1", b"AT+SYSreset", delay_after=0.08)
    yield Step("at-reset-2", b"AT+SYSreset", delay_after=0.08)
    yield Step("at-reset-3", b"AT+SYSreset", delay_after=0.08)

    if include_broadcast_reset:
        yield Step("v4-broadcast-reset-1", v4_packet(0xFE, 0x06), delay_after=0.2)
        yield Step("v4-broadcast-reset-2", v4_packet(0xFE, 0x06), delay_after=0.2)

    if include_moves:
        for value in (0x0008, 0x0010, 0x0018, 0x0020, 0x0028, 0x0030, 0x0038, 0x0030, 0x0028, 0x0020, 0x0018, 0x0010, 0x0008, 0x0000):
            data = value.to_bytes(2, "big") + b"\x00\x00"
            yield Step(f"v4-write-pos-{value}", v4_write(0x2A, data), delay_after=0.01)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--read-seconds", type=float, default=0.08)
    parser.add_argument("--include-broadcast-reset", action="store_true")
    parser.add_argument("--include-moves", action="store_true")
    args = parser.parse_args()

    with open_serial(args.port, args.baudrate, timeout=0.005) as ser:
        for step in build_steps(args.include_broadcast_reset, args.include_moves):
            rx = run_step(ser, step, args.read_seconds)
            extra = strip_prefix(step.tx, rx)
            print(
                f"{step.name:22s} tx={fmt(step.tx):34s} "
                f"rx={fmt(rx):34s} extra={fmt(extra):20s} text={printable(rx)}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Small reciprocating motion for Desheng V4 servos.

This intentionally follows the vendor PC tool behavior: send V4 write-position
frames to address 0x2A and treat received identical bytes as bus echo.
"""

from __future__ import annotations

import argparse
import time
from typing import Iterable

import serial

from desheng_servo import CMD_WRITE, V4_ADDR_TARGET_POSITION, build_v4_packet


def fmt(data: bytes) -> str:
    return data.hex(" ").upper() if data else "-"


def v4_position_packet(servo_id: int, position: int, time_ms: int) -> bytes:
    if not 0 <= position <= 4095:
        raise ValueError("position must be in range 0..4095")
    if not 0 <= time_ms <= 65535:
        raise ValueError("time_ms must be in range 0..65535")
    data = position.to_bytes(2, "big") + time_ms.to_bytes(2, "big")
    return build_v4_packet(servo_id, CMD_WRITE, V4_ADDR_TARGET_POSITION, data)


def sweep_values(low: int, high: int, step: int) -> Iterable[int]:
    if step <= 0:
        raise ValueError("step must be positive")
    if not low <= high:
        raise ValueError("low must be less than or equal to high")

    up = list(range(low, high + 1, step))
    if up[-1] != high:
        up.append(high)
    down = up[-2:0:-1]
    yield from up
    yield from down


def send_position(ser: serial.Serial, servo_id: int, position: int, time_ms: int, echo_timeout: float, verbose: bool) -> None:
    packet = v4_position_packet(servo_id, position, time_ms)
    ser.reset_input_buffer()
    ser.write(packet)
    ser.flush()

    deadline = time.monotonic() + echo_timeout
    rx = bytearray()
    while time.monotonic() < deadline:
        chunk = ser.read(256)
        if chunk:
            rx.extend(chunk)

    if verbose:
        echo = bytes(rx).startswith(packet)
        print(f"pos={position:4d} tx={fmt(packet)} rx={fmt(bytes(rx))} echo={'yes' if echo else 'no'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a small V4 raw-position reciprocating motion.")
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--id", type=int, default=1)
    parser.add_argument("--low", type=int, default=96, help="low raw position, default: 96")
    parser.add_argument("--high", type=int, default=256, help="high raw position, default: 256")
    parser.add_argument("--step", type=int, default=0x08, help="raw position step, default: 8")
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--time-ms", type=int, default=0, help="servo movement time field")
    parser.add_argument("--dwell", type=float, default=0.04, help="seconds between commands")
    parser.add_argument("--echo-timeout", type=float, default=0.01)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if args.cycles <= 0:
        raise ValueError("cycles must be positive")

    values = list(sweep_values(args.low, args.high, args.step))
    with serial.Serial(args.port, args.baudrate, timeout=0.002, write_timeout=0.2) as ser:
        for _ in range(args.cycles):
            for position in values:
                send_position(ser, args.id, position, args.time_ms, args.echo_timeout, args.verbose)
                time.sleep(args.dwell)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

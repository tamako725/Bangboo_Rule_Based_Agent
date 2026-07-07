#!/usr/bin/env python3
"""Probe Desheng V4/V5 frames and separate bus echo from real replies."""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from typing import Iterable

import serial

from desheng_servo import (
    CMD_QUERY,
    CMD_READ,
    V4_ADDR_CURRENT_POSITION,
    V4_ADDR_CURRENT_TEMPERATURE,
    V4_ADDR_CURRENT_VOLTAGE,
    V4_ADDR_SERVO_ID,
    ADDR_POSITION,
    ADDR_SERVO_ID,
    ADDR_STATUS,
    build_packet,
    build_v4_packet,
)


@dataclass(frozen=True)
class Probe:
    name: str
    packet: bytes


def fmt(data: bytes) -> str:
    return data.hex(" ").upper() if data else "-"


def strip_echo(tx: bytes, rx: bytes) -> bytes:
    if rx.startswith(tx):
        return rx[len(tx):]
    return rx


def read_after_write(ser: serial.Serial, packet: bytes, timeout: float) -> bytes:
    ser.reset_input_buffer()
    ser.write(packet)
    ser.flush()
    end = time.monotonic() + timeout
    data = bytearray()
    while time.monotonic() < end:
        chunk = ser.read(256)
        if chunk:
            data.extend(chunk)
    return bytes(data)


def probes_for_id(servo_id: int) -> Iterable[Probe]:
    yield Probe("v4-ping", build_v4_packet(servo_id, CMD_QUERY))
    yield Probe("v4-read-id", build_v4_packet(servo_id, CMD_READ, V4_ADDR_SERVO_ID, [1]))
    yield Probe("v4-read-pos", build_v4_packet(servo_id, CMD_READ, V4_ADDR_CURRENT_POSITION, [2]))
    yield Probe("v4-read-volt", build_v4_packet(servo_id, CMD_READ, V4_ADDR_CURRENT_VOLTAGE, [1]))
    yield Probe("v4-read-temp", build_v4_packet(servo_id, CMD_READ, V4_ADDR_CURRENT_TEMPERATURE, [1]))
    yield Probe("v5-ping", build_packet(servo_id, CMD_QUERY))
    yield Probe("v5-read-status", build_packet(servo_id, CMD_READ, ADDR_STATUS))
    yield Probe("v5-read-id", build_packet(servo_id, CMD_READ, ADDR_SERVO_ID))
    yield Probe("v5-read-pos", build_packet(servo_id, CMD_READ, ADDR_POSITION))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--timeout", type=float, default=0.25)
    parser.add_argument("--ids", default="0,1,2,253")
    args = parser.parse_args()

    ids = [int(part.strip(), 0) for part in args.ids.split(",") if part.strip()]

    ser = None
    last_exc: Exception | None = None
    for _ in range(150):
        try:
            if os.path.exists(args.port):
                ser = serial.Serial(args.port, args.baudrate, timeout=0.01, write_timeout=0.2)
                break
        except serial.SerialException as exc:
            last_exc = exc
        time.sleep(0.2)
    if ser is None:
        if last_exc is not None:
            raise last_exc
        raise FileNotFoundError(args.port)

    with ser:
        time.sleep(0.05)
        ser.reset_input_buffer()

        for servo_id in ids:
            for probe in probes_for_id(servo_id):
                rx = read_after_write(ser, probe.packet, args.timeout)
                extra = strip_echo(probe.packet, rx)
                echo = "yes" if rx.startswith(probe.packet) else "no"
                print(
                    f"{probe.name:14s} id={servo_id:<3d} "
                    f"tx={fmt(probe.packet):42s} echo={echo:3s} extra={fmt(extra)} raw_rx={fmt(rx)}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

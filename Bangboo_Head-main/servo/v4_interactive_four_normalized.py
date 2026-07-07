#!/usr/bin/env python3
"""Interactive normalized four-servo control for Desheng V4 servos."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import time
from typing import Iterable, Sequence

import serial

from desheng_servo import (
    BROADCAST_ID,
    CMD_MULTI_WRITE,
    CMD_WRITE,
    V4_ADDR_TARGET_POSITION,
    build_v4_packet,
    parse_id_list,
)
from servo_cli import CALIBRATED_SIGNAL_RANGES


DEFAULT_IDS = "0,1,2,3"
DEFAULT_UNKNOWN_RANGE = (96, 4000)


@dataclass(frozen=True)
class ServoAxis:
    index: int
    servo_id: int
    raw_min: int
    raw_max: int
    raw_center: int

    def raw_from_normalized(self, value: float) -> int:
        if not -1.0 <= value <= 1.0:
            raise ValueError("normalized position must be in range -1..1")
        if value >= 0.0:
            raw = self.raw_center + value * (self.raw_max - self.raw_center)
        else:
            raw = self.raw_center + value * (self.raw_center - self.raw_min)
        return int(round(raw))


def fmt(data: bytes) -> str:
    return data.hex(" ").upper() if data else "-"


def parse_ranges(text: str, count: int) -> list[tuple[int, int]]:
    items = [part.strip() for part in text.split(",") if part.strip()]
    if len(items) != count:
        raise ValueError(f"expected {count} ranges")

    ranges: list[tuple[int, int]] = []
    for item in items:
        if ":" not in item:
            raise ValueError("ranges must use low:high format")
        low_text, high_text = item.split(":", 1)
        low = int(low_text.strip(), 0)
        high = int(high_text.strip(), 0)
        if not 0 <= low <= high <= 4095:
            raise ValueError("each raw range must satisfy 0 <= low <= high <= 4095")
        ranges.append((low, high))
    return ranges


def parse_centers(text: str, count: int) -> list[int]:
    centers = [int(part.strip(), 0) for part in text.split(",") if part.strip()]
    if len(centers) != count:
        raise ValueError(f"expected {count} centers")
    return centers


def build_axes(ids: Sequence[int], ranges_text: str | None, centers_text: str | None) -> list[ServoAxis]:
    if len(ids) != 4:
        raise ValueError("this tool expects exactly four servo IDs")
    if any(not 0 <= servo_id <= 254 for servo_id in ids):
        raise ValueError("servo IDs must be in range 0..254")

    ranges = (
        parse_ranges(ranges_text, len(ids))
        if ranges_text is not None
        else [CALIBRATED_SIGNAL_RANGES.get(servo_id, DEFAULT_UNKNOWN_RANGE) for servo_id in ids]
    )
    centers = parse_centers(centers_text, len(ids)) if centers_text is not None else [
        (raw_min + raw_max) // 2 for raw_min, raw_max in ranges
    ]

    axes: list[ServoAxis] = []
    for index, (servo_id, (raw_min, raw_max), raw_center) in enumerate(zip(ids, ranges, centers)):
        if not raw_min <= raw_center <= raw_max:
            raise ValueError(f"center for axis {index} must be inside its raw range")
        axes.append(ServoAxis(index, servo_id, raw_min, raw_max, raw_center))
    return axes


def build_position_packet(servo_id: int, raw_position: int, time_ms: int) -> bytes:
    if not 0 <= servo_id <= 254:
        raise ValueError("servo id must be in range 0..254")
    if not 0 <= raw_position <= 4095:
        raise ValueError("raw position must be in range 0..4095")
    if not 0 <= time_ms <= 65535:
        raise ValueError("time_ms must be in range 0..65535")

    data = raw_position.to_bytes(2, "big") + time_ms.to_bytes(2, "big")
    return build_v4_packet(servo_id, CMD_WRITE, V4_ADDR_TARGET_POSITION, data)


def build_sync_packet(axes: Sequence[ServoAxis], raw_positions: Sequence[int], time_ms: int) -> bytes:
    if len(axes) != len(raw_positions):
        raise ValueError("axis and position counts differ")
    if not 0 <= time_ms <= 65535:
        raise ValueError("time_ms must be in range 0..65535")

    params = bytearray([4])
    for axis, raw_position in zip(axes, raw_positions):
        if not 0 <= raw_position <= 4095:
            raise ValueError("raw position must be in range 0..4095")
        params.append(axis.servo_id)
        params.extend(raw_position.to_bytes(2, "big"))
        params.extend(time_ms.to_bytes(2, "big"))
    return build_v4_packet(BROADCAST_ID, CMD_MULTI_WRITE, V4_ADDR_TARGET_POSITION, params)


def read_echo(ser: serial.Serial, seconds: float) -> bytes:
    deadline = time.monotonic() + seconds
    data = bytearray()
    while time.monotonic() < deadline:
        chunk = ser.read(256)
        if chunk:
            data.extend(chunk)
    return bytes(data)


def clamp_normalized(values: Iterable[float]) -> list[float]:
    result = list(values)
    for value in result:
        if not -1.0 <= value <= 1.0:
            raise ValueError("normalized positions must be in range -1..1")
    return result


def parse_pose(text: str, count: int) -> list[float]:
    parts = [part for part in text.replace(",", " ").split() if part]
    if len(parts) != count:
        raise ValueError(f"expected {count} normalized values")
    return clamp_normalized(float(part) for part in parts)


def parse_axis_assignment(text: str, axes: Sequence[ServoAxis]) -> tuple[int, float] | None:
    if "=" not in text:
        return None
    name, value_text = text.split("=", 1)
    name = name.strip().lower()
    value = float(value_text.strip())

    if name.startswith("a") and name[1:].isdigit():
        index = int(name[1:])
        if not 0 <= index < len(axes):
            raise ValueError(f"axis index must be in range 0..{len(axes) - 1}")
        return index, value

    if name.startswith("id") and name[2:].isdigit():
        servo_id = int(name[2:])
        for axis in axes:
            if axis.servo_id == servo_id:
                return axis.index, value
        raise ValueError(f"id {servo_id} is not in the configured axes")

    return None


def send_pose(
    ser: serial.Serial,
    axes: Sequence[ServoAxis],
    normalized: Sequence[float],
    time_ms: int,
    mode: str,
    echo_timeout: float,
    dwell: float,
    verbose: bool,
) -> None:
    raw_positions = [axis.raw_from_normalized(value) for axis, value in zip(axes, normalized)]
    summary = " ".join(
        f"a{axis.index}/id{axis.servo_id}={value:+.3f}->{raw}"
        for axis, value, raw in zip(axes, normalized, raw_positions)
    )

    if mode == "sync":
        packet = build_sync_packet(axes, raw_positions, time_ms)
        ser.reset_input_buffer()
        ser.write(packet)
        ser.flush()
        rx = read_echo(ser, echo_timeout)
        if verbose:
            echo = "yes" if rx.startswith(packet) else "no"
            print(f"sync time_ms={time_ms} {summary} tx={fmt(packet)} rx={fmt(rx)} echo={echo}")
        else:
            print(f"sent sync time_ms={time_ms} {summary}")
        return

    for axis, value, raw in zip(axes, normalized, raw_positions):
        packet = build_position_packet(axis.servo_id, raw, time_ms)
        ser.reset_input_buffer()
        ser.write(packet)
        ser.flush()
        rx = read_echo(ser, echo_timeout)
        if verbose:
            echo = "yes" if rx.startswith(packet) else "no"
            print(
                f"a{axis.index} id={axis.servo_id} norm={value:+.3f} "
                f"raw={raw} time_ms={time_ms} tx={fmt(packet)} rx={fmt(rx)} echo={echo}"
            )
        if dwell > 0.0:
            time.sleep(dwell)

    if not verbose:
        print(f"sent seq time_ms={time_ms} {summary}")


def print_axes(axes: Sequence[ServoAxis]) -> None:
    print("Axes:")
    for axis in axes:
        print(
            f"  a{axis.index}: id={axis.servo_id} "
            f"raw_min={axis.raw_min} raw_center={axis.raw_center} raw_max={axis.raw_max}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Interactively control four Desheng V4 servos with normalized -1..1 targets."
    )
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--ids", default=DEFAULT_IDS, help="comma-separated servo IDs, default: 0,1,2,3")
    parser.add_argument(
        "--ranges",
        help="comma-separated raw ranges, e.g. '96:1500,96:1600,96:1600,96:1500'",
    )
    parser.add_argument("--centers", help="comma-separated raw center positions; defaults to range midpoints")
    parser.add_argument("--time-ms", type=int, default=0)
    parser.add_argument("--mode", choices=["seq", "sync"], default="seq", help="seq uses known-good single-ID frames")
    parser.add_argument("--dwell", type=float, default=0.0, help="seconds between seq-mode servo frames")
    parser.add_argument("--echo-timeout", type=float, default=0.01)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    axes = build_axes(parse_id_list(args.ids), args.ranges, args.centers)
    time_ms = args.time_ms
    mode = args.mode
    pose = [0.0, 0.0, 0.0, 0.0]

    if not 0 <= time_ms <= 65535:
        raise ValueError("time_ms must be in range 0..65535")
    if args.dwell < 0.0:
        raise ValueError("dwell must be non-negative")

    print_axes(axes)
    print('Input four normalized targets -1..1, e.g. "0 0.25 -0.5 1".')
    print("Commands: a0=<v>, a1=<v>, id<n>=<v>, time=<ms>, mode=seq|sync, home, show, q")

    with serial.Serial(args.port, args.baudrate, timeout=0.002, write_timeout=0.2) as ser:
        while True:
            try:
                text = input(f"mode={mode} time_ms={time_ms} norm> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break

            if not text:
                continue

            lowered = text.lower()
            try:
                if lowered in {"q", "quit", "exit"}:
                    break
                if lowered == "show":
                    print_axes(axes)
                    continue
                if lowered in {"home", "center", "zero"}:
                    pose = [0.0, 0.0, 0.0, 0.0]
                    send_pose(ser, axes, pose, time_ms, mode, args.echo_timeout, args.dwell, args.verbose)
                    continue
                if lowered.startswith(("time=", "time_ms=")):
                    _, value_text = text.split("=", 1)
                    time_ms = int(value_text.strip(), 0)
                    if not 0 <= time_ms <= 65535:
                        raise ValueError("time_ms must be in range 0..65535")
                    print(f"time_ms={time_ms}")
                    continue
                if lowered.startswith("mode="):
                    _, value_text = text.split("=", 1)
                    next_mode = value_text.strip().lower()
                    if next_mode not in {"seq", "sync"}:
                        raise ValueError("mode must be seq or sync")
                    mode = next_mode
                    print(f"mode={mode}")
                    continue

                assignment = parse_axis_assignment(text, axes)
                if assignment is not None:
                    index, value = assignment
                    if not -1.0 <= value <= 1.0:
                        raise ValueError("normalized positions must be in range -1..1")
                    pose[index] = value
                    send_pose(ser, axes, pose, time_ms, mode, args.echo_timeout, args.dwell, args.verbose)
                    continue

                pose = parse_pose(text, len(axes))
                send_pose(ser, axes, pose, time_ms, mode, args.echo_timeout, args.dwell, args.verbose)
            except ValueError as exc:
                print(f"error: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

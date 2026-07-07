#!/usr/bin/env python3
"""Interactive target-position control for Desheng V4 servos."""

from __future__ import annotations

import argparse
import time

import serial

from desheng_servo import CMD_WRITE, V4_ADDR_TARGET_POSITION, build_v4_packet


def fmt(data: bytes) -> str:
    return data.hex(" ").upper() if data else "-"


def build_position_packet(servo_id: int, position: int, time_ms: int, signal_min: int, signal_max: int) -> bytes:
    if not 0 <= servo_id <= 254:
        raise ValueError("servo id must be in range 0..254")
    if not signal_min <= position <= signal_max:
        raise ValueError(f"position must be in range {signal_min}..{signal_max}")
    if not 0 <= time_ms <= 65535:
        raise ValueError("time_ms must be in range 0..65535")

    data = position.to_bytes(2, "big") + time_ms.to_bytes(2, "big")
    return build_v4_packet(servo_id, CMD_WRITE, V4_ADDR_TARGET_POSITION, data)


def read_echo(ser: serial.Serial, seconds: float) -> bytes:
    deadline = time.monotonic() + seconds
    data = bytearray()
    while time.monotonic() < deadline:
        chunk = ser.read(256)
        if chunk:
            data.extend(chunk)
    return bytes(data)


def send_position(
    ser: serial.Serial,
    servo_id: int,
    position: int,
    time_ms: int,
    echo_timeout: float,
    signal_min: int,
    signal_max: int,
    verbose: bool,
) -> None:
    packet = build_position_packet(servo_id, position, time_ms, signal_min, signal_max)
    ser.reset_input_buffer()
    ser.write(packet)
    ser.flush()
    rx = read_echo(ser, echo_timeout)

    if verbose:
        echo = "yes" if rx.startswith(packet) else "no"
        print(f"id={servo_id} pos={position} time_ms={time_ms} tx={fmt(packet)} rx={fmt(rx)} echo={echo}")
    else:
        print(f"sent: id={servo_id} pos={position} time_ms={time_ms}")


def parse_assignment(text: str) -> tuple[str, int] | None:
    if "=" not in text:
        return None
    name, value = text.split("=", 1)
    name = name.strip().lower()
    if name not in {"id", "time", "time_ms"}:
        return None
    return name, int(value.strip(), 0)


def main() -> int:
    parser = argparse.ArgumentParser(description="Interactively send one V4 target position at a time.")
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--id", type=int, default=1)
    parser.add_argument("--time-ms", type=int, default=0)
    parser.add_argument("--signal-min", type=int, default=96)
    parser.add_argument("--signal-max", type=int, default=4000)
    parser.add_argument("--echo-timeout", type=float, default=0.01)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    servo_id = args.id
    time_ms = args.time_ms

    if args.signal_min > args.signal_max:
        raise ValueError("signal-min must be less than or equal to signal-max")

    print(f"Input a raw target position {args.signal_min}..{args.signal_max}, e.g. 128 or 0x80.")
    print("Commands: id=<n>, time=<ms>, q")

    with serial.Serial(args.port, args.baudrate, timeout=0.002, write_timeout=0.2) as ser:
        while True:
            try:
                text = input(f"id={servo_id} time_ms={time_ms} pos> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break

            if not text:
                continue
            if text.lower() in {"q", "quit", "exit"}:
                break

            assignment = parse_assignment(text)
            try:
                if assignment is not None:
                    name, value = assignment
                    if name == "id":
                        if not 0 <= value <= 254:
                            raise ValueError("id must be in range 0..254")
                        servo_id = value
                    else:
                        if not 0 <= value <= 65535:
                            raise ValueError("time_ms must be in range 0..65535")
                        time_ms = value
                    continue

                position = int(text, 0)
                send_position(
                    ser,
                    servo_id,
                    position,
                    time_ms,
                    args.echo_timeout,
                    args.signal_min,
                    args.signal_max,
                    args.verbose,
                )
            except ValueError as exc:
                print(f"error: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

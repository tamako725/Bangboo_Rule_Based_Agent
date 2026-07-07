#!/usr/bin/env python3
"""Command line tool for Desheng SY-series serial bus servos."""

from __future__ import annotations

import argparse
import sys
import time
from typing import Dict, List, Tuple

from desheng_servo import (
    BROADCAST_ID,
    DEFAULT_SIGNAL_MAX,
    DEFAULT_SIGNAL_MIN,
    SUPER_ID,
    DeshengServoBus,
    DeshengV4ServoBus,
    ServoProtocolError,
    ServoTimeoutError,
    parse_id_list,
)

CALIBRATED_SIGNAL_RANGES = {
    0: (96, 1500),
    1: (96, 1600),
    2: (96, 1600),
    3: (96, 1500),
}


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", required=True, help="serial port, e.g. /dev/ttyUSB0")
    parser.add_argument("--baudrate", type=int, default=115200, help="serial baudrate, default: 115200")
    parser.add_argument("--timeout", type=float, default=0.08, help="serial response timeout in seconds")
    parser.add_argument("--protocol", choices=["v4", "v5"], default="v4", help="servo protocol version")


def add_signal_range(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--signal-min", type=int, help="minimum raw position signal")
    parser.add_argument("--signal-max", type=int, help="maximum raw position signal")


def protocol_signal_range(protocol: str) -> Tuple[int, int]:
    return (0, 4095) if protocol == "v4" else (DEFAULT_SIGNAL_MIN, DEFAULT_SIGNAL_MAX)


def resolve_signal_range(args: argparse.Namespace, servo_id: int | None = None) -> Tuple[int, int]:
    default_min, default_max = protocol_signal_range(args.protocol)
    if servo_id in CALIBRATED_SIGNAL_RANGES:
        default_min, default_max = CALIBRATED_SIGNAL_RANGES[servo_id]
    return (
        default_min if args.signal_min is None else args.signal_min,
        default_max if args.signal_max is None else args.signal_max,
    )


def validate_calibrated_targets(args: argparse.Namespace, targets: Dict[int, Tuple[int, int | None]]) -> None:
    for servo_id, (value, _) in targets.items():
        signal_min, signal_max = resolve_signal_range(args, servo_id)
        if not signal_min <= value <= signal_max:
            raise ValueError(f"signal for ID {servo_id} must be in range {signal_min}..{signal_max}")


def resolve_multi_signal_range(args: argparse.Namespace) -> Tuple[int, int]:
    default_min = 0 if args.protocol == "v4" else DEFAULT_SIGNAL_MIN
    default_max = 4095 if args.protocol == "v4" else DEFAULT_SIGNAL_MAX
    return (
        default_min if args.signal_min is None else args.signal_min,
        default_max if args.signal_max is None else args.signal_max,
    )


def parse_targets(ids_text: str, values_text: str, duration_ms: int | None) -> Dict[int, Tuple[int, int | None]]:
    ids = parse_id_list(ids_text)
    values = [int(part.strip(), 0) for part in values_text.split(",") if part.strip()]
    if len(ids) != len(values):
        raise SystemExit("--ids and --values must have the same item count")
    return {servo_id: (value, duration_ms) for servo_id, value in zip(ids, values)}


def open_bus(args: argparse.Namespace):
    bus_cls = DeshengV4ServoBus if args.protocol == "v4" else DeshengServoBus
    return bus_cls(args.port, args.baudrate, args.timeout)


def parse_hex_bytes(value: str) -> bytes:
    if not value.strip():
        return b""
    parts = value.replace(",", " ").split()
    return bytes(int(part, 16) for part in parts)


def cmd_scan(args: argparse.Namespace) -> None:
    with open_bus(args) as bus:
        found = bus.scan(args.first, args.last, args.per_id_timeout)
    if not found:
        print("No servos replied.")
        return
    for servo_id, status in found.items():
        print(f"ID {servo_id}: status=0x{status:02X}")


def cmd_query(args: argparse.Namespace) -> None:
    with open_bus(args) as bus:
        response = bus.query(args.id)
    print(f"ID {response.servo_id}: status=0x{response.status or 0:02X}")


def cmd_set_id(args: argparse.Namespace) -> None:
    with open_bus(args) as bus:
        bus.set_id(args.old, args.new, expect_ack=args.expect_ack)
    print(f"Sent ID change: {args.old} -> {args.new}")
    if args.old == 0:
        print("If more than one default-ID servo was connected, they all received this change.")


def cmd_lock(args: argparse.Namespace) -> None:
    with open_bus(args) as bus:
        bus.lock(args.id)
    print(f"Sent lock torque to ID {args.id}.")


def cmd_release(args: argparse.Namespace) -> None:
    with open_bus(args) as bus:
        bus.release(args.id, brake=args.brake)
    print(f"Sent torque release to ID {args.id}.")


def cmd_move_signal(args: argparse.Namespace) -> None:
    signal_min, signal_max = resolve_signal_range(args, args.id)
    with open_bus(args) as bus:
        bus.move_signal_time(
            args.id,
            args.value,
            duration_ms=args.time_ms,
            signal_min=signal_min,
            signal_max=signal_max,
        )
    print(f"Sent raw position {args.value} to ID {args.id}.")


def cmd_move4_signal(args: argparse.Namespace) -> None:
    targets = parse_targets(args.ids, args.values, args.time_ms)
    validate_calibrated_targets(args, targets)
    signal_min, signal_max = resolve_multi_signal_range(args)
    with open_bus(args) as bus:
        bus.multi_move_signal_time(targets, signal_min=signal_min, signal_max=signal_max)
    target_text = ", ".join(f"{servo_id}:{value}" for servo_id, (value, _) in targets.items())
    print(f"Sent multi-servo raw positions: {target_text}")


def cmd_read(args: argparse.Namespace) -> None:
    with open_bus(args) as bus:
        if args.what == "id":
            print(bus.read_id(args.id))
        elif args.what == "baudrate":
            print(bus.read_baudrate(args.id))
        elif args.what == "position":
            print(bus.read_position(args.id))
        elif args.what == "speed":
            print(bus.read_speed(args.id))
        elif args.what == "current":
            print(bus.read_current_ma(args.id))
        elif args.what == "pwm":
            print(bus.read_pwm(args.id))
        elif args.what == "temperature":
            print(bus.read_temperature_c(args.id))
        elif args.what == "voltage":
            print(bus.read_voltage_mv(args.id))


def cmd_center(args: argparse.Namespace) -> None:
    signal_min, signal_max = resolve_signal_range(args)
    center = (signal_min + signal_max) // 2
    with open_bus(args) as bus:
        bus.move_signal_time(
            BROADCAST_ID,
            center,
            duration_ms=args.time_ms,
            signal_min=signal_min,
            signal_max=signal_max,
        )
    print(f"Sent broadcast center raw position {center}.")


def cmd_sweep(args: argparse.Namespace) -> None:
    signal_min, signal_max = resolve_signal_range(args, args.id)
    values = [signal_min, (signal_min + signal_max) // 2, signal_max]
    with open_bus(args) as bus:
        for value in values:
            bus.move_signal_time(
                args.id,
                value,
                duration_ms=args.time_ms,
                signal_min=signal_min,
                signal_max=signal_max,
            )
            print(f"Sent raw position {value} to ID {args.id}.")
            time.sleep(args.pause)


def cmd_raw_read(args: argparse.Namespace) -> None:
    with open_bus(args) as bus:
        data = bus.raw_read(args.id, args.address, args.length) if hasattr(bus, "raw_read") else bus.read(
            args.id, args.address, bytes([args.length])
        )
    print(data.hex(" ").upper())


def cmd_raw_write(args: argparse.Namespace) -> None:
    data = parse_hex_bytes(args.data)
    with open_bus(args) as bus:
        response = bus.raw_write(args.id, args.address, data, expect_ack=args.expect_ack) if hasattr(
            bus, "raw_write"
        ) else bus.write(args.id, args.address, data, expect_ack=args.expect_ack)
    if response is None:
        print("Sent.")
    else:
        print(f"ID {response.servo_id}: status=0x{response.status or 0:02X} data={response.params.hex(' ').upper()}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Desheng serial bus servo tool. New servos commonly share ID 0; "
            "with duplicate IDs connected, use broadcast movement or connect one servo at a time to assign IDs."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan = subparsers.add_parser("scan", help="scan IDs with query command")
    add_common(scan)
    scan.add_argument("--first", type=int, default=0)
    scan.add_argument("--last", type=int, default=250)
    scan.add_argument("--per-id-timeout", type=float, default=0.03)
    scan.set_defaults(func=cmd_scan)

    query = subparsers.add_parser("query", help="query one servo status")
    add_common(query)
    query.add_argument("--id", type=int, default=0)
    query.set_defaults(func=cmd_query)

    set_id = subparsers.add_parser("set-id", help="set servo ID; connect only one same-ID servo")
    add_common(set_id)
    set_id.add_argument("--old", type=int, default=0)
    set_id.add_argument("--new", type=int, required=True)
    set_id.add_argument("--expect-ack", action="store_true")
    set_id.set_defaults(func=cmd_set_id)

    lock = subparsers.add_parser("lock", help="enable torque and hold current position")
    add_common(lock)
    lock.add_argument("--id", type=int, default=BROADCAST_ID)
    lock.set_defaults(func=cmd_lock)

    release = subparsers.add_parser("release", help="disable torque")
    add_common(release)
    release.add_argument("--id", type=int, default=BROADCAST_ID)
    release.add_argument("--brake", action="store_true", help="release with brake damping")
    release.set_defaults(func=cmd_release)

    move_signal = subparsers.add_parser("move-signal", help="send one raw position signal")
    add_common(move_signal)
    add_signal_range(move_signal)
    move_signal.add_argument("--id", type=int, default=BROADCAST_ID)
    move_signal.add_argument("--value", type=int, required=True)
    move_signal.add_argument("--time-ms", type=int)
    move_signal.set_defaults(func=cmd_move_signal)

    move4_signal = subparsers.add_parser("move4-signal", help="send raw positions to multiple unique IDs")
    add_common(move4_signal)
    add_signal_range(move4_signal)
    move4_signal.add_argument("--ids", default="1,2,3,4", help="comma-separated IDs")
    move4_signal.add_argument("--values", required=True, help="comma-separated raw positions")
    move4_signal.add_argument("--time-ms", type=int)
    move4_signal.set_defaults(func=cmd_move4_signal)

    read = subparsers.add_parser("read", help="read one parameter from one servo")
    add_common(read)
    read.add_argument("--id", type=int, default=0)
    read.add_argument(
        "what",
        choices=["id", "baudrate", "position", "speed", "current", "pwm", "temperature", "voltage"],
    )
    read.set_defaults(func=cmd_read)

    center = subparsers.add_parser("center", help="broadcast center raw position")
    add_common(center)
    add_signal_range(center)
    center.add_argument("--time-ms", type=int, default=1000)
    center.set_defaults(func=cmd_center)

    sweep = subparsers.add_parser("sweep", help="simple min-center-max raw-position test")
    add_common(sweep)
    add_signal_range(sweep)
    sweep.add_argument("--id", type=int, default=BROADCAST_ID)
    sweep.add_argument("--time-ms", type=int, default=1000)
    sweep.add_argument("--pause", type=float, default=1.5)
    sweep.set_defaults(func=cmd_sweep)

    raw_read = subparsers.add_parser("raw-read", help="read raw address data")
    add_common(raw_read)
    raw_read.add_argument("--id", type=int, default=1)
    raw_read.add_argument("--address", type=lambda x: int(x, 0), required=True)
    raw_read.add_argument("--length", type=int, required=True)
    raw_read.set_defaults(func=cmd_raw_read)

    raw_write = subparsers.add_parser("raw-write", help="write raw address data")
    add_common(raw_write)
    raw_write.add_argument("--id", type=int, default=1)
    raw_write.add_argument("--address", type=lambda x: int(x, 0), required=True)
    raw_write.add_argument("--data", required=True, help="hex bytes, e.g. '02 41'")
    raw_write.add_argument("--expect-ack", action="store_true")
    raw_write.set_defaults(func=cmd_raw_write)

    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except (ServoTimeoutError, ServoProtocolError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

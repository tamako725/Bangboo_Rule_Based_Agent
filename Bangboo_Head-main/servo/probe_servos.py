#!/usr/bin/env python3
"""Probe serial servo protocols and print raw RX bytes."""

from __future__ import annotations

import argparse
import time

import serial

from desheng_servo import CMD_QUERY, build_packet


def read_after_write(port: str, baudrate: int, packet: bytes, timeout: float) -> bytes:
    with serial.Serial(port, baudrate, timeout=0.02) as ser:
        ser.reset_input_buffer()
        ser.write(packet)
        ser.flush()
        end = time.time() + timeout
        data = bytearray()
        while time.time() < end:
            data.extend(ser.read(256))
        return bytes(data)


def lx_ping(servo_id: int) -> bytes:
    # Common LewanSoul/Hiwonder-style bus servo ping:
    # 55 55 ID LEN CMD CHECKSUM, checksum = ~(ID + LEN + CMD) & 0xFF
    body = bytes([servo_id, 3, 14])
    return b"\x55\x55" + body + bytes([(~sum(body)) & 0xFF])


def sts_ping(servo_id: int) -> bytes:
    # Common Feetech/ST-style ping:
    # FF FF ID LEN INST CHECKSUM, checksum = ~(ID + LEN + INST) & 0xFF
    body = bytes([servo_id, 2, 1])
    return b"\xFF\xFF" + body + bytes([(~sum(body)) & 0xFF])


def fmt(data: bytes) -> str:
    return data.hex(" ").upper() if data else "NO_BYTES"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--timeout", type=float, default=0.3)
    parser.add_argument("--ids", default="0,1,253")
    parser.add_argument("--bauds", default="9600,57600,115200,1000000")
    args = parser.parse_args()

    ids = [int(x.strip(), 0) for x in args.ids.split(",") if x.strip()]
    bauds = [int(x.strip(), 0) for x in args.bauds.split(",") if x.strip()]

    for baud in bauds:
        for servo_id in ids:
            probes = [
                ("desheng", build_packet(servo_id, CMD_QUERY)),
                ("sts_ff", sts_ping(servo_id)),
                ("lx_55", lx_ping(servo_id)),
            ]
            for name, packet in probes:
                rx = read_after_write(args.port, baud, packet, args.timeout)
                print(f"{name:8s} baud={baud:<7d} id={servo_id:<3d} tx={fmt(packet)} rx={fmt(rx)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

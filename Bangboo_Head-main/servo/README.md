# Desheng SY15A Serial Bus Servo Driver

This repository contains a Python driver for Desheng SY-series serial bus servos
using the included Desheng protocol manuals. The CLI defaults to protocol V4.01
because it matches the vendor V6.x PC tool frames such as
`FF FF 01 07 03 2A 00 08 00 00 C2`; protocol V5.4.1 is also supported with
`--protocol v5`.

## Hardware Notes

- Serial format: `115200 8N1` by default.
- USB-to-TTL wiring normally needs `TX`, `RX`, `GND`, and a separate servo power supply.
- The bus is half-duplex at the protocol level, but many USB-TTL adapters expose separate `TX/RX`.
- V4 protocol uses servo IDs `1..250` plus broadcast ID `254`; V5 also supports ID `0`.
- If all four servos have never had their ID changed, they all share the same ID. You cannot address them independently while they are connected together. You can only broadcast the same command to all of them, or connect one servo at a time and assign unique IDs.
- Raw position signal range defaults to `0..4095` for V4 and `96..4000` for V5.

## Calibrated Servo Ranges

| Servo ID | Raw signal min | Raw signal max | Notes |
| --- | ---: | ---: | --- |
| 0 | 96 | 1500 | Marked motion range. |
| 1 | 96 | 1600 | Marked motion range. |
| 2 | 96 | 1600 | Marked motion range. |
| 3 | 96 | 1500 | Marked motion range. |

## Install

```bash
python3 -m pip install --user pyserial
```

## First Bring-Up

Find the serial device:

```bash
ls /dev/ttyUSB* /dev/ttyACM*
```

Scan IDs:

```bash
python3 servo_cli.py scan --port /dev/ttyUSB0
```

If all servos are still default ID `0`, scan may show only ID `0`, or replies may collide.

## Assign IDs

Connect only one servo at a time, then run:

```bash
python3 servo_cli.py set-id --port /dev/ttyUSB0 --old 0 --new 1
python3 servo_cli.py set-id --port /dev/ttyUSB0 --old 0 --new 2
python3 servo_cli.py set-id --port /dev/ttyUSB0 --old 0 --new 3
python3 servo_cli.py set-id --port /dev/ttyUSB0 --old 0 --new 4
```

After all four servos have unique IDs, connect them in series and verify:

```bash
python3 servo_cli.py scan --port /dev/ttyUSB0 --first 1 --last 4
```

## Move Servos

Broadcast the same raw position to all connected servos:

```bash
python3 servo_cli.py move-signal --port /dev/ttyUSB0 --id 254 --value 2048 --time-ms 1000
```

Move four unique-ID servos together:

```bash
python3 servo_cli.py move4-signal --port /dev/ttyUSB0 --ids 1,2,3,4 --values 2048,2048,2048,2048 --time-ms 1000
```

`servo_cli.py` automatically enforces the calibrated `96..1500` range for ID `3`
unless `--signal-min` or `--signal-max` is provided.

Quick min-center-max test:

```bash
python3 servo_cli.py sweep --port /dev/ttyUSB0 --id 254 --time-ms 1000
```

Release torque:

```bash
python3 servo_cli.py release --port /dev/ttyUSB0 --id 254
```

Lock or enable torque:

```bash
python3 servo_cli.py lock --port /dev/ttyUSB0 --id 254
```

## Python Example

```python
from desheng_servo import DeshengV4ServoBus

with DeshengV4ServoBus("/dev/ttyUSB0") as bus:
    bus.multi_move_signal_time({
        1: (2048, 1000),
        2: (2048, 1000),
        3: (2048, 1000),
        4: (2048, 1000),
    })
```

## Protocol Details Implemented

- Packet build and checksum.
- Short status response parsing.
- Full read response parsing.
- V4 address map and big-endian movement frames compatible with the vendor PC tool.
- Query, read, write, sync write, multi-read, multi-write.
- ID and baudrate read/write.
- Torque release/lock.
- Servo mode timed/speed moves.
- Raw signal timed moves with protocol-specific validation.
- Current position, speed, current, PWM, temperature, and voltage reads.

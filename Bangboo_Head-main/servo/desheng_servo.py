"""Driver for Desheng SY-series serial bus servos.

Protocol reference: "Desheng serial bus smart servo protocol V5.4.1".
The bus is half-duplex serial, usually exposed through a USB-to-TTL adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
import time
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

try:
    import serial  # type: ignore
except ImportError:  # pragma: no cover - handled when opening the bus
    serial = None  # type: ignore


SEND_HEADER = b"\xF9\xFF"
REPLY_HEADER = b"\xF9\xF5"
V4_SEND_HEADER = b"\xFF\xFF"
V4_REPLY_HEADER = b"\xFF\xF5"

CMD_QUERY = 0x01
CMD_READ = 0x02
CMD_WRITE = 0x03
CMD_SYNC_WRITE = 0x04
CMD_MULTI_READ = 0x82
CMD_MULTI_WRITE = 0x83
CMD_SYNC_EXECUTE = 0x84

V4_CMD_REG_WRITE = 0x04
V4_CMD_ACTION = 0x05
V4_CMD_RESET = 0x06

SUPER_ID = 253
BROADCAST_ID = 254

ADDR_STATUS = 0x01
ADDR_SERVO_ID = 0x0F
ADDR_BAUDRATE = 0x10
ADDR_CONFIG = 0x11
ADDR_POSITION = 0x46
ADDR_SPEED = 0x47
ADDR_CURRENT = 0x48
ADDR_PWM = 0x49
ADDR_TEMPERATURE = 0x4A
ADDR_VOLTAGE = 0x4B
ADDR_POSITION_ERROR = 0x4C
ADDR_MOVING_TIME = 0x4D
ADDR_MODE = 0x5A
ADDR_TORQUE_LIMIT = 0x5B
ADDR_CURRENT_LIMIT = 0x5C
ADDR_SPEED_LIMIT = 0x5D
ADDR_TORQUE_SWITCH = 0x64
ADDR_SERVO_TIME_CONTROL = 0x65
ADDR_SERVO_SPEED_CONTROL = 0x66
ADDR_SERVO_ADVANCED_CONTROL = 0x67
ADDR_SERVO_INTERP_68 = 0x68
ADDR_SERVO_INTERP_69 = 0x69
ADDR_MOTOR_TORQUE_CONTROL = 0x6E
ADDR_MOTOR_SPEED_CONTROL = 0x6F
ADDR_MOTOR_ADVANCED_CONTROL = 0x70

V4_ADDR_SERVO_ID = 0x05
V4_ADDR_BAUDRATE = 0x1E
V4_ADDR_TORQUE_SWITCH = 0x28
V4_ADDR_TARGET_POSITION = 0x2A
V4_ADDR_CURRENT_CURRENT = 0x2E
V4_ADDR_CURRENT_POSITION = 0x38
V4_ADDR_CURRENT_SPEED = 0x3A
V4_ADDR_CURRENT_VOLTAGE = 0x3E
V4_ADDR_CURRENT_TEMPERATURE = 0x3F

DEFAULT_SIGNAL_MIN = 96
DEFAULT_SIGNAL_MAX = 4000

MULTI_WRITE_SUPPORTED_ADDRS = {
    ADDR_TORQUE_SWITCH,
    ADDR_SERVO_TIME_CONTROL,
    ADDR_SERVO_SPEED_CONTROL,
    ADDR_SERVO_INTERP_68,
    ADDR_MOTOR_TORQUE_CONTROL,
    ADDR_MOTOR_SPEED_CONTROL,
}


class ServoProtocolError(Exception):
    """Raised when a packet is malformed or fails validation."""


class ServoTimeoutError(TimeoutError):
    """Raised when no valid response packet arrives in time."""


@dataclass(frozen=True)
class ServoResponse:
    servo_id: int
    length: int
    checksum: int
    status: Optional[int] = None
    command: Optional[int] = None
    address: Optional[int] = None
    params: bytes = b""

    @property
    def moving(self) -> bool:
        return bool((self.status or 0) & 0x80)

    @property
    def command_failed(self) -> bool:
        return bool((self.status or 0) & 0x40)

    @property
    def command_error(self) -> bool:
        return bool((self.status or 0) & 0x20)

    @property
    def protected(self) -> bool:
        return bool((self.status or 0) & 0x1F)


def _check_u8(value: int, name: str) -> int:
    if not 0 <= value <= 0xFF:
        raise ValueError(f"{name} must be in range 0..255")
    return value


def checksum(payload: Union[bytes, bytearray, Sequence[int]]) -> int:
    """Return protocol checksum for bytes after the two-byte frame header."""

    return (~(sum(payload) & 0xFF)) & 0xFF


def build_packet(
    servo_id: int,
    command: int,
    address: Optional[int] = None,
    params: Union[bytes, bytearray, Sequence[int]] = b"",
) -> bytes:
    """Build a protocol packet.

    ``length`` follows the manual: it includes ID, command, optional address,
    and params. It does not include the two-byte header, length byte, or
    checksum byte.
    """

    _check_u8(servo_id, "servo_id")
    _check_u8(command, "command")
    param_bytes = bytes(params)

    body = bytearray([servo_id])
    if address is None:
        body.append(1 + 1)  # ID + command
        body.append(command)
    else:
        _check_u8(address, "address")
        body.append(1 + 1 + 1 + len(param_bytes))  # ID + command + address + params
        body.append(command)
        body.append(address)
        body.extend(param_bytes)

    body.append(checksum(body))
    return SEND_HEADER + bytes(body)


def parse_response(packet: bytes) -> ServoResponse:
    if not packet.startswith(REPLY_HEADER):
        raise ServoProtocolError("response does not start with F9 F5")
    if len(packet) < 6:
        raise ServoProtocolError("response is too short")

    servo_id = packet[2]
    length = packet[3]
    expected_len = 2 + 1 + 1 + (length - 1) + 1
    if length < 2:
        raise ServoProtocolError("invalid response length")
    if len(packet) != expected_len:
        raise ServoProtocolError(f"response length mismatch: got {len(packet)}, expected {expected_len}")

    expected_checksum = checksum(packet[2:-1])
    actual_checksum = packet[-1]
    if actual_checksum != expected_checksum:
        raise ServoProtocolError(
            f"checksum mismatch: got 0x{actual_checksum:02X}, expected 0x{expected_checksum:02X}"
        )

    if length == 2:
        return ServoResponse(
            servo_id=servo_id,
            length=length,
            status=packet[4],
            checksum=actual_checksum,
        )

    if length < 3:
        raise ServoProtocolError("full response length must be at least 3")
    return ServoResponse(
        servo_id=servo_id,
        length=length,
        command=packet[4],
        address=packet[5],
        params=packet[6:-1],
        checksum=actual_checksum,
    )


def build_v4_packet(
    servo_id: int,
    command: int,
    address: Optional[int] = None,
    params: Union[bytes, bytearray, Sequence[int]] = b"",
) -> bytes:
    """Build a Desheng V4.x packet.

    This format is visible in the vendor V4.x tool:
    ``FF FF 01 04 02 41 02 B5`` reads two bytes from address 0x41.
    """

    _check_u8(servo_id, "servo_id")
    _check_u8(command, "command")
    param_bytes = bytes(params)

    body = bytearray([servo_id])
    if address is None:
        body.append(1 + 1)
        body.append(command)
    else:
        _check_u8(address, "address")
        body.append(1 + 1 + 1 + len(param_bytes))
        body.append(command)
        body.append(address)
        body.extend(param_bytes)

    body.append(checksum(body))
    return V4_SEND_HEADER + bytes(body)


def parse_v4_response(packet: bytes) -> ServoResponse:
    """Parse a Desheng V4.x response.

    V4 responses use ``FF F5`` and return ``ID LEN STATUS DATA... CHECKSUM``.
    Unlike V5 full read responses, they do not include command/address echo.
    """

    if not packet.startswith(V4_REPLY_HEADER):
        raise ServoProtocolError("response does not start with FF F5")
    if len(packet) < 6:
        raise ServoProtocolError("response is too short")

    servo_id = packet[2]
    length = packet[3]
    expected_len = 2 + 1 + 1 + (length - 1) + 1
    if length < 2:
        raise ServoProtocolError("invalid response length")
    if len(packet) != expected_len:
        raise ServoProtocolError(f"response length mismatch: got {len(packet)}, expected {expected_len}")

    expected_checksum = checksum(packet[2:-1])
    actual_checksum = packet[-1]
    if actual_checksum != expected_checksum:
        raise ServoProtocolError(
            f"checksum mismatch: got 0x{actual_checksum:02X}, expected 0x{expected_checksum:02X}"
        )

    return ServoResponse(
        servo_id=servo_id,
        length=length,
        status=packet[4],
        params=packet[5:-1],
        checksum=actual_checksum,
    )


def pack_i8(value: int) -> bytes:
    return struct.pack("<b", value)


def pack_u8(value: int) -> bytes:
    return struct.pack("<B", value)


def pack_i16(value: int) -> bytes:
    return struct.pack("<h", value)


def pack_u16(value: int) -> bytes:
    return struct.pack("<H", value)


def pack_i32(value: int) -> bytes:
    return struct.pack("<i", value)


def pack_u32(value: int) -> bytes:
    return struct.pack("<I", value)


def unpack_i8(data: bytes) -> int:
    return struct.unpack("<b", data)[0]


def unpack_u8(data: bytes) -> int:
    return struct.unpack("<B", data)[0]


def unpack_i16(data: bytes) -> int:
    return struct.unpack("<h", data)[0]


def unpack_u16(data: bytes) -> int:
    return struct.unpack("<H", data)[0]


def unpack_i32(data: bytes) -> int:
    return struct.unpack("<i", data)[0]


def unpack_u32(data: bytes) -> int:
    return struct.unpack("<I", data)[0]


def pack_v4_i16(value: int) -> bytes:
    return struct.pack(">h", value)


def pack_v4_u16(value: int) -> bytes:
    return struct.pack(">H", value)


def unpack_v4_i16(data: bytes) -> int:
    return struct.unpack(">h", data)[0]


def unpack_v4_u16(data: bytes) -> int:
    return struct.unpack(">H", data)[0]


def degrees_to_tenths(angle_deg: float) -> int:
    return int(round(angle_deg * 10.0))


def tenths_to_degrees(value: int) -> float:
    return value / 10.0


def clamp_signal(value: int, minimum: int = DEFAULT_SIGNAL_MIN, maximum: int = DEFAULT_SIGNAL_MAX) -> int:
    if minimum > maximum:
        raise ValueError("minimum signal cannot be greater than maximum signal")
    if not minimum <= value <= maximum:
        raise ValueError(f"signal must be in range {minimum}..{maximum}")
    return value


class DeshengServoBus:
    """High-level bus driver for Desheng serial bus servos."""

    def __init__(
        self,
        port: str,
        baudrate: int = 115200,
        timeout: float = 0.08,
        write_timeout: float = 0.2,
    ) -> None:
        if serial is None:
            raise RuntimeError("pyserial is required. Install it with: python3 -m pip install pyserial")
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.write_timeout = write_timeout
        self.serial = serial.Serial(
            port=port,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=timeout,
            write_timeout=write_timeout,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
        )
        # Some USB CDC adapters assert modem-control pins on open. Keep them
        # inactive because servo buses only need TX/RX/GND and these pins may
        # be repurposed on small adapter boards.
        self.serial.setDTR(False)
        self.serial.setRTS(False)

    def close(self) -> None:
        self.serial.close()

    def __enter__(self) -> "DeshengServoBus":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def flush_input(self) -> None:
        self.serial.reset_input_buffer()

    def send(
        self,
        servo_id: int,
        command: int,
        address: Optional[int] = None,
        params: Union[bytes, bytearray, Sequence[int]] = b"",
    ) -> bytes:
        packet = build_packet(servo_id, command, address, params)
        self.serial.write(packet)
        self.serial.flush()
        return packet

    def read_response(self, timeout: Optional[float] = None) -> ServoResponse:
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        window = bytearray()

        while time.monotonic() < deadline:
            byte = self.serial.read(1)
            if not byte:
                continue
            window += byte

            # Keep only enough bytes to detect the response header.
            if len(window) > 2 and not bytes(window[-2:]).startswith(b"\xF9"):
                window = window[-2:]

            if len(window) < 2:
                continue
            if bytes(window[-2:]) != REPLY_HEADER:
                continue

            header = bytes(window[-2:])
            id_len = self.serial.read(2)
            if len(id_len) != 2:
                raise ServoTimeoutError("timeout while reading response ID/length")
            length = id_len[1]
            if length < 2:
                raise ServoProtocolError(f"invalid response length {length}")

            rest = self.serial.read((length - 1) + 1)
            if len(rest) != (length - 1) + 1:
                raise ServoTimeoutError("timeout while reading response body")
            return parse_response(header + id_len + rest)

        raise ServoTimeoutError("no response packet received")

    def transact(
        self,
        servo_id: int,
        command: int,
        address: Optional[int] = None,
        params: Union[bytes, bytearray, Sequence[int]] = b"",
        timeout: Optional[float] = None,
    ) -> ServoResponse:
        self.flush_input()
        self.send(servo_id, command, address, params)
        return self.read_response(timeout=timeout)

    def query(self, servo_id: int) -> ServoResponse:
        """Send command 0x01. The servo replies with a short status frame."""

        return self.transact(servo_id, CMD_QUERY, address=None)

    def read(self, servo_id: int, address: int, params: Union[bytes, bytearray, Sequence[int]] = b"") -> bytes:
        response = self.transact(servo_id, CMD_READ, address, params)
        if response.command != CMD_READ or response.address != address:
            raise ServoProtocolError("unexpected read response")
        return response.params

    def write(
        self,
        servo_id: int,
        address: int,
        params: Union[bytes, bytearray, Sequence[int]] = b"",
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        if expect_ack:
            return self.transact(servo_id, CMD_WRITE, address, params)
        self.flush_input()
        self.send(servo_id, CMD_WRITE, address, params)
        return None

    def sync_write(self, servo_id: int, address: int, params: Union[bytes, bytearray, Sequence[int]]) -> None:
        self.flush_input()
        self.send(servo_id, CMD_SYNC_WRITE, address, params)

    def sync_execute(self, servo_id: int = BROADCAST_ID) -> None:
        self.flush_input()
        self.send(servo_id, CMD_SYNC_EXECUTE, address=None)

    def multi_read(self, ids: Sequence[int], address: int, timeout_per_servo: Optional[float] = None) -> List[bytes]:
        params = bytes(_check_u8(servo_id, "servo_id") for servo_id in ids)
        self.flush_input()
        self.send(BROADCAST_ID, CMD_MULTI_READ, address, params)

        responses: List[bytes] = []
        for _servo_id in ids:
            response = self.read_response(timeout=timeout_per_servo)
            if response.command != CMD_READ and response.command != CMD_MULTI_READ:
                raise ServoProtocolError("unexpected multi-read response")
            responses.append(response.params)
        return responses

    def multi_write(self, address: int, items: Mapping[int, Union[bytes, bytearray, Sequence[int]]]) -> None:
        if address not in MULTI_WRITE_SUPPORTED_ADDRS:
            raise ValueError(f"address 0x{address:02X} is not supported by multi-write")
        if not items:
            return

        encoded: List[Tuple[int, bytes]] = [(servo_id, bytes(data)) for servo_id, data in items.items()]
        data_len = len(encoded[0][1])
        if any(len(data) != data_len for _, data in encoded):
            raise ValueError("all multi-write payloads must have the same byte length")
        if data_len > 255:
            raise ValueError("single-servo payload is too large")

        params = bytearray([data_len])
        for servo_id, data in encoded:
            params.append(_check_u8(servo_id, "servo_id"))
            params.extend(data)
        self.flush_input()
        self.send(BROADCAST_ID, CMD_MULTI_WRITE, address, params)

    def scan(self, first_id: int = 0, last_id: int = 250, timeout: float = 0.03) -> Dict[int, int]:
        """Return ``{id: status_byte}`` for IDs that answer a query.

        If multiple servos share an ID, their simultaneous replies can collide.
        A checksum error on an ID is therefore a useful clue that duplicates
        exist on the bus.
        """

        found: Dict[int, int] = {}
        for servo_id in range(first_id, last_id + 1):
            try:
                response = self.transact(servo_id, CMD_QUERY, timeout=timeout)
            except ServoTimeoutError:
                continue
            if response.status is None:
                continue
            found[servo_id] = response.status
        return found

    def read_id(self, servo_id: int) -> int:
        return unpack_u8(self.read(servo_id, ADDR_SERVO_ID))

    def set_id(self, old_id: int, new_id: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        return self.write(old_id, ADDR_SERVO_ID, pack_u8(new_id), expect_ack=expect_ack)

    def read_baudrate(self, servo_id: int) -> int:
        return unpack_u16(self.read(servo_id, ADDR_BAUDRATE)) * 100

    def set_baudrate(self, servo_id: int, baudrate: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        if baudrate % 100 != 0:
            raise ValueError("baudrate must be divisible by 100")
        return self.write(servo_id, ADDR_BAUDRATE, pack_u16(baudrate // 100), expect_ack=expect_ack)

    def set_torque(self, servo_id: int, mode: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        """Set torque switch: 0 release, 1 brake release, 2 lock at current position."""

        if mode not in (0, 1, 2):
            raise ValueError("torque mode must be 0, 1, or 2")
        return self.write(servo_id, ADDR_TORQUE_SWITCH, pack_u8(mode), expect_ack=expect_ack)

    def release(self, servo_id: int = BROADCAST_ID, brake: bool = False) -> None:
        self.set_torque(servo_id, 1 if brake else 0)

    def lock(self, servo_id: int = BROADCAST_ID) -> None:
        self.set_torque(servo_id, 2)

    def set_mode(self, servo_id: int, mode: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        """Set control mode: 0 auto, 1 servo mode, 2 motor mode."""

        if mode not in (0, 1, 2):
            raise ValueError("mode must be 0, 1, or 2")
        return self.write(servo_id, ADDR_MODE, pack_u8(mode), expect_ack=expect_ack)

    def move_time(
        self,
        servo_id: int,
        angle_deg: float,
        duration_ms: Optional[int] = None,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        params = bytearray(pack_i16(degrees_to_tenths(angle_deg)))
        if duration_ms is not None:
            params += pack_u16(duration_ms)
        return self.write(servo_id, ADDR_SERVO_TIME_CONTROL, params, expect_ack=expect_ack)

    def move_signal_time(
        self,
        servo_id: int,
        signal: int,
        duration_ms: Optional[int] = None,
        signal_min: int = DEFAULT_SIGNAL_MIN,
        signal_max: int = DEFAULT_SIGNAL_MAX,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        """Move using the raw position signal value.

        Some Desheng servos are configured by the vendor with raw target values
        instead of human-facing degree units. This helper keeps the protocol
        payload identical to ``move_time`` but validates against the user's
        configured signal range first.
        """

        params = bytearray(pack_i16(clamp_signal(signal, signal_min, signal_max)))
        if duration_ms is not None:
            params += pack_u16(duration_ms)
        return self.write(servo_id, ADDR_SERVO_TIME_CONTROL, params, expect_ack=expect_ack)

    def move_speed(
        self,
        servo_id: int,
        angle_deg: float,
        speed_dps: Optional[int] = None,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        params = bytearray(pack_i16(degrees_to_tenths(angle_deg)))
        if speed_dps is not None:
            params += pack_u16(speed_dps)
        return self.write(servo_id, ADDR_SERVO_SPEED_CONTROL, params, expect_ack=expect_ack)

    def move_signal_speed(
        self,
        servo_id: int,
        signal: int,
        speed_dps: Optional[int] = None,
        signal_min: int = DEFAULT_SIGNAL_MIN,
        signal_max: int = DEFAULT_SIGNAL_MAX,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        params = bytearray(pack_i16(clamp_signal(signal, signal_min, signal_max)))
        if speed_dps is not None:
            params += pack_u16(speed_dps)
        return self.write(servo_id, ADDR_SERVO_SPEED_CONTROL, params, expect_ack=expect_ack)

    def move_advanced(
        self,
        servo_id: int,
        relative: bool,
        angle_deg: float,
        parameter_kind: str,
        parameter_value: int,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        kind_map = {"time": 0, "speed": 1, "torque": 2}
        if parameter_kind not in kind_map:
            raise ValueError("parameter_kind must be one of: time, speed, torque")
        control = (0x10 if relative else 0x00) | kind_map[parameter_kind]
        params = pack_u16(control) + pack_i16(degrees_to_tenths(angle_deg)) + pack_i16(parameter_value)
        return self.write(servo_id, ADDR_SERVO_ADVANCED_CONTROL, params, expect_ack=expect_ack)

    def move_interp68(self, servo_id: int, angle_deg: float, expect_ack: bool = False) -> Optional[ServoResponse]:
        return self.write(
            servo_id,
            ADDR_SERVO_INTERP_68,
            pack_i16(degrees_to_tenths(angle_deg)),
            expect_ack=expect_ack,
        )

    def move_signal_interp68(
        self,
        servo_id: int,
        signal: int,
        signal_min: int = DEFAULT_SIGNAL_MIN,
        signal_max: int = DEFAULT_SIGNAL_MAX,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        return self.write(
            servo_id,
            ADDR_SERVO_INTERP_68,
            pack_i16(clamp_signal(signal, signal_min, signal_max)),
            expect_ack=expect_ack,
        )

    def move_interp69(self, servo_id: int, angle_deg: float, expect_ack: bool = False) -> Optional[ServoResponse]:
        return self.write(
            servo_id,
            ADDR_SERVO_INTERP_69,
            pack_i16(degrees_to_tenths(angle_deg)),
            expect_ack=expect_ack,
        )

    def move_signal_interp69(
        self,
        servo_id: int,
        signal: int,
        signal_min: int = DEFAULT_SIGNAL_MIN,
        signal_max: int = DEFAULT_SIGNAL_MAX,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        return self.write(
            servo_id,
            ADDR_SERVO_INTERP_69,
            pack_i16(clamp_signal(signal, signal_min, signal_max)),
            expect_ack=expect_ack,
        )

    def motor_torque(self, servo_id: int, torque_pwm: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        return self.write(servo_id, ADDR_MOTOR_TORQUE_CONTROL, pack_i16(torque_pwm), expect_ack=expect_ack)

    def motor_speed(self, servo_id: int, speed_dps: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        return self.write(servo_id, ADDR_MOTOR_SPEED_CONTROL, pack_i16(speed_dps), expect_ack=expect_ack)

    def read_position(self, servo_id: int) -> float:
        return tenths_to_degrees(unpack_i32(self.read(servo_id, ADDR_POSITION)))

    def read_speed(self, servo_id: int) -> int:
        return unpack_i16(self.read(servo_id, ADDR_SPEED))

    def read_current_ma(self, servo_id: int) -> int:
        return unpack_i16(self.read(servo_id, ADDR_CURRENT))

    def read_pwm(self, servo_id: int) -> int:
        return unpack_i16(self.read(servo_id, ADDR_PWM))

    def read_temperature_c(self, servo_id: int) -> int:
        return unpack_i16(self.read(servo_id, ADDR_TEMPERATURE))

    def read_voltage_mv(self, servo_id: int) -> int:
        return unpack_i16(self.read(servo_id, ADDR_VOLTAGE))

    def multi_move_time(self, targets: Mapping[int, Tuple[float, Optional[int]]]) -> None:
        payloads: Dict[int, bytes] = {}
        include_time = any(duration is not None for _, duration in targets.values())
        for servo_id, (angle, duration) in targets.items():
            data = bytearray(pack_i16(degrees_to_tenths(angle)))
            if include_time:
                data += pack_u16(0 if duration is None else duration)
            payloads[servo_id] = bytes(data)
        self.multi_write(ADDR_SERVO_TIME_CONTROL, payloads)

    def multi_move_signal_time(
        self,
        targets: Mapping[int, Tuple[int, Optional[int]]],
        signal_min: int = DEFAULT_SIGNAL_MIN,
        signal_max: int = DEFAULT_SIGNAL_MAX,
    ) -> None:
        payloads: Dict[int, bytes] = {}
        include_time = any(duration is not None for _, duration in targets.values())
        for servo_id, (signal, duration) in targets.items():
            data = bytearray(pack_i16(clamp_signal(signal, signal_min, signal_max)))
            if include_time:
                data += pack_u16(0 if duration is None else duration)
            payloads[servo_id] = bytes(data)
        self.multi_write(ADDR_SERVO_TIME_CONTROL, payloads)

    def multi_move_speed(self, targets: Mapping[int, Tuple[float, Optional[int]]]) -> None:
        payloads: Dict[int, bytes] = {}
        include_speed = any(speed is not None for _, speed in targets.values())
        for servo_id, (angle, speed) in targets.items():
            data = bytearray(pack_i16(degrees_to_tenths(angle)))
            if include_speed:
                data += pack_u16(0 if speed is None else speed)
            payloads[servo_id] = bytes(data)
        self.multi_write(ADDR_SERVO_SPEED_CONTROL, payloads)

    def multi_move_signal_speed(
        self,
        targets: Mapping[int, Tuple[int, Optional[int]]],
        signal_min: int = DEFAULT_SIGNAL_MIN,
        signal_max: int = DEFAULT_SIGNAL_MAX,
    ) -> None:
        payloads: Dict[int, bytes] = {}
        include_speed = any(speed is not None for _, speed in targets.values())
        for servo_id, (signal, speed) in targets.items():
            data = bytearray(pack_i16(clamp_signal(signal, signal_min, signal_max)))
            if include_speed:
                data += pack_u16(0 if speed is None else speed)
            payloads[servo_id] = bytes(data)
        self.multi_write(ADDR_SERVO_SPEED_CONTROL, payloads)


class DeshengV4ServoBus(DeshengServoBus):
    """Driver variant for Desheng V4.x protocol.

    The V4.x vendor tool shows frames such as:
    ``FF FF 01 04 02 41 02 B5`` -> read 2 bytes at address 0x41, and
    ``FF F5 01 04 00 00 FB`` -> response with status 0 and two data bytes.
    """

    def send(
        self,
        servo_id: int,
        command: int,
        address: Optional[int] = None,
        params: Union[bytes, bytearray, Sequence[int]] = b"",
    ) -> bytes:
        packet = build_v4_packet(servo_id, command, address, params)
        self.serial.write(packet)
        self.serial.flush()
        return packet

    def read_response(self, timeout: Optional[float] = None) -> ServoResponse:
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        window = bytearray()

        while time.monotonic() < deadline:
            byte = self.serial.read(1)
            if not byte:
                continue
            window += byte

            if len(window) > 2 and not bytes(window[-2:]).startswith(b"\xFF"):
                window = window[-2:]

            if len(window) < 2:
                continue
            if bytes(window[-2:]) != V4_REPLY_HEADER:
                continue

            header = bytes(window[-2:])
            id_len = self.serial.read(2)
            if len(id_len) != 2:
                raise ServoTimeoutError("timeout while reading response ID/length")
            length = id_len[1]
            if length < 2:
                raise ServoProtocolError(f"invalid response length {length}")

            rest = self.serial.read((length - 1) + 1)
            if len(rest) != (length - 1) + 1:
                raise ServoTimeoutError("timeout while reading response body")
            return parse_v4_response(header + id_len + rest)

        raise ServoTimeoutError("no response packet received")

    def query(self, servo_id: int) -> ServoResponse:
        return self.transact(servo_id, CMD_QUERY, address=None)

    def probe(self, servo_id: int, timeout: Optional[float] = None) -> ServoResponse:
        return self.transact(servo_id, CMD_QUERY, address=None, timeout=timeout)

    def read(self, servo_id: int, address: int, length: Union[int, bytes, bytearray, Sequence[int]] = 1) -> bytes:
        if isinstance(length, int):
            if not 0 <= length <= 0xFF:
                raise ValueError("V4 read length must be in range 0..255")
            params = pack_u8(length)
        else:
            params = bytes(length)
        response = self.transact(servo_id, CMD_READ, address, params)
        return response.params

    def write(
        self,
        servo_id: int,
        address: int,
        params: Union[bytes, bytearray, Sequence[int]] = b"",
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        if expect_ack:
            return self.transact(servo_id, CMD_WRITE, address, params)
        self.flush_input()
        self.send(servo_id, CMD_WRITE, address, params)
        return None

    def sync_write(self, servo_id: int, address: int, params: Union[bytes, bytearray, Sequence[int]]) -> None:
        self.flush_input()
        self.send(servo_id, V4_CMD_REG_WRITE, address, params)

    def sync_execute(self, servo_id: int = BROADCAST_ID) -> None:
        self.flush_input()
        self.send(servo_id, V4_CMD_ACTION, address=None)

    def reset(self, servo_id: int = BROADCAST_ID) -> None:
        self.flush_input()
        self.send(servo_id, V4_CMD_RESET, address=None)

    def scan(self, first_id: int = 0, last_id: int = 250, timeout: float = 0.03) -> Dict[int, int]:
        found: Dict[int, int] = {}
        for servo_id in range(first_id, last_id + 1):
            try:
                response = self.probe(servo_id, timeout=timeout)
            except (ServoTimeoutError, ServoProtocolError):
                continue
            if response.status is None:
                continue
            found[servo_id] = response.status
        return found

    def raw_read(self, servo_id: int, address: int, length: int) -> bytes:
        return self.read(servo_id, address, length)

    def raw_write(
        self,
        servo_id: int,
        address: int,
        data: Union[bytes, bytearray, Sequence[int]],
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        return self.write(servo_id, address, data, expect_ack=expect_ack)

    def read_id(self, servo_id: int) -> int:
        return unpack_u8(self.read(servo_id, V4_ADDR_SERVO_ID, 1))

    def set_id(self, old_id: int, new_id: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        return self.write(old_id, V4_ADDR_SERVO_ID, pack_u8(new_id), expect_ack=expect_ack)

    def read_baudrate(self, servo_id: int) -> int:
        baud_code = unpack_u8(self.read(servo_id, V4_ADDR_BAUDRATE, 1))
        return {
            1: 9600,
            2: 38400,
            3: 57600,
            4: 76800,
            5: 115200,
            6: 128000,
            7: 250000,
            8: 500000,
            9: 1000000,
        }.get(baud_code, 0)

    def set_baudrate(self, servo_id: int, baudrate: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        baud_codes = {
            9600: 1,
            38400: 2,
            57600: 3,
            76800: 4,
            115200: 5,
            128000: 6,
            250000: 7,
            500000: 8,
            1000000: 9,
        }
        if baudrate not in baud_codes:
            raise ValueError("V4 baudrate must be one of: 9600, 38400, 57600, 76800, 115200, 128000, 250000, 500000, 1000000")
        return self.write(servo_id, V4_ADDR_BAUDRATE, pack_u8(baud_codes[baudrate]), expect_ack=expect_ack)

    def set_torque(self, servo_id: int, mode: int, expect_ack: bool = False) -> Optional[ServoResponse]:
        if mode not in (0, 1, 2):
            raise ValueError("torque mode must be 0, 1, or 2")
        return self.write(servo_id, V4_ADDR_TORQUE_SWITCH, pack_u8(0 if mode == 0 else 1), expect_ack=expect_ack)

    def move_signal_time(
        self,
        servo_id: int,
        signal: int,
        duration_ms: Optional[int] = None,
        signal_min: int = 0,
        signal_max: int = 4095,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        params = bytearray(pack_v4_u16(clamp_signal(signal, signal_min, signal_max)))
        if duration_ms is not None:
            if not 0 <= duration_ms <= 0xFFFF:
                raise ValueError("duration_ms must be in range 0..65535")
            params += pack_v4_u16(duration_ms)
        return self.write(servo_id, V4_ADDR_TARGET_POSITION, params, expect_ack=expect_ack)

    def move_time(
        self,
        servo_id: int,
        angle_deg: float,
        duration_ms: Optional[int] = None,
        expect_ack: bool = False,
    ) -> Optional[ServoResponse]:
        return self.move_signal_time(
            servo_id,
            degrees_to_tenths(angle_deg),
            duration_ms=duration_ms,
            signal_min=0,
            signal_max=4095,
            expect_ack=expect_ack,
        )

    def read_position(self, servo_id: int) -> int:
        return unpack_v4_u16(self.read(servo_id, V4_ADDR_CURRENT_POSITION, 2))

    def read_speed(self, servo_id: int) -> int:
        return unpack_v4_u16(self.read(servo_id, V4_ADDR_CURRENT_SPEED, 2))

    def read_current_ma(self, servo_id: int) -> int:
        return unpack_v4_u16(self.read(servo_id, V4_ADDR_CURRENT_CURRENT, 2))

    def read_voltage_mv(self, servo_id: int) -> int:
        return unpack_u8(self.read(servo_id, V4_ADDR_CURRENT_VOLTAGE, 1)) * 1000

    def read_temperature_c(self, servo_id: int) -> int:
        return unpack_u8(self.read(servo_id, V4_ADDR_CURRENT_TEMPERATURE, 1))

    def multi_write(self, address: int, items: Mapping[int, Union[bytes, bytearray, Sequence[int]]]) -> None:
        if address != V4_ADDR_TARGET_POSITION:
            raise ValueError("V4 sync write only supports address 0x2A")
        if not items:
            return

        encoded: List[Tuple[int, bytes]] = [(servo_id, bytes(data)) for servo_id, data in items.items()]
        data_len = len(encoded[0][1])
        if any(len(data) != data_len for _, data in encoded):
            raise ValueError("all sync-write payloads must have the same byte length")
        if data_len > 255:
            raise ValueError("single-servo payload is too large")

        params = bytearray([data_len])
        for servo_id, data in encoded:
            params.append(_check_u8(servo_id, "servo_id"))
            params.extend(data)
        self.flush_input()
        self.send(BROADCAST_ID, CMD_MULTI_WRITE, address, params)

    def multi_move_signal_time(
        self,
        targets: Mapping[int, Tuple[int, Optional[int]]],
        signal_min: int = 0,
        signal_max: int = 4095,
    ) -> None:
        payloads: Dict[int, bytes] = {}
        include_time = any(duration is not None for _, duration in targets.values())
        for servo_id, (signal, duration) in targets.items():
            data = bytearray(pack_v4_u16(clamp_signal(signal, signal_min, signal_max)))
            if include_time:
                if duration is not None and not 0 <= duration <= 0xFFFF:
                    raise ValueError("duration_ms must be in range 0..65535")
                data += pack_v4_u16(0 if duration is None else duration)
            payloads[servo_id] = bytes(data)
        self.multi_write(V4_ADDR_TARGET_POSITION, payloads)


def parse_id_list(value: str) -> List[int]:
    if not value.strip():
        return []
    return [int(part.strip(), 0) for part in value.split(",")]

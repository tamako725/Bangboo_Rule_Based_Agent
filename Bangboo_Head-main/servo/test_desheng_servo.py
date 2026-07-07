import pytest

from argparse import Namespace

from desheng_servo import (
    ADDR_SERVO_TIME_CONTROL,
    ADDR_TORQUE_SWITCH,
    BROADCAST_ID,
    CMD_MULTI_WRITE,
    CMD_QUERY,
    CMD_READ,
    CMD_WRITE,
    CMD_MULTI_WRITE,
    DeshengServoBus,
    V4_ADDR_TARGET_POSITION,
    V4_CMD_RESET,
    build_packet,
    checksum,
    clamp_signal,
    degrees_to_tenths,
    pack_i16,
    pack_u8,
    build_v4_packet,
    parse_v4_response,
    parse_response,
)
from servo_cli import CALIBRATED_SIGNAL_RANGES, resolve_signal_range, validate_calibrated_targets


def cli_args(protocol="v4", signal_min=None, signal_max=None):
    return Namespace(protocol=protocol, signal_min=signal_min, signal_max=signal_max)


def test_checksum_example_multi_write_torque():
    payload_without_checksum = bytes.fromhex("FE 0A 83 64 01 01 02 02 02 02 03")
    packet = build_packet(BROADCAST_ID, CMD_MULTI_WRITE, ADDR_TORQUE_SWITCH, bytes.fromhex("01 01 02 02 02 02 03"))
    assert packet == bytes.fromhex("F9 FF") + payload_without_checksum + bytes([checksum(payload_without_checksum)])
    assert packet[-1] == 0x03


def test_build_query_packet_has_no_address():
    packet = build_packet(0, CMD_QUERY)
    assert packet == bytes.fromhex("F9 FF 00 02 01 FC")


def test_build_read_and_write_packets():
    read_packet = build_packet(0, CMD_READ, 0x0F)
    assert read_packet == bytes.fromhex("F9 FF 00 03 02 0F EB")

    write_packet = build_packet(0, CMD_WRITE, 0x0F, pack_u8(1))
    assert write_packet == bytes.fromhex("F9 FF 00 04 03 0F 01 E8")


def test_parse_short_response():
    body = bytes([1, 2, 0x80])
    response = parse_response(bytes.fromhex("F9 F5") + body + bytes([checksum(body)]))
    assert response.servo_id == 1
    assert response.status == 0x80
    assert response.moving


def test_parse_full_read_response():
    body = bytes([1, 7, CMD_READ, 0x46]) + (1234).to_bytes(4, "little", signed=True)
    response = parse_response(bytes.fromhex("F9 F5") + body + bytes([checksum(body)]))
    assert response.servo_id == 1
    assert response.command == CMD_READ
    assert response.address == 0x46
    assert response.params == (1234).to_bytes(4, "little", signed=True)


def test_raw_signal_range():
    assert clamp_signal(96) == 96
    assert clamp_signal(4000) == 4000
    with pytest.raises(ValueError):
        clamp_signal(95)
    with pytest.raises(ValueError):
        clamp_signal(4001)


def test_cli_uses_marked_signal_ranges():
    assert CALIBRATED_SIGNAL_RANGES[0] == (96, 1500)
    assert CALIBRATED_SIGNAL_RANGES[1] == (96, 1600)
    assert CALIBRATED_SIGNAL_RANGES[2] == (96, 1600)
    assert CALIBRATED_SIGNAL_RANGES[3] == (96, 1500)
    assert resolve_signal_range(cli_args(), 0) == (96, 1500)
    assert resolve_signal_range(cli_args(), 1) == (96, 1600)
    assert resolve_signal_range(cli_args(), 2) == (96, 1600)
    assert resolve_signal_range(cli_args(), 3) == (96, 1500)
    assert resolve_signal_range(cli_args(), 4) == (0, 4095)


def test_cli_rejects_move4_value_outside_marked_range():
    validate_calibrated_targets(
        cli_args(),
        {0: (1500, None), 1: (1600, None), 2: (1600, None), 3: (1500, None), 4: (3000, None)},
    )
    with pytest.raises(ValueError, match=r"ID 0.*96..1500"):
        validate_calibrated_targets(cli_args(), {0: (1501, None)})
    with pytest.raises(ValueError, match=r"ID 1.*96..1600"):
        validate_calibrated_targets(cli_args(), {1: (1601, None)})
    with pytest.raises(ValueError, match=r"ID 2.*96..1600"):
        validate_calibrated_targets(cli_args(), {2: (1601, None)})
    with pytest.raises(ValueError, match=r"ID 3.*96..1500"):
        validate_calibrated_targets(cli_args(), {3: (1501, None)})


def test_degree_conversion():
    assert degrees_to_tenths(12.34) == 123
    assert pack_i16(degrees_to_tenths(-15.0)) == bytes.fromhex("6A FF")


def test_v4_frame_from_vendor_tool_screenshot():
    packet = build_v4_packet(1, CMD_READ, 0x41, bytes([0x02]))
    assert packet == bytes.fromhex("FF FF 01 04 02 41 02 B5")


def test_v4_position_write_frame_from_vendor_tool_log():
    packet = build_v4_packet(1, CMD_WRITE, V4_ADDR_TARGET_POSITION, bytes.fromhex("00 08 00 00"))
    assert packet == bytes.fromhex("FF FF 01 07 03 2A 00 08 00 00 C2")


def test_v4_broadcast_reset_frame_from_vendor_tool_log():
    packet = build_v4_packet(BROADCAST_ID, V4_CMD_RESET)
    assert packet == bytes.fromhex("FF FF FE 02 06 F9")


def test_v4_sync_write_frame_from_manual():
    params = bytes.fromhex("04 01 07 D0 03 E8 03 07 D0 03 E8")
    packet = build_v4_packet(BROADCAST_ID, CMD_MULTI_WRITE, V4_ADDR_TARGET_POSITION, params)
    assert packet == bytes.fromhex("FF FF FE 0E 83 2A 04 01 07 D0 03 E8 03 07 D0 03 E8 BA")


def test_parse_v4_response_from_vendor_tool_screenshot():
    response = parse_v4_response(bytes.fromhex("FF F5 01 04 00 00 00 FA"))
    assert response.servo_id == 1
    assert response.status == 0
    assert response.params == bytes.fromhex("00 00")

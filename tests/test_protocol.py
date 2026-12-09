"""协议层单测：不需要真实硬件，纯验证字节拼装是否正确。

运行：
    pytest tests/ -v
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import protocol as p  # noqa: E402


# ---------------------------------------------------------------- 基础常量


def test_prefix_is_crt():
    assert p.CMD_PREFIX == b"CRT\x00\x00"
    assert p.CMD_PREFIX.hex() == "4352540000"


def test_packet_size():
    assert p.PACKET_SIZE == 512


# ---------------------------------------------------------------- 命令包


def test_brightness_layout():
    data = p.brightness(0x19)
    # 5 字节命令头 + 512 字节负载
    assert len(data) == 5 + 512
    assert data[:5] == p.CMD_PREFIX
    assert data[5:10] == b"LIG\x00\x00"
    assert data[10] == 0x19
    # 其余补齐为 0
    assert data[11:] == b"\x00" * (512 - 6)


def test_brightness_range():
    assert p.brightness(0) is not None
    assert p.brightness(100) is not None
    with pytest.raises(ValueError):
        p.brightness(101)
    with pytest.raises(ValueError):
        p.brightness(-1)


def test_wake_layout():
    data = p.wake()
    assert len(data) == 5 + 512
    assert data[5:10] == b"DIS\x00\x00"


def test_refresh_layout():
    data = p.refresh()
    assert data[5:10] == b"STP\x00\x00"


def test_clear_all_layout():
    data = p.clear()
    assert data[5:11] == b"CLE\x00\x00\x00"
    assert data[11] == 0xFF


def test_clear_single_key():
    data = p.clear(target=3)
    assert data[11] == 3


def test_image_header_layout():
    data = p.image_header(payload_len=4000, key_id=2)
    assert len(data) == 5 + 512
    assert data[5:8] == b"BAT"
    # 长度 4 字节大端：4000 = 0x00000FA0
    assert data[8:12] == b"\x00\x00\x0F\xA0"
    assert data[12] == 2


def test_image_header_accepts_large_length():
    data = p.image_header(payload_len=1_152_000, key_id=0)
    assert data[8:12] == (1_152_000).to_bytes(4, "big")


def test_boot_logo_header():
    data = p.boot_logo_header()
    assert data[5:13] == b"LOG\x00\x11\x94\x00\x01"


# ---------------------------------------------------------------- 分包


def test_chunks_exact_multiple():
    payload = bytes(range(256)) * 4  # 1024 字节
    parts = p.chunks(payload)
    assert len(parts) == 2
    assert all(len(x) == p.PACKET_SIZE for x in parts)
    assert b"".join(parts) == payload


def test_chunks_pads_last():
    payload = b"\xAA" * 100
    parts = p.chunks(payload)
    assert len(parts) == 1
    assert len(parts[0]) == p.PACKET_SIZE
    assert parts[0][:100] == payload
    assert parts[0][100:] == b"\x00" * (p.PACKET_SIZE - 100)


def test_chunks_empty():
    assert p.chunks(b"") == []


def test_chunks_reassembles():
    payload = os.urandom(3000)
    joined = b"".join(p.chunks(payload))
    assert joined[:3000] == payload
    assert len(joined) % p.PACKET_SIZE == 0


# ---------------------------------------------------------------- 输入解析


def _report(index: int, state: int, size: int = 512) -> bytes:
    buf = bytearray(size)
    buf[p.OFFSET_KEY_INDEX] = index
    buf[p.OFFSET_KEY_STATE] = state
    return bytes(buf)


def test_parse_press():
    ev = p.parse_input(_report(0x0B, 1))
    assert ev is not None
    assert ev.raw_index == 0x0B
    assert ev.pressed is True


def test_parse_release():
    ev = p.parse_input(_report(0x0B, 0))
    assert ev is not None
    assert ev.pressed is False


def test_parse_all_zero_ignored():
    assert p.parse_input(bytes(512)) is None


def test_parse_short_report_ignored():
    assert p.parse_input(b"\x00" * 5) is None


def test_parse_293_mapping_known_value():
    # 293 的映射表里 0x01 -> 0x0B
    ev = p.parse_input(_report(0x01, 1))
    assert ev is not None
    assert ev.logical_key == 0x0B


def test_parse_293_mapping_unknown_value():
    # 0x7F 不在 293 映射表里，N4 上应自行建表
    ev = p.parse_input(_report(0x7F, 1))
    assert ev is not None
    assert ev.logical_key is None


# ---------------------------------------------------------------- 调试工具


def test_to_hex_truncates():
    text = p.to_hex(b"\x01\x02\x03", limit=2)
    assert text.startswith("01 02")
    assert "+1B" in text


def test_size_be():
    assert p.size_be(0x1234) == b"\x00\x00\x12\x34"
    assert p.size_be(0xFF, 1) == b"\xFF"


# ---------------------------------------------------------------- N4 实测映射与命令


def test_n4_image_constants():
    assert p.IMAGE_PACKET_SIZE == 1024
    assert p.KEY_IMAGE_SIZE == 112
    assert (p.STRIP_IMAGE_WIDTH, p.STRIP_IMAGE_HEIGHT) == (176, 112)


def test_n4_key_to_image_slot():
    # 上排 1..5 -> 硬件槽位 11..15；下排 6..10 -> 硬件槽位 6..10
    assert [p.key_to_image_slot(k) for k in range(1, 6)] == [11, 12, 13, 14, 15]
    assert [p.key_to_image_slot(k) for k in range(6, 11)] == [6, 7, 8, 9, 10]
    for bad in (0, 11, -1):
        with pytest.raises(ValueError):
            p.key_to_image_slot(bad)


def test_n4_strip_to_image_slot():
    assert [p.strip_to_image_slot(s) for s in range(1, 5)] == [1, 2, 3, 4]
    for bad in (0, 5):
        with pytest.raises(ValueError):
            p.strip_to_image_slot(bad)


def test_keep_alive_and_disconnect_layout():
    ka = p.keep_alive()
    assert len(ka) == 5 + 512
    assert ka[:5] == p.CMD_PREFIX
    assert ka[5:12] == b"CONNECT"

    dc = p.disconnect()
    assert dc[:5] == p.CMD_PREFIX
    assert dc[5:12] == b"CLE\x00\x00DC"

    sl = p.sleep_cmd()
    assert sl[:5] == p.CMD_PREFIX
    assert sl[5:8] == b"HAN"


def test_chunks_1024_for_n4():
    payload = b"\x55" * 1500
    parts = p.chunks(payload, size=p.IMAGE_PACKET_SIZE)
    assert len(parts) == 2
    assert all(len(x) == 1024 for x in parts)
    assert parts[0] == b"\x55" * 1024
    assert parts[1][:476] == b"\x55" * 476
    assert parts[1][476:] == b"\x00" * (1024 - 476)


def test_encode_key_and_strip_jpeg():
    from PIL import Image

    img = Image.new("RGB", (64, 64), (200, 50, 30))
    key_jpg = p.encode_key_image(img)
    strip_jpg = p.encode_strip_image(img)
    assert key_jpg[:2] == b"\xFF\xD8"
    assert strip_jpg[:2] == b"\xFF\xD8"
    import io
    assert Image.open(io.BytesIO(key_jpg)).size == (112, 112)
    assert Image.open(io.BytesIO(strip_jpg)).size == (176, 112)

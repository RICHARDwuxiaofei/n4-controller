"""MBox-N4 / Stream Dock 协议层（纯计算，不依赖硬件）。

协议定义综合自官方 `MiraboxSpace/StreamDock-Device-SDK`（StreamDockN4）、
开源驱动 `4ndv/mirajazz` + `ambiso/opendeck-akp05`，并已在本机 MBox-N4
(`6602:1001`) 上完整实测验证（输入 + 10 按键图 + 4 分区条屏图）。

语义说明见 docs/02-protocol.md。

设计原则：
- 本模块只做"字节怎么拼"与"报文怎么解"，不做任何 IO，方便离线单测。
- 真正的设备读写放在 src/device.py。
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------- 常量

#: 每条命令的 5 字节固定头，ASCII "CRT" + 两个 0
CMD_PREFIX: bytes = b"CRT\x00\x00"

#: 旧款协议（293 / v1）的默认单包长度；命令负载仍兼容补齐到 512 字节。
PACKET_SIZE: int = 512

#: N4（protocol v3）图像数据分包长度：每帧 1B report_id + 1024B payload = 1025B。
IMAGE_PACKET_SIZE: int = 1024

# ---- 以下三个常量来自官方 SDK 的 set_report_size(513, 1025, 0)，已在本机实测确认 ----
#
#: 设备输出报告总长（含 1 字节 report ID），即每帧必须凑满 1025 字节
OUTPUT_REPORT_SIZE: int = 1025
#: 设备输入报告总长（含 1 字节 report ID）
INPUT_REPORT_SIZE: int = 513
#: 输出报告首字节的 report ID
REPORT_ID: int = 0
#
# 帧布局：[0]=report ID(0)  [1..] = 命令/图像数据  [剩余补 0]，总长 1025

#: 清屏命令里表示"整屏"的特殊值
CLEAR_ALL: int = 0xFF

#: N4 按键图像尺寸（112×112 JPEG，旋转 180°，本机实测确认）
KEY_IMAGE_SIZE: int = 112
KEY_IMAGE_WIDTH: int = 112
KEY_IMAGE_HEIGHT: int = 112

#: N4 底部触摸条 4 个副屏槽位单格尺寸（176×112 JPEG，旋转 180°，本机实测确认）
STRIP_IMAGE_WIDTH: int = 176
STRIP_IMAGE_HEIGHT: int = 112
# Exact 6602:1001 N4 verified by owner: a single BAT image at slot 1
# reaches the gaps as well. This is an ordinary volatile image, never LOG.
FULL_STRIP_WIDTH: int = 800
FULL_STRIP_JPEG_LIMIT: int = 9000

#: N4 逻辑键位（1..10 = 上排1..5、下排1..5）到硬件图像槽位（BAT/CLE 的 key_id）的映射。
#: 实测与官方 StreamDockN4._IMAGE_KEY_MAP 完全一致：
#:   - 硬件槽位 1..4   = 底部条屏从左到右 4 格（176×112 JPEG）
#:   - 硬件槽位 5      = 未使用
#:   - 硬件槽位 6..10  = 下排 5 个按键，从左到右（112×112 JPEG）
#:   - 硬件槽位 11..15 = 上排 5 个按键，从左到右（112×112 JPEG）
KEY_TO_IMAGE_SLOT: dict[int, int] = {
    1: 11, 2: 12, 3: 13, 4: 14, 5: 15,   # 上排 1~5
    6: 6,  7: 7,  8: 8,  9: 9,  10: 10,  # 下排 1~5
}

#: N4 底部条屏分区（1..4，从左到右）到硬件图像槽位（BAT/CLE 的 key_id）的映射。
STRIP_TO_IMAGE_SLOT: dict[int, int] = {
    1: 1, 2: 2, 3: 3, 4: 4,
}

#: 开机图默认分辨率（N4 官方 SDK 定义：800×480 JPEG，旋转 180°）
BOOT_LOGO_WIDTH: int = 800
BOOT_LOGO_HEIGHT: int = 480

#: 293 型号（15 键）的索引映射，**N4 不适用**，仅作参考与格式说明。
#: 键 = 报文里的原始索引，值 = 逻辑键号。
KEY_MAP_293: dict[int, int] = {
    0x01: 0x0B, 0x02: 0x0C, 0x03: 0x0D, 0x04: 0x0E, 0x05: 0x0F,
    0x06: 0x06, 0x07: 0x07, 0x08: 0x08, 0x09: 0x09, 0x0A: 0x0A,
    0x0B: 0x01, 0x0C: 0x02, 0x0D: 0x03, 0x0E: 0x04, 0x0F: 0x05,
}

#: 输入报文里各字段的偏移
OFFSET_KEY_INDEX: int = 9
OFFSET_KEY_STATE: int = 10

#: 所有输入报文的固定 9 字节头（ASCII "ACK" + 00 00 + "OK" + 00 00）。
#: 实测每条上报报文都以它开头，后面才是事件码。
INPUT_HEADER: bytes = b"ACK\x00\x00OK\x00\x00"

# ---------------------------------------------------------------- N4 实测事件码
#
# 以下码表是在本机 MBox-N4 上逐一按键采集得到的，与官方 SDK 里 N4 Pro 的
# decode_input_event() 完全一致，可以放心使用。

#: 上排 5 个键，物理位置从左到右
KEY_TOP: dict[int, str] = {
    0x01: "上排1", 0x02: "上排2", 0x03: "上排3", 0x04: "上排4", 0x05: "上排5",
}

#: 下排 5 个键，物理位置从左到右
KEY_BOTTOM: dict[int, str] = {
    0x06: "下排1", 0x07: "下排2", 0x08: "下排3", 0x09: "下排4", 0x0A: "下排5",
}

#: 旋钮旋转：键 = 事件码，值 = (旋钮号 1~4, 方向 +1 顺时针 / -1 逆时针)
KNOB_ROTATE: dict[int, tuple[int, int]] = {
    0xA0: (1, -1), 0xA1: (1, +1),
    0x50: (2, -1), 0x51: (2, +1),
    0x90: (3, -1), 0x91: (3, +1),
    0x70: (4, -1), 0x71: (4, +1),
}

#: 旋钮按下
KNOB_PRESS: dict[int, int] = {
    0x37: 1, 0x35: 2, 0x33: 3, 0x36: 4,
}

#: 触摸条左右滑动
SWIPE_LEFT: int = 0x38
SWIPE_RIGHT: int = 0x39

#: 触摸条点按。实测点一下上报 0x41；推断 0x40~0x43 是触摸条切成的 4 个区，
#: 与 N4 Pro 的 4 个副屏键同码（见 docs/05 待验证项）。
TOUCH_TAP_ZONES: dict[int, int] = {0x40: 1, 0x41: 2, 0x42: 3, 0x43: 4}


# ---------------------------------------------------------------- 工具


def size_be(value: int, width: int = 4) -> bytes:
    """把整数按大端编码成定长字节。"""
    return value.to_bytes(width, "big")


def to_hex(data: bytes, limit: int = 64) -> str:
    """调试用：把字节序列格式化成十六进制字符串。"""
    shown = data[:limit]
    text = " ".join(f"{b:02X}" for b in shown)
    if len(data) > limit:
        text += f" ... (+{len(data) - limit}B)"
    return text


def frame(payload: bytes, report_id: int = REPORT_ID, size: int = OUTPUT_REPORT_SIZE) -> bytes:
    """把一段数据封装成一帧完整的输出报告。

    布局：``[report_id][payload][0 填充]``，总长固定 ``size``（1025）。

    这是**必须**的一步。hidapi 在 Windows 上把首字节当作 report ID，
    直接写 "CRT..." 会让 'C'(0x43) 被当成 report ID，设备收不到命令。
    """
    if size < 1 + len(payload):
        raise ValueError(f"负载 {len(payload)}B 超过单帧容量 {size - 1}B")
    body = payload + b"\x00" * (size - 1 - len(payload))
    return bytes([report_id & 0xFF]) + body


def handshake() -> bytes:
    """HAN：把设备从「品牌图 / 断开」模式切到可接受命令的控制模式。

    1 字节 report ID(0) + ASCII "HAN" + 全部补 0，共 1025 字节。
    必须在 open 之后、任何显示命令之前发送，否则所有写入都会返回成功但屏幕不动。
    """
    return frame(b"HAN")


def keep_alive() -> bytes:
    """CONNECT：保活心跳包（CRT\\0\\0CONNECT）。建议每 10 秒发送一次。"""
    return _finalize(b"CONNECT")


def disconnect() -> bytes:
    """CLE DC：通知设备断开连接，准备切回品牌图/待机态。"""
    return _finalize(b"CLE\x00\x00DC")


def sleep_cmd() -> bytes:
    """CRT\\0\\0HAN：让设备进入休眠/待机状态（注意与裸 HAN 握手区分）。"""
    return _finalize(b"HAN")


def key_to_image_slot(key: int) -> int:
    """把按键编号（1..10 = 上排1..5、下排1..5，与输入事件码 0x01..0x0A 同号）
    转换成 BAT/CLE 命令需要的硬件图像槽位（上排 11..15，下排 6..10）。
    """
    if key not in KEY_TO_IMAGE_SLOT:
        raise ValueError(f"无效的 N4 按键编号 {key}，有效范围为 1..10")
    return KEY_TO_IMAGE_SLOT[key]


def strip_to_image_slot(slot: int) -> int:
    """把底部条屏分区编号（1..4，从左到右）转换成硬件图像槽位（1..4）。"""
    if slot not in STRIP_TO_IMAGE_SLOT:
        raise ValueError(f"无效的 N4 条屏分区编号 {slot}，有效范围为 1..4")
    return STRIP_TO_IMAGE_SLOT[slot]


def _finalize(payload: bytes, with_prefix: bool = True) -> bytes:
    """把命令负载补齐到 PACKET_SIZE，并按需在前面拼上命令头。

    注意：原始实现是"命令头 5B + 负载补齐 512B"，图像数据包则是不带头的裸 512B。
    返回的是**未加 report ID 的负载**，真正写入前还要过一遍 :func:`frame`。
    """
    if len(payload) > PACKET_SIZE:
        raise ValueError(
            f"命令负载 {len(payload)} 字节超过单包上限 {PACKET_SIZE}，应改用数据分包发送"
        )
    padded = payload + b"\x00" * (PACKET_SIZE - len(payload))
    return (CMD_PREFIX + padded) if with_prefix else padded


# ---------------------------------------------------------------- 命令构造


def brightness(value: int) -> bytes:
    """LIG：设置屏幕亮度。

    :param value: 0~100
    """
    if not 0 <= value <= 100:
        raise ValueError("亮度必须在 0~100 之间")
    return _finalize(b"LIG\x00\x00" + bytes([value]))


def wake() -> bytes:
    """DIS：唤醒屏幕。"""
    return _finalize(b"DIS\x00\x00")


def clear(target: int = CLEAR_ALL) -> bytes:
    """CLE：清屏。

    :param target: CLEAR_ALL(0xFF) 清整屏；其他值表示只清某一个键
    """
    return _finalize(b"CLE\x00\x00\x00" + bytes([target & 0xFF]))


def refresh() -> bytes:
    """STP：把写入的帧提交到屏幕。任何图像变更后都要发。"""
    return _finalize(b"STP\x00\x00")


def image_header(payload_len: int, key_id: int) -> bytes:
    """BAT：声明即将发送按键图像的长度与目标键位。

    之后必须紧跟 ``chunks(jpeg_bytes)`` 的数据包，最后发 ``refresh()``。
    """
    if not 0 <= payload_len <= 0xFFFFFFFF:
        raise ValueError("图像长度超出 4 字节范围")
    return _finalize(b"BAT" + size_be(payload_len, 4) + bytes([key_id & 0xFF]))


def boot_logo_header() -> bytes:
    """LOG：进入开机图模式。之后发送裸 BGR 数据，最后 refresh()。

    其中 ``00 11 94 00 01`` 是固定的魔术字节，含义未知但不可改。
    """
    return _finalize(b"LOG\x00\x11\x94\x00\x01")


def chunks(data: bytes, size: int = PACKET_SIZE) -> list[bytes]:
    """把图像数据按 PACKET_SIZE 切片，最后一包补 0 到满长。"""
    if size <= 0:
        raise ValueError("size 必须为正数")
    out: list[bytes] = []
    for offset in range(0, len(data), size):
        piece = data[offset: offset + size]
        if len(piece) < size:
            piece += b"\x00" * (size - len(piece))
        out.append(piece)
    return out


# ---------------------------------------------------------------- 输入解析


@dataclass(frozen=True)
class InputEvent:
    """一条输入报文解析结果。"""

    raw_index: int
    pressed: bool
    raw: bytes

    @property
    def kind(self) -> str:
        """事件类型：key / knob_rotate / knob_press / swipe / touch_tap / unknown。"""
        c = self.raw_index
        if c in KEY_TOP or c in KEY_BOTTOM:
            return "key"
        if c in KNOB_ROTATE:
            return "knob_rotate"
        if c in KNOB_PRESS:
            return "knob_press"
        if c in (SWIPE_LEFT, SWIPE_RIGHT):
            return "swipe"
        if c in TOUCH_TAP_ZONES:
            return "touch_tap"
        return "unknown"

    @property
    def position(self) -> str | None:
        """按键的物理位置名，如 "上排1"；非按键返回 None。"""
        return KEY_TOP.get(self.raw_index) or KEY_BOTTOM.get(self.raw_index)

    @property
    def knob(self) -> int | None:
        """涉及的旋钮号（1~4），旋转和按下都适用。"""
        if self.raw_index in KNOB_ROTATE:
            return KNOB_ROTATE[self.raw_index][0]
        return KNOB_PRESS.get(self.raw_index)

    @property
    def direction(self) -> int | None:
        """旋钮旋转方向：+1 顺时针，-1 逆时针；滑动时 +1 向右、-1 向左。"""
        if self.raw_index in KNOB_ROTATE:
            return KNOB_ROTATE[self.raw_index][1]
        if self.raw_index == SWIPE_RIGHT:
            return +1
        if self.raw_index == SWIPE_LEFT:
            return -1
        return None

    @property
    def logical_key(self) -> int | None:
        """按 293 的映射表翻译成逻辑键号（N4 请用 position/kind，不要用这个）。"""
        return KEY_MAP_293.get(self.raw_index)

    def __str__(self) -> str:
        kind = self.kind
        if kind == "key":
            return f"键 {self.position} (0x{self.raw_index:02X}) {'按下' if self.pressed else '松开'}"
        if kind == "knob_rotate":
            arrow = "顺时针" if self.direction == 1 else "逆时针"
            return f"旋钮 {self.knob} {arrow} (0x{self.raw_index:02X})"
        if kind == "knob_press":
            return f"旋钮 {self.knob} {'按下' if self.pressed else '松开'} (0x{self.raw_index:02X})"
        if kind == "swipe":
            return f"触摸条 {'右滑' if self.direction == 1 else '左滑'} (0x{self.raw_index:02X})"
        if kind == "touch_tap":
            return f"触摸条 点按 区域{TOUCH_TAP_ZONES[self.raw_index]} (0x{self.raw_index:02X})"
        return f"未知事件 0x{self.raw_index:02X} state={int(self.pressed)}"


def parse_input(data: bytes) -> InputEvent | None:
    """解析设备上报的 Input Report。

    实测报文格式（512 字节，report ID 已被 hidapi 去掉）::

        41 43 4B 00 00 4F 4B 00 00 <code> <state> 00 ...
        A  C  K        O  K              ↑事件码  ↑1按下/0松开

    返回 None 表示不是有效事件（长度不足或全零心跳）。
    """
    if len(data) <= OFFSET_KEY_STATE:
        return None
    index = data[OFFSET_KEY_INDEX]
    state = data[OFFSET_KEY_STATE]
    if index == 0 and state == 0:
        # 全零通常是心跳/占位报文
        return None
    return InputEvent(raw_index=index, pressed=bool(state), raw=bytes(data))


# ---------------------------------------------------------------- 图像编码（可选依赖 Pillow）


def encode_key_image(
    path_or_bytes,
    size: int | tuple[int, int] = KEY_IMAGE_SIZE,
    quality: int = 92,
) -> bytes:
    """把图片处理成设备要的按键图：缩放 → 旋转 180° → JPEG。

    支持传入单个边长 ``int``（如 112）或 ``(width, height)`` 元组（如条屏 176×112）。
    需要 Pillow。若未安装会抛 ImportError。
    """
    import io

    from PIL import Image

    if isinstance(path_or_bytes, Image.Image):
        img = path_or_bytes
    elif isinstance(path_or_bytes, (bytes, bytearray)):
        img = Image.open(io.BytesIO(bytes(path_or_bytes)))
    else:
        img = Image.open(path_or_bytes)

    dims = (size, size) if isinstance(size, int) else (int(size[0]), int(size[1]))
    img = img.convert("RGB").resize(dims, Image.LANCZOS).rotate(180)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def encode_strip_image(
    path_or_bytes,
    width: int = STRIP_IMAGE_WIDTH,
    height: int = STRIP_IMAGE_HEIGHT,
    quality: int = 92,
) -> bytes:
    """把图片处理成 N4 底部条屏单格图：缩放至 176×112 → 旋转 180° → JPEG。"""
    return encode_key_image(path_or_bytes, size=(width, height), quality=quality)


def encode_boot_logo(path_or_bytes, width: int = BOOT_LOGO_WIDTH, height: int = BOOT_LOGO_HEIGHT) -> bytes:
    """把图片处理成开机图：缩放 → 旋转 180° → 裸 BGR。

    注意这是未压缩的 RGB 数据，800×480 约 1.15MB，发送较慢。
    """
    import io

    from PIL import Image

    if isinstance(path_or_bytes, (bytes, bytearray)):
        img = Image.open(io.BytesIO(bytes(path_or_bytes)))
    else:
        img = Image.open(path_or_bytes)

    img = img.convert("RGB").resize((width, height), Image.LANCZOS).rotate(180)
    r, g, b = img.split()
    return Image.merge("RGB", (b, g, r)).tobytes()

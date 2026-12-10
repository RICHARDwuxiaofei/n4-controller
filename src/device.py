"""设备 IO 层：把 src/protocol.py 生成的字节写到真实的 MBox-N4 上。

依赖 hidapi（`pip install hidapi`，Python 里 import hid）。

使用前务必退出 StreamDock —— 该设备同一时间只允许一个进程独占打开。
"""

from __future__ import annotations

import time
from typing import Iterator

from . import protocol

DEFAULT_VID = 0x6602
DEFAULT_PID = 0x1001

# 实测（tools/hidcaps.py）：
#   MI_00  IN=513B  OUT=1025B  FEATURE=0B
# 报告长度包含 1 字节 report ID，所以实际载荷是 512 / 1024 / 0。
# 用 512 去读会因长度不匹配而永远拿不到数据——这是最初「收不到按键」的根因。
INPUT_REPORT_SIZE = 513
OUTPUT_PAYLOAD_SIZE = 1024


class DeviceBusyError(RuntimeError):
    """设备被其他进程占用（通常是 StreamDock 正在运行）。"""


class DeviceNotFoundError(RuntimeError):
    """没枚举到目标设备。"""


def _hid():
    """延迟导入 hidapi，给出友好的安装提示。"""
    try:
        import hid  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "缺少 hidapi。请先执行：pip install hidapi"
        ) from exc
    return hid


def enumerate_devices(vid: int = DEFAULT_VID, pid: int = DEFAULT_PID) -> list[dict]:
    """列出所有匹配 VID/PID 的 HID 接口。"""
    hid = _hid()
    return hid.enumerate(vid, pid)


def describe_devices(devices: list[dict]) -> str:
    """把枚举结果排版成可读文本，用于 probe 诊断。"""
    if not devices:
        return "（未找到设备）"
    lines = []
    for i, d in enumerate(devices):
        path = d.get("path")
        if isinstance(path, bytes):
            path = path.decode("utf-8", "replace")
        lines.append(
            f"  [{i}] interface={d.get('interface_number')} "
            f"usage_page=0x{d.get('usage_page', 0):04X} "
            f"usage=0x{d.get('usage', 0):04X} "
            f"product={d.get('product_string')!r}\n"
            f"      path={path}"
        )
    return "\n".join(lines)


def pick_control_interface(devices: list[dict]) -> dict:
    """从枚举结果里挑出控制通道（厂商自定义 HID 接口）。

    策略：优先 usage_page >= 0xFF00 的厂商自定义接口；
    否则退回 interface_number == 0。
    """
    if not devices:
        raise DeviceNotFoundError("没有可用的 HID 接口")

    for d in devices:
        if d.get("usage_page", 0) >= 0xFF00:
            return d

    for d in devices:
        if d.get("interface_number") == 0:
            return d

    return devices[0]


class StreamDock:
    """一台 MBox-N4 的控制句柄。"""

    def __init__(self, vid: int = DEFAULT_VID, pid: int = DEFAULT_PID, verbose: bool = True):
        self.vid = vid
        self.pid = pid
        self.verbose = verbose
        self._dev = None
        self._info: dict | None = None

    # ------------------------------------------------------------ 生命周期

    def open(self) -> "StreamDock":
        hid = _hid()
        devices = hid.enumerate(self.vid, self.pid)
        if not devices:
            raise DeviceNotFoundError(
                f"未找到 VID=0x{self.vid:04X} PID=0x{self.pid:04X} 的 HID 设备。\n"
                "请确认设备已插好，且没有被其他程序占用。"
            )

        if self.verbose:
            print(f"枚举到 {len(devices)} 个接口：")
            print(describe_devices(devices))

        target = pick_control_interface(devices)
        dev = hid.device()
        try:
            dev.open_path(target["path"])
        except (OSError, ValueError) as exc:
            raise DeviceBusyError(
                "打开设备失败。最常见原因是 StreamDock 正在运行并独占设备。\n"
                "请先完全退出 StreamDock（含托盘图标）再重试。\n"
                f"原始错误：{exc}"
            ) from exc

        dev.set_nonblocking(0)
        self._dev = dev
        self._info = target

        if self.verbose:
            print(
                f"已打开控制接口：interface={target.get('interface_number')} "
                f"usage_page=0x{target.get('usage_page', 0):04X}"
            )
        return self

    def close(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            finally:
                self._dev = None

    def __enter__(self) -> "StreamDock":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------ 底层读写

    def write(self, payload: bytes, report_id: int = protocol.REPORT_ID, raw: bool = False) -> int:
        """把命令负载封装成一帧 1025 字节并写入设备。

        :param report_id: 帧首字节的 report ID，默认 0（官方 SDK 用的值）
        :param raw: True 表示 payload 已经是完整帧，不再封装
        :return: 实际写入字节数，失败为 -1
        """
        if self._dev is None:
            raise RuntimeError("设备未打开")
        data = payload if raw else protocol.frame(payload, report_id)
        written = self._dev.write(list(data))
        if self.verbose:
            print(f"  write {len(data)}B → {written}")
        return written

    def handshake(self) -> int:
        """发送 HAN 握手，解除设备的「品牌图/断开」模式。

        必须在 open 之后、任何显示命令之前调用一次。
        """
        return self.write(protocol.handshake(), raw=True)

    def init(self, brightness: int = 60) -> None:
        """标准接管序列：握手 → 唤醒 → 亮度 → 清屏 → 刷新。"""
        self.handshake()
        self.wake()
        self.set_brightness(brightness)
        self.clear()
        self.refresh()

    def read(self, size: int = INPUT_REPORT_SIZE, timeout_ms: int = 1000) -> bytes:
        """读一个 Input Report。超时返回空 bytes。

        注意 size 默认 513（含 report ID），必须 >= 设备真实输入报文长度，
        否则 Windows 侧会因缓冲区过小而永远收不到数据。
        """
        if self._dev is None:
            raise RuntimeError("设备未打开")
        data = self._dev.read(size, timeout_ms)
        return bytes(data) if data else b""

    def listen(self, seconds: float = 30.0, timeout_ms: int = 200) -> Iterator[tuple[float, bytes]]:
        """持续读取输入报文，产出 ``(时间戳, 原始字节)``。"""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            data = self.read(INPUT_REPORT_SIZE, timeout_ms)
            if data:
                yield time.monotonic(), data

    # ------------------------------------------------------------ 高层命令

    def firmware_version(self) -> str:
        """读固件版本字符串。

        原始实现是 control transfer 0xA1/0x01/0x0100/0/512。
        hidapi 的 get_feature_report 不完全等价，读不到时请改用 pyusb。
        """
        if self._dev is None:
            raise RuntimeError("设备未打开")
        try:
            data = self._dev.get_feature_report(0x00, 512)
        except Exception as exc:  # noqa: BLE001 - hidapi 抛的异常类型不统一
            return f"<读取失败：{exc}>"
        if not data:
            return "<空响应>"
        return bytes(data).decode("utf-8", "ignore").strip("\x00").strip()

    def keep_alive(self) -> int:
        """发送 CONNECT 保活心跳（CRT\\0\\0CONNECT）。"""
        return self.write(protocol.keep_alive())

    def set_brightness(self, value: int) -> int:
        return self.write(protocol.brightness(value))

    def wake(self) -> int:
        return self.write(protocol.wake())

    def clear(self, target: int = protocol.CLEAR_ALL) -> int:
        """清屏或清单个硬件槽位。要清逻辑按键/条屏请优先用 clear_key / clear_strip。"""
        return self.write(protocol.clear(target))

    def clear_key(self, key: int, refresh: bool = True) -> None:
        """清空第 key 个逻辑按键（1..10 = 上排1..5、下排1..5）。"""
        slot = protocol.key_to_image_slot(key)
        self.write(protocol.clear(slot))
        if refresh:
            self.refresh()

    def clear_strip(self, slot: int, refresh: bool = True) -> None:
        """清空底部条屏第 slot 个分区（1..4，从左到右）。"""
        hw_slot = protocol.strip_to_image_slot(slot)
        self.write(protocol.clear(hw_slot))
        if refresh:
            self.refresh()

    def refresh(self) -> int:
        return self.write(protocol.refresh())

    def set_slot_image(
        self,
        hw_slot: int,
        image_bytes: bytes,
        chunk_size: int = protocol.IMAGE_PACKET_SIZE,
        chunk_delay: float = 0.0,
        refresh: bool = True,
    ) -> None:
        """底层接口：按硬件图像槽位下发图像数据。

        N4 硬件槽位对照（已真机验证）：
        - 1..4   : 底部条屏 4 分区（左→右），176×112 JPEG
        - 6..10  : 下排 5 个按键（左→右），112×112 JPEG
        - 11..15 : 上排 5 个按键（左→右），112×112 JPEG

        N4 使用 1024 字节分包（每帧 1B report ID + 1024B 数据）。
        """
        self.write(protocol.image_header(len(image_bytes), hw_slot))
        for chunk in protocol.chunks(image_bytes, size=chunk_size):
            self.write(chunk)
            if chunk_delay:
                time.sleep(chunk_delay)
        if refresh:
            self.refresh()

    def set_key_image(
        self,
        key: int,
        jpeg_bytes: bytes,
        chunk_delay: float = 0.0,
        refresh: bool = True,
    ) -> None:
        """设置第 key 个按键（1..10 = 上排1..5、下排1..5）的图像（112×112 JPEG，旋转 180°）。

        自动将逻辑键号 1..10 映射到硬件槽位（上排 11..15、下排 6..10），
        使用 1024 字节分包发送。批量刷多键时可传 ``refresh=False``，最后统一调 ``refresh()``。
        """
        hw_slot = protocol.key_to_image_slot(key)
        self.set_slot_image(hw_slot, jpeg_bytes, chunk_delay=chunk_delay, refresh=refresh)

    def set_strip_image(
        self,
        slot: int,
        jpeg_bytes: bytes,
        chunk_delay: float = 0.0,
        refresh: bool = True,
    ) -> None:
        """设置底部条屏第 slot 个分区（1..4，从左到右）的图像（176×112 JPEG，旋转 180°）。"""
        hw_slot = protocol.strip_to_image_slot(slot)
        self.set_slot_image(hw_slot, jpeg_bytes, chunk_delay=chunk_delay, refresh=refresh)

    def set_strip_banner(self, jpeg_bytes: bytes, refresh: bool = True) -> None:
        """Send a verified-size 800×112 JPEG to the volatile strip layer on regular N4."""
        if (self.vid, self.pid) != (DEFAULT_VID, DEFAULT_PID):
            raise ValueError("Full-width strip is verified only for MBox-N4 6602:1001")
        if not (4 <= len(jpeg_bytes) <= protocol.FULL_STRIP_JPEG_LIMIT
                and jpeg_bytes.startswith(b"\xff\xd8") and jpeg_bytes.endswith(b"\xff\xd9")):
            raise ValueError("Unusable N4 strip JPEG")
        for packet in (protocol.image_header(len(jpeg_bytes), 1), *protocol.chunks(
                jpeg_bytes, size=protocol.IMAGE_PACKET_SIZE)):
            if self.write(packet) != OUTPUT_PAYLOAD_SIZE + 1:
                raise OSError("Incomplete strip-image HID write")
        if refresh and self.refresh() != OUTPUT_PAYLOAD_SIZE + 1:
            raise OSError("Incomplete strip-image refresh")

    def set_boot_logo(self, bgr_bytes: bytes, chunk_delay: float = 0.0) -> None:
        """下发开机图（写入 ROM，谨慎调用，勿用于动态刷新）。"""
        self.write(protocol.boot_logo_header())
        for chunk in protocol.chunks(bgr_bytes, size=protocol.IMAGE_PACKET_SIZE):
            self.write(chunk)
            if chunk_delay:
                time.sleep(chunk_delay)
        self.refresh()

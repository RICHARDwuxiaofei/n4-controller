"""可玩 demo：给 10 个按键和 4 个条屏分区画图，按下/旋转/点按都有实时反馈。

用法：
    python tools/demo.py                  # 默认 112x112 JPEG（条屏 176x112），1024B 分包
    python tools/demo.py --brightness 80
    python tools/demo.py --listen 60      # 60 秒后自动退出，0 表示一直跑

按 Ctrl+C 退出（退出前会把所有键恢复成待机样式）。
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from src import device as dev_mod  # noqa: E402
from src import protocol  # noqa: E402

# ---------------------------------------------------------------- 样式

FONT_PATH = "C:/Windows/Fonts/arialbd.ttf"

BG_IDLE = (16, 18, 23)
FG_IDLE = (232, 236, 245)
LINE_IDLE = (52, 58, 72)

# 每个键按下时的强调色（左到右循环）
ACCENTS = [
    (255, 92, 60), (255, 152, 0), (255, 205, 40), (120, 220, 120), (60, 200, 200),
    (70, 150, 255), (130, 110, 255), (210, 100, 255), (255, 100, 170), (255, 60, 90),
]

STRIP_ACCENTS = [
    (255, 92, 60), (80, 200, 120), (70, 150, 255), (240, 190, 50),
]


def render_key(n: int, pressed: bool, size: int, fmt: str) -> bytes:
    """渲染第 n 个键（1~10：上排1~5、下排1~5）的图像，返回编码后的字节。"""
    accent = ACCENTS[(n - 1) % len(ACCENTS)]
    bg = accent if pressed else BG_IDLE

    img = Image.new("RGB", (size, size), bg)
    d = ImageDraw.Draw(img)

    # 圆角描边
    radius = max(6, int(size * 0.16))
    width = max(2, size // 36)
    outline = (255, 255, 255) if pressed else LINE_IDLE
    d.rounded_rectangle(
        [width, width, size - 1 - width, size - 1 - width],
        radius=radius, outline=outline, width=width,
    )

    # 数字：按下时更大
    scale = 0.62 if pressed else 0.48
    font = ImageFont.truetype(FONT_PATH, int(size * scale))
    text = str(n)
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(
        ((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]),
        text, font=font,
        fill=(18, 18, 18) if pressed else FG_IDLE,
    )

    # 按下时加一条底部色带，视觉更明显
    if pressed:
        band = max(4, size // 14)
        d.rectangle([0, size - band, size, size], fill=(255, 255, 255))

    # 设备是倒装的，最终图像要旋转 180°
    img = img.rotate(180)

    buf = io.BytesIO()
    if fmt == "jpeg":
        img.save(buf, "JPEG", quality=92)
    else:
        img.save(buf, "PNG")
    return buf.getvalue()


def render_strip(slot: int, value: int, highlight: bool, fmt: str) -> bytes:
    """渲染底部条屏第 slot 格（1~4，176×112），显示对应旋钮数值。"""
    w, h = protocol.STRIP_IMAGE_WIDTH, protocol.STRIP_IMAGE_HEIGHT
    accent = STRIP_ACCENTS[(slot - 1) % len(STRIP_ACCENTS)]
    bg = accent if highlight else (20, 24, 34)
    fg = (18, 18, 18) if highlight else FG_IDLE

    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, w - 3, h - 3], radius=10, outline=accent, width=2)

    title_font = ImageFont.truetype(FONT_PATH, 22)
    val_font = ImageFont.truetype(FONT_PATH, 34)
    d.text((14, 10), f"KNOB {slot}", font=title_font, fill=fg)
    d.text((14, 42), f"{value:3d}%", font=val_font, fill=fg)

    # 底部进度条
    bar_x0, bar_x1, bar_y0, bar_y1 = 14, w - 14, h - 22, h - 10
    d.rectangle([bar_x0, bar_y0, bar_x1, bar_y1], outline=fg, width=1)
    fill_w = int((bar_x1 - bar_x0 - 2) * max(0, min(100, value)) / 100)
    if fill_w > 0:
        d.rectangle([bar_x0 + 1, bar_y0 + 1, bar_x0 + 1 + fill_w, bar_y1 - 1],
                    fill=(255, 255, 255) if highlight else accent)

    img = img.rotate(180)
    buf = io.BytesIO()
    if fmt == "jpeg":
        img.save(buf, "JPEG", quality=92)
    else:
        img.save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- 下发

CODE_TO_KEY = {**{0x01 + i: i + 1 for i in range(5)},
               **{0x06 + i: i + 6 for i in range(5)}}


def send_key(
    sd: dev_mod.StreamDock,
    n: int,
    pressed: bool,
    size: int,
    fmt: str,
    chunk: int,
    refresh: bool = True,
) -> int:
    data = render_key(n, pressed, size, fmt)
    hw_slot = protocol.key_to_image_slot(n)
    sd.set_slot_image(hw_slot, data, chunk_size=chunk, refresh=refresh)
    return len(data)


def send_strip(
    sd: dev_mod.StreamDock,
    slot: int,
    value: int,
    highlight: bool,
    fmt: str,
    chunk: int,
    refresh: bool = True,
) -> int:
    data = render_strip(slot, value, highlight, fmt)
    hw_slot = protocol.strip_to_image_slot(slot)
    sd.set_slot_image(hw_slot, data, chunk_size=chunk, refresh=refresh)
    return len(data)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", type=int, default=protocol.KEY_IMAGE_SIZE)
    ap.add_argument("--chunk", type=int, default=protocol.IMAGE_PACKET_SIZE)
    ap.add_argument("--format", default="jpeg", choices=["jpeg", "png"])
    ap.add_argument("--brightness", type=int, default=75)
    ap.add_argument("--listen", type=float, default=0, help="0 表示一直跑")
    args = ap.parse_args()

    knob_values = {1: 50, 2: 50, 3: 50, 4: 50}

    with dev_mod.StreamDock(verbose=False) as sd:
        print("握手 + 初始化……")
        sd.handshake()
        time.sleep(0.2)
        sd.wake()
        sd.set_brightness(args.brightness)
        sd.clear()
        sd.refresh()

        print(f"上传 10 个按键图 + 4 个条屏分区（{args.size}px / {args.format.upper()} / {args.chunk}B 分包）……")
        t0 = time.monotonic()
        for n in range(1, 11):
            nbytes = send_key(sd, n, False, args.size, args.format, args.chunk, refresh=False)
            print(f"  键 {n:>2} -> slot {protocol.key_to_image_slot(n):>2}: {nbytes:5d}B")
        for s in range(1, 5):
            nbytes = send_strip(sd, s, knob_values[s], False, args.format, args.chunk, refresh=False)
            print(f"  条 {s:>2} -> slot {protocol.strip_to_image_slot(s):>2}: {nbytes:5d}B")
        sd.refresh()
        print(f"完成，耗时 {time.monotonic() - t0:.2f}s")
        print("\n>>> 现在按键/拧旋钮/按旋钮试试：按键变色放大，旋钮联动底部条屏。Ctrl+C 退出。\n")

        started = time.monotonic()
        last_ka = started
        try:
            while args.listen <= 0 or time.monotonic() - started < args.listen:
                now = time.monotonic()
                if now - last_ka >= 10.0:
                    sd.keep_alive()
                    last_ka = now
                data = sd.read(dev_mod.INPUT_REPORT_SIZE, 200)
                if not data:
                    continue
                ev = protocol.parse_input(bytes(data))
                if ev is None:
                    continue
                if ev.kind == "key":
                    n = CODE_TO_KEY.get(ev.raw_index)
                    if n is None:
                        continue
                    print(f"{'按下' if ev.pressed else '松开'}  键 {n}")
                    send_key(sd, n, ev.pressed, args.size, args.format, args.chunk)
                elif ev.kind == "knob_rotate" and ev.knob is not None and ev.direction is not None:
                    k = ev.knob
                    knob_values[k] = max(0, min(100, knob_values[k] + ev.direction * 5))
                    print(f"{ev} -> {knob_values[k]}%")
                    send_strip(sd, k, knob_values[k], False, args.format, args.chunk)
                elif ev.kind == "knob_press" and ev.knob is not None:
                    k = ev.knob
                    print(ev)
                    send_strip(sd, k, knob_values[k], ev.pressed, args.format, args.chunk)
                else:
                    print(ev)
        except KeyboardInterrupt:
            print("\n退出，恢复待机样式……")
            for n in range(1, 11):
                send_key(sd, n, False, args.size, args.format, args.chunk, refresh=False)
            for s in range(1, 5):
                send_strip(sd, s, knob_values[s], False, args.format, args.chunk, refresh=False)
            sd.refresh()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

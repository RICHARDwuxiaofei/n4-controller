"""阶梯测试：一次性试完各种图像格式/分包/键位组合，靠颜色区分。

目的：在不确定「按键图用什么尺寸/格式/分包/键位编号」时，用一次运行把可能性排掉。

用法：
    python tools/staircase.py              # 默认 3 秒一步
    python tools/staircase.py --hold 5

观察：每一步屏幕（如果有反应）会显示对应颜色 + 白色大字母。记下你看到了哪几个字母。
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

FONT_PATH = "C:/Windows/Fonts/arialbd.ttf"

# (字母, RGB 颜色)
COMBOS = [
    ("A", (230, 30, 40)),    # 112 PNG  512 分包
    ("B", (30, 200, 80)),    # 112 PNG 1024 分包
    ("C", (40, 110, 255)),   # 112 JPEG 512
    ("D", (245, 200, 0)),    # 112 JPEG 1024
    ("E", (200, 40, 220)),   # 96  PNG  512
    ("F", (0, 200, 210)),    # 96  JPEG 1024
]


def render(letter: str, color: tuple[int, int, int], size: int, fmt: str) -> bytes:
    img = Image.new("RGB", (size, size), color)
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT_PATH, int(size * 0.66))
    bbox = d.textbbox((0, 0), letter, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]), letter,
           font=font, fill=(255, 255, 255))
    img = img.rotate(180)
    buf = io.BytesIO()
    if fmt == "jpeg":
        img.save(buf, "JPEG", quality=92)
    else:
        img.save(buf, "PNG")
    return buf.getvalue()


def push(sd: dev_mod.StreamDock, key_id: int, data: bytes, chunk: int) -> None:
    sd.write(protocol.image_header(len(data), key_id))
    for piece in protocol.chunks(data, chunk):
        sd.write(piece)
    sd.refresh()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hold", type=float, default=3.0, help="每步停留秒数")
    ap.add_argument("--key", type=int, default=1, help="测试用键位编号")
    args = ap.parse_args()

    plan = [
        ("A", 112, "png", 512),
        ("B", 112, "png", 1024),
        ("C", 112, "jpeg", 512),
        ("D", 112, "jpeg", 1024),
        ("E", 96, "png", 512),
        ("F", 96, "jpeg", 1024),
    ]

    with dev_mod.StreamDock(verbose=False) as sd:
        print("握手 + 初始化（含清屏）……")
        sd.handshake()
        time.sleep(0.3)
        sd.wake()
        sd.set_brightness(85)
        sd.clear()
        sd.refresh()
        time.sleep(0.3)

        for letter, size, fmt, chunk in plan:
            color = dict((c[0], c[1]) for c in COMBOS)[letter]
            data = render(letter, color, size, fmt)
            push(sd, args.key, data, chunk)
            desc = f"{size}px {fmt.upper():4s} {chunk:>4d}B 分包 -> 键 {args.key}"
            print(f"[{time.strftime('%H:%M:%S')}] {letter}: {desc}  ({len(data)}B)  颜色={color}")
            time.sleep(args.hold)

        # 第二轮：格式固定用 B(112/PNG/1024)，换键位编号，验证 id 映射
        print("\n第二轮：换键位编号（颜色 -> 键 id）")
        id_plan = [(2, (230, 30, 40)), (11, (30, 200, 80)), (12, (40, 110, 255)), (15, (245, 200, 0))]
        for key_id, color in id_plan:
            data = render("?", color, 112, "png")
            push(sd, key_id, data, 1024)
            print(f"[{time.strftime('%H:%M:%S')}] 键 id={key_id} 颜色={color}")
            time.sleep(args.hold)

        print("\n测试结束。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

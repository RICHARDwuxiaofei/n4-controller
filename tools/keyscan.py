"""key_id 扫描器：找出「哪个编号落在哪个物理位置」。

背景
----
往 key_id = 1..10 写图，结果图全出现在**底部条屏**上，10 个按键全黑。
说明写通路、图像编码、分包、刷新全都是对的，唯一错的是目标编号。

这个脚本就是用来把编号空间扫一遍：给每个 key_id 刷一张
「独特颜色 + 大数字」的图，你盯着设备看每个编号落在哪，记下来即可。

⚠️ 重要提醒
-----------
上一任没能在真机上验证这个脚本的输出位置。逻辑是按已知协议写的
（见 docs/02-protocol.md），但「key_id → 物理位置」的对应关系正是要
用这个脚本来发现的东西，所以脚本本身不带任何假设。

用法
----
    # 先完全退出 StreamDock（含托盘图标），否则设备被独占
    python tools/keyscan.py --from 0 --to 40 --hold 1.2 --size 112x112

    # 只扫几个可疑编号
    python tools/keyscan.py --ids 0,1,10,11,12,15,16

    # 条屏是长条形，如果要往条屏刷，用宽图
    python tools/keyscan.py --ids 11,12 --size 800x112

观测要点
--------
1. 数字 n 出现在哪个物理位置（上排第几个 / 下排第几个 / 条屏）
2. 数字是不是**倒着的** —— 是的话说明旋转方向要反过来，用 --no-rotate
3. 颜色和数字都清楚 → 格式没问题；模糊/花屏 → 分辨率或分包不对

扫完把结果填进 docs/01-device.md 的坐标表，或者直接改
src/device.py 的 set_key_image 调用处。
"""

from __future__ import annotations

import argparse
import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import device as dev_mod  # noqa: E402
from src import protocol  # noqa: E402


# ---------------------------------------------------------------- 图像生成

def _hsv_color(index: int, total: int) -> tuple[int, int, int]:
    """按序号取一个高饱和、易区分的颜色。"""
    import colorsys

    h = (index / max(total, 1)) % 1.0
    r, g, b = colorsys.hsv_to_rgb(h, 0.85, 0.95)
    return int(r * 255), int(g * 255), int(b * 255)


def make_label_image(
    text: str,
    size: tuple[int, int],
    color: tuple[int, int, int],
    rotate: bool = True,
    fmt: str = "PNG",
) -> bytes:
    """生成一张「纯色底 + 白色大数字」的测试图。

    :param size: (宽, 高)
    :param rotate: 是否旋转 180°（设备是倒装的）
    :param fmt: PNG 或 JPEG
    """
    from PIL import Image, ImageDraw, ImageFont

    w, h = size
    img = Image.new("RGB", (w, h), color)
    draw = ImageDraw.Draw(img)

    # 字号按短边自适应，尽量占满
    font_size = int(min(w, h) * 0.55)
    font = None
    for candidate in ("arialbd.ttf", "arial.ttf", "segoeuib.ttf"):
        try:
            font = ImageFont.truetype(candidate, font_size)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()

    # 居中
    try:
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        tw, th = right - left, bottom - top
    except AttributeError:  # 老版本 Pillow
        tw, th = draw.textsize(text, font=font)  # type: ignore[attr-defined]
    draw.text(((w - tw) / 2 - (0 if font else 0), (h - th) / 2 - th * 0.12),
              text, fill=(255, 255, 255), font=font)

    # 边框，方便判断图的边界有没有被裁
    draw.rectangle([0, 0, w - 1, h - 1], outline=(255, 255, 255), width=max(1, min(w, h) // 40))

    if rotate:
        img = img.rotate(180)

    buf = io.BytesIO()
    if fmt.upper() == "JPEG":
        img.save(buf, format="JPEG", quality=92)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- 下发

def push_image(sd: "dev_mod.StreamDock", key_id: int, data: bytes, chunk: int) -> None:
    """BAT 声明 → 分包发送 → STP 刷新。

    注意这里自己控制分包大小，不复用 device.set_key_image（它是 512 硬编码）。
    """
    sd.write(protocol.image_header(len(data), key_id))
    for piece in protocol.chunks(data, chunk):
        sd.write(piece)
    sd.refresh()


def parse_size(text: str) -> tuple[int, int]:
    try:
        w, h = text.lower().split("x")
        return int(w), int(h)
    except Exception as exc:  # noqa: BLE001
        raise argparse.ArgumentTypeError("尺寸格式应为 宽x高，例如 112x112") from exc


def parse_ids(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        out.append(int(part, 0))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="扫描 key_id 对应的物理位置")
    ap.add_argument("--from", dest="start", type=lambda s: int(s, 0), default=0,
                    help="起始 key_id（含），默认 0")
    ap.add_argument("--to", dest="end", type=lambda s: int(s, 0), default=20,
                    help="结束 key_id（含），默认 20")
    ap.add_argument("--ids", type=parse_ids, default=None,
                    help="直接指定编号列表，如 1,5,11（忽略 --from/--to）")
    ap.add_argument("--size", type=parse_size, default=(112, 112),
                    help="图像尺寸，默认 112x112")
    ap.add_argument("--hold", type=float, default=1.2,
                    help="每个编号停留秒数，默认 1.2")
    ap.add_argument("--chunk", type=int, default=512,
                    help="分包大小，默认 512（可试 1024）")
    ap.add_argument("--format", choices=["png", "jpeg"], default="png",
                    help="图像格式，默认 png")
    ap.add_argument("--no-rotate", action="store_true",
                    help="不旋转 180°（如果数字是倒着的，加这个）")
    ap.add_argument("--brightness", type=int, default=70, help="扫描前设的亮度")
    ap.add_argument("--clear", action="store_true",
                    help="每个编号前先清屏，便于确认是不是新刷上去的")
    ap.add_argument("--quiet", action="store_true", help="不打印每条 write 长度")
    args = ap.parse_args()

    ids = args.ids if args.ids is not None else list(range(args.start, args.end + 1))
    if not ids:
        print("编号列表为空")
        return 2

    w, h = args.size
    print(f"扫描 {len(ids)} 个编号：{[hex(i) for i in ids]}")
    print(f"尺寸 {w}x{h} | 格式 {args.format} | 分包 {args.chunk} | 旋转 {'否' if args.no_rotate else '是'}")
    print()

    try:
        sd = dev_mod.StreamDock(verbose=not args.quiet).open()
    except dev_mod.DeviceBusyError as exc:
        print(f"\n[失败] {exc}")
        print("\n提示：任务管理器里结束所有 StreamDock.exe / CefViewWing.exe 后重试。")
        return 1
    except dev_mod.DeviceNotFoundError as exc:
        print(f"\n[失败] {exc}")
        return 1

    try:
        print("发送 HAN 握手 …")
        sd.handshake()
        time.sleep(0.2)
        sd.wake()
        sd.set_brightness(args.brightness)
        sd.clear()
        sd.refresh()
        time.sleep(0.3)
        print("设备已接管\n")

        for n, key_id in enumerate(ids):
            color = _hsv_color(n, len(ids))
            data = make_label_image(
                str(key_id), (w, h), color,
                rotate=not args.no_rotate, fmt=args.format.upper(),
            )
            if args.clear:
                sd.clear()
                sd.refresh()

            stamp = time.strftime("%H:%M:%S")
            try:
                push_image(sd, key_id, data, args.chunk)
            except Exception as exc:  # noqa: BLE001
                print(f"[{stamp}] id={key_id:<3} 写入失败：{exc}")
                continue

            print(f"[{stamp}] id={key_id:<3} (0x{key_id:02X})  "
                  f"颜色=#{color[0]:02X}{color[1]:02X}{color[2]:02X}  {len(data)}B")
            time.sleep(args.hold)

        print("\n扫描结束。")
        print("请记录：每个编号出现在哪个物理位置、数字是否倒置、图是否清晰。")
        return 0
    finally:
        sd.close()


if __name__ == "__main__":
    raise SystemExit(main())

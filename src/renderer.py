"""按键与条屏图像渲染器（支持中文、自定义图标叠加、状态高亮、进度条）。"""

from __future__ import annotations

import io
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from . import protocol

FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyhbd.ttc",   # 微软雅黑 Bold（支持中文）
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
)


@lru_cache(maxsize=32)
def get_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _encode_jpeg(img: Image.Image, quality: int = 90) -> bytes:
    """旋转 180° 并编码为 JPEG，满足 N4 硬件要求。"""
    rotated = img.convert("RGB").rotate(180)
    buf = io.BytesIO()
    rotated.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def render_key_tile(
    title: str,
    subtitle: str = "",
    *,
    active: bool = False,
    accent: tuple[int, int, int] = (70, 150, 255),
    bg_idle: tuple[int, int, int] = (18, 22, 30),
    icon_path: Path | None = None,
    badge: str = "",
    pressed: bool = False,
) -> bytes:
    """渲染一张 112×112 按键图（返回旋转 180° 的 JPEG 字节）。"""
    size = protocol.KEY_IMAGE_SIZE

    if icon_path is not None and icon_path.exists():
        base = Image.open(icon_path).convert("RGB").resize((size, size), Image.LANCZOS)
        if not active and not pressed:
            base = ImageEnhance.Brightness(base).enhance(0.68)
        elif pressed:
            base = ImageEnhance.Brightness(base).enhance(1.22)
        img = base
    else:
        bg = accent if (active or pressed) else bg_idle
        img = Image.new("RGB", (size, size), bg)

    d = ImageDraw.Draw(img)

    # 边框：激活或按下时高亮加粗
    border_w = 5 if (active or pressed) else 2
    border_col = (255, 255, 255) if pressed else (accent if active else (56, 66, 86))
    d.rounded_rectangle(
        [border_w // 2, border_w // 2, size - 1 - border_w // 2, size - 1 - border_w // 2],
        radius=16,
        outline=border_col,
        width=border_w,
    )

    # 如果有背景图标，在底部画一个半深色标题条；没有图标则居中排版
    if icon_path is not None and icon_path.exists():
        if title:
            d.rectangle([4, size - 32, size - 5, size - 4], fill=(12, 14, 20))
            font = get_font(20)
            bbox = d.textbbox((0, 0), title, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            d.text(((size - tw) / 2 - bbox[0], size - 30 + (26 - th) / 2 - bbox[1]),
                   title, font=font, fill=(255, 255, 255))
    else:
        fg = (16, 18, 22) if (active or pressed) else (238, 242, 250)
        sub_fg = (28, 32, 40) if (active or pressed) else (150, 165, 190)

        t_font = get_font(24 if len(title) <= 4 else 19)
        tb = d.textbbox((0, 0), title, font=t_font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]

        if subtitle:
            s_font = get_font(16)
            sb = d.textbbox((0, 0), subtitle, font=s_font)
            sw, sh = sb[2] - sb[0], sb[3] - sb[1]
            total_h = th + 8 + sh
            y0 = (size - total_h) / 2
            d.text(((size - tw) / 2 - tb[0], y0 - tb[1]), title, font=t_font, fill=fg)
            d.text(((size - sw) / 2 - sb[0], y0 + th + 8 - sb[1]), subtitle, font=s_font, fill=sub_fg)
        else:
            d.text(((size - tw) / 2 - tb[0], (size - th) / 2 - tb[1]), title, font=t_font, fill=fg)

    # 右上角小状态标签（如 LIVE / REC / ON）
    if badge:
        b_font = get_font(13)
        bb = d.textbbox((0, 0), badge, font=b_font)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        pad_x, pad_y = 6, 3
        rx1 = size - 8
        rx0 = rx1 - bw - pad_x * 2
        ry0 = 8
        ry1 = ry0 + bh + pad_y * 2
        d.rounded_rectangle([rx0, ry0, rx1, ry1], radius=6, fill=accent if not active else (255, 255, 255))
        d.text((rx0 + pad_x - bb[0], ry0 + pad_y - bb[1]), badge, font=b_font,
               fill=(255, 255, 255) if not active else (18, 20, 26))

    return _encode_jpeg(img)


def render_strip_meter(
    label: str,
    percent: int,
    *,
    accent: tuple[int, int, int] = (70, 150, 255),
    muted: bool = False,
    pressed: bool = False,
    value_text: str | None = None,
) -> bytes:
    """渲染一张 176×112 底部条屏格（用于显示旋钮的 0~100% 数值和状态）。"""
    w, h = protocol.STRIP_IMAGE_WIDTH, protocol.STRIP_IMAGE_HEIGHT
    pct = max(0, min(100, int(percent)))

    if pressed:
        bg = accent
        fg = (15, 18, 24)
        bar_bg = (30, 36, 46)
        bar_fg = (255, 255, 255)
        border = (255, 255, 255)
    elif muted:
        bg = (42, 18, 22)
        fg = (255, 140, 145)
        bar_bg = (68, 30, 36)
        bar_fg = (230, 75, 85)
        border = (220, 65, 75)
    else:
        bg = (16, 20, 28)
        fg = (238, 242, 250)
        bar_bg = (38, 46, 62)
        bar_fg = accent
        border = accent

    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, w - 3, h - 3], radius=12, outline=border, width=3 if pressed else 2)

    title_font = get_font(20)
    val_font = get_font(34)

    d.text((12, 8), label, font=title_font, fill=fg)

    shown = value_text if value_text is not None else ("MUTE" if muted else f"{pct:d}%")
    d.text((12, 36), shown, font=val_font, fill=fg)

    # 底部进度条
    x0, x1, y0, y1 = 12, w - 12, h - 22, h - 10
    d.rounded_rectangle([x0, y0, x1, y1], radius=5, fill=bar_bg)
    fill_w = int((x1 - x0) * pct / 100)
    if fill_w >= 4:
        d.rounded_rectangle([x0, y0, x0 + fill_w, y1], radius=5, fill=bar_fg)

    return _encode_jpeg(img)

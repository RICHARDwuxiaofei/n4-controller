"""按键与条屏图像渲染器（支持中文、自定义图标叠加、状态高亮、进度条）。"""

from __future__ import annotations

import io
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from . import protocol
from .glyphs import glyph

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


KEY_RADIUS = 17
KEY_CORNER_COLOR = (12, 11, 15)


@lru_cache(maxsize=12)
def _rounded_mask(w: int, h: int, radius: int) -> Image.Image:
    mask = Image.new("L", (w * 2, h * 2))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1),
                                          radius=radius * 2, fill=255)
    return mask.resize((w, h), Image.Resampling.LANCZOS)


def _key_round_mask(size: int) -> Image.Image:
    return _rounded_mask(size, size, KEY_RADIUS)


def mix(a: tuple[int, int, int], b: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def _fit_text(draw: ImageDraw.ImageDraw, value: str, width: int, size: int):
    for point_size in range(size, 10, -1):
        font = get_font(point_size)
        if draw.textlength(value, font=font) <= width:
            return value, font
    font = get_font(10)
    shortened = value
    while shortened and draw.textlength(shortened + "…", font=font) > width:
        shortened = shortened[:-1]
    return shortened + "…", font


def render_key_tile(
    title: str,
    subtitle: str = "",
    *,
    active: bool = False,
    accent: tuple[int, int, int] = (70, 150, 255),
    bg_idle: tuple[int, int, int] = (30, 28, 38),
    icon_path: Path | None = None,
    glyph_name: str = "",
    scene_artwork: bool = False,
    badge: str = "",
    pressed: bool = False,
) -> bytes:
    """渲染一张 112×112 按键图（返回旋转 180° 的 JPEG 字节）。"""
    size = protocol.KEY_IMAGE_SIZE

    has_art = False
    bg = mix(bg_idle, accent, 0.28 if active or pressed else 0.08)
    img = Image.new("RGB", (size, size), bg)
    if icon_path is not None:
        try:
            with Image.open(icon_path) as source:
                artwork = source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
            img.paste(artwork, mask=artwork.getchannel("A"))
            if pressed:
                img = ImageEnhance.Brightness(img).enhance(1.16)
            elif scene_artwork and not active:
                img = ImageEnhance.Brightness(img).enhance(0.68)
            has_art = True
        except (OSError, ValueError):
            pass

    d = ImageDraw.Draw(img)
    if has_art and title and scene_artwork:
        d.rectangle((4, size - 32, size - 5, size - 4), fill=(12, 14, 20))
    elif has_art and title:
        fade = Image.new("L", (1, size))
        fade.putdata([min(245, max(0, (y - 53) * 5)) for y in range(size)])
        img.paste((19, 16, 25), (0, 0, size, size), fade.resize((size, size)))
    elif not has_art:
        tint = mix(accent, (246, 255, 244), 0.52 if active else 0.29)
        icon_bg = mix(bg, accent, 0.23 if active else 0.16)
        if glyph_name or not title:
            icon_only = bool(glyph_name) and not (title or subtitle)
            plate_size, cy, icon_size = (72, 56, 55) if icon_only else (52, 43, 39)
            if not icon_only and (glyph_name.startswith("phrase_") or glyph_name == "type_text"):
                icon_size = 48
            if pressed and icon_only and not scene_artwork:
                # Sink the icon while held; the existing release frame restores it.
                plate_size, cy, icon_size = 64, 59, 46
                icon_bg = mix(bg, accent, 0.34)
            left, top = (size - plate_size) // 2, cy - plate_size // 2
            d.rounded_rectangle((left, top, left + plate_size - 1, top + plate_size - 1),
                                radius=plate_size // 3, fill=icon_bg)
            artwork = glyph(glyph_name or "none", icon_size, tint, active)
            img.paste(artwork, ((size - icon_size) // 2, cy - icon_size // 2), artwork)

    if title:
        name, font = _fit_text(d, title, size - 14, 19)
        top = 83 if has_art and scene_artwork else 74 if has_art or glyph_name else (34 if subtitle else 45)
        d.text((size / 2, top), name, font=font, anchor="mt", fill=(247, 239, 253))
    if subtitle and (not has_art or not glyph_name):
        detail, font = _fit_text(d, subtitle, size - 14, 11)
        top = 97 if has_art or glyph_name else 64
        d.text((size / 2, top), detail, font=font, anchor="mt", fill=(205, 196, 218))

    if active or pressed:
        ring = (244, 253, 247) if pressed else mix(accent, (244, 253, 247), 0.22)
        d.rounded_rectangle((2, 2, size - 3, size - 3), radius=KEY_RADIUS - 2, outline=ring, width=2)
    if badge and (active or badge in {"HK", "OFF"}):
        text, font = _fit_text(d, badge, 43, 11)
        chip_w = int(d.textlength(text, font=font)) + 10
        chip = mix((33, 29, 43), accent, 0.32) if active else (51, 44, 62)
        d.rounded_rectangle((size - chip_w - 7, 7, size - 7, 23), radius=7, fill=chip)
        d.text((size - chip_w / 2 - 7, 9), text, font=font, anchor="mt", fill=(245, 252, 246))

    silhouette = Image.composite(img, Image.new("RGB", img.size, KEY_CORNER_COLOR), _key_round_mask(size))
    return _encode_jpeg(silhouette)


@lru_cache(maxsize=24)
def render_coding_strip(glyph_name: str, accent: tuple[int, int, int]) -> bytes:
    """A passive 176x112 icon tile for the zone above its matching physical knob."""
    w, h = protocol.STRIP_IMAGE_WIDTH, protocol.STRIP_IMAGE_HEIGHT
    bg = mix((29, 26, 36), accent, 0.09)
    img = Image.new("RGB", (w, h), bg)
    cx, cy = w // 2, h // 2
    icon_size = 76
    art = glyph(glyph_name, icon_size, mix(accent, (246, 255, 244), 0.29))
    img.paste(art, (cx-icon_size//2, cy-icon_size//2), art)
    # This JPEG is written to the LCD itself, not just rounded by the desktop preview.
    # Unlit-looking black corners surround each of the four separate icon tiles.
    tile = Image.composite(img, Image.new("RGB", (w, h), (0, 0, 0)), _rounded_mask(w, h, 22))
    return _encode_jpeg(tile)


def render_strip_meter(
    label: str,
    percent: int,
    *,
    accent: tuple[int, int, int] = (70, 150, 255),
    muted: bool = False,
    pressed: bool = False,
    value_text: str | None = None,
    glyph_name: str = "",
    page_dots: tuple[int, int] | None = None,
) -> bytes:
    """渲染一张 176×112 底部条屏格（用于显示旋钮的 0~100% 数值和状态）。"""
    w, h = protocol.STRIP_IMAGE_WIDTH, protocol.STRIP_IMAGE_HEIGHT
    pct = max(0, min(100, int(percent)))

    color = (251, 126, 132) if muted else accent
    bg = mix((29, 26, 36), color, 0.23 if pressed else 0.09)
    bar_bg = mix(bg, color, 0.18)
    bar_fg = mix(color, (240, 250, 241), 0.24)
    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)
    if glyph_name:
        artwork = glyph(glyph_name, 22, bar_fg, muted)
        img.paste(artwork, (12, 11), artwork)
    name, title_font = _fit_text(d, label, w - 51, 18)
    d.text((39 if glyph_name else 14, 13), name, font=title_font, anchor="lt", fill=(184, 205, 191))

    shown = value_text if value_text is not None else ("MUTE" if muted else f"{pct:d}%")
    value, value_font = _fit_text(d, shown, w - 28, 37)
    d.text((14, 40), value, font=value_font, anchor="lt", fill=(242, 249, 244))

    x0, x1, y0, y1 = 14, w - 14, h - 21, h - 13
    if page_dots is not None:
        current, total = page_dots
        total = max(1, total)
        current = min(total - 1, max(0, current))
        step = min(18.0, (x1 - x0) / total)
        radius = min(4.5, step * 0.32)
        cy = (y0 + y1) / 2
        origin = w / 2 - (total - 1) * step / 2
        inactive = mix(bg, color, 0.48)
        for i in range(total):
            cx = origin + i * step
            bounds = (cx - radius, cy - radius, cx + radius, cy + radius)
            if i == current:
                d.ellipse(bounds, fill=bar_fg)
            else:
                d.ellipse(bounds, outline=inactive, width=1)
    else:
        d.rounded_rectangle([x0, y0, x1, y1], radius=5, fill=bar_bg)
        fill_w = int((x1 - x0) * pct / 100)
        if fill_w:
            d.rounded_rectangle([x0, y0, x0 + fill_w, y1], radius=4, fill=bar_fg)

    return _encode_jpeg(img)

"""Mirror only the local CloudMusic desktop-lyrics window into N4's bottom display."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache
from hashlib import blake2s
from io import BytesIO
from ntpath import basename
import os
from threading import Event, Lock, Thread
from time import monotonic

from PIL import Image, ImageChops
from src.protocol import (FULL_STRIP_JPEG_LIMIT, FULL_STRIP_WIDTH, STRIP_IMAGE_WIDTH, STRIP_IMAGE_HEIGHT)
from src.renderer import _encode_jpeg


STRIPS = 4
WINDOW_CLASS = "DesktopLyrics"
WINDOW_TITLE = "桌面歌词"
POLL_SECONDS = 0.75
STALE_SECONDS = 2.5
SIZE = (STRIP_IMAGE_WIDTH * STRIPS, STRIP_IMAGE_HEIGHT)
FULL_SIZE = (FULL_STRIP_WIDTH, STRIP_IMAGE_HEIGHT)
LyricPixels = bytes | tuple[bytes, ...]


def is_cloudmusic_session(source: str) -> bool:
    source = source.casefold()
    return not source or any(x in source for x in ("cloudmusic", "netease", "orpheus", "网易云"))


def make_canvas(frame: Image.Image, *, full_width=False) -> Image.Image | None:
    """Crop only ink against the overlay's flat background and preserve both rows."""
    if not (30 <= frame.width <= 3072 and 16 <= frame.height <= 512):
        return None
    rgb = frame.convert("RGB")
    points = [(0, 0), (rgb.width - 1, 0), (0, rgb.height - 1), (rgb.width - 1, rgb.height - 1)]
    corners = [rgb.getpixel(p) for p in points]
    bg = corners[0]
    if any(max(abs(a-b) for a, b in zip(bg, sample)) > 12 for sample in corners[1:]):
        return None
    box = _ink_mask(rgb, bg).getbbox()
    if box is None or box[2] - box[0] < 12 or box[3] - box[1] < 8:
        return None
    # Reject fills/borders instead of mirroring a malformed window capture.
    if box[0] == 0 or box[1] == 0 or box[2] == rgb.width:
        return None
    if box[3] == rgb.height:
        # Some two-line layouts place the translation flush against the lower edge.
        # Sparse glyph strokes are valid; a solid edge/frame is not.
        edge = _ink_mask(rgb.crop((0, rgb.height - 1, rgb.width, rgb.height)), bg)
        if edge.histogram()[-1] >= rgb.width // 2:
            return None
    left, top, right, bottom = box
    source = rgb.crop((max(0, left - 2), max(0, top - 2),
                       min(rgb.width, right + 2), min(rgb.height, bottom + 2)))
    w, h = FULL_SIZE if full_width else SIZE
    scale = min((w - 28) / source.width, (h - 12) / source.height, 2.0)
    content = source.resize((max(1, round(source.width * scale)), max(1, round(source.height * scale))),
                            Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (w, h), bg)
    canvas.paste(content, ((w - content.width) // 2, (h - content.height) // 2))
    if not full_width:
        return _layout_lyrics(canvas, bg)
    # Never divide a line into tiles on the verified device. Centre each intact
    # subtitle row while preserving the source ordering, height and colour.
    rows = _lyric_rows(canvas, bg)
    if len(rows) == 2:
        centered = Image.new("RGB", FULL_SIZE, bg)
        for top, bottom in rows:
            band = canvas.crop((0, top, w, bottom))
            bounds = _ink_mask(band, bg).getbbox()
            if not bounds:
                return canvas
            band = band.crop((max(0,bounds[0]-2), 0, min(w,bounds[2]+2), band.height))
            centered.paste(band, ((w - band.width) // 2, top))
        return centered
    return canvas


STRIP_MARGIN = 4
INK_THRESHOLD = 16


def _ink_mask(image: Image.Image, bg: tuple[int, int, int]) -> Image.Image:
    red, green, blue = ImageChops.difference(image, Image.new("RGB", image.size, bg)).split()
    return ImageChops.lighter(ImageChops.lighter(red, green), blue).point(
        [0] * (INK_THRESHOLD + 1) + [255] * (255 - INK_THRESHOLD)
    )


def _lyric_rows(canvas: Image.Image, bg: tuple[int, int, int]) -> list[tuple[int, int]]:
    """A clear horizontal gap lets the original and translation reflow independently."""
    mask = _ink_mask(canvas, bg)
    box = mask.getbbox()
    if not box:
        return []
    top, bottom = box[1], box[3]
    _, rows = mask.getprojection()
    holes = []
    start = None
    for y in range(top, bottom):
        if not rows[y] and start is None:
            start = y
        elif rows[y] and start is not None:
            if y - start >= 6 and start - top >= 10 and bottom - y >= 10:
                holes.append((y - start, start, y))
            start = None
    if holes:
        _, start, end = max(holes)
        return [(max(0, top - 1), start + 1), (end - 1, min(canvas.height, bottom + 1))]
    return [(max(0, top - 1), min(canvas.height, bottom + 1))]


def _find_cuts(columns: list[int], offset: int, min_gap: int) -> tuple[int, ...] | None:
    """Partition one line into four in-order pieces without cutting through visible ink."""
    width = len(columns)
    limit = STRIP_IMAGE_WIDTH - 2 * STRIP_MARGIN
    # Take the middle of every gap. Endpoints also let a narrow line occupy
    # fewer than four tiles. Avoid stitching at the single empty pixel between
    # strokes when a wider inter-glyph or word gap is available.
    costs = {0: 0, width: 0}
    start = None
    for x, has_ink in enumerate((*columns, 1)):
        if not has_ink and start is None:
            start = x
        elif has_ink and start is not None:
            if start and x < width and x - start >= min_gap:
                middle = (start + x) // 2
                costs[middle] = 72 // min(12, x - start)
            start = None
    # A wide internal gap may occupy part of a tile rather than splitting a word.
    for index in range(1, STRIPS):
        desired = index * STRIP_IMAGE_WIDTH - offset
        if min_gap == 1 and 0 < desired < width and not (columns[desired - 1] or columns[desired]):
            costs[desired] = min(costs.get(desired, 72), 18)
    positions = sorted(costs)
    prior = {0: (0, (0,))}
    for index in range(1, STRIPS + 1):
        desired = max(0, min(width, index * STRIP_IMAGE_WIDTH - offset))
        row = {}
        for cut in (positions if index < STRIPS else [width]):
            options = (
                (score + 2 * abs(cut - desired) + costs[cut], path + (cut,))
                for left, (score, path) in prior.items()
                if 0 <= cut - left <= limit
            )
            winner = min(options, default=None)
            if winner is not None:
                row[cut] = winner
        prior = row
    return prior[width][1] if width in prior else None


def _layout_lyrics(canvas: Image.Image, bg: tuple[int, int, int]) -> Image.Image:
    result = Image.new("RGB", SIZE, bg)
    limit = STRIP_IMAGE_WIDTH - 2 * STRIP_MARGIN
    for top, bottom in _lyric_rows(canvas, bg):
        band = canvas.crop((0, top, canvas.width, bottom))
        ink = _ink_mask(band, bg).getbbox()
        if not ink:
            continue
        left, right = max(0, ink[0] - 2), min(canvas.width, ink[2] + 2)
        original = band.crop((left, 0, right, band.height))
        center = (left + right) / 2
        # Shrink only a troublesome row and only when whole characters do not fit.
        # An unbroken ligature/graphic ultimately moves intact into one tile.
        sizes = [min(original.width, limit * STRIPS)]
        sizes.extend(round(sizes[0] * scale) for scale in (.96, .92, .88, .81, .72, .63))
        sizes.append(min(original.width, limit))
        options = [(width, 5) for width in sizes[:-2]]
        options.extend((width, 1) for width in sizes)
        for width, min_gap in dict.fromkeys(options):
            width = max(1, width)
            h = max(1, round(original.height * width / original.width))
            row = original if (width, h) == original.size else original.resize(
                (width, h), Image.Resampling.LANCZOS
            )
            x0 = round(center - width / 2)
            columns, _ = _ink_mask(row, bg).getprojection()
            cuts = _find_cuts(columns, x0, min_gap)
            if cuts is None:
                continue
            for index, (a, b) in enumerate(zip(cuts, cuts[1:])):
                if a == b or not any(columns[a:b]):
                    continue
                origin = index * STRIP_IMAGE_WIDTH
                x = max(origin + STRIP_MARGIN, min(x0 + a, origin + STRIP_IMAGE_WIDTH - STRIP_MARGIN - (b - a)))
                result.paste(row.crop((a, 0, b, h)), (x, top + (original.height - h) // 2))
            break
    return result


def encode_strips(canvas: Image.Image) -> tuple[bytes, ...]:
    w = STRIP_IMAGE_WIDTH
    h = STRIP_IMAGE_HEIGHT
    if canvas.size != SIZE:
        raise ValueError("Unexpected N4 lyric canvas dimensions")
    return tuple(_encode_jpeg(canvas.crop((i*w, 0, (i+1)*w, h))) for i in range(STRIPS))


def encode_banner(canvas: Image.Image) -> bytes | None:
    if canvas.size != FULL_SIZE:
        raise ValueError("Unexpected full strip dimensions")
    picture = canvas.rotate(180)
    for quality in (85, 76, 65, 54, 42, 32, 22):
        out = BytesIO()
        picture.save(out, "JPEG", quality=quality, optimize=True)
        if out.tell() <= FULL_STRIP_JPEG_LIMIT:
            return out.getvalue()
    return None


@lru_cache(maxsize=1)
def blank_banner() -> bytes:
    data = encode_banner(Image.new("RGB", FULL_SIZE))
    assert data is not None
    return data


class BitmapInfo(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("w", W.LONG), ("h", W.LONG), ("planes", W.WORD),
        ("bits", W.WORD), ("compression", W.DWORD), ("length", W.DWORD),
        ("x", W.LONG), ("y", W.LONG), ("colors", W.DWORD), ("important", W.DWORD),
    ]


def _function(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = args
    return fn


class CloudMusicWindow:
    """PrintWindow targets a validated HWND; never captures or inspects the desktop."""

    def __init__(self):
        u = C.WinDLL("user32", use_last_error=True)
        g = C.WinDLL("gdi32", use_last_error=True)
        k = C.WinDLL("kernel32", use_last_error=True)
        f = _function
        self.find = f(u, "FindWindowW", W.HWND, W.LPCWSTR, W.LPCWSTR)
        self.visible = f(u, "IsWindowVisible", W.BOOL, W.HWND)
        self.window_pid = f(u, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
        self.rect = f(u, "GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
        self.affinity = f(u, "GetWindowDisplayAffinity", W.BOOL, W.HWND, C.POINTER(W.DWORD))
        self.capture = f(u, "PrintWindow", W.BOOL, W.HWND, W.HDC, W.UINT)
        self.open_process = f(k, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        self.image_path = f(k, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR,
                            C.POINTER(W.DWORD))
        self.close = f(k, "CloseHandle", W.BOOL, W.HANDLE)
        self.new_dc = f(g, "CreateCompatibleDC", W.HDC, W.HDC)
        self.delete_dc = f(g, "DeleteDC", W.BOOL, W.HDC)
        self.dib = f(g, "CreateDIBSection", W.HBITMAP, W.HDC, C.POINTER(BitmapInfo),
                     W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
        self.select = f(g, "SelectObject", W.HGDIOBJ, W.HDC, W.HGDIOBJ)
        self.delete = f(g, "DeleteObject", W.BOOL, W.HGDIOBJ)

    def _owned_by_cloudmusic(self, window) -> bool:
        pid = W.DWORD()
        if not self.window_pid(window, C.byref(pid)):
            return False
        proc = self.open_process(0x1000, False, pid.value)  # query image path only
        if not proc:
            return False
        try:
            path = C.create_unicode_buffer(32768)
            length = W.DWORD(len(path))
            return bool(self.image_path(proc, 0, path, C.byref(length)) and
                        basename(path.value).casefold() == "cloudmusic.exe")
        finally:
            self.close(proc)

    def read(self) -> Image.Image | None:
        window = self.find(WINDOW_CLASS, WINDOW_TITLE)
        if not window or not self.visible(window) or not self._owned_by_cloudmusic(window):
            return None
        affinity = W.DWORD()
        if self.affinity(window, C.byref(affinity)) and affinity.value:
            return None
        bounds = W.RECT()
        if not self.rect(window, C.byref(bounds)):
            return None
        w, h = bounds.right - bounds.left, bounds.bottom - bounds.top
        if not (30 <= w <= 3072 and 16 <= h <= 512):
            return None
        dc = self.new_dc(None)
        if not dc:
            return None
        bits = C.c_void_p()
        bitmap = self.dib(dc, C.byref(BitmapInfo(C.sizeof(BitmapInfo), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)),
                          0, C.byref(bits), None, 0)
        if not bitmap or not bits:
            if bitmap:
                self.delete(bitmap)
            self.delete_dc(dc)
            return None
        old = self.select(dc, bitmap)
        if not old or old == C.c_void_p(-1).value:
            self.delete(bitmap)
            self.delete_dc(dc)
            return None
        try:
            if not self.capture(window, dc, 2):  # PW_RENDERFULLCONTENT
                return None
            if self.find(WINDOW_CLASS, WINDOW_TITLE) != window or not self.visible(window):
                return None
            return Image.frombytes("RGB", (w, h), C.string_at(bits, w * h * 4), "raw", "BGRX")
        finally:
            self.select(dc, old)
            self.delete(bitmap)
            self.delete_dc(dc)


class LyricFeed:
    """Coalesced in-memory snapshots. Never block the driver on a window's draw call."""
    def __init__(self, reader=None, clock=monotonic, *, full_width=False):
        self._reader = reader
        self._full_width = full_width
        self._clock = clock
        self._start = 0.0
        self._event = Event()
        self._worker = None
        self._busy = False
        self._latest = (0.0, None)
        self._lock = Lock()
        self._enabled = False
        self._epoch = 0
        self._pending = None
        self._input_signature = None
        self._signature = None

    def current(self) -> LyricPixels | None:
        with self._lock:
            stamp, pages = self._latest
            return pages if self._enabled and self._clock() - stamp <= STALE_SECONDS else None

    def pause(self) -> None:
        # An OS capture already in progress can return, but must never publish
        # or continue to reflow/JPEG after navigating away.
        with self._lock:
            if not self._enabled:
                return
            self._enabled = False
            self._epoch += 1
            self._pending = None
            self._start = 0.0
            self._latest = (0.0, None)
            self._input_signature = self._signature = None

    def poll(self) -> None:
        with self._lock:
            self._enabled = True
            now = self._clock()
            if self._busy or now < self._start:
                return
            self._start = now + POLL_SECONDS
            self._busy = True
            self._pending = self._epoch
            if self._worker is None:
                self._worker = Thread(target=self._work, name="n4-cloud-lyrics", daemon=True)
                self._worker.start()
            self._event.set()

    def _active(self, epoch: int) -> bool:
        return self._enabled and epoch == self._epoch

    def _sample(self, epoch: int) -> None:
        with self._lock:
            if not self._active(epoch):
                return
        if self._reader is None and os.name == "nt":
            self._reader = CloudMusicWindow().read
        with self._lock:
            if not self._active(epoch):
                return
        picture = self._reader() if self._reader is not None else None
        with self._lock:
            if not self._active(epoch):
                return
        if picture is None:
            with self._lock:
                if self._active(epoch):
                    self._latest = (0.0, None)
                    self._input_signature = self._signature = None
            return
        signature = (picture.size, blake2s(picture.tobytes(), digest_size=16).digest())
        with self._lock:
            if not self._active(epoch):
                return
            if signature == self._input_signature:
                self._latest = (self._clock(), self._latest[1])
                return
            old_stamp, old_tiles = self._signature, self._latest[1]
        canvas = (make_canvas(picture, full_width=True) if self._full_width else make_canvas(picture))
        stamp = blake2s(canvas.tobytes(), digest_size=16).digest() if canvas is not None else None
        with self._lock:
            if not self._active(epoch):
                return
        tiles = None
        if canvas is not None:
            if old_stamp == stamp:
                tiles = old_tiles
            elif self._full_width:
                tiles = encode_banner(canvas)
                if tiles is None:
                    divided = make_canvas(picture)
                    if divided is not None:
                        tiles = encode_strips(divided)
            else:
                tiles = encode_strips(canvas)
        with self._lock:
            if self._active(epoch):
                self._latest = (self._clock(), tiles)
                self._input_signature, self._signature = signature, stamp

    def _work(self) -> None:
        while True:
            self._event.wait()
            with self._lock:
                self._event.clear()
                epoch, self._pending = self._pending, None
            try:
                if epoch is not None:
                    self._sample(epoch)
            except (OSError, AttributeError, ValueError):
                pass
            finally:
                with self._lock:
                    self._busy = False

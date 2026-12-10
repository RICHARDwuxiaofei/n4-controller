"""Hand-shaped vector marks for N4 coding shortcuts.

Coordinates are in the same 48-unit grid as the other deck glyphs. Each shape is
built from a few asymmetric curves so it still reads at the small LCD size.
"""
from __future__ import annotations

from PIL import Image, ImageColor, ImageDraw


def draw_phrase_mark(image: Image.Image, name: str, color: str | tuple[int, ...]) -> bool:
    draw = ImageDraw.Draw(image)
    ink = ImageColor.getcolor(color, "RGBA") if isinstance(color, str) else (*color[:3], 255)
    pale = tuple(round(v * 0.68 + t * 0.32) for v, t in zip(ink, (248, 242, 252, 255)))
    soft = tuple(round(v * 0.82 + t * 0.18) for v, t in zip(ink, (69, 57, 105, 255)))
    clear = (0, 0, 0, 0)

    def curve(data: tuple[int, ...]) -> list[tuple[int, int]]:
        x0, y0 = data[:2]
        pts = [(2 * x0, 2 * y0)]
        for i in range(2, len(data), 6):
            x1, y1, x2, y2, x3, y3 = data[i:i + 6]
            for j in range(1, 11):
                t = j / 10
                u = 1 - t
                pts.append((round(2 * (u**3*x0 + 3*u*u*t*x1 + 3*u*t*t*x2 + t**3*x3)),
                            round(2 * (u**3*y0 + 3*u*u*t*y1 + 3*u*t*t*y2 + t**3*y3))))
            x0, y0 = x3, y3
        return pts

    def fill(shape: tuple[int, ...], shade=ink) -> None:
        draw.polygon(curve(shape), fill=shade)

    def brush(path: tuple[int, ...], width: int = 8, shade=ink) -> None:
        pts = curve(path)
        draw.line(pts, fill=shade, width=width, joint="curve")
        r = width // 2
        for x, y in (pts[0], pts[-1]):
            draw.ellipse((x-r, y-r, x+r, y+r), fill=shade)

    def pebble(x: int, y: int, rx: int, ry: int, shade=ink) -> None:
        draw.ellipse((2*(x-rx), 2*(y-ry), 2*(x+rx), 2*(y+ry)), fill=shade)

    match name:
        case "phrase_continue":  # Brush-shaped forward arrow, not a Send icon.
            brush((9,25, 18,24,25,23,35,24), 10, soft)
            fill((24,12, 27,10,35,18,40,21, 43,24,39,26,36,28,
                  33,30,29,36,25,37, 20,37,21,32,23,29,
                  26,24,25,21,23,18, 21,15,20,13,24,12))
        case "phrase_retry":
            brush((32,16, 25,9,15,11,11,21, 7,31,15,39,25,36,
                   30,35,33,33,35,30), 9)
            fill((32,10, 34,7,38,15,40,18, 42,22,36,21,30,22,
                  25,22,26,18,29,17, 32,16,32,13,32,10), pale)
        case "phrase_delegate":  # A hand taking over.
            fill((14,34, 12,30,10,26,12,24, 15,22,17,26,19,27,
                  20,22,18,16,19,13, 19,9,24,9,25,14,
                  26,17,25,22,27,22, 29,23,33,19,36,22,
                  40,25,36,32,33,37, 30,41,19,40,14,34))
            brush((25,29, 27,27,30,27,32,27), 4, soft)
            brush((34,11, 36,10,37,9,39,8), 5, pale)
        case "phrase_sleep":
            fill((29,9, 15,6,7,19,10,31, 14,42,28,44,37,34,
                  39,32,36,33,34,32, 24,30,20,20,29,9))
            pebble(36, 13, 2, 3, pale)
        case "phrase_check":  # Tilted test tube with liquid.
            fill((30,8, 35,8,38,12,38,15, 32,21,24,31,19,37,
                  14,42,7,39,7,33, 7,29,12,24,17,19,
                  22,14,26,10,30,8))
            fill((19,24, 22,22,25,24,26,27, 23,31,21,34,18,37,
                  14,40,9,37,10,33, 11,30,15,27,19,24), soft)
            brush((27,8, 30,10,34,13,39,17), 7, pale)
            pebble(14, 32, 2, 2, pale)
        case "phrase_search":
            brush((28,28, 31,31,36,36,39,39), 10, soft)
            fill((8,21, 7,13,13,8,20,8, 28,7,34,12,34,20,
                  35,28,29,34,21,34, 13,35,8,29,8,21))
            fill((14,21, 13,17,16,13,21,13, 25,13,29,15,29,20,
                  29,25,26,29,21,29, 17,29,14,26,14,21), clear)
            brush((17,19, 18,17,20,16,22,16), 4, pale)
        case "phrase_scope":  # One highlighted patch among the surrounding pieces.
            fill((9,13, 11,10,15,11,20,11, 23,12,22,18,20,21,
                  17,23,11,22,9,20, 7,18,8,15,9,13), soft)
            fill((25,12, 28,10,35,10,38,13, 41,15,40,20,38,22,
                  35,24,27,23,25,21, 23,19,23,14,25,12), pale)
            fill((9,27, 13,24,18,26,21,26, 24,28,21,35,19,37,
                  15,39,9,36,8,34, 7,32,8,29,9,27), soft)
            fill((26,27, 29,25,34,26,37,27, 40,29,40,34,38,36,
                  35,39,28,37,26,36, 24,34,24,29,26,27), soft)
        case "phrase_handoff":
            fill((9,13, 9,9,16,9,22,9, 28,9,32,10,32,15,
                  31,20,32,27,32,32, 32,38,27,39,20,39,
                  12,39,9,37,9,31, 8,25,9,19,9,13))
            brush((14,17, 17,16,21,16,25,17), 5, soft)
            brush((14,24, 16,24,19,23,22,24), 4, soft)
            brush((23,30, 28,29,32,30,39,28), 7, pale)
            brush((34,23, 36,25,38,26,40,28, 38,30,36,33,34,35), 6, pale)
        case "phrase_plan":  # A lightbulb with a little idea spark.
            fill((12,21, 10,12,16,8,25,8, 34,7,38,14,37,21,
                  36,27,30,28,30,32, 29,35,18,36,18,32,
                  18,28,13,26,12,21))
            brush((18,38, 22,38,26,38,29,37), 6, soft)
            brush((19,18, 21,14,25,13,29,15), 5, pale)
        case "phrase_wait":  # Pause the upload, not a generic hold.
            brush((11,28, 10,35,11,39,18,39, 23,39,31,39,36,38,
                   39,37,38,31,38,28), 8, soft)
            brush((19,12, 20,16,19,22,19,27), 8)
            brush((29,11, 29,15,30,21,28,27), 8, pale)
        case "phrase_resume":
            fill((10,10, 10,7,21,8,25,8, 30,9,31,12,30,19,
                  30,25,31,32,30,35, 27,38,22,32,21,33,
                  17,35,12,42,10,37, 9,34,10,16,10,10), soft)
            fill((22,17, 23,14,32,20,38,24, 42,27,36,29,31,32,
                  27,34,22,39,22,32, 22,28,21,22,22,17), pale)
        case "phrase_review":
            fill((7,22, 14,11,29,11,39,20, 43,24,36,31,29,34,
                  20,38,11,32,7,22))
            pebble(24, 23, 6, 7, soft)
            pebble(26, 21, 2, 2, pale)
            brush((29,34, 31,34,33,38,34,38, 37,35,39,31,42,29), 6, pale)
        case "phrase_progress":
            brush((12,31, 14,25,17,27,21,29, 26,32,29,18,36,16), 10)
            pebble(12, 30, 3, 3, soft)
            pebble(36, 15, 4, 4, pale)
        case "phrase_report":
            fill((8,21, 10,12,27,11,35,15, 45,21,39,31,28,32,
                  24,32,25,38,17,39, 17,35,19,33,17,31,
                  11,30,6,27,8,21))
            brush((17,22, 19,22,21,27,23,26, 26,24,29,20,32,18), 6, soft)
        case "phrase_keep":
            fill((10,15, 12,11,18,13,23,8, 25,6,30,11,36,13,
                  42,15,38,27,35,32, 32,37,28,40,23,42,
                  15,38,11,33,10,26, 9,22,8,17,10,15))
            brush((17,25, 20,26,21,30,23,30, 26,28,28,23,32,19), 7, soft)
        case "phrase_minimum":
            brush((13,31, 19,25,27,16,33,12), 11)
            fill((12,28, 14,29,17,33,17,35, 15,37,10,39,9,38,
                  8,37,11,30,12,28), pale)
            brush((21,37, 25,37,28,37,32,36), 5, soft)
        case "phrase_accept":  # Checklist, distinct from a single pass mark.
            fill((10,12, 11,8,16,9,22,9, 31,7,38,9,38,14,
                  40,20,38,27,39,33, 39,39,34,40,26,40,
                  20,40,12,41,10,37, 8,30,9,18,10,12))
            for y in (18,29):
                brush((14,y, 16,y+1,17,y+4,18,y+4, 21,y+3,21,y-1,23,y-2), 5, soft)
                brush((27,y+2, 30,y+2,32,y+1,34,y+2), 4, soft)
        case "phrase_link":
            brush((27,15, 30,10,38,12,39,19, 40,23,36,28,31,27), 9, pale)
            brush((21,32, 18,38,10,36,9,29, 8,25,12,20,17,21), 9, ink)
            brush((18,28, 21,25,25,21,31,20), 7, soft)
        case "type_text":
            fill((8,25, 7,16,15,12,25,13, 36,13,42,17,41,26,
                  40,32,31,34,23,35, 13,35,9,31,8,25))
            for x, y in ((16, 24), (24, 23), (32, 24)):
                pebble(x, y, 2, 2, soft)
        case _:
            return False
    return True

"""Shared glyph artwork for the control panel, key displays and tray icon."""

from functools import lru_cache
from math import cos, pi, sin

from PIL import Image, ImageDraw

from .phrase_marks import draw_phrase_mark


@lru_cache(maxsize=256)
def glyph(name: str, size: int, color: str | tuple[int, ...], active: bool = False) -> Image.Image:
    # Draw on a common 48-unit grid at 2× for consistent small-size strokes.
    image = Image.new("RGBA", (96, 96))
    if (name.startswith("phrase_") or name == "type_text") and draw_phrase_mark(image, name, color):
        return image.resize((size, size), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)

    def box(bounds, radius=4, filled=False):
        draw.rounded_rectangle(tuple(v * 2 for v in bounds), radius * 2,
                               outline=color, fill=color if filled else None, width=5)

    def circle(bounds, filled=False):
        draw.ellipse(tuple(v * 2 for v in bounds), outline=color,
                     fill=color if filled else None, width=5)

    def line(*points, width=5):
        coords = [(x * 2, y * 2) for x, y in points]
        draw.line(coords, fill=color, width=width, joint="curve")
        r = width // 2
        for x, y in (coords[0], coords[-1]):
            draw.ellipse((x - r, y - r, x + r, y + r), fill=color)

    def arc(bounds, start, end):
        draw.arc(tuple(v * 2 for v in bounds), start, end, fill=color, width=5)

    match name:
        case "brand" | "editor":
            for y in (9, 21):
                for x in (5, 18, 31):
                    box((x, y, x + 10, y + 8), 2, filled=name == "brand" and x != 31)
            line((7, 37), (22, 37))
            line((29, 37), (40, 37))
        case "settings":
            for x, y in ((10, 18), (24, 29), (38, 14)):
                line((x, 7), (x, y - 5))
                line((x, y + 5), (x, 41))
                line((x - 4, y), (x + 4, y))
        case "logs":
            box((10, 6, 38, 42))
            for y, end in ((16, 31), (24, 31), (32, 25)):
                line((17, y), (end, y))
        case "search":
            circle((8, 8, 31, 31))
            line((29, 29), (40, 40))
        case "obs_scene":
            box((5, 10, 43, 38), 5)
            line((18, 32), (24, 19), (30, 32))
            circle((35, 15, 39, 19), True)
        case "scene_vrc":
            box((5, 12, 43, 34), 8)
            line((24, 34), (24, 29))
            box((11, 18, 20, 25), 3, True)
            box((28, 18, 37, 25), 3, True)
        case "scene_eft":
            circle((8, 8, 40, 40))
            line((24, 5), (24, 12))
            line((24, 36), (24, 43))
            line((5, 24), (12, 24))
            line((36, 24), (43, 24))
            line((19, 29), (22, 20), (31, 17), (28, 26), (19, 29))
        case "obs_screenshot":
            # StreamDock stock motif: camera within crop marks, redrawn on our glyph grid.
            line((4, 15), (4, 7), (12, 7))
            line((36, 7), (44, 7), (44, 15))
            line((4, 33), (4, 41), (12, 41))
            line((36, 41), (44, 41), (44, 33))
            box((11, 17, 37, 34), 4)
            line((16, 17), (19, 13), (28, 13), (31, 17))
            circle((19, 20, 29, 30))
        case "obs_save_screenshot":
            # No stock save-still variant; retain the camera and add a save-to-tray mark.
            box((5, 12, 36, 33), 5)
            line((12, 12), (15, 7), (25, 7), (28, 12))
            circle((14, 16, 27, 29))
            line((37, 25), (37, 37))
            line((32, 33), (37, 38), (42, 33))
            line((29, 39), (29, 43), (45, 43), (45, 39))
        case "obs_record":
            circle((6, 6, 42, 42))
            if active:
                box((18, 18, 30, 30), 2, True)
            else:
                circle((19, 19, 29, 29), True)
        case "sys_output_toggle":
            line((5, 19), (12, 19), (21, 12), (21, 36), (12, 29), (5, 29), (5, 19))
            line((27, 19), (42, 19))
            line((38, 15), (42, 19), (38, 23))
            line((42, 30), (27, 30))
            line((31, 26), (27, 30), (31, 34))
        case "obs_record_pause":
            circle((6, 6, 42, 42))
            for x in (17, 27):
                box((x, 14, x + 4, 34), 2, True)
        case "obs_stream":
            circle((20, 20, 28, 28), True)
            for offset in (0, 7):
                bounds = (12 - offset, 12 - offset, 36 + offset, 36 + offset)
                arc(bounds, 135, 225)
                arc(bounds, -45, 45)
            line((24, 29), (24, 41))
        case "obs_vcam":
            box((5, 12, 30, 36), 5, active)
            line((30, 21), (42, 15), (42, 33), (30, 27))
        case "obs_mic_toggle":
            box((12, 6, 23, 26), 5)
            arc((7, 14, 28, 34), 0, 180)
            line((17, 34), (17, 40))
            line((12, 40), (22, 40))
            line((31, 15), (43, 15))
            line((39, 11), (43, 15), (39, 19))
            line((43, 27), (31, 27))
            line((35, 23), (31, 27), (35, 31))
        case "discord_mute" | "sys_mic" | "sys_mic_mute":
            box((18, 6, 30, 28), 6)
            arc((12, 14, 36, 34), 0, 180)
            line((24, 34), (24, 41))
            line((17, 41), (31, 41))
        case "discord_deaf":
            arc((8, 8, 40, 40), 180, 360)
            box((7, 22, 16, 37), 3)
            box((32, 22, 41, 37), 3)
        case "player_prev" | "player_next" | "player_back" | "player_forward":
            left = name in {"player_prev", "player_back"}
            a, b = (33, 15) if left else (15, 33)
            line((a, 11), (b, 24), (a, 37), (a, 11))
            if name in {"player_prev", "player_next"}:
                x = 9 if left else 39
                line((x, 13), (x, 35))
            else:
                line((b, 24), (39 if left else 9, 24))
        case "player_pause":
            for x in (15, 28):
                box((x, 10, x + 5, 38), 2, True)
        case "player_stop":
            box((12, 12, 36, 36), 5, True)
        case "player_now":
            circle((7, 7, 41, 41))
            circle((14, 25, 24, 34), True)
            line((23, 29), (23, 14), (33, 17))
        case "player_volume_down" | "player_volume_up":
            line((6, 19), (12, 19), (21, 12), (21, 36), (12, 29), (6, 29), (6, 19))
            line((28, 24), (42, 24))
            if name == "player_volume_up":
                line((35, 17), (35, 31))
        case "knob_player_seek":
            circle((7, 7, 41, 41))
            line((24, 13), (24, 24), (31, 29))
        case "knob_media" | "knob_player_track" | "player_toggle":
            line((10, 9), (31, 24), (10, 39), (10, 9))
            line((37, 13), (37, 35))
        case "sys_speaker" | "sys_speaker_mute" | "obs_mute" | "obs_input_gain":
            line((6, 19), (13, 19), (23, 11), (23, 37), (13, 29), (6, 29), (6, 19))
            if not active:
                arc((21, 14, 37, 34), -58, 58)
                arc((15, 8, 43, 40), -53, 53)
        case "coding_dsh":
            # Whale silhouette redrawn on the shared glyph grid.
            draw.ellipse((13, 36, 80, 76), fill=color)
            draw.polygon([(52, 63), (71, 48), (70, 35), (79, 40), (87, 33),
                          (84, 46), (75, 61), (66, 71)], fill=color)
            draw.ellipse((27, 46, 33, 52), fill=(0, 0, 0, 0))
            line((17, 14), (20, 17), (20, 20), width=4)
            line((26, 15), (23, 18), width=4)
        case "coding_claude":
            # Irregular sunburst, kept thick enough for the LCD.
            for degrees, radius in ((-97, 20), (-68, 16), (-39, 20), (-13, 16),
                                    (16, 19), (48, 21), (77, 17), (107, 19),
                                    (139, 17), (169, 20), (197, 17), (228, 19)):
                angle = degrees * pi / 180
                line((24, 24), (24 + cos(angle) * radius, 24 + sin(angle) * radius), width=7)
        case "coding_codex":
            # Cloud terminal: a legible silhouette even without the wordmark.
            draw.rounded_rectangle((10, 31, 86, 75), 20, fill=color)
            draw.ellipse((20, 22, 51, 58), fill=color)
            draw.ellipse((41, 15, 76, 58), fill=color)
            ink = (41, 35, 68, 255)
            draw.line([(28, 45), (40, 54), (28, 63)], fill=ink, width=5, joint="curve")
            draw.line([(48, 62), (65, 62)], fill=ink, width=5)
        case "coding_agy":
            # One flowing, crossbar-free arch. Mask keeps the pastel blend seamless.
            mask = Image.new("L", image.size)
            m = ImageDraw.Draw(mask)
            points = []
            for a, b, c, d in (((13, 71), (25, 70), (34, 23), (48, 23)),
                                ((48, 23), (62, 23), (71, 70), (83, 71))):
                for i in range(19):
                    t = i / 18
                    u = 1 - t
                    points.append(tuple(round(u**3*a[j] + 3*u*u*t*b[j] +
                                              3*u*t*t*c[j] + t**3*d[j]) for j in (0, 1)))
            m.line(points, fill=255, width=13, joint="curve")
            for x, y in (points[0], points[-1]):
                m.ellipse((x-6, y-6, x+6, y+6), fill=255)
            gradient = Image.new("RGB", image.size)
            g = ImageDraw.Draw(gradient)
            blue, lavender, apricot = (115, 174, 255), (198, 166, 255), (250, 181, 142)
            for x in range(96):
                a, b = (blue, lavender) if x <= 48 else (lavender, apricot)
                t = (x if x <= 48 else x-48) / 48
                g.line((x, 0, x, 95), fill=tuple(round(v+(w-v)*t) for v, w in zip(a,b)))
            image.paste(gradient, (0, 0), mask)
        # Coding shortcuts: a single simple mark per key. No document/app pictograms.
        case "page_next" | "page_prev" | "page_goto" | "page_switch":
            box((10, 7, 39, 36))
            line((5, 17), (5, 41), (29, 41))
            x0, x1 = (32, 17) if name == "page_prev" else (17, 32)
            tip_back = 7 if name == "page_prev" else -7
            line((x0, 22), (x1, 22))
            line((x1 + tip_back, 15), (x1, 22), (x1 + tip_back, 29))
        case "brightness":
            circle((16, 16, 32, 32))
            for x, y in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                line((24 + 15 * x, 24 + 15 * y), (24 + 20 * x, 24 + 20 * y))
            for x, y in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                line((24 + 11 * x, 24 + 11 * y), (24 + 14 * x, 24 + 14 * y))
        case "hotkey" | "knob_hotkey":
            box((5, 12, 43, 36), 5)
            for x in (12, 20, 28, 36):
                line((x, 20), (x, 20))
            line((14, 28), (34, 28))
        case "open_url":
            circle((6, 6, 42, 42))
            circle((15, 6, 33, 42))
            line((7, 24), (41, 24))
        case "open_app":
            box((6, 11, 42, 39), 4)
            line((7, 19), (41, 19))
            line((19, 32), (29, 24), (29, 31))
        case "knob_test" | "knob_test_toggle" | "knob_reset_all":
            circle((8, 8, 40, 40))
            line((24, 24), (31, 16))
            circle((22, 22, 26, 26), True)
        case _:
            for bounds, start, end in (
                ((9, 9, 19, 19), 180, 270), ((29, 9, 39, 19), 270, 360),
                ((9, 29, 19, 39), 90, 180), ((29, 29, 39, 39), 0, 90),
            ):
                arc(bounds, start, end)
            line((19, 24), (29, 24))

    if active and name in {"discord_mute", "discord_deaf", "sys_mic", "sys_mic_mute",
                           "sys_speaker", "sys_speaker_mute", "obs_mute"}:
        draw.line((18, 18, 78, 78), fill=(0, 0, 0, 0), width=13)
        line((9, 9), (39, 39))
    return image.resize((size, size), Image.Resampling.LANCZOS)


def brand_icon(size: int) -> Image.Image:
    icon = Image.new("RGBA", (96, 96))
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((1, 1, 94, 94), radius=28, fill="#d0bcff")
    icon.alpha_composite(glyph("brand", 74, "#381e72"), (11, 11))
    return icon.resize((size, size), Image.Resampling.LANCZOS)

"""Export the built-in action artwork for use as custom icon files."""

from pathlib import Path

from PIL import Image

from .actions import KEY_ACTIONS, KNOB_ACTIONS
from .glyphs import glyph


def generate_default_icons(out_dir: Path) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    names = {
        "obs_screenshot": ("obs_screenshot", False),
        "page_next": ("page_next", False),
        "scene_vrc": ("scene_vrc", False),
        "scene_eft": ("scene_eft", False),
    }
    for action in ("obs_record", "discord_mute", "discord_deaf", "obs_stream", "obs_vcam"):
        names[f"{action}_idle"] = (action, False)
        names[f"{action}_active"] = (action, True)
    for action in KEY_ACTIONS + KNOB_ACTIONS:
        names.setdefault(action["id"], (action["id"], False))

    result = {}
    for name, (action, active) in names.items():
        bg = "#4a405f" if active else "#211f27"
        fg = "#f0e6ff" if active else "#d0bcff"
        image = Image.new("RGB", (112, 112), bg)
        artwork = glyph(action, 48, fg, active)
        image.paste(artwork, (32, 19), artwork)
        path = out_dir / f"{name}.png"
        image.save(path)
        result[path.name] = str(path)
    return result


if __name__ == "__main__":
    out = Path(__file__).resolve().parent.parent / "assets" / "icons"
    print(f"Generated {len(generate_default_icons(out))} icons in {out}")

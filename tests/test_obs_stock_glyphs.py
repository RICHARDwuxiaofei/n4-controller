from src.glyphs import glyph


def test_stock_motifs_are_distinct_and_transparent():
    accent = (222, 213, 245)
    keys = ("obs_screenshot", "obs_save_screenshot", "obs_record", "sys_output_toggle")
    pics = {name: glyph(name, 96, accent) for name in keys}
    assert len({image.tobytes() for image in pics.values()}) == len(keys)
    assert all(pic.getpixel((0, 0))[3] == 0 for pic in pics.values())
    screenshot = pics["obs_screenshot"]
    for x, y in ((8, 14), (88, 14), (8, 82), (88, 82)):
        assert screenshot.getpixel((x, y))[3] == 255
    assert pics["obs_save_screenshot"].getpixel((74, 86))[3] == 255  # save tray
    assert pics["obs_record"].getpixel((48, 48))[3] == 255
    assert pics["obs_record"].getpixel((48, 25))[3] == 0
    assert pics["obs_record"].tobytes() != glyph("obs_record", 96, accent, True).tobytes()
    assert glyph("scene_vrc", 96, accent).tobytes() != glyph("scene_eft", 96, accent).tobytes()

from io import BytesIO

from PIL import Image

from src.renderer import render_strip_meter


def restore(jpeg):
    with Image.open(BytesIO(jpeg)) as im:
        return im.rotate(180).convert("RGB")


def test_page_indicator_draws_ordinal_dots_instead_of_volume_bar():
    page = restore(render_strip_meter("Pages", 0, accent=(180,120,255), page_dots=(1,3)))
    vol = restore(render_strip_meter("Volume", 100, accent=(180,120,255)))
    mid = 95
    channel = lambda im, x, y: im.getpixel((x,y))[2]
    # The selected center is solid and the adjacent page centers remain hollow.
    assert channel(page, 88, mid) > 155
    assert channel(page, 70, mid) < 100
    assert channel(page, 106, mid) < 100
    assert max(channel(page, 70, y) for y in range(87,95)) > channel(page, 24, 91) + 25
    assert max(channel(page, 106, y) for y in range(87,95)) > channel(page, 24, 91) + 25
    assert channel(vol, 24, mid) > channel(page, 24, mid) + 80


def test_single_page_has_one_active_center():
    page = restore(render_strip_meter("Page", 0, page_dots=(0,1)))
    assert page.getpixel((88,95))[2] > 145
    assert page.getpixel((70,95))[2] < 95

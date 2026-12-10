from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from app import N4App
from src import protocol
from src.device import StreamDock
from src.lyrics_feed import FULL_SIZE, LyricFeed, blank_banner, encode_banner, make_canvas


def fixture(two=False):
    frame = Image.new("RGB",(950,178))
    d=ImageDraw.Draw(frame)
    for x in range(120, 780, 46):
        # CJK-like close disconnected strokes; the renderer must not look for word spaces.
        d.rectangle((x,40,x+40,71), fill=(246,147,183))
        d.rectangle((x+10,45,x+16,65), fill=(12,12,12))
    if two:
        for x in range(210, 655, 38):
            d.rectangle((x,108,x+24,137), fill=(180,220,252))
    return frame


def test_cjk_line_uses_full_canvas_and_during_jpeg_remains_intact():
    canvas=make_canvas(fixture(),full_width=True)
    assert canvas.size == FULL_SIZE == (800,112)
    encoded=encode_banner(canvas)
    assert 500 < len(encoded) <= protocol.FULL_STRIP_JPEG_LIMIT
    im = Image.open(BytesIO(encoded)).rotate(180)
    # Physical gap positions have ink too, not synthetic empty borders.
    row=max(range(im.height),key=lambda y:sum(im.getpixel((x,y))[0]>140 for x in range(800)))
    found=[x for x in range(800) if im.getpixel((x,row))[0] > 140]
    assert found[-1]-found[0] > 600
    assert all(any(im.getpixel((x,row))[0] > 140 for x in range(p-8,p+9)) for p in (192,400,608))


def test_bilingual_frame_keeps_both_ordered_centred_rows():
    canvas=make_canvas(fixture(two=True), full_width=True)
    assert canvas.size == FULL_SIZE
    im = Image.open(BytesIO(encode_banner(canvas))).rotate(180)
    pink=[(x,y) for y in range(im.height) for x in range(im.width)
          if (rgb:=im.getpixel((x,y)))[0] > 180 and rgb[0]-rgb[1] > 50]
    blue=[(x,y) for y in range(im.height) for x in range(im.width)
          if (rgb:=im.getpixel((x,y)))[2] > 190 and rgb[2]-rgb[0] > 40]
    assert pink and blue
    assert max(y for _,y in pink) < min(y for _,y in blue)
    for points in (pink,blue):
        xs=[x for x,_ in points]
        assert abs((max(xs)+min(xs))/2 - 399.5) < 5


def test_fresh_frame_emits_one_wide_jpeg_and_off_releases_last_frame():
    feed=LyricFeed(lambda: fixture(two=True),full_width=True)
    feed._enabled=True
    feed._sample(feed._epoch)
    blob=feed.current()
    assert isinstance(blob,bytes)
    feed._sample(feed._epoch)
    assert feed.current() is blob
    feed.pause()
    assert feed.current() is None


def test_full_width_writes_only_volatile_slot_one_and_checks_transport():
    sd=StreamDock(0x6602,0x1001)
    blob=encode_banner(make_canvas(fixture(),full_width=True))
    writes=[]
    sd.write=lambda b: writes.append(b) or 1025
    sd.set_strip_banner(blob)
    assert writes[0] == protocol.image_header(len(blob),1)
    assert b"".join(writes[1:-1])[:len(blob)] == blob
    assert writes[-1] == protocol.refresh()
    assert not any(w.startswith(b"CRT\x00\x00LOG") for w in writes)
    with pytest.raises(ValueError):
        StreamDock(0x5548,0x1008).set_strip_banner(blob)
    sd.write=lambda _: 0
    with pytest.raises(OSError):
        sd.set_strip_banner(blob)


def test_banner_dedup_and_full_black_erase_before_ordinary_meters():
    a=N4App.__new__(N4App)
    a._is_player_page=lambda: True
    a.show_lyrics=True
    a._lyric_strips=encode_banner(make_canvas(fixture(),full_width=True))
    events=[]
    class Dock:
        def set_strip_banner(self,img,refresh=True):
            events.append(("banner",img,refresh))
        def refresh(self):
            events.append(("refresh",))
    dock=Dock()
    # Knob input doesn't paint a quadrant on top of a full-width lyric.
    a.render_strip_slot(dock,2)
    assert not events
    a.render_all_strips(dock,refresh=False)
    a.render_all_strips(dock,refresh=False)
    assert events == [("banner",a._lyric_strips,False)]
    a._lyric_strips=None
    a.render_strip_slot=lambda _d,i,refresh:events.append(("tile",i,refresh))
    a.render_all_strips(dock)
    assert events[1:] == [("banner",blank_banner(),True),
                           *[("tile",i,False) for i in range(1,5)], ("refresh",)]
    assert a._painted_banner is None
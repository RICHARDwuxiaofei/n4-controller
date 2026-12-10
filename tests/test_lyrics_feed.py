from io import BytesIO
from types import SimpleNamespace
from threading import Event, Thread

from PIL import Image, ImageDraw
import pytest

from app import N4App
from src.lyrics_feed import LyricFeed, SIZE, STRIP_MARGIN, encode_strips, is_cloudmusic_session, make_canvas
from src.media_panel import MediaState


def fixture_frame():
    image = Image.new("RGB", (1250, 180))
    draw = ImageDraw.Draw(image)
    for x in range(140, 1100, 48):
        draw.rectangle((x, 42, x+34, 71), fill=(242, 180, 190))
    for x in range(240, 1050, 45):
        draw.rectangle((x, 105, x+28, 134), fill=(221, 221, 221))
    return image


def test_two_lyric_rows_mirror_across_four_correctly_oriented_slices():
    canvas = make_canvas(fixture_frame())
    assert canvas.size == SIZE == (704, 112)
    tiles = encode_strips(canvas)
    assert len(tiles) == 4
    reconstructed = Image.new("RGB", SIZE)
    for i, jpg in enumerate(tiles):
        with Image.open(BytesIO(jpg)) as tile:
            assert tile.size == (176,112)
            reversed_tile = tile.rotate(180)
            reconstructed.paste(reversed_tile, (176 * i, 0))
    pink = [(x,y) for y in range(112) for x in range(704)
            if reconstructed.getpixel((x,y))[0] > 185 and reconstructed.getpixel((x,y))[1] < 205]
    assert pink and min(y for x,y in pink) < 30
    for boundary in (0,176,352,528,704):
        for x in range(max(0,boundary-STRIP_MARGIN),min(704,boundary+STRIP_MARGIN)):
            assert max(reconstructed.getpixel((x,y))[0] for y in range(112)) < 45
    for y_min, y_max, expected in ((0,56,20),(56,112,18)):
        y = max(range(y_min,y_max),
                key=lambda yy: sum(reconstructed.getpixel((x,yy))[0] > 185 for x in range(704)))
        columns = [reconstructed.getpixel((x,y))[0] > 185 for x in range(704)]
        count = sum(now and not prev for prev,now in zip([False] + columns,columns))
        assert count == expected
    assert max(x for x,y in pink) - min(x for x,y in pink) > 500
    assert reconstructed.getpixel((0,0))[0] < 20


def test_blank_unusable_or_border_artifacts_do_not_replace_meters():
    assert make_canvas(Image.new("RGB", (240,80))) is None
    assert make_canvas(Image.new("RGB", (4000,100))) is None
    image = fixture_frame()
    image.putpixel((0,0),(100,110,90))
    assert make_canvas(image) is None


def test_frame_cache_reuses_identical_images_and_expires_after_capture_stops():
    now = [10.]
    seen = [fixture_frame()]
    feed = LyricFeed(lambda: seen[0], lambda: now[0])
    assert feed.current() is None
    feed._enabled = True
    feed._sample(feed._epoch)
    first = feed.current()
    assert first is not None
    now[0] += .75
    feed._sample(feed._epoch)
    assert feed.current() is first
    now[0] += 2.6
    assert feed.current() is None
    seen[0] = None
    feed._sample(feed._epoch)
    assert feed.current() is None


def test_session_scope_and_no_other_player_capture():
    assert is_cloudmusic_session(r"D:\Apps\CloudMusic\cloudmusic.exe")
    assert is_cloudmusic_session("NetEase.CloudMusic")
    assert is_cloudmusic_session("")
    assert not is_cloudmusic_session("Spotify.exe")
    assert not is_cloudmusic_session("chrome")


class FakeDock:
    def __init__(self):
        self.uploads = []
        self.refresh_count = 0

    def set_strip_image(self, slot, blob, refresh):
        self.uploads.append((slot, blob, refresh))

    def refresh(self):
        self.refresh_count += 1


def test_driver_only_draws_lyrics_when_changed_then_restores_four_meters(monkeypatch):
    n4 = N4App.__new__(N4App)
    n4._current_page_data = lambda: {"name": "Player"}
    n4.media = SimpleNamespace(refresh=lambda: None, state=MediaState(source_app="cloudmusic"))
    n4._shown_media = n4.media.state
    n4.show_lyrics = True
    planned = [tuple(bytes([i]) for i in range(4))]
    n4.lyric_feed = SimpleNamespace(poll=lambda: None, current=lambda: planned[0])
    n4._lyric_strips = None
    n4._emit_snapshot = lambda: None
    n4._log = lambda _: None
    n4._key_slot = lambda _: {"action": "none"}
    def one_slot(sd, slot, refresh):
        pages = n4._player_lyrics()
        sd.set_strip_image(slot, pages[slot-1] if pages else b"meter", refresh=refresh)
    monkeypatch.setattr(n4, "render_strip_slot", one_slot)
    sd = FakeDock()
    n4._tick_player(sd)
    assert len(sd.uploads) == 4 and sd.refresh_count == 1
    n4._tick_player(sd)
    assert len(sd.uploads) == 4 and sd.refresh_count == 1
    planned[0] = None
    n4._tick_player(sd)
    assert sd.uploads[-4:] == [(i,b"meter",False) for i in (1,2,3,4)]
    assert sd.refresh_count == 2


def test_now_playing_key_can_turn_off_lyrics_without_sending_media_command():
    n4 = N4App.__new__(N4App)
    n4.page = 2
    n4.key_pressed = {5: False}
    n4._current_page_data = lambda: {"name": "Player"}
    n4._key_slot = lambda _: {"action":"player_now"}
    n4._render_single_key = lambda *args, **kwargs: None
    n4._log = lambda _: None
    n4._emit_snapshot = lambda: None
    n4.show_lyrics = True
    n4._lyric_strips = (b"a", b"b", b"c", b"d")
    calls = []
    n4.media = SimpleNamespace(refresh=lambda **kwargs: calls.append("read"), send=lambda name: pytest.fail(name))
    n4.render_all_strips = lambda _: calls.append("restore")
    n4.handle_key(None,5,True)
    n4.handle_key(None,5,False)
    assert not n4.show_lyrics and n4._lyric_strips is None
    assert calls == ["read","restore"]


def test_connected_ink_is_shrunk_intact_not_split():
    f = Image.new("RGB", (720,120))
    ImageDraw.Draw(f).rectangle((28,37,691,80), fill="white")
    im = make_canvas(f)
    projections, _ = im.convert("L").point(lambda x: 255 if x > 40 else 0).getprojection()
    assert sum(now and not prev for prev,now in zip([0] + projections,projections)) == 1
    occupied = {i // 176 for i,present in enumerate(projections) if present}
    assert len(occupied) == 1


def test_pause_cancels_inflight_capture_before_layout_and_rejects_stale_frame(monkeypatch):
    entered, release = Event(), Event()
    def read():
        entered.set()
        assert release.wait(2)
        return fixture_frame()
    feed = LyricFeed(read)
    feed._enabled = True
    thread = Thread(target=feed._sample, args=(feed._epoch,))
    monkeypatch.setattr("src.lyrics_feed.make_canvas", lambda _: pytest.fail("Hidden lyrics were laid out"))
    thread.start()
    try:
        assert entered.wait(2)
        feed.pause()
        assert feed.current() is None
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive()
    assert feed.current() is None and feed._input_signature is None
    feed._sample(0)
    assert feed.current() is None


def test_inactive_player_does_not_poll_even_if_previous_frame_exists():
    n4 = N4App.__new__(N4App)
    page = ["OBS 主页"]
    n4._current_page_data = lambda: {"name":page[0]}
    n4.show_lyrics = True
    called = []
    n4.lyric_feed = SimpleNamespace(poll=lambda: pytest.fail("Hidden lyrics captured"),
                                     pause=lambda: called.append("pause"))
    n4._shown_media = MediaState(source_app="spotify", status="playing")
    n4.media = SimpleNamespace(refresh=lambda: None, state=n4._shown_media)
    n4._lyric_strips = (b"stale",) * 4
    n4._tick_player(None)
    assert n4._lyric_strips is None
    page[0] = "Player"
    n4.show_lyrics = False
    n4._tick_player(None)
    n4.show_lyrics = True
    n4._tick_player(None)
    assert called == ["pause"] * 3


def test_unchanged_capture_refreshes_timestamp_without_layout(monkeypatch):
    feed = LyricFeed(fixture_frame)
    feed._enabled = True
    feed._sample(feed._epoch)
    first = feed.current()
    monkeypatch.setattr("src.lyrics_feed.make_canvas", lambda _: pytest.fail("Unchanged frame relaid out"))
    feed._sample(feed._epoch)
    assert first is not None and feed.current() is first

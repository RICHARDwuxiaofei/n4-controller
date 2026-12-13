from PIL import Image, ImageDraw
from src.actions import build_coding_pages, ensure_profiles, is_player_page
from src.lyrics_feed import make_canvas


def test_page_renames_preserve_roles():
    cfg = ensure_profiles({"profiles": [{"pages": [{"name": "Player"}, *build_coding_pages()]}]})
    pages = cfg["profiles"][0]["pages"]
    for i, page in enumerate(pages):
        page["name"] = f"Custom page {i}"
    again = ensure_profiles(cfg)["profiles"][0]["pages"]
    assert [page["role"] for page in again] == ["player", "coding", "coding_more"]
    assert is_player_page(again[0])
    assert not is_player_page(again[1])


def test_sparse_translation_can_touch_bottom_but_border_is_rejected():
    frame = Image.new("RGB", (400, 100), "black")
    draw = ImageDraw.Draw(frame)
    for x in range(116, 270, 20):
        draw.rectangle((x, 31, x + 9, 49), fill="white")
        draw.rectangle((x + 12, 83, x + 16, 99), fill="orange")
    assert make_canvas(frame, full_width=True).size == (800, 112)
    draw.rectangle((5, 99, 395, 99), fill="white")
    assert make_canvas(frame, full_width=True) is None

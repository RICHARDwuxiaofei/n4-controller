from src.actions import KEY_ACTION_MAP, ensure_profiles, build_coding_pages
from src.config import DEFAULTS
from src.obs_mic_pair import RAZER_MIC, VD_MIC
from src.output_pair import FIRST_OUTPUT, SECOND_OUTPUT

def test_neutral_profiles_and_actions_remain_available():
    profiles = ensure_profiles({})["profiles"]
    assert [p["name"] for p in profiles[0]["pages"]] == ["控制", "Player"]
    assert {"discord_mute", "discord_deaf", "obs_mic_toggle", "sys_output_toggle", "type_text"} <= KEY_ACTION_MAP.keys()
    assert build_coding_pages()
    assert not any((RAZER_MIC,VD_MIC,FIRST_OUTPUT,SECOND_OUTPUT))
    assert not DEFAULTS["obs"]["password"]
    assert not any(DEFAULTS["discord"][name] for name in ("client_id","client_secret","access_token"))

def test_no_layout_is_injected_into_existing_profile():
    cfg=ensure_profiles({"profiles":[{"name":"Local", "pages":[{"name":"OBS 主页", "keys":{"4":{"action":"type_text","params":{"text":"local phrase"}}}}]}]})
    page=cfg["profiles"][0]["pages"][0]
    assert len(cfg["profiles"][0]["pages"]) == 1
    assert page["keys"]["4"]["params"]["text"] == "local phrase"
    assert all(slot["action"]=="none" for i,slot in page["keys"].items() if i!="4")

"""按键/旋钮槽位配置模型、动作注册表与动作执行器。

复刻原厂 StreamDock 的核心操作逻辑（克制、轻量、纯 Python）：
- 多配置档（Profile，如「默认」「直播 OBS」「日常工具」）
- 每个配置档支持多页（Page 1, Page 2, ...，可增删、重命名）
- 每一页保存 10 个按键槽位（``keys["1".."10"]``）+ 4 个旋钮槽位（``knobs["1".."4"]``）
- 每个槽位可单独配置：动作类型（action）、动作参数（params）、自定义标题（label）、
  自定义配色（accent）、自定义图标路径（icon_path）
- 支持槽位之间拖拽/交换位置、复制到空位、清空槽位
- 兼容旧版 ``config.json``（若没有 ``profiles``，自动从 ``obs.scenes`` + ``icons`` 迁移出默认双页配置档）
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
from typing import Any
import webbrowser

from src.output_pair import FIRST_OUTPUT, SECOND_OUTPUT
from src.obs_mic_pair import RAZER_MIC, VD_MIC


# ---------------------------------------------------------------- 动作目录定义（供右侧动作库与属性编辑器使用）

KEY_ACTIONS: list[dict[str, Any]] = [
    {"id": "none", "group": "常用", "name": "空槽位", "desc": "未分配动作（清空按键）", "fields": []},
    {"id": "obs_scene", "group": "OBS Studio", "name": "切换场景", "desc": "切换到指定的 OBS 场景",
     "fields": [("scene", "场景名称", "text", "Scene 1")]},
    {"id": "obs_screenshot", "group": "OBS Studio", "name": "保存截图", "desc": "保存当前 OBS 输出画面截图", "fields": []},
    {"id": "obs_record", "group": "OBS Studio", "name": "录制开关", "desc": "开始 / 停止 OBS 录制", "fields": []},
    {"id": "obs_record_pause", "group": "OBS Studio", "name": "暂停录制", "desc": "暂停 / 恢复当前录制", "fields": []},
    {"id": "obs_stream", "group": "OBS Studio", "name": "推流开关", "desc": "开始 / 停止直播推流", "fields": []},
    {"id": "obs_vcam", "group": "OBS Studio", "name": "虚拟摄像头", "desc": "开启 / 关闭 OBS 虚拟摄像头", "fields": []},
    {"id": "obs_mute", "group": "OBS Studio", "name": "OBS 音频静音", "desc": "切换 OBS 指定音轨静音（如 桌面音频 / 麦克风/Aux）",
     "fields": [("input_name", "音轨名称", "text", "桌面音频")]},
    {"id": "discord_mute", "group": "Discord", "name": "闭麦开关", "desc": "切换 Discord 麦克风静音（RPC / 热键兜底）", "fields": []},
    {"id": "discord_deaf", "group": "Discord", "name": "闭耳开关", "desc": "切换 Discord 耳机静音（RPC / 热键兜底）", "fields": []},
    {"id": "obs_mic_toggle", "group": "OBS Studio", "name": "切换 OBS 麦克风",
     "desc": "仅切换指定 OBS 麦克风音源的采集设备，Windows 默认输入不变",
     "fields": [("input_name", "OBS 输入源", "text", "麦克风/Aux"),
                ("first", "麦克风 A", "text", RAZER_MIC), ("second", "麦克风 B", "text", VD_MIC)]},
    {"id": "sys_output_toggle", "group": "系统控制", "name": "切换音频输出",
     "desc": "仅在两台已连接的播放设备之间切换；不改通讯设备或麦克风",
     "fields": [("first", "播放设备 A", "text", FIRST_OUTPUT),
                ("second", "播放设备 B", "text", SECOND_OUTPUT)]},
    {"id": "sys_speaker_mute", "group": "系统控制", "name": "系统静音", "desc": "切换 Windows 默认扬声器静音", "fields": []},
    {"id": "sys_mic_mute", "group": "系统控制", "name": "麦克风静音", "desc": "切换 Windows 默认麦克风静音", "fields": []},
    {"id": "hotkey", "group": "系统控制", "name": "发送热键", "desc": "模拟组合键，如 ctrl+shift+m / alt+f4",
     "fields": [("combo", "快捷键组合", "text", "ctrl+shift+m")]},
    {"id": "open_url", "group": "系统控制", "name": "打开网址", "desc": "在默认浏览器打开指定网页",
     "fields": [("url", "网址 URL", "text", "https://")]},
    {"id": "open_app", "group": "系统控制", "name": "打开程序/文件", "desc": "启动应用、文件或文件夹",
     "fields": [("target", "程序或路径", "path", "")]},
    {"id": "page_next", "group": "页面导航", "name": "下一页", "desc": "切换到当前配置档的下一页", "fields": []},
    {"id": "page_prev", "group": "页面导航", "name": "上一页", "desc": "切换到当前配置档的上一页", "fields": []},
    {"id": "page_goto", "group": "页面导航", "name": "跳到指定页", "desc": "跳转到指定页码（从 1 开始）",
     "fields": [("page", "目标页码 (1..N)", "int", 1)]},
    {"id": "knob_test_toggle", "group": "调试", "name": "测试开关", "desc": "联动旋钮测试页触发翻转",
     "fields": [("knob", "对应旋钮 (1~4)", "int", 1)]},
    {"id": "knob_reset_all", "group": "调试", "name": "旋钮归 50%", "desc": "把 4 个测试旋钮重置回 50%", "fields": []},
]

PLAYER_KEY_DOCS = [
    ("player_prev", "上一首", "切到上一首"),
    ("player_toggle", "播放／暂停", "播放或暂停 Windows 当前媒体"),
    ("player_next", "下一首", "切到下一首"),
    ("player_stop", "停止播放", "停止当前媒体（由应用支持情况决定）"),
    ("player_now", "正在播放", "显示曲名；在 Player 页按下切换歌词和旋钮信息"),
    ("player_back", "后退 10 秒", "支持进度跳转时后退 10 秒"),
    ("player_forward", "前进 10 秒", "支持进度跳转时前进 10 秒"),
    ("player_volume_down", "音量 −", "降低当前 Windows 输出音量"),
    ("player_volume_up", "音量 ＋", "提高当前 Windows 输出音量"),
]
KEY_ACTIONS.extend({"id": action, "group": "Player", "name": name, "desc": desc, "fields": []}
                   for action, name, desc in PLAYER_KEY_DOCS)

CODING_PAGE_NAME = "写代码"
CODING_MORE_NAME = "更多短语"
CODING_TOOLS = {
    "coding_dsh": ("DSH", (103, 144, 255)),
    "coding_claude": ("Claude", (227, 143, 107)),
    "coding_codex": ("Codex", (160, 143, 251)),
    "coding_agy": ("AGY", (115, 185, 245)),
}
_CODING_PHRASES = (
    ("继续", "Continue.", "phrase_continue", (92, 151, 239)),
    ("重试", "Please retry.", "phrase_retry", (228, 170, 98)),
)
_CODING_MORE_PHRASES = (
    ("运行测试", "Run the tests.", "phrase_check", (116, 190, 150)),
    ("查看变更", "Review the changes.", "phrase_review", (112, 161, 228)),
    ("总结", "Summarize the result.", "phrase_report", (162, 145, 224)),
)
CODING_PHRASE_GLYPHS = {caption: glyph for caption, _, glyph, _ in
                        (*_CODING_PHRASES, *_CODING_MORE_PHRASES)}
KEY_ACTIONS.append({
    "id": "type_text", "group": "写代码", "name": "输入短语",
    "desc": "把文字输入当前光标处，不按回车、不发送、不用剪贴板",
    "fields": [("text", "输入文字", "text", "")],
})
KEY_ACTIONS.extend(
    {"id": action, "group": "写代码", "name": name + " 图标",
     "desc": "仅显示工具图标，不启动程序、不切换窗口", "fields": []}
    for action, (name, _) in CODING_TOOLS.items()
)

KNOB_ACTIONS: list[dict[str, Any]] = [
    {"id": "none", "group": "常用", "name": "空旋钮", "desc": "不绑定动作", "fields": []},
    {"id": "sys_speaker", "group": "系统控制", "name": "系统音量", "desc": "旋转调主音量，按下静音", "fields": []},
    {"id": "sys_mic", "group": "系统控制", "name": "麦克风音量", "desc": "旋转调麦克风，按下静音", "fields": []},
    {"id": "brightness", "group": "硬件显示", "name": "屏幕亮度", "desc": "旋转调 N4 亮度，按下切换 20%/75%", "fields": []},
    {"id": "page_switch", "group": "页面导航", "name": "切换页面", "desc": "旋转切换上一页/下一页，按下回第 1 页", "fields": []},
    {"id": "knob_hotkey", "group": "系统控制", "name": "旋钮热键", "desc": "左转/右转/按下分别发不同热键（如缩放/撤销）",
     "fields": [
         ("left_combo", "逆时针热键", "text", "ctrl+-"),
         ("right_combo", "顺时针热键", "text", "ctrl+="),
         ("press_combo", "按下热键", "text", "ctrl+0"),
     ]},
    {"id": "obs_input_gain", "group": "OBS Studio", "name": "OBS 音轨音量",
     "desc": "旋转调指定 OBS 音轨音量（每格 2 dB），按下切换该音轨静音",
     "fields": [("input_name", "音轨名称", "text", "桌面音频")]},
    {"id": "knob_media", "group": "系统控制", "name": "媒体播放",
     "desc": "逆时针上一首，顺时针下一首，按下播放或暂停", "fields": []},
    {"id": "knob_player_track", "group": "Player", "name": "切歌",
     "desc": "旋转上一首/下一首，按下播放或暂停", "fields": []},
    {"id": "knob_player_seek", "group": "Player", "name": "播放进度",
     "desc": "旋转每格跳转 10 秒，按下回到开头，须播放器支持", "fields": []},
    {"id": "knob_test", "group": "调试", "name": "1~100% 数值测试", "desc": "独立 1~100% 数值测试（配合测试按键）", "fields": []},
]

KNOB_ACTIONS.extend(
    {"id": action, "group": "写代码", "name": name + " 图标",
     "desc": "仅在旋钮对应条屏显示；点按和旋转不启动工具", "fields": []}
    for action, (name, _) in CODING_TOOLS.items()
)

KEY_ACTION_MAP: dict[str, dict[str, Any]] = {a["id"]: a for a in KEY_ACTIONS}
KNOB_ACTION_MAP: dict[str, dict[str, Any]] = {a["id"]: a for a in KNOB_ACTIONS}
KEY_TEXT_MODES = {"full": "标题和副标题", "title": "仅标题", "icon": "仅图标"}

ACCENT_PRESETS: list[tuple[str, list[int]]] = [
    ("天蓝", [70, 175, 255]),
    ("琥珀", [255, 165, 45]),
    ("翠绿", [95, 210, 130]),
    ("紫罗兰", [180, 120, 255]),
    ("青色", [60, 200, 210]),
    ("正红", [235, 65, 65]),
    ("金黄", [245, 190, 45]),
    ("洋红", [230, 80, 150]),
    ("Discord蓝", [88, 101, 242]),
    ("截图青", [56, 190, 203]),
    ("存档紫", [158, 120, 241]),
    ("录制红", [246, 100, 115]),
]


def empty_slot(kind: str = "key") -> dict[str, Any]:
    return {
        "action": "none",
        "label": "",
        "sub": "",
        "icon": "",
        "icon_active": "",
        "accent": [70, 175, 255],
        "params": {},
    }


def make_slot(
    action: str,
    *,
    label: str = "",
    sub: str = "",
    icon: str = "",
    icon_active: str = "",
    accent: list[int] | tuple[int, int, int] = (70, 175, 255),
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "action": action,
        "label": label,
        "sub": sub,
        "icon": icon,
        "icon_active": icon_active,
        "accent": [int(accent[0]), int(accent[1]), int(accent[2])],
        "params": dict(params or {}),
    }


def _apply_obs_home_key_style(keys: dict[str, dict[str, Any]]) -> None:
    """Only set defaults on OBS home capture keys with no explicit display preference."""
    for slot in keys.values():
        action, label = slot.get("action"), slot.get("label", "").strip()
        if "text_mode" in slot:
            continue
        if action == "obs_screenshot" and label in {"", "截图", "保存截图"}:
            color = [158, 120, 241] if label == "保存截图" else [56, 190, 203]
            old_colors = ([60, 200, 210], [70, 175, 255])
        elif action == "obs_record" and label in {"", "录制"}:
            color = [246, 100, 115]
            old_colors = ([235, 65, 65], [70, 175, 255])
        else:
            continue
        slot["text_mode"] = "icon"
        if slot.get("accent") in old_colors:
            slot["accent"] = color


def _utility_knobs() -> dict[str, dict[str, Any]]:
    return {
        "1": make_slot("obs_input_gain", label="OBS 桌面音", accent=(56, 190, 203),
                       params={"input_name": "桌面音频"}),
        "2": make_slot("obs_input_gain", label="OBS 麦克风", accent=(246, 100, 115),
                       params={"input_name": "麦克风/Aux"}),
        "3": make_slot("knob_media", label="媒体播放", accent=(158, 120, 241)),
        "4": make_slot("page_switch", label="切页", accent=(102, 187, 106)),
    }


def _upgrade_test_knobs(knobs: dict[str, dict[str, Any]]) -> None:
    for key, replacement in _utility_knobs().items():
        slot = knobs[key]
        # Only replace the stock test bindings; keep user-created actions and settings.
        if (slot["action"] == "knob_test" and slot["label"] == f"旋钮{key}"
                and not (slot["params"] or slot["sub"] or slot["icon"] or slot["icon_active"])):
            knobs[key] = replacement


def build_utility_knob_spec(
    slot: dict[str, Any], *, connected: bool, levels: dict[str, float | None],
    muted_inputs: dict[str, bool], pressed: bool = False, media=None,
) -> dict[str, Any] | None:
    action = slot.get("action")
    if action not in {"obs_input_gain", "knob_media", "knob_player_track", "knob_player_seek"}:
        return None
    label = (slot.get("label") or "").strip()
    spec = dict(accent=tuple(slot.get("accent") or [158, 120, 241]),
                pressed=pressed, glyph_name=action)
    if action == "knob_player_track":
        return dict(spec, label=label or "切歌", percent=0,
                    value_text=(media.status_text if media and media.title else "旋转换曲"))
    if action == "knob_player_seek":
        detail = media.timeline_text if media and media.duration else "无进度"
        if media and media.duration and not media.can_seek:
            detail = "仅显示"
        return dict(spec, label=label or "播放进度", percent=media.progress if media else 0, value_text=detail)
    if action == "knob_media":
        return dict(spec, label=label or "媒体播放", percent=0, value_text="播放/暂停" if pressed else "旋转换曲")
    name = str((slot.get("params") or {}).get("input_name") or "").strip()
    level = levels.get(name) if connected else None
    muted = connected and muted_inputs.get(name, False)
    if not connected:
        value = "未连 OBS"
    elif muted:
        value = "静音"
    elif name in levels and level is None:
        value = "音轨不可用"
    elif level is None:
        value = "旋转调音"
    else:
        value = f"{level:+.0f} dB"
    percent = 0 if level is None else max(0, min(100, round((level + 60) * 100 / 60)))
    return dict(spec, label=label or name or "OBS 音轨", percent=percent, value_text=value, muted=muted)


def build_default_profiles(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Ship only a generic starter; bindings are user-local."""
    keys = {"10": make_slot("page_next", label="下一页")}
    knobs = {"1": make_slot("sys_speaker", label="系统音量")}
    return [{"name": "示例", "pages": [{"name": "控制", "keys": keys, "knobs": knobs},
                                      build_player_page()]}]


def is_player_page(page: dict[str, Any]) -> bool:
    return page.get("role") == "player" or str(page.get("name", "")).strip().casefold() == "player"


def build_player_page() -> dict[str, Any]:
    purple, cyan, mint = (158, 120, 241), (56, 190, 203), (95, 210, 130)
    keys = {str(i): make_slot(action, label=label, accent=purple if i <= 4 else cyan)
            for i, (action, label, _) in enumerate(PLAYER_KEY_DOCS, 1)}
    keys["10"] = make_slot("page_goto", label="返回首页", accent=mint, params={"page": 1})
    knobs = {
        "1": make_slot("sys_speaker", label="系统音量", accent=mint),
        "2": make_slot("knob_player_track", label="切歌", accent=purple),
        "3": make_slot("knob_player_seek", label="播放进度", accent=cyan),
        "4": make_slot("page_switch", label="切页", accent=(102, 187, 106)),
    }
    return {"name": "Player", "role": "player", "keys": keys, "knobs": knobs}


def _coding_phrase_slot(caption: str, phrase: str, color: tuple[int, int, int]) -> dict[str, Any]:
    return dict(make_slot("type_text", label=caption, accent=color, params={"text": phrase}),
                text_mode="title")


def coding_phrase_presets() -> list[dict[str, Any]]:
    """Ready-to-bind action library cards for the three prioritized prompts."""
    return [
        {"id": "type_text", "group": "常用短语", "name": caption, "desc": phrase,
         "glyph": glyph, "preset_slot": _coding_phrase_slot(caption, phrase, color)}
        for caption, phrase, glyph, color in _CODING_MORE_PHRASES[:3]
    ]


def slot_from_action_def(kind: str, action_def: dict[str, Any]) -> dict[str, Any]:
    if kind == "key" and (preset := action_def.get("preset_slot")) is not None:
        return copy.deepcopy(preset)
    slot = empty_slot(kind)
    slot["action"] = action_def["id"]
    slot["label"] = "" if action_def["id"] == "none" else action_def["name"][:6]
    slot["params"] = {field[0]: field[3] for field in action_def.get("fields", [])}
    return slot


def build_coding_pages(*, prioritize: bool = True) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    primary, more = _CODING_PHRASES, _CODING_MORE_PHRASES
    if prioritize:
        primary, more = primary[:5] + more[:3] + primary[8:], primary[5:8] + more[3:]
    for secondary, phrases in enumerate((primary, more)):
        keys = {
            str(i): _coding_phrase_slot(caption, phrase, color)
            for i, (caption, phrase, _, color) in enumerate(phrases, 1)
        }
        keys["10"] = dict(make_slot("page_prev" if secondary else "page_next",
                                   label="常用短语" if secondary else "更多短语",
                                   accent=(175, 162, 215)), text_mode="title")
        knobs = {str(i): make_slot(action, label=name, accent=color)
                 for i, (action, (name, color)) in enumerate(CODING_TOOLS.items(), 1)}
        pages.append({"name": CODING_MORE_NAME if secondary else CODING_PAGE_NAME,
                      "role": "coding_more" if secondary else "coding",
                      "keys": keys, "knobs": knobs})
    return pages


def ensure_profiles(cfg: dict[str, Any]) -> dict[str, Any]:
    """Normalize slot shapes; never inject example bindings into personal profiles."""
    profiles = cfg.get("profiles")
    if not isinstance(profiles, list) or not any(isinstance(prof, dict) for prof in profiles):
        profiles = build_default_profiles(cfg)
    normalized = []
    for idx, prof in enumerate(profiles):
        if not isinstance(prof, dict):
            continue
        pages = prof.get("pages")
        if not isinstance(pages, list) or not any(isinstance(page, dict) for page in pages):
            pages = [{"name": "控制", "keys": {}, "knobs": {}}]
        norm_pages = []
        for page_idx, page in enumerate(pages):
            if not isinstance(page, dict):
                continue
            keys, knobs = page.get("keys"), page.get("knobs")
            if not isinstance(keys, dict):
                keys = {}
            if not isinstance(knobs, dict):
                knobs = {}
            page_name = str(page.get("name") or f"第 {page_idx + 1} 页")
            normalized_page = {
                "name": page_name,
                "keys": {str(i): _normalize_slot(keys.get(str(i)), "key") for i in range(1, 11)},
                "knobs": {str(i): _normalize_slot(knobs.get(str(i)), "knob") for i in range(1, 5)},
            }
            if is_player_page(page):
                normalized_page["role"] = "player"
            elif page.get("role") in ("coding", "coding_more"):
                normalized_page["role"] = page["role"]
            elif page_name in (CODING_PAGE_NAME, CODING_MORE_NAME):
                normalized_page["role"] = "coding" if page_name == CODING_PAGE_NAME else "coding_more"
            norm_pages.append(normalized_page)
        normalized.append({"name": str(prof.get("name") or f"方案 {idx + 1}"), "pages": norm_pages})
    cfg["profiles"] = normalized
    try:
        active = int(cfg.get("active_profile", 0))
    except (ValueError, TypeError):
        active = 0
    cfg["active_profile"] = active if 0 <= active < len(normalized) else 0
    return cfg


def _normalize_slot(raw: Any, kind: str) -> dict[str, Any]:
    base = empty_slot(kind)
    if not isinstance(raw, dict):
        return base
    base["action"] = str(raw.get("action") or "none")
    base["label"] = str(raw.get("label") or "")
    base["sub"] = str(raw.get("sub") or "")
    text_mode = raw.get("text_mode")
    if kind == "key" and isinstance(text_mode, str) and text_mode in KEY_TEXT_MODES:
        base["text_mode"] = text_mode
    base["icon"] = str(raw.get("icon") or "")
    base["icon_active"] = str(raw.get("icon_active") or "")
    acc = raw.get("accent")
    if isinstance(acc, (list, tuple)) and len(acc) == 3:
        base["accent"] = [max(0, min(255, int(c))) for c in acc]
    params = raw.get("params")
    if isinstance(params, dict):
        base["params"] = copy.deepcopy(params)
    return base


def resolve_slot_icon(icon_value: str, icons_dir: str) -> Path | None:
    """支持绝对路径、相对图标目录文件名以及环境变量展开。"""
    val = (icon_value or "").strip()
    if not val:
        return None
    expanded = Path(os.path.expandvars(val))
    if expanded.is_file():
        return expanded
    root = (icons_dir or "").strip()
    if root:
        cand = Path(os.path.expandvars(root)) / val
        if cand.is_file():
            return cand
    return None


def launch_target(target: str) -> bool:
    """安全打开网址或本地应用/文件/目录。"""
    val = (target or "").strip()
    if not val:
        return False
    val = os.path.expandvars(val)
    if val.startswith(("http://", "https://")):
        return bool(webbrowser.open(val))
    if os.name == "nt":
        try:
            os.startfile(val)  # type: ignore[attr-defined]
            return True
        except OSError:
            pass
    try:
        subprocess.Popen([val], shell=False)
        return True
    except Exception:
        return False

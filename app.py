"""MBox-N4 轻量控制程序：可配置的「配置档 → 多页 → 10 按键 + 4 旋钮」控制核心。

核心结构（复刻 StreamDock 逻辑，零第三方宿主进程）：
- Profile（配置档）：可建多个方案（如 默认方案 / 游戏 / 直播），随时在 GUI 左侧切换；
- Page（页）：每个配置档支持任意多页（1, 2, 3...），通过旋钮/滑屏/按键翻页；
- 槽位动作：10 个按键 + 4 个旋钮各自独立绑定动作（OBS 场景/录制/推流/截图/静音、
  Discord 闭麦/闭耳、系统音量/麦/静音、热键、打开网址/程序、页导航、亮度、测试等），
  可在 GUI 中拖放调整位置、点击编辑参数/标题/图标/配色，并实时刷上 N4 设备。

用法：
    python app.py                      # 启动控制程序
    python app.py --knob-test          # 启动直接进入第 2 页
    python app.py --step 5             # 自定义旋钮每格步进
"""

from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from src import device as dev_mod
from src import protocol
from src.actions import (
    CODING_PHRASE_GLYPHS,
    CODING_TOOLS,
    KEY_ACTION_MAP,
    KNOB_ACTION_MAP,
    build_utility_knob_spec,
    ensure_profiles,
    is_player_page,
    launch_target,
    resolve_slot_icon,
)
from src.audio import AudioLevel, SystemAudio
from src.config import load_config
from src.discord_rpc import DiscordConfig, DiscordRPCClient, DiscordStatus
from src.hotkey import send_hotkey, send_text
from src.lyrics_feed import LyricFeed, LyricPixels, blank_banner, is_cloudmusic_session
from src.media_panel import MediaPanel, MediaState, PLAYER_COMMANDS
from src.obs_mic_pair import RAZER_MIC, VD_MIC, switch_obs_mic
from src.obs_client import OBSController, OBSStatus
from src.renderer import render_coding_strip, render_key_tile, render_strip_meter


KNOB_ACCENTS = {
    1: (66, 165, 245),   # 蓝
    2: (102, 187, 106),  # 绿
    3: (255, 167, 38),   # 橙
    4: (186, 104, 200),  # 紫
}

CODE_TO_KEY = {
    **{0x01 + i: i + 1 for i in range(5)},
    **{0x06 + i: i + 6 for i in range(5)},
}


def build_key_tile_spec(
    slot_cfg: dict[str, Any],
    *,
    obs: OBSStatus,
    discord: DiscordStatus,
    dc_fallback: bool,
    icons_dir: str,
    test_knobs: dict[int, int],
    knob_pressed: dict[int, bool],
    knob_toggled: dict[int, bool],
    pressed: bool = False,
    shot_feedback: bool = False,
    media: MediaState | None = None,
    obs_mic_note: str = "",
    use_custom_icons: bool = True,
) -> dict[str, Any]:
    """根据槽位配置与当前实时状态计算 render_key_tile 所需参数（供设备与 GUI 共用）。"""
    action = slot_cfg.get("action") or "none"
    params = slot_cfg.get("params") or {}
    custom_label = (slot_cfg.get("label") or "").strip()
    custom_sub = (slot_cfg.get("sub") or "").strip()
    text_mode = slot_cfg.get("text_mode", "full")
    show_title = text_mode != "icon"
    show_subtitle = text_mode not in ("icon", "title")
    acc_raw = slot_cfg.get("accent") or [70, 175, 255]
    accent = (int(acc_raw[0]), int(acc_raw[1]), int(acc_raw[2]))

    # Scene images identify the configured scene and take precedence over the action glyph theme.
    show_configured_icon = use_custom_icons or action == "obs_scene"
    icon_idle = resolve_slot_icon(slot_cfg.get("icon") or "", icons_dir) if show_configured_icon else None
    icon_act = resolve_slot_icon(slot_cfg.get("icon_active") or "", icons_dir) if show_configured_icon else None
    glyph_name = action

    if action == "none":
        return dict(
            title=custom_label if show_title else "",
            subtitle=custom_sub if show_subtitle else "",
            active=False,
            accent=(55, 62, 76),
            badge="",
            icon_path=icon_idle,
            pressed=pressed,
        )

    active = False
    badge = ""
    title = custom_label or (KEY_ACTION_MAP.get(action, {}).get("name") or action)
    sub = custom_sub

    if action == "obs_scene":
        scene = str(params.get("scene") or title)
        glyph_name = action
        title = custom_label or scene
        active = obs.connected and obs.current_scene == scene
        sub = sub or ("当前" if active else ("场景" if obs.connected else "未连OBS"))
        badge = "LIVE" if active else ""
    elif action == "obs_screenshot":
        title = custom_label or "截图"
        if text_mode == "icon" and custom_label == "保存截图":
            glyph_name = "obs_save_screenshot"
        active = shot_feedback
        sub = sub or ("已保存!" if shot_feedback else "OBS 截图")
    elif action == "obs_record":
        title = custom_label or "录制"
        active = obs.recording
        sub = sub or (("暂停中" if obs.record_paused else ("录制中" if obs.recording else "待机")) if obs.connected else "未连OBS")
        badge = "REC" if obs.recording else ""
    elif action == "obs_record_pause":
        title = custom_label or "暂停"
        active = obs.record_paused
        sub = sub or ("已暂停" if obs.record_paused else "录制暂停")
        badge = "PAUSE" if obs.record_paused else ""
    elif action == "obs_stream":
        title = custom_label or "推流"
        active = obs.streaming
        sub = sub or ("直播中" if obs.streaming else "未推流")
        badge = "LIVE" if obs.streaming else ""
    elif action == "obs_vcam":
        title = custom_label or "虚拟镜头"
        active = obs.virtual_cam
        sub = sub or ("开启" if obs.virtual_cam else "关闭")
        badge = "ON" if obs.virtual_cam else ""
    elif action == "obs_mute":
        inp = str(params.get("input_name") or "桌面音频")
        title = custom_label or ("桌面音" if "桌面" in inp else "OBS麦")
        is_m = obs.desktop_muted if "桌面" in inp else obs.mic_muted
        active = is_m
        sub = sub or ("已静音" if is_m else "正常")
        badge = "MUTE" if is_m else "OBS"
    elif action == "discord_mute":
        if discord.connected:
            active = bool(discord.mute)
            title = custom_label or "DC闭麦"
            sub = sub or ("已静音" if active else "正常通话")
            badge = "MUTE" if active else "RPC"
            accent = (235, 70, 75) if active else accent
        else:
            title = custom_label or "DC麦"
            sub = sub or ("热键兜底" if dc_fallback else "未连接")
            badge = "HK" if dc_fallback else "OFF"
    elif action == "discord_deaf":
        if discord.connected:
            active = bool(discord.deaf)
            title = custom_label or "DC闭耳"
            sub = sub or ("已静音" if active else "正常通话")
            badge = "MUTE" if active else "RPC"
            accent = (235, 70, 75) if active else accent
        else:
            title = custom_label or "DC耳机"
            sub = sub or ("热键兜底" if dc_fallback else "未连接")
            badge = "HK" if dc_fallback else "OFF"
    elif action == "hotkey":
        combo = str(params.get("combo") or "")
        title = custom_label or "热键"
        sub = sub or (combo or "未设置")
        badge = "KEY"
    elif action == "open_url":
        title = custom_label or "网页"
        sub = sub or str(params.get("url") or "打开链接")[:12]
        badge = "WEB"
    elif action == "open_app":
        tgt = str(params.get("target") or "")
        title = custom_label or (Path(tgt).stem[:8] if tgt else "启动")
        sub = sub or "打开程序"
        badge = "APP"
    elif action in ("page_next", "page_prev", "page_goto"):
        if action == "page_next":
            title = custom_label or "下一页"
            sub = sub or "切换页面"
        elif action == "page_prev":
            title = custom_label or "上一页"
            sub = sub or "切换页面"
        else:
            pnum = int(params.get("page") or 1)
            title = custom_label or f"第 {pnum} 页"
            sub = sub or "跳转页面"
        badge = "PAGE"
    elif action == "knob_test_toggle":
        k = max(1, min(4, int(params.get("knob") or 1)))
        val = test_knobs.get(k, 50)
        is_down = knob_pressed.get(k, False)
        toggled = knob_toggled.get(k, False)
        title = f"K{k} {val}%"
        sub = "按下!" if is_down else ("已触发(ON)" if toggled else "1~100%")
        active = is_down or toggled
        badge = "DOWN" if is_down else ("ON" if toggled else f"#{k}")
        pressed = pressed or is_down
    elif action == "knob_reset_all":
        title = custom_label or "归50%"
        sub = sub or "重置4旋钮"
        active = pressed
    elif action == "obs_mic_toggle":
        title = custom_label or "切换 OBS 麦"
        sub = obs_mic_note or custom_sub or "雷蛇 / VD"
        active = obs_mic_note in {"VD 麦克风", "雷蛇麦克风", "已切换"}
    elif action == "player_now" or action in PLAYER_COMMANDS:
        player = media or MediaState()
        if action == "player_now":
            title = player.title or "正在播放"
            sub = player.notice or (player.artist or player.status_text)
            active = player.status == "playing"
            badge = "▶" if active else ""
        elif action == "player_toggle":
            active = player.status == "playing"
            title = "暂停" if active else "播放"
            glyph_name = "player_pause" if active else "player_toggle"
            sub = player.status_text
        elif action in {"player_back", "player_forward"}:
            sub = player.timeline_text if player.can_seek else "暂不可跳转"
    elif action == "type_text":
        glyph_name = CODING_PHRASE_GLYPHS.get(custom_label, "type_text")
    elif action == "sys_output_toggle":
        title = custom_label or "切换输出"
        sub = sub or "播放设备"
    elif action == "sys_speaker_mute":
        title = custom_label or "系统静音"
        sub = sub or "扬声器"
    elif action == "sys_mic_mute":
        title = custom_label or "麦静音"
        sub = sub or "麦克风"

    chosen_icon = (icon_act if (active and icon_act is not None) else icon_idle)
    return dict(
        title=title if show_title else "",
        subtitle=sub if show_subtitle else "",
        active=active,
        accent=accent,
        badge=badge if show_subtitle else "",
        icon_path=chosen_icon,
        glyph_name=glyph_name,
        scene_artwork=action == "obs_scene",
        pressed=pressed,
    )


class N4App:
    def __init__(
        self,
        *,
        knob_test: bool = False,
        step: int | None = None,
        brightness: int | None = None,
        config: dict[str, Any] | None = None,
        on_snapshot: Callable[[dict[str, Any]], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ):
        self.cfg: dict[str, Any] = ensure_profiles(config if config is not None else load_config())
        dev_cfg = self.cfg.get("device", {})
        self.vid: int = int(dev_cfg.get("vid", dev_mod.DEFAULT_VID))
        self.pid: int = int(dev_cfg.get("pid", dev_mod.DEFAULT_PID))

        self.knob_test = knob_test
        raw_step = step if step is not None else int(dev_cfg.get("step", 5))
        raw_bri = brightness if brightness is not None else int(dev_cfg.get("brightness", 75))
        self.step = max(1, min(25, raw_step))
        self.brightness = max(5, min(100, raw_bri))

        self.scenes: list[str] = list(self.cfg.get("scenes") or ["Scene 1", "Scene 2", "Scene 3", "Scene 4"])
        self.icons_dir: str = str((self.cfg.get("icons") or {}).get("dir") or "")

        self.obs = OBSController()
        self.audio = SystemAudio()
        self.media = MediaPanel(lambda key: send_hotkey(key, hold_sec=0))
        self._shown_media = self.media.state
        self.lyric_feed = LyricFeed(full_width=(self.vid, self.pid) == (dev_mod.DEFAULT_VID, dev_mod.DEFAULT_PID))
        self.show_lyrics = True
        self._lyric_strips: LyricPixels | None = None
        self._painted_banner: bytes | None = None
        self.obs_mic_note = ""
        self.obs_mic_until = 0.0
        self.obs_status: OBSStatus = OBSStatus()
        self.discord = DiscordRPCClient(
            DiscordConfig.from_dict(self.cfg.get("discord")),
            hotkey_sender=send_hotkey,
        )
        self.discord_status: DiscordStatus = self.discord.get_status()

        # GUI 集成钩子（线程安全队列 + 回调）
        self.on_snapshot = on_snapshot
        self.on_log = on_log
        self.cmd_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.device_state: str = "disconnected"  # disconnected | connected | paused | busy | not_found | error
        self.device_error: str = ""
        self.paused: bool = False

        # 当前配置档与页码（0-based）
        self.active_profile: int = int(self.cfg.get("active_profile", 0))
        pages = self._current_profile()["pages"]
        self.page: int = min(1, len(pages) - 1) if knob_test else 0

        # 4 个独立测试旋钮的值（1~100%）、按下高亮态、翻转态
        self.test_knobs: dict[int, int] = {1: 50, 2: 50, 3: 50, 4: 50}
        self.obs_knob_levels: dict[str, float | None] = {}
        self.obs_knob_mutes: dict[str, bool] = {}
        self.knob_pressed: dict[int, bool] = {1: False, 2: False, 3: False, 4: False}
        self.knob_flash_until: dict[int, float] = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
        self.knob_toggled: dict[int, bool] = {1: False, 2: False, 3: False, 4: False}
        self.key_pressed: dict[int, bool] = {k: False for k in range(1, 11)}
        self.last_feedback: str = ""
        self.feedback_until: float = 0.0

    # ------------------------------------------------------------ Profile / Page 访问辅助

    def _current_profile(self) -> dict[str, Any]:
        profiles = self.cfg["profiles"]
        if not 0 <= self.active_profile < len(profiles):
            self.active_profile = 0
        return profiles[self.active_profile]

    def _current_page_data(self) -> dict[str, Any]:
        pages = self._current_profile()["pages"]
        if not 0 <= self.page < len(pages):
            self.page = 0
        return pages[self.page]

    def _key_slot(self, key: int) -> dict[str, Any]:
        return self._current_page_data()["keys"].get(str(key), {"action": "none"})

    def _knob_slot(self, knob: int) -> dict[str, Any]:
        return self._current_page_data()["knobs"].get(str(knob), {"action": "none"})

    def _log(self, msg: str) -> None:
        print(msg)
        if self.on_log is not None:
            try:
                self.on_log(msg)
            except Exception:
                pass

    def get_snapshot(self, *, read_audio: bool = True) -> dict[str, Any]:
        """生成当前运行状态快照，供 GUI 安全轮询或回调刷新显示。"""
        spk = self.audio.get_speaker() if read_audio else AudioLevel(0, True)
        mic = self.audio.get_mic() if read_audio else AudioLevel(0, True)
        page_data = self._current_page_data()
        knob_vals: dict[int, int] = {}
        for s in range(1, 5):
            act = (page_data["knobs"].get(str(s)) or {}).get("action") or "none"
            if act == "sys_speaker":
                knob_vals[s] = spk.percent
            elif act == "sys_mic":
                knob_vals[s] = mic.percent
            elif act == "brightness":
                knob_vals[s] = self.brightness
            elif act == "knob_test":
                knob_vals[s] = self.test_knobs[s]
            elif act == "page_switch":
                total = max(1, len(self._current_profile()["pages"]))
                knob_vals[s] = int(round((self.page + 1) * 100 / total))
            else:
                knob_vals[s] = 0

        return {
            "device_state": self.device_state,
            "device_error": self.device_error,
            "paused": self.paused,
            "active_profile": self.active_profile,
            "profile_name": self._current_profile()["name"],
            "page": self.page,
            "page_count": len(self._current_profile()["pages"]),
            "page_name": page_data["name"],
            "brightness": self.brightness,
            "step": self.step,
            "scenes": list(self.scenes),
            "obs": self.obs_status,
            "media": self.media.state,
            "obs_mic_note": self.obs_mic_note,
            "lyric_strips": self._player_lyrics(),
            "lyrics_enabled": getattr(self, "show_lyrics", True),
            "discord": self.discord_status,
            "knobs": knob_vals,
            "speaker": spk,
            "mic": mic,
            "knob_toggled": dict(self.knob_toggled),
            "obs_knob_levels": dict(self.obs_knob_levels),
            "obs_knob_mutes": self._obs_knob_mute_state(),
            "knob_pressed": dict(self.knob_pressed),
            "key_pressed": dict(self.key_pressed),
            "test_knobs": dict(self.test_knobs),
        }

    def _emit_snapshot(self) -> None:
        if self.on_snapshot is not None:
            try:
                self.on_snapshot(self.get_snapshot())
            except Exception:
                pass

    def enqueue_command(self, cmd: str, payload: Any = None) -> None:
        """从 GUI 主线程投递控制命令到工作线程。"""
        self.cmd_queue.put((cmd, payload))

    # ------------------------------------------------------------ 渲染

    def _render_single_key(self, sd: dev_mod.StreamDock, key: int, refresh: bool = True) -> None:
        slot_cfg = self._key_slot(key)
        shot_on = (self.last_feedback == "SHOT" and time.monotonic() < self.feedback_until)
        spec = build_key_tile_spec(
            slot_cfg,
            obs=self.obs_status,
            discord=self.discord_status,
            dc_fallback=self.discord.config.hotkey_fallback,
            icons_dir=self.icons_dir,
            use_custom_icons=bool((self.cfg.get("icons") or {}).get("use_custom", False)),
            test_knobs=self.test_knobs,
            knob_pressed=self.knob_pressed,
            knob_toggled=self.knob_toggled,
            pressed=self.key_pressed[key],
            shot_feedback=shot_on,
            media=getattr(getattr(self, "media", None), "state", None),
            obs_mic_note=getattr(self, "obs_mic_note", ""),
        )
        sd.set_key_image(key, render_key_tile(**spec), refresh=refresh)

    def _is_player_page(self) -> bool:
        return is_player_page(self._current_page_data())

    def _player_lyrics(self) -> LyricPixels | None:
        if not self._is_player_page() or not getattr(self, "show_lyrics", False):
            return None
        return self._lyric_strips

    def _pause_lyric_capture(self) -> None:
        feed = getattr(self, "lyric_feed", None)
        if feed is not None:
            feed.pause()

    def _toggle_lyrics(self, sd: dev_mod.StreamDock | None, *, redraw: bool = True) -> None:
        self.show_lyrics = not self.show_lyrics
        if not self.show_lyrics:
            self._pause_lyric_capture()
            self._lyric_strips = None
            if redraw:
                self.render_all_strips(sd)
            self._log("[PLAYER] 已显示旋钮信息")
        else:
            self._log("[PLAYER] 等待网易云桌面歌词")
        self._emit_snapshot()

    def _tick_player(self, sd: dev_mod.StreamDock) -> None:
        if not self._is_player_page():
            self._pause_lyric_capture()
            self._lyric_strips = None
            return
        self.media.refresh()
        previous, state = self._shown_media, self.media.state
        wanted = None
        if self.show_lyrics and (state.status != "playing" or is_cloudmusic_session(state.source_app)):
            self.lyric_feed.poll()
            wanted = self.lyric_feed.current()
        else:
            self._pause_lyric_capture()
        lyrics_changed = wanted != self._lyric_strips
        media_changed = state != previous
        if not lyrics_changed and not media_changed:
            return
        self._shown_media = state
        self._lyric_strips = wanted
        if media_changed:
            keys = {"player_now"}
            if state.status != previous.status:
                keys.add("player_toggle")
            if (state.can_seek, state.elapsed, state.duration) != (previous.can_seek, previous.elapsed, previous.duration):
                keys.update(("player_back", "player_forward"))
            for i in range(1, 11):
                if self._key_slot(i).get("action") in keys:
                    self._render_single_key(sd, i, refresh=False)
        if lyrics_changed:
            self.render_all_strips(sd, refresh=False)
            if wanted is not None and not getattr(self, "_announced_lyric_connection", False):
                self._announced_lyric_connection = True
                self._log("[PLAYER] 网易云桌面歌词已镜像到条屏")
        elif media_changed and wanted is None:
            for i in range(1, 5):
                if self._knob_slot(i).get("action") in {"knob_player_track", "knob_player_seek"}:
                    self.render_strip_slot(sd, i, refresh=False)
        sd.refresh()
        self._emit_snapshot()

    def render_keys(self, sd: dev_mod.StreamDock, refresh: bool = True) -> None:
        for key in range(1, 11):
            self._render_single_key(sd, key, refresh=False)
        if refresh:
            sd.refresh()

    def _obs_knob_mute_state(self) -> dict[str, bool]:
        # The standard tracks are already polled by OBS status; custom tracks use the last press result.
        return {
            **self.obs_knob_mutes,
            "桌面音频": self.obs_status.desktop_muted,
            "麦克风/Aux": self.obs_status.mic_muted,
        }

    def render_strip_slot(self, sd: dev_mod.StreamDock, slot: int, refresh: bool = True) -> None:
        lyrics = self._player_lyrics()
        if isinstance(lyrics, bytes):
            # Knob visual feedback must not tile over the continuous lyric layer.
            return
        if lyrics is not None:
            sd.set_strip_image(slot, lyrics[slot - 1], refresh=refresh)
            return
        slot_cfg = self._knob_slot(slot)
        act = slot_cfg.get("action") or "none"
        label = (slot_cfg.get("label") or "").strip()
        acc_raw = slot_cfg.get("accent") or KNOB_ACCENTS[slot]
        accent = (int(acc_raw[0]), int(acc_raw[1]), int(acc_raw[2]))
        if act in CODING_TOOLS:
            sd.set_strip_image(slot, render_coding_strip(act, accent), refresh=refresh)
            return
        is_down = self.knob_pressed[slot]
        utility = build_utility_knob_spec(
            slot_cfg, connected=self.obs_status.connected, levels=self.obs_knob_levels,
            muted_inputs=self._obs_knob_mute_state(), pressed=is_down,
            media=self.media.state,
        )

        if utility is not None:
            img = render_strip_meter(**utility)
        elif act == "sys_speaker":
            spk = self.audio.get_speaker()
            img = render_strip_meter(
                label or "系统音量", spk.percent,
                accent=accent, muted=spk.muted, pressed=is_down, glyph_name=act,
            )
        elif act == "sys_mic":
            mic = self.audio.get_mic()
            img = render_strip_meter(
                label or "麦克风", mic.percent,
                accent=accent, muted=mic.muted, pressed=is_down, glyph_name=act,
            )
        elif act == "brightness":
            img = render_strip_meter(
                label or "屏幕亮度", self.brightness,
                accent=accent, pressed=is_down, glyph_name=act,
            )
        elif act == "page_switch":
            total = len(self._current_profile()["pages"])
            img = render_strip_meter(
                label or "切页", 0, accent=accent, pressed=is_down,
                value_text=self._current_page_data()["name"], glyph_name=act,
                page_dots=(self.page, total),
            )
        elif act == "knob_hotkey":
            params = slot_cfg.get("params") or {}
            img = render_strip_meter(
                label or "旋钮热键",
                50, accent=accent, pressed=is_down,
                value_text=(params.get("right_combo") or "热键")[:7], glyph_name=act,
            )
        elif act == "knob_test":
            val = self.test_knobs[slot]
            toggled = self.knob_toggled[slot]
            lbl = (label or f"旋钮{slot}") + (" [按]" if is_down else (" ON" if toggled else ""))
            img = render_strip_meter(
                lbl.strip(), val, accent=accent,
                muted=toggled and not is_down, pressed=is_down,
                value_text=f"{val}%" + (" !" if is_down else ""), glyph_name=act,
            )
        else:
            img = render_strip_meter(
                label or f"旋钮 {slot}", 0,
                accent=(70, 78, 94), pressed=is_down, value_text="未绑定",
            )
        sd.set_strip_image(slot, img, refresh=refresh)

    def _clear_lyric_banner(self, sd: dev_mod.StreamDock) -> None:
        if getattr(self, "_painted_banner", None) is not None:
            # The old lyric could still be visible in the gaps between meters.
            sd.set_strip_banner(blank_banner(), refresh=True)
            self._painted_banner = None

    def render_all_strips(self, sd: dev_mod.StreamDock, refresh: bool = True) -> None:
        banner = self._player_lyrics()
        if isinstance(banner, bytes):
            if banner != getattr(self, "_painted_banner", None):
                self._painted_banner = banner
                sd.set_strip_banner(banner, refresh=refresh)
            elif refresh:
                sd.refresh()
            return
        self._clear_lyric_banner(sd)
        for slot in range(1, 5):
            self.render_strip_slot(sd, slot, refresh=False)
        if refresh:
            sd.refresh()

    def render_all(self, sd: dev_mod.StreamDock) -> None:
        self.render_keys(sd, refresh=False)
        self.render_all_strips(sd, refresh=False)
        sd.refresh()

    # ------------------------------------------------------------ 事件处理

    def _switch_page(self, sd: dev_mod.StreamDock, target_page: int) -> None:
        total = max(1, len(self._current_profile()["pages"]))
        self._pause_lyric_capture()
        self.page = target_page % total
        self._lyric_strips = None
        for k in range(1, 5):
            self.knob_pressed[k] = False
            self.knob_flash_until[k] = 0.0
        self._log(f"[PAGE] 切换到第 {self.page + 1}/{total} 页 ({self._current_page_data()['name']})")
        self.render_all(sd)

    def _refresh_knob_test_mirrors(self, sd: dev_mod.StreamDock, knob: int) -> None:
        """若当前页有绑定了 knob_test_toggle 的按键对应此旋钮，同步刷新它们。"""
        keys = self._current_page_data()["keys"]
        any_hit = False
        for k_str, cfg in keys.items():
            if cfg.get("action") == "knob_test_toggle" and int((cfg.get("params") or {}).get("knob") or 1) == knob:
                self._render_single_key(sd, int(k_str), refresh=False)
                any_hit = True
        if any_hit:
            sd.refresh()

    def handle_key(self, sd: dev_mod.StreamDock, key: int, pressed: bool) -> None:
        was_pressed = self.key_pressed.get(key, False)
        self.key_pressed[key] = pressed
        self._log(f"[KEY]  键 {key:2d} {'按下' if pressed else '松开'} (第{self.page + 1}页)")

        if not pressed:
            self._render_single_key(sd, key)
            return

        slot_cfg = self._key_slot(key)
        action = slot_cfg.get("action") or "none"
        params = slot_cfg.get("params") or {}

        if action in {"obs_screenshot", "obs_record"} and slot_cfg.get("text_mode") == "icon":
            # Display the press before any synchronous OBS request can block.
            self._render_single_key(sd, key)

        if action == "obs_scene":
            scene = str(params.get("scene") or slot_cfg.get("label") or "")
            if scene:
                ok = self.obs.switch_scene(scene)
                self._log(f"       -> OBS 切换场景 {scene}: {'OK' if ok else 'FAIL'}")
        elif action == "obs_screenshot":
            saved = self.obs.save_screenshot()
            if saved:
                self.last_feedback = "SHOT"
                self.feedback_until = time.monotonic() + 2.0
                self._log(f"       -> OBS 截图已保存: {saved}")
            else:
                self._log("       -> OBS 截图失败（请检查 OBS 是否已连接）")
        elif action == "obs_record":
            res = self.obs.toggle_record()
            self._log(f"       -> OBS 录制切换: {res}")
        elif action == "obs_record_pause":
            ok = self.obs.toggle_record_pause()
            self._log(f"       -> OBS 暂停/恢复录制: {'OK' if ok else 'FAIL'}")
        elif action == "obs_stream":
            res = self.obs.toggle_stream()
            self._log(f"       -> OBS 推流切换: {res}")
        elif action == "obs_vcam":
            res = self.obs.toggle_virtual_cam()
            self._log(f"       -> OBS 虚拟摄像头切换: {res}")
        elif action == "obs_mute":
            inp = str(params.get("input_name") or "桌面音频")
            res = self.obs.toggle_input_mute(inp)
            self._log(f"       -> OBS 音轨 [{inp}] 静音切换: {res}")
        elif action == "discord_mute":
            ok, via = self.discord.toggle_mute()
            self._log(f"       -> Discord 闭麦 ({via}): {'OK' if ok else '未执行'}")
        elif action == "discord_deaf":
            ok, via = self.discord.toggle_deaf()
            self._log(f"       -> Discord 闭耳 ({via}): {'OK' if ok else '未执行'}")
        elif action == "obs_mic_toggle":
            if not was_pressed:
                self._render_single_key(sd, key)
                try:
                    chosen = switch_obs_mic(
                        self.obs._call,
                        str(params.get("input_name") or "麦克风/Aux"),
                        first=str(params.get("first") or RAZER_MIC),
                        second=str(params.get("second") or VD_MIC),
                    )
                except (ValueError, RuntimeError) as exc:
                    self.obs_mic_note = "未切换" if isinstance(exc, ValueError) else "未确认"
                    self._log(f"       -> OBS 麦克风{self.obs_mic_note}：{exc}")
                else:
                    reported = chosen.casefold()
                    self.obs_mic_note = "VD 麦克风" if "virtual desktop" in reported else (
                        "已切换"
                    )
                    self._log(f"       -> OBS 麦克风已切换：{chosen}")
                self.obs_mic_until = time.monotonic() + 3.0
                self._render_single_key(sd, key)
            return
        elif action == "player_now" or action in PLAYER_COMMANDS:
            if not was_pressed:
                self._render_single_key(sd, key)
                if action == "player_now":
                    self.media.refresh(force=True)
                    if self._is_player_page():
                        self._toggle_lyrics(sd)
                elif not self.media.send(PLAYER_COMMANDS[action]):
                    self._log("       -> Player 忙，未重复发送媒体操作")
            return
        elif action in {"player_volume_down", "player_volume_up"}:
            if not was_pressed:
                self.audio.change_speaker(self.step if action == "player_volume_up" else -self.step)
                self._render_single_key(sd, key, refresh=False)
                for i in range(1, 5):
                    if self._knob_slot(i).get("action") == "sys_speaker":
                        self.render_strip_slot(sd, i, refresh=False)
                sd.refresh()
            return
        elif action == "sys_output_toggle":
            if not was_pressed:
                ok, detail = self.audio.toggle_output_pair(params)
                self._log(f"       -> 系统输出{'已切换' if ok else '切换未完成'}：{detail}")
                self.render_all(sd)
            return
        elif action == "sys_speaker_mute":
            lv = self.audio.toggle_speaker_mute()
            self._log(f"       -> 系统音量静音={lv.muted}")
        elif action == "sys_mic_mute":
            lv = self.audio.toggle_mic_mute()
            self._log(f"       -> 麦克风静音={lv.muted}")
        elif action == "type_text":
            if not was_pressed:
                ok = send_text(str(params.get("text") or ""))
                self._render_single_key(sd, key)
                self._log("       -> 短语已输入（未按回车）" if ok else
                          "       -> 短语未成功输入，请确认输入框有焦点且未按住修饰键")
            return
        elif action in CODING_TOOLS:
            if not was_pressed:
                self._render_single_key(sd, key)
            return
        elif action == "hotkey":
            combo = str(params.get("combo") or "")
            ok = send_hotkey(combo) if combo else False
            self._log(f"       -> 发送热键 [{combo}]: {'OK' if ok else 'FAIL'}")
        elif action == "open_url":
            url = str(params.get("url") or "")
            ok = launch_target(url)
            self._log(f"       -> 打开网页 [{url}]: {'OK' if ok else 'FAIL'}")
        elif action == "open_app":
            tgt = str(params.get("target") or "")
            ok = launch_target(tgt)
            self._log(f"       -> 启动程序 [{tgt}]: {'OK' if ok else 'FAIL'}")
        elif action == "page_next":
            self._switch_page(sd, self.page + 1)
            return
        elif action == "page_prev":
            self._switch_page(sd, self.page - 1)
            return
        elif action == "page_goto":
            pnum = max(1, int(params.get("page") or 1)) - 1
            self._switch_page(sd, pnum)
            return
        elif action == "knob_test_toggle":
            k = max(1, min(4, int(params.get("knob") or 1)))
            self.knob_toggled[k] = not self.knob_toggled[k]
            self._log(f"       -> 旋钮 {k} 测试态={self.knob_toggled[k]}")
        elif action == "knob_reset_all":
            for k in range(1, 5):
                self.test_knobs[k] = 50
                self.knob_toggled[k] = False
                self.knob_pressed[k] = False
                self.knob_flash_until[k] = 0.0
            self._log("       -> 4 个测试旋钮已复位到 50%")

        self.obs_status = self.obs.get_status()
        self.render_all(sd)

    def handle_knob_rotate(self, sd: dev_mod.StreamDock, knob: int, direction: int) -> None:
        arrow = "顺时针(+)" if direction > 0 else "逆时针(-)"
        slot_cfg = self._knob_slot(knob)
        action = slot_cfg.get("action") or "none"
        params = slot_cfg.get("params") or {}

        if action == "sys_speaker":
            lv = self.audio.change_speaker(direction * self.step)
            self._log(f"[KNOB] 旋钮 {knob} {arrow} -> 系统音量 {lv.percent}% (mute={lv.muted})")
            self.render_strip_slot(sd, knob, refresh=True)
        elif action == "sys_mic":
            lv = self.audio.change_mic(direction * self.step)
            self._log(f"[KNOB] 旋钮 {knob} {arrow} -> 麦克风 {lv.percent}% (mute={lv.muted})")
            self.render_strip_slot(sd, knob, refresh=True)
        elif action == "brightness":
            self.brightness = max(5, min(100, self.brightness + direction * self.step))
            sd.set_brightness(self.brightness)
            self._log(f"[KNOB] 旋钮 {knob} {arrow} -> 屏幕亮度 {self.brightness}%")
            self.render_strip_slot(sd, knob, refresh=True)
        elif action == "page_switch":
            self._log(f"[KNOB] 旋钮 {knob} {arrow} -> 切换页面")
            self._switch_page(sd, self.page + (1 if direction > 0 else -1))
        elif action == "obs_input_gain":
            name = str(params.get("input_name") or "").strip()
            level = self.obs.change_input_gain(name, 2.0 if direction > 0 else -2.0)
            self.obs_knob_levels[name] = level
            self._log(f"[KNOB] OBS [{name}] {level:+.1f} dB" if level is not None else f"[KNOB] OBS 音轨 [{name}] 不可用")
            self.render_strip_slot(sd, knob, refresh=True)
        elif action in {"knob_player_track", "knob_player_seek"}:
            name = ("next" if direction > 0 else "previous") if action == "knob_player_track" else (
                "forward" if direction > 0 else "back"
            )
            self.media.send(name)
        elif action == "knob_media":
            command = "media_next" if direction > 0 else "media_prev"
            ok = send_hotkey(command, hold_sec=0)
            self._log(f"[KNOB] 媒体 {'下一首' if direction > 0 else '上一首'}" + ("" if ok else "（发送失败）"))
        elif action == "knob_hotkey":
            combo = str(params.get("right_combo" if direction > 0 else "left_combo") or "")
            if combo:
                send_hotkey(combo)
                self._log(f"[KNOB] 旋钮 {knob} {arrow} -> 热键 [{combo}]")
        elif action == "knob_test":
            new_val = max(1, min(100, self.test_knobs[knob] + direction * self.step))
            self.test_knobs[knob] = new_val
            self._log(f"[KNOB] 旋钮 {knob} {arrow} -> {new_val}% (测试)")
            self.render_strip_slot(sd, knob, refresh=True)
            self._refresh_knob_test_mirrors(sd, knob)

    def handle_knob_press(self, sd: dev_mod.StreamDock, knob: int, pressed: bool) -> None:
        slot_cfg = self._knob_slot(knob)
        action = slot_cfg.get("action") or "none"
        if action in CODING_TOOLS:
            return
        if not pressed:
            self.knob_pressed[knob] = False
            self.knob_flash_until[knob] = 0.0
            self.render_strip_slot(sd, knob, refresh=True)
            self._refresh_knob_test_mirrors(sd, knob)
            return

        self._log(f"[KNOB] 旋钮 {knob} 按下 (第{self.page + 1}页)")
        self.knob_pressed[knob] = True
        self.knob_flash_until[knob] = time.monotonic() + 0.18

        params = slot_cfg.get("params") or {}

        if action == "knob_test":
            self.knob_toggled[knob] = not self.knob_toggled[knob]
            self._log(f"       -> 旋钮 {knob} 翻转状态: {'ON' if self.knob_toggled[knob] else 'OFF'} ({self.test_knobs[knob]}%)")
            self.render_strip_slot(sd, knob, refresh=True)
            self._refresh_knob_test_mirrors(sd, knob)
            return
        if action == "sys_speaker":
            lv = self.audio.toggle_speaker_mute()
            self._log(f"       -> 系统音量静音={lv.muted}")
        elif action == "sys_mic":
            lv = self.audio.toggle_mic_mute()
            self._log(f"       -> 麦克风静音={lv.muted}")
        elif action == "brightness":
            self.brightness = 20 if self.brightness > 40 else 75
            sd.set_brightness(self.brightness)
            self._log(f"       -> 屏幕亮度快速切换为 {self.brightness}%")
        elif action == "page_switch":
            self._switch_page(sd, 0 if self.page != 0 else 1)
            return
        elif action == "obs_input_gain":
            name = str(params.get("input_name") or "").strip()
            muted = self.obs.toggle_input_mute(name) if name else None
            if muted is None:
                self.obs_knob_levels[name] = None
                self._log(f"       -> OBS 音轨 [{name}] 不可用")
            else:
                self.obs_knob_mutes[name] = muted
                if name == "桌面音频":
                    self.obs_status.desktop_muted = muted
                elif name == "麦克风/Aux":
                    self.obs_status.mic_muted = muted
                self._log(f"       -> OBS 音轨 [{name}] {'已静音' if muted else '已恢复'}")
        elif action in {"knob_player_track", "knob_player_seek"}:
            self.media.send("toggle" if action == "knob_player_track" else "start")
        elif action == "knob_media":
            ok = send_hotkey("media_play_pause", hold_sec=0)
            self._log("       -> 媒体播放/暂停" + ("" if ok else "（发送失败）"))
        elif action == "knob_hotkey":
            combo = str(params.get("press_combo") or "")
            if combo:
                send_hotkey(combo)
                self._log(f"       -> 旋钮按下热键 [{combo}]")

        self.render_strip_slot(sd, knob, refresh=True)

    def handle_swipe(self, sd: dev_mod.StreamDock, direction: int) -> None:
        self._log(f"[TOUCH] 触摸条 {'右滑' if direction > 0 else '左滑'} -> 切页")
        self._switch_page(sd, self.page + (1 if direction > 0 else -1))

    def handle_touch_tap(self, sd: dev_mod.StreamDock, zone: int) -> None:
        self._log(f"[TOUCH] 触摸条 点按 区域 {zone}")
        self.handle_knob_press(sd, zone, True)

    # ------------------------------------------------------------ 主循环与热更新

    def reload_config(self, cfg: dict[str, Any] | None = None, sd: dev_mod.StreamDock | None = None) -> None:
        """热更新配置（从 GUI 编辑槽位、拖动位置或改设置后调用，无需重启）。"""
        new_cfg = ensure_profiles(cfg if cfg is not None else load_config())
        self.cfg = new_cfg
        dev_cfg = new_cfg.get("device", {})
        self.step = max(1, min(25, int(dev_cfg.get("step", self.step))))
        new_bri = max(5, min(100, int(dev_cfg.get("brightness", self.brightness))))
        if new_bri != self.brightness:
            self.brightness = new_bri
            if sd is not None:
                try:
                    sd.set_brightness(self.brightness)
                except Exception:
                    pass
        self.scenes = list(new_cfg.get("scenes") or self.scenes)
        self.icons_dir = str((new_cfg.get("icons") or {}).get("dir") or "")

        self.active_profile = int(new_cfg.get("active_profile", self.active_profile))
        if not 0 <= self.active_profile < len(new_cfg["profiles"]):
            self.active_profile = 0
        total_pages = max(1, len(self._current_profile()["pages"]))
        if self.page >= total_pages:
            self.page = total_pages - 1

        self.discord.update_config(DiscordConfig.from_dict(new_cfg.get("discord")))
        self.discord_status = self.discord.get_status()
        if sd is not None:
            try:
                self.render_all(sd)
            except Exception:
                pass
        self._emit_snapshot()

    def _process_commands(self, sd: dev_mod.StreamDock | None) -> list[str]:
        actions: list[str] = []
        while True:
            try:
                cmd, payload = self.cmd_queue.get_nowait()
            except queue.Empty:
                break
            if cmd == "reload_config":
                self.reload_config(payload, sd=sd)
                self._log("[CFG] 配置已热更新并重新渲染")
            elif cmd == "set_brightness" and payload is not None:
                self.brightness = max(5, min(100, int(payload)))
                if sd is not None:
                    try:
                        sd.set_brightness(self.brightness)
                        self.render_all_strips(sd)
                    except Exception:
                        pass
                self._emit_snapshot()
            elif cmd == "set_page" and payload is not None:
                if sd is not None:
                    try:
                        self._switch_page(sd, int(payload))
                    except Exception:
                        pass
                else:
                    total = max(1, len(self._current_profile()["pages"]))
                    self._pause_lyric_capture()
                    self._lyric_strips = None
                    self.page = int(payload) % total
                self._emit_snapshot()
            elif cmd == "set_profile" and payload is not None:
                idx = int(payload)
                if 0 <= idx < len(self.cfg["profiles"]):
                    self._pause_lyric_capture()
                    self._lyric_strips = None
                    self.active_profile = idx
                    self.page = 0
                    if sd is not None:
                        try:
                            self.render_all(sd)
                        except Exception:
                            pass
                    self._emit_snapshot()
            elif cmd == "toggle_lyrics" and self._is_player_page():
                self._toggle_lyrics(sd, redraw=sd is not None)
            elif cmd in ("pause", "resume", "reconnect"):
                actions.append(cmd)
        return actions

    def run(self, duration: float = 0.0, stop_event: threading.Event | None = None) -> int:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        self._log("=" * 64)
        self._log("MBox-N4 轻量控制程序启动（可编程配置档 + OBS + Discord）")
        self._log(f"配置档: {self._current_profile()['name']} | 第 {self.page + 1} 页 | 步进: {self.step}%")
        self._log("=" * 64)

        self.obs_status = self.obs.get_status()
        if self.obs_status.connected:
            self._log(f"[OBS] 已连接 (127.0.0.1:{self.obs.config.port}) | 当前场景: {self.obs_status.current_scene}")
        else:
            self._log(f"[OBS] 暂未连接 ({self.obs_status.error})，将在后台自动重连")

        self.discord.start()
        self.discord_status = self.discord.get_status()
        if self.discord_status.configured:
            self._log("[DC]  Discord RPC 已启用，后台连接 \\\\.\\pipe\\discord-ipc-0 中")
        else:
            fb = "（已开启热键兜底）" if self.discord.config.hotkey_fallback else ""
            self._log(f"[DC]  Discord 凭据未配置，优雅降级{fb}")

        started = time.monotonic()

        try:
            while (stop_event is None or not stop_event.is_set()) and (
                duration <= 0 or (time.monotonic() - started) < duration
            ):
                cmds = self._process_commands(None)
                if "pause" in cmds:
                    self.paused = True
                    self.device_state = "paused"
                    self.device_error = "已暂停接管设备（可通过托盘或窗口恢复）"
                    self._emit_snapshot()
                elif "resume" in cmds or "reconnect" in cmds:
                    self.paused = False

                if self.paused:
                    self.device_state = "paused"
                    self.device_error = "已暂停接管设备（可通过托盘或窗口恢复）"
                    self._emit_snapshot()
                    time.sleep(0.15)
                    continue

                sd = dev_mod.StreamDock(vid=self.vid, pid=self.pid, verbose=False)
                try:
                    sd.open()
                except dev_mod.DeviceBusyError:
                    self.device_state = "busy"
                    self.device_error = "设备正被其他程序占用（请先完全退出原厂 StreamDock，含右下角托盘图标）"
                    self._emit_snapshot()
                    if stop_event is not None:
                        if stop_event.wait(2.0):
                            break
                        continue
                    raise
                except dev_mod.DeviceNotFoundError:
                    self.device_state = "not_found"
                    self.device_error = "未检测到 MBox-N4 设备（请检查 USB 连接是否插好）"
                    self._emit_snapshot()
                    if stop_event is not None:
                        if stop_event.wait(2.0):
                            break
                        continue
                    raise

                try:
                    sd.init(brightness=self.brightness)
                    while sd.read(dev_mod.INPUT_REPORT_SIZE, 20):
                        pass
                    self.device_state = "connected"
                    self.device_error = ""
                    self.render_all(sd)
                    self._emit_snapshot()
                    self._log("[N4]  设备已接管并刷新界面。")

                    last_ka = time.monotonic()
                    last_poll = last_ka
                    while (stop_event is None or not stop_event.is_set()) and (
                        duration <= 0 or (time.monotonic() - started) < duration
                    ):
                        now = time.monotonic()
                        cmds = self._process_commands(sd)
                        if "pause" in cmds:
                            self.paused = True
                            self.device_state = "paused"
                            self.device_error = "已暂停接管设备"
                            self._emit_snapshot()
                            break
                        if "reconnect" in cmds:
                            self._log("[N4]  收到重连指令，正在重新打开设备…")
                            break

                        if now - last_ka >= 10.0:
                            sd.keep_alive()
                            last_ka = now

                        expired_knobs = [
                            k for k in range(1, 5)
                            if self.knob_pressed[k] and now >= self.knob_flash_until[k]
                        ]
                        if expired_knobs:
                            for k in expired_knobs:
                                self.knob_pressed[k] = False
                                self.knob_flash_until[k] = 0.0
                                self.render_strip_slot(sd, k, refresh=False)
                                self._refresh_knob_test_mirrors(sd, k)
                            sd.refresh()

                        new_dc = self.discord.get_status()
                        if new_dc != self.discord_status:
                            self.discord_status = new_dc
                            self.render_keys(sd)
                            self._emit_snapshot()

                        self._tick_player(sd)
                        if self.obs_mic_note and now >= self.obs_mic_until:
                            self.obs_mic_note = ""
                            rendered = False
                            for i in range(1, 11):
                                if self._key_slot(i).get("action") == "obs_mic_toggle":
                                    self._render_single_key(sd, i, refresh=False)
                                    rendered = True
                            if rendered:
                                sd.refresh()
                                self._emit_snapshot()

                        if now - last_poll >= 1.5:
                            new_st = self.obs.get_status()
                            if new_st != self.obs_status:
                                self.obs_status = new_st
                                self.render_all(sd)
                                self._emit_snapshot()
                            elif self.last_feedback and now >= self.feedback_until:
                                self.last_feedback = ""
                                self.render_keys(sd)
                            last_poll = now

                        raw = sd.read(dev_mod.INPUT_REPORT_SIZE, 50)
                        if not raw:
                            continue
                        ev = protocol.parse_input(raw)
                        if ev is None:
                            continue

                        if ev.kind == "key":
                            k = CODE_TO_KEY.get(ev.raw_index)
                            if k is not None:
                                self.handle_key(sd, k, ev.pressed)
                                self._emit_snapshot()
                        elif ev.kind == "knob_rotate" and ev.knob is not None and ev.direction is not None:
                            self.handle_knob_rotate(sd, ev.knob, ev.direction)
                            self._emit_snapshot()
                        elif ev.kind == "knob_press" and ev.knob is not None:
                            self.handle_knob_press(sd, ev.knob, ev.pressed)
                            self._emit_snapshot()
                        elif ev.kind == "swipe" and ev.direction is not None:
                            self.handle_swipe(sd, ev.direction)
                            self._emit_snapshot()
                        elif ev.kind == "touch_tap":
                            zone = protocol.TOUCH_TAP_ZONES.get(ev.raw_index)
                            if zone is not None:
                                self.handle_touch_tap(sd, zone)
                                self._emit_snapshot()
                        else:
                            self._log(f"[RAW] {ev}")
                except (OSError, ValueError) as exc:
                    self.device_state = "not_found"
                    self.device_error = f"设备连接中断（可能被拔出）：{exc}，正在等待重连…"
                    self._log(f"[!] {self.device_error}")
                    self._emit_snapshot()
                    if stop_event is not None:
                        stop_event.wait(1.5)
                    else:
                        time.sleep(1.5)
                finally:
                    self._pause_lyric_capture()
                    self._lyric_strips = None
                    try:
                        self._clear_lyric_banner(sd)
                    except (OSError, ValueError):
                        # Keep the marker so a reconnect clears the old volatile layer.
                        pass
                    finally:
                        sd.close()
        except KeyboardInterrupt:
            self._log("\n正在退出……")
        finally:
            self.device_state = "disconnected"
            self.discord.stop()
            self.obs.disconnect()
            self._emit_snapshot()
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="MBox-N4 轻量控制程序")
    ap.add_argument("--knob-test", action="store_true", help="启动直接进入第 2 页")
    ap.add_argument("--step", type=int, default=5, help="旋钮每格变化步进（默认 5）")
    ap.add_argument("--brightness", type=int, default=75, help="初始屏幕亮度（5~100，默认 75）")
    ap.add_argument("--seconds", type=float, default=0, help="运行秒数，0 表示一直运行")
    args = ap.parse_args()

    app = N4App(knob_test=args.knob_test, step=args.step, brightness=args.brightness)
    return app.run(duration=args.seconds)


if __name__ == "__main__":
    raise SystemExit(main())

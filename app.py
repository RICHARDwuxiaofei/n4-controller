"""MBox-N4 轻量控制程序：OBS 实时控制 + 4 旋钮联动测试。

两种模式：
1. 默认模式（OBS 控制 + 4 旋钮联动，支持双页切换）：
   - 按键（第 1 页 · OBS 常用，对应原 StreamDock 布局并复用原图标）：
     上排 1: 场景 1 切换（可配自定义图标 + 高亮）
     上排 2: 场景 2 切换（可配自定义图标 + 高亮）
     上排 3: 场景 3 切换
     上排 4: 场景 4 切换
     上排 5: OBS 截图（保存到 ~/Pictures/OBS Screenshots）
     下排 6: 开始/停止录制（红灯高亮）
     下排 7: 暂停/恢复录制
     下排 8: 开始/停止推流
     下排 9: 虚拟摄像头开关
     下排 10: 工作室模式开关（或在按住测试时切到第 2 页）
   - 按键（第 2 页 · 硬件 & 旋钮 1~100% 联测页，可随时切过来测）：
     上排 1~4: 实时显示 旋钮 1~4 当前值（1~100%，按下/旋转同步变色）
     上排 5: OBS 桌面音频静音
     下排 6: OBS 麦克风静音
     下排 7: 旋钮全复位到 50%
     下排 8~9: 按键 8/9 互动测试（按下变色）
     下排 10: 返回第 1 页（OBS 主页）
   - 4 个底部旋钮 + 4 格底部条屏（实时 1~100% 数值与按下反馈）：
     - 常规 OBS 模式：
       旋钮 1: 系统音量（1~100%，按下静音/取消静音）
       旋钮 2: 麦克风音量（1~100%，按下静音/取消静音）
       旋钮 3: N4 屏幕亮度（5~100%，按下在 20%/75% 切换）
       旋钮 4: 切页（顺/逆切换第 1/2 页，按下直接回第 1 页）
     - 旋钮纯测模式（`--knob-test`）：
       4 个旋钮全部独立控制 1%~100%（步进 1% 或可调 `--step`），
       同时在【底部条屏 1~4 格】和【上方按键 1~4】双处实时显示百分比和按下高亮，
       旋钮按下立即高亮并切换锁定/复位状态，专门用于逐个验证 4 个旋钮的旋转与按下硬件！

用法：
    python app.py                      # OBS 控制 + 真实系统音量/麦/亮度/切页
    python app.py --knob-test          # 4 旋钮 1~100% 硬件测试 + OBS 按键保留在下排
    python app.py --step 5             # 自定义旋钮每格步进（默认 OBS 模式 5%，纯测模式 5%）
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from src import device as dev_mod
from src import protocol
from src.audio import SystemAudio
from src.config import load_config
from src.obs_client import OBSController, OBSStatus
from src.renderer import render_key_tile, render_strip_meter


# ---------------------------------------------------------------- 配置
#
# 场景名、自定义图标目录这类和个人环境绑定的设置全部走配置，不写死在代码里：
#   config.json          个人配置，**不入库**（.gitignore 里有）
#   config.example.json  通用示例，随仓库分发
# 详见 src/config.py。
CONF = load_config()
SCENE_1, SCENE_2, SCENE_3, SCENE_4 = CONF["scenes"]
ICONS = CONF["icons"]


def _icon(name: str) -> Path | None:
    """按配置里的图标目录解析文件名。

    没配目录、文件名为空、或文件不存在 → 返回 None，
    调用方回退到内置文字渲染。这样没有原厂软件也能正常跑。
    """
    root = (ICONS.get("dir") or "").strip()
    if not root or not name:
        return None
    p = Path(os.path.expandvars(root)) / name
    return p if p.exists() else None


S1_ON = _icon(ICONS.get("scene1_on", ""))
S1_OFF = _icon(ICONS.get("scene1_off", ""))
S2_ON = _icon(ICONS.get("scene2_on", ""))
S2_OFF = _icon(ICONS.get("scene2_off", ""))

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


class N4App:
    def __init__(self, *, knob_test: bool = False, step: int = 5, brightness: int = 75):
        self.knob_test = knob_test
        self.step = max(1, min(25, step))
        self.brightness = max(5, min(100, brightness))

        self.obs = OBSController()
        self.audio = SystemAudio()
        self.obs_status: OBSStatus = OBSStatus()

        # 当前页：0 = OBS 主页，1 = 旋钮 1~100% 联测 + OBS 音频页
        self.page: int = 1 if knob_test else 0

        # 4 个独立测试旋钮的值（1~100%）、按下高亮态（含自动回弹时间）、翻转态
        self.test_knobs: dict[int, int] = {1: 50, 2: 50, 3: 50, 4: 50}
        self.knob_pressed: dict[int, bool] = {1: False, 2: False, 3: False, 4: False}
        self.knob_flash_until: dict[int, float] = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
        self.knob_toggled: dict[int, bool] = {1: False, 2: False, 3: False, 4: False}
        self.key_pressed: dict[int, bool] = {k: False for k in range(1, 11)}
        self.last_feedback: str = ""
        self.feedback_until: float = 0.0

    # ------------------------------------------------------------ 渲染

    def _render_page_obs(self, sd: dev_mod.StreamDock, refresh: bool = True) -> None:
        st = self.obs_status
        online = st.connected
        cur = st.current_scene

        # 上排 1~5：场景 1~4 / 截图
        sd.set_key_image(
            1,
            render_key_tile(
                SCENE_1,
                "当前" if (online and cur == SCENE_1) else ("场景" if online else "未连OBS"),
                active=(online and cur == SCENE_1),
                accent=(70, 175, 255),
                icon_path=(S1_ON if cur == SCENE_1 else S1_OFF),
                badge="LIVE" if (online and cur == SCENE_1) else "",
                pressed=self.key_pressed[1],
            ),
            refresh=False,
        )
        sd.set_key_image(
            2,
            render_key_tile(
                SCENE_2,
                "当前" if (online and cur == SCENE_2) else ("场景" if online else "未连OBS"),
                active=(online and cur == SCENE_2),
                accent=(255, 165, 45),
                icon_path=(S2_ON if cur == SCENE_2 else S2_OFF),
                badge="LIVE" if (online and cur == SCENE_2) else "",
                pressed=self.key_pressed[2],
            ),
            refresh=False,
        )
        sd.set_key_image(
            3,
            render_key_tile(
                SCENE_3,
                "当前" if (online and cur == SCENE_3) else "OBS场景",
                active=(online and cur == SCENE_3),
                accent=(95, 210, 130),
                badge="ON" if (online and cur == SCENE_3) else "",
                pressed=self.key_pressed[3],
            ),
            refresh=False,
        )
        sd.set_key_image(
            4,
            render_key_tile(
                SCENE_4,
                "当前" if (online and cur == SCENE_4) else "OBS场景",
                active=(online and cur == SCENE_4),
                accent=(180, 120, 255),
                badge="ON" if (online and cur == SCENE_4) else "",
                pressed=self.key_pressed[4],
            ),
            refresh=False,
        )
        shot_sub = "已保存!" if (self.last_feedback == "SHOT" and time.monotonic() < self.feedback_until) else "OBS 截图"
        sd.set_key_image(
            5,
            render_key_tile(
                "截图",
                shot_sub,
                active=(self.last_feedback == "SHOT" and time.monotonic() < self.feedback_until),
                accent=(60, 200, 210),
                pressed=self.key_pressed[5],
            ),
            refresh=False,
        )

        # 下排 6~10：录制 / 暂停录制 / 推流 / 虚拟摄像头 / 切旋钮测页
        rec_sub = "暂停中" if st.record_paused else ("录制中" if st.recording else "待机")
        sd.set_key_image(
            6,
            render_key_tile(
                "录制",
                rec_sub if online else "未连OBS",
                active=st.recording,
                accent=(235, 65, 65),
                badge="REC" if st.recording else "",
                pressed=self.key_pressed[6],
            ),
            refresh=False,
        )
        sd.set_key_image(
            7,
            render_key_tile(
                "暂停",
                "已暂停" if st.record_paused else "录制暂停",
                active=st.record_paused,
                accent=(245, 190, 45),
                badge="PAUSE" if st.record_paused else "",
                pressed=self.key_pressed[7],
            ),
            refresh=False,
        )
        sd.set_key_image(
            8,
            render_key_tile(
                "推流",
                "直播中" if st.streaming else "未推流",
                active=st.streaming,
                accent=(230, 80, 150),
                badge="LIVE" if st.streaming else "",
                pressed=self.key_pressed[8],
            ),
            refresh=False,
        )
        sd.set_key_image(
            9,
            render_key_tile(
                "虚拟镜头",
                "开启" if st.virtual_cam else "关闭",
                active=st.virtual_cam,
                accent=(75, 195, 140),
                badge="ON" if st.virtual_cam else "",
                pressed=self.key_pressed[9],
            ),
            refresh=False,
        )
        sd.set_key_image(
            10,
            render_key_tile(
                "旋钮测试",
                "切第2页",
                active=False,
                accent=(160, 130, 255),
                badge="P1/2",
                pressed=self.key_pressed[10],
            ),
            refresh=False,
        )

        if refresh:
            sd.refresh()

    def _render_knob_test_tile(self, sd: dev_mod.StreamDock, k: int, refresh: bool = True) -> None:
        val = self.test_knobs[k]
        is_down = self.knob_pressed[k]
        toggled = self.knob_toggled[k]
        sub = "按下!" if is_down else ("已触发(ON)" if toggled else "1~100%")
        sd.set_key_image(
            k,
            render_key_tile(
                f"K{k} {val}%",
                sub,
                active=(is_down or toggled),
                accent=KNOB_ACCENTS[k],
                badge="DOWN" if is_down else ("ON" if toggled else f"#{k}"),
                pressed=(is_down or self.key_pressed[k]),
            ),
            refresh=refresh,
        )

    def _render_page_knob_test(self, sd: dev_mod.StreamDock, refresh: bool = True) -> None:
        st = self.obs_status

        # 上排 1~4：实时镜像 4 个旋钮 1~100% 和按下反馈（方便一边拧旋钮一边同时看主屏+条屏）
        for k in range(1, 5):
            self._render_knob_test_tile(sd, k, refresh=False)

        # 上排 5：OBS 桌面音频静音
        sd.set_key_image(
            5,
            render_key_tile(
                "桌面音",
                "已静音" if st.desktop_muted else "正常",
                active=st.desktop_muted,
                accent=(235, 80, 80),
                badge="MUTE" if st.desktop_muted else "OBS",
                pressed=self.key_pressed[5],
            ),
            refresh=False,
        )

        # 下排 6：OBS 麦克风静音
        sd.set_key_image(
            6,
            render_key_tile(
                "OBS麦",
                "已静音" if st.mic_muted else "正常",
                active=st.mic_muted,
                accent=(235, 80, 80),
                badge="MUTE" if st.mic_muted else "OBS",
                pressed=self.key_pressed[6],
            ),
            refresh=False,
        )

        # 下排 7：OBS 工作室模式
        sd.set_key_image(
            7,
            render_key_tile(
                "工作室",
                "开启" if st.studio_mode else "关闭",
                active=st.studio_mode,
                accent=(75, 165, 255),
                badge="ON" if st.studio_mode else "OBS",
                pressed=self.key_pressed[7],
            ),
            refresh=False,
        )

        # 下排 8：OBS 快捷录制（第 2 页也保留一个录制键）
        sd.set_key_image(
            8,
            render_key_tile(
                "录制",
                "录制中" if st.recording else "待机",
                active=st.recording,
                accent=(235, 65, 65),
                badge="REC" if st.recording else "OBS",
                pressed=self.key_pressed[8],
            ),
            refresh=False,
        )

        # 下排 9：旋钮全部归 50%
        sd.set_key_image(
            9,
            render_key_tile(
                "归50%",
                "重置4旋钮",
                active=self.key_pressed[9],
                accent=(240, 190, 50),
                pressed=self.key_pressed[9],
            ),
            refresh=False,
        )

        # 下排 10：切回第 1 页（OBS 主页）
        sd.set_key_image(
            10,
            render_key_tile(
                "OBS主页",
                "切第1页",
                active=False,
                accent=(70, 175, 255),
                badge="P2/2",
                pressed=self.key_pressed[10],
            ),
            refresh=False,
        )

        if refresh:
            sd.refresh()

    def render_keys(self, sd: dev_mod.StreamDock, refresh: bool = True) -> None:
        if self.page == 0:
            self._render_page_obs(sd, refresh=refresh)
        else:
            self._render_page_knob_test(sd, refresh=refresh)

    def render_strip_slot(self, sd: dev_mod.StreamDock, slot: int, refresh: bool = True) -> None:
        if self.page == 1:
            # 旋钮 1~100% 测试页：4 个旋钮各自独立显示 1~100% + 按下状态
            val = self.test_knobs[slot]
            is_down = self.knob_pressed[slot]
            toggled = self.knob_toggled[slot]
            label = f"旋钮{slot} {'[按]' if is_down else ('ON' if toggled else '')}".strip()
            img = render_strip_meter(
                label,
                val,
                accent=KNOB_ACCENTS[slot],
                muted=toggled and not is_down,
                pressed=is_down,
                value_text=f"{val}%" + (" !" if is_down else ""),
            )
            sd.set_strip_image(slot, img, refresh=refresh)
            return

        # 第 1 页（OBS 主页）：4 个真实系统/设备旋钮
        is_down = self.knob_pressed[slot]
        if slot == 1:
            spk = self.audio.get_speaker()
            img = render_strip_meter(
                "系统音量", spk.percent,
                accent=KNOB_ACCENTS[1], muted=spk.muted, pressed=is_down,
            )
        elif slot == 2:
            mic = self.audio.get_mic()
            img = render_strip_meter(
                "麦克风", mic.percent,
                accent=KNOB_ACCENTS[2], muted=mic.muted, pressed=is_down,
            )
        elif slot == 3:
            img = render_strip_meter(
                "屏幕亮度", self.brightness,
                accent=KNOB_ACCENTS[3], pressed=is_down,
            )
        else:
            obs_tag = self.obs_status.current_scene if self.obs_status.connected else "离线"
            img = render_strip_meter(
                f"切页 P{self.page + 1}/2",
                50 if self.page == 0 else 100,
                accent=KNOB_ACCENTS[4],
                pressed=is_down,
                value_text=obs_tag[:6],
            )
        sd.set_strip_image(slot, img, refresh=refresh)

    def render_all_strips(self, sd: dev_mod.StreamDock, refresh: bool = True) -> None:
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
        self.page = target_page % 2
        for k in range(1, 5):
            self.knob_pressed[k] = False
            self.knob_flash_until[k] = 0.0
        print(f"[PAGE] 切换到第 {self.page + 1} 页 ({'OBS 主页' if self.page == 0 else '旋钮 1~100% 测试页'})")
        self.render_all(sd)

    def handle_key(self, sd: dev_mod.StreamDock, key: int, pressed: bool) -> None:
        self.key_pressed[key] = pressed
        print(f"[KEY]  键 {key:2d} {'按下' if pressed else '松开'} (第{self.page + 1}页)")

        if not pressed:
            self.render_keys(sd)
            return

        if self.page == 0:
            if key == 1:
                ok = self.obs.switch_scene(SCENE_1, transition="直接切换")
                print(f"       -> OBS 切换场景 {SCENE_1}: {'OK' if ok else 'FAIL'}")
            elif key == 2:
                ok = self.obs.switch_scene(SCENE_2)
                print(f"       -> OBS 切换场景 {SCENE_2}: {'OK' if ok else 'FAIL'}")
            elif key == 3:
                ok = self.obs.switch_scene(SCENE_3)
                print(f"       -> OBS 切换场景 {SCENE_3}: {'OK' if ok else 'FAIL'}")
            elif key == 4:
                ok = self.obs.switch_scene(SCENE_4)
                print(f"       -> OBS 切换场景 {SCENE_4}: {'OK' if ok else 'FAIL'}")
            elif key == 5:
                saved = self.obs.save_screenshot()
                if saved:
                    self.last_feedback = "SHOT"
                    self.feedback_until = time.monotonic() + 2.0
                    print(f"       -> OBS 截图已保存: {saved}")
                else:
                    print("       -> OBS 截图失败（请检查 OBS 是否已连接）")
            elif key == 6:
                res = self.obs.toggle_record()
                print(f"       -> OBS 录制切换: {res}")
            elif key == 7:
                ok = self.obs.toggle_record_pause()
                print(f"       -> OBS 暂停/恢复录制: {'OK' if ok else 'FAIL'}")
            elif key == 8:
                res = self.obs.toggle_stream()
                print(f"       -> OBS 推流切换: {res}")
            elif key == 9:
                res = self.obs.toggle_virtual_cam()
                print(f"       -> OBS 虚拟摄像头切换: {res}")
            elif key == 10:
                self._switch_page(sd, 1)
                return

            self.obs_status = self.obs.get_status()
            self.render_all(sd)
        else:
            if key in (1, 2, 3, 4):
                # 按上方镜像键也可直接切换该旋钮的 toggle 状态
                self.knob_toggled[key] = not self.knob_toggled[key]
                print(f"       -> 旋钮 {key} 测试态={self.knob_toggled[key]}")
            elif key == 5:
                res = self.obs.toggle_input_mute("桌面音频")
                print(f"       -> OBS 桌面音频静音: {res}")
            elif key == 6:
                res = self.obs.toggle_input_mute("麦克风/Aux")
                print(f"       -> OBS 麦克风静音: {res}")
            elif key == 7:
                res = self.obs.toggle_studio_mode()
                print(f"       -> OBS 工作室模式: {res}")
            elif key == 8:
                res = self.obs.toggle_record()
                print(f"       -> OBS 录制切换: {res}")
            elif key == 9:
                for k in range(1, 5):
                    self.test_knobs[k] = 50
                    self.knob_toggled[k] = False
                    self.knob_pressed[k] = False
                    self.knob_flash_until[k] = 0.0
                print("       -> 4 个测试旋钮已复位到 50%")
            elif key == 10:
                self._switch_page(sd, 0)
                return

            self.obs_status = self.obs.get_status()
            self.render_all(sd)

    def handle_knob_rotate(self, sd: dev_mod.StreamDock, knob: int, direction: int) -> None:
        arrow = "顺时针(+)" if direction > 0 else "逆时针(-)"

        if self.page == 1:
            # 1%~100% 完整独立测试（只局部刷新该旋钮对应的条屏格和上方按键，响应更快）
            new_val = max(1, min(100, self.test_knobs[knob] + direction * self.step))
            self.test_knobs[knob] = new_val
            print(f"[KNOB] 旋钮 {knob} {arrow} -> {new_val}% (测试页)")
            self.render_strip_slot(sd, knob, refresh=False)
            self._render_knob_test_tile(sd, knob, refresh=True)
            return

        # 第 1 页（OBS 主页）真实功能
        if knob == 1:
            lv = self.audio.change_speaker(direction * self.step)
            print(f"[KNOB] 旋钮 1 {arrow} -> 系统音量 {lv.percent}% (mute={lv.muted})")
            self.render_strip_slot(sd, 1, refresh=True)
        elif knob == 2:
            lv = self.audio.change_mic(direction * self.step)
            print(f"[KNOB] 旋钮 2 {arrow} -> 麦克风 {lv.percent}% (mute={lv.muted})")
            self.render_strip_slot(sd, 2, refresh=True)
        elif knob == 3:
            self.brightness = max(5, min(100, self.brightness + direction * self.step))
            sd.set_brightness(self.brightness)
            print(f"[KNOB] 旋钮 3 {arrow} -> 屏幕亮度 {self.brightness}%")
            self.render_strip_slot(sd, 3, refresh=True)
        elif knob == 4:
            print(f"[KNOB] 旋钮 4 {arrow} -> 切换页面")
            self._switch_page(sd, self.page + (1 if direction > 0 else -1))

    def handle_knob_press(self, sd: dev_mod.StreamDock, knob: int, pressed: bool) -> None:
        # 实测本机 MBox-N4 旋钮按下时只上报 state=1（不会上报松开包 state=0），
        # 因此按下后短暂闪烁高亮（0.18s），再由主循环自动回弹，绝不卡在“按下中”。
        if not pressed:
            self.knob_pressed[knob] = False
            self.knob_flash_until[knob] = 0.0
            self.render_strip_slot(sd, knob, refresh=(self.page == 0))
            if self.page == 1:
                self._render_knob_test_tile(sd, knob, refresh=True)
            return

        print(f"[KNOB] 旋钮 {knob} 按下 (第{self.page + 1}页)")
        self.knob_pressed[knob] = True
        self.knob_flash_until[knob] = time.monotonic() + 0.18

        if self.page == 1:
            self.knob_toggled[knob] = not self.knob_toggled[knob]
            print(f"       -> 旋钮 {knob} 翻转状态: {'ON' if self.knob_toggled[knob] else 'OFF'} (当前 {self.test_knobs[knob]}%)")
            self.render_strip_slot(sd, knob, refresh=False)
            self._render_knob_test_tile(sd, knob, refresh=True)
            return

        if knob == 1:
            lv = self.audio.toggle_speaker_mute()
            print(f"       -> 系统音量静音={lv.muted}")
        elif knob == 2:
            lv = self.audio.toggle_mic_mute()
            print(f"       -> 麦克风静音={lv.muted}")
        elif knob == 3:
            self.brightness = 20 if self.brightness > 40 else 75
            sd.set_brightness(self.brightness)
            print(f"       -> 屏幕亮度快速切换为 {self.brightness}%")
        elif knob == 4:
            self._switch_page(sd, 1 if self.page == 0 else 0)
            return

        self.render_strip_slot(sd, knob, refresh=True)

    def handle_swipe(self, sd: dev_mod.StreamDock, direction: int) -> None:
        print(f"[TOUCH] 触摸条 {'右滑' if direction > 0 else '左滑'} -> 切页")
        self._switch_page(sd, self.page + (1 if direction > 0 else -1))

    def handle_touch_tap(self, sd: dev_mod.StreamDock, zone: int) -> None:
        print(f"[TOUCH] 触摸条 点按 区域 {zone}")
        # 点按底部条屏对应区域，触发一次与按下该旋钮相同的动作
        self.handle_knob_press(sd, zone, True)

    # ------------------------------------------------------------ 主循环

    def run(self, duration: float = 0.0) -> int:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        print("=" * 64)
        print("MBox-N4 轻量控制程序启动（OBS + 4 旋钮联动）")
        print(f"初始页面: 第 {self.page + 1} 页 ({'OBS 主页' if self.page == 0 else '旋钮 1~100% 测试页'}) | 步进: {self.step}%")
        print("=" * 64)

        self.obs_status = self.obs.get_status()
        if self.obs_status.connected:
            print(f"[OBS] 已连接 (127.0.0.1:{self.obs.config.port}) | 当前场景: {self.obs_status.current_scene} | 场景列表: {list(self.obs_status.scenes)}")
        else:
            print(f"[OBS] 暂未连接 ({self.obs_status.error})，将在后台自动重连")

        with dev_mod.StreamDock(verbose=False) as sd:
            sd.init(brightness=self.brightness)
            # 清空握手前可能残留的旧输入报文
            while sd.read(dev_mod.INPUT_REPORT_SIZE, 20):
                pass
            self.render_all(sd)
            print("[N4]  设备已接管并刷新界面。按 Ctrl+C 退出。\n")

            started = time.monotonic()
            last_ka = started
            last_poll = started
            try:
                while duration <= 0 or (time.monotonic() - started) < duration:
                    now = time.monotonic()

                    # 每 10 秒发送一次保活心跳
                    if now - last_ka >= 10.0:
                        sd.keep_alive()
                        last_ka = now

                    # 旋钮按下短暂闪烁（约 0.18s）后自动回弹（N4 固件不会上报旋钮松开包）
                    expired_knobs = [
                        k for k in range(1, 5)
                        if self.knob_pressed[k] and now >= self.knob_flash_until[k]
                    ]
                    if expired_knobs:
                        for k in expired_knobs:
                            self.knob_pressed[k] = False
                            self.knob_flash_until[k] = 0.0
                            self.render_strip_slot(sd, k, refresh=False)
                            if self.page == 1:
                                self._render_knob_test_tile(sd, k, refresh=False)
                        sd.refresh()

                    # 每 1.5 秒同步一次 OBS 状态（防止在 OBS 窗口内手动切场景/录制时不同步）
                    if now - last_poll >= 1.5:
                        new_st = self.obs.get_status()
                        if new_st != self.obs_status:
                            self.obs_status = new_st
                            self.render_all(sd)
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
                    elif ev.kind == "knob_rotate" and ev.knob is not None and ev.direction is not None:
                        self.handle_knob_rotate(sd, ev.knob, ev.direction)
                    elif ev.kind == "knob_press" and ev.knob is not None:
                        self.handle_knob_press(sd, ev.knob, ev.pressed)
                    elif ev.kind == "swipe" and ev.direction is not None:
                        self.handle_swipe(sd, ev.direction)
                    elif ev.kind == "touch_tap":
                        zone = protocol.TOUCH_TAP_ZONES.get(ev.raw_index)
                        if zone is not None:
                            self.handle_touch_tap(sd, zone)
                    else:
                        print(f"[RAW] {ev}")
            except KeyboardInterrupt:
                print("\n正在退出……")
            finally:
                self.obs.disconnect()
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="MBox-N4 轻量控制程序（OBS + 旋钮测试）")
    ap.add_argument("--knob-test", action="store_true", help="启动直接进入第 2 页：4 个旋钮独立 1~100% 硬件测试模式")
    ap.add_argument("--step", type=int, default=5, help="旋钮每格变化步进（默认 5，可设为 1）")
    ap.add_argument("--brightness", type=int, default=75, help="初始屏幕亮度（5~100，默认 75）")
    ap.add_argument("--seconds", type=float, default=0, help="运行秒数，0 表示一直运行")
    args = ap.parse_args()

    app = N4App(knob_test=args.knob_test, step=args.step, brightness=args.brightness)
    return app.run(duration=args.seconds)


if __name__ == "__main__":
    raise SystemExit(main())

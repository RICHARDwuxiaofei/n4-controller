"""OBS Studio WebSocket v5 轻量客户端。

自动读取本机 `%APPDATA%\\obs-studio\\plugin_config\\obs-websocket\\config.json`
里的端口与密码，支持断线自动重连，不依赖任何 StreamDock 插件宿主。
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import obsws_python as obs


DEFAULT_OBS_WS_CONFIG = Path(
    os.path.expandvars(r"%APPDATA%\obs-studio\plugin_config\obs-websocket\config.json")
)


@dataclass
class OBSConfig:
    host: str = "127.0.0.1"
    port: int = 4455
    password: str = ""


@dataclass
class OBSStatus:
    connected: bool = False
    current_scene: str = ""
    scenes: tuple[str, ...] = ()
    recording: bool = False
    record_paused: bool = False
    streaming: bool = False
    virtual_cam: bool = False
    studio_mode: bool = False
    desktop_muted: bool = False
    mic_muted: bool = False
    error: str = ""


def load_obs_config(path: Path = DEFAULT_OBS_WS_CONFIG) -> OBSConfig:
    """从本机 OBS websocket 配置文件自动读取端口和密码。"""
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        return OBSConfig(
            host="127.0.0.1",
            port=int(data.get("server_port", 4455)),
            password=str(data.get("server_password", "")),
        )
    return OBSConfig()


class OBSController:
    """面向 MBox-N4 的 OBS 控制器，自动重连、异常安全。"""

    def __init__(self, config: OBSConfig | None = None, timeout: float = 2.0):
        self.config = config or load_obs_config()
        self.timeout = timeout
        self._client: obs.ReqClient | None = None
        self._last_retry: float = 0.0
        self._retry_interval: float = 3.0

    def connect(self, force: bool = False) -> bool:
        if self._client is not None:
            return True
        now = time.monotonic()
        if not force and (now - self._last_retry) < self._retry_interval:
            return False
        self._last_retry = now
        try:
            self._client = obs.ReqClient(
                host=self.config.host,
                port=self.config.port,
                password=self.config.password,
                timeout=self.timeout,
            )
            return True
        except Exception:
            self._client = None
            return False

    def disconnect(self) -> None:
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass
            finally:
                self._client = None

    def _call(self, fn_name: str, *args: Any, **kwargs: Any) -> tuple[bool, Any]:
        """执行 OBS RPC，返回 (是否成功, 返回值)。

        注意：obsws-python 对无响应体请求（如切场景、切换工作室模式）在成功时返回 None，
        因此必须用布尔标志区分「调用成功但返回 None」与「抛异常失败」。
        """
        if not self.connect(force=True):
            return False, None
        assert self._client is not None
        try:
            fn = getattr(self._client, fn_name)
            return True, fn(*args, **kwargs)
        except Exception:
            # 尝试重连一次
            self.disconnect()
            if not self.connect(force=True):
                return False, None
            try:
                fn = getattr(self._client, fn_name)
                return True, fn(*args, **kwargs)
            except Exception:
                self.disconnect()
                return False, None

    # ------------------------------------------------------------ 状态查询

    def get_status(self) -> OBSStatus:
        if not self.connect():
            return OBSStatus(connected=False, error="OBS 未连接")
        assert self._client is not None
        try:
            scene_resp = self._client.get_scene_list()
            rec_resp = self._client.get_record_status()
            stream_resp = self._client.get_stream_status()
            vcam_resp = self._client.get_virtual_cam_status()
            studio_resp = self._client.get_studio_mode_enabled()

            desktop_muted = False
            mic_muted = False
            try:
                desktop_muted = bool(self._client.get_input_mute("桌面音频").input_muted)
            except Exception:
                pass
            try:
                mic_muted = bool(self._client.get_input_mute("麦克风/Aux").input_muted)
            except Exception:
                pass

            scene_names = tuple(s["sceneName"] for s in scene_resp.scenes)
            return OBSStatus(
                connected=True,
                current_scene=str(scene_resp.current_program_scene_name or ""),
                scenes=scene_names,
                recording=bool(rec_resp.output_active),
                record_paused=bool(rec_resp.output_paused),
                streaming=bool(stream_resp.output_active),
                virtual_cam=bool(vcam_resp.output_active),
                studio_mode=bool(studio_resp.studio_mode_enabled),
                desktop_muted=desktop_muted,
                mic_muted=mic_muted,
            )
        except Exception as exc:
            self.disconnect()
            return OBSStatus(connected=False, error=str(exc))

    # ------------------------------------------------------------ 常用动作

    def switch_scene(self, scene_name: str, transition: str | None = None) -> bool:
        if transition:
            self._call("set_current_scene_transition", transition)
        ok, _ = self._call("set_current_program_scene", scene_name)
        return ok

    def toggle_record(self) -> bool | None:
        ok, res = self._call("toggle_record")
        if not ok or res is None:
            return None
        return getattr(res, "output_active", None)

    def toggle_record_pause(self) -> bool:
        ok, _ = self._call("toggle_record_pause")
        return ok

    def toggle_stream(self) -> bool | None:
        ok, res = self._call("toggle_stream")
        if not ok or res is None:
            return None
        return getattr(res, "output_active", None)

    def toggle_virtual_cam(self) -> bool | None:
        ok, res = self._call("toggle_virtual_camera")
        if not ok or res is None:
            return None
        return getattr(res, "output_active", None)

    def toggle_studio_mode(self) -> bool | None:
        st = self.get_status()
        if not st.connected:
            return None
        target = not st.studio_mode
        ok, _ = self._call("set_studio_mode_enabled", target)
        return target if ok else None

    def change_input_gain(self, input_name: str, delta_db: float) -> float | None:
        """Adjust only a named OBS input; never change Windows mixer or capture settings."""
        if not input_name.strip() or not math.isfinite(delta_db):
            return None
        ok, res = self._call("get_input_volume", input_name)
        level = getattr(res, "input_volume_db", None)
        if not ok or isinstance(level, bool) or not isinstance(level, (int, float)) or not math.isfinite(level):
            return None
        # Don't add boost or make a large jump if a manually set value is outside the range.
        target = round(max(min(-60.0, level), min(max(0.0, level), level + delta_db)), 2)
        if target == level:
            return float(level)
        ok, _ = self._call("set_input_volume", input_name, vol_db=target)
        return target if ok else None

    def toggle_input_mute(self, input_name: str) -> bool | None:
        ok, res = self._call("toggle_input_mute", input_name)
        if not ok or res is None:
            return None
        return getattr(res, "input_muted", None)

    def save_screenshot(self, save_dir: Path | None = None) -> Path | None:
        """截取 OBS 当前活动场景并保存 PNG，默认存到用户图片/OBS Screenshots 目录。"""
        st = self.get_status()
        if not st.connected or not st.current_scene:
            return None
        out_dir = save_dir or (Path.home() / "Pictures" / "OBS Screenshots")
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d_%H-%M-%S")
        safe_scene = "".join(c if c.isalnum() or c in "-_" else "_" for c in st.current_scene)
        out_path = out_dir / f"OBS_{safe_scene}_{ts}.png"
        ok, _ = self._call(
            "save_source_screenshot",
            name=st.current_scene,
            img_format="png",
            file_path=str(out_path),
            width=None,
            height=None,
            quality=-1,
        )
        return out_path if ok else None

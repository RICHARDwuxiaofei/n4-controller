"""配置加载。

分三层，后者覆盖前者：

1. ``DEFAULTS``（本文件内）—— 兜底，保证任何情况下都能跑
2. ``config.example.json`` —— 通用示例，随仓库分发
3. ``config.json`` —— **个人配置，不入库**（见 .gitignore）

场景名、自定义图标目录这类和个人环境绑定的东西全部走这里，
不要在代码里写死。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from src.actions import ensure_profiles

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "config.json"
EXAMPLE_FILE = ROOT / "config.example.json"

DEFAULTS: dict[str, Any] = {
    "device": {
        "vid": 0x6602,
        "pid": 0x1001,
        "brightness": 75,
        "step": 5,
    },
    "obs": {
        "host": "127.0.0.1",
        "port": 4455,
        "password": "",
        "scenes": ["Scene 1", "Scene 2", "Scene 3", "Scene 4"],
    },
    "icons": {
        "use_custom": False,
        # 开启自定义图标后，从此目录解析相对路径。
        "dir": "",
        "scene1_on": "",
        "scene1_off": "",
        "scene2_on": "",
        "scene2_off": "",
    },
    "discord": {
        "enabled": True,
        "client_id": "",
        "client_secret": "",
        "access_token": "",
        "hotkey_fallback": True,
        "mute_hotkey": "ctrl+shift+m",
        "deaf_hotkey": "ctrl+shift+d",
    },
    "ui": {
        "tray": True,
        "start_minimized": False,
    },
}


def _merge(base: dict, over: dict | None) -> dict:
    """深合并：over 里的键逐个覆盖 base，嵌套字典递归处理。"""
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None, *, quiet: bool = False) -> dict:
    """读取配置。

    :param path: 指定配置文件；不指定时优先 config.json，其次 config.example.json
    :return: 合并后的配置字典，键 ``device`` / ``obs`` / ``icons`` / ``ui``，
             另有一个派生出来的 ``scenes``（固定 4 项，对应上排 1~4 键）
    """
    if path is not None:
        target: Path | None = Path(path)
    elif CONFIG_FILE.exists():
        target = CONFIG_FILE
    elif EXAMPLE_FILE.exists():
        target = EXAMPLE_FILE
    else:
        target = None

    data: dict = {}
    if target is not None and target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            if not quiet:
                print(f"[配置] {target.name} 解析失败，改用默认值：{exc}")
            data = {}

    cfg = _merge(DEFAULTS, data)

    # 场景名补齐到 4 个，缺的用 Scene N 兜底
    scenes = [str(s) for s in (cfg["obs"].get("scenes") or [])]
    while len(scenes) < 4:
        scenes.append(f"Scene {len(scenes) + 1}")
    cfg["scenes"] = scenes[:4]

    # 确保配置档 / 多页 / 10键+4旋钮结构完整
    ensure_profiles(cfg)

    return cfg


def write_personal_config(path: str | Path | None = None, **overrides) -> Path:
    """生成一份个人配置（供 GUI 的「保存设置」使用）。

    :param overrides: 形如 ``obs={"scenes": [...]}`` 的覆盖项
    :return: 实际写入的路径
    """
    target = Path(path) if path else CONFIG_FILE
    base = load_config(quiet=True)
    base.pop("scenes", None)
    target.write_text(
        json.dumps(_merge(base, overrides), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target

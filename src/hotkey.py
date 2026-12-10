"""Windows 全局热键模拟工具（只用标准库 ctypes + SendInput）。

主要用途：
1. 作为 Discord RPC 的兜底方案（例如 Discord 没填 RPC 凭据或无法连接 IPC 时，
   可通过热键切换静音/耳机静音，用户需在 Discord 设置里开启对应全局快捷键）。
2. 为后续扩展通用热键动作（Hotkey）提供底层原语。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import time
import unicodedata
from typing import Sequence

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

# 常用虚拟键码（Win32 VK_*）
VK_CODES: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "alt": 0x12,
    "menu": 0x12,
    "win": 0x5B,
    "space": 0x20,
    "enter": 0x0D,
    "esc": 0x1B,
    "tab": 0x09,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_play_pause": 0xB3,
    "media_stop": 0xB2,
    **{chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(i): ord("0") + i for i in range(10)},
    **{f"f{i}": 0x70 + (i - 1) for i in range(1, 13)},
}


if os.name == "nt":
    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("ki", _KEYBDINPUT),
            ("mi", _MOUSEINPUT),
            ("hi", _HARDWAREINPUT),
        ]

    class _INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("union", _INPUT_UNION),
        ]


def parse_hotkey(combo: str | Sequence[str]) -> list[int]:
    """把类似 'ctrl+shift+m' 或 ['ctrl', 'shift', 'm'] 转成 VK 列表。"""
    if isinstance(combo, str):
        parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    else:
        parts = [str(p).strip().lower() for p in combo if str(p).strip()]
    if not parts:
        raise ValueError("热键不能为空")
    vks: list[int] = []
    for p in parts:
        if p not in VK_CODES:
            raise ValueError(f"不支持的按键名: {p!r}")
        vks.append(VK_CODES[p])
    return vks


def _text_key_events(value: str) -> list[tuple[int, int]]:
    # Only printable, single-line text: no Enter, Tab, Esc, or invisible controls.
    if (not value or len(value) > 256
            or any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in {"Zl", "Zp"}
                   for c in value)):
        return []
    raw = value.encode("utf-16-le")
    units = [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]
    return [(unit, flag) for unit in units
            for flag in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]


def send_text(value: str) -> bool:
    """Type one literal line at the foreground caret without using the clipboard."""
    events = _text_key_events(value)
    if os.name != "nt" or not events:
        return False

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    target = user32.GetForegroundWindow()
    if not target or any(user32.GetAsyncKeyState(VK_CODES[key]) & 0x8000
                         for key in ("ctrl", "alt", "shift", "win")) or user32.GetAsyncKeyState(0x5C) & 0x8000:
        return False

    inputs = (_INPUT * len(events))()
    for i, (unit, flag) in enumerate(events):
        inputs[i].type = INPUT_KEYBOARD
        inputs[i].union.ki = _KEYBDINPUT(wVk=0, wScan=unit, dwFlags=flag)
    if target != user32.GetForegroundWindow():
        return False
    # One ordered batch; never retry partial submission and risk typing twice.
    return user32.SendInput(len(inputs), inputs, ctypes.sizeof(_INPUT)) == len(inputs)


def send_hotkey(combo: str | Sequence[str], *, hold_sec: float = 0.02) -> bool:
    """在 Windows 上通过 SendInput 发送一次组合键按下并松开。

    非 Windows 平台或入参非法时返回 False，不抛致命异常。
    """
    if os.name != "nt":
        return False
    try:
        vks = parse_hotkey(combo)
    except ValueError:
        return False

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    down_inputs = (_INPUT * len(vks))()
    for i, vk in enumerate(vks):
        down_inputs[i].type = INPUT_KEYBOARD
        down_inputs[i].union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)

    sent_down = user32.SendInput(len(vks), down_inputs, ctypes.sizeof(_INPUT))
    if hold_sec > 0:
        time.sleep(hold_sec)

    up_inputs = (_INPUT * len(vks))()
    for i, vk in enumerate(reversed(vks)):
        up_inputs[i].type = INPUT_KEYBOARD
        up_inputs[i].union.ki = _KEYBDINPUT(
            wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
        )

    sent_up = user32.SendInput(len(vks), up_inputs, ctypes.sizeof(_INPUT))
    return sent_down == len(vks) and sent_up == len(vks)

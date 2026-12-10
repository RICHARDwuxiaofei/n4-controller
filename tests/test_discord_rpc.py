"""Discord RPC 客户端与热键兜底的离线单测（不依赖真机与 Discord 客户端）。"""

from __future__ import annotations

import io
import json
import os
import struct
import sys
import time
from typing import Any

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import discord_rpc as dc  # noqa: E402
from src import hotkey  # noqa: E402
from src.config import load_config  # noqa: E402


class _FakePipe:
    """用内存队列模拟全双工命名管道，支持多线程读写与 close()。"""

    def __init__(self, auto_responder=None) -> None:
        self._rx_buf = bytearray()
        self._cond = __import__("threading").Condition()
        self._closed = False
        self.written: list[tuple[int, dict[str, Any]]] = []
        self._auto_responder = auto_responder

    def push_server_frame(self, op: int, payload: dict[str, Any]) -> None:
        raw = dc.encode_frame(op, payload)
        with self._cond:
            self._rx_buf.extend(raw)
            self._cond.notify_all()

    def write(self, data: bytes) -> int:
        op, length = struct.unpack("<II", data[:8])
        msg = json.loads(data[8:8 + length].decode("utf-8"))
        self.written.append((op, msg))
        if self._auto_responder is not None:
            for resp_op, resp_msg in self._auto_responder(op, msg):
                self.push_server_frame(resp_op, resp_msg)
        return len(data)

    def flush(self) -> None:
        pass

    def read(self, n: int) -> bytes:
        with self._cond:
            while not self._rx_buf and not self._closed:
                self._cond.wait(timeout=0.5)
            if not self._rx_buf and self._closed:
                return b""
            out = bytes(self._rx_buf[:n])
            del self._rx_buf[:n]
            return out

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


# ---------------------------------------------------------------- 组帧 / 解帧


def test_encode_decode_frame_roundtrip():
    payload = {"cmd": "SET_VOICE_SETTINGS", "args": {"mute": True}, "nonce": "abc"}
    raw = dc.encode_frame(dc.OP_FRAME, payload)
    op, length = struct.unpack("<II", raw[:8])
    assert op == dc.OP_FRAME
    assert length == len(raw) - 8
    decoded_op, decoded_payload = dc.read_frame(io.BytesIO(raw))
    assert decoded_op == dc.OP_FRAME
    assert decoded_payload == payload


def test_read_frame_rejects_eof():
    with pytest.raises(EOFError):
        dc.read_frame(io.BytesIO(b"\x01\x00\x00\x00"))


# ---------------------------------------------------------------- 未配置 / 断连降级


def test_unconfigured_degrades_gracefully_with_hotkey_fallback():
    sent: list[str] = []
    client = dc.DiscordRPCClient(
        {"enabled": True, "client_id": "", "client_secret": "", "hotkey_fallback": True},
        hotkey_sender=lambda combo: (sent.append(combo) or True),
    )
    st = client.get_status()
    assert st.configured is False
    assert st.connected is False
    assert st.mode == "unconfigured"

    # 不起线程也能安全调用，不会阻塞或崩
    ok, via = client.toggle_mute()
    assert ok is True
    assert via == "hotkey"
    assert sent == ["ctrl+shift+m"]
    # 走热键兜底时不瞎猜状态
    assert client.get_status().mute is None

    ok2, via2 = client.toggle_deaf()
    assert ok2 is True
    assert via2 == "hotkey"
    assert sent == ["ctrl+shift+m", "ctrl+shift+d"]
    assert client.get_status().deaf is None


def test_unconfigured_without_hotkey_fallback_returns_false():
    client = dc.DiscordRPCClient(
        {"enabled": True, "client_id": "", "client_secret": "", "hotkey_fallback": False},
    )
    ok, reason = client.toggle_mute()
    assert ok is False
    assert "未配置" in reason


def test_missing_pipe_marks_disconnected_without_crash():
    def no_pipe(_path: str):
        raise FileNotFoundError("no pipe")

    client = dc.DiscordRPCClient(
        {"client_id": "123", "client_secret": "sec", "hotkey_fallback": False},
        pipe_opener=no_pipe,
        reconnect_interval=1.0,
    )
    client.start()
    try:
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and client.get_status().mode != "disconnected":
            time.sleep(0.02)
        st = client.get_status()
        assert st.configured is True
        assert st.connected is False
        assert st.mode == "disconnected"
        ok, _ = client.toggle_mute()
        assert ok is False
    finally:
        client.stop()


# ---------------------------------------------------------------- 完整握手 + VOICE_SETTINGS_UPDATE 状态权威来源


def test_rpc_handshake_subscribe_and_voice_settings_update_authority():
    pipes: list[_FakePipe] = []

    def responder(op: int, msg: dict[str, Any]):
        if op == dc.OP_HANDSHAKE:
            return [(dc.OP_FRAME, {"cmd": "DISPATCH", "evt": "READY", "data": {"user": {"username": "nagi"}}})]
        cmd = msg.get("cmd")
        nonce = msg.get("nonce")
        if cmd == "AUTHENTICATE":
            return [(dc.OP_FRAME, {"cmd": "AUTHENTICATE", "nonce": nonce, "data": {"user": {"username": "nagi"}}})]
        if cmd == "GET_VOICE_SETTINGS":
            return [(dc.OP_FRAME, {"cmd": "GET_VOICE_SETTINGS", "nonce": nonce, "data": {"mute": False, "deaf": False}})]
        if cmd == "SUBSCRIBE":
            return [(dc.OP_FRAME, {"cmd": "SUBSCRIBE", "nonce": nonce, "evt": "VOICE_SETTINGS_UPDATE", "data": {"evt": "VOICE_SETTINGS_UPDATE"}})]
        if cmd == "SET_VOICE_SETTINGS":
            # 刻意让 ACK 不带 data，只通过后续 VOICE_SETTINGS_UPDATE 推送真值，验证不靠本地猜测！
            return [(dc.OP_FRAME, {"cmd": "SET_VOICE_SETTINGS", "nonce": nonce, "data": {}})]
        return []

    def open_fake(path: str):
        if not path.endswith("-0"):
            raise FileNotFoundError(path)
        p = _FakePipe(auto_responder=responder)
        pipes.append(p)
        return p

    client = dc.DiscordRPCClient(
        {"client_id": "cid_demo", "client_secret": "csec_demo"},
        pipe_opener=open_fake,
        token_fetcher=lambda cid, sec: "fake_access_token",
    )
    client.start()
    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not client.get_status().connected:
            time.sleep(0.02)
        st = client.get_status()
        assert st.connected is True
        assert st.mode == "connected"
        assert st.username == "nagi"
        assert st.mute is False
        assert st.deaf is False

        # 发 toggle_mute 后，只发出 SET_VOICE_SETTINGS(mute=True)，本地 mute 仍应保持 False
        ok, via = client.toggle_mute()
        assert ok is True
        assert via == "rpc"
        assert client.get_status().mute is False

        # 服务端推 VOICE_SETTINGS_UPDATE 后，状态才跟着变成 True
        pipes[0].push_server_frame(
            dc.OP_FRAME,
            {"cmd": "DISPATCH", "evt": "VOICE_SETTINGS_UPDATE", "data": {"mute": True, "deaf": False}},
        )
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and client.get_status().mute is not True:
            time.sleep(0.02)
        assert client.get_status().mute is True
        assert client.get_status().deaf is False
    finally:
        client.stop()


# ---------------------------------------------------------------- 热键解析 & 配置默认项


def test_hotkey_parse_and_invalid():
    assert hotkey.parse_hotkey("ctrl+shift+m") == [0x11, 0x10, ord("M")]
    assert hotkey.parse_hotkey(["Ctrl", "Shift", "D"]) == [0x11, 0x10, ord("D")]
    with pytest.raises(ValueError):
        hotkey.parse_hotkey("")
    with pytest.raises(ValueError):
        hotkey.parse_hotkey("ctrl+unknown_key_xyz")


def test_config_contains_discord_section_without_secrets():
    cfg = load_config(path="config.example.json", quiet=True)
    assert "discord" in cfg
    assert cfg["discord"]["client_id"] == ""
    assert cfg["discord"]["client_secret"] == ""
    assert cfg["discord"]["hotkey_fallback"] is True
    assert cfg["discord"]["mute_hotkey"] == "ctrl+shift+m"

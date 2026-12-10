from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from queue import Full, Queue
from threading import Thread
from time import monotonic
from typing import Callable

PLAYER_COMMANDS = {
    "player_prev": "previous",
    "player_toggle": "toggle",
    "player_next": "next",
    "player_stop": "stop",
    "player_back": "back",
    "player_forward": "forward",
}
FALLBACK_KEYS = {
    "previous": "media_prev", "toggle": "media_play_pause",
    "next": "media_next", "stop": "media_stop",
}


@dataclass(frozen=True)
class MediaState:
    title: str = ""
    artist: str = ""
    status: str = "idle"
    elapsed: int = 0
    duration: int = 0
    can_seek: bool = False
    notice: str = ""
    source_app: str = ""

    @property
    def progress(self) -> int:
        return round(self.elapsed * 100 / self.duration) if self.duration else 0

    @property
    def timeline_text(self) -> str:
        def display(seconds: int) -> str:
            return f"{seconds // 60}:{seconds % 60:02d}"
        return f"{display(self.elapsed)}/{display(self.duration)}" if self.duration else "无进度"

    @property
    def status_text(self) -> str:
        return {
            "playing": "播放中", "paused": "已暂停", "stopped": "已停止",
            "idle": "没有媒体会话", "limited": "仅媒体键",
        }.get(self.status, "读取中")


def _text(v) -> str:
    return " ".join(str(v or "").split())[:150]


def _seconds(value) -> float:
    return float(value.total_seconds()) if hasattr(value, "total_seconds") else 0.0


def _position(timeline, info) -> float:
    value = _seconds(timeline.position)
    ts = timeline.last_updated_time
    status = str(getattr(info.playback_status, "name", "")).lower()
    if status == "playing" and ts is not None and ts.tzinfo is not None:
        from datetime import datetime, timezone

        lag = (datetime.now(timezone.utc) - ts).total_seconds()
        if 0.0 <= lag < 300.0:
            rate = getattr(info, "playback_rate", None)
            value += lag * (rate if isinstance(rate, (int, float)) and rate > 0 else 1.0)
    return value


class BackendUnavailable(Exception):
    pass


class WinRTMedia:
    def __init__(self):
        self.manager = None
        self._manager_class = None

    async def session(self):
        try:
            if self._manager_class is None:
                import winrt.windows.foundation  # Register async WinRT interfaces.
                from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager

                self._manager_class = GlobalSystemMediaTransportControlsSessionManager
            if self.manager is None:
                self.manager = await self._manager_class.request_async()
            return self.manager.get_current_session()
        except (ImportError, OSError) as exc:
            self.manager = None
            raise BackendUnavailable from exc

    async def read(self) -> MediaState:
        session = await self.session()
        if session is None:
            return MediaState()
        info = session.get_playback_info()
        state = str(getattr(info.playback_status, "name", "idle")).lower()
        timeline = session.get_timeline_properties()
        start, end = _seconds(timeline.start_time), _seconds(timeline.end_time)
        duration = max(0, int(end - start))
        elapsed = min(duration, max(0, int(_position(timeline, info) - start))) if duration else 0
        seek = duration > 0 and bool(info.controls.is_playback_position_enabled)
        props = await session.try_get_media_properties_async()
        return MediaState(
            _text(props.title), _text(props.artist), state, elapsed, duration, seek,
            source_app=_text(getattr(session, "source_app_user_model_id", "")),
        )

    async def command(self, name: str) -> tuple[bool, str]:
        session = await self.session()
        if session is None:
            return False, "没有媒体会话"
        fields = {
            "previous": ("is_previous_enabled", "try_skip_previous_async"),
            "toggle": ("is_play_pause_toggle_enabled", "try_toggle_play_pause_async"),
            "next": ("is_next_enabled", "try_skip_next_async"),
            "stop": ("is_stop_enabled", "try_stop_async"),
        }
        info = session.get_playback_info()
        if name in fields:
            flag, method = fields[name]
            if not getattr(info.controls, flag):
                return False, "播放器不支持"
            sent = await getattr(session, method)()
            return (True, "") if sent else (False, "播放器未接受")
        if name not in {"back", "forward", "start"} or not info.controls.is_playback_position_enabled:
            return False, "不支持进度跳转"
        timeline = session.get_timeline_properties()
        start = max(_seconds(timeline.start_time), _seconds(timeline.min_seek_time))
        max_seek = _seconds(timeline.max_seek_time)
        end_time = _seconds(timeline.end_time)
        end = min(max_seek, end_time) if max_seek > start else end_time
        if end <= start:
            return False, "没有可跳转范围"
        target = start if name == "start" else _position(timeline, info) + (10 if name == "forward" else -10)
        ticks = int(max(start, min(end, target)) * 10_000_000)
        sent = await session.try_change_playback_position_async(ticks)
        return (True, "") if sent else (False, "播放器未接受")


class MediaPanel:
    """One idle-blocking worker, created only when the Player page is used."""

    def __init__(self, fallback: Callable[[str], bool], engine=None):
        self.backend = engine or WinRTMedia()
        self.state = MediaState()
        self._fallback = fallback
        self._jobs: Queue[str] = Queue(maxsize=6)
        self._worker: Thread | None = None
        self._pending_read = False
        self._next_read = 0.0

    async def _dispatch(self, job: str) -> MediaState:
        warning = ""
        if job != "read":
            try:
                ok, warning = await self.backend.command(job)
                if not ok and not warning:
                    warning = "操作未完成"
            except BackendUnavailable:
                # Fallback is safe only when no endpoint was resolved, never after a write.
                if job in FALLBACK_KEYS:
                    sent = self._fallback(FALLBACK_KEYS[job])
                    warning = "" if sent else "媒体键未送达"
                else:
                    warning = "不支持进度跳转"
                return MediaState(status="limited", notice=warning)
            except OSError:
                return replace(self.state, notice="播放器未响应")
        try:
            return replace(await self.backend.read(), notice=warning)
        except (BackendUnavailable, OSError):
            return MediaState(status="limited", notice=warning)

    def _loop(self) -> None:
        import os

        if os.name == "nt":
            from ctypes import windll

            windll.ole32.CoInitializeEx(None, 0)  # The dedicated worker lives for the process.
        with asyncio.Runner() as runner:
            while True:
                job = self._jobs.get()
                try:
                    self.state = runner.run(asyncio.wait_for(self._dispatch(job), timeout=1.5))
                except (Exception, asyncio.CancelledError):
                    self.state = MediaState(status="limited", notice="播放器响应慢" if job != "read" else "")
                finally:
                    if job == "read":
                        self._pending_read = False

    def _queue(self, command: str) -> bool:
        try:
            self._jobs.put_nowait(command)
        except Full:
            return False
        if self._worker is None:
            self._worker = Thread(target=self._loop, name="n4-media-panel", daemon=True)
            self._worker.start()
        return True

    def refresh(self, force: bool = False) -> None:
        now = monotonic()
        if self._pending_read or (not force and now < self._next_read):
            return
        self._pending_read = True
        if self._queue("read"):
            self._next_read = now + 1.5
        else:
            self._pending_read = False

    def send(self, command: str) -> bool:
        return command in {*FALLBACK_KEYS, "back", "forward", "start"} and self._queue(command)

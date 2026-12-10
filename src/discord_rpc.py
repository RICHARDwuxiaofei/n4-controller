"""Discord 本地 IPC RPC 客户端（纯标准库实现，不依赖第三方包）。

协议细节（已在本机实测并通过反编译原厂插件确认）：
- 传输层：Windows 命名管道 ``\\\\.\\pipe\\discord-ipc-{0..9}``
  直接用 ``open(path, "r+b", buffering=0)`` 读写；
- 帧格式：小端 ``uint32 op`` + ``uint32 len`` + UTF-8 JSON 负载；
  op 码：0=HANDSHAKE, 1=FRAME, 2=CLOSE, 3=PING, 4=PONG；
- 鉴权流程：
  1. 发送 HANDSHAKE: ``{"v": 1, "client_id": "<id>"}``
  2. 收到 DISPATCH / READY
  3. 若没有缓存 access_token（或已失效），通过 ``urllib.request`` 向
     ``https://discord.com/api/v10/oauth2/token`` 申请 ``client_credentials`` token
     （若失败且未配置 secret，则优雅报错，不阻塞主循环）
  4. 发送 ``AUTHENTICATE``
  5. 发送 ``GET_VOICE_SETTINGS`` 获取初始状态，并 ``SUBSCRIBE`` ``VOICE_SETTINGS_UPDATE``
- 状态权威来源：**全部来自 Discord 服务端的 GET_VOICE_SETTINGS / VOICE_SETTINGS_UPDATE 推送**，
  绝不在本地靠取反猜测。
- 凭据安全：仅从配置读取，不硬编码、不写进日志/错误消息明文、不入库。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import os
import queue
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, BinaryIO, Callable


OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
OP_PING = 3
OP_PONG = 4

DISCORD_API_ENDPOINT = "https://discord.com/api/v10"
DEFAULT_SCOPES = (
    "identify",
    "rpc",
    "rpc.voice.read",
    "rpc.notifications.read",
    "rpc.voice.write",
)


@dataclass(frozen=True)
class DiscordConfig:
    enabled: bool = True
    client_id: str = ""
    client_secret: str = ""
    access_token: str = ""
    hotkey_fallback: bool = True
    mute_hotkey: str = "ctrl+shift+m"
    deaf_hotkey: str = "ctrl+shift+d"

    @property
    def configured(self) -> bool:
        cid = self.client_id.strip()
        has_secret = bool(self.client_secret.strip())
        has_token = bool(self.access_token.strip())
        return self.enabled and bool(cid) and (has_secret or has_token)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "DiscordConfig":
        d = data or {}
        return cls(
            enabled=bool(d.get("enabled", True)),
            client_id=str(d.get("client_id", "") or "").strip(),
            client_secret=str(d.get("client_secret", "") or "").strip(),
            access_token=str(d.get("access_token", "") or "").strip(),
            hotkey_fallback=bool(d.get("hotkey_fallback", True)),
            mute_hotkey=str(d.get("mute_hotkey", "ctrl+shift+m") or "ctrl+shift+m").strip(),
            deaf_hotkey=str(d.get("deaf_hotkey", "ctrl+shift+d") or "ctrl+shift+d").strip(),
        )


@dataclass
class DiscordStatus:
    """Discord 状态快照。

    mode 取值：
    - ``"unconfigured"``：未填写 client_id / client_secret（仍可走热键兜底）
    - ``"disconnected"``：已配置但 Discord 未运行或连接中断
    - ``"connecting"``：正在握手/鉴权
    - ``"connected"``：RPC 鉴权并订阅 ``VOICE_SETTINGS_UPDATE`` 成功
    - ``"auth_error"``：凭据无效或权限被拒
    """

    configured: bool = False
    connected: bool = False
    mode: str = "unconfigured"
    mute: bool | None = None
    deaf: bool | None = None
    input_volume: float | None = None
    output_volume: float | None = None
    username: str = ""
    last_error: str = ""


# ---------------------------------------------------------------- IPC 组帧 / 解帧（纯函数，便于单测）


def encode_frame(op: int, payload: dict[str, Any]) -> bytes:
    """编码一条 Discord IPC 帧：``<II`` + UTF-8 JSON。"""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return struct.pack("<II", int(op), len(body)) + body


def _read_exact(stream: BinaryIO, n: int) -> bytes:
    """从字节流精确读满 n 字节；遇到 EOF 抛 EOFError。"""
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError("Discord IPC 管道已关闭")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_frame(stream: BinaryIO) -> tuple[int, dict[str, Any]]:
    """从字节流读取并解码一条 Discord IPC 帧。"""
    header = _read_exact(stream, 8)
    op, length = struct.unpack("<II", header)
    if length > 4 * 1024 * 1024:
        raise ValueError(f"Discord IPC 帧过大: {length}B")
    raw = _read_exact(stream, length)
    data = json.loads(raw.decode("utf-8")) if raw else {}
    return op, data


def fetch_oauth_token(
    client_id: str,
    client_secret: str,
    *,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
    timeout: float = 5.0,
    endpoint: str = DISCORD_API_ENDPOINT,
) -> str:
    """用标准库 urllib.request 换取 client_credentials access_token。

    注意：异常消息中不回显 client_secret / access_token 明文。
    """
    if not client_id or not client_secret:
        raise ValueError("缺少 client_id 或 client_secret")
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    form = urllib.parse.urlencode(
        {
            "grant_type": "client_credentials",
            "scope": " ".join(scopes),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{endpoint.rstrip('/')}/oauth2/token",
        data=form,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {basic}",
            "User-Agent": "n4-controller/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Discord OAuth2 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Discord OAuth2 网络错误: {exc.reason}") from exc

    token = str(body.get("access_token", "") or "")
    if not token:
        raise RuntimeError("Discord OAuth2 响应缺少 access_token")
    return token


def default_pipe_opener(pipe_path: str) -> BinaryIO:
    """打开 Windows 命名管道。

    在 Windows 上必须拆分成**两个**或单独非阻塞重叠句柄吗？实测同一 ``open(..., "r+b")`` 句柄
    在阻塞 ``ReadFile``（reader 线程）挂起期间，``WriteFile``（writer 线程）会被内核串行锁死。
    改用 ``CreateFileW`` + ``FILE_FLAG_OVERLAPPED`` 封装成标准同步流接口，即可在全双工命名管道上
    让读线程与写线程真正并发、互不阻塞，且 ``close()`` 能立即唤醒退出。
    """
    if os.name == "nt":
        return _OverlappedPipe(pipe_path)
    return open(pipe_path, "r+b", buffering=0)


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _OPEN_EXISTING = 3
    _FILE_FLAG_OVERLAPPED = 0x40000000
    _INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
    _ERROR_IO_PENDING = 997
    _ERROR_BROKEN_PIPE = 109
    _ERROR_OPERATION_ABORTED = 995
    _INFINITE = 0xFFFFFFFF

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.WriteFile.restype = wintypes.BOOL
    _kernel32.GetOverlappedResult.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED),
        ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
    ]
    _kernel32.GetOverlappedResult.restype = wintypes.BOOL
    _kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel32.CancelIoEx.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    class _OverlappedPipe:
        """Win32 OVERLAPPED 全双工命名管道包装，支持读写并发不互锁、close() 瞬时中断读阻塞。"""

        def __init__(self, path: str) -> None:
            handle = _kernel32.CreateFileW(
                path,
                _GENERIC_READ | _GENERIC_WRITE,
                0,
                None,
                _OPEN_EXISTING,
                _FILE_FLAG_OVERLAPPED,
                None,
            )
            if handle == _INVALID_HANDLE_VALUE or not handle:
                err = ctypes.get_last_error()
                raise OSError(err, f"打开管道失败: {path}")
            self._handle: int | None = handle
            self._r_lock = threading.Lock()
            self._w_lock = threading.Lock()
            self._closed = False

        def read(self, n: int) -> bytes:
            with self._r_lock:
                if self._closed or self._handle is None or n <= 0:
                    return b""
                evt = _kernel32.CreateEventW(None, True, False, None)
                if not evt:
                    raise OSError(ctypes.get_last_error(), "CreateEventW failed")
                try:
                    ov = _OVERLAPPED()
                    ov.hEvent = evt
                    buf = (ctypes.c_char * n)()
                    transferred = wintypes.DWORD(0)
                    ok = _kernel32.ReadFile(self._handle, buf, n, ctypes.byref(transferred), ctypes.byref(ov))
                    if not ok:
                        err = ctypes.get_last_error()
                        if err == _ERROR_IO_PENDING:
                            res = _kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(transferred), True)
                            if not res:
                                err2 = ctypes.get_last_error()
                                if err2 in (_ERROR_BROKEN_PIPE, _ERROR_OPERATION_ABORTED):
                                    return b""
                                raise OSError(err2, "ReadFile overlapped failed")
                        elif err in (_ERROR_BROKEN_PIPE, _ERROR_OPERATION_ABORTED):
                            return b""
                        else:
                            raise OSError(err, "ReadFile failed")
                    return bytes(buf[: transferred.value])
                finally:
                    _kernel32.CloseHandle(evt)

        def write(self, data: bytes) -> int:
            with self._w_lock:
                if self._closed or self._handle is None:
                    raise OSError("管道已关闭")
                if not data:
                    return 0
                evt = _kernel32.CreateEventW(None, True, False, None)
                if not evt:
                    raise OSError(ctypes.get_last_error(), "CreateEventW failed")
                try:
                    ov = _OVERLAPPED()
                    ov.hEvent = evt
                    buf = ctypes.create_string_buffer(data, len(data))
                    transferred = wintypes.DWORD(0)
                    ok = _kernel32.WriteFile(self._handle, buf, len(data), ctypes.byref(transferred), ctypes.byref(ov))
                    if not ok:
                        err = ctypes.get_last_error()
                        if err == _ERROR_IO_PENDING:
                            res = _kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(transferred), True)
                            if not res:
                                raise OSError(ctypes.get_last_error(), "WriteFile overlapped failed")
                        else:
                            raise OSError(err, "WriteFile failed")
                    return int(transferred.value)
                finally:
                    _kernel32.CloseHandle(evt)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            if self._closed:
                return
            self._closed = True
            h = self._handle
            self._handle = None
            if h is not None:
                _kernel32.CancelIoEx(h, None)
                _kernel32.CloseHandle(h)


class DiscordRPCClient:
    """Discord 本地 IPC RPC 客户端（带独立读写泵与自动重连，非阻塞主循环）。"""

    def __init__(
        self,
        config: DiscordConfig | dict[str, Any] | None = None,
        *,
        pipe_opener: Callable[[str], BinaryIO] = default_pipe_opener,
        token_fetcher: Callable[[str, str], str] = fetch_oauth_token,
        hotkey_sender: Callable[[str], bool] | None = None,
        reconnect_interval: float = 5.0,
        on_status_change: Callable[[DiscordStatus], None] | None = None,
    ) -> None:
        self.config = (
            config if isinstance(config, DiscordConfig) else DiscordConfig.from_dict(config)
        )
        self._pipe_opener = pipe_opener
        self._token_fetcher = token_fetcher
        self._hotkey_sender = hotkey_sender
        self._reconnect_interval = max(1.0, float(reconnect_interval))
        self._on_status_change = on_status_change

        self._lock = threading.RLock()
        self._status = DiscordStatus(
            configured=self.config.configured,
            connected=False,
            mode="unconfigured" if not self.config.configured else "disconnected",
            last_error="" if self.config.configured else "未配置 Discord 应用凭据",
        )
        self._cached_token: str = self.config.access_token

        self._pipe: BinaryIO | None = None
        self._send_q: queue.Queue[bytes | None] = queue.Queue()
        self._stop_evt = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._writer_thread: threading.Thread | None = None

        # 正在等待响应的 nonce -> Queue[dict]
        self._pending: dict[str, queue.Queue[dict[str, Any]]] = {}

    # ------------------------------------------------------------ 生命周期

    def update_config(self, config: DiscordConfig | dict[str, Any] | None) -> None:
        new_cfg = (
            config if isinstance(config, DiscordConfig) else DiscordConfig.from_dict(config)
        )
        with self._lock:
            self.config = new_cfg
            self._cached_token = new_cfg.access_token
            if not new_cfg.configured:
                self._set_status_locked(
                    configured=False,
                    connected=False,
                    mode="unconfigured",
                    mute=None,
                    deaf=None,
                    username="",
                    last_error="未配置 Discord 应用凭据",
                )
        self._close_pipe()

    def start(self) -> None:
        """启动后台连接/读取线程（即使未配置凭据或 Discord 没启动也立即返回不阻塞）。"""
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._stop_evt.clear()
        self._worker_thread = threading.Thread(
            target=self._run_loop, name="discord-rpc-worker", daemon=True
        )
        self._worker_thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        self._close_pipe()
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.5)
        self._worker_thread = None

    def get_status(self) -> DiscordStatus:
        with self._lock:
            return DiscordStatus(
                configured=self._status.configured,
                connected=self._status.connected,
                mode=self._status.mode,
                mute=self._status.mute,
                deaf=self._status.deaf,
                input_volume=self._status.input_volume,
                output_volume=self._status.output_volume,
                username=self._status.username,
                last_error=self._status.last_error,
            )

    def _set_status_locked(self, **updates: Any) -> None:
        changed = False
        for k, v in updates.items():
            if getattr(self._status, k) != v:
                setattr(self._status, k, v)
                changed = True
        if changed and self._on_status_change is not None:
            snap = self.get_status()
            try:
                self._on_status_change(snap)
            except Exception:
                pass

    # ------------------------------------------------------------ 管道打开与收发

    def _open_any_pipe(self) -> BinaryIO | None:
        for idx in range(10):
            path = rf"\\.\pipe\discord-ipc-{idx}"
            try:
                return self._pipe_opener(path)
            except OSError:
                continue
        return None

    def _close_pipe(self) -> None:
        with self._lock:
            pipe = self._pipe
            self._pipe = None
            # 唤醒并清空等待队列，防止调用方阻塞
            for q in self._pending.values():
                try:
                    q.put_nowait({"evt": "ERROR", "data": {"message": "连接已关闭"}})
                except Exception:
                    pass
            self._pending.clear()
        try:
            self._send_q.put_nowait(None)
        except Exception:
            pass
        if pipe is not None:
            try:
                pipe.close()
            except Exception:
                pass

    def _writer_loop(self, pipe: BinaryIO) -> None:
        while not self._stop_evt.is_set():
            try:
                frame = self._send_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if frame is None:
                break
            try:
                pipe.write(frame)
                pipe.flush()
            except Exception:
                break

    def _send_raw(self, op: int, payload: dict[str, Any]) -> bool:
        with self._lock:
            if self._pipe is None:
                return False
        try:
            self._send_q.put_nowait(encode_frame(op, payload))
            return True
        except Exception:
            return False

    def request(
        self,
        cmd: str,
        args: dict[str, Any] | None = None,
        *,
        evt: str | None = None,
        timeout: float = 3.0,
    ) -> dict[str, Any] | None:
        """发送 RPC 请求并等待匹配 nonce 的响应（仅在连接后由内部/工作线程使用）。"""
        nonce = uuid.uuid4().hex
        waiter: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._lock:
            if self._pipe is None:
                return None
            self._pending[nonce] = waiter

        msg: dict[str, Any] = {"cmd": cmd, "nonce": nonce}
        if args is not None:
            msg["args"] = args
        if evt is not None:
            msg["evt"] = evt

        if not self._send_raw(OP_FRAME, msg):
            with self._lock:
                self._pending.pop(nonce, None)
            return None

        try:
            return waiter.get(timeout=timeout)
        except queue.Empty:
            with self._lock:
                self._pending.pop(nonce, None)
            return None

    # ------------------------------------------------------------ 后台连接循环

    def _drain_send_queue(self) -> None:
        while True:
            try:
                self._send_q.get_nowait()
            except queue.Empty:
                break

    def _run_loop(self) -> None:
        while not self._stop_evt.is_set():
            with self._lock:
                cfg = self.config
            if not cfg.configured:
                with self._lock:
                    self._set_status_locked(
                        configured=False,
                        connected=False,
                        mode="unconfigured",
                        mute=None,
                        deaf=None,
                        last_error="未配置 Discord 应用凭据",
                    )
                self._stop_evt.wait(1.0)
                continue

            pipe = self._open_any_pipe()
            if pipe is None:
                with self._lock:
                    self._set_status_locked(
                        configured=True,
                        connected=False,
                        mode="disconnected",
                        mute=None,
                        deaf=None,
                        last_error="Discord 未运行",
                    )
                self._stop_evt.wait(self._reconnect_interval)
                continue

            self._drain_send_queue()
            with self._lock:
                self._pipe = pipe
                self._set_status_locked(
                    configured=True,
                    connected=False,
                    mode="connecting",
                    last_error="",
                )

            self._writer_thread = threading.Thread(
                target=self._writer_loop, args=(pipe,), name="discord-rpc-writer", daemon=True
            )
            self._writer_thread.start()

            try:
                self._session_run(pipe, cfg)
            except Exception as exc:
                with self._lock:
                    self._set_status_locked(
                        connected=False,
                        mode="disconnected" if self._status.mode != "auth_error" else "auth_error",
                        mute=None,
                        deaf=None,
                        last_error=str(exc),
                    )
            finally:
                self._close_pipe()
                if self._writer_thread is not None and self._writer_thread.is_alive():
                    self._writer_thread.join(timeout=1.0)
                self._writer_thread = None

            if not self._stop_evt.is_set():
                self._stop_evt.wait(self._reconnect_interval)

    def _session_run(self, pipe: BinaryIO, cfg: DiscordConfig) -> None:
        # 1. 发送 HANDSHAKE
        pipe.write(encode_frame(OP_HANDSHAKE, {"v": 1, "client_id": cfg.client_id}))
        pipe.flush()

        # 2. 等待 READY（最多先读几帧直到收到 READY 或 ERROR/CLOSE）
        op, msg = read_frame(pipe)
        if op == OP_CLOSE:
            err_msg = str((msg or {}).get("message") or "Discord 拒绝握手")
            with self._lock:
                self._set_status_locked(mode="auth_error", last_error=err_msg)
            return
        if op != OP_FRAME or msg.get("evt") != "READY":
            if msg.get("evt") == "ERROR":
                err_msg = str(msg.get("data", {}).get("message") or "握手失败")
                with self._lock:
                    self._set_status_locked(mode="auth_error", last_error=err_msg)
                return

        ready_user = (msg.get("data") or {}).get("user") or {}
        username = str(ready_user.get("username") or "")

        # 3. 开一个临时读泵线程，以便后续 request() 能正常收包
        reader_err: list[Exception] = []
        reader = threading.Thread(
            target=self._reader_pump,
            args=(pipe, reader_err),
            name="discord-rpc-reader",
            daemon=True,
        )
        reader.start()

        try:
            # 4. 获取或复用 access_token 并 AUTHENTICATE
            token = self._cached_token
            if not token:
                token = self._token_fetcher(cfg.client_id, cfg.client_secret)
                self._cached_token = token

            auth_resp = self.request("AUTHENTICATE", {"access_token": token}, timeout=5.0)
            if auth_resp is None or auth_resp.get("evt") == "ERROR":
                code = (auth_resp or {}).get("data", {}).get("code")
                # 4009 = token 过期或与当前账号不匹配，若有 secret 则自动刷新一次
                if code == 4009 and cfg.client_secret:
                    self._cached_token = self._token_fetcher(cfg.client_id, cfg.client_secret)
                    auth_resp = self.request(
                        "AUTHENTICATE", {"access_token": self._cached_token}, timeout=5.0
                    )

            if auth_resp is None or auth_resp.get("evt") == "ERROR":
                err_txt = str(
                    (auth_resp or {}).get("data", {}).get("message") or "Discord RPC 鉴权失败"
                )
                with self._lock:
                    self._set_status_locked(
                        connected=False,
                        mode="auth_error",
                        username=username,
                        last_error=err_txt,
                    )
                return

            # 5. 查询初始语音设置 + 订阅 VOICE_SETTINGS_UPDATE
            vs_resp = self.request("GET_VOICE_SETTINGS", {}, timeout=3.0)
            if vs_resp and vs_resp.get("evt") != "ERROR":
                self._apply_voice_settings(vs_resp.get("data") or {})

            sub_resp = self.request("SUBSCRIBE", {}, evt="VOICE_SETTINGS_UPDATE", timeout=3.0)
            if sub_resp is None or sub_resp.get("evt") == "ERROR":
                with self._lock:
                    self._set_status_locked(
                        connected=False,
                        mode="auth_error",
                        last_error="订阅 VOICE_SETTINGS_UPDATE 失败",
                    )
                return

            with self._lock:
                self._set_status_locked(
                    configured=True,
                    connected=True,
                    mode="connected",
                    username=username,
                    last_error="",
                )

            # 等待读泵结束（管道断开或 stop）
            while reader.is_alive() and not self._stop_evt.is_set():
                reader.join(timeout=0.3)
        finally:
            self._close_pipe()
            reader.join(timeout=1.0)

        if reader_err:
            raise reader_err[0]

    def _reader_pump(self, pipe: BinaryIO, err_out: list[Exception]) -> None:
        try:
            while not self._stop_evt.is_set():
                op, msg = read_frame(pipe)
                if op == OP_PING:
                    self._send_raw(OP_PONG, msg)
                    continue
                if op == OP_CLOSE:
                    break
                if op != OP_FRAME:
                    continue
                self.handle_incoming_message(msg)
        except EOFError:
            pass
        except Exception as exc:
            err_out.append(exc)

    def handle_incoming_message(self, msg: dict[str, Any]) -> None:
        """处理来自 Discord IPC 的一帧 JSON 消息（提取此方法以便单测直接覆盖）。"""
        nonce = msg.get("nonce")
        if nonce:
            with self._lock:
                waiter = self._pending.pop(str(nonce), None)
            if waiter is not None:
                try:
                    waiter.put_nowait(msg)
                except Exception:
                    pass
                return

        if msg.get("cmd") == "DISPATCH" and msg.get("evt") == "VOICE_SETTINGS_UPDATE":
            data = msg.get("data") or {}
            self._apply_voice_settings(data)

    def _apply_voice_settings(self, data: dict[str, Any]) -> None:
        updates: dict[str, Any] = {}
        if "mute" in data:
            updates["mute"] = bool(data["mute"])
        if "deaf" in data:
            updates["deaf"] = bool(data["deaf"])
        inp = data.get("input")
        if isinstance(inp, dict) and "volume" in inp:
            updates["input_volume"] = float(inp["volume"])
        outp = data.get("output")
        if isinstance(outp, dict) and "volume" in outp:
            updates["output_volume"] = float(outp["volume"])
        if updates:
            with self._lock:
                self._set_status_locked(**updates)

    # ------------------------------------------------------------ 动作调用（含热键降级）

    def toggle_mute(self) -> tuple[bool, str]:
        """切换 Discord 麦克风静音。

        返回 ``(是否发出操作, 渠道说明)``：
        - RPC 已连接：发送 ``SET_VOICE_SETTINGS({"mute": not current})``，
          **注意这里不提前改本地 ``status.mute``**，回显完全交由 ``VOICE_SETTINGS_UPDATE`` 推送更新；
        - 未连接且允许兜底：通过 ``hotkey_sender`` 触发全局热键；
        - 否则：返回 ``(False, 原因)``，不崩不卡。
        """
        st = self.get_status()
        if st.connected:
            # 若已有服务端真实状态，对其取反请求；实际显示状态等 VOICE_SETTINGS_UPDATE 回推
            target_mute = not bool(st.mute)
            resp = self.request("SET_VOICE_SETTINGS", {"mute": target_mute}, timeout=2.0)
            if resp is not None and resp.get("evt") != "ERROR":
                # 部分版本 SET_VOICE_SETTINGS 的响应体自身也带最新权威 voice_settings
                data = resp.get("data")
                if isinstance(data, dict) and ("mute" in data or "deaf" in data):
                    self._apply_voice_settings(data)
                return True, "rpc"
            return False, "RPC 调用失败"

        if self.config.hotkey_fallback and self._hotkey_sender is not None:
            ok = self._hotkey_sender(self.config.mute_hotkey)
            return ok, ("hotkey" if ok else "热键发送失败")

        return False, st.last_error or ("未配置凭据" if not st.configured else "Discord 未运行")

    def toggle_deaf(self) -> tuple[bool, str]:
        """切换 Discord 耳机静音（规则同 ``toggle_mute``，状态完全由服务端推送决定）。"""
        st = self.get_status()
        if st.connected:
            target_deaf = not bool(st.deaf)
            resp = self.request("SET_VOICE_SETTINGS", {"deaf": target_deaf}, timeout=2.0)
            if resp is not None and resp.get("evt") != "ERROR":
                data = resp.get("data")
                if isinstance(data, dict) and ("mute" in data or "deaf" in data):
                    self._apply_voice_settings(data)
                return True, "rpc"
            return False, "RPC 调用失败"

        if self.config.hotkey_fallback and self._hotkey_sender is not None:
            ok = self._hotkey_sender(self.config.deaf_hotkey)
            return ok, ("hotkey" if ok else "热键发送失败")

        return False, st.last_error or ("未配置凭据" if not st.configured else "Discord 未运行")

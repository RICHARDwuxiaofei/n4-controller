"""Windows 系统托盘图标与单实例唤醒（纯标准库 ctypes + shell32/user32）。

不依赖 pystray / PySide6，零额外第三方包：
- ``SingleInstanceLock``：基于 Win32 ``CreateMutexW`` + 命名窗口类/消息唤醒已有窗口；
- ``Win32TrayIcon``：基于 ``Shell_NotifyIconW`` 在任务栏右下角创建真实托盘图标，
  支持左键单击/双击打开主窗口、右键弹出菜单（打开主窗口 / 暂停或恢复接管 / 重新连接设备 / 退出）、
  以及生成干净的 ICO 图标缓存到 ``%LOCALAPPDATA%`` 或系统临时目录。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import tempfile
import threading
from typing import Callable

from .glyphs import brand_icon


if os.name == "nt":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    WM_USER = 0x0400
    WM_TRAYICON = WM_USER + 20
    WM_COMMAND = 0x0111
    WM_DESTROY = 0x0002
    WM_CLOSE = 0x0010
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    WM_CONTEXTMENU = 0x007B

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004

    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    LR_DEFAULTSIZE = 0x0040

    MF_STRING = 0x00000000
    MF_SEPARATOR = 0x00000800
    MF_CHECKED = 0x00000008
    TPM_RIGHTBUTTON = 0x0002
    TPM_BOTTOMALIGN = 0x0020
    TPM_RETURNCMD = 0x0100

    ERROR_ALREADY_EXISTS = 183
    SW_RESTORE = 9
    SW_SHOW = 5

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.SendMessageW.restype = LRESULT


def build_app_icon(path: Path | None = None) -> Path:
    """用 Pillow 生成一个 N4 控制面板专属托盘/窗口 .ico 图标文件。"""
    target = path or (Path(tempfile.gettempdir()) / "n4_controller_material.ico")
    if target.exists():
        return target

    brand_icon(64).save(target, format="ICO", sizes=[(64, 64), (32, 32), (16, 16)])
    return target


class SingleInstanceLock:
    """Windows 单实例互斥锁；若已有实例存在，可主动唤醒已有主窗口。"""

    def __init__(self, mutex_name: str = "Global\\MBoxN4ControllerSingleInstance", window_title: str = "MBox-N4 控制面板") -> None:
        self.mutex_name = mutex_name
        self.window_title = window_title
        self._handle: int | None = None

    def acquire(self) -> bool:
        if os.name != "nt":
            return True
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        h = kernel32.CreateMutexW(None, False, self.mutex_name)
        err = ctypes.get_last_error()
        if not h:
            return True
        self._handle = h
        if err == ERROR_ALREADY_EXISTS:
            return False
        return True

    def activate_existing(self) -> bool:
        if os.name != "nt":
            return False
        hwnd = user32.FindWindowW(None, self.window_title)
        if hwnd:
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.SetForegroundWindow(hwnd)
            return True
        return False

    def release(self) -> None:
        if os.name == "nt" and self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None


class Win32TrayIcon:
    """独立消息线程中的 Windows 原生系统托盘图标。"""

    CMD_SHOW = 1001
    CMD_TOGGLE_PAUSE = 1002
    CMD_RECONNECT = 1003
    CMD_QUIT = 1004

    def __init__(
        self,
        *,
        tooltip: str = "MBox-N4 控制面板",
        on_show: Callable[[], None],
        on_toggle_pause: Callable[[], None],
        on_reconnect: Callable[[], None],
        on_quit: Callable[[], None],
        is_paused: Callable[[], bool] | None = None,
    ) -> None:
        self.tooltip = tooltip
        self._on_show = on_show
        self._on_toggle_pause = on_toggle_pause
        self._on_reconnect = on_reconnect
        self._on_quit = on_quit
        self._is_paused = is_paused or (lambda: False)

        self._hwnd: int | None = None
        self._hicon: int | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._wndproc_ref = None

    def start(self) -> None:
        if os.name != "nt":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="n4-win32-tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        if os.name != "nt":
            return
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def set_tooltip(self, text: str) -> None:
        self.tooltip = text[:120]
        if os.name != "nt" or not self._hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_TIP
        nid.szTip = self.tooltip
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        class_name = f"MBoxN4TrayClass_{os.getpid()}"

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._on_show()
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_popup_menu(hwnd)
                return 0
            if msg == WM_CLOSE:
                self._remove_nid(hwnd)
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wnd_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0, class_name, "MBoxN4TrayHidden", 0,
            0, 0, 0, 0, None, None, hinst, None,
        )
        self._hwnd = hwnd

        icon_path = build_app_icon()
        hicon = user32.LoadImageW(
            None, str(icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE
        )
        self._hicon = hicon

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self.tooltip[:120]
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self._hicon:
            user32.DestroyIcon(self._hicon)
            self._hicon = None
        user32.UnregisterClassW(class_name, hinst)
        self._hwnd = None

    def _remove_nid(self, hwnd: int) -> None:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _show_popup_menu(self, hwnd: int) -> None:
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            paused = self._is_paused()
            pause_text = "恢复接管设备" if paused else "暂停接管设备"
            user32.AppendMenuW(hmenu, MF_STRING, self.CMD_SHOW, "打开主窗口")
            user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if paused else 0), self.CMD_TOGGLE_PAUSE, pause_text)
            user32.AppendMenuW(hmenu, MF_STRING, self.CMD_RECONNECT, "重新连接设备")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, self.CMD_QUIT, "退出")

            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu,
                TPM_RIGHTBUTTON | TPM_BOTTOMALIGN | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            user32.PostMessageW(hwnd, 0, 0, 0)
            if cmd == self.CMD_SHOW:
                self._on_show()
            elif cmd == self.CMD_TOGGLE_PAUSE:
                self._on_toggle_pause()
            elif cmd == self.CMD_RECONNECT:
                self._on_reconnect()
            elif cmd == self.CMD_QUIT:
                self._on_quit()
        finally:
            user32.DestroyMenu(hmenu)

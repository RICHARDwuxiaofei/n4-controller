"""读取 HID 接口的报告能力（用 ctypes 直接调 hid.dll）。

作用：拿到每个接口真实的 Input/Output/Feature 报文长度。
这是排查「写成功但读不到」的关键——hidapi 在 Windows 上按固定长度读，
长度不匹配会静默拿不到数据。

用法：python tools/hidcaps.py
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import device as dev_mod  # noqa: E402


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", ctypes.c_ushort),
        ("UsagePage", ctypes.c_ushort),
        ("InputReportByteLength", ctypes.c_ushort),
        ("OutputReportByteLength", ctypes.c_ushort),
        ("FeatureReportByteLength", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort * 17),
        ("NumberLinkCollectionNodes", ctypes.c_ushort),
        ("NumberInputButtonCaps", ctypes.c_ushort),
        ("NumberInputValueCaps", ctypes.c_ushort),
        ("NumberInputDataIndices", ctypes.c_ushort),
        ("NumberOutputButtonCaps", ctypes.c_ushort),
        ("NumberOutputValueCaps", ctypes.c_ushort),
        ("NumberOutputDataIndices", ctypes.c_ushort),
        ("NumberFeatureButtonCaps", ctypes.c_ushort),
        ("NumberFeatureValueCaps", ctypes.c_ushort),
        ("NumberFeatureDataIndices", ctypes.c_ushort),
    ]


hid_dll = ctypes.WinDLL("hid.dll")
kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)

hid_dll.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
hid_dll.HidD_GetPreparsedData.restype = wintypes.BOOL
hid_dll.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid_dll.HidD_FreePreparsedData.restype = wintypes.BOOL
hid_dll.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
hid_dll.HidP_GetCaps.restype = ctypes.c_long

kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_RW = 0x00000003
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value


HIDP_STATUS_SUCCESS = 0x00110000  # 注意：这不是 0


def caps_of(path: str) -> str:
    h = kernel32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_RW, None,
                             OPEN_EXISTING, 0, None)
    if h == INVALID_HANDLE:
        # 键盘类接口不允许写权限打开，退回只读
        h = kernel32.CreateFileW(path, GENERIC_READ, FILE_SHARE_RW, None,
                                 OPEN_EXISTING, 0, None)
    if h == INVALID_HANDLE:
        return f"打开失败 err={ctypes.get_last_error()}"
    try:
        pp = ctypes.c_void_p()
        if not hid_dll.HidD_GetPreparsedData(h, ctypes.byref(pp)):
            return "HidD_GetPreparsedData 失败"
        try:
            caps = HIDP_CAPS()
            rc = hid_dll.HidP_GetCaps(pp, ctypes.byref(caps))
            if rc != HIDP_STATUS_SUCCESS:
                return f"HidP_GetCaps 失败 rc=0x{rc & 0xFFFFFFFF:X}"
            return (
                f"usage_page=0x{caps.UsagePage:04X} usage=0x{caps.Usage:04X}  "
                f"IN={caps.InputReportByteLength}B  OUT={caps.OutputReportByteLength}B  "
                f"FEATURE={caps.FeatureReportByteLength}B  "
                f"({caps.NumberInputValueCaps}in/{caps.NumberOutputValueCaps}out caps)"
            )
        finally:
            hid_dll.HidD_FreePreparsedData(pp)
    finally:
        kernel32.CloseHandle(h)


def main() -> int:
    devices = dev_mod.enumerate_devices()
    if not devices:
        print("没枚举到设备")
        return 1
    for d in devices:
        path = d["path"]
        if isinstance(path, bytes):
            path = path.decode()
        tag = f"interface={d.get('interface_number')} usage_page=0x{d.get('usage_page', 0):04X}"
        print(f"[{tag}]")
        print(f"   {caps_of(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

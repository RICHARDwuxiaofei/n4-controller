"""MBox-N4 硬件探测脚本。

作用：用最小代价验证「这台设备能不能被我们控制」，并顺手采集推映射表所需的原始数据。

用法：
    python tools/probe.py                # 全部四步（默认）
    python tools/probe.py --listen 60    # 只监听按键 60 秒
    python tools/probe.py --no-write     # 只读不写（不改亮度）

前提：必须完全退出 StreamDock，否则设备被独占。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

# 允许直接以脚本方式运行（把项目根加入 sys.path）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import device as dev_mod  # noqa: E402
from src import protocol  # noqa: E402

BAR = "=" * 66


def banner(title: str) -> None:
    print(f"\n{BAR}\n{title}\n{BAR}")


def check_streamdeck_running() -> bool:
    """检查厂商软件是否在跑（Windows）。"""
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq StreamDock.exe", "/NH"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        return "StreamDock.exe" in out
    except Exception:  # noqa: BLE001
        return False


def step_enumerate() -> list[dict]:
    banner("步骤 1 / 4 · 枚举 HID 接口")
    devices = dev_mod.enumerate_devices()
    print(f"VID=0x{dev_mod.DEFAULT_VID:04X} PID=0x{dev_mod.DEFAULT_PID:04X} 共 {len(devices)} 个接口")
    print(dev_mod.describe_devices(devices))
    if not devices:
        print("\n[!] 没找到设备。请检查：设备是否插好、是否被独占。")
    return devices


def step_firmware(sd: dev_mod.StreamDock) -> None:
    banner("步骤 2 / 4 · 读取固件版本")
    print("尝试 get_feature_report(0x00, 512) ...")
    version = sd.firmware_version()
    print(f"返回：{version!r}")
    if version.startswith("<"):
        print(
            "\n[!] 读不到并不代表协议不对。该字段原始实现使用 control transfer "
            "0xA1/0x01/0x0100/0/512，hidapi 不一定能复现。\n"
            "    如需要，改用 pyusb 发原始 control transfer 再试。"
        )


def step_brightness(sd: dev_mod.StreamDock, value: int) -> None:
    banner("步骤 3 / 4 · 亮度写通路验证")
    print(f"把亮度设为 {value}，观察设备屏幕是否有可见变化……")
    written = sd.set_brightness(value)
    print(f"写入结果：{written}")
    if written and written > 0:
        print("[✓] 写入成功。若屏幕亮度确实变了，说明命令格式与 report 处理都正确。")
        time.sleep(1.2)
        print("恢复为 60……")
        sd.set_brightness(60)
    else:
        print("[!] 写入失败。可能原因：")
        print("    - 报文需要前置 report ID（试 sd.write(payload, prepend_report_id=True)）")
        print("    - 设备需要先 wake()")
        print("    - 该接口不是控制通道（换个 interface 试）")


def step_listen(sd: dev_mod.StreamDock, seconds: float) -> None:
    banner(f"步骤 4 / 4 · 监听输入报文（{seconds:.0f} 秒）")
    print("现在请依次操作：")
    print("  a) 按 10 个键：左上→右上→左下→右下（按列推进，便于推映射表）")
    print("  b) 拧 4 个旋钮：顺时针一下、逆时针一下")
    print("  c) 点一下 / 左右滑一下触摸条")
    print("\n开始监听……\n")

    count = 0
    seen: dict[int, int] = {}
    for ts, data in sd.listen(seconds=seconds):
        count += 1
        elapsed = ts - (ts - 0)  # 占位，保持结构清晰
        event = protocol.parse_input(data)
        head = f"[{count:03d}] len={len(data):3d} | {protocol.to_hex(data, 24)}"
        if event is None:
            print(f"{head}  (非按键报文)")
            continue
        seen[event.raw_index] = seen.get(event.raw_index, 0) + 1
        print(f"{head}\n       {event}")
        _ = elapsed

    print(f"\n监听结束，共收到 {count} 条报文。")
    if seen:
        print("出现过的原始索引（key: 次数）：")
        for k in sorted(seen):
            print(f"  0x{k:02X} ({k:3d}) : {seen[k]}")
        print("\n请把这些索引与物理位置对照，填进 src/protocol.py 的 N4 映射表。")
    else:
        print(
            "[!] 没收到任何报文。可能原因：\n"
            "    - 设备在息屏状态，先 wake()\n"
            "    - 读的是错误接口（应打开厂商自定义那个）\n"
            "    - 该通道只下发、不上报，事件走另一条 HID 接口"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="MBox-N4 协议探测")
    parser.add_argument("--listen", type=float, default=15.0, help="监听秒数，默认 15")
    parser.add_argument("--brightness", type=int, default=80, help="测试亮度值，默认 80")
    parser.add_argument("--no-write", action="store_true", help="只读不写，不碰亮度")
    parser.add_argument("--listen-only", action="store_true", help="跳过前 3 步，直接监听")
    args = parser.parse_args()

    print("MBox-N4 协议探测")
    print(f"Python {sys.version.split()[0]}")

    if check_streamdeck_running():
        print("\n" + "!" * 66)
        print("检测到 StreamDock.exe 正在运行，它会独占设备。")
        print("请先完全退出 StreamDock（右键托盘图标 → 退出），再重新运行本脚本。")
        print("!" * 66)
        return 2

    devices = [] if args.listen_only else step_enumerate()
    if not devices and not args.listen_only:
        return 1

    try:
        with dev_mod.StreamDock(verbose=True) as sd:
            if not args.listen_only:
                step_firmware(sd)
                if args.no_write:
                    print("\n[--no-write] 跳过亮度测试")
                else:
                    step_brightness(sd, args.brightness)
            step_listen(sd, args.listen)
    except dev_mod.DeviceNotFoundError as exc:
        print(f"\n[×] {exc}")
        return 1
    except dev_mod.DeviceBusyError as exc:
        print(f"\n[×] {exc}")
        return 2
    except ImportError as exc:
        print(f"\n[×] {exc}")
        return 3

    print("\n完成。下一步：把采集到的索引填进映射表，见 docs/05-open-questions.md。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""交互式输入诊断：唤醒设备 + 持续打印所有输入报文。

用于解决「能打开设备但收不到按键报文」的问题。

用法：
    python tools/keytest.py                    # 唤醒 + 听 interface 0（60 秒）
    python tools/keytest.py --listen 90
    python tools/keytest.py --iface 1          # 改听键盘接口（标准 HID）
    python tools/keytest.py --no-wake          # 不发送唤醒/亮度

输出约定：
    .  每 5 秒一个心跳点，证明读取循环还活着（没数据）
    [!] 读取异常会直接打印，不再静默
    [HIT] 收到的每一条报文，含长度与十六进制
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import device as dev_mod  # noqa: E402
from src import protocol  # noqa: E402

BAR = "-" * 60


def main() -> int:
    ap = argparse.ArgumentParser(description="MBox-N4 输入诊断")
    ap.add_argument("--listen", type=float, default=60.0, help="监听秒数")
    ap.add_argument("--iface", type=int, default=0, help="interface number，默认 0")
    ap.add_argument("--wake", dest="wake", action="store_true", default=True)
    ap.add_argument("--no-wake", dest="wake", action="store_false")
    ap.add_argument("--brightness", type=int, default=90)
    args = ap.parse_args()

    hid = dev_mod._hid()
    devices = hid.enumerate(dev_mod.DEFAULT_VID, dev_mod.DEFAULT_PID)
    if not devices:
        print("[x] 没枚举到设备")
        return 1

    target = next((d for d in devices if d.get("interface_number") == args.iface), None)
    if target is None:
        print(f"[x] 没有 interface {args.iface}，可用：{[d.get('interface_number') for d in devices]}")
        return 1

    dev = hid.device()
    try:
        dev.open_path(target["path"])
    except Exception as exc:  # noqa: BLE001
        print(f"[x] 打开失败：{exc}")
        return 2

    print(BAR)
    print(f"打开 interface={args.iface} usage_page=0x{target.get('usage_page', 0):04X}")
    print(BAR)

    if args.wake:
        # 唤醒 + 设亮度：这一步同时验证「写通路」是否有效
        for cmd, label in ((protocol.wake(), "wake"), (protocol.brightness(args.brightness), f"brightness={args.brightness}")):
            try:
                n = dev.write(list(cmd))
                print(f"  write {label:<16} {len(cmd)}B -> {n}")
            except Exception as exc:  # noqa: BLE001
                print(f"  write {label:<16} 异常: {exc}")
        try:
            n = dev.write(list(protocol.brightness(args.brightness)))
            print(f"  write brightness(again) -> {n}")
        except Exception as exc:  # noqa: BLE001
            print(f"  write again 异常: {exc}")

    print(f"\n开始监听 {args.listen:.0f} 秒（interface {args.iface}）……")
    print("每隔 5 秒会打一个点，表示循环活着、只是没数据。\n")

    end = time.monotonic() + args.listen
    last_tick = time.monotonic()
    hits = 0
    errors = 0

    while time.monotonic() < end:
        try:
            data = dev.read(dev_mod.INPUT_REPORT_SIZE, 250)
        except Exception as exc:  # noqa: BLE001
            errors += 1
            print(f"\n[!] read 异常 #{errors}: {exc}")
            time.sleep(0.3)
            continue

        if data:
            hits += 1
            raw = bytes(data)
            print(f"\n[HIT {hits:03d}] len={len(raw)}")
            print(f"   hex : {protocol.to_hex(raw, 64)}")
            ev = protocol.parse_input(raw)
            print(f"   parse: {ev if ev else '（未识别为按键报文）'}")
            last_tick = time.monotonic()
        else:
            now = time.monotonic()
            if now - last_tick >= 5:
                print(".", end="", flush=True)
                last_tick = now

    print(f"\n\n{BAR}")
    print(f"结束：收到 {hits} 条报文，{errors} 次读取异常")
    if hits == 0:
        print("仍然没有数据。下一步排查方向：")
        print("  a) 是否该换 interface 1 监听（加 --iface 1）")
        print("  b) 设备是否需要固件级的初始化握手（抓 StreamDock 的启动流量）")
        print("  c) 该端点是否只写不读，事件走中断 IN 端点的另一个 report id")
    print(BAR)

    dev.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""接管设备：HAN 握手 → 初始化 → 监听输入。

用法：
    python tools/takeover.py                 # 握手 + 初始化 + 监听 120 秒
    python tools/takeover.py --listen 0      # 只握手初始化，不监听
    python tools/takeover.py --listen 300

观察点：
    1. 握手/初始化后，屏幕应该亮起来（不再是品牌图/黑屏）
    2. 监听阶段按键会打出报文；若仍为 0 条，说明设备还在品牌图模式或事件通道另有其处
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import device as dev_mod  # noqa: E402
from src import protocol  # noqa: E402

BAR = "-" * 64


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", type=float, default=120.0, help="监听秒数，0 表示不监听")
    ap.add_argument("--brightness", type=int, default=70)
    ap.add_argument("--no-handshake", action="store_true")
    args = ap.parse_args()

    with dev_mod.StreamDock(verbose=False) as sd:
        print(BAR)
        print("1) HAN 握手（解除品牌图模式）")
        n = sd.handshake()
        print(f"   写入 {n} 字节")

        if not args.no_handshake:
            time.sleep(0.2)

        print("2) 初始化：wake → brightness → clear → refresh")
        for name, cmd in (
            ("wake", protocol.wake()),
            ("brightness", protocol.brightness(args.brightness)),
            ("clear", protocol.clear()),
            ("refresh", protocol.refresh()),
        ):
            w = sd.write(cmd)
            print(f"   {name:<11} {len(cmd) + 1}B -> {w}")
            time.sleep(0.05)
        print("   >>> 现在看设备屏幕：应该亮起来了")

        if args.listen <= 0:
            return 0

        print(BAR)
        print(f"3) 监听输入 {args.listen:.0f} 秒")
        hits = 0
        started = time.monotonic()
        last_tick = started
        while time.monotonic() - started < args.listen:
            try:
                data = sd.read(dev_mod.INPUT_REPORT_SIZE, 250)
            except Exception as exc:  # noqa: BLE001
                print(f"[!] read 异常: {exc}")
                continue
            if data:
                hits += 1
                raw = bytes(data)
                print(f"\n[HIT {hits:03d}] len={len(raw)}")
                print(f"  {protocol.to_hex(raw, 48)}")
                print(f"  前16字节索引: 0..15")
                print(f"  byte[9]=0x{raw[9]:02X} byte[10]=0x{raw[10]:02X}" if len(raw) > 10 else "")
            else:
                now = time.monotonic()
                if now - last_tick >= 5:
                    print(".", end="", flush=True)
                    last_tick = now
        print(f"\n\n收到 {hits} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

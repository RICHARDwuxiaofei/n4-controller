"""常驻输入记录器：不断把设备上报的原始报文追加到日志文件。

不设时间窗口，随时按、随时记，按完看日志即可。

用法：
    python tools/listenlog.py                    # 默认 interface 0，无限时长
    python tools/listenlog.py --minutes 5
    python tools/listenlog.py --iface 1          # 改听键盘接口
    python tools/listenlog.py --no-wake          # 不发唤醒/亮度

日志：logs/input-YYYYmmdd-HHMMSS.log
     每行一条报文，格式  <时间>  len=<n>  <hex>
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import device as dev_mod  # noqa: E402
from src import protocol  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    ap = argparse.ArgumentParser(description="MBox-N4 常驻输入记录器")
    ap.add_argument("--minutes", type=float, default=0, help="时长（分钟），0 = 无限")
    ap.add_argument("--iface", type=int, default=0)
    ap.add_argument("--wake", dest="wake", action="store_true", default=True)
    ap.add_argument("--no-wake", dest="wake", action="store_false")
    ap.add_argument("--brightness", type=int, default=90)
    args = ap.parse_args()

    hid = dev_mod._hid()
    devices = hid.enumerate(dev_mod.DEFAULT_VID, dev_mod.DEFAULT_PID)
    target = next((d for d in devices if d.get("interface_number") == args.iface), None)
    if target is None:
        print(f"[x] 没有 interface {args.iface}")
        return 1

    dev = hid.device()
    try:
        dev.open_path(target["path"])
    except Exception as exc:  # noqa: BLE001
        print(f"[x] 打开失败：{exc}")
        return 2

    if args.wake:
        for cmd, label in ((protocol.wake(), "wake"), (protocol.brightness(args.brightness), f"brightness={args.brightness}")):
            try:
                print(f"  write {label} -> {dev.write(list(cmd))}")
            except Exception as exc:  # noqa: BLE001
                print(f"  write {label} 异常: {exc}")

    logdir = os.path.join(ROOT, "logs")
    os.makedirs(logdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    logpath = os.path.join(logdir, f"input-{stamp}.log")
    fh = open(logpath, "w", encoding="utf-8")
    fh.write(f"# iface={args.iface} start={stamp} input_report_size={dev_mod.INPUT_REPORT_SIZE}\n")
    fh.flush()

    print(f"\n记录中 -> {logpath}")
    print("随时按键/拧旋钮/滑触摸条，报文会实时写盘。Ctrl+C 结束。\n")

    end = time.monotonic() + args.minutes * 60 if args.minutes > 0 else float("inf")
    n = 0
    last_tick = time.monotonic()
    try:
        while time.monotonic() < end:
            try:
                data = dev.read(dev_mod.INPUT_REPORT_SIZE, 250)
            except Exception as exc:  # noqa: BLE001
                print(f"[!] read 异常: {exc}")
                time.sleep(0.3)
                continue
            if data:
                n += 1
                raw = bytes(data)
                ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                line = f"{ts}  len={len(raw):3d}  {protocol.to_hex(raw, 512)}"
                fh.write(line + "\n")
                fh.flush()
                ev = protocol.parse_input(raw)
                print(f"[{n:03d}] {ts} len={len(raw)} {protocol.to_hex(raw, 32)}")
                if ev:
                    print(f"      {ev}")
            else:
                now = time.monotonic()
                if now - last_tick >= 10:
                    print(f"  ... 仍在监听，累计 {n} 条", flush=True)
                    last_tick = now
    except KeyboardInterrupt:
        pass

    fh.write(f"# end total={n}\n")
    fh.close()
    dev.close()
    print(f"\n结束，共 {n} 条，日志：{logpath}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

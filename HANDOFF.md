# 交接文档 · MBox-N4 自研控制程序

> 更新于 2026-12-09 21:45。**输入侧与输出侧（10 个 LCD 按键 + 底部 4 分区条屏）均已在本机 MBox-N4 (`6602:1001`) 上 100% 实测打通！**
>
> 之前的阻塞点（图像全落到底部条屏、按键全黑）已经定位并彻底修复，不需要再抓 USBPcap。

---

## 0. 30 秒版

| 问题 | 答案 |
|---|---|
| 这项目要干什么 | 给 MiraBox Stream Dock N4 写个轻量控制程序，替掉厂商那个 21 秒启动、1.5GB 内存的 StreamDock.exe |
| 现在到哪一步了 | **输入侧 + 输出侧全部打通**：10 键 + 4 旋钮 + 滑动 + 点按（输入），10 键 112×112 图 + 底部条屏 4 分区 176×112 图（输出），全部真机实测通过 |
| 之前为什么失败 | **三个叠加误判**：① 硬件图像槽位不是 `1..10`，而是 `1..4`=条屏、`6..10`=下排、`11..15`=上排（`5` 未使用）；② N4 用 **JPEG**（N4 Pro 才支持 PNG）；③ 图像分包必须是 **1024B**（用 512B 会在每帧后半段填 0） |
| 最大的坑是什么 | 接管前必须先发裸 `HAN` 握手，否则设备在「品牌图模式」下会**静默吞掉所有命令**（write 返回成功但屏幕不动） |
| 下一步该做什么 | 进入业务层开发：配置驱动（YAML/JSON）+ 按键/旋钮动作执行 + 多页管理 + 轻量常驻后台 |
| 代码能不能直接用 | **可以直接用**：`src/protocol.py`、`src/device.py`、`tools/demo.py` 均已更新并通过测试 |

---

## 1. 目标与边界

**做**：一个常驻程序，按键按下 → 执行动作（跑脚本/发 HTTP/调 API/切场景）；旋钮 → 连续参数；条屏 → 任意自定义内容。

**不做**：不兼容 Elgato `.sdPlugin` 插件生态。兼容它就意味着要写一个 Node 插件宿主，又回到 1.5GB 内存，那还不如用原厂软件。

**硬指标**：内存 < 50MB、启动 < 1 秒、单文件能跑。

**为什么值得重写**（实测厂商软件，2026-12-09）：

| 指标 | 厂商 StreamDock.exe |
|---|---|
| 冷启动 | 21.2 秒 |
| 进程数 | 32（跑 6 天后涨到 **99**） |
| 私有内存 | 1.48 GB |
| 显存 | 101 MB（泄漏后 556 MB） |
| 插件 | 装了 27 个 |

根因是架构：Qt 外壳 + 内嵌 Chromium 画界面 + 每个插件一个独立 Node 运行时。**每个动态按钮都是一个独立网页渲染进程**，19 个就是 19 份 V8。

---

## 2. 当前状态

### 2.1 已验证可用 ✅

| 模块 | 状态 | 备注 |
|---|---|---|
| 设备枚举 | ✅ | 控制接口 = interface 0，`usage_page = 0xFFA0` |
| 报告长度 | ✅ | 输出 1025B / 输入 **513B** / feature **0B** |
| `HAN` 握手 | ✅ | 不发就什么都收不到、什么都写不进 |
| 亮度 `LIG` | ✅ | 真机确认背光变化 |
| 清屏 `CLE` / 刷新 `STP` | ✅ | 生效（屏幕变黑） |
| 按键事件 | ✅ | 10 键全部实测 |
| 旋钮旋转 / 按下 | ✅ | 4 个旋钮全部实测 |
| 条屏滑动 / 点按 | ✅ | 滑动左右、点按 4 分区 |
| **10 个按键图像输出** | ✅ | **112×112 JPEG 旋转 180°，1024B 分包，上排槽位 `11..15` / 下排 `6..10`** |
| **底部条屏 4 分区输出** | ✅ | **176×112 JPEG 旋转 180°，1024B 分包，槽位 `1..4`（左→右）** |
| 配置文件解析 | ✅ | `manifest.json` 明文 JSON |
| 协议层单测 | ✅ | 29 个用例，无需硬件 |

### 2.2 未验证 / 低优先级 ❓

| 模块 | 状态 |
|---|---|
| 开机图（ROM 写入） | ⚠️ 官方 SDK 明确提示写 ROM 有变砖风险，非必要不要动 |
| 旋钮 RGB 灯 | ❓ 官方 `StreamDockN4.py` 未开启 `hasRGBLed`（N4 Pro 才开启），本机 N4 是否有独立 RGB 命令待确认 |
| 触摸条坐标级报文 | ❓ `opendeck-akp05` 记录了 `ACK\0\0OK\0\0` 释放坐标与 `ACK\0ARX\0` 流式坐标，待按需补充 |
| 固件版本读取 | ❌ feature 长度为 0，Windows 下 hidapi 读不了 |

---

## 3. ✅ 已解决：图像投递目标、格式与分包

### 3.1 根因复盘（为什么之前图全跑到条屏上）

上一任文档的判断**对了一半、错了一半**：
- 对的部分：写通路、`HAN` 握手、1025B 帧、`BAT` 命令格式、`STP` 刷新都是对的，确实是目标槽位映射错了。
- 错的部分：不仅槽位映射错了，**格式与分包也有误**——N4（protocol v3）用 **JPEG + 1024B 分包**（不是 N4 Pro 的 PNG，也不是 293 的 512B 分包）；并且官方早就开源了完整的 `StreamDockN4.py`（`MiraboxSpace/StreamDock-Device-SDK`），根本不需要费时去抓 USBPcap。

### 3.2 真机已验证的完整映射表（2026-12-09 实测通过）

| 物理区域 | 逻辑编号 | 输入事件码 | 硬件图像槽位 (`BAT` / `CLE`) | 图像规格 |
|---|---|---|---|---|
| 底部条屏（左→右） | 条屏 1~4 | `0x40`~`0x43` | **`1` ~ `4`** | **176 × 112 JPEG**，旋转 180°，1024B 分包 |
| （保留槽位） | — | — | `5`（不用） | — |
| 下排按键（左→右） | 键 6~10 | `0x06`~`0x0A` | **`6` ~ `10`** | **112 × 112 JPEG**，旋转 180°，1024B 分包 |
| 上排按键（左→右） | 键 1~5 | `0x01`~`0x05` | **`11` ~ `15`** | **112 × 112 JPEG**，旋转 180°，1024B 分包 |

> 说明：这也是为什么之前往 `1..10` 写 PNG/512B 时，只有条屏（1..4）有零星图像而上排 11..15 根本没写到、且下排因格式/分包错误也没正常显示。

已同步修复：
- `src/protocol.py`：新增 `IMAGE_PACKET_SIZE = 1024`、`KEY_IMAGE_SIZE = 112`、`STRIP_IMAGE_WIDTH/HEIGHT = 176/112`、`KEY_TO_IMAGE_SLOT`、`STRIP_TO_IMAGE_SLOT`、`key_to_image_slot()`、`strip_to_image_slot()`、`encode_strip_image()`、`keep_alive()`、`disconnect()`
- `src/device.py`：修正 `set_key_image()`（自动映射 1..10 → 11..15 / 6..10，1024B 分包），新增 `set_strip_image()`、`set_slot_image()`、`clear_key()`、`clear_strip()`、`keep_alive()`
- `tools/demo.py`：默认改为 JPEG + 1024B 分包，支持 10 键变色放大 + 4 旋钮联动底部条屏 4 格实时进度条 + 每 10 秒 `CONNECT` 保活

---

## 4. 已验证的硬事实

> 以下都是本机实测，可以直接信，**不要重复验证**。

### 4.1 设备

| 项 | 值 |
|---|---|
| 型号 | MBox-N4（MiraBox Stream Dock N4） |
| 名称 | HOTSPOTEKUSB HID DEMO |
| VID:PID | `6602:1001` |
| 序列号 | `0300D0781831` |
| 控制接口 | `MI_00`，interface 0，`usage_page = 0xFFA0` |
| 键盘接口 | `MI_01`，interface 1，`0x0001:0x0006`（系统独占，打不开） |

物理布局：10 个 LCD 键（5×2）、中间 110×14mm 触摸条、4 个 RGB 旋钮（可按）、背面 2×USB-A + 1×USB-C 扩展。

**内置一个 VIA Hub（`2109:2817`）**，背面扩展口就是它。拔设备 → 插在上面的外设（耳机等）一起掉线。这不是 bug。

### 4.2 传输帧

```
[0]      report ID = 0x00        ← 必须，否则设备静默丢包
[1..]    命令负载
[尾部]   补 0x00 到总长 1025
```

| 方向 | 长度 | 说明 |
|---|---|---|
| 输出（主机→设备） | **1025** | 1 + 1024 |
| 输入（设备→主机） | **513** | 1 + 512，hidapi 读的时候必须给 513 |

> 这两个数字是 `tools/hidcaps.py` 从 HID 报告描述符里读出来的，也和官方 SDK 的 `set_report_size(513, 1025, 0)` 完全一致。

### 4.3 接管序列（最容易踩死的地方）

```python
sd.write(b"HAN")        # ← 必须第一个发，1025 字节帧
sd.wake()               # DIS
sd.set_brightness(60)   # LIG
sd.clear()              # CLE 0xFF
sd.refresh()            # STP
```

**不发 `HAN` 的后果**：设备停在「品牌图/断开」模式，`write()` 一律返回 1025（成功），但屏幕不动、按键不上报。这个坑最容易误判成「格式不对」，我在这上面浪费了最久。

**怎么判断成功了**：发完 `HAN` 后立刻能读到回应报文，开头是 `41 43 4B 00 00 4F 4B 00 00`（ASCII `ACK\0\0OK\0\0`）。

### 4.4 输入事件码表（全部实测）

报文格式：

```
41 43 4B 00 00 4F 4B 00 00 | <code> | <state> | 00 ...
 A  C  K        O  K           ↑事件码   ↑1按下 / 0松开
```

| 事件码 | 含义 |
|---|---|
| `0x01`~`0x05` | 上排 5 键，从左到右 |
| `0x06`~`0x0A` | 下排 5 键，从左到右 |
| `0xA0` / `0xA1` | 旋钮 1 逆/顺 |
| `0x50` / `0x51` | 旋钮 2 逆/顺 |
| `0x90` / `0x91` | 旋钮 3 逆/顺 |
| `0x70` / `0x71` | 旋钮 4 逆/顺 |
| `0x37` `0x35` `0x33` `0x36` | 旋钮 1/2/3/4 按下 |
| `0x38` / `0x39` | 条屏左滑 / 右滑 |
| `0x40`~`0x43` | 条屏点按（4 分区，与 N4 Pro 的副屏键同码） |

旋钮旋转时 `state` 恒为 `0`，每拧一格一条。

### 4.5 命令字（5 字节头 `CRT\0\0`）

| 命令 | 格式 | 说明 |
|---|---|---|
| `LIG` | `LIG\0\0` + `[value]` | 亮度 0~100 |
| `DIS` | `DIS\0\0` | 唤醒 |
| `CLE` | `CLE\0\0\0` + `[target]` | `0xFF` 清整屏 |
| `BAT` | `BAT` + `len(4B 大端)` + `[key_id]` | 声明图像长度与目标 |
| `STP` | `STP\0\0` | 刷新，图像变更后必发 |
| `LOG` | `LOG\0\x11\x94\0\x01` | 开机图模式（魔术字节不可改） |
| `HAN` | `HAN` | 握手（注意这个**不走** `CRT` 头） |

### 4.6 厂商配置文件

`C:\Users\<你>\AppData\Roaming\HotSpot\StreamDock\`

- `config/StreamDockConfig.ini` — 亮度等设备参数，键名 `MBox-N4<序列号>`
- `profiles/<UUID>.sdProfile/manifest.json` — **明文 JSON**，`Actions` 字典，键是 `"行,列"`

坐标：列 0 = 旋钮 1~4，列 1/2 = 左右两列按键。一个 profile 内还能套 `profiles/` 子目录做「页」。

**这意味着你可以不开那个难用的 UI，直接改 JSON 配键位。**

---

## 5. 踩坑清单

按踩的顺序，每条都是「错误做法 → 症状 → 正确做法」。

| # | 错误做法 | 症状 | 正确做法 |
|---|---|---|---|
| 1 | 用 512 字节读输入 | 一条报文都收不到，**且不报错** | 读 **513**（含 report ID）。长度不匹配时 Windows 侧直接丢弃 |
| 2 | 直接把 `"CRT..."` 写进 HID | `write()` 返回 1025「成功」，设备毫无反应 | 首字节必须补 `0x00` 作为 report ID，整帧 1025 |
| 3 | 不发动 `HAN` 就发命令 | 所有写入都返回成功，屏幕漆黑，按键不上报 | 先 `HAN`，再其它 |
| 4 | 用 `get_feature_report` 读固件版本 | `read error` | 该接口 feature 长度为 **0**，不支持。要用 pyusb 的 control transfer |
| 5 | 以为要写「驱动」 | — | 不需要。标准 HID，Windows 自带驱动。写用户态程序即可 |
| 6 | 盲试图像格式/分辨率 | 白费几轮，因为真正错的是 key_id | 先抓一次官方流量确定格式和编号，再改代码 |
| 7 | 假设 key_id 1..10 = 10 个按键 | 图全跑到条屏上 | **未解决**，见第 3 节 |

### 环境约束

- **设备同一时间只能被一个进程独占**。调试前必须完全退出 StreamDock（含托盘），否则 `open_path` 直接失败
- 退出 StreamDock 后设备会掉回「品牌图模式」，所以每次调试都要重新 `HAN`
- 恢复原厂界面：直接开 StreamDock，它会重新接管

---

## 6. 代码地图

```
D:\CODE\N4
├── HANDOFF.md              ← 本文档
├── README.md               项目背景、为什么要重写（数据详实，可对外讲）
├── requirements.txt        hidapi / Pillow / pytest
├── docs/
│   ├── 01-device.md        硬件档案、USB 拓扑、物理布局、坐标系统
│   ├── 02-protocol.md      ★ 协议规范（已按实测重写，核心文档）
│   ├── 03-config.md        厂商配置结构：manifest.json / 页机制 / UUID
│   ├── 04-references.md    9 个已有逆向项目的索引与取舍
│   └── 05-open-questions.md 未知项清单 + 验证方法
├── src/
│   ├── protocol.py         纯协议层，无 IO，可离线单测。命令构造 + 事件解析
│   └── device.py           hidapi 封装。handshake / init / set_key_image / listen
├── tools/
│   ├── hidcaps.py          读 HID 报告长度（诊断用，输出 513/1025/0 那个）
│   ├── takeover.py         ★ 握手 + 初始化 + 监听，日常调试主力
│   ├── probe.py            四步探测（枚举/固件/亮度/监听）
│   ├── listenlog.py        常驻记录器，原始报文写盘
│   ├── keytest.py          按键测试（带亮度唤醒）
│   ├── demo.py             10 键刷数字图 + 按下变色（**目标编号错，仅作参考**）
│   └── staircase.py        6 种格式组合阶梯测试（**方向错了，别再用**）
└── tests/test_protocol.py  23 个用例，无需硬件
```

### 关键 API

```python
from src.device import StreamDock

with StreamDock() as sd:
    sd.init(brightness=60)          # 握手 + 唤醒 + 亮度 + 清屏 + 刷新
    for ts, raw in sd.listen(60):   # 监听 60 秒
        ev = protocol.parse_input(raw)
        if ev:
            print(ev.kind, ev.position, ev.pressed)   # key 上排1 True
```

`InputEvent` 已经能直接给出 `kind`（key / knob_rotate / knob_press / swipe / touch_tap）、`position`（"上排1"）、`knob`（1~4）、`direction`（±1）。

**输入侧不需要你再做任何解析工作。**

---

## 7. 环境与运行

```bash
cd D:\CODE\N4
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt      # hidapi, Pillow, pytest

python -m pytest tests/ -v           # 23 passed，不需要硬件
python tools/takeover.py --listen 60 # 需要先退出 StreamDock
```

Python 3.10+（代码用了 `int | None` 语法）。

---

## 8. 建议的下一步

硬件输入侧 + 输出侧已经全部打通，现在可以直接进入应用层开发：

1. **体验验证**：运行 `.venv\Scripts\python.exe tools/demo.py`（10 键变色 + 4 旋钮联动条屏）
2. **设计轻量化主程序**：一个 `config.yaml`（profile → page → key/knob → action）+ 不到 500 行的主循环 + 托盘图标
3. **常用动作实现**：热键发送、音量/麦克风控制、执行命令/脚本、发 HTTP/本地 API、切页
4. **导入已有配置**（可选）：解析 `%APPDATA%\HotSpot\StreamDock\profiles\*.sdProfile\manifest.json`（见 `docs/03-config.md`）
5. **保活与热插拔**：主循环每 10 秒发一次 `sd.keep_alive()`（`CRT\0\0CONNECT`），USB 拔插时自动重连

> **勘误备注**：第 9 节中「`CRT`/`LIG`/`BAT`/`STP`/`LOG` 是 Elgato 的私有命令集，改 VID/PID 就能用 `python-elgato-streamdeck`」这一判断是**错的**。Elgato 实际用的是 `0x02 0x07` 二进制报告协议，MiraBox/Ajazz/VSDinside 用的是独立的 `CRT\0\0`（HotSpot / Mirajazz）协议；参考实现应以官方 [`MiraboxSpace/StreamDock-Device-SDK`](https://github.com/MiraboxSpace/StreamDock-Device-SDK) 和开源 [`4ndv/mirajazz`](https://github.com/4ndv/mirajazz) / [`ambiso/opendeck-akp05`](https://github.com/ambiso/opendeck-akp05) 为准。

---

## 9. 参考资料

| 项目 | 语言 | 价值 |
|---|---|---|
| `breakstring/agent-deck` | Python | **最有价值**，vendored 了妙联宝官方 SDK，N4 Pro 直接对口。事件码表就是从这里对上的 |
| `MiraboxSpace/StreamDock-Plugin-SDK` | Python/C | 官方 SDK 原件，`set_report_size(513,1025,0)` 出自这里 |
| `rigor789/mirabox-streamdock-node` | TS | MIT，命令字（`CRT`/`LIG`/`BAT`/`STP`）的来源，但只在 293 上测过 |
| `Nekit678/MirageDeck` | C# | Windows 侧 HID 写法参考 |
| `lukasMega/DeckBridge` | — | 另一思路：把第三方 deck 桥接成 Elgato 网络设备 |

**关键认知**：`CRT` / `LIG` / `BAT` / `STP` / `LOG` 这一套就是 **Elgato 的私有命令集**，MiraBox 直接照抄。所以 `python-elgato-streamdeck`、npm 的 `elgato-streamdeck` 大概率能改 VID/PID 就用——如果它们有 N4 的 profile，直接抄比逆向快。

---

## 10. 免责

协议信息来自公开社区逆向项目与本机实测，仅用于个人设备的互操作性开发。用户态 HID 操作最坏结果是画面花掉、设备要重插，不会变砖。测试时务必先退掉 StreamDock，两边抢设备会失败。

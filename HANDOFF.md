# 交接文档 · MBox-N4 自研控制程序

> **仓库**：<https://github.com/RICHARDwuxiaofei/n4-controller> （公开）
>
> 更新于 2026-12-10 00:30。**输入侧与输出侧（10 个 LCD 按键 + 底部 4 分区条屏）均已在本机 MBox-N4 (`6602:1001`) 上 100% 实测打通！**
>
> 之前的阻塞点（图像全落到底部条屏、按键全黑）已经定位并彻底修复，不需要再抓 USBPcap。
>
> **当前两个任务**：① 写 GUI（第 9 节）；② 读第 10 节，对「插件生态 / Discord」做出路线决策并留结论。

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

**不做**：默认不做 `.sdPlugin` 通用插件宿主——写一个 Node 插件宿主就回到 1.5GB 内存，不如直接用原厂软件。
**但这不是最终结论**：用户明确问了"如果我要用之前那个 Discord 插件怎么办"，取舍分析在**第 10 节**，由接手人决策。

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
| 配置系统（本项目） | ✅ | `src/config.py` 三层合并；个人配置 `config.json` 不入库 |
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
| 序列号 | `0300D0******`（已脱敏） |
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

### 4.6 原厂软件与原厂配置的位置

写 GUI 时会用到这些——**原厂图标素材、键位布局、页面组织方式都可以直接参考甚至复用**。

**程序本体**（`StreamDock.exe`）：

```
C:\Program Files (x86)\StreamDock\
├── StreamDock.exe          主程序（Qt 外壳 + 内嵌 CEF）
├── CefViewWing.exe         Chromium 渲染子进程，按钮界面的真正绘制者
└── ...
```

**运行时数据**（`%APPDATA%` 即 `C:\Users\<你>\AppData\Roaming`）：

```
%APPDATA%\HotSpot\StreamDock\
├── config\
│   └── StreamDockConfig.ini        亮度等设备参数，键名 MBox-N4<序列号>
├── profiles\
│   └── <UUID>.sdProfile\
│       ├── manifest.json           明文 JSON，Actions 字典，键是 "行,列"
│       ├── Images\                 用户自定义按键图标（PNG）——GUI 可直接复用
│       └── profiles\               子页目录（「页」机制）
├── plugins\                        已装插件（.sdPlugin 格式）
└── logs\                           启动日志，分析启动耗时用
```

坐标规则：列 `0` = 旋钮 1~4，列 `1` / `2` = 左右两列按键。

**本项目怎么用这些**：`config.json` 的 `icons.dir` 指向 `...\<UUID>.sdProfile\Images`，
`scene1_on/off` 等填该目录下的 PNG 文件名即可复用原厂图标；留空则回退到内置文字渲染。

**这意味着你不用开那个难用的 UI，直接改 JSON 就能配键位。**

### 4.7 本项目的配置分层

| 文件 | 是否入库 | 用途 |
|---|---|---|
| `src/config.py` 的 `DEFAULTS` | ✅ | 兜底默认值 |
| `config.example.json` | ✅ | 通用示例，随仓库分发 |
| `config.json` | ❌ **被 .gitignore 排除** | 每台机器自己的设置（场景名、图标路径、OBS 密码） |

合并顺序：`DEFAULTS` ← `config.example.json` ← `config.json`。
代码里调用 `load_config()` 拿合并结果；GUI 保存设置时调 `write_personal_config(**overrides)`。

> ⚠️ **提交前务必确认 `config.json` 没被 add 进去**——里面有个人场景名和本机路径。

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
| 6 | 盲试图像格式/分辨率 | 白费几轮 | **先查官方 SDK**：`MiraboxSpace/StreamDock-Device-SDK` 里有 `StreamDockN4.py`，格式、槽位、分包全写着 |
| 7 | 假设槽位 `1..10` = 10 个按键 | 图全跑到条屏上、按键全黑 | 实际是 `1..4` 条屏、`6..10` 下排、`11..15` 上排，见第 3 节 |
| 8 | 图像用 PNG、512B 分包 | 图花掉或只剩一半 | N4 是 **JPEG + 1024B 分包**（N4 Pro 才是 PNG） |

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
├── app.py                  ★ 主程序：OBS 控制 + 音量 + 旋钮联动（GUI 就是给它套壳）
├── config.example.json     通用配置示例（入库）
├── config.json             个人配置（**不入库**，.gitignore 排除）
├── requirements.txt        hidapi / Pillow / obsws-python / pycaw / pytest
├── docs/
│   ├── 01-device.md        硬件档案、USB 拓扑、物理布局、坐标系统
│   ├── 02-protocol.md      ★ 协议规范（核心文档）
│   ├── 03-config.md        原厂配置结构：manifest.json / 页机制 / UUID
│   ├── 04-references.md    已有逆向项目索引
│   └── 05-open-questions.md 未知项清单 + 验证方法
├── src/
│   ├── protocol.py         纯协议层，无 IO，可离线单测。命令构造 + 事件解析
│   ├── device.py           hidapi 封装：handshake / init / set_key_image / set_strip_image / listen
│   ├── renderer.py         按键图与条屏仪表渲染（Pillow）
│   ├── config.py           ★ 配置加载与保存（DEFAULTS ← example ← 个人）
│   ├── obs_client.py       OBS WebSocket v5 客户端，自动重连
│   └── audio.py            系统音量 / 麦克风（pycaw）
├── tools/
│   ├── takeover.py         ★ 握手 + 初始化 + 监听，日常调试主力
│   ├── demo.py             10 键变色 + 4 旋钮联动条屏（效果演示）
│   ├── keyscan.py          扫描图像槽位 → 物理位置
│   ├── hidcaps.py          读 HID 报告长度（诊断 513/1025/0）
│   ├── probe.py            四步探测（枚举/固件/亮度/监听）
│   ├── listenlog.py        常驻记录器，原始报文写盘
│   ├── keytest.py          按键测试（带亮度唤醒）
│   └── staircase.py        格式阶梯测试（历史遗留，参考价值低）
└── tests/test_protocol.py  29 个用例，无需硬件
```

### 关键 API

```python
from src.device import StreamDock
from src import protocol

with StreamDock() as sd:
    sd.init(brightness=60)          # 握手 + 唤醒 + 亮度 + 清屏 + 刷新
    for ts, raw in sd.listen(60):   # 监听 60 秒
        ev = protocol.parse_input(raw)
        if ev:
            print(ev.kind, ev.position, ev.pressed)   # key 上排1 True
```

```python
from src.config import load_config, write_personal_config

cfg = load_config()                      # 合并后的配置
cfg["scenes"]                            # 上排 1~4 对应的场景名，固定 4 项
write_personal_config(obs={"scenes": ["A", "B", "C", "D"]})   # GUI 保存设置用
```

`InputEvent` 已经能直接给出 `kind`（key / knob_rotate / knob_press / swipe / touch_tap）、`position`（"上排1"）、`knob`（1~4）、`direction`（±1）。

**输入侧不需要你再做任何解析工作。**

---

## 7. 环境与运行

**从仓库拉取**：

```bash
git clone https://github.com/RICHARDwuxiaofei/n4-controller.git
cd n4-controller

python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt      # hidapi / Pillow / obsws-python / pycaw / pytest

# 首次运行：把示例配置复制成自己的（这个文件不会被提交）
copy config.example.json config.json

python -m pytest tests/ -v           # 29 passed，不需要硬件
python app.py                        # 真机运行，需先退出 StreamDock
python tools/takeover.py --listen 60  # 只看输入事件
python tools/demo.py                 # 效果演示：10 键变色 + 旋钮联动条屏
```

Python 3.10+（代码用了 `int | None` 语法），实测环境 3.12。

**依赖说明**：`config.py` 只用标准库 `json`，**没有额外的 YAML 依赖**；
`pycaw` 和 `obsws-python` 只在用到音量 / OBS 时才加载，缺了也不影响协议层。

---

## 8. 建议的下一步

硬件输入侧 + 输出侧已经全部打通，业务层（`app.py`）也能跑，**现在缺的是 GUI —— 见第 9 节的任务书**。

已经做完的部分：

1. ✅ 协议层与设备 IO（`src/protocol.py`、`src/device.py`）
2. ✅ 配置系统（`src/config.py`，三层合并，个人配置不入库）
3. ✅ 常用动作：OBS 场景/录制/推流/虚拟摄像头/截图、系统音量与麦克风、亮度、切页
4. ✅ 保活心跳：主循环每 10 秒 `sd.keep_alive()`（`CRT\0\0CONNECT`）
5. ✅ 性能实测：启动 0.66s、2 进程、私有内存 79MB、显存 0、95 秒零增长

还值得做的：

6. **热插拔自动重连**：运行中拔插设备后能自己恢复（现在需要重启程序）
7. **导入原厂配置**（可选）：解析 `%APPDATA%\HotSpot\StreamDock\profiles\*.sdProfile\manifest.json`，一键迁移键位（见 `docs/03-config.md`）
8. **动作类型扩展**：热键发送、执行命令/脚本、发 HTTP 请求
9. **插件生态 / Discord**：**待你决策，见第 10 节**（三条路线 + 硬约束 + 验收标准都在那里）

> **勘误备注**：早期文档里「`CRT`/`LIG`/`BAT`/`STP`/`LOG` 是 Elgato 的私有命令集，改 VID/PID 就能用 `python-elgato-streamdeck`」这一判断是**错的**。Elgato 实际用的是 `0x02 0x07` 二进制报告协议，MiraBox/Ajazz/VSDinside 用的是独立的 `CRT\0\0`（HotSpot / Mirajazz）协议；参考实现应以官方 [`MiraboxSpace/StreamDock-Device-SDK`](https://github.com/MiraboxSpace/StreamDock-Device-SDK) 和开源 [`4ndv/mirajazz`](https://github.com/4ndv/mirajazz) / [`ambiso/opendeck-akp05`](https://github.com/ambiso/opendeck-akp05) 为准。

---

## 9. GUI 需求（下一个接手的人做这个）

### 9.1 背景

现在的 `app.py` 是一个命令行程序，靠 `启动N4控制.bat` 启动：会弹一个黑框控制台，只能 Ctrl+C 退出，
改设置要改代码或手写 JSON。**目标是把这套能力包成一个正常的 Windows 桌面程序。**

底层能力（协议、设备 IO、渲染、OBS、音量）**已经全部做完并实测通过**，GUI 只需要在外面套壳，
不要动 `src/protocol.py` 和 `src/device.py`。

### 9.2 必须做到

| # | 要求 | 说明 |
|---|---|---|
| 1 | **不用 BAT 启动** | 双击 exe 或快捷方式直接跑，**不能弹控制台黑框**（PyInstaller 用 `--noconsole` / `--windowed`） |
| 2 | **系统托盘图标** | 常驻右下角，右键菜单至少四项：打开主窗口 / 暂停接管 / 重新连接设备 / **退出** |
| 3 | **关闭窗口 ≠ 退出** | 点 X 只是隐藏到托盘，后台继续接管设备；真正退出只能从托盘菜单走 |
| 4 | **单实例** | 重复启动时激活已有窗口，不要开第二个进程——**设备是独占的，第二个必然打开失败** |
| 5 | **退出要干净** | 先停监听线程、`sd.close()` 释放 HID 句柄，再退进程。否则设备被占住，下次启动打不开 |
| 6 | **异常要看得懂** | 三种情况必须给人话提示：① StreamDock 正在运行占用设备 ② 设备没插 ③ 运行中被拔出 |
| 7 | **能改配置** | 至少能编辑：4 个场景名、按键动作、自定义图标目录、亮度、旋钮步进。存到 `config.json` |
| 8 | **状态可视化** | 主窗口显示设备在线状态、OBS 连接状态、当前页、4 个旋钮的实时值 |

### 9.3 不要做

- **默认不要**兼容 `.sdPlugin` 插件生态（会重新引入 Node 宿主，内存又回到 GB 级）——但这是可议的，
  **先读第 10 节**，那里把「插件 / Discord 的取舍」交给接手人决策，结论以第 10 节为准
- 不要引入 Electron / Tauri / 内嵌浏览器（这正是原厂 1.5GB 的病根）
- 不要动协议层和 IO 层
- 不要在主线程里跑设备循环（HID 读取是阻塞的，界面会卡死）

### 9.4 技术栈建议

| 方案 | 打包体积 | 评价 |
|---|---|---|
| **PySide6**（推荐） | 约 60~90 MB | 托盘、菜单、系统集成都成熟，做配置界面舒服，LGPL 可商用 |
| PyQt6 | 类似 | 功能等价，注意 GPL 授权 |
| tkinter + pystray | 约 20~30 MB | 最轻，但界面很糙，复杂配置页难做 |

**体积不是首要指标**——目标是"比原厂 1.48GB 好两个数量级"，哪怕打包后 90MB 也完全达标。

### 9.5 架构改造（唯一有难度的地方）

现在 `app.py` 的 `N4App.run()` 是一个阻塞的 `while` 循环（**约 601 行起**），GUI 不能直接调它。

```
主线程（Qt）
├── 窗口 / 托盘 / 配置页          ← UI 只负责显示和收输入
└── 通过 queue.Queue 下发命令 ──┐
                              ↓
工作线程（threading.Thread, daemon=True）
└── N4App.run() 改造版
    ├── sd.read() 阻塞读取 50ms
    ├── 处理按键/旋钮 → 通过 Qt Signal 回传状态给 UI
    └── 收到 stop_event 就 sd.close() 退出
```

三条硬规矩：

1. **设备循环必须在工作线程**，UI 线程只碰控件
2. **停止要两步**：先 `stop_event.set()`，等工作线程 `sd.close()` 结束，再退 GUI。直接 `sys.exit()` 会留下句柄，下次打不开设备
3. **单实例锁**：Windows 用命名互斥量（`CreateMutexW`）或 `msvcrt.locking` 锁一个文件

### 9.6 可以直接复用的东西

| 已有 | 用途 |
|---|---|
| `src/config.py` | `load_config()` 读配置、`write_personal_config(**overrides)` 存配置，GUI 直接调 |
| `src/renderer.py` | `render_key_tile()` / `render_strip_meter()`，想在 GUI 里预览按键长什么样，直接拿它出图再转 QPixmap |
| `app.py` 的 `N4App` | 业务逻辑（OBS 控制、音量、切页、旋钮映射）都在里面，包一层就行，别重写 |
| `docs/03-config.md` | 想导入原厂已有的键位配置时看这个 |

### 9.7 验收标准

- [ ] 双击 exe，**没有黑框**，2 秒内出现主窗口
- [ ] 关闭窗口后进程还在，托盘图标仍在，设备继续响应按键
- [ ] 托盘右键 → 退出，任务管理器里无残留进程；再双击能正常重新接管设备
- [ ] StreamDock 开着时启动，给出明确提示而不是崩溃或静默失败
- [ ] 运行中拔掉设备，程序不崩，插回来自动重连
- [ ] 重复双击不会出现两个进程
- [ ] 内存占用 < 150 MB（对比原厂 1480 MB）

---

## 10. 插件生态与 Discord（待你决策，不要照抄结论）

> **这一节不是任务书，是决策材料。** 用户原话：
> 「为什么不要兼容之前的插件生态？我如果要用我之前那个 Discord 控制的插件怎么办？」
>
> 意思是：**既要内存别回到 GB 级，又不想丢掉 Discord 那些按键**。这两件事能不能同时成立，
> 你来判断，并把结论写在本文末尾（第 10.7 节）。

### 10.1 先把事实摆清楚（这些我已经查完，不用重查）

用户机器上的 Discord 插件：`%APPDATA%\HotSpot\StreamDock\plugins\com.mirabox.streamdock.discord.sdPlugin`

| 项 | 实际情况 |
|---|---|
| 动作数 | 14 个，全部带 PropertyInspector（麦克风静音 / 耳机静音 / 语音通道 / 文本通道 / 通知 / 用户音量 ×2 / 音量控制 / 语音板 / 设置音频设备 / 麦克风控制 / 耳机控制 / 摄像头 / 屏幕共享） |
| 代码 | `plugin/index.mjs` 4.7 MB，里面**内嵌了完整的 `discord-rpc` 库** |
| 通信 | **不走任何插件私有协议**，就是 Discord 官方本地 IPC：命名管道 `\\.\pipe\discord-ipc-0` |
| 凭据 | `globalSettings.clientId` + `clientSecret`，**由用户自己在 Discord Developer Portal 建应用后填进去**（代码默认值是占位符 `'1234567'`） |
| 日志证据 | `log/2026.12.9.log` 里 20:12 一直在正常读 `麦克风: false / 耳机: false`，说明这条链路在该机器上当前可用 |

**也就是说：这个插件对 Discord 而言只是个 RPC 客户端外壳，它的价值不在"插件"，在"RPC 调用"。**

### 10.2 Discord RPC 协议细节（实测 + 反编译已确认）

| 项 | 值 |
|---|---|
| 管道 | `\\.\pipe\discord-ipc-0`，失败则依次试 `-1` … `-9` |
| 帧格式 | 小端：`uint32 op` + `uint32 len` + `len` 字节 UTF-8 JSON |
| op 码 | `0` HANDSHAKE / `1` FRAME / `2` CLOSE / `3` PING / `4` PONG |
| 握手 | `{"v":1,"client_id":"<id>"}` |
| 取 token | `POST https://discord.com/api/v10/oauth2/token`，`grant_type=client_credentials`，`Authorization: Basic base64(id:secret)`，`scope=identify rpc rpc.voice.read rpc.notifications.read rpc.voice.write rpc.video.write rpc.screenshare.write` |
| 鉴权 | `{"cmd":"AUTHENTICATE","args":{"access_token":"..."},"nonce":"..."}`，成功回 application + user |
| 读状态 | `GET_VOICE_SETTINGS` |
| 改状态 | `SET_VOICE_SETTINGS`，参数 `mute` / `deaf` / `echo_cancellation` / `noise_suppression` / `automatic_gain_control` / `input.volume` 等 |
| 订阅事件 | `SUBSCRIBE {"evt":"VOICE_SETTINGS_UPDATE"}` → 服务器主动 `DISPATCH` 推 `mute`/`deaf` 变化 |
| 换频道 | `SELECT_VOICE_CHANNEL` / `GET_CHANNELS` |
| **实测** | 本机 `discord-ipc-0` 存在，用假 `client_id:"0"` 握手 → `op=2, {"code":4000,"message":"Invalid Client ID"}`。**通道与协议本身是通的，只差真实凭据** |

Python 侧不需要任何第三方库：`open(r"\\.\pipe\discord-ipc-0", "r+b", buffering=0)` 就能读写，
`struct.pack("<II", op, len)` 组帧，`urllib.request` 取 token。

### 10.3 三条路线，你选一条（或组合）

| | 路线 | 工作量 | 内存代价 | 能拿到什么 | 主要风险 |
|---|---|---|---|---|---|
| **A** | **原生 Discord RPC 模块**（`src/discord_rpc.py`） | 约 250 行 / 半天 | +5 MB 左右 | 静音、耳机、状态回显、用户音量、切语音频道 | 需要 `client_id` + `client_secret`；Discord 改接口就失效 |
| **B** | **热键模拟兜底**（`SendInput` 发 `Ctrl+Shift+M` / `Ctrl+Shift+D`） | 约 30 行 / 十分钟 | 0 | 只能"按下生效"，**拿不到状态**（键上灯不会亮） | 依赖 Discord 全局热键开启且没被别的软件占用 |
| **C** | **通用 `.sdPlugin` 宿主** | 1~2 周 | 回到 1 GB 级 | 27 个插件全兼容 | 下面 10.5 单独说 |

**A + B 组合**（推荐候选，不是结论）：主体走 A，Discord 没启动/鉴权失败时自动降级 B，并提示"仅热键模式"。

### 10.4 任何路线都不能破的硬约束

1. 空闲内存 **< 150 MB**（对齐 9.7 验收标准，当前基线 79 MB）
2. **不引入常驻 Chromium / Electron / CEF**。若某条路线必须渲染 HTML（比如插件配置页），
   只能"按需起 WebView2、用完立即销毁"，不允许随程序常驻
3. **不引入常驻 node 运行时**（原厂 27 个插件 → 8 个 node20 + 86 个 CefViewWing 就是这么来的）
4. **凭据只进 `config.json`**（已 gitignore）。不许硬编码、不许提交、不许写进日志明文
5. **设备独占**：宿主类实现绝不能重复打开 HID；已有 `src/device.py` 是唯一入口
6. 不许为了插件改动 `src/protocol.py` / `src/device.py` 的既有行为

### 10.5 如果你倾向 C（宿主），这是它的真实边界

- **只做 headless 宿主**：不实现 PropertyInspector。插件设置从已有的 profile
  `manifest.json` 的 `Settings` 字段读（见 `docs/03-config.md`），用户在原厂软件里配一次即可
- 这样能跑「已有配置、不需要改设置」的插件：VSCode、Unity 这类大概率可行
- 仍需实现：WebSocket 插件协议（registerPlugin / setImage / keyDown / dialRotate…）、
  每个插件拉一个 node 进程、base64 PNG → 设备 JPEG 的转换
- **代价**：node 进程无法回收，插件多了内存必然上去。C 与 10.4 第 1 条天然冲突——
  选 C 就得同时声明"放宽内存预算到多少"，别偷偷破线

### 10.6 做决定前先问清楚这几件事

1. 用户实际会按的插件有几个？**< 3 个且都是 Discord/OBS 类 → A/B 够了；≥ 5 个跨生态 → 才考虑 C**
2. 能否接受一次性去 Developer Portal 填 `client_id` / `client_secret`？（A 的前提）
3. 150 MB 内存预算是硬指标还是软指标？
4. 需要图形化配置插件参数的界面吗？（需要 → C 的成本再翻倍）

### 10.7 结论写在这里（接手人填写）

```
决策：
理由：
放宽的约束（如有）：
未做的部分及原因：
```

### 10.8 验收标准（若实现 Discord 功能）

- [ ] 按静音键，**Discord 里**麦克风图标变红（不是系统麦克风静音）
- [ ] 再按恢复，键上图标/文字/颜色跟着变 —— 状态来自 `VOICE_SETTINGS_UPDATE`，不是本地猜测
- [ ] Discord 未启动时按下 → 明确提示"Discord 未运行"，程序不崩、不卡
- [ ] 关掉 Discord 再重开，程序能自动重连（不需要重启）
- [ ] 空闲内存仍 < 150 MB
- [ ] `config.json` 里没有明文凭据外泄到日志或仓库

### 10.9 参考资料

- `discord-rpc` 官方文档（RPC 命令与事件全集）：https://discord.com/developers/docs/topics/rpc
- OAuth2 client_credentials：https://discord.com/developers/docs/topics/oauth2
- 本机可对照的原厂实现（含完整协议栈，4.7 MB 的 `index.mjs`，直接搜 `SET_VOICE_SETTINGS` 即可）

---

## 11. 参考资料

| 项目 | 语言 | 价值 |
|---|---|---|
| **[`MiraboxSpace/StreamDock-Device-SDK`](https://github.com/MiraboxSpace/StreamDock-Device-SDK)** | Python | **最权威**。官方开源，含 `StreamDockN4.py`，槽位映射 / JPEG / 1024B 分包全在里面 |
| `4ndv/mirajazz` | Python | 开源实现，`CRT\0\0` 协议参考 |
| `ambiso/opendeck-akp05` | Rust | 条屏坐标级报文记录得最细 |
| `breakstring/agent-deck` | Python | vendored 了官方 SDK，N4 Pro 对口，事件码表从这里对上的 |
| `MiraboxSpace/StreamDock-Plugin-SDK` | Python/C | 插件侧 SDK，`set_report_size(513,1025,0)` 出自这里 |
| `rigor789/mirabox-streamdock-node` | TS | MIT，命令字来源，但只在 293 上测过 |

**关键认知（已勘误）**：MiraBox / Ajazz / VSDinside 用的是 `CRT\0\0` 协议（HotSpot / Mirajazz 系），
**和 Elgato 的 `0x02 0x07` 二进制报告协议不是一回事**，不能直接套 `python-elgato-streamdeck`。
以官方 `StreamDock-Device-SDK` 和 `4ndv/mirajazz` 为准。

---

## 12. 免责

协议信息来自公开社区逆向项目与本机实测，仅用于个人设备的互操作性开发。用户态 HID 操作最坏结果是画面花掉、设备要重插，不会变砖。测试时务必先退掉 StreamDock，两边抢设备会失败。

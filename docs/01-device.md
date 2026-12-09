# 01 · 硬件档案

本文所有数据来自本机实测（Windows 11，`Get-PnpDevice` / `Get-PnpDeviceProperty` / `StreamDockConfig.ini`），非官方文档。

---

## 1. 设备标识

| 项 | 值 |
|---|---|
| 商品名 | MiraBox Stream Dock N4（MBox-N4） |
| 设备描述（BusReportedDeviceDesc） | `HOTSPOTEKUSB HID DEMO` |
| **VID** | `0x6602` |
| **PID** | `0x1001` |
| 序列号 | `0300D0******` |
| 型号代码（厂商软件内） | `20GBA9901`（`manifest.json` → `DeviceModel`） |
| 内部设备名 | `MBox-N4`（`manifest.json` → `DeviceUUID`） |
| 厂商软件 | StreamDock（Publisher: HotSpot，实测版本 3.10.203.0701） |

> 注意：`HOTSPOTEKUSB HID DEMO` 是固件里写死的字符串，"DEMO" 不是试用版的意思。

---

## 2. 物理布局

```
┌──────────────────────────────────────────┐
│  [1] [2] [3] [4] [5]      ← 第 1 行       │
│  [6] [7] [8] [9] [10]     ← 第 2 行       │
│  ┌────────────────────────────────────┐  │
│  │  110 × 14 mm 触摸条（可点、可滑）   │  │
│  └────────────────────────────────────┘  │
│     (o)   (o)   (o)   (o)  ← 4 个旋钮     │
└──────────────────────────────────────────┘
        背面：2 × USB-A + 1 × USB-C 扩展口
        侧/后：1 × USB-C 主机口（连电脑）
```

| 部件 | 规格 |
|---|---|
| LCD 按键 | 10 个，5 列 × 2 行，单键 19 × 19 mm |
| 触摸条 | 1 个，2.8 英寸，110 × 14 mm，支持点击与滑动 |
| 旋钮 | 4 个，金属，RGB 背光，可按下（press-and-turn） |
| 扩展口 | 2 × USB-A + 1 × USB-C（下行，内置 Hub） |
| 主机口 | 1 × USB-C（独立，与扩展口分开） |
| 支架 | 0~60° 可调 |
| 尺寸 / 重量 | 123 × 110 × 14 mm / 395 g（不含支架） |

---

## 3. USB 拓扑（实测）

```
USB 根集线器 (ROOT_HUB30)
└── 通用 USB 集线器   VID_05E3:0610   (GenesysLogic)
    └── 通用 USB 集线器   VID_2109:2817   ← 设备内置 Hub（枚举为 Hub_#0008）
        ├── Port_#0003 ── 外接设备（本机为 FRANSUN CX31993 耳机，3302:338F）
        └── Port_#0004 ── 设备本体（6602:1001）
```

**关键结论：`VID_2109:2817` 是设备内置的 USB Hub，不是外置的。**

判定依据：该 Hub 的所有下游设备位置信息都带 `Hub_#0008`，而设备本体和耳机分别位于它的 `Port_#0004` 与 `Port_#0003`。这与产品"背面带 USB 扩展口"的设计一致。

由此推论：

- **拔掉设备，插在它扩展口上的外设会一起掉线**（因为那些外设走的是设备的 Hub）
- 内置 Hub 是 **bus-powered（非独立供电）**，接大功率外设（移动硬盘、大功率声卡）可能供电不足

---

## 4. HID 接口

设备是复合设备，暴露两个接口（**已用 hidapi 实测**）：

| 接口 | instance / interface | usage_page | usage | 用途 |
|---|---|---|---|---|
| `MI_00` | interface 0 | **`0xFFA0`** | `0x0001` | **厂商自定义 HID —— 控制通道**，屏幕图像、亮度、按键事件都走这里 |
| `MI_01` | interface 1 | `0x0001` | `0x0006` | 标准键盘 HID（设备可当普通键盘发键） |

hidapi 枚举到的 path：

```
[0] \\?\HID#VID_6602&PID_1001&MI_00#9&2701818c&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}
[1] \\?\HID#VID_6602&PID_1001&MI_01#9&13d1654e&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}\KBD
```

**自己写程序时只需要打开 `MI_00`（`usage_page == 0xFFA0`）。** `MI_01` 是设备模拟键盘的输出通道，不需要主动操作。

选择规则（已在 `src/device.py::pick_control_interface` 实现）：

```python
# 优先 usage_page >= 0xFF00 的厂商自定义接口，否则退回 interface_number == 0
```

---

## 5. 按键坐标系统（来自厂商配置反推）

厂商软件用 `"行,列"` 字符串作为按键坐标，例如 `"0,0"`、`"3,2"`。

| 坐标 | 含义 |
|---|---|
| 列 `0` | 旋钮（`0,0` ~ `3,0` 依次是旋钮 1~4） |
| 列 `1` / `2` | 两列按键，行进位 `0`~`4` |

实测映射（`profiles/<PROFILE-UUID>/manifest.json`）：

| 坐标 | 部件 |
|---|---|
| `0,0` `1,0` `2,0` `3,0` | 旋钮 1、2、3、4 |
| `0,1` `1,1` `2,1` `3,1` `4,1` | 左列按键（自上而下） |
| `0,2` `1,2` `2,2` `3,2` `4,2` | 右列按键（自上而下） |

注意：这与物理布局的"5 列 × 2 行"是**转置**关系——配置里是"5 行 × 2 列"。写代码时别搞混。

---

## 6. 已知的设备行为

| 现象 | 说明 |
|---|---|
| 拔插设备后 HID 句柄失效 | 需要重新枚举并重开设备，不能缓存句柄 |
| 设备独占 | 同一时间只能一个进程打开 `MI_00`；厂商软件运行时无法打开 |
| 屏幕需要显式刷新 | 写完图像后必须发 `STP` 命令，否则不显示 |
| 图像上下颠倒 | 所有图像需旋转 180° 后下发（固件装配方向决定） |
| 亮度会被持久化 | 厂商软件把亮度存在 `StreamDockConfig.ini` 的 `[DeviceBrightness]`，键名为 `MBox-N4` + 序列号 |

---

## 7. 相关文件位置（厂商软件）

| 内容 | 路径 |
|---|---|
| 程序目录 | `C:\Program Files (x86)\StreamDock\` |
| 配置档（profile） | `%APPDATA%\HotSpot\StreamDock\profiles\*.sdProfile\` |
| 主配置 | `%APPDATA%\HotSpot\StreamDock\config\StreamDockConfig.ini` |
| 插件 | `%APPDATA%\HotSpot\StreamDock\plugins\*.sdPlugin\` |
| 运行日志 | `%APPDATA%\HotSpot\StreamDock\logs\log-YYYY-MM-DD-HH-MM-SS.txt` |
| 开机自启 | `HKCU\SOFTWARE\Microsoft\Windows\CurrentVersion\Run` → `StreamDock` |

`.sdProfile` **不是文件，是目录**，内含 `manifest.json` + `Images/` + `profiles/`（子页）。

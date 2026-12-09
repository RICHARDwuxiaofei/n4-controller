# 04 · 已有逆向项目索引

不要重复造轮子。下面这些项目已经把该踩的坑踩了大半，按"对本项目的价值"排序。

---

## 第一优先

### 1. `rigor789/mirabox-streamdock-node`

- **语言**：TypeScript / Node.js
- **许可**：MIT
- **地址**：https://github.com/rigor789/mirabox-streamdock-node
- **做了什么**：把厂商预编译库里的 USB HID 逻辑逆向出来，给出完整的报文格式与命令集
- **支持功能**：读固件版本、唤醒屏幕、清屏、刷新、设亮度、设按键图、设开机图、接收按键
- **适用型号**：**只测过 MiraBox 293**
- **对本项目的价值**：★★★★★ —— 协议层的事实标准，`src/protocol.py` 就是它的 Python 移植
- **局限**：键位映射表是 293 的 15 键；没有旋钮、没有触摸条；图像尺寸是 100×100 / 800×480

### 2. `breakstring/agent-deck`

- **语言**：Python
- **平台**：macOS
- **地址**：https://github.com/breakstring/agent-deck
- **做了什么**：把 **MiraBox N4 Pro** 做成 Codex 的实时状态面板（显示任务状态、额度、按键执行动作）
- **对本项目的价值**：★★★★☆ —— **型号最接近**（N4 Pro vs 我们的 N4），可参考它怎么处理 N4 系列的键位与屏幕
- **局限**：偏应用层，协议细节可能不如 rigor789 完整；macOS only

---

## 第二优先

### 3. `lukasMega/DeckBridge`

- **语言**：TypeScript（txiki.js）
- **地址**：https://github.com/lukasMega/DeckBridge
- **做了什么**：把第三方 deck（MiraBox / Ajazz / Fifine / Ulanzi）**桥接成 Elgato 的网络设备**，让官方 Stream Deck 软件以为它是 Network Dock，从而直接驱动
- **对本项目的价值**：★★★☆☆ —— 提供"另一种解法"：不自己写 UI，而是骗官方软件来驱动硬件
- **局限**：还是得跑官方软件，内存问题没解决；适合"只想要兼容性"的场景

### 4. `Nekit678/MirageDeck`

- **语言**：C# / .NET
- **平台**：Windows 11
- **地址**：https://github.com/Nekit678/MirageDeck
- **做了什么**：**Windows 上的 MiraBox N4 Pro HID 模拟**（UMDF2 虚拟 HID + WinForms 面板）
- **对本项目的价值**：★★★☆☆ —— 唯一的 Windows + N4 系参考，可看它如何在 Windows 上处理 HID 打开与 report 格式
- **局限**：方向相反（它是模拟设备，不是控制设备），但底层调用可借鉴

### 5. `ZoutMax/FifineControlDeck`

- **语言**：Python / PyQt6
- **平台**：Linux
- **地址**：https://github.com/ZoutMax/FifineControlDeck
- **做了什么**：Fifine / MiraBox Stream Dock（293V3 家族，USB `3142:0060`）的原生控制程序，含按键图标、宏、配置档、页
- **对本项目的价值**：★★★☆☆ —— **功能结构最像我们要做的东西**（原生 GUI + 配置档 + 页），可直接对照功能清单
- **局限**：Linux；VID/PID 不同

---

## 第三优先

### 6. `yjl9903/decklet`

- **语言**：Python
- **地址**：https://github.com/yjl9903/decklet
- **做了什么**：用 Python 脚本写按键屏应用的小框架
- **价值**：★★☆☆☆ —— 如果最终想做成"写个 Python 脚本就能上屏"的形态，参考它的抽象

### 7. `stevemurr/streamdock`

- **语言**：Swift（SwiftUI）+ Python 驱动
- **平台**：macOS 14+
- **地址**：https://github.com/stevemurr/streamdock
- **做了什么**：完全不用厂商软件的 macOS 原生编辑器 + 运行时，走社区逆向的 wire protocol
- **适用型号**：`HOTSPOTEKUSB HID` `0x5548:0x1000`（VSD Inside M18 等）
- **价值**：★★☆☆☆ —— **VID/PID 与我们不同**（5548 vs 6602），但同属 Stream Dock 家族，界面设计思路可参考

### 8. `Mishamyrt/ajazz-sdk`

- **语言**：Rust
- **地址**：https://github.com/Mishamyrt/ajazz-sdk
- **做了什么**：Ajazz 系列 stream dock 的适配层
- **价值**：★★☆☆☆ —— 若将来要支持多品牌，可看它的抽象方式

### 9. `MiraboxSpace/StreamDock-Plugin-SDK`

- **语言**：C++
- **地址**：https://github.com/MiraboxSpace/StreamDock-Plugin-SDK
- **做了什么**：**官方**插件 SDK 模板，用于开发 `.sdPlugin` 插件
- **价值**：★★☆☆☆ —— 如果想"不重写软件、只写插件"这条路，这是入口。但插件仍是跑在厂商软件里的 Node 进程，解决不了内存问题

---

## 协议同源参考

### `python-elgato-streamdeck` / `elgato-streamdeck`(npm)

- **关键事实**：本设备的命令集（`CRT\0\0` + `LIG`/`CLE`/`DIS`/`STP`/`BAT`/`LOG`）**就是 Elgato Stream Deck 的私有协议**
- 成熟的 Elgato 库大概率可直接驱动本设备，只需改 VID/PID 与键位表
- 建议先拿 `python-elgato-streamdeck` 试一把：如果它的 `StreamDeck()` 构造能自动识别并点亮屏幕，说明协议完全兼容，可以省掉大量底层工作
- 地址：https://github.com/abcminiuser/python-elgato-streamdeck

### `Bitfocus Companion`

- 大型开源的 Stream Deck 控制软件，支持部分第三方设备
- 若它已支持 MiraBox 系列，可直接用，无需自研
- 代价是它本身也不轻（Node + Electron）

---

## 结论

| 需求 | 最短路径 |
|---|---|
| 只想知道协议 | 读 rigor789 的 `streamdock.ts`，或直接用本项目 `src/protocol.py` |
| 想让官方软件驱动 | 用 DeckBridge |
| 想写轻量自研程序 | 本仓库 + `python-elgato-streamdeck` 验证协议兼容性 |
| 想支持多品牌 | 看 ajazz-sdk 的抽象，或 Bitfocus Companion |
| N4 的旋钮/触摸条 | **没人做过，必须自己抓包** |

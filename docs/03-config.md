# 03 · 厂商软件配置结构

这一份是**从本机实际配置反解出来的**，用于两种用途：

1. 迁移已有配置（把用户在 StreamDock 里配好的键位读出来，导入自研程序）
2. 说明"页/场景"这层逻辑到底怎么实现的（自研时要复刻的语义）

---

## 1. 文件位置

```
%APPDATA%\HotSpot\StreamDock\
├── profiles\
│   └── <UUID>.sdProfile\        ← 注意：是目录，不是文件
│       ├── manifest.json        ← 键位配置（明文 JSON）
│       ├── Images\              ← 按键图标
│       └── profiles\            ← 子页
│           └── <UUID>.sdProfile\
│               └── manifest.json
├── plugins\<plugin-id>.sdPlugin\
└── config\StreamDockConfig.ini
```

实测本机共 5 个配置档（`DeviceUUID = MBox-N4`）：

| 配置档名 | 目录 UUID | 动作数 |
|---|---|---|
| 场景 1 | `4141P1X9-B26L-L348-8C77-H1722X52084A` | 14（含 2 页） |
| Photoshop | `9CF02L00-A955-SIF2-BO82-MFPC4SW2V4U2` | 14 |
| 常用网站 | `BMO0G964-Q5KE-0Q16-6AK2-Y2CX3640R3G1` | 14 |
| 直播 OBS 控制 | `F719SCNC-22E6-VFKF-R13C-1GPNNWN852W2` | 14 |
| 信息看板 | `JC01802F-A2Y4-Z760-28P7-ISU65C0472UA` | 14 |

> 注意：这些 UUID 不是标准 UUID 格式（含 `O`、`I` 等非法十六进制字符），是厂商自造的 ID 方案，不要用 UUID 库解析。

---

## 2. manifest.json 结构

```json
{
  "Name": "场景 1",
  "Version": "1.0",
  "DeviceUUID": "MBox-N4",
  "DeviceModel": "20GBA9901",
  "DeviceSerialNumber": "0300D0781831",
  "Current": null,
  "Pages": {
    "Current": "7V9A3VLQ-F805-409E-13O2-YHDCJ0Q3VS83.sdProfile",
    "Pages": [
      "4141P1X9-B26L-L348-8C77-H1722X52084A.sdProfile",
      "7V9A3VLQ-F805-409E-13O2-YHDCJ0Q3VS83.sdProfile"
    ]
  },
  "Actions": {
    "0,0": { ... },
    "0,1": { ... }
  }
}
```

| 字段 | 含义 |
|---|---|
| `DeviceUUID` | 设备型号标识，这里是 `MBox-N4` |
| `DeviceModel` | 型号代码 `20GBA9901` |
| `DeviceSerialNumber` | 设备序列号，用于一机一配 |
| `Pages.Current` | 当前显示的是哪一页（指向子目录里的 UUID） |
| `Pages.Pages` | 该配置档包含的页列表 |
| `Actions` | **键位表**，键是 `"行,列"` 坐标 |

---

## 3. Action 条目

```json
"0,0": {
  "ActionID": "c43n0om4-29hk-4p5h-zj22-94vy36bi5126",
  "Controller": "Knob",
  "Name": "SystemVolume",
  "Settings": {},
  "State": 0,
  "States": [ ... ],
  "UUID": "com.hotspot.streamdock.system.volume"
}
```

| 字段 | 说明 |
|---|---|
| `Controller` | `"Knob"` = 旋钮，`"Keypad"` = 按键，空字符串 = 按键（默认） |
| `UUID` | 动作类型，决定这个键"干什么" |
| `Settings` | 动作参数（如热键内容、网址、OBS 场景名） |
| `States` | 多状态图标列表（`State` 指示当前态） |

### 实测 UUID 清单（本机）

| UUID | 含义 | Controller |
|---|---|---|
| `com.hotspot.streamdock.system.volume` | 系统音量 | Knob |
| `com.hotspot.streamdock.quickcontrol.microphone` | 麦克风增益 | Knob |
| `com.hotspot.streamdock.device.brightness` | 屏幕亮度 | Knob / Keypad |
| `com.hotspot.streamdock.page.change` | **切换页** | Knob |
| `com.hotspot.streamdock.system.hotkey` | 发送热键 | Keypad |
| `com.mirabox.streamdock.switchAudio.myaction1` | 切换音频设备 | Keypad |
| `com.mirabox.streamdock.time.action1` | 世界时钟 | Keypad |
| `com.hotspot.streamdock.discord.mute` | Discord 麦克风静音 | Keypad |
| `com.hotspot.streamdock.discord.deaf` | Discord 耳机静音 | Keypad |
| `com.hotspot.streamdock.discord.notice` | Discord 通知 | Keypad |
| `com.gabilan.obs.studio.action1` | OBS 开始/停止录制 | Keypad |
| `com.gabilan.obs.studio.action5` | OBS 场景选择 | Keypad |
| `com.gabilan.obs.studio.action35` | OBS 截图 | Keypad |

---

## 4. 三层结构：配置档 → 页 → 键位

```
配置档 (profile)          5 个，独立目录，各自一套 10 键 + 4 旋钮
└── 页 (page)             每个配置档内可有多页，存在 <profile>/profiles/ 子目录
    └── 键位 (action)     10 键 + 4 旋钮，坐标 "行,列"
```

**旋钮 4（坐标 `3,0`）绑定的就是 `com.hotspot.streamdock.page.change`**，拧一下 = 切到下一页。这就是"一拧，10 个键的配置全换"的实现原理。

关键洞察：

> **"页"这层在硬件层完全不存在。** HID 报上来的永远是同一个 keyId，是软件维护"当前第几页"这个变量，再查表决定执行什么。自研程序里这就是一个整数 + 一张字典。

---

## 5. StreamDockConfig.ini

```ini
[General]
ipId=1145673

[DeviceBrightness]
MBox-N40300D0781831=75        ; 键名 = 型号 + 序列号，值 = 亮度 0~100
StreamDock%5B293S%5D=25       ; 另一台设备（293S），注意方括号被 URL 编码了

[MBox%20N40300D0781831DeviceConfig]
DeviceUUID=MBox-N4
sdProfileName=4141P1X9-B26L-L348-8C77-H1722X52084A.sdProfile
sdProfilePath=...
```

行为观察：

- **旋钮操作会实时写入这个 ini**（实测拧亮度旋钮后文件 mtime 立即更新）
- 但**不会**重写 `manifest.json`（切页只改 `Pages.Current`）
- 节名里的空格被编码成 `%20`，方括号被编码成 `%5B%5D`

---

## 6. 迁移建议

如果要让自研程序复用用户已有的配置，最简单的路径：

1. 读 `manifest.json` 的 `Actions`，得到 `坐标 → UUID + Settings`
2. 只实现自己需要的 UUID（比如 `hotkey` / `system.volume` / `browser`）
3. 忽略插件类 UUID（Discord、OBS），那些依赖外部进程通信，自研成本高
4. 图标从 `Images/` 目录直接读，不用重新生成

这样用户切过来时，界面观感基本不变。

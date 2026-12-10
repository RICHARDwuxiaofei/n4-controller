# 酷态科 10 Ultra / MBox-N4

Windows 11 与 Python 3.12。功能是本机 BLE 遥测及 N4 的连续 800×112 充电页；默认只读。不需要 Windows 配对，不向公网开放服务。

1. 在仓库根目录为 N4 安装根目录 requirements.txt。在本目录另建虚拟环境，安装本目录 requirements.txt。
2. 用该环境运行 python scan_ble.py，在本机结果里确认自己的 njcuk.fitting.ad1204 / FE95 产品号。复制 target.example.json 为 private/target.json，只填写目标地址，不要贴到 Issues。
3. 运行 python xiaomi_qr_local.py，在电脑打开 http://127.0.0.1:18746/ ，使用绑定该机的米家 App 授权。导入器当前使用中国区；凭据使用 Windows 当前用户加密，不提交 Git。
4. 用同一 Windows 用户运行 python live_readonly.py --allow-read-query-frames，在电脑打开 http://127.0.0.1:18747/ 。可选：运行 Start-N4-Charger-Live.cmd，直接在原控制面板进充电页；请先退出旧实例，不让两套程序同时控屏。使用根目录的 Python 环境运行 python n4_charger.py --charger-live --preview 可仅生成预览。
5. 模拟演示单独运行 python monitor.py，打开 http://127.0.0.1:18745/ 。真实模式不回退到模拟。

0 W 表示确有空闲读数，「—」表示未拿到数据。C3 与 USB-A 共用测量时显示合并，无法保证分别读出功率。首次扫码后遥测仅走本机蓝牙。本地用户配置、凭据及扫描记录不要提交。

开源参考：[本仓库固定源码](ref-echoyang/UPSTREAM.md)、[cuktech-ble-server](https://github.com/kairui1108/cuktech-ble-server)（交叉核对遥测，不使用其远程控制 API）。

## C3 / USB-A 实体旋钮开关

普通模式仍只读。双向模式需要先退出旧采集器，用同一 Windows 用户运行 `python live_port_off.py --allow-read-query-frames --physical-toggle-c3-a`，并用 `Start-N4-Charger-PortToggle.cmd` 打开 N4。旧 `PortOff` 模式仍只允许关闭；两个采集器不能同时运行。没有 HTTP 控制入口。

充电页旋钮 3 控 C3、旋钮 4 控 USB-A：同一实体旋钮在 0.9 秒内按两下才切换。首按长屏提示「再按开启」或「再按关闭」，单按、长屏触摸和换页不触发控制。只在两次读取一致后修改该口对应的一位，并在设备确认并回读后反馈。C1/C2 不接受控制请求；读数过期、另一口正在输出或检测到共用时不发指令。不自动重试。固件可能重新协商功率；首次请用非关键负载验证，必要时用米家切回。

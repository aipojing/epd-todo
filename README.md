# epd-todo

把待办清单推送到 **EPD-nRF5** 蓝牙墨水屏的命令行工具。

墨水屏通过 BLE 连接（Nordic nRF51/nRF52 固件，
源自 [tsl0922/EPD-nRF5](https://github.com/tsl0922/EPD-nRF5) 及衍生版本如
[YCD12/EPD-nRF5_DYC](https://github.com/YCD12/EPD-nRF5_DYC)）。
`epd-todo` 自动发现设备、识别屏幕型号，把待办列表渲染成高对比的黑/白/红三色
版式推上屏，全程约 5 秒。

```
┌ 待办清单            14 ┐
│ 未完成 2 · 已完成 3  8月 · 周五
├───────────────────────
│ ✓ 交周报
│ 2 买牛奶
│ 3 给家里打电话
├───────────────────────
│ ██████──────────  33%
└───────────────────────┘
```

## 特性

- 自动发现广播名 `NRF_EPD*` 的墨水屏，无需手动填 MAC 地址
- 订阅设备通知读取配置，自动识别屏幕型号与分辨率（无需手选驱动）
- 固件 0x19+ 使用 CRC 分块传输 + 断点重传，4.2 寸屏全图约 4-5 秒
- 黑白 / 三色（黑白红）/ 四色（黑白红黄）全系列屏幕编码支持
- 行高自适应的待办版式：红色序号、手绘对勾、完成进度条
- 数据存本地 JSON，增删改与推送一条命令完成

## 支持的设备

固件支持的屏幕均可使用（`model_id` 由设备回传配置自动识别）：

| 尺寸 | 驱动 | 颜色 | 分辨率 |
| --- | --- | --- | --- |
| 4.2 寸 | UC8176 / SSD1619 | 黑白 / 三色 | 400x300 |
| 4.2 寸 | JD79668 | 四色 | 400x300 |
| 7.5 寸 | UC8179 | 黑白 / 三色 | 800x480 |
| 7.5 寸低分 | UC8159 | 黑白 / 三色 | 640x384 |
| 7.5 寸 HD | SSD1677 | 黑白 / 三色 | 880x528 |
| 7.5 寸 | JD79668 | 四色 | 800x480 |

macOS 实测通过；Windows / Linux 依赖 bleak 的 BLE 栈，理论上支持，欢迎反馈。

## 安装

要求 Python 3.10+，系统开启蓝牙。

```bash
pipx install .          # 或 pip install .
```

从源码直接跑也可以：

```bash
git clone <本仓库> && cd epd-todo
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/epd-todo --help
```

## 快速上手

```bash
# 1. 找到你的墨水屏 (可选记住设备名, 多台屏时免每次 --device)
epd-todo devices --save NRF_EPD_3A34

# 2. 添加待办, 自动推送上屏
epd-todo add "交周报"
epd-todo add "买牛奶"

# 3. 完成 / 恢复 / 修改 / 删除, 都会自动重推
epd-todo done 1
epd-todo edit 2 "买脱脂牛奶"
epd-todo rm 2

# 4. 其他
epd-todo list          # 只看, 不推送
epd-todo push          # 重推当前清单
epd-todo clear         # 清空屏幕
```

多条一起改、最后推一次（减少刷屏）：

```bash
epd-todo --no-push add "第一条"
epd-todo --no-push add "第二条"
epd-todo push
```

数据默认存在 `~/.config/epd-todo/todos.json`，可用 `--store` 指定其他文件。

## ZCode skill

仓库附带 `skill/SKILL.md`，是给 AI 编程助手（ZCode 等）的集成模板。
装上后对助手说"把 xxx 加到墨水屏待办"即可自动调用本工具：

```bash
cp -r skill ~/.agents/skills/epd-todo    # 或 ~/.zcode/skills/
```

## BLE 协议

实现自固件公开源码与网页端 JS 的逆向，摘要见 `ble.py` 模块文档；
要点：服务 `62750001-d828-918d-fb46-b6c11c675aec`，数据特征 `...0002`（write/notify），
CRC16-CCITT 分块传输（`0x31/0x32/0x33`），传完发 `0x05` 刷新。

## 致谢

- [tsl0922/EPD-nRF5](https://github.com/tsl0922/EPD-nRF5) — 固件与网页端
- [YCD12/EPD-nRF5_DYC](https://github.com/YCD12/EPD-nRF5_DYC) — 衍生固件

## License

MIT

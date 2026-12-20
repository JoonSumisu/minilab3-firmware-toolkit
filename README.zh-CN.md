# MiniLab 3 固件工具包

**在 Arturia MiniLab 3 的固件里实现你自己的功能。** 垫子弹和弦、七种调式、八个旋钮各司其职、屏幕上弹出提示、故障记录通过 USB MIDI 上报——全部建立在官方固件之上，而且由一套“出了错就构建不出镜像”的工具链把关。

[English](README.md) · 文档：[中文](docs/zh-CN/) · [English](docs/en/) · [给 AI Agent 的工作说明](AGENTS.zh-CN.md)

## 这是什么

MiniLab 3 是一台 25 键的 USB MIDI 控制器，带 8 个打击垫和 8 个无限旋转编码器，主控是 STM32G0B0（Cortex-M0+）。官方固件的打击垫只有一个“和弦”模式，能做的也就这么多。本仓库是逆向它的成果：

* **往固件里加代码的办法**：几百行 Thumb 汇编，链接到官方应用后面的空闲 flash，在官方固件处理旋钮、按键、打击垫、Shift+垫、琴键、和弦装载这六处挂钩。官方代码其它地方一个字节不动，bootloader 永不触碰。
* **在上机之前就知道它是对的**：单一真源的布局模块、2537 项静态核对、在模拟器里跑最终镜像并与 Python 模型比对 12799 项结果、104 条人为埋错的变异测试（必须全部拦住）。
* **刷入的办法**：用 Python + libusb 直接走 bootloader 自己的 USB DFU 协议。
* **设备上的黑匣子**：每次故障都记下确切地址，复位后通过 MIDI 消息报出来；回读记录能证明设备执行的确实是你刷进去的镜像。
* **地图**：flash 布局、镜像头、bootloader 检查什么、RAM 状态对象、事件流向、SysEx 参数协议，以及每一个花过一整天的坑——都写下来了。

参考功能把以上全部串成能用的代码：

| | Dual（在用户程序 1 里） |
|---|---|
| 垫 1–7 | 当前调上的顺阶和弦（13 种和弦类型、2–5 个音、三种转位） |
| 垫 8 | 垫 1 的和弦高八度 |
| 琴键 | 单音 |
| 旋钮 1 | 移调 |
| 旋钮 2 / 主编码器 | 和弦类型 |
| 旋钮 3 / 4 | 转位 / 每个和弦的音数 |
| 旋钮 5 / 6 | 垫八度 / 键盘八度 |
| 旋钮 7 | 调式：Type、Ionian、Dorian、Phrygian、Lydian、Mixolydian、Aeolian、Locrian（同主音） |
| 旋钮 8 | 垫的力度 |
| 屏幕 | 每次改动都有两行弹窗 |

## 快速开始

```bash
git clone https://github.com/JoonSumisu/minilab3-firmware-toolkit.git
cd minilab3-firmware-toolkit
python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt

# 1. 官方固件（请自行到 Arturia 支持页面下载 “Firmware 1.2.0”）
python3 tools/extract_fw.py ~/Downloads/minilab-3_Firmware_Update_1.2.0.mnl3

# 2. 构建：必须过全部闸门（约 5 分钟）  ->  build/fw1_dual.bin + .verified
python3 tools/build.py

# 3. 刷入（MiniLab 3 已插好、运行着官方应用）——刷完拔插一次 USB
python3 tools/flash.py build/fw1_dual.bin --extended --check
python3 tools/flash.py build/fw1_dual.bin --extended

# 4. 看设备在说什么
python3 tools/mididump.py
```

这个功能住在**用户程序 1** 里（Shift + 垫 3 在 Arturia → DAW → 用户程序 1 之间循环）。如果你的 MiniLab 3 还没有用户程序，先用 Arturia 的 MIDI Control Center 往设备里存一个。
分步说明和退回官方固件的办法：[入门](docs/zh-CN/getting-started.md) · [Getting started](docs/en/getting-started.md)。

需要 Python 3.9+、GNU Arm 工具链（`brew install arm-none-eabi-gcc` / `apt install binutils-arm-none-eabi`）和 libusb（`brew install libusb` / `apt install libusb-1.0-0`）。

## 工作原理

```
        tools/ml3x_layout.py            所有共享的数字，只写一次
          |  生成 build/gen/*.inc        （每个常量带一道汇编期守卫）
          v
src/ml3x_chordsel.S ─┐
src/ml3x_dual.S      ├─ as、ld、objcopy ──> 6 KB 的 Thumb 代码和数据，放在 0x0803717C（空闲 flash）
src/ml3x_diag.S     ─┘
          |
          v
tools/build_patch.py   官方镜像 + 9 处 4 字节补丁 + 扩展区；修镜像头校验
          |
          v
闸门 2  tools/verify.py    2537 项静态核对：从最终字节里解码每个钩子、原字节守卫、
                           每个字面量和跳转目标都在允许范围、调用后不读被冲掉的寄存器、栈槽对账、
                           用 Python 重算和弦规则、对源码的强控制
闸门 3  tools/emu.py       最终镜像在 Unicorn（Cortex-M0 模型）里跑：透传路径与原厂运行结果
                           完全一致（寄存器、栈、整个 RAM）；模式行为与模型比对
闸门 4  .verified 戳（镜像和每个源文件的 sha256）——没有它，flash.py 拒刷
          |
          v
tools/flash.py   应用 --0xF2--> bootloader --> 64 字节块 --> 接受 --0xF3--> 应用
```

这一切都不需要固件源码、调试器或编程器：零售机的调试口是关着的，bootloader 有读保护，但它接受一个头校验修好的镜像通过 USB 刷入。

## 仓库结构

```
AGENTS.md  AGENTS.zh-CN.md     在这里怎么干活（给 AI Agent：规则、流程、完成标准）
README.md  README.zh-CN.md
src/                          扩展代码：ml3x_chordsel.S、ml3x_dual.S、ml3x_diag.S、ml3x.ld
tools/
  ml3x_layout.py              单一真源（布局、钩子位置、记录格式、旋钮字段）
  build.py  build_patch.py  fixhdr.py  ml3x_stamp.py       构建 + 闸门 + 戳
  verify.py  emu.py  mutate.py  ml3record.py               静态核对、模拟器、变异测试、记录解码
  extract_fw.py  flash.py  dfu.py  mididump.py  p42.py     固件、刷机、监听、SysEx
  disasm.py  faultdecode.py  stock_functions.csv  litscan.json   读原厂代码
docs/en/  docs/zh-CN/         内部结构、协议、规则与坑、Dual 参考、入门、教程
firmware/                     你自己提供的官方固件（不进仓库）
build/                        镜像、戳、生成的头文件（不进仓库）
```

## 文档

| | 中文 | English |
|---|---|---|
| 入门、刷机、救援 | [入门](docs/zh-CN/getting-started.md) | [Getting started](docs/en/getting-started.md) |
| flash 布局、镜像头、RAM、事件流、钩子 | [设备内部结构](docs/zh-CN/internals.md) | [Inside the MiniLab 3](docs/en/internals.md) |
| bootloader DFU、SysEx（“P42”）、扩展发出什么 | [协议](docs/zh-CN/protocols.md) | [Protocols](docs/en/protocols.md) |
| 规则、坑、走不通的路 | [规则与坑](docs/zh-CN/pitfalls.md) | [Rules and pitfalls](docs/en/pitfalls.md) |
| 参考功能 | [Dual 参考实现](docs/zh-CN/reference-dual.md) | [Dual Keyboard](docs/en/reference-dual.md) |
| 给旋钮加一个功能，分步 | [教程](docs/zh-CN/tutorial-adding-a-feature.md) | [Tutorial](docs/en/tutorial-adding-a-feature.md) |
| 和 AI Agent 一起在这个仓库里工作 | [AGENTS.zh-CN.md](AGENTS.zh-CN.md) | [AGENTS.md](AGENTS.md) |

## 现状

* **真机上验证过的**：参考代码在一台固件 1.2.0 的 MiniLab 3 上经历了十六个开发版本——垫、旋钮、弹窗、标记、黑匣子。关于这台机器有两件已知的事：刷完后的第一次启动会卡住，直到拔插一次 USB；加长镜像每次都被 bootloader 接受。
* **还没上真机的**：本仓库构建的镜像保持官方 USB 身份；它和最后一个开发版镜像只差 8 个字节，代码完全相同。它通过了全部闸门。请把你机器上的表现反馈回来。
* **平台**：开发环境是 macOS（Apple Silicon）。工具没有任何 macOS 专有的东西；Linux 预期可用、未试过；Windows 未试过。
* **固件版本**：仅 1.2.0（fw1 build 1466，按 sha256 校验）。

## 安全

bootloader 永远不会被写，退路永远存在：按住 **Shift + Hold** 插入 USB 线，无论应用区里是什么，bootloader 都会启动，然后 `python3 tools/flash.py firmware/fw1_official.bin`。保证这一点的规则在[规则与坑 A 部分](docs/zh-CN/pitfalls.md)。尽管如此：这写入的是 Arturia 没有签名的固件；设备是你的，决定也是你的。

## 参与

适合照着参考功能的套路做的点子：更多和弦类型、Latch、自制的琶音器、力度曲线、别的音阶、用户程序 2 上的第二种模式。请先读 [AGENTS.zh-CN.md](AGENTS.zh-CN.md)——它是写给 AI Agent 的，对人同样适用。文档用中英文双语维护，请两边一起改。

## 致谢

本工作站在社区此前对这台控制器、以及对其它 Arturia 乐器所做工作的肩膀上：

* [matttturnbull/minilab3](https://github.com/matttturnbull/minilab3) —— “Resources and hacks for Arturia MiniLab 3 MIDI controller”：这台设备上更早的项目（Ableton Live 控制面板）。
* [gbryant/microfreak-emu](https://github.com/gbryant/microfreak-emu) 及其姊妹仓库 `microfreak-tools` —— 对 Arturia MicroFreak 固件和 bootloader 的研究，其中 `peek` 命令能从乐器里读出 bootloader：和分析这台设备的 bootloader 时用的读出办法是同一个思路。

构建在 Capstone、Unicorn、GNU Arm 工具链、libusb 和 python-rtmidi 之上。

## 免责声明与许可

与 Arturia 无关联，未获其认可或支持。“Arturia”和“MiniLab”是 Arturia 的商标。Arturia 的固件版权归 Arturia，不在本仓库里；你需要自行从 Arturia 获取。

本仓库的代码和文档采用 MIT 许可证（见 [LICENSE](LICENSE)）。

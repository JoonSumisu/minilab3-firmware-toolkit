# 入门

从克隆到一台垫子弹和弦的 MiniLab 3，十分钟。[English](../en/getting-started.md)

## 需要什么

* **一台固件为 1.2.0 的 MiniLab 3。** 本仓库的每个官方地址都属于这个版本（fw1 build 1466）。`tools/extract_fw.py` 按 sha256 校验。
* **Python 3.9 或更新**（开发用的是 3.15），并在虚拟环境里装好 `requirements.txt`。
* **GNU Arm 工具链**（`arm-none-eabi-as`、`-ld`、`-objcopy`、`-nm`）：macOS `brew install arm-none-eabi-gcc`，Debian / Ubuntu `apt install binutils-arm-none-eabi`。不在 PATH 上时，把 `$ML3X_TOOLCHAIN` 指向含有 `bin/` 的目录。
* **libusb 1.0**（刷机用）：macOS `brew install libusb`，Debian / Ubuntu `apt install libusb-1.0-0`。

在 macOS（Apple Silicon）上测过。工具没有任何 macOS 专有的东西；Linux 应该可用，但没有试过。Windows 上 bootloader 需要一个 libusb 兼容的驱动（WinUSB）——没有试过。

## 1. 拿到官方固件

从 Arturia 的支持页面（<https://www.arturia.com/support/downloads-manuals/product/minilab-3>）下载 MiniLab 3 的 **Firmware 1.2.0**，解包：

```bash
python3 tools/extract_fw.py ~/Downloads/minilab-3_Firmware_Update_1.2.0.mnl3
```

它写出 `firmware/fw1_official.bin`，并且拒绝任何不是 fw1 build 1466 的东西。固件是 Arturia 的；它留在你的磁盘上，永远不进仓库（`firmware/` 在 `.gitignore` 里）。

## 2. 构建

```bash
python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt
python3 tools/build.py
```

大约五分钟（模拟器是大头）。通过的运行以这两行结束：

```
== all gates passed: fw1_dual.bin (197184 B) sha256 8e59f3e2042fe477a8daac7b9476c831942adf8dbd319d4de0216f8777214b0e
   stamp fw1_dual.bin.verified
```

并留下 `build/fw1_dual.bin` 和它的戳。构建输出中英混排；要看的是退出码（0）和最后那一行。闸门不过会打印 `!! gate failed ...`，以非零退出，并且**不**留下任何镜像。

## 3. 刷入（你的决定）

插上 MiniLab 3（它应当运行着官方应用）。先离线检查，再刷：

```bash
python3 tools/flash.py build/fw1_dual.bin --extended --check    # 只做离线检查：头、长度、戳
python3 tools/flash.py build/fw1_dual.bin --extended            # 刷
```

镜像比官方固件长，所以需要 `--extended`。bootloader 在开发用的那台机器上接受它；哪些在真机上试过、哪些没有，见[参考功能里的现状](reference-dual.md)。

你会看到：`application running -> bootloader (0xF2)`、块数往上数（约 36 秒）、`ACCEPTED (bStatus=0)`、`the application is running again`。**然后拔插一次 USB 线**：在开发机上，下载后的第一次启动会旋钮和屏幕全死，直到拔插。

## 4. 一个用来安家的用户程序

设备处在**用户程序 1** 时模式开启。如果你的 MiniLab 3 还没有用户程序，做一个：在 Arturia 的 **MIDI Control Center** 里，把任意一个 MiniLab 3 模板存进设备的用户存储。（也可以用 SysEx 做——见[协议](protocols.md)第 3 节——但那里写之前先读。）然后在设备上用 **Shift + 垫 3** 切过去：Arturia → DAW → 用户程序 1。

## 5. 弹

垫 1–7 弹当前调上的和弦，垫 8 是第一个和弦高八度，琴键弹单音。转一个旋钮，屏幕上显示它的名字和值：移调、和弦类型、转位、音数、垫八度、键盘八度、调式、力度。主编码器换和弦类型。完整的表在[参考功能](reference-dual.md)里。

## 6. 看着它

```bash
python3 tools/mididump.py
```

打印每个标记（`标记值 S +3: ...` = 调式 3），并解码黑匣子的记录：`活着` = 自上电以来没有故障；万一有过故障，是一条带确切地址的故障记录；还有回读记录，证明设备执行的就是你刷进去的镜像（`回读 == 镜像`）。

## 退回官方固件，以及脱困

```bash
python3 tools/flash.py firmware/fw1_official.bin       # 官方长度：不用 --extended，不需要戳
```

然后拔插一次。如果设备完全不见踪影：拔掉，按住 **Shift + Hold**，插上——无论应用区里是什么，bootloader 都会启动——然后刷官方镜像。

| 现象 | 含义 | 怎么办 |
|---|---|---|
| 刷完之后：旋钮、琴键、屏幕全死 | 已知的首次启动卡死 | 拔插一次 |
| `!! no MiniLab 3 found (1C75:020B)` | 没插，或者应用起不来 | Shift + Hold 插线；刷官方固件 |
| `REJECTED (bStatus=10)` | bootloader 拒绝了镜像 | 刷官方固件；如果是本仓库的构建，带上构建输出提 issue |
| `!! the extended image did not pass the gates` | 没有戳，或者戳过期了 | 重新构建；不要用 `--unverified` |
| 垫发的是官方音符，没有弹窗 | 不在用户程序 1 里 | Shift + 垫 3 |

## 改成你自己的

参考功能就是用来改的。[教程](tutorial-adding-a-feature.md)一步一步给旋钮加一个功能（旋钮 7 的调式，按它真实的经过写）；[AGENTS.zh-CN.md](../../AGENTS.zh-CN.md) 告诉 AI Agent 怎么在这个仓库里工作。

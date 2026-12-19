# 协议：bootloader（DFU）与 MIDI SysEx（“P42”）

[English](../en/protocols.md)

## 1. USB 身份

| 状态 | VID:PID | 怎么区分 |
|---|---|---|
| 官方应用在运行 | `1C75:020B` | 多个接口；MIDI 端口名为 “Minilab3 MIDI”、“Minilab3 DIN THRU”、“Minilab3 MCU/HUI”、“Minilab3 ALV” |
| bootloader（DFU）在运行 | `1C75:020B` | 只有一个接口，类 `0xFE`，带 DFU 功能描述符（测试机上 wTransferSize = 64） |

两者 VID:PID 相同，工具靠接口区分（`tools/dfu.py` 的 `dfu.mode()`）。

**无论应用变成什么样都能启动 bootloader：** 拔掉 USB，按住 **Shift + Hold**，插上。bootloader 会停在 DFU，直到一个镜像被接受并让它启动。这就是救援路径：坏镜像能让应用起不来，但动不了 bootloader。

## 2. 下载（`tools/flash.py` 做的事）

所有请求都发到接口 0：类请求，`bmRequestType` 为 `0x21`（主机到设备）/ `0xA1`（设备到主机）。流程和 Arturia 的 MIDI Control Center 用的一样。

| 请求 | 值 | 含义 |
|---|---|---|
| 0xF2 | -- | 应用：软复位进入 bootloader |
| 0xF3 | -- | bootloader：启动应用 |
| 0xF4 | wValue = 镜像号（0） | bootloader：开始一个镜像 |
| 1 `DFU_DNLOAD` | wValue = 块号，数据 = 块 | 镜像的一块（头在最前） |
| 3 `DFU_GETSTATUS` | -- | 6 字节：bStatus、bwPollTimeout（3 字节，微秒）、bState、iString |
| 4 `DFU_CLRSTATUS` | -- | 离开 dfuERROR |

```
等 dfuIDLE（bState 2；dfuERROR -> DFU_CLRSTATUS）
0xF4
对每一个 wTransferSize 字节的块：
    DFU_DNLOAD(块号, 数据)
    DFU_GETSTATUS；只要 bState == dfuDNBUSY (4) 就等 bwPollTimeout 后再问
DFU_DNLOAD(块号 = 总块数, 无数据)                       <- 文件结束
DFU_GETSTATUS，直到 manifest 阶段结束（状态 3、5..9 -> 等）
最后一个应答 = (bStatus, bwPollTimeout, bState, iString)
```

* **bStatus 0 或 2：** 接受。bootloader 留在 DFU；`0xF3` 启动应用。
* **bStatus 10：** 拒绝（检查什么见[内部结构](internals.md)第 3 节）。bootloader 不记仇：不用拔插，下一次下载照常。
* **完全没有最后的应答：** bootloader 卡住了。拔插；flash 没有被动过。

197 KB 的镜像大约 36 秒。bootloader 写之前先擦最后一个 flash 页（带“镜像有效”标记的那页），所以中途断掉的下载会留下一个没有有效标记的设备——这正是 Shift + Hold 启动的用武之地。

**不要发 bootloader 的其它厂商请求（3 和 4：设地址 / 回读）。** 它们只在尝试读出 bootloader 时用过，而且对所有有意义的地址都拒绝。这里没有东西需要它们。

**每次刷完：拔插一次 USB。** 在开发用的机器上，下载后的第一次启动会出现旋钮和屏幕全死、主循环仍在跑的情况；每次拔插都解决。原因不明（怀疑是 bootloader 直接跳进应用而不是复位芯片）。`tools/flash.py` 会打印这条提醒。

## 3. MIDI：SysEx 参数协议（“P42”）

在 “Minilab3 MIDI” 端口上，应用接受这样的系统专有消息：

```
F0 00 20 6B 7F 42 <payload> F7
```

`tools/p42.py` 负责收发。`payload[0]` 是消息类型；官方分发函数（`FUN_08012064`）对它有一张跳转表：

| 类型 | 含义 |
|---|---|
| `0x20` | 读参数 / 选程序 |
| `0x21` | 写参数（立即存进设备；断电保留） |
| `0x04` | 模板命令（带名字保存模板、应用） |
| `0x03` | 读字符串 |
| `0x07` | **恢复出厂设置——永远不要发** |

在一台机器（fw 1.2.0）上用过并验证过的帧：

| payload | 效果 |
|---|---|
| `20 <page> <bank> <index> 00` | 读：应答 `0x20000F14 + 2*(index + 128*bank)` 处 16 位值的低字节 |
| `21 <page> 40 <c> <r> <value>` | 写一个参数（控制 `c`、寄存器 `r`） |
| `20 03 40 00 00` | 选用户程序 1（`20 01..` Arturia、`20 02..` DAW、`20 04..` 用户程序 2） |
| `04 00 20 3F <name> 00` | 用名字 `<name>` 把模板存进当前用户程序 |
| `21 08 40 <idx> 00 00` | 让用户程序 (idx − 0x11 + 1) 存在（页 08 的标志位；程序存在时它为 0） |
| `05 ..` | 无操作 |

会咬人的地方（都是实际遇到的）：

* **写入永远落在同一个用户程序槽里**，不管屏幕显示的是哪个程序（页 `03` = 用户程序 1，页 `04` = 用户程序 2）。先选程序，再写，再保存。
* **名字不能重复。** 两个同名程序会让程序循环出错。
* **用 MIDI 切程序后，屏幕上的程序名不刷新。**
* **不存在的用户程序会被跳过**（Shift + 垫 3 的循环）。
* P42 读回来的值并不总是旋钮正在作用的那份；拿不准时看设备实际发出什么。

## 4. 扩展发出什么

参考扩展在 “Minilab3 MIDI” 端口上用 **通道 16** 的 CC 消息上报（状态字节 `0xBF`）：

* **标记**（每个两条 CC）：CC 号 `0x40` 是字母，`0x41` 是值。

  | 字母 | 含义 | 值 |
  |---|---|---|
  | `D` | Dual 开 / 关 | 1 / 0 |
  | `P` | 垫八度 | 八度 + 4 |
  | `C` | 和弦类型 | 1..13 |
  | `I` | 转位 | 0..2 |
  | `N` | 每个和弦的音数 | 2..5 |
  | `K` | 键盘八度 | 八度 + 4 |
  | `T` | 移调 | 半音数 + 12 |
  | `V` | 垫力度 | 1..127 |
  | `S` | 调式 | 0..7 |

* **黑匣子记录：** 51 个 7 位符号，CC 号 `0x40 + 序号`，值 = 符号，每次报告 12 个；见[内部结构](internals.md)第 8 节和 `src/ml3x_diag.S` 的文件头。

官方固件也在通道 16 上发自己的 CC：旋钮 1 的绝对值，CC `0x4A`（5..47），一次一条。它落在记录范围内（`0x40..0x72`），所以 `tools/mididump.py` 会丢弃那些既不是一串的开头、前面 15 ms 内又没有黑匣子 CC 的通道 16 消息。

# 教程：给旋钮加一个功能

这是旋钮 7 变成调式开关的经过，按它真实发生的过程写下来。它是对参考功能最小的一次完整改动：一个要存的字段、一个旋钮处理分支、一个弹窗、一个标记、一个对和弦的影响，以及每一道闸门都要跟着学会。旋钮能做的任何事，都可以照这个套路来。

[English](../en/tutorial-adding-a-feature.md)

## 契约

构建是一条闸门链。一次改动要等下面这些**全部**达成一致才算完成：

| 步骤 | 位置 | 它必须学会什么 |
|---|---|---|
| 1 | `tools/ml3x_layout.py` | 功能需要的数字和表 |
| 2 | `src/ml3x_dual.S`（和弦规则变了还要 `ml3x_chordsel.S`） | 代码 |
| 3 | `tools/verify.py` | 钉死的东西：调用次数、数据表、只读数据的顺序、Python 模型 |
| 4 | `tools/emu.py` | 测试：新行为，与模型对比 |
| 5 | `tools/ml3record.py` | 新标记的名字（给监听器） |
| 6 | `tools/mutate.py` | 各种写错的办法，每一种都要被拦；`GOOD` = 新镜像的 sha256 |

两个步骤里都要用的数字属于布局模块，别处都不行。汇编器和核对器见到裸数字就停。

## 第 1 步：布局

打开 `tools/ml3x_layout.py`。旋钮的状态存在一个字节 `PACK`（`ST+9`）里，按字段拆开。调式占 bit 4-6：

```python
MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x70, 8     # PACK bits 4-6 = 调式 0..7
MODE_SCALE_W = 8                                 # 音阶表每项的字节数
MODES = [                                        # (名字, 音阶: 相对主音的半音数)
    (b'Type',      (0, 2, 4, 5, 7, 9, 11)),      # 0: 保持和弦类型自己的音阶
    (b'Ionian',    (0, 2, 4, 5, 7, 9, 11)),
    (b'Dorian',    (0, 2, 3, 5, 7, 9, 10)),
    ...
]
MODE_NAMES = [n for n, _sc in MODES]
MODE_NAME_LEN = 1 + max(len(n) for n in MODE_NAMES)
PACK_MASK = INV_MASK | CNT_FIELD | MODE_FIELD    # PACK 里已定义的位
```

然后是三件容易忘的事：

* **`check()`** —— 加上不变量（`MODE_FIELD == (MODE_N - 1) << MODE_SHIFT`、调式 1 是大调、调式 6 是小调、每条音阶是 7 个上行的音级）。`check()` 是闸门 1，在汇编任何东西之前运行。
* **`ASM`** —— 把汇编代码可以按名字使用的常量导出（`MODE_SHIFT`、`MODE_FIELD`、`MODE_N`、`MODE_SCALE_W`、`MODE_NAME_LEN`）。生成的 `ml3x_defs.inc` 给每一个都带一道守卫，而核对器检查**每个**导出的名字都在某处被用到：导出你用到的，用到你导出的。
* **表以字节形式给出** —— `mode_scales_bytes()` 和 `mode_names_bytes()` 说明镜像里必须是什么。`emit_names()` 把名字写进 `ml3x_names.inc`；核对器拿镜像和这些函数比，而不是和一份表的副本比。

把弹窗的第一行加进 `POPUP_STRINGS`（`'str_mode': b'Scale Mode\x00'`），把弹窗加进 `KNOB_POPUPS`；把标记字母加进 `MARKERS`（`'S': 0x53`）。

## 第 2 步：代码

在 `src/ml3x_dual.S` 里，`ml3x_enc_knobs` 中的旋钮分发把旋钮 7 送去它的处理分支。这个分支是个蹦床，因为真正的处理分支对短 `beq` 来说太远了（代码装不进一页）：

```asm
    cmp     r6, #7
    beq     ml3x_k_str1              /* knob 7 (mode): a trampoline, like knob 1's */
...
ml3x_k_str1:
    b       ml3x_k_mode
```

处理分支沿用其它七个的形状：

```asm
ml3x_k_mode:                            /* r4 = ±1 (步), r5 = ST */
    mov     r0, r5
    bl      ml3x_alloff                 /* 正在响的和弦还在旧音阶上: 关掉 */
    mov     r0, r4
    movs    r1, #MODE_SHIFT
    movs    r2, #MODE_N
    movs    r3, #MODE_FIELD
    bl      ml3x_field                  /* -> r0 = 字段的新值 0..MODE_N-1 (冲掉 r1-r3) */
    adds    r1, r0, #0                 /* 标记的值 = 调式 */
    movs    r3, #MODE_NAME_LEN
    muls    r0, r3                     /* 每个调式一项定长 */
    mov     r2, r0
    ldr     r3, =ml3x_mode_names
    adds    r2, r3                     /* -> 名字 = 第 2 行 */
    movs    r0, #MARK_S
    ldr     r6, =str_mode              /* 第 1 行 */
    b       ml3x_kshow                  /* 标记, 然后弹窗和它 2 秒的保持窗口 */
```

你会用到的辅助函数（都在 `ml3x_dual.S`，各自所在处有说明）：

| 辅助函数 | 输入 | 输出 |
|---|---|---|
| `ml3x_field` | `r0` = 步 ±1、`r1` = 移位数、`r2` = 值的个数、`r3` = 掩码 | `r0` = 字段的新值（环绕） |
| `ml3x_clamp` | `r0` = 值、`r1` = 最小、`r2` = 最大 | `r0` |
| `ml3x_num` | `r0` = 带符号的数 | `r0` = 它的十进制文字（第 2 行用） |
| `ml3x_kshow` | `r0` = 标记字母、`r1` = 标记值、`r2` = 第 2 行、`r6` = 第 1 行、`r5` = ST | 发标记、弹窗、打开保持窗口 |
| `ml3x_alloff` | `r0` = ST | 把正在响的和弦全部关掉 |

对和弦的影响，是 `ml3x_chord` 选音阶时的一次查表：

```asm
    str     r3, [sp, #12]              /* scale */
    ldr     r1, =PACK
    ldrb    r0, [r1]
    lsrs    r0, #MODE_SHIFT
    beq     3f                          /* 调式 0: 保持和弦类型自己的音阶 */
    movs    r1, #MODE_SCALE_W
    muls    r0, r1
    ldr     r3, =ml3x_mode_scales
    adds    r3, r3, r0
    str     r3, [sp, #12]
3:
```

只读数据放在 `ml3x_dual.S` 的数据 section 里，链接器按这个顺序摆放（核对器检查顺序）：

```asm
    .p2align 2
    .global ml3x_mode_scales
ml3x_mode_scales:                       /* MODE_N 项: 7 个音级 + 八度 */
    .byte 0, 2, 4, 5, 7, 9, 11, 12
    ...
str_mode:   .asciz "Scale Mode"
    .include "ml3x_names.inc"           /* 和弦类型名, 然后是调式名 */
```

## 第 3 步：核对器

`tools/verify.py` 有 2,500 项检查，其中许多是对确切计数的钉死。搜一个相邻函数的名字就能找到它的钉死项；调式需要这些：

* `DATA_NAMES` —— 加上 `ml3x_mode_scales` 和 `ml3x_mode_names`（地址来自链接器）。
* 期望的只读数据：`MODETAB = L.mode_scales_bytes()`、`MODE_NAMES = L.mode_names_bytes()`，放在顺序里各自的位置；调式名紧跟在和弦类型名后面。
* `calls(fn)` —— 一个模块里 `bl fn` 源码行的数目。新加一个 `bl ml3x_alloff` 让它变成 4；新加一个 `bl ml3x_field` 让它变成 3。这个计数是钉死的：模拟器的桩和核对器的栈槽对账都是为恰好这些调用点写的。
* Python 模型：`chord_model(..., mode=0)` 用 `L.MODES[mode][1]` 构造它的音阶。
* 顺序检查：“旋钮处理分支先把和弦关掉”、“调式 0 保持类型的音阶”。

然后构建。第一轮多半会栽在某一条你不知道它被钉死的检查上；读那行 `[FAIL]`，它说了要什么。

## 第 4 步：模拟器

`tools/emu.py` 运行最终镜像。为调式做的事：

* `pack = lambda inv=0, cnt=L.CNT0, mode=0: ... | ((mode & 7) << L.MODE_SHIFT)` —— 测试用来设置状态。
* 一个行为测试：旋钮 7 右转，从 0..6 得到 1..7，再环绕回 0；从 0 左转得到 7；标记是 `S` 带调式号；弹窗显示名字；正在响的垫被关掉。
* 七个垫 × 八种调式全部对照 `chord_model` —— 这一条抓到过一个写错的期望：Aeolian 的第二个和弦是减和弦（C 调里的 D°），模型里也是。
* 随机测试加上了调式这一维。

## 第 5 步：监听器

`tools/ml3record.py` 里的 `MARKERS` 给新字母起名（`'S': 'scale mode'`）；如果值是带偏移存的（八度存成值 + 4），再改 `tools/mididump.py` 里的 `MARK_BIAS`。核对器会导入监听器的模块，确保它和布局一致。

## 第 6 步：变异与哈希

`tools/mutate.py` 以数据的形式保存着每一种不能存活的“手滑”。为调式加了十三条，例如：

```python
('汇编: 调式: 换调式前不把响着的和弦关掉 (旧调的和弦一直响)', D, 'ml3x_k_mode:\n    mov     r0, r5\n    bl      ml3x_alloff\n', 'ml3x_k_mode:\n'),
('布局: 调式: Dorian 的第 7 级写还原 (11 而不是 10)', L, "(b'Dorian',     (0, 2, 3, 5, 7, 9, 10))", "(b'Dorian',     (0, 2, 3, 5, 7, 9, 11))"),
('布局: 调式: 字段掩码漏了最高位 (档 4..7 取不到)', L, 'MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x70, 8', 'MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x30, 8'),
```

每一项是（名字、文件、原文、变异后的文本）；原文必须恰好出现一次。`python3 tools/mutate.py --check` 不构建就能告诉你结果。然后重新构建，把镜像的 sha256 抄进 `GOOD`，在你有半小时不碰源码的时候运行 `python3 tools/mutate.py`。通过的运行以 `没拦住: 0 / <条数>` 收尾，并且 sha256 和之前一样。

## 然后是设备

闸门不是设备。刷之前先问，刷的时候带 `--extended`，刷完拔插，用 `tools/mididump.py` 监听，然后转那个旋钮。调式功能在一分钟之内显示出来的：标记 1..7 逐档递进并环绕回 0，没有故障记录。

## 更大的步子

* **`PACK` 之外的另一个要存的值：** 状态块 96 字节，已经满了。布局里的 `ST_USED` 和 `ST_SPAN` 描述它；核对器检查黑匣子紧跟在它后面。
* **一个新的官方地址：** 先读官方代码（`python3 tools/disasm.py <地址>`），把你读出它的那些字节钉在布局里（`STOCK`、`STOCK_WORDS`、`STOCK_TABLES`），让核对器和官方镜像比对。没有这样的钉死，绝不把官方地址写进 `.S` 文件。
* **一个新的钩子：** 在布局里把位置加进 `SITES`、被替换的指令加进 `PROLOGUE` / 栈槽加进 `STOCK_FRAME_SLOTS`，在核对器里把那一行加进 `HOOKS`；函数体用 prologue 之后一条 `bl` 的形式写；在模拟器的 A 部分加上透传路径的比对。现有的六个钩子就是样板；[内部结构](internals.md)第 5 节解释这个形式。
* **更多空间：** `0x0803717C..0x080389DB` 已用；`0x08039000` 是当前的链接上限，`0x0803B800` 是硬上限。链接脚本只固定两个起始地址，构建会把它们和布局比对；要继续增长，把布局里的 `PAGE_END` 连同它在 `check()` 里的不变量一起提高。

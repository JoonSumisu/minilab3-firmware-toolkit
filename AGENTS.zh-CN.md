# AGENTS.zh-CN.md

给 AI Agent 的说明（也适用于像 Agent 一样编辑这个仓库的人）。请先读这个文件；它刻意写得很短，细节在它指向的文档里。

[English](AGENTS.md)

## 这个仓库是什么

一套工具链，在没有源码的情况下给 Arturia MiniLab 3 的固件加功能：我们的 Thumb 汇编链接到官方应用后面的空闲 flash，官方镜像被加上九处 4 字节补丁，闸门（静态核对器、Cortex-M0 模拟器、变异测试）不让错误的镜像存在。一个参考功能——Dual，垫弹和弦——示范了做法。

官方固件不在这个仓库里，也永远不能放进来。用户用 `tools/extract_fw.py` 从 Arturia 的更新包里取出 `firmware/fw1_official.bin`。

## 按这个顺序读

1. `docs/zh-CN/internals.md` —— 设备：flash 布局、镜像头、RAM、事件从哪里经过、钩子形式。
2. `docs/zh-CN/pitfalls.md` —— A 部分是规则，对你有约束力；B 部分解释代码为什么长这样；C 部分列出已关闭的路线（不要重开）。
3. `docs/zh-CN/reference-dual.md`，然后是 `src/` 里每个文件顶部的注释——文件头才是真正的设计文档。
4. `docs/zh-CN/tutorial-adding-a-feature.md` —— 一次完整的改动，一步一步。
5. `tools/ml3x_layout.py` —— 每一个共享数字的唯一来源。

英文版文档在 `docs/en/`。

## 没有商量余地的规则

* **单一真源。** 两个文件共用的数字放在 `tools/ml3x_layout.py`。`.S` 文件里不许有裸的布局数字，不许用 `.equ` 盖掉布局常量，不许手改头文件（`build/gen/*.inc` 是生成的）。永不绕过闸门（`--unverified`、改戳、删检查）。
* **bootloader 区（`< 0x08008800`）永远不写。镜像永远不到 `0x0803B800`。**
* **我们的代码只在线程上下文里跑。** 我们加的东西不从终端或异常处理函数里发 MIDI、不碰官方状态。SysTick 和 PendSV 两条路线试过并已删除（规则与坑 B3）。
* **钩子形式：** 官方 prologue 之后的一条 `bl`，绝不用盖住入口的 `b.w`（规则与坑 B1）。
* **每个官方地址都钉死** 在布局里，连同读出它的那些字节；核对器和官方镜像比对。没有钉死的官方地址就是错误。
* **一次改动只有等每道闸门都学会了它才算完成**（核对器的钉死项、模拟器测试、变异条目、监听器的标记名），而且全部通过。见“完成标准”。
* **除非用户在当前对话里明说，否则永不刷机。** 之前说过的“刷吧”不延用到下一个镜像。
* **永不提交固件、镜像、戳或 `build/`。**

## 环境

* Python 加 `requirements.txt`（capstone、unicorn、rtmidi）装在同一个虚拟环境里；所有工具都用那个解释器运行。`tools/build.py` 用 `sys.executable` 启动模拟器，所以要用 venv 的 Python 构建。
* GNU Arm 工具链在 PATH 上（`arm-none-eabi-as` ……）或者 `$ML3X_TOOLCHAIN=<含 bin/ 的目录>`。
* `firmware/fw1_official.bin` 必须存在（`python3 tools/extract_fw.py <file.mnl3>`）。
* 只有 `tools/ml3x_paths.py` 知道路径。仓库可以克隆到任何地方。

## 命令

```bash
python3 tools/build.py                 # 闸门 1-4；约 5 分钟；写出 build/fw1_dual.bin + .verified
python3 tools/build.py mymod           # 同样的源码，换一个镜像名
python3 tools/verify.py                # 单独跑闸门 2（需要已构建的镜像）
python3 tools/emu.py                   # 单独跑闸门 3
python3 tools/mutate.py --check        # 变异表对源码的检查（几秒）
python3 tools/mutate.py                # 全部变异，约 30 分钟；期间源码不许碰
python3 tools/flash.py build/fw1_dual.bin --extended --check    # 离线
python3 tools/flash.py build/fw1_dual.bin --extended            # 刷机（先问）
python3 tools/mididump.py              # 监听：标记、黑匣子记录
python3 tools/p42.py read 08401300     # SysEx：读 / 发设备参数
python3 tools/disasm.py 0x080132EC     # 一个官方函数的清单
python3 tools/faultdecode.py 0803739A 080132F5   # 故障记录里的地址各在哪里
```

工具的输出中英混排。以退出码为准；以 `!!` 开头的行说明失败原因；模拟器的最后一行必须以 `0 处不一致` 结尾。

## 一次改动的流程

1. **先弄懂再动手。** 读你要挂钩或调用的官方代码（`tools/disasm.py`、`tools/stock_functions.csv`）。想清楚这个功能属于六个钩子位置中的哪一个。
2. **先改布局。** 在 `tools/ml3x_layout.py` 里加常量、表、`check()` 不变量和 `ASM` 导出。尽早汇编：`python3 tools/build.py` 对布局错误会很快失败。
3. **再写代码**，照着邻居的形式。每个调用边界上栈帧是 8 的倍数，调用之后不重写就不读 `r0-r3` / `r12`，字面量池保持在 1 KB 之内，远跳转用蹦床。
4. **教会核对器**：新的只读符号进 `DATA_NAMES`，每处新增或删除的调用更新 `calls(fn)` 计数，更新 Python 模型和顺序检查。逐行读每条 `[FAIL]`：它说了它要什么。
5. **教会模拟器**：给新功能写行为测试（输入状态，输出 MIDI / 弹窗 / 标记 / 灯 / 栈），与模型比对；如果对某个官方函数的调用方式变了，更新它的桩。
6. **教会监听器**：在 `tools/ml3record.py` 里给标记起名。
7. **变异**：每个新决定至少加一条“手滑”（错的移位、错的掩码、漏掉的调用、错的表项）。先 `--check`。重新构建，把镜像的 sha256 写进 `tools/mutate.py` 的 `GOOD`。
8. **构建到通过为止**，然后在可以放着源码不管的时候跑变异测试。
9. **刷之前先问。** 刷完之后：提醒用户拔插 USB，然后用 `tools/mididump.py` 监听，报告设备实际发出了什么。
10. **更新文档**，两种语言都更（见下）。

一次只改一处，每一步之后都跑构建；一批改动同时让三道闸门失败，比三次构建更费时间。

## 完成标准

- [ ] `python3 tools/build.py` 退出码 0，打印 `all gates passed` 和新的 sha256。
- [ ] 核对器的项数增加了（或者你能解释为什么没增加），没有删除或放松任何检查。
- [ ] 模拟器里有一个测试，在新代码被删掉时会失败。
- [ ] `python3 tools/mutate.py --check` 干净；变异运行以 `没拦住: 0 / N` 收尾，sha256 和之前一样。
- [ ] `docs/en/` 和 `docs/zh-CN/` 都描述了这次改动（或者 `src/` 里的文件头描述了，且文档仍然说的是实话）。
- [ ] 如果刷过：把设备上观察到的写下来——仅此而已。“通过闸门”和“在设备上能用”是两句不同的话。

## 文档

* 英文在 `docs/en/`，中文在 `docs/zh-CN/`，文件名相同，顶部互相链接。`README.md`（英文）和 `README.zh-CN.md` 是入口。
* 两个版本保持同步：改了一个就是改了两个。
* `src/` 里的文件头是文档的一部分。设计决定变了，文件头跟着变。
* 事实和假设分开写。如果只是从反汇编里读出来的，就这么说；如果是在设备上看到的，也这么说。永远不要把只有模拟器展示过的东西写成“已验证”。

## 会浪费你时间的事

* 在一种已知会死在设备上的*形式*上相信模拟器（用 `b.w` 钩入口、在终端上下文里发送）。模拟器测试的是逻辑，不是硅片。
* 一个源文件在一秒内被改了两次又回到同样大小：Python 沿用旧的字节码。`build.py` 会清 `__pycache__`；如果一处修改“没起作用”，删掉那个目录。
* 在 `tools/mutate.py` 运行时编辑、构建或刷机：那一刻源码正处于变异状态。先停掉运行（Ctrl-C），它会恢复源码。
* 在调试器里打开官方固件却期待有符号：没有。一切都是 `FUN_<地址>`；`tools/stock_functions.csv` 和 `tools/litscan.json` 才是地图。
* 凭记忆写垫、旋钮或灯的 id：它们连同证明它们的官方字节一起钉在布局里（`STOCK`、`STOCK_WORDS`、`STOCK_TABLES`）。
* 重开一条已关闭的路线（规则与坑 C）：SWD、DFU 回读、应用自写 flash。

#!/usr/bin/env python3
"""独立核对 cs9 加长镜像(不信任手填地址; cs2-cs4 = 同一套减去回读记录 / 黑匣子 / 弹窗版黑匣子; cs5 = 记录里还是 CFSR/BFAR
   两个字段; cs6 = 弹窗被拿掉 + 垫编号 0x1C.. + LED 置位函数点灯; cs7 = 弹窗回到 cs3 的内联写法, 旋钮 1 仍归原厂; cs8 = Shift+旋钮 1 全归我们
   + 和弦类型弹窗; cs9 = H1 挪到控制值枢纽 FUN_080132EC, 旋钮 1 按事件增量的符号, 主旋钮不按 Shift 也选和弦类型): 从最终镜像字节里解码
   ① 镜像头(长度/hdr[10]/hdr[63]/VID:PID/起止地址)、整块; 头部只有长度字段/hdr[10]/hdr[63] 变;
   ② 八处挂钩(cs1 两处 + H1 + H2/H3/H5 三个"原生 prologue 之后的 bl" + NMI/HardFault 向量): capstone 解码出的目标必须等于
      链接器符号表给的地址(表字 = 符号|1); v18 原字节、挂钩后紧接的原指令续体也要对得上;
   ③ 与底镜像 v18 的差异只能落在挂钩字节上; 扩展区 == ml3x.bin(页 110 尾: cs1 代码+数据, 双键盘代码(+池), 0xFF 空隙;
      页 111: 黑匣子代码(+池), 和弦发送代码 .text.ml3x_chord(+池), 回读地址表, 双键盘只读数据+弹窗字符串+和弦类型名称表), 其后全 0xFF,
      不越过页 112 (L.PAGE_END = 0x08039000);
   ④ 扩展区状态对象地址: 三个原生取数函数的原字节(公式来源) + 由公式推出的地址必须在允许集合内;
   ⑤ 扩展区引用扫描(capstone 逐条解码四个代码段, 字面量池按 ldr 目标跳过):
        每条 `ldr rX,[pc,#imm]` 的字面量只能是指定的固件代码地址(带 Thumb 位)/固件数据/常量/扩展区内地址;
        bl 目标必须是扩展区函数入口; blx/bx 的寄存器必须由紧前(无汇合)的 ldr 字面量装入(或 POINTERS 里指针的一次
        间访), 目标只能是允许的固件函数/续体; 每条 b 必须落在扩展区的一条指令首地址上;
   ⑥ 寄存器失效检查(三个模块): 调用之后 r1-r3/r12 视为被改写(原生函数按 AAPCS 只保 r4-r11), 同一条直线路径上
      再读这些寄存器必须先重写 —— 抓过 "点灯后把 r2 当力度" 那类错; 带调用的函数栈帧必须是 8 的倍数(H5 钩子在 20 B
      的原生 prologue 之后进入, sp ≡ 4, 它自己的帧必须是 4 mod 8); 栈槽对账从钩子入口起就带着原生 prologue 的槽;
   ⑦ 结构前提(litscan 调用表): 四个垫处理函数各只有一个调用点且都在分发函数里; 跳转表 id 0x0D..0x14 指向
      旋钮分支; 三个入口钩子函数的调用者; 垫分发函数没有直接调用者, 只经原厂 thunk 进入 (thunk 字节 / 字面量 / vtable 字);
   ⑧ 被调用固件函数在 v18 里的开头几条指令(人工复核地址没记错);
   ⑨ 和弦规则 / 旋钮方向的 Python 模型(与汇编同一算法), 结果与手算值逐项比对;
   ⑩ 黑匣子: 生成的 ml3x_defs.inc 里的常量值与布局模块 tools/ml3x_layout.py 一致、与允许集合一致(记录块布局
      51 个符号的来源), DIAG 块 152 B 在状态块之后; 回读记录的地址表(6 个钩子地址 + 5 个 flash 范围) == 布局模块的
      钩子地址 / 固定范围 / 镜像末尾; 向量表 [0]/[1] 原样;
   ⑪ 强控制(2026-12-02, 用户要求"写死, 不然无法编译"): 三个 include 文件(defs / 回读地址表 / 和弦类型名称表)必须正好是布局模块
      此刻生成的内容(过期即失败); 三份 .S 都包含 defs、不得用 .equ/.set 另定义任何布局常量; 指令里的立即数不许是裸的布局值
      (黑匣子模块里只许 0/1/2/4/8 这几个"步长", 其余必须是常量名; 另两份不许出现 tag / 标记 / 类型字母 / CC 号 / 黑匣子地址的裸数字;
      状态块字段一律写成 名字 - ST);
   ⑫ 垫 / 灯 / 弹窗的原厂证据(布局模块 STOCK / STOCK_WORDS / STOCK_TABLES): 垫编号 0x1E..0x25、灯号 = id - 0x1A、两个灯函数、
      弹窗函数、KCTRL 的几个字段, 每一条都对着 v18 镜像的原字节 / 原字 / 原表逐项比对, 不凭记忆。
用法: python3 -I tools/verify.py [cs9]   (由 tools/build.py 调用)"""
import json
import os
import re
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ml3x_layout as L          # 布局唯一真源: 钩子地址 / RAM 块 / 记录符号 / tag / 栈帧, 下面一律从这里取
from capstone import Cs, CS_ARCH_ARM, CS_MODE_MCLASS, CS_MODE_THUMB

P0 = 0x080087C0
EXT = 0x0803717C
PAGE111, PAGE_END = L.PAGE111, L.PAGE_END       # 页 111: 黑匣子代码 + 和弦发送代码 + 回读地址表 + 双键盘只读数据 (布局模块)
VTOR_APP = 0x08008800             # app 向量表
from ml3x_paths import BUILD, GEN, LITSCAN, SRC, base_image, image_path, toolchain
FW = SRC                          # the .S files; the generated include files and the build products live in GEN / BUILD

# (名称, 挂钩地址, 种类, 符号, v18 原字节, 挂钩后原指令续体的首几字节或 None)
# H2 / H3 / H5: cs2-cs4 把函数入口的 prologue 换成 b.w, 真机上每次垫/键/按钮事件都在那条 b.w 上 HardFault(模拟器两种形式
# 都跑通); cs5 改成和 H1 / cs1 一样: 原生 prologue 照跑, 它后面两条指令换成 bl (cs9: H1 也是这个形式, 在 FUN_080132EC 里)
HOOKS = [
    ('表字 主编码器', L.SITES['ml3x_enc12'], 'word', 'ml3x_enc12', '54400208', None),     # FUN_08023F80 跳转表第 12 项
    ('BL   载入和弦', L.SITES['ml3x_load'], 'bl',   'ml3x_load',   'fff716ff', None),     # FUN_080219F8: bl FUN_080218B8
    ('BL   控制值枢纽', L.SITES['ml3x_enc'], 'bl',   'ml3x_enc',    '04000e00', '150013f083fa'),       # FUN_080132EC prologue 后: movs r4,r0 ; movs r6,r1 (续体 movs r5,r2 ; bl FUN_08026800)
    ('BL   按键层',   L.SITES['ml3x_btn'], 'bl',   'ml3x_btn',    '04000e00', '012900d0'),       # FUN_0801D8EC prologue 后: movs r4,r0 ; movs r6,r1
    ('BL   垫分发',   L.SITES['ml3x_pad'], 'bl',   'ml3x_pad',    '0c002921', '1e48f9f7'),       # FUN_080130D4 prologue 后: movs r4,r1 ; movs r1,#0x29
    ('BL   播放引擎', L.SITES['ml3x_play'], 'bl',   'ml3x_play',   '57464e46', '4546e0b5'),       # FUN_0800E284 prologue 后: mov r7,r10 ; mov r6,r9
    ('BL   Shift+垫', L.SITES['ml3x_spad'], 'bl',  'ml3x_spad',  'c07c0028', '08d10b00'),       # FUN_08024B20 prologue 后 (push {r4-r7,lr} ; sub sp,#0x2C): ldrb r0,[r0,#0x13] ; cmp r0,#0 (续体 bne 0x08024B42)
    ('向量 NMI',      VTOR_APP + 8, 'word', 'ml3x_nmi',   '29940008', None),           # 原生: 0x08009429 = b . (永久死机); cs4: SRAM 奇偶错误自愈
    ('向量 HardFault', VTOR_APP + 12, 'word', 'ml3x_fault', '2b940008', None),         # 原生: 0x0800942B = b .
]
EXPECT = {  # 扩展区允许引用的固件代码地址(带 Thumb 位 = 只允许 blx/bx 跳过去) 和固件/内存数据地址
    # ---- cs1
    0x20000EB8: 'OBJ 状态对象', 0x0800CCE1: 'FUN_0800CCE0 读 S[]',
    0x0800DD1D: 'FUN_0800DD1C 读 B[]', 0x0802181D: 'FUN_0802181C 写 B[]+通知', 0x0800CE25: 'FUN_0800CE24 读 param[]',
    0x0800DF9F: 'FUN_0800DF9E 队列空?', 0x080218B9: 'FUN_080218B8 原和弦载入',
    0x08024055: '0x08024054 原主编码器处理', 0x08023FEB: '0x08023FEA return 1 尾',
    # ---- cs2: 状态块 / 固件数据 (地址 = 布局模块)
    L.ST: 'ST 状态块', L.ST4: 'ST+4 标志字', L.PACK: 'ST+9 打包的旋钮状态 (转位 / 音数 / 垫的调)', L.POCT: 'ST+10 垫八度', L.VEL: 'ST+11 垫力度', L.NOTES: 'ST+12 notes[8][8]', L.CNT: 'ST+76 count[8]', L.STEPP: 'ST+88 上一步和弦类型的 tick + STEP_MS',
    0x20000B68: '键盘控制器标志字 (bit22 = Shift)', 0x200012E0: 'S[0x29]', 0x2000128E: 'S[0]', 0x20001292: 'S[2]',
    0x20001282: 'C[0] 键盘 MIDI 通道', 0x2000127E: 'B[0x22]', 0x2000123A: 'B[0]',
    # ---- cs7: 垫 / 灯 / 弹窗 (地址 = 布局模块; 原厂证据 STOCK / STOCK_WORDS 在 main() 里对着 v18 比对)
    L.KCTRL: 'KCTRL 键盘/垫控制器对象 (self of the four pad handlers)', L.KCTRL + L.KCTRL_PLAY: 'KCTRL+0x394 (FUN_0800A7EC 的 flagbase)',
    L.KCTRL + L.KCTRL_LED: 'KCTRL+4 LED 子对象 (self of LEDSETF)', L.KCTRL + L.KCTRL_HELD: 'KCTRL+0xCC 两个"垫按住"字节', L.DISP: 'DISP 显示对象 = KCTRL+0xD0',
    # ---- cs2 / cs7: 调用的固件函数 / 跳回的续体
    0x0800DCF5: 'FUN_0800DCF4 MIDI 发送', L.PADREL: 'FUN_0800A7EC 垫状态簿记', L.LEDLOOKUP: 'FUN_0800D07C 垫灯颜色',
    L.LEDSETF: 'FUN_0800E954 LED 置位 (KCTRL+4 的方法 [1])', L.POPUP2: 'FUN_08021624 两行弹窗',
    0x0800E28D: 'FUN_0800E284 续体 0x0800E28C = mov r5,r8 (H5 通路径 / 双键盘路径都 bx 回这里)',
    # ---- cs14: 当前程序 / 键盘八度 / 转调
    L.PROG: 'P[1] 当前程序 (参数数组 OBJ+0x68+0x362+2)', 0x20001294: 'S[3] 键盘八度', L.XPOSE: 'FUN_08023364 (obj, group, +-1): 组 0 = 键盘八度 S[3], 组 1 = 转调 S[2] (blx)', L.MODEOBJ: '原厂垫模式对象 0x20004FCC (FUN_08024B20 的 self)', L.MODEOFF: '原厂 FUN_08021288 (对象, 0) = 和弦 / 琶音模式关 (blx)', L.ST_BUF: 'ST+84 ST_BUF 数字文本缓冲',
}
for _n, _o, _s, _w in L.FIELDS:                      # ---- cs4-cs6: 黑匣子块 (DIAG + 偏移, 布局模块的 FIELDS 表)
    EXPECT[L.DIAG + _o] = 'DIAG+%d %s' % (_o, _w)
EXPECT.update({L.VEL: 'VEL (垫音符力度, 状态块 +11)', L.TICKP: '系统 tick 取数函数指针 (ms)', L.ICSR: 'ICSR', L.AIRCR: 'AIRCR', L.DFSR: 'DFSR', L.DHCSR: 'DHCSR',
               L.SYSCFG_CFGR2: 'SYSCFG_CFGR2 (bit8 SRAM_PEF; ST CMSIS stm32g0xx: CFGR2 偏移 0x18)',
               L.FLASH_OPTR: 'FLASH_OPTR (bit22 RAM_PARITY_CHECK; RM0444 3.7.8)'})
FLASH_DATA = {0x08036770: 'MGRLIT (mgr 指针字面量)', 0x08037050: '和弦类型名指针表'}   # 固件里的数据(不带 Thumb 位)
CONSTANTS = {L.STMAGIC: 'STMAGIC', L.FON: 'FON', L.FOFF: 'FOFF',                     # 恰好像地址的常量 (布局模块)
             L.DIAGM: '"DIAG"', L.FAULM: '"FAUL"', L.SYSRST: 'AIRCR VECTKEY|SYSRESETREQ', L.NREP: 'NREP 每次报告的符号数',
             L.INS_NONE: 'INS_NONE (出错地址不在 flash 里时记录的值)', L.HOLD_MS: 'HOLD_MS (Shift+旋钮 1 弹窗之后继续吞掉旋钮 1 事件的毫秒数)',
                          L.PROG_DUAL: 'PROG_DUAL (当前程序 P[1] 是它 = 双键盘模式)', L.INV_MASK: 'INV_MASK (PACK bit 0-1 = 转位)', L.CNT_FIELD: 'CNT_FIELD (PACK bit 2-3 = 音数 - 2)', L.PACK_MASK: 'PACK_MASK (PACK 有定义的位: bit 0-1 转位 + bit 2-3 音数 - 2; bit 4-7 恒 0)',
             L.INV_N: 'INV_N (转位 0..2)', L.CNT_MIN: 'CNT_MIN (音数最少 2)', L.VEL_MIN: 'VEL_MIN (力度下限)', L.VEL_MAX: 'VEL_MAX (力度上限 127)',

             L.ENC_CW: 'ENC_CW (旋钮右转时事件值的符号, +1 / -1; 旋钮 1 和主旋钮都乘它)',  L.STEP_MS: 'STEP_MS (主旋钮走一步之后继续吞主旋钮事件的毫秒数)'}
assert not set(CONSTANTS) & set(EXPECT) and len(set(CONSTANTS)) == len(CONSTANTS)
POINTERS = {0x200006D8: '系统 tick 取数函数'}       # 允许 `ldr rX,=P; ldr rY,[rX]; blx rY` 间访调用的指针地址
# 三个原生取数函数在 v18 里的原字节(objdump 逐条核对过): 公式的唯一来源
GETTERS = [
    (0x0800DD1C, '103149004118014bc85e704762030000', 'B[i] = *(s16*)(obj + 2*(i+0x10) + 0x362)'),
    (0x0800CCE0, '49004018014bc05e7047c046d6030000', 'S[i] = *(s16*)(obj + 2*i + 0x3D6)'),
    (0x0800CE14, '343149004118014bc85e704762030000', 'C[i] = *(s16*)(obj + 2*(i+0x34) + 0x362)'),
]
DERIVED = {  # 由 GETTERS 的公式从 OBJ 推出的地址(必须都在 EXPECT 里)
    'S[0]': 0x20000EB8 + 0x3D6, 'S[2]': 0x20000EB8 + 2 * 2 + 0x3D6, 'S[0x29]': 0x20000EB8 + 2 * 0x29 + 0x3D6,
    'B[0]': 0x20000EB8 + 2 * 0x10 + 0x362, 'B[0x22]': 0x20000EB8 + 2 * (0x22 + 0x10) + 0x362,
    'C[0]': 0x20000EB8 + 2 * 0x34 + 0x362,
    'KCTRL+0x394': L.KCTRL + L.KCTRL_PLAY,
}
FUNCS = [(0x0800DCF4, 'MIDI 发送'), (L.PADREL & ~1, '垫状态簿记'), (L.LEDLOOKUP & ~1, '垫灯颜色 FUN_0800D07C'),
         (L.LEDSETF & ~1, 'LED 置位 FUN_0800E954'), (L.POPUP2 & ~1, '两行弹窗 FUN_08021624'),
         (0x0800CCE0, '读 S[]'), (0x0800CE24, '读 param[]'), (0x0802181C, '写 B[]+通知'), (0x080218B8, '原和弦载入'),
         (0x0800E2D8, 'bl FUN_0800CE14(obj,0) 取键盘通道'),
         (0x0800E404, 'movs r2,#15 ; ldr r1,[sp,#4] ; ands ; movs r1,#-16 ; orrs r1,r2  (0x90|ch 的通道部分)')]
PAD_HANDLERS = [(0x08012198, '值处理 1'), (0x0801288C, '值处理 2 Note On'), (0x08012E94, '松开'), (0x080127CC, '压力')]
DISP = (0x080130D4, 0x08013158)          # 垫分发函数 FUN_080130D4 的范围
COND = ('eq', 'ne', 'cs', 'hs', 'cc', 'lo', 'mi', 'pl', 'vs', 'vc', 'hi', 'ls', 'ge', 'lt', 'gt', 'le', 'al')
BRANCHES = {'b', 'bl', 'b.w', 'bl.w', 'b.n', 'bl.n'} | {'b%s%s' % (c, s) for c in COND for s in ('', '.n', '.w')}
CALL_CLOBBER = ('r1', 'r2', 'r3', 'r12', 'lr')     # 调用后视为失效; r0 = 返回值, 允许读


def cap_decode(img, addr):
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    return next(md.disasm(img[addr - P0:addr - P0 + 4], addr))


def target_of(ops):
    m = re.search(r'(?:0x)?([0-9a-f]+)\s*(?:<.*>)?$', ops.strip())
    return int(m.group(1), 16) if m else None


def symbols(elf):
    """{(addr, type): name}  type: T 函数 / t 函数内标号(含字面量池标标) / R r odata"""
    sym = {}
    out = subprocess.run([toolchain() + 'nm', '-n', elf], check=True, capture_output=True, text=True).stdout
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3 and p[1] in 'TtRrDd' and not p[2].startswith('$'):
            sym.setdefault((int(p[0], 16), p[1]), p[2])
    return sym


DATA_NAMES = ('chord_tab', 'ml3x_dual_rodata', 'MINORTAB', 'MAJROOT', 'SCALES', 'ml3x_echo_tab', 'ml3x_dual_strings',
              'ml3x_mode_scales', 'ml3x_chord_names', 'ml3x_mode_names')              # 只读数据符号(地址取自链接器符号表)
STRING_LABELS = tuple(L.POPUP_STRINGS)         # 弹窗字符串的标号, 链接顺序必须如此 (ml3x_dual.S 的 .asciz)
TYPE_NAMES = L.chord_names_bytes() 
MODE_NAMES = L.mode_names_bytes()        # 调式名称表 (ml3x_names.inc, 布局模块生成: 每个调式定长一格)
          # 和弦类型名称表 (ml3x_names.inc, 布局模块生成: 每种类型定长一格)
ECHO_SITES = L.ECHO_SITES                 # 回读记录: 六个钩子处的 4 字节 (ml3x_echo.inc, 布局模块生成)
ECHO_RANGES = L.ECHO_RANGES               # + 页 111 .. 镜像末尾: 五段逐字求和
# 栈槽对账的起始槽(栈底 -> 栈顶): 三个 bl 钩子进入时原生 prologue 已经压了帧 (布局模块 STOCK_FRAME_SLOTS);
# ml3x_play_ret 由原生尾声 pop 进来
STOCK_FRAME = dict(L.STOCK_FRAME_SLOTS, ml3x_play_ret=L.STOCK_FRAME_SLOTS['ml3x_play'] + ['pad'])   # + 我们自己的 4 B 填充
ENTRY_ALIGN = L.ENTRY_ALIGN              # 钩子入口处 sp mod 8 (布局模块: H2/H3 = 0, H5 = 4)
LAYOUT_SOURCES = ('ml3x_diag.S', 'ml3x_dual.S', 'ml3x_chordsel.S')
DIAG_PLAIN = {0, 1, 2, 4, 8}             # 黑匣子模块里允许的裸立即数: 零 / 一 / 半字 / 字 / 两个字, 其余必须是常量名
DATA = (bytes([0, 1, 0, 0, 0, 1, 0, 1, 0, 1]) + bytes([0, 2, 4, 5, 7, 9, 11]) + bytes(3)       # MINORTAB + MAJROOT + 3 B 对齐填充
        + bytes([0, 2, 4, 5, 7, 9, 11, 12, 0, 2, 3, 5, 7, 8, 10, 12])                        # + SCALES (34 B)
        + b''.join(n.ljust(4, b'\0') for n in tuple(L.INV_NAMES)))      # + INV_NAMES (4 B per name)
MODETAB = L.mode_scales_bytes()                                                              # + 调式音阶表 (布局模块 MODES, 在弹窗字符串之前)                                             # + 扫弦毫秒表 (布局模块 STRUM_MS, 在弹窗字符串之前)
STRINGS = b''.join(L.POPUP_STRINGS[k] for k in STRING_LABELS)                                   # + 弹窗字符串 (布局模块 POPUP_STRINGS)
DATA1 = bytes.fromhex(   # cs1 的只读数据(和弦表 48 B; cs1-cs3 还有 12 B "Chord type" 串), 与 ml3x_chordsel.S 的 .byte 逐字节对应
    '02000c000000000200070000000003000407000000030003070000000300020700000003'
    '000507000000040004070b0000040003070a0000050004070b0e00050003070a0e00060004070b0e11060003070a0e11')


def decode(chunk, off, check):
    """线性 Thumb 解码 chunk = 代码片段(off = 片段在扩展区里的偏移); 字面量池的字(某条 ldr [pc] 的目标)按数据跳过
    -> (指令表, 池字地址集合; 地址都是相对扩展区的偏移)"""
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    md.detail = True
    code, insns, lits, a = chunk, [], set(), 0
    while a < len(chunk):
        if a in lits:
            a += 4
            continue
        ins = next(md.disasm(chunk[a:a + 4], EXT + off + a, count=1), None)
        if ins is None:
            check(False, '扩展区 %08X: 无法解码' % (EXT + off + a))
            a += 2
            continue
        insns.append(ins)
        a += ins.size
        if ins.mnemonic == 'ldr' and '[pc' in ins.op_str:
            la = ((ins.address + 4) & ~3) + imm_of(ins.op_str)
            check(la % 4 == 0 and ins.address < la <= ins.address + 1020 and la < EXT + off + len(chunk),
                  '%08X ldr 字面量位置 %08X 合法(前方 ≤1 KB, 4 对齐, 区内)' % (ins.address, la))
            lits.add(la - EXT - off)
    return insns, lits


def imm_of(op_str):
    """'#0x5c' / '#-16' 里的立即数; 没有则 None"""
    m = re.search(r'#(-?(?:0x)?[0-9a-f]+)', op_str)
    return int(m.group(1), 16) if m else None


def scan_references(code, sym, names, check):
    # 只解码代码; 只读数据(表)逐字节比对, 不当指令解码。布局:
    #   EXT: cs1 代码 | cs1 数据 | 双键盘代码(+字面量池) | 0xFF 空隙 |
    #   页 111: 黑匣子代码(+池) | 和弦发送代码 .text.ml3x_chord(+池) | 回读地址表 | 双键盘只读数据 + 弹窗字符串 + 和弦类型名称表
    found = {nm for (v, ty), nm in names.items() if nm in DATA_NAMES}
    check(found == set(DATA_NAMES), '只读数据符号齐全: %s' % sorted(found))
    end = EXT + len(code)
    n = {'lit': 0, 'call': 0, 'br': 0}
    d1, s2 = sym['chord_tab'] - EXT, sym['ml3x_st'] - EXT
    e2, s3, s5, s4, d2 = (sym['ml3x_text_end'] - EXT, sym['ml3x_probe'] - EXT, sym['ml3x_tx'] - EXT, sym['ml3x_echo_tab'] - EXT,
                          sym['ml3x_dual_rodata'] - EXT)
    check(sym['ml3x_probe'] == PAGE111 and 0 < d1 < s2 < e2 <= s3 < s5 < s4 < d2 < len(code),
          '布局 cs1 代码 %d B / cs1 数据 %d B / 双键盘代码 %d B / 空隙 %d B / 黑匣子 %d B / 和弦发送 %d B / 回读地址表 %d B / 只读数据 %d B' % (
              d1, s2 - d1, e2 - s2, s3 - e2, s5 - s3, s4 - s5, d2 - s4, len(code) - d2))
    check(code[d1:s2] == DATA1, 'cs1 只读数据 == 和弦表 (%d B)' % len(DATA1))
    _mend = sym['ml3x_chord_names'] + len(TYPE_NAMES) + len(MODE_NAMES)      # 名称表之后: 0xFF 对齐填充 (最多 3 B)
    check(sym['ml3x_mode_names'] == _mend - len(MODE_NAMES), '调式名称表紧跟和弦类型名称表 (ml3x_names.inc: %08X)' % sym['ml3x_mode_names'])
    tail = code[_mend - EXT:]
    check(code.endswith(DATA + MODETAB + STRINGS + TYPE_NAMES + MODE_NAMES + tail) and tail == b'\xFF' * (-_mend % 4),
          '双键盘只读数据 == 源文件里的 MINORTAB + MAJROOT + SCALES + 弹窗字符串 + 和弦类型名称表 + 调式名称表 (%d B) + %d B 0xFF 对齐填充 (镜像以字为界结束: 回读记录按整字求和)'
          % (len(DATA + MODETAB + STRINGS + TYPE_NAMES + MODE_NAMES), len(tail)))
    strs = {nm: v for (v, ty), nm in names.items() if nm in STRING_LABELS}     # 字符串标号 (局部标号, 不在 sym 里; str_ctype 是 .global -> 在 sym 里)
    strs.update({k: sym[k] for k in STRING_LABELS if k in sym})
    first_str = strs.get(STRING_LABELS[0], -sum(len(L.POPUP_STRINGS[j]) for j in STRING_LABELS))
    want = [first_str + sum(len(L.POPUP_STRINGS[j]) for j in STRING_LABELS[:i]) for i in range(len(STRING_LABELS))]
    check([strs.get(k) for k in STRING_LABELS] == want,
          '弹窗字符串按布局模块的顺序紧挨着排: %s' % ' | '.join(L.POPUP_STRINGS[k][:-1].decode() for k in STRING_LABELS))
    check(sym.get('ml3x_chord_names') == want[-1] + len(L.POPUP_STRINGS[STRING_LABELS[-1]]),
          '和弦类型名称表 %s 紧跟在最后一条弹窗字符串之后 (%d B, %d 格 x %d B)' % (
              '%08X' % sym['ml3x_chord_names'] if 'ml3x_chord_names' in sym else '缺失', len(TYPE_NAMES), len(L.CHORD_NAMES), L.CHORD_NAME_LEN))
    check(code[e2:s3] == b'\xFF' * (s3 - e2), '页 110 尾的空隙 %d B 全是 0xFF' % (s3 - e2))
    echo = b''.join(struct.pack('<I', a) for a in ECHO_SITES) + b''.join(struct.pack('<II', a, b) for a, b in ECHO_RANGES + [(PAGE111, end)])
    import mididump as MD                                                     # 解码器与布局一致 (监听器不在构建链里: 在这里钉住)
    check(MD.MARK_BIAS == {'P': 4, 'K': 4, 'T': 12}, '监听器 mididump.py 的标记值偏置 == {垫八度 +4, 键盘八度 +4, 转调 +12}')
    check(L.MARKERS == {"D": 0x44, "P": 0x50, "C": 0x43, "I": 0x49, "N": 0x4E, "K": 0x4B, "T": 0x54, "V": 0x56, "S": 0x53} and L.HOLD_ID == 0x15 and (L.PROG_DUAL, L.PROG_DJ) == (2, 3) and L.PAD_PROG == L.PAD_ID0 + 2,
          '标记字母钉死 D/P/C = 44/50/43 (模拟器的期望值跟着布局走, 这里不钉就改错了也没人知道), hold 键 id 0x15 / 位 0x80')
    check(code[s4:d2] == echo, '回读地址表 == 6 个钩子地址 + 5 个范围 (页 111 到镜像末尾 %08X)' % end)
    check(sorted(ECHO_SITES) == sorted(L.SITES[k] for k in L.BL_HOOKS + ('ml3x_enc12',) if k not in L.NO_ECHO),
          '回读的钩子地址 == HOOKS 里的 bl 钩子 + cs1 表字钩子 (H6 ml3x_spad 不进记录: 它在 FUN_08024B20 的帧中间, 不走我们的入口)')
    i1, l1 = decode(code[:d1], 0, check)
    i2, l2 = decode(code[s2:e2], s2, check)
    i3, l3 = decode(code[s3:s5], s3, check)
    i4, l4 = decode(code[s5:s4], s5, check)
    insns, lits = i1 + i2 + i3 + i4, l1 | l2 | l3 | l4
    starts = {i.address for i in insns}
    names_addr = {v for (v, ty) in names}
    check(not (lits & starts), '字面量池里没有被当成指令的字')
    # 每条弹窗字符串都要被某条字面量指令引用 (否则某个弹窗少了行, 或字符串标号写错)
    lvals = {struct.unpack_from('<I', code, ((i.address + 4) & ~3) + imm_of(i.op_str) - EXT)[0] for i in insns if i.mnemonic == 'ldr' and '[pc' in i.op_str}
    check(all(strs[k] in lvals for k in STRING_LABELS), '弹窗字符串各被至少一条 ldr 字面量引用: %s' % ', '.join(
        '%s@%08X%s' % (k, strs[k], '' if strs[k] in lvals else ' <-- 没被引用') for k in STRING_LABELS))
    check(sym.get('ml3x_chord_names') in lvals, '和弦类型名称表被 ldr 字面量引用 (cs1 的和弦类型弹窗按类型取格)%s'
          % ('' if sym.get('ml3x_chord_names') in lvals else '  <-- 没被引用'))
    joins = set()
    for i in insns:
        if i.mnemonic in BRANCHES and i.mnemonic not in ('bl', 'bl.w', 'bl.n'):
            t = target_of(i.op_str)
            if t is not None:
                joins.add(t)
    joins |= {v for (v, ty) in names if ty == 'T'}
    code_targets = {v for v in EXPECT if v < 0x20000000}
    reg_lit, dead = {}, set()

    def litlabel(val):
        if val in EXPECT:
            return EXPECT[val]
        if val in FLASH_DATA:
            return FLASH_DATA[val]
        if val in CONSTANTS:
            return '常量 ' + CONSTANTS[val]
        if EXT <= val < end:
            nm = (names.get((val & ~1, 'T')) or names.get((val & ~1, 't')) or names.get((val & ~1, 'R'))
                  or names.get((val & ~1, 'r')) or names.get((val & ~1, 'D')) or '?')
            return '扩展区%s %s' % ('函数' if val & 1 else '数据', nm)
        return None

    def indirect_label(val):
        """`ldr rX,=P; ldr rY,[rX]; blx rY` 这种经指针的间访调用 -> 说明文字; 别的 None"""
        if isinstance(val, tuple) and val[1] in POINTERS:
            return '经指针间访调用 *(%08X) = %s' % (val[1], POINTERS[val[1]])
        return None

    def call_label(val):
        if isinstance(val, tuple) and val[0] == 'stocklr':      # `ldr rX,[sp,#20]` 紧跟 `bx rX`: 原生 prologue 存下的调用者返回地址
            return '原生栈帧里保存的调用者返回地址 [sp+#%d]' % val[1]
        if isinstance(val, tuple) or isinstance(val, int):
            return indirect_label(val) or EXPECT.get(val) or (litlabel(val) if EXT <= val < end and val & 1 else None)
        return None

    for i in insns:
        if i.address in joins:
            reg_lit, dead = {}, set()
        is_call = i.mnemonic in ('bl', 'bl.w', 'bl.n', 'blx')
        rd, wr = i.regs_access()
        rd = [i.reg_name(x) for x in rd]
        wr = [i.reg_name(x) for x in wr]
        if True:                                               # ⑥ 三个模块都查
            bad = sorted(set(rd) & dead)
            check(not bad, '%08X %-6s %-26s 读的寄存器都有效%s' % (
                i.address, i.mnemonic, i.op_str, '' if not bad else '  <-- 调用后没重写就读了 %s' % bad))
        if i.mnemonic == 'ldr' and '[pc' in i.op_str:
            la = ((i.address + 4) & ~3) + imm_of(i.op_str)
            val = struct.unpack_from('<I', code, la - EXT)[0]
            lab = litlabel(val)
            check(lab is not None, '%08X ldr %-3s -> [%08X] = %08X  %s' % (i.address, wr[0], la, val, lab or '??? 未知'))
            n['lit'] += 1
        elif is_call:
            if i.mnemonic == 'blx':
                rs = i.op_str.strip()
                val = reg_lit.get(rs)
                t = '%s=%s' % (rs, '*(%08X)' % val[1] if isinstance(val, tuple) else ('%08X' % val if val is not None else '?'))
                lab = call_label(val)
                check(val in code_targets or lab is not None, '%08X blx %-12s %s' % (i.address, t, lab or '??? 未知'))
            else:
                t = target_of(i.op_str)
                check(t is not None and t in starts and EXT <= t < end and t in names_addr,
                      '%08X bl   -> %08X  %s' % (i.address, t or 0, names.get((t, 'T')) or names.get((t, 't'))
                                                or '??? 不是扩展区的标号/指令首地址'))
            n['call'] += 1
        elif i.mnemonic == 'bx' and i.op_str.strip() != 'lr':      # bx lr = 返回
            rs = i.op_str.strip()
            val = reg_lit.get(rs)
            lab = call_label(val)
            check(val in code_targets or lab is not None,
                  '%08X bx   %-3s -> %s  %s' % (i.address, rs, '%08X' % val if isinstance(val, int) else '?(前面没有紧挨的 ldr 字面量)', lab or '??? 未知'))
            n['call'] += 1
        elif i.mnemonic in BRANCHES:
            t = target_of(i.op_str)
            nm = names.get((t, 'T')) or names.get((t, 't')) or '?'
            check(t in starts and EXT <= t < end, '%08X %-5s -> %08X %s %s' % (
                i.address, i.mnemonic, t or 0, nm, '' if t in starts else '??? 不是指令首地址'))
            n['br'] += 1
        # 更新跟踪状态
        mv = re.match(r'^(\w+), (\w+)$', i.op_str) if i.mnemonic == 'mov' else None   # mov rX, rY: 跟踪值跟着搬
        src_reg = None
        if i.mnemonic == 'ldr' and ',' in i.op_str and re.match(r'^\[\w+\]$', i.op_str.split(',', 1)[1].strip()):   # ldr rX,[rY]: 一次间访
            src_reg = re.search(r'\[(\w+)\]', i.op_str).group(1)          # Y 可以就是 X (ldr r3,[r3]): 先取源再作废目标
        pv = reg_lit.get(src_reg) if src_reg else None
        for r in wr:
            reg_lit.pop(r, None)
        if i.mnemonic == 'ldr' and '[pc' in i.op_str:
            reg_lit[wr[0]] = val
        elif mv and mv.group(2) in reg_lit:
            reg_lit[mv.group(1)] = reg_lit[mv.group(2)]
        elif src_reg and isinstance(pv, int) and pv in POINTERS:
            reg_lit[wr[0]] = ('ind', pv)
        elif i.mnemonic == 'ldr' and re.match(r'^\[sp, #(?:0x)?[0-9a-f]+\]$', i.op_str.split(',', 1)[1].strip()):   # ldr rX,[sp,#n]: 原生帧的返回地址
            reg_lit[wr[0]] = ('stocklr', imm_of(i.op_str))
        dead -= set(wr)
        if is_call:
            t = target_of(i.op_str) if i.mnemonic != 'blx' else None
            dead |= {'lr'} if t in (sym['ml3x_probe'], sym['ml3x_report']) else set(CALL_CLOBBER)   # 探针/报告保 r1-r3/r12(栈槽对账 + 仿真验)
        if i.mnemonic in ('b', 'b.w', 'b.n', 'bx') or (i.mnemonic == 'pop' and 'pc' in i.op_str):
            reg_lit, dead = {}, set()                        # 路径结束
    return insns, n


def frame_checks(insns, names, first, check):
    """⑥ 每个带调用的函数: 入口 push + sub sp 的栈帧是 8 的倍数(原生函数要求 sp ≡ 0 mod 8)"""
    byaddr = {i.address: i for i in insns}
    # 函数 = 全局函数符号 + 被 bl 调用的标号(本模块的辅助函数是局部标号)
    funcs = sorted({v for (v, ty) in names if ty == 'T' and v in byaddr}
                   | {t for i in insns if i.mnemonic in ('bl', 'bl.w') for t in [target_of(i.op_str)] if t is not None})
    for k, f in enumerate(funcs):
        a, frame, calls, early, seen, j = f, 0, False, False, False, 0
        ent = ENTRY_ALIGN.get(names.get((f, 'T')), 0)
        while a in byaddr and (k + 1 == len(funcs) or a < funcs[k + 1]):
            i = byaddr[a]
            if i.mnemonic in ('bl', 'bl.w', 'bl.n', 'blx'):
                calls = True
                early = early or not seen
            if not seen and i.mnemonic == 'push':                  # 函数里第一个 push = 它给被调函数留的栈帧
                frame, seen, j = 4 * len(i.op_str.strip('{}').split(',')), True, 1
            elif j == 1:
                if re.match(r'^sub\s+sp,', i.mnemonic + ' ' + i.op_str):
                    frame += imm_of(i.op_str)
                j = 0
            a += i.size
        if f >= first and calls:
            check((frame + ent) % 8 == 0 and frame > 0 and not early,
                  '%-14s 栈帧 %d B%s (调用时 sp ≡ 0 mod 8), 第一个调用在 push 之后' % (
                      names.get((f, 'T')) or names.get((f, 't'), '?'), frame, ' + 入口 sp ≡ %d' % ent if ent else ''))


def stack_sim(insns, names, first, check):
    """⑥b 栈槽对账: 沿基本块模拟 push / sub sp / add sp / pop。每个槽记住压入它的寄存器名; pop 出来的名字必须对得上
    (唯一例外: 紧接着 `mov 原名,原寄存器` 的还原写法); pop {pc} 必须弹出压入的 lr 且此时槽正好弹完; add sp 不能弹出
    比压入的更多的槽。汇合处各前驱的槽表必须一致, 否则那个块之后不查(并列出来)。"""
    ins = [i for i in insns if i.address >= first]
    pos = {i.address: k for k, i in enumerate(ins)}
    is_bl = lambda i: i.mnemonic in ('bl', 'bl.w', 'bl.n')                   # noqa: E731
    calls = {t for i in ins if is_bl(i) for t in [target_of(i.op_str)] if t is not None}
    entries = {v for (v, ty) in names if ty == 'T' and v in pos} | calls      # 函数入口(默认带空栈进入)
    init = {v: list(STOCK_FRAME[nm]) for (v, ty), nm in names.items() if nm in STOCK_FRAME}   # 带着原生 prologue 的槽进入
    entries |= set(init)
    targets = {t for i in ins if i.mnemonic in BRANCHES and not is_bl(i) for t in [target_of(i.op_str)] if t is not None}
    leaders = entries | targets

    def is_end(i):                                   # 路径在这里分叉或结束(不含 bl: 调用后会回来): 基本块到此为止
        return (i.mnemonic in ('b', 'b.w', 'b.n', 'bx') or (i.mnemonic in BRANCHES and not is_bl(i))
                or (i.mnemonic == 'pop' and 'pc' in i.op_str))

    blocks, cur, start = {}, [], None             # 块首地址 -> 指令表
    for i in ins:
        if start is None or i.address in leaders:
            if cur:
                blocks[start] = cur
            cur, start = [], i.address
        cur.append(i)
        if is_end(i):
            blocks[start] = cur
            cur, start = [], None
    if cur:
        blocks[start] = cur

    def succ(bl):
        """[(目标块首地址, 经跳转?)]"""
        last, k = bl[-1], pos[bl[-1].address] + 1
        nxt = ins[k].address if k < len(ins) else None
        if last.mnemonic in ('b', 'b.w', 'b.n'):
            return [(target_of(last.op_str), True)]
        if last.mnemonic == 'bx' or last.mnemonic == 'pop':              # bx lr / bx r3 / pop {pc}
            return []
        if last.mnemonic in BRANCHES:                                     # 条件分支
            return [(nxt, False), (target_of(last.op_str), True)]
        return [(nxt, False)] if nxt is not None and nxt in blocks else []

    indeg = {f: 0 for f in blocks}
    for f, bl in blocks.items():
        for t, _ in succ(bl):
            if t in indeg:
                indeg[t] += 1
    model = {e: list(init.get(e, [])) for e in entries if e in blocks}
    seen = {e: [[]] for e in model}                 # 每个块各前驱带来的槽表(诊断用)
    reported, queue = set(), list(model)

    def label(f):
        return names.get((f, 'T')) or names.get((f, 't')) or names.get((f, 'r')) or '%08X' % f

    def fail(key, msg):
        if key not in reported:
            reported.add(key)
            check(False, msg)

    while queue:
        f = queue.pop()
        tags, bl = list(model[f]), blocks[f]
        for j, i in enumerate(bl):
            rd = re.findall(r'\b(r\d+|lr|pc)\b', i.op_str)
            if i.mnemonic == 'push':                        # 编号最小的寄存器在栈顶(最低地址), 最先被 pop
                tags += rd[::-1]
            elif i.mnemonic == 'sub' and i.op_str.startswith('sp,'):
                tags += ['pad'] * (imm_of(i.op_str) // 4)
            elif i.mnemonic == 'add' and i.op_str.startswith('sp,'):
                n = imm_of(i.op_str)
                if n % 4 == 0 and n // 4 <= len(tags):
                    del tags[len(tags) - n // 4:]
                else:
                    fail((i.address, 'add'), '%s %08X add sp,#%d: 要弹出 %d 个槽, 栈上只有 %d 个' % (
                        label(f), i.address, n, n // 4, len(tags)))
                    tags = []
            elif i.mnemonic == 'pop':
                k = len(rd)
                if k > len(tags):
                    fail((i.address, 'pop'), '%s %08X pop {%s}: 要弹 %d 个槽, 栈上只有 %d 个' % (
                        label(f), i.address, ', '.join(rd), k, len(tags)))
                    tags = []
                    continue
                got = tags[len(tags) - k:][::-1]           # 栈顶在前
                tags = tags[:len(tags) - k]
                for r, t in zip(rd, got):
                    nxt = bl[j + 1] if j + 1 < len(bl) else None
                    restored = nxt is not None and nxt.mnemonic == 'mov' and re.match(r'%s, %s$' % (t, r), nxt.op_str)
                    if r == 'pc':
                        if t != 'lr' or r != rd[-1] or tags:
                            fail((i.address, 'pc'), '%s %08X pop {pc}: 弹出的是 %s 压入的槽%s' % (
                                label(f), i.address, t, '' if not tags else ', 且还有 %d 个槽没弹' % len(tags)))
                    elif r != t and not restored:
                        fail((i.address, r), '%s %08X pop %-3s: 弹出的是 %s 压入的槽' % (label(f), i.address, r, t))
        for t, _ in succ(bl):
            if t not in blocks or t in entries:
                continue                     # 跳进函数入口 = 调用, 被调函数另起空栈
            if t not in model:
                model[t] = list(tags)
                seen[t] = [list(tags)]
                queue.append(t)
            else:
                seen.setdefault(t, []).append(list(tags))
                if model[t] != tags:
                    model[t] = None              # 汇合处槽表不一致
    bad = sorted(f for f in blocks if indeg[f] and f not in model or (f in model and model[f] is None))
    for f in bad:
        seen[f] = seen.get(f) or [[]]
        print('    %-18s 各前驱的槽表(栈顶在前): %s' % (label(f), ' | '.join(' '.join(reversed(t)) or '(空)' for t in seen[f])))
    check(not bad, '栈槽对账覆盖了全部 %d 个可达基本块%s' % (sum(1 for f in blocks if indeg[f] or f in entries),
                                                   '' if not bad else '; 未覆盖: ' + ' '.join(label(f) for f in bad)))
    return blocks


MINORTAB = [0, 1, 0, 0, 0, 1, 0, 1, 0, 1]        # [type - 3]
MAJSCALE = [0, 2, 4, 5, 7, 9, 11]


def chord_model(idx, pad_oct, s2, B, t, inv=0, cnt=None, mode=0):
    """与 ml3x_chord / ml3x_put 同一算法 (cs15: 没有垫自己的调, 转位 inv = 最低的 inv 个音高八度, 音数 cnt, 垫 7 = 垫 0 高八度): 返回实际发出的音符"""
    base = 48 + 12 * pad_oct + s2
    row = []
    if 3 <= t <= 12:
        sc = [0, 2, 3, 5, 7, 8, 10] if MINORTAB[t - 3] else MAJSCALE
        if mode:
            sc = list(L.MODES[mode][1])                 # cs16: knob 7 chose a scale mode: its scale, same tonic
        k = 7 if idx == 7 else idx                      # 垫 8: 级数 1 高八度 = 第 7 个顺阶音起
        for _ in range(min(max(B[0], 0), 7)):
            q, k2 = divmod(k, 7)
            row.append(base + sc[k2] + 12 * q)
            k += 2
    else:
        root = base + (MAJSCALE[0] + 12 if idx == 7 else MAJSCALE[idx])
        row = [root + B[i] for i in range(1, min(max(B[0], 0), 8) + 1)]
    out = []
    for x in row:                                       # ml3x_put: 越界的不发; 行里第 n < inv 个音 +12 (再越界也不发); n >= cnt 的不发
        if not 0 <= x <= 127:
            continue
        if len(out) < inv:
            x += 12
            if x > 127:
                continue
        if cnt is not None and len(out) >= cnt:
            continue
        out.append(x)
    return out


def knob_model(events, dual=False):
    """与 ml3x_enc 同一算法 (cs9; 事件 = 控制器 id, 事件值 = 增量, Shift 按住, tick ms, [正常屏幕态?, 原厂和弦模式开?, 键盘音符队列空?]):
    旋钮 1 (0xD): 窗口内 (tick < 窗口终点) -> 吞; 不在正常屏幕态 / 不按 Shift -> 原样; 值 * ENC_CW < 0 -> 左 (双键盘关), > 0 -> 右 (开),
    0 -> 吞; 左 / 右 之后 HOLD_MS 内旋钮 1 都吞。主旋钮 (0xC): 不在正常屏幕态 / 按 Shift / (和弦模式没开且双键盘没开) -> 原样;
    值 0 -> 吞; 否则和弦类型 -1 / +1 (键盘还有音在响: 类型不动), 事件吞 (不开窗口)。别的控制器 -> 原样。
    -> (每个事件的结果, 双键盘开关): 原样 / 吞 / 左 / 右 / 和弦+1 / 和弦-1 / 不动"""
    out, popend, stepp = [], 0, 0
    for cid, val, shift, tick, *rest in events:          # 后三项可省: 正常屏幕态 / 和弦模式关 / 音符队列空
        normal = rest[0] if rest else True
        chord = rest[1] if len(rest) > 1 else False
        quiet = rest[2] if len(rest) > 2 else True
        if cid not in (L.ENC_MAIN, L.ENC_KNOB1):
            res = '原样'
        elif cid == L.ENC_KNOB1:
            if tick < popend:
                res = '吞'
            elif not shift or not normal:
                res = '原样'
            else:
                v = val * L.ENC_CW
                if v < 0:
                    dual, res = False, '左'
                elif v > 0:
                    dual, res = True, '右'
                else:
                    res = '吞'
                if v:
                    popend = tick + L.HOLD_MS
        else:
            if not normal or shift or not (chord or dual):
                res = '原样'
            elif tick < stepp:
                res = '吞'
            elif val == 0:
                res = '吞'
            elif not quiet:
                res = '不动'
            else:
                res = '和弦+1' if val * L.ENC_CW > 0 else '和弦-1'
            if res in ('和弦+1', '和弦-1', '不动'):
                stepp = tick + L.STEP_MS
        out.append(res)
    return out, dual


NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']


def nn(n):
    return '%s%d' % (NAMES[n % 12], n // 12 - 1)


def parse_chord_tab():
    tab = {}
    for line in open(FW + 'ml3x_chordsel.S'):
        m = re.match(r'\s*\.byte\s+(\d),\s*([\d, ]+?)\s*/\*\s*(\d+)\s+(\S+)', line)
        if m:
            vals = [int(m.group(1))] + [int(x) for x in m.group(2).split(',')]
            tab[int(m.group(3))] = (m.group(4), (vals + [0] * 7)[:7])
    return tab


def diag_equs():
    """生成的 src/ml3x_defs.inc 里的 .equ 名 = 值(表达式只允许 名字/数字/加减乘除/括号), 按文件顺序求值"""
    val = {}
    for line in open(GEN + 'ml3x_defs.inc'):
        m = re.match(r'\s*\.equ\s+(\w+),\s*(.+?)\s*(?:/\*.*)?$', line)
        if m:
            e = m.group(2).replace('#', '').strip()
            assert re.fullmatch(r'[\w\s+\-*/()]+', e), e
            v = eval(e, {'__builtins__': {}}, dict(val))    # noqa: S307  表达式已限定为 名字/数字/加减乘除/括号
            val[m.group(1)] = int(v) if isinstance(v, float) else v
    return val


def code_lines(path):
    """汇编源文件里的指令行(去掉注释; 跳过伪指令 / 数值标号 / 纯标号行) -> [(行号, 文本)]"""
    out = []
    for n, line in enumerate(open(FW + path), 1):
        t = re.sub(r'^\s*\d+:\s*', '', line.split('/*')[0].rstrip())     # 局部数字标号不是指令的一部分
        if t.strip() and not re.match(r'\s*\.\w+', t) and not t.strip().endswith(':'):
            out.append((n, t))
    return out


def clean_source(path):
    """去掉注释的源码 (块注释可以跨行, 换行保留; 标号 / 伪指令都留着, 行数不变): 按指令序列核对用"""
    text = re.sub(r'/\*.*?\*/', lambda m: re.sub(r'[^\n]', ' ', m.group(0)), open(FW + path).read(), flags=re.S)
    return '\n'.join(line.rstrip() for line in text.split('\n') if line.strip())     # cs14: 空行(只剩注释的行)不算, 标号可以紧挨下一条指令


def find_seq(text, *lines):
    """lines = 连续几条指令 / 标号行 (原样写, 空白随意) 在 text 里的出现位置 (每个元素所在行从头匹配)"""
    pat = r'(?m)^[ \t]*' + r'[ \t]*\n[ \t]*'.join(r'\s+'.join(re.escape(w) for w in ln.split()) for ln in lines)
    return [m.start() for m in re.finditer(pat, text)]


def plain_numbers(path):
    """指令里的裸数字立即数: `#数字` / `=数字` / `[rX, 数字]`, 整个立即数就是个数字 -> [(行号, 文本, 值)]"""
    out = []
    for n, t in code_lines(path):
        for m in re.finditer(r'[#=]\s*(\(?)(.*?)\s*(\))?\s*\]?\s*(?:,|$)', t):
            e = ((m.group(1) or '') + m.group(2) + (m.group(3) or '')).strip()
            if re.fullmatch(r'\(*\s*(?:0x[0-9A-Fa-f]+|\d+)\s*\)*', e):
                v = int(e.strip('() '), 16 if e.lstrip('( ').lower().startswith('0x') else 10)
                out.append((n, t.strip(), v))
    return out


def strong_control(check):
    """⑪ 强控制: include 文件 == 布局模块此刻的输出; 三份 .S 包含 defs 且不另定义布局常量; 没有裸的布局数字 / 字段偏移"""
    L.check()
    inc, echo, names_inc = open(GEN + 'ml3x_defs.inc').read(), open(GEN + 'ml3x_echo.inc').read(), open(GEN + 'ml3x_names.inc').read()
    check(inc == L.emit_inc(), 'ml3x_defs.inc (%d 行) == tools/ml3x_layout.py 此刻生成的内容 (%d 个常量 + 守卫)' % (inc.count('\n'), len(L.ASM)))
    check(echo == L.emit_echo(), 'ml3x_echo.inc (%d 行) == 布局模块此刻生成的内容 (6 个钩子地址 + 5 个范围)' % echo.count('\n'))
    check(names_inc == L.emit_names(), 'ml3x_names.inc (%d 行) == 布局模块此刻生成的内容 (%d 个和弦类型名 x %d B)' % (
        names_inc.count('\n'), len(L.CHORD_NAMES), L.CHORD_NAME_LEN))
    check('.include "ml3x_names.inc"' in open(FW + 'ml3x_dual.S').read() and names_inc.count('.byte') == len(L.CHORD_NAMES) + len(L.MODE_NAMES),
          'ml3x_dual.S .include "ml3x_names.inc" (名称表不手写)')
    src = {f: open(FW + f).read() for f in LAYOUT_SOURCES}
    check(all('.include "ml3x_defs.inc"' in src[f] for f in LAYOUT_SOURCES), '三份 .S 都 .include "ml3x_defs.inc"')
    check('.include "ml3x_echo.inc"' in src['ml3x_diag.S'], 'ml3x_diag.S .include "ml3x_echo.inc" (回读地址表不再手写)')
    shadow = [(f, m.group(1)) for f in LAYOUT_SOURCES for m in re.finditer(r'^\s*\.(?:equ|set)\s+(\w+)', src[f], re.M) if m.group(1) in L.ASM_NAMES]
    check(not shadow, '没有哪份 .S 用 .equ/.set 另定义布局常量%s' % ('' if not shadow else '  <-- %s' % shadow))
    plain = {f: plain_numbers(f) for f in LAYOUT_SOURCES}
    bad = [(n, t, v) for n, t, v in plain['ml3x_diag.S'] if v not in DIAG_PLAIN]
    check(not bad, '黑匣子模块的裸立即数只有 0/1/2/4/8 (%d 处)%s' % (len(plain['ml3x_diag.S']), '' if not bad else '; 越界: %s' % bad[:6]))
    blockish = {L.STMAGIC, L.FON, L.FOFF, L.DIAGM, L.FAULM, L.SYSRST} | set(range(L.DIAG, L.DIAG + L.DIAGLEN))
    blockish |= {L.ST, L.ST4, L.HELD, L.PACK, L.POCT, L.VEL, L.NOTES, L.CNT, L.ST_BUF, L.STEPP, L.POPEND} | set(range(L.ST, L.ST + L.ST_SPAN))
    blockish |= {L.HOLD_MS, L.STEP_MS, L.HOLD_ID}   # PT_* 是 2 / 12 / 48 这样的小数 (和栈帧 / '0' 撞): 只靠下面的指令序列查                  # 弹窗保持时长只能经 HOLD_MS 这个名字进指令 (0xFF 是常见的字节掩码, ENC_CW / CHORD_NAME_LEN 太小太常见: 只查"用到名字")
    bad = [(f, n, t, v) for f in ('ml3x_dual.S', 'ml3x_chordsel.S') for n, t, v in plain[f] if v in blockish]
    check(not bad, '双键盘 / cs1 模块里没有裸的状态块 / 黑匣子块地址或魔数%s' % ('' if not bad else '; 越界: %s' % bad[:6]))
    # 状态块的字段偏移 (HELD / PEND / POCT / POPEND) 只许写成 名字 - ST: 裸的 [rX, #偏移] 正是"手填偏移"那种错
    offs = {L.HELD - L.ST, L.PACK - L.ST, L.POCT - L.ST, L.VEL - L.ST, L.STEPP - L.ST, L.POPEND - L.ST}
    bare = [(f, n, t) for f in LAYOUT_SOURCES for n, t in code_lines(f)
            if re.search(r'\[(?!sp\b)\w+, #\(?\s*(%s)\s*\)?\]' % '|'.join(str(o) for o in sorted(offs)), t)]
    check(not bare, '没有裸的状态块字段偏移 %s (HELD / PEND / POCT / POPEND 一律写成 名字 - ST)%s'
          % (sorted(offs), '' if not bare else '; 越界: %s' % bare[:6]))
    used = set()
    for f in LAYOUT_SOURCES:
        used |= {w for _n, t in code_lines(f) for w in re.findall(r'\b[A-Z][A-Z0-9_]*\b', t)}
    used |= {w for _n, e in L.ASM for w in re.findall(r'\b[A-Z][A-Z0-9_]*\b', e)}      # include 里表达式 / 总守卫引用的也算用到
    used |= {w for line in inc.splitlines() if line.startswith('.if ') for w in re.findall(r'\b[A-Z][A-Z0-9_]*\b', line)}
    used &= L.ASM_NAMES
    check(used == L.ASM_NAMES, '布局导出的 %d 个常量每个都在某份 .S 里被用到%s' % (len(L.ASM_NAMES), '' if used == L.ASM_NAMES else '; 没用到: %s' % sorted(L.ASM_NAMES - used)))


def main(name='dual', sym=None, base=None, any_base=False):
    names = symbols(BUILD + 'ml3x.elf')
    if sym is None:
        sym = {v: k[0] for k, v in names.items() if k[1] == 'T'}
    img = open(image_path(name), 'rb').read()
    base = open(base_image(base, any_base), 'rb').read()          # from here on: the bytes of the base image
    code = open(BUILD + 'ml3x.bin', 'rb').read()
    state = {'ok': True, 'n': 0}

    def check(cond, msg):
        state['ok'] = state['ok'] and bool(cond)
        state['n'] += 1
        print('  [%s] %s' % ('OK' if cond else 'FAIL', msg))

    print('== %s: %d B' % (name, len(img)))
    check(len(img) % 64 == 0, '整块 (%%64 = %d)' % (len(img) % 64))
    plen = struct.unpack_from('<I', img, 6)[0]
    check(plen == len(img) - 0x40, '头长度字段 %d == 载荷长 %d' % (plen, len(img) - 0x40))
    check((-(sum(img[0x40:])) & 0xFF) == img[10], 'hdr[10]=%02X == (−Σ载荷)&0xFF' % img[10])
    check((-(sum(img[:63])) & 0xFF) == img[63], 'hdr[63]=%02X == (−Σ头[0..62])&0xFF' % img[63])
    check(img[:4] == bytes.fromhex('751c0b02'), '头 VID:PID = 1C75:020B (%s)' % img[:4].hex())
    check(img[4] == 0 and img[11] == 1, 'hdr[4]=0, hdr[11]=1')
    check(struct.unpack_from('<I', img, 12)[0] == 0x08008800 and struct.unpack_from('<I', img, 16)[0] == 0x0803FFF7,
          '载入地址/结束地址字段未变')
    hdr = sorted(i for i in range(0x40) if img[i] != base[i])
    check(set(hdr) <= {6, 7, 8, 9, 10, 63}, '头部只改了长度字段/hdr[10]/hdr[63]: %s' % hdr)

    print('== 挂钩 (目标取自符号表)')
    check(sorted(fn for _, _, kind, fn, _, _ in HOOKS if kind == 'bl') == sorted(L.BL_HOOKS) and all(L.SITES[fn] == a for _, a, kind, fn, _, _ in HOOKS if kind == 'bl'),
          'HOOKS 表 == 布局表的全部 bl 钩子 %s (漏一行 = 镜像里那个钩子没打, 模拟器跑的还是原厂代码)' % (L.BL_HOOKS,))
    allowed = set()
    for label, addr, kind, fn, old, cont in HOOKS:
        o = addr - P0
        allowed |= set(range(o, o + 4))
        check(base[o:o + 4] == bytes.fromhex(old), '%s 0x%08X: v18 原字节 %s' % (label, addr, base[o:o + 4].hex()))
        if cont:
            check(img[o + 4:o + 4 + len(bytes.fromhex(cont))] == bytes.fromhex(cont),
                  '%s 0x%08X: 挂钩之后仍是原指令续体 %s' % (label, addr + 4, cont))
        if kind == 'word':
            w = struct.unpack_from('<I', img, o)[0]
            check(w == sym[fn] | 1, '%s 0x%08X = %#x == %s|1' % (label, addr, w, fn))
        else:
            ins = cap_decode(img, addr)
            t = target_of(ins.op_str)
            check(ins.mnemonic == kind and t == sym[fn],
                  '%s 0x%08X: %s %s -> %#x == %s' % (label, addr, ins.mnemonic, ins.op_str, t, fn))
    d = {i for i in range(0x40, len(base)) if img[i] != base[i]}
    check(d <= allowed, 'v18 范围内载荷差异 %d 字节, 全部落在 %d 处挂钩的 %d 字节内' % (len(d), len(HOOKS), 4 * len(HOOKS)))

    print('== 垫分发函数的进入路径 (原厂 thunk; 布局模块 THUNKS)')
    t, entry = L.THUNK - P0, L.SITES['ml3x_pad'] - L.PROLOGUE['ml3x_pad']
    check(img[t:t + 16] == base[t:t + 16] and img[t:t + 12] == bytes.fromhex(L.THUNK_CODE),
          'thunk %08X: 原字节未动, 且是 push {r3}; ldr r3,[pc,#8]; mov ip,r3; subs r0,#0x10; pop {r3}; bx ip  (%s)' % (L.THUNK, L.THUNK_CODE))
    check(struct.unpack_from('<I', img, t + 12)[0] == entry | 1, 'thunk 的字面量 [%08X] = 分发函数入口 | 1 = %08X' % (L.THUNK + 12, entry | 1))
    check(struct.unpack_from('<I', img, L.THUNK_VTABLE - P0)[0] == L.THUNK | 1 and struct.unpack_from('<I', img, t + 12)[0] & ~1 == entry,
          '垫控制器 vtable [%08X] = thunk | 1 = %08X  ->  进入分发函数时 r3 = thunk|1, r12 = 入口|1, r0 已减 0x10' % (L.THUNK_VTABLE, L.THUNK | 1))
    check(struct.unpack_from('<I', base, VTOR_APP - P0)[0] == 0x20024000
          and struct.unpack_from('<I', base, VTOR_APP - P0 + 4)[0] == 0x08009DA9,
          'app 向量表 0x%08X: [0] 栈顶 = 0x20024000, [1] 复位 = 0x08009DA9 (没动)' % VTOR_APP)

    print('== 扩展区 0x%08X (+%d B)' % (EXT, len(code)))
    check(img[len(base):len(base) + len(code)] == code, '镜像里的扩展 == ml3x.bin')
    tail = img[len(base) + len(code):]
    check(all(b == 0xFF for b in tail), '其后 %d B 全是 0xFF' % len(tail))
    check(len(base) + len(code) <= PAGE_END, '不越过页 112 末尾 0x%08X (余 %d B)' % (PAGE_END, PAGE_END - EXT - len(code)))
    check(PAGE_END <= 0x0803B800, '扩展区不伸入 0x0803B800 (app 存储页) 之后')

    print('== 状态对象地址 (原生取数函数原字节 -> 公式 -> 地址)')
    for fa, raw, what in GETTERS:
        got = base[fa - P0:fa - P0 + len(bytes.fromhex(raw))].hex()
        check(got == raw, 'FUN_%08X 原字节 %s  == 记录值  (%s)' % (fa, got, what))
    for k, v in DERIVED.items():
        check(v in EXPECT, '%s = %08X 在允许集合内 (%s)' % (k, v, EXPECT.get(v, '?')))
    check(all(v & 1 for v in EXPECT if 0x08000000 <= v < 0x10000000), '允许集合里的固件代码地址都带 Thumb 位')

    print('== 扩展区引用扫描 (capstone)')
    insns, n = scan_references(code, sym, names, check)
    print('  共 %d 条字面量, %d 个调用/间接跳转, %d 条 b' % (n['lit'], n['call'], n['br']))
    frame_checks(insns, names, EXT, check)
    print('== 栈槽对账 (push / sub sp / add sp / pop 逐槽)')
    stack_sim(insns, names, EXT, check)

    print('== 强控制 (tools/ml3x_layout.py -> ml3x_defs.inc / ml3x_echo.inc / ml3x_names.inc -> 三份 .S)')
    strong_control(check)
    print('== 黑匣子 (ml3x_defs.inc 的常量与布局模块 / 允许集合一致)')
    eq = diag_equs()
    check(all(eq.get(k) == L.module_value(k) for k in L.ASM_NAMES), 'include 里的 %d 个常量逐个 == 布局模块 (%d 个)' % (len(eq), len(L.ASM_NAMES)))
    check(eq['DIAG'] >= sym['ml3x_st'] + L.ST_USED and eq['DIAG'] % 8 == 0, 'DIAG 块 %08X 在 %d B 状态块之后, 8 对齐' % (eq['DIAG'], L.ST_USED))
    for k, off in [(n, o) for n, o, _s, _w in L.FIELDS if n != 'DIAG']:
        check(eq[k] == eq['DIAG'] + off and eq[k] in EXPECT,
              '%s = DIAG+%d = %08X, 在允许集合内 (%s)' % (k, off, eq[k], EXPECT.get(eq[k], '?')))
    check(eq['FR0'] + 16 == eq['DIAG'] + 76 and eq['LASTTICK'] + 4 == eq['ECHOP'] and eq['ECHO'] + 44 == eq['DIAG'] + eq['DIAGLEN'] == eq['DIAG'] + 152,
          '故障记录 r0..r12 = DIAG+60..+79, 回读字 ECHO+0..+43 = DIAG+108..+151, 块到 DIAG+152 为止 (152 B)')
    for k in ('DIAG', 'TICKP', 'ICSR', 'AIRCR', 'DFSR', 'DHCSR', 'ST4', 'SYSCFG_CFGR2', 'FLASH_OPTR'):
        check(eq[k] in EXPECT, '%s = %08X 在允许集合内 (%s)' % (k, eq[k], EXPECT.get(eq[k], '?')))
    check(eq['ST'] == eq['ST4'] - 4 and eq['STMAGIC'] == L.STMAGIC == 0x13579BDF, 'NMI 自愈重写的状态块地址/魔数 = 布局模块的 ST / STMAGIC')
    check(eq['SYSCFG_CFGR2'] == 0x40010018 and eq['FLASH_OPTR'] == 0x40022020, 'SYSCFG_CFGR2 = 0x40010018, FLASH_OPTR = 0x40022020')
    for k in ('DIAGM', 'FAULM', 'SYSRST', 'FOFF', 'FON', 'INS_NONE'):
        check(eq[k] in CONSTANTS, '%s = %08X 是记录过的常量' % (k, eq[k]))
    check(eq['NSYM'] == L.NSYM == 51, '记录长度 NSYM = 51 个符号 (mididump.py / ml3record.py 按同一布局模块解码)')
    check(eq['NREP'] == L.NREP == 12, '每次报告 NREP = 12 个符号 (5 次事件 = 1 份完整记录, 与 ml3record.py / emu 一致)')
    check(eq['ST'] == L.ST == 0x20020000 and eq['FOFF'] == L.FOFF == 0x444B3100 and eq['FON'] == L.FON and eq['FON'] != eq['FOFF'],
          '故障复位时写的开关字地址/值 = 布局模块的 ST+4 := FOFF (%08X := %08X), 双键盘模块用同一份常量' % (eq['ST4'], eq['FOFF']))
    clean = {f: clean_source(f) for f in LAYOUT_SOURCES}
    src = clean['ml3x_diag.S']
    dual_src, cs1_src = clean['ml3x_dual.S'], clean['ml3x_chordsel.S']       # 去掉注释的源码: 只看代码里的引用
    check(not re.search(r'\b(POPUP2|DISP|FLAGS|L1|L2|KCTRL|PADREL|LEDLOOKUP|LEDSETF)\b', src) and not re.search(r'ml3x_report|ml3x_hex', dual_src),
          '黑匣子模块不引用弹窗 / 控制器 / 垫 / 灯 的常量; 双键盘模块不引用 ml3x_report / ml3x_hex (ml3x_report 只从探针调)')
    # 弹窗只经一个辅助函数发 (cs8): ml3x_popup(r1 = 行1, r2 = 行2) = FUN_08021624(DISP, 行1, 行2, 1); 三个调用点:
    # 双键盘模块两处 (Shift+旋钮 1: 进 / 出双键盘, 同在 ml3x_enc_show; 按钮: 垫八度) + cs1 一处 (和弦类型)
    dual_c, cs1_c, diag_c = dual_src, cs1_src, src

    def calls(text, fn):
        return len(re.findall(r'(?m)^[ \t]*bl\s+%s\b' % fn, text))

    check(len(find_seq(dual_c, 'push {r1, lr}', 'ldr r0, =DISP', 'ldr r3, =POPUP2', 'mov r12, r3', 'movs r3, #1', 'blx r12', 'pop {r1, pc}')) == 1
          and dual_c.count('=POPUP2') == 1 and dual_c.count('=DISP') == 1 and 'POPUP2' not in cs1_c and 'POPUP2' not in diag_c and 'DISP' not in diag_c
          and calls(dual_c, 'ml3x_popup') == 1 and calls(cs1_c, 'ml3x_popup') == 1 and calls(diag_c, 'ml3x_popup') == 0,
          '弹窗辅助函数 ml3x_popup 只定义一次 = FUN_08021624(DISP, 行1, 行2, 1) (push {r1, lr} ; ldr r0,=DISP ; ldr r3,=POPUP2 ; '
          'mov r12,r3 ; movs r3,#1 ; blx r12 ; pop {r1, pc}); =POPUP2 / =DISP 全镜像各只出现这一次; bl ml3x_popup: 双键盘 1 处 (ml3x_enc_show, 所有旋钮弹窗都经它) / cs1 1 处 / 黑匣子 0 处')
    check(len(find_seq(dual_c, 'ml3x_tick:', 'ldr r3, =TICKP', 'ldr r3, [r3]', 'cmp r3, #0', 'beq ml3x_tick_none', 'bx r3',
                       'ml3x_tick_none:', 'movs r0, #1', 'rsbs r0, r0, #0', 'bx lr')) == 1
          and calls(dual_c, 'ml3x_tick') == 4 and calls(cs1_c, 'ml3x_tick') == 0 and calls(diag_c, 'ml3x_tick') == 0 and dual_c.count('=TICKP') == 1,
          '系统 tick 取数 ml3x_tick 只定义一次 (指针为空 -> -1: 开不出保持窗口), 四处: 旋钮判窗口 / 记终点, 主旋钮判步窗口, ml3x_stepdo 记步窗口终点')
    show = find_seq(dual_c, 'ml3x_enc_show:', 'bl ml3x_popup', 'bl ml3x_tick', 'ldr r3, =HOLD_MS', 'adds r0, r3', 'str r0, [r5, #(POPEND - ST)]', 'subs r0, r3',
                    'ldr r3, =STEP_MS', 'adds r0, r3', 'str r0, [r5, #(STEPP - ST)]', 'ml3x_enc_ret1:')
    check(len(show) == 1 and dual_c.count('=HOLD_MS') == 1 and 'HOLD_MS' not in cs1_c and 'HOLD_MS' not in diag_c
          and len(re.findall(r'(?m)^[ \t]*str\s+r\d+, \[r5, #\(POPEND - ST\)\]', dual_c)) == 1,
          'HOLD_MS / POPEND 只在 ml3x_enc_show 用一次: 弹窗之后记窗口终点 = tick + HOLD_MS (只有 H1 旋钮 1 的 Shift 规则读它) 和步窗口 STEPP = tick + STEP_MS (同一次取 tick); 主旋钮的和弦类型弹窗不开窗口')
    fr, ours = L.STOCK_FRAME_SLOTS['ml3x_enc'], 32            # 原生帧 (栈底 -> 栈顶) + 我们的 push {r0-r3, r4-r6, lr}
    check(len(fr) == 6 and fr[-2:] == ['pad', 'pad'] and fr[:4] == ['lr', 'r6', 'r5', 'r4'],
          'FUN_080132EC 的原生帧: push {r4,r5,r6,lr} ; sub sp,#8 -> 栈底起 lr, r6, r5, r4, pad, pad (吞掉路径按这个布局直接走原生 epilogue)')
    check(len(find_seq(dual_c, 'ml3x_enc_ret1:', 'add sp, #(%d + 8)' % ours, 'pop {r4, r5, r6, pc}', 'ml3x_enc_knobs:')) == 1,
          '吞掉 = 丢掉我们的 %d B 和原生帧的 8 B 填充, 然后就是原生 epilogue 本身 (pop {r4,r5,r6,pc}: 调用者的 r4-r6, 回 0x080133E8; '
          'FUN_08013344 随后自己 movs r0,#1, 不看返回值)' % ours)
    check(len(find_seq(dual_c, 'ml3x_enc_pass2:', 'pop {r0, r1, r2, r3}', 'mov r12, r3', 'pop {r4, r5, r6}', 'pop {r3}', 'mov lr, r3', 'mov r3, r12', 'ml3x_enc_pass:',
                       'movs r4, r0', 'movs r6, r1', 'bx lr')) == 1,
          '交原厂 = 还原 r0-r3 (r2 = 事件值), 调用者的 r3 先借 ip 存一下 (原生在续体处写之前不读 ip), 从栈上取回钩子的 lr -> lr = 挂钩点+5 '
          '(v6-M 不能 pop lr), r3 再换回调用者的, 重做被换掉的两条 movs r4,r0 ; movs r6,r1, bx lr -> 0x080132F4 (原生帧原样留着)')
    check(len(find_seq(dual_c, 'ml3x_enc:', 'push {r0, r1, r2, r3, r4, r5, r6, lr}', 'mov r4, r2', 'mov r3, r1', 'subs r3, #0xC',
                       'cmp r3, #8', 'bhi 9f', 'mov r6, r3', 'cmp r6, #1', 'bhi 2f', 'movs r0, #TAG_ENC', 'bl ml3x_probe', '2:', 'bl ml3x_st', 'mov r5, r0', 'cmp r6, #0',
                       'bne 4f', 'b ml3x_enc_main', '4:', 'bl ml3x_mode', 'bne 9f', 'b ml3x_enc_knobs', '9:', 'b ml3x_enc_pass2')) == 1,
          'H1: id - 0xC: 0 = 主编码器, 1..8 = 旋钮 1..8 (布局 ENC_MAIN / ENC_KNOB1), 别的控制器原样; 事件值先存 r4; 探针只为主编码器 / 旋钮 1; '
          '旋钮: 先 ml3x_mode (ST4 按当前程序刷新, Z = 双键盘开), 不开 -> 原厂')
    check(len(find_seq(dual_c, 'ml3x_enc_knobs:', 'ldr r3, =SHIFTP', 'ldr r3, [r3]', 'lsls r3, r3, #9',
                       'bmi 8f', 'cmp r4, #0', 'beq 8f', 'ldr r3, =ENC_CW', 'muls r4, r3', 'movs r0, #1', 'cmp r4, #0', 'bpl 1f', 'rsbs r0, r0, #0', '1:', 'mov r4, r0',
                       'bl ml3x_tick', 'ldr r3, [r5, #(STEPP - ST)]', 'cmp r0, r3', 'blo 8f',
                       'cmp r6, #1', 'beq ml3x_k_tr1', 'cmp r6, #2', 'beq ml3x_k_chord', 'cmp r6, #3', 'beq ml3x_k_inv', 'cmp r6, #4', 'beq ml3x_k_cnt', 'cmp r6, #5', 'beq ml3x_k_poct',
                       'cmp r6, #6', 'beq ml3x_k_koct', 'cmp r6, #7', 'beq ml3x_k_str1', 'cmp r6, #8', 'beq ml3x_k_vel', '8:', 'b ml3x_enc_ret1')) == 1,
          '旋钮 1..8 按顺序: 按 Shift 吞 (双键盘里原厂 Shift 功能全关) -> 值 0 吞 -> 值 * ENC_CW 取符号 = 步 +-1 -> 步窗口内 (tick < STEPP: 任何旋钮 / 主旋钮一步之后 STEP_MS 内, 一格一事件) 吞 -> 按顺序比较分派 (1 转调 / 2 和弦类型 / 3 转位 / 4 音数 / 5 垫八度 / 6 键盘八度 / 7 调式 / 8 力度; 全在 beq 的 ±254 B 内)')
    check(len(find_seq(dual_c, 'ml3x_k_str1:', 'b ml3x_k_mode', 'ml3x_k_tr1:', 'b ml3x_k_tr', 'ml3x_k_chord:', 'mov r0, r4', 'bl ml3x_stepdo', 'b ml3x_enc_ret1',
                       'ml3x_k_inv:', 'mov r0, r4', 'movs r1, #0', 'movs r2, #INV_N', 'movs r3, #INV_MASK', 'bl ml3x_field', 'mov r1, r0', 'movs r0, #MARK_I',
                       'ldr r6, =str_inv', 'lsls r2, r1, #NAME_SHIFT', 'ldr r3, =INV_NAMES', 'adds r2, r3', 'b ml3x_kshow',
                       'ml3x_k_cnt:', 'mov r0, r4', 'movs r1, #CNT_FSHIFT', 'movs r2, #4', 'movs r3, #CNT_FIELD', 'bl ml3x_field', 'adds r0, #CNT_MIN', 'adds r1, r0, #0',
                       'bl ml3x_num', 'mov r2, r0', 'movs r0, #MARK_N', 'ldr r6, =str_cnt', 'b ml3x_kshow')) == 1 and calls(dual_c, 'ml3x_field') == 3,
          '旋钮 2 = 和弦类型 (ml3x_stepdo) / 旋钮 3 = 转位 (bit 0-1, 0..2 环绕, 标记 I) / 旋钮 4 = 音数 (bit 2-3, 2..5, 标记 N); 这三个位字段都经 ml3x_field (cs15: 垫自己的调已删, 旋钮 1 = 转调); 旋钮 7 = 调式 (bit 4-6) 是第四处')
    check(len(find_seq(dual_c, 'ml3x_k_poct:', 'mov r0, r5', 'bl ml3x_alloff', 'ldrb r0, [r5, #(POCT - ST)]', 'sxtb r0, r0', 'adds r0, r0, r4', 'movs r1, #4', 'rsbs r1, r1, #0', 'movs r2, #4', 'bl ml3x_clamp',
                       'strb r0, [r5, #(POCT - ST)]', 'bl ml3x_poct', 'mov r2, r0', 'ldrb r0, [r5, #(POCT - ST)]', 'sxtb r0, r0', 'adds r1, r0, #4', 'movs r0, #MARK_P', 'ldr r6, =str_poct', 'b ml3x_kshow',
                       'ml3x_k_koct:', 'ldr r0, =OBJ', 'movs r1, #0', 'mov r2, r4', 'ldr r3, =XPOSE', 'blx r3', 'ldr r1, =S3', 'movs r2, #0', 'ldrsh r1, [r1, r2]', 'mov r0, r1',
                       'adds r1, #4', 'bl ml3x_num', 'mov r2, r0', 'movs r0, #MARK_K', 'ldr r6, =str_koct', 'b ml3x_kshow',
                       'ml3x_k_tr:', 'ldr r0, =OBJ', 'movs r1, #1', 'mov r2, r4', 'ldr r3, =XPOSE', 'blx r3', 'mov r0, r5', 'bl ml3x_alloff', 'ldr r1, =S2', 'movs r2, #0',
                       'ldrsh r1, [r1, r2]', 'mov r0, r1', 'adds r1, #12', 'bl ml3x_num', 'mov r2, r0', 'movs r0, #MARK_T', 'ldr r6, =str_tr', 'b ml3x_kshow',
                       'ml3x_k_vel:', 'ldrb r0, [r5, #(VEL - ST)]', 'adds r0, r0, r4', 'movs r1, #VEL_MIN', 'movs r2, #VEL_MAX', 'bl ml3x_clamp', 'strb r0, [r5, #(VEL - ST)]',
                       'adds r1, r0, #0', 'bl ml3x_num', 'mov r2, r0', 'movs r0, #MARK_V', 'ldr r6, =str_vel', 'b ml3x_kshow',
                       'ml3x_k_mode:', 'mov r0, r5', 'bl ml3x_alloff', 'mov r0, r4', 'movs r1, #MODE_SHIFT', 'movs r2, #MODE_N', 'movs r3, #MODE_FIELD', 'bl ml3x_field',
                       'adds r1, r0, #0', 'movs r3, #MODE_NAME_LEN', 'muls r0, r3', 'mov r2, r0', 'ldr r3, =ml3x_mode_names', 'adds r2, r3', 'movs r0, #MARK_S', 'ldr r6, =str_mode', 'b ml3x_kshow',
                       'ml3x_kshow:', 'bl ml3x_mark', 'mov r1, r6', 'b ml3x_enc_show')) == 1 and calls(dual_c, 'ml3x_clamp') == 2 and dual_c.count('=XPOSE') == 2,
          '旋钮 5 = 垫八度 (先音全关; -4..+4, 标记 P = 八度 + 4) / 旋钮 6 = 键盘八度 = 原厂 FUN_08023364 组 0 (S[3], 标记 K = 八度 + 4) / 旋钮 1 = 转调 = 组 1 (S[2], 标记 T = 转调 + 12, 先音全关; 垫和键盘共用它) / '
          '旋钮 8 = 力度 (VEL_MIN..VEL_MAX, 标记 V) / 旋钮 7 = 调式 (PACK bit 4-6, 0..MODE_N-1 环绕, 先音全关; 标记 S = 调式号, 弹窗第二行 = MODE_NAMES[调式] 定长一格); 都以 标记 -> 弹窗 -> 窗口 结束 (ml3x_kshow -> ml3x_enc_show)')
    check(len(find_seq(dual_c, 'ml3x_enc_show:', 'bl ml3x_popup', 'bl ml3x_tick', 'ldr r3, =HOLD_MS', 'adds r0, r3', 'str r0, [r5, #(POPEND - ST)]', 'subs r0, r3',
                       'ldr r3, =STEP_MS', 'adds r0, r3', 'str r0, [r5, #(STEPP - ST)]', 'ml3x_enc_ret1:',
                       'add sp, #(32 + 8)', 'pop {r4, r5, r6, pc}')) == 1
          and len(find_seq(dual_c, '8:', 'b ml3x_enc_ret1', 'ml3x_stepdo:', 'push {r1, r2, r3, lr}', 'bl ml3x_step', 'bl ml3x_tick', 'ldr r3, =STEP_MS', 'adds r0, r3',
                       'str r0, [r5, #(STEPP - ST)]', 'pop {r1, r2, r3}', 'pop {r3}', 'mov lr, r3', 'bx lr')) == 1 and calls(dual_c, 'ml3x_stepdo') == 2,
          '弹窗之后记窗口终点 = tick + HOLD_MS 和步窗口 STEPP = tick + STEP_MS (旋钮 1..6, 8; 旋钮 2 经 ml3x_stepdo); ml3x_stepdo(r0 = +-1) = 和弦类型一步 (ml3x_step: 标记 C + 弹窗) + 步窗口 STEPP := tick + STEP_MS; 主旋钮和旋钮 2 都走它')
    check(len(find_seq(dual_c, 'ml3x_enc_main:', 'bl ml3x_mode', 'ldr r3, =S29', 'ldrh r3, [r3]', 'cmp r3, #0', 'bne 7f', 'ldr r3, =SHIFTP', 'ldr r3, [r3]', 'lsls r3, r3, #9',
                       'bmi 7f', 'ldr r3, =S0', 'movs r2, #0', 'ldrsh r3, [r3, r2]', 'cmp r3, #0', 'bne ml3x_enc_ctype', 'ldr r1, [r5, #(ST4 - ST)]', 'ldr r3, =FON', 'cmp r1, r3',
                       'bne 7f', 'ml3x_enc_ctype:', 'bl ml3x_tick', 'ldr r3, [r5, #(STEPP - ST)]', 'cmp r0, r3', 'blo 8f', 'cmp r4, #0', 'beq 8f', 'movs r0, #1', 'cmp r4, #0',
                       'bpl ml3x_enc_dir', 'rsbs r0, r0, #0', 'ml3x_enc_dir:', 'ldr r3, =ENC_CW', 'muls r0, r3', 'bl ml3x_stepdo', 'b ml3x_enc_ret1',
                       '7:', 'b ml3x_enc_pass2', '8:', 'b ml3x_enc_ret1')) == 1 and len(find_seq(dual_c, 'lsls r3, r3, #9')) == 2,
          '主旋钮归我们的条件按顺序: 正常屏幕态 (S[0x29] == 0) / 不按 Shift / 原厂和弦模式开 (S[0] != 0) 或双键盘开 (ST4 == FON), 否则交原厂; 归我们时上一步之后 STEP_MS 内一律吞, 值 0 吞, 步 = 符号 * ENC_CW -> ml3x_stepdo')
    mode = ('ml3x_mode:', 'ldr r0, =ST4', 'ldr r1, [r0]', 'ldr r2, =PROG', 'ldrh r2, [r2]', 'cmp r2, #PROG_DUAL', 'ldr r3, =FON', 'beq 1f', 'ldr r3, =FOFF', '1:',
            'str r3, [r0]', 'ldr r2, =FON', 'cmp r3, r2', 'beq 3f', 'cmp r1, r2', 'bne 2f', 'push {r1, r2, r3, lr}', 'ldr r0, =ST', 'bl ml3x_alloff', 'pop {r1, r2, r3}', 'pop {r3}', 'mov lr, r3', '2:', 'movs r1, #0',
            'ldr r2, =S29', 'strh r1, [r2]', '3:', 'ldr r2, =FON', 'cmp r3, r2', 'bne 9f', 'ldr r2, =S29', 'ldrh r2, [r2]', 'cmp r2, #0', 'beq 9f', 'push {r1, r2, r3, lr}', 'ldr r0, =MODEOBJ', 'movs r1, #0',
            'ldr r3, =MODEOFF', 'blx r3', 'pop {r1, r2, r3}', 'pop {r3}', 'mov lr, r3', 'ldr r2, =FON', 'ldr r3, =ST4', 'ldr r3, [r3]', 'cmp r3, r2', '9:', 'bx lr')
    check(len(find_seq(dual_c, *mode)) == 1 and len(find_seq(dual_c, 'cmp r2, #PROG_DUAL')) == 1 and calls(dual_c, 'ml3x_mode') == 5 and calls(dual_c, 'ml3x_alloff') == 4,
          'ml3x_mode: ST4 := FON 当且仅当前程序 P[1] == PROG_DUAL = 2 (用户程序 1; 用户程序 2 = DJ / Arturia 0 / DAW 1 都不是), 否则 FOFF (H1 的两处 / H2 / H3 / H6 各调一次, 共 5 处; bl ml3x_alloff 全模块 4 处 = 这里 / 旋钮 5 / 旋钮 1 / 旋钮 7); 离开模式时音全关 (H1 / H2 / H3 / H6 都经这里); 模式外垫模式 S[0x29] 写回 0; 模式里原厂垫模式 S[0x29] != 0 (别的程序里开的和弦 / 琶音, 全程序共用) -> 原厂自己的 FUN_08021288 (MODEOBJ, 0) = 模式关 + 琶音停 (cs15: 双键盘里琶音永不跑); Z = 模式开')
    h2 = ('ml3x_btn:', 'ldr r2, =DIAG', 'movs r3, #TAG_BTN', 'strb r3, [r2, #(TAG - DIAG)]', 'push {r0, r1, r2, r3, r4, lr}', 'bl ml3x_st', 'pop {r0, r1, r2, r3, r4}', 'pop {r3}', 'mov lr, r3', 'push {r0, r1, r2, lr}', 'bl ml3x_mode', 'pop {r0, r1, r2}', 'pop {r3}', 'mov lr, r3', 'ldr r2, =FON', 'ldr r3, =ST4', 'ldr r3, [r3]', 'cmp r3, r2', 'bne ml3x_btn_pass', 'ldrb r2, [r0, #4]', 'cmp r2, #HOLD_ID',
          'bne ml3x_btn_pass', 'push {r0, r1, r2, r3, r4, r5, r6, lr}', 'movs r0, #TAG_BTN_DUAL', 'bl ml3x_probe', 'b ml3x_btn_swall')
    check(len(find_seq(dual_c, *h2)) == 1 and calls(dual_c, 'ml3x_mode') == 5 and calls(dual_c, 'ml3x_alloff') == 4
          and 'ml3x_btn_press' not in dual_c and 'ml3x_btn_far' not in dual_c and 'HOLD_BIT' not in dual_c,
          'H2: 先 ml3x_mode 按当前程序刷新 ST4 (bl ml3x_mode 全模块 5 处 = H1 两处 / H2 / H3 / H6; bl ml3x_alloff 4 处 = ml3x_mode / 旋钮 5 / 旋钮 1 / 旋钮 7); '
          '模式里只有 hold 键 (HOLD_ID) 吞掉 (带黑匣子探针 TAG_BTN_DUAL), 其余按键 (Oct / Shift+Oct = 原厂键盘八度 / 转调) 全交原厂; hold+Oct 那套 (按下位 / PEND) 已删')
    h6 = ('ml3x_spad:', 'push {r0, r1, r2, r3, r4, lr}', 'bl ml3x_mode', 'pop {r0, r1, r2, r3, r4}', 'beq 1f', 'b ml3x_spad_pass', '1:', 'cmp r1, #PAD_PROG', 'beq ml3x_spad_pass',
          'add sp, #4', 'add sp, #44', 'pop {r4, r5, r6, r7}', 'pop {r3}', 'mov lr, r3', 'movs r0, #1', 'bx lr', 'ml3x_spad_pass:', 'pop {r3}', 'mov lr, r3', 'ldrb r0, [r0, #0x13]',
          'cmp r0, #0', 'bx lr')
    check(len(find_seq(dual_c, *h6)) == 1 and L.STOCK_FRAME['ml3x_spad'] + 24 == 88 and L.STOCK_FRAME['ml3x_spad'] - 24 == 40
          and L.SITES['ml3x_spad'] + 4 == 0x08024B2E and (L.SITES['ml3x_spad'] + 4) | 1 == 0x08024B2F,
          'H6 (0x08024B2A, 替换 ldrb r0,[r0,#0x13] ; cmp r0,#0): 先 ml3x_mode 按当前程序刷新开关 (同 H1: 切完程序后的下一个 Shift+垫 就按新程序; 离开模式 -> 音全关), 模式里 Shift+垫 全吞 (r0 = 1, 丢掉我们的 24 B 和原厂 64 B 帧, 直接回调用者: r4-r7 从原厂帧弹回调用者的值 (原厂 epilogue 的 pop {r4-r7,pc} 做的事), 先跳过原厂 44 B 局部区 (布局: 局部区在最上面, 下面依次 r4 r5 r6 r7 lr)), '
          'Shift+pad 3 (PAD_PROG, 切程序) 和模式外: 重做那两条, 回 0x08024B2E')
    h3 = ('push {r0, r1, r2, r3, r4, lr}', 'bl ml3x_st', 'pop {r0, r1, r2, r3, r4}', 'pop {r3}', 'mov lr, r3', 'push {r0, r1, r2, lr}', 'bl ml3x_mode', 'pop {r0, r1, r2}', 'pop {r3}', 'mov lr, r3', 'ldr r2, =FON', 'ldr r3, =ST4', 'ldr r3, [r3]', 'cmp r3, r2', 'bne ml3x_pad_pass')
    check(len(find_seq(dual_c, *h3)) == 1 and len(re.findall(r'(?m)^[ \t]*cmp\s+r4, #PADLAST\b', dual_c)) == 1 and len(re.findall(r'(?m)^[ \t]*cmp\s+r2, #PADLAST\b', dual_c)) == 1 and 'pad 8: LED only' not in dual_c,
          'H3 开头: 同一段模式刷新 (离开 -> 音全关; 模式外垫模式写回 0), 然后模式外垫事件交原厂; pad 8 不再只是灯 (PADLAST 的两处比较都在 ml3x_chord: 一处比 r4 = 垫号 (r4 被改写之前), 一处比栈上存的垫号 r2)')
    check(len(find_seq(dual_c, 'adds r0, #48', 'ldr r1, =S2', 'movs r2, #0', 'ldrsh r1, [r1, r2]', 'adds r0, r1', 'str r0, [sp]', 'cmp r4, #PADLAST', 'bne 1f', 'movs r2, #0', 'str r2, [sp, #12]', 'b 2f', '1:', 'ldr r2, =MAJROOT', 'ldrb r2, [r2, r4]',
                       'str r2, [sp, #12]', '2:', 'str r4, [sp, #16]', 'str r4, [sp, #4]') ) == 1
          and len(find_seq(dual_c, 'ml3x_chord_par:', 'ldr r0, [sp]', 'ldr r1, [sp, #12]', 'adds r0, r1', 'ldr r2, [sp, #16]', 'cmp r2, #PADLAST', 'bne 1f', 'adds r0, #12', '1:', 'str r0, [sp]')) == 1,
          'cs14: 垫音 = 48 + 12 * 垫八度 + 原厂移调 S[2] (旋钮 1: 垫和键盘共用, 垫没有自己的调); pad 8 = 一级高八度 (调内: 级数 7 自然高八度; 平行: 根音偏移 0 再 +12; 垫号取自栈上 [sp+16] — 那时 r4 已是 Note On 状态字节)')
    check(len(find_seq(dual_c, 'ml3x_st:', 'ldr r0, =ST', 'ldr r1, [r0]', 'ldr r2, =STMAGIC', 'cmp r1, r2', 'beq ml3x_st_ok', 'movs r1, #0', 'movs r3, #ST_INIT_WORDS', 'adds r0, #(POPEND - ST)',
                       'ml3x_st_loop:', 'str r1, [r0]', 'subs r0, #4', 'subs r3, #1', 'bne ml3x_st_loop', 'adds r0, #4', 'str r2, [r0]', 'ldr r1, =FOFF', 'str r1, [r0, #(ST4 - ST)]',
                       'movs r1, #VEL0', 'strb r1, [r0, #(VEL - ST)]', 'movs r1, #PACK0', 'strb r1, [r0, #(PACK - ST)]', 'ml3x_st_ok:', 'bx lr')) == 1,
          'ml3x_st: 首次使用清零状态块后 力度 = VEL0 (0 会被当成 Note Off), PACK = PACK0 (三和弦)')
    put = ('ml3x_put:', 'cmp r0, #0', 'blt ml3x_put_out', 'cmp r0, #127', 'bhi ml3x_put_out', 'ldrb r1, [r6]', 'ldr r2, =PACK', 'ldrb r2, [r2]', 'movs r3, #INV_MASK', 'ands r3, r2',
           'cmp r1, r3', 'bhs 1f', 'adds r0, #12', 'cmp r0, #127', 'bhi ml3x_put_out', '1:', 'lsrs r2, #2', 'movs r3, #INV_MASK', 'ands r2, r3', 'adds r2, #CNT_MIN', 'cmp r1, r2', 'bhs ml3x_put_out', 'cmp r1, #8', 'bhs ml3x_put_out',
           'strb r0, [r5, r1]', 'adds r1, #1', 'strb r1, [r6]', 'cmp r1, #1', 'beq ml3x_put_tx', 'ml3x_put_tx:', 'ldrb r1, [r6]', 'subs r1, #1', 'ldrb r1, [r5, r1]', 'mov r2, r7', 'mov r0, r4', 'b ml3x_tx')
    check(len(find_seq(dual_c, *put)) == 1,
          'ml3x_put: 每个音立刻发 (row[count-1]; cs15 的扫弦排队 / 中断发送已整体撤掉: 设备上扫弦开 = 栈耗尽 HardFault); 第 n < 转位 个音 +12 (最低的几个音翻高八度; 翻上去超过 127 的不发); 第 n >= 音数 的音不发 (行里的位置留给下一个音; 掩码要重取 — 曾用成转位值 = 最多发 转位+2 个音)')
    check('ml3x_wait' not in dual_c and 'ml3x_strum' not in dual_c and 'ml3x_systick' not in dual_c and 'ml3x_pendsv' not in dual_c and 'PEND' not in dual_c.replace('POPEND', '').replace('FPEND', ''),
          'cs16: 扫弦排队 / 时钟钩子 / PendSV 向量的代码全部不在 (任何 MIDI 都不从 our 中断上下文发)')
    off1 = ('ml3x_off1:', 'push {r4, r5, r6, r7, lr}', 'sub sp, #4', 'str r4, [sp]')
    check(len(find_seq(dual_c, *off1)) == 1, 'ml3x_off1: 松垫 = 它发过的音全 Note Off, 音数 0')
    kmode = ('ml3x_k_mode:', 'mov r0, r5', 'bl ml3x_alloff', 'mov r0, r4', 'movs r1, #MODE_SHIFT', 'movs r2, #MODE_N', 'movs r3, #MODE_FIELD', 'bl ml3x_field', 'adds r1, r0, #0',
             'movs r3, #MODE_NAME_LEN', 'muls r0, r3', 'mov r2, r0', 'ldr r3, =ml3x_mode_names', 'adds r2, r3', 'movs r0, #MARK_S', 'ldr r6, =str_mode', 'b ml3x_kshow')
    check(len(find_seq(dual_c, *kmode)) == 1, 'cs16: 旋钮 7: 先音全关; PACK 的调式 0..MODE_N-1 环绕一步; 弹窗第二行 = ml3x_mode_names + MODE_NAME_LEN * 调式; 标记 S = 调式号')
    chordm = ('str r3, [sp, #12]', 'ldr r1, =PACK', 'ldrb r0, [r1]', 'lsrs r0, #MODE_SHIFT', 'beq 3f', 'movs r1, #MODE_SCALE_W', 'muls r0, r1', 'ldr r3, =ml3x_mode_scales', 'adds r3, r3, r0', 'str r3, [sp, #12]', '3:',
              'movs r3, #7')
    check(len(find_seq(dual_c, *chordm)) == 1 and dual_c.count('=ml3x_mode_scales') == 1 and dual_c.count('=ml3x_mode_names') == 1,
          'cs16: ml3x_chord 顺阶分支: PACK bit 4-6 = 调式, 0 = 和弦类型自己的音阶 (不动), 否则 音阶 = ml3x_mode_scales + MODE_SCALE_W * 调式 (垫 k = 该音阶的第 k, k+2, k+4.. 级)')
    fld = ('ml3x_field:', 'push {r0, r1, r2, r3}', 'ldrb r3, [r5, #(PACK - ST)]', 'mov r2, r3', 'lsrs r2, r1', 'ldr r0, [sp, #12]', 'lsrs r0, r1', 'ands r2, r0', 'ldr r0, [sp]', 'adds r2, r2, r0', 'cmp r2, #0', 'bge 1f', 'ldr r0, [sp, #8]',
           'adds r2, r2, r0', '1:', 'ldr r0, [sp, #8]', 'cmp r2, r0', 'blo 2f', 'subs r2, r2, r0', '2:', 'ldr r0, [sp, #12]', 'mvns r0, r0', 'ands r3, r0', 'ldr r1, [sp, #4]', 'mov r0, r2', 'lsls r2, r1', 'orrs r3, r2', 'mov r1, r3',
           'strb r1, [r5, #(PACK - ST)]', 'add sp, #16', 'bx lr')
    check(len(find_seq(dual_c, *fld)) == 1 and len(find_seq(dual_c, 'ml3x_clamp:', 'cmp r0, r1', 'bge 1f', 'mov r0, r1', '1:', 'cmp r0, r2', 'ble 2f', 'mov r0, r2', '2:', 'bx lr')) == 1,
          'ml3x_field: PACK 的字段 +-1 环绕 0..limit-1 后写回; ml3x_clamp: 夹在 low..high')
    num = ('ml3x_num:', 'push {r1, r2, r3, lr}', 'ldr r3, =ST_BUF', 'movs r1, #0', 'str r1, [r3]', 'mov r2, r3', 'cmp r0, #0', 'bge 1f', "movs r1, #0x2D", 'strb r1, [r2]', 'adds r2, #1',
           'rsbs r0, r0, #0', '1:', 'movs r1, #0', 'movs r3, #0', '2:', 'cmp r0, #10', 'blo 3f', 'subs r0, #10', 'adds r1, #1', 'cmp r1, #10', 'blo 2b', 'subs r1, #10', 'adds r3, #1', 'b 2b',
           '3:', 'cmp r3, #0', 'beq 5f', 'adds r3, #0x30', 'strb r3, [r2]', 'adds r2, #1', 'b 6f', '5:', 'cmp r1, #0', 'beq 4f', '6:', 'adds r1, #0x30', 'strb r1, [r2]',
           'adds r2, #1', '4:', 'adds r0, #0x30', 'strb r0, [r2]', 'ldr r0, =ST_BUF', 'pop {r1, r2, r3}', 'pop {r3}', 'mov lr, r3', 'bx lr')
    check(len(find_seq(dual_c, *num)) == 1 and calls(dual_c, 'ml3x_num') == 4,
          'ml3x_num: 带符号十进制文本写进 ST_BUF (先四个 NUL, 负号, 十位循环, 个位; 最多 "-11" / "127"); 调用 4 处 = 旋钮 4 / 6 / 1 / 8')
    # cs14: 垫的压力事件吞掉, 什么都不发 (原厂每几毫秒送一次压力 = 0; 垫要像琴键)
    check(len(find_seq(dual_c, 'cmp r3, #3', 'beq ml3x_pad_ret', 'ml3x_pad_rel:')) == 1 and 'ml3x_pad_pressure' not in dual_c
          and not [v for _, _, v in plain_numbers('ml3x_dual.S') if v == 0xA0],
          'cs14: 压力事件 (类型 3) 吞掉不发复做触后 (模块里没有 0xA0 状态字节)')
    step = [
        ('ml3x_step:', 'push {r4, r5, r6, r7, lr}', 'sub sp, #4', 'mov r5, r0', 'ldr r3, =MGRLIT', 'ldr r3, [r3]', 'ldr r3, [r3, #0x1C]', 'mov r0, r3',
         'adds r0, #0x72', 'ldr r3, =QEMPTY', 'blx r3', 'cmp r0, #0', 'beq .Lquiet'),
        ('ldr r0, =OBJ', 'movs r1, #0x22', 'ldr r3, =GETB', 'blx r3', 'cmp r0, #13', 'ble .Lst2', 'movs r0, #13', '.Lst2:', 'adds r0, r0, r5', 'cmp r0, #1',
         'bge .Lsw1', 'movs r0, #13', '.Lsw1:', 'cmp r0, #13', 'ble .Lsw2', 'movs r0, #1', '.Lsw2:', 'mov r6, r0', 'ldr r3, =ml3x_apply', 'blx r3'),
        ('movs r0, #MARK_C', 'mov r1, r6', 'bl ml3x_mark'),
        ('ldr r0, =ml3x_chord_names', 'movs r1, #CHORD_NAME_LEN', 'muls r1, r6', 'adds r2, r0, r1', 'ldr r1, =str_ctype', 'bl ml3x_popup', 'movs r0, #1', 'b .Lsout',
         '.Lquiet:', 'movs r0, #0', '.Lsout:', 'add sp, #4', 'pop {r4, r5, r6, r7, pc}'),
    ]
    check(all(len(find_seq(cs1_c, *lines)) == 1 for lines in step) and cs1_c.count('=ml3x_chord_names') == 1 and cs1_c.count('=QEMPTY') == 1,
          'ml3x_step(r0 = +-1) -> r0 = 1 做了 / 0 没做: 先查键盘音符队列 (不空 -> 0) -> 类型 = min(B[0x22],13) + 步, 环绕到 1..13 -> ml3x_apply -> '
          '标记 C = 新类型 -> 弹窗 "Chord Type" / 名称表 + 类型 * CHORD_NAME_LEN; 音符队列的检查只在这一处 (QEMPTY 字面量全模块一次)')
    enc12 = [find_seq(cs1_c, 'ml3x_enc12:', 'push {r4, r5, r6, r7, lr}', 'sub sp, #4', 'movs r0, #TAG_ENC12', 'bl ml3x_probe', 'ldr r0, =OBJ', 'movs r1, #0',
                      'ldr r3, =GETS', 'blx r3', 'cmp r0, #0', 'beq .Lorig'),
             find_seq(cs1_c, 'ldr r0, =OBJ', 'movs r1, #0x1B', 'ldr r3, =GETP', 'blx r3', 'sxtb r6, r0', 'cmp r6, #0', 'beq .Ldone',
                     'cmp r6, #0x40', 'beq .Ldone', 'movs r5, #1', 'cmp r6, #0', 'blt .Lneg', 'cmp r6, #0x7F', 'beq .Lneg', 'cmp r6, #0x3F', 'beq .Lneg',
                     'b .Lhave', '.Lneg:', 'rsbs r5, r5, #0', '.Lhave:', 'mov r0, r5', 'bl ml3x_step', '.Ldone:', 'ldr r3, =RET1', 'add sp, #4',
                      'pop {r4, r5, r6, r7}', 'add sp, #4', 'bx r3', '.Lorig:', 'ldr r3, =ORIG_ENC', 'add sp, #4', 'pop {r4, r5, r6, r7}', 'add sp, #4', 'bx r3')]
    check([len(x) for x in enc12] == [1, 1] and calls(cs1_c, 'ml3x_popup') == 1,
          'FUN_08023F80 表项 12 (Shift 组合键里的主旋钮): 和弦模式没开 -> 原厂 0x08024054; 否则由 param[0x1B] 的符号定步 (0 / 0x40 = 没转; 0x3F / 0x7F / 负 = 左) '
          '-> 同一个 ml3x_step (音符队列的检查在那里), 结果吞 -> RET1; 两条出口都丢掉 FUN_08023F80 存的 lr')
    names_ok = [len(n) < L.CHORD_NAME_LEN for n in L.CHORD_NAMES]
    check(all(names_ok) and L.CHORD_NAMES[0] == b'Off' and L.CHORD_NAMES[13] == b'User' and len(L.CHORD_NAMES) == 14,
          '名称表 14 格 (槽 0 Off, 槽 13 User), 每格存得下 (CHORD_NAME_LEN = %d)' % L.CHORD_NAME_LEN)
    touch = re.findall(r'movs\s+r3,\s*#TAG_(BTN|PAD|PLAY)\s*\n\s*strb\s+r3,\s*\[r2,\s*#\(TAG - DIAG\)\]', dual_src)
    check(sorted(touch) == ['BTN', 'PAD', 'PLAY'] and dual_src.count('strb    r3, [r2, #(TAG - DIAG)]') == 3
          and L.TOUCH == {'ml3x_btn': 0x20, 'ml3x_pad': 0x30, 'ml3x_play': 0x40},
          '三个 bl 钩子体开头各写一次黑匣子 tag (TAG_BTN / TAG_PAD / TAG_PLAY = 0x20 / 0x30 / 0x40 = 到达钩子体)')
    probe = re.findall(r'movs\s+r0,\s*#(TAG_\w+)\s*\n\s*bl\s+ml3x_probe', dual_src + cs1_src)
    check(sorted(probe) == sorted('TAG_' + t for t in L.PROBE_TAG.values()),
          '六处 bl ml3x_probe 之前装入的 tag == 布局模块的 PROBE_TAG (%s)' % ' '.join(sorted(probe)))

    print('== 结构前提 (litscan 调用表, 官方载荷)')
    calls = json.load(open(LITSCAN))['calls']
    for t, label in PAD_HANDLERS:
        sites = [c[0] for c in calls if c[1] == t]
        check(len(sites) == 1 and all(DISP[0] <= s < DISP[1] for s in sites),
              'FUN_%08X (%s) 只有 1 个调用点 %s, 在分发函数 0x%08X 内' % (t, label, ['%08X' % s for s in sites], DISP[0]))
    for t, label in [(0x08023718, '旋钮/编码器路由'), (0x0801D8EC, '原始按键层'), (0x0800E284, '播放引擎'), (0x080130D4, '垫分发')]:
        sites = [c[0] for c in calls if c[1] == t]
        print('    %s FUN_%08X 的 bl 调用点: %s' % (label, t, ['%08X' % s for s in sites] or '无(经 vtable)'))
    check(not [c for c in calls if c[1] == 0x080130D4], '垫分发 FUN_080130D4 没有 bl 调用点(经 vtable 0x0802ED18 调用)')
    ents = [struct.unpack_from('<I', base, L.RELEASE_TAB - P0 + 4 * i)[0] for i in range(L.PAD_ID1 - 0xC)]
    check(ents[0] == 0x0802374C and all(e == 0x08023794 for e in ents[1:9]),
          'FUN_08023718 跳转表 %#x(不带 Thumb 位): id 0x0C -> %#x, id 0x0D..0x14 -> %#x (旋钮分支, cs9 起原样)' % (L.RELEASE_TAB, ents[0], ents[1]))

    print('== 被调用函数在 v18 里的开头(人工复核)')
    for fa, label in FUNCS:
        print('  %08X %-12s %s' % (fa, label, base[fa - P0:fa - P0 + 12].hex(' ')))
    mgr = struct.unpack_from('<I', base, 0x08036770 - P0)[0]
    print('  mgr 字面量 0x08036770 -> %#x' % mgr)
    check(base[0x0800E2D8 - P0:0x0800E2D8 - P0 + 8] == bytes.fromhex('fef79cfdc2b20192'),
          '键盘通道来源 0x0800E2D8: bl FUN_0800CE14(obj,0) ; uxtb r2,r0 ; str r2,[sp,#4]')
    check(base[0x0800E404 - P0:0x0800E404 - P0 + 12] == bytes.fromhex('0f2201990a40702149421143'),
          '0x0800E404: movs r2,#15 ; ldr r1,[sp,#4] ; ands r2,r1 ; movs r1,#0x70 ; negs r1,r1 ; orrs r1,r2 (0x90|ch)')

    print('== 垫 / 灯 / 弹窗: 原厂证据 (布局模块 STOCK / STOCK_WORDS / STOCK_TABLES, 对照 v18 镜像)')
    check(len({a for a, _r, _w in L.STOCK}) == len(L.STOCK), 'STOCK 的 %d 条字节证据地址互不重复' % len(L.STOCK))
    for addr, raw, what in L.STOCK:
        got = base[addr - P0:addr - P0 + len(bytes.fromhex(raw))]
        check(got == bytes.fromhex(raw), '%08X: %s == 记录的字节  (%s)' % (addr, got.hex(), what))
    for addr, val, what in L.STOCK_WORDS:
        got = struct.unpack_from('<I', base, addr - P0)[0]
        check(got == val, '[%08X] = %08X == 布局模块的值  (%s)' % (addr, got, what))
    for tab, first, branch, what in L.STOCK_TABLES:
        ents = [struct.unpack_from('<I', base, tab - P0 + 4 * i)[0] for i in range(first + L.PAD_ID1)]
        check(all(ents[L.PAD_ID0 - first + k] == branch for k in range(L.PAD_N)) and ents[L.PAD_ID0 - 1 - first] != branch
              and ents[L.PAD_ID1 - first] != branch,
              '表 %08X (%s, 不带 Thumb 位): id %#x..%#x -> %#x, 两个邻座 -> 别处 (%#x / %#x)' % (
                  tab, what, L.PAD_ID0, L.PAD_ID1 - 1, branch, ents[L.PAD_ID0 - 1 - first], ents[L.PAD_ID1 - first]))

    print('== 和弦规则模型 (与 ml3x_chord 同一算法)')
    tab = parse_chord_tab()
    check(len(tab) == 12 and all(tab[t][1][0] == 1 + sum(1 for x in tab[t][1][1:] if x) for t in tab),
          'chord_tab 12 种类型, 首音程 0')

    def row(t, B):
        return ' | '.join('%d:%s' % (i + 1, ' '.join(nn(x) for x in chord_model(i, 0, 0, B, t))) for i in range(7))
    for t in (3, 4, 7, 8, 9, 10, 11, 12):
        print('    %-5s n=%d  以 C 为宫(顺阶): %s' % (tab[t][0], tab[t][1][0], row(t, tab[t][1])))
    for t in (1, 2, 5, 6):
        print('    %-5s n=%d  以 C 为宫(平行): %s' % (tab[t][0], tab[t][1][0], row(t, tab[t][1])))
    user = [6, 0, 4, 7, 11, 14, 17]
    print('    %-5s n=%d  的 B[] 交给模型: %s' % ('User', user[0], row(13, user)))
    want = [
        ((0, 0, 0, tab[3][1], 3), [48, 52, 55], 'C 大调 I = C3 E3 G3'),
        ((3, 0, 0, tab[7][1], 7), [53, 57, 60, 64], 'C 大调 IV maj7 = F3 A3 C4 E4'),
        ((6, 0, 0, tab[7][1], 7), [59, 62, 65, 69], 'C 大调 VII maj7 = B3 D4 F4 A4'),
        ((3, 0, 0, tab[12][1], 12), [53, 56, 60, 63, 67, 70], 'C 小调 iv min11 = F3 Ab3 C4 Eb4 G4 Bb4'),
        ((0, 0, 0, tab[4][1], 4), [48, 51, 55], 'C 小调 i = C3 Eb3 G3'),
        ((4, 0, 0, user, 13), [55, 59, 62, 66, 69, 72], 'User 类型 V 级(大调根音 G, 音程 0 4 7 11 14 17) = G3 B3 D4 F#4 A4 C5'),
        ((0, 2, 0, tab[3][1], 3), [72, 76, 79], '垫八度 +2: I = C4 E4 G4'),
        ((0, 0, 2, tab[3][1], 3), [50, 54, 57], '移调 +2 (D 大调) I = D3 F#3 A3'),
        ((6, 4, 11, tab[11][1], 11), [118, 121, 124], '垫八度 +4 移调 +11 的 VII 级 maj11: 超过 127 的音被丢掉, 剩 3 个'),
    ]
    for args, exp, label in want:
        got = chord_model(*args)
        check(got == exp, '%s -> %s' % (label, ' '.join(nn(x) for x in got)))

    print('== 旋钮模型 (与 ml3x_enc 同一算法; 事件 = 控制器 id, 增量, Shift, tick ms, [正常屏幕态, 和弦模式开, 音符队列空])')
    events = [(0x0C, 1, 0, 0),                     # 双键盘关 + 和弦模式关: 原样
              (0x0C, 1, 0, 1, True, True),           # 和弦模式开, 不按 Shift: 和弦+1
              (0x0C, -1, 1, 2, True, True),           # 按 Shift: 原样
              (0x0C, 1, 0, 3, True, True, False),     # 上一步之后 150 ms 内: 吞 (步窗口先判)
              (0x0C, 0, 0, 4, True, True),           # 增量 0: 吞
              (0x0D, 1, 1, 10),                      # 右: 开, 窗口到 2010
              (0x0D, 1, 0, 20),                      # 窗口内, 不按 Shift: 吞
              (0x0D, 1, 0, 2010),                    # tick == 窗口终点: 原样
              (0x0D, -1, 1, 3000),                   # 左: 关, 窗口到 5000
              (0x0D, -1, 1, 3100),                   # 窗口内: 吞
              (0x0D, 5, 1, 6000),                    # 右: 开, 窗口到 8000
              (0x0D, 0, 1, 6100),                    # 窗口内: 吞
              (0x0D, 0, 1, 9000),                    # 增量 0: 吞, 不开窗口
              (0x0D, 1, 0, 9001),                    # 紧接着不按 Shift: 原样 (上一个没开窗口)
              (0x0D, -3, 1, 9002, False),            # 不在正常屏幕态: 原样
              (0x0A, 1, 1, 9100),                    # 别的控制器: 原样
              (0x0C, -1, 0, 9200)]                   # 双键盘开着 (第 11 个事件之后), 不按 Shift: 和弦-1
    got, dual = knob_model(events)
    exp = ['原样', '和弦+1', '原样', '吞', '吞', '右', '吞', '原样', '左', '吞', '右', '吞', '吞', '原样', '原样', '原样', '和弦-1']
    check(got == exp and dual, 'id / 增量 / Shift / tick 序列 -> %s, 双键盘 %s%s' % (
        ' '.join(got), '开' if dual else '关', '' if got == exp else '  <-- 应为 ' + ' '.join(exp)))
    check(knob_model([(0x0D, 1, 0, 0), (0x0D, -2, 0, 5), (0x0D, 1, 1, 9, False)]) == (['原样'] * 3, False)
          and knob_model([(0x0D, 0, 1, 0)]) == (['吞'], False),
          '不按 Shift / 不在正常屏幕态 = 旋钮 1 全交原厂 (不开窗口); 按住 Shift 增量 0 = 吞, 不开窗口')
    if L.ENC_CW == 1:
        check(knob_model([(0x0D, -1, 1, 0), (0x0D, 1, 1, 3000)], True) == (['左', '右'], True), '右转 = 正增量 (ENC_CW = +1): 增量 -1 关, +1 开')
    print('== 结论: %s (%d 项)' % ('全部通过' if state['ok'] else '有失败项', state['n']))
    return 0 if state['ok'] else 1


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:2]) or 0)

#!/usr/bin/env python3
"""Mutation test: every "typo" in the table below is written into the sources for one build; each build must be
stopped by a gate (non-zero exit code, no image and no stamp left behind).  Afterwards the sources are
restored, the image is rebuilt and its sha256 compared with the one from before.  This proves that the gates
really look at the code, not just at their own models.

    python3 tools/mutate.py --check     only check the table: every "original" text must occur exactly once in the sources
    python3 tools/mutate.py             run all mutants (20-30 min; do not edit the sources, build or flash meanwhile)

Before a source is changed a <file>.mutbak copy is written; any exception restores; .mutbak files left by a killed
run are restored first at the next start (that run then stops: rebuild and compare first)."""
import glob
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ml3x_paths import ROOT, SRC as FW, TOOLS as FWTOOLS, image_path, stamp_path

L, S, D, C = FWTOOLS + 'ml3x_layout.py', FW + 'ml3x_diag.S', FW + 'ml3x_dual.S', FW + 'ml3x_chordsel.S'
LD = FW + 'ml3x.ld'
IMAGE, STAMP = image_path('dual'), stamp_path('dual')
GOOD = "8e59f3e2042fe477a8daac7b9476c831942adf8dbd319d4de0216f8777214b0e"     # 源文件正确时构建出来的 cs14 镜像 (布局/汇编/链接脚本一改就要更新)
MUTS = [
    ('布局: DFSR 地址 +4', L, '0xE000ED0C, 0xE000ED30, 0xE000EDF0', '0xE000ED0C, 0xE000ED34, 0xE000EDF0'),
    ('布局: 对齐移位写成 30 (保留的是最高两位)', L, 'INS_ALIGN_SHIFT = 2 ', 'INS_ALIGN_SHIFT = 30'),
    ('布局: flash 区号移位写成 13 (0x08000000 >> 18 其实是 1 << 9)', L, 'INS_ID_SHIFT = 9 ', 'INS_ID_SHIFT = 13'),
    ('布局: thunk 地址 +4', L, "'ml3x_pad': 0x08013164", "'ml3x_pad': 0x08013168"),
    ('布局: thunk 字节改一位', L, "'08b4024b9c46103808bc6047'", "'08b4024b9c46103808bc6045'"),
    ('汇编: PC 在 flash 之外也去读 (去掉范围判断)', S, '    cmp     r3, r1\n    bne     4f                      /* outside the flash: no read (this handler must not fault) */\n', '    cmp     r3, r1\n'),
    ('汇编: 裸的移位数 30', S, '    lsrs    r2, r2, #INS_ALIGN_SHIFT\n    lsls    r2, r2, #INS_ALIGN_SHIFT', '    lsrs    r2, r2, #30\n    lsls    r2, r2, #INS_ALIGN_SHIFT'),
    ('汇编: 单符号分支漏 mov r0,r2', S, 'ml3x_sym_one:                      /* r2 = the value of a one-symbol field: its bits above the symbol are dropped */\n    movs    r3, #((1 << SYMBITS) - 1)\n    ands    r2, r3\n    mov     r0, r2\n', 'ml3x_sym_one:\n    movs    r3, #((1 << SYMBITS) - 1)\n    ands    r2, r3\n'),
    ('汇编: 初始化用字存储清 tag (把 +9 的挂起字节一起清掉)', S, '    strb    r2, [r0, #TAG - DIAG]       /* no hook yet', '    str     r2, [r0, #TAG - DIAG]       /* no hook yet'),
    ('汇编: DFSR 读成 ICSR', S, '    ldr     r0, =FDFSR\n    ldr     r2, =DFSR\n', '    ldr     r0, =FDFSR\n    ldr     r2, =ICSR\n'),
    ('汇编: DHCSR 读成 DFSR', S, '    ldr     r1, =DHCSR\n', '    ldr     r1, =DFSR\n'),
    ('汇编: 挂起异常号取错位 (ISRPENDING)', S, '    lsrs    r2, r2, #ICSR_VECTPENDING_BIT   /* VECTPENDING', '    lsrs    r2, r2, #ICSR_ISRPENDING_BIT   /* VECTPENDING'),
    ('汇编: xPSR 标志移位取错 (T 位)', S, '    lsrs    r2, r2, #XPSR_FLAGS_SHIFT\n    b       ml3x_sym_one', '    lsrs    r2, r2, #XPSR_T_BIT\n    b       ml3x_sym_one'),
    ('汇编: 指令字存到 DFSR 的位置', S, '5:  ldr     r0, =FINS\n    str     r2, [r0]\n', '5:  ldr     r0, =FDFSR\n    str     r2, [r0]\n'),
    ('布局: 垫 1 的 id 写成 0x1C (cs4-cs6 的错)', L, 'PAD_ID0 = 0x1E                  #', 'PAD_ID0 = 0x1C                  #'),
    ('布局: 颜色函数地址 +2', L, 'LEDLOOKUP = 0x0800D07D', 'LEDLOOKUP = 0x0800D07F'),
    ('布局: 弹窗函数地址 -2', L, 'POPUP2 = 0x08021625', 'POPUP2 = 0x08021623'),
    ('布局: "垫按住"位偏移写成 0xD0', L, 'KCTRL_HELD = 0xCC ', 'KCTRL_HELD = 0xD0 '),
    ('汇编: 颜色函数的地址装在 r3 上直接调用 (k 被冲掉)', D, '    blx     r12                     /* FUN_0800D07C(rgb, KCTRL, index, k) */\n', '    blx     r3\n'),
    ('汇编: 原厂"垫按住"位不清 (松开后原厂仍当它按着)', D, 'ml3x_held_clr:\n    bics    r1, r2\n', 'ml3x_held_clr:\n    bx      lr\n'),
    ('汇编: 回原厂代码时不恢复 r4-r7 / lr', D, "    pop     {r4, r5, r6, r7}        /* the stock's r4-r7 */\n    pop     {r2}                    /* the slot pushed as lr = 0x080130DD (v6-M cannot pop lr) */\n    mov     lr, r2\n", '    add     sp, #20\n    pop     {r2}\n    mov     lr, r2\n'),
    ('汇编: 弹窗辅助函数第 4 个参数传 0 (所有弹窗都变了)', D, '    mov     r12, r3                 /* the function address: r3 is the 4th argument */\n    movs    r3, #1\n', '    mov     r12, r3                 /* the function address: r3 is the 4th argument */\n    movs    r3, #0\n'),
    ('汇编: 弹窗辅助函数不恢复 r1 (调用者的行 1 被冲掉)', D, 'ml3x_popup:\n    push    {r1, lr}\n', 'ml3x_popup:\n    push    {lr}\n'),
    ('汇编: 弹窗之后不取 tick (终点 = HOLD_MS, 窗口立刻过期)', D, "    bl      ml3x_popup               /* the stock's two-line popup: r1 = line 1, r2 = line 2 */\n    bl      ml3x_tick                /* -> r0 = tick (ms) */\n", "    bl      ml3x_popup               /* the stock's two-line popup: r1 = line 1, r2 = line 2 */\n"),
    ('汇编: 窗口判定用的 tick 桩地址当成函数直接调 (TICKP 是指针, 应间访)', D, 'ml3x_tick:\n    ldr     r3, =TICKP\n    ldr     r3, [r3]\n', 'ml3x_tick:\n    ldr     r3, =TICKP\n'),
    ('汇编: cs1 弹窗名称行距写成 5 (类型 >= 4 时名称错位)', C, '    movs    r1, #CHORD_NAME_LEN\n    muls    r1, r6\n', '    movs    r1, #5\n    muls    r1, r6\n'),
    ('汇编: cs1 弹窗两行对调', C, '    adds    r2, r0, r1\n    ldr     r1, =str_ctype\n', '    adds    r1, r0, r1\n    ldr     r2, =str_ctype\n'),
    ('汇编: cs1 不弹和弦类型 (cs4-cs7 的状态: 用户不知道选了什么)', C, '    ldr     r1, =str_ctype\n    bl      ml3x_popup\n', ''),
    ('布局: 类型 4 的名称写成 Maj (与类型 3 重名)', L, "b'5th', b'Maj', b'Min', b'sus2'", "b'5th', b'Maj', b'Maj', b'sus2'"),
    ('布局: HOLD_MS = 0', L, 'HOLD_MS = 2000', 'HOLD_MS = 0'),
    ('布局: 状态块长度没算上 ACC / POPEND', L, 'ST_SPAN = 0x60', 'ST_SPAN = 0x58'),
    ('布局: 清零循环少清一个字 (ACC / POPEND 留着旧值)', L, 'ST_ZERO_WORDS = (POPEND + 4 - HELD) // 4 ', 'ST_ZERO_WORDS = (POPEND - 4 - HELD) // 4 '),
    ('布局: HOLD_MS 没导出到汇编 (名字写错)', L, "('HOLD_MS', '%d' % HOLD_MS)", "('HOLD_MS_X', '%d' % HOLD_MS)"),
    ('汇编: 关的分支漏了 b ml3x_enc_show, 掉进开的分支 (关不掉)', D, '    b       ml3x_enc_show\n', ''),
    ('汇编: 弹窗之后不记窗口终点 (保持窗口失效)', D, '    str     r0, [r5, #(POPEND - ST)]\n', ''),
    ('汇编: 通路径不还调用者的 r3 (模拟器抓到的真偏差)', D, '    mov     r3, r12', '    mov     r3, r3'),
    ('汇编: 通路径不重做 movs r6,r1 (原厂拿到错的 id)', D, 'ml3x_enc_pass:\n    movs    r4, r0\n    movs    r6, r1\n', 'ml3x_enc_pass:\n    movs    r4, r0\n'),
    ('汇编: 吞掉的出口少丢 8 B 原生填充 (栈错位, 回到垃圾地址)', D, '    add     sp, #(32 + 8)\n', '    add     sp, #32\n'),
    ('汇编: 主旋钮半字读成无符号 (S[0] 负数时当成关)', D, '    ldrsh   r3, [r3, r2]\n', '    ldrh    r3, [r3, r2]\n'),
    ('布局: 主旋钮 id 错成 0x0C / 0x0E', L, 'ENC_MAIN, ENC_KNOB1 = 0x0C, 0x0D', 'ENC_MAIN, ENC_KNOB1 = 0x0C, 0x0E'),
    ('布局: ENC_CW 没导出到汇编 (名字写错)', L, "('ENC_CW', '%d' % ENC_CW)", "('ENC_CW_X', '%d' % ENC_CW)"),
    ('布局: H1 挂回旧位置', L, "'ml3x_enc': 0x080132F0,", "'ml3x_enc': 0x08023794,"),
    ('布局: 清零循环少清一个字 (POPEND 留着旧值)', L, 'ST_INIT_WORDS = (POPEND - ST) // 4 + 1', 'ST_INIT_WORDS = (POPEND - ST) // 4'),
    ('汇编: 压力事件当成松开 (按住垫时音被关掉)', D, '    cmp     r3, #3\n    beq     ml3x_pad_ret', '    cmp     r3, #3\n    beq     ml3x_pad_rel'),
    ('汇编: 主旋钮走一步之后不记步窗口终点 (快转照旧跳类型)', D, '    adds    r0, r3\n    str     r0, [r5, #(STEPP - ST)]  /* until then no further chord step', '    adds    r0, r3\n    /* until then no further chord step'),
    ('汇编: 旋钮弹窗之后不记步窗口终点 (一格跳好几格)', D, '    str     r0, [r5, #(STEPP - ST)] /* like knob 2', '    /* like knob 2'),
    ('汇编: 旋钮不判步窗口 (一格跳好几格)', D, '    cmp     r0, r3\n    blo     8f                /* within STEP_MS of it', '    cmp     r0, r3\n    /* within STEP_MS of it'),
    ('汇编: 旋钮步窗口比错方向 (窗口外吞, 窗口内步进)', D, '    blo     8f                /* within STEP_MS of it', '    bhs     8f                /* within STEP_MS of it'),
    ('布局: STEP_MS = 0 (没有步窗口)', L, 'STEP_MS = 150 ', 'STEP_MS = 0 '),
    ('布局: STEPP 偏移写成 92 (压到旋钮 1 的窗口终点)', L, 'STEPP = ST + 88 ', 'STEPP = ST + 92 '),
    ('布局: 回读第 4 段末尾写回 0x08037800 (漏掉溢出的代码)', L, '(0x08037000, 0x08038000)]', '(0x08037000, 0x08037800)]'),
    ('链接脚本: 黑匣子节挪到 0x08038400', LD, '    . = 0x08038000;', '    . = 0x08038400;'),
    ('布局: 垫八度标记字母写成 U', L, 'MARK_D, MARK_P, MARK_C = 0x44, 0x50, 0x43', 'MARK_D, MARK_P, MARK_C = 0x44, 0x55, 0x43'),
    # ---- cs14
    ('汇编: 旋钮增量 0 也走一步 (没方向的事件改成参数)', D, '    cmp     r4, #0\n    beq     8f                /* no direction */', '    cmp     r4, #0\n    bne     8f                /* no direction */'),
    ('汇编: 旋钮按住 Shift 也归我们 (原厂 Shift 功能又回来)', D, '    lsls    r3, r3, #9              /* bit 22 -> N */\n    bmi     8f', '    lsls    r3, r3, #10             /* bit 22 -> N */\n    bmi     8f'),
    ('汇编: 旋钮 5 的分派接错 (走键盘八度)', D, '    cmp     r6, #5\n    beq     ml3x_k_poct', '    cmp     r6, #5\n    beq     ml3x_k_koct'),
    ('汇编: 旋钮 5 改八度不关响着的垫 (旧八度上的音挂着)', D, '    bl      ml3x_alloff             /* the sounding chords sit at the old octave: off with them */', '    nop'),
    ('汇编: 旋钮 5 下限写成 0 (-1..-4 夹不住)', D, '    rsbs    r1, r1, #0              /* -4 (was movs r1, #0 = 0: the low clamp never held) */', '    movs    r1, #0'),
    ('汇编: 旋钮 5 标记用被 ml3x_poct 冲掉的 r0 (模拟器抓到的真错)', D, '    mov     r2, r0\n    ldrb    r0, [r5, #(POCT - ST)]\n    sxtb    r0, r0\n    adds    r1, r0, #4              /* marker: the octave + 4 */\n    movs    r0, #MARK_P', '    mov     r2, r0\n    adds    r1, r0, #4\n    movs    r0, #MARK_P'),
    ('汇编: 旋钮 6 调的是转调 (组号 1)', D, '    movs    r1, #0                  /* group 0 = keyboard octave */', '    movs    r1, #1                  /* group 0 = keyboard octave */'),
    ('汇编: 旋钮 1 调的是键盘八度 (组号 0)', D, '    movs    r1, #1                  /* group 1 = transpose */', '    movs    r1, #0                  /* group 1 = transpose */'),
    ('汇编: 旋钮 1 改转调不关响着的垫', D, '    bl      ml3x_alloff             /* the sounding chords sit at the old transpose: off with them */', '    nop'),
    ('汇编: 转调标记偏置写成 11', D, '    adds    r1, #12                 /* marker: the transpose + 12 */', '    adds    r1, #11                 /* marker: the transpose + 12 */'),
    ('汇编: 键盘八度标记偏置写成 5', D, '    adds    r1, #4                  /* marker: the octave + 4 */', '    adds    r1, #5                  /* marker: the octave + 4 */'),
    ('汇编: 旋钮 8 的力度不存 (垫还是旧力度)', D, '    strb    r0, [r5, #(VEL - ST)]\n    adds    r1, r0, #0', '    adds    r1, r0, #0'),
    ('汇编: 旋钮 8 下限写成 0 (力度能调到 0 = Note On 当成 Note Off)', D, '    movs    r1, #VEL_MIN\n    movs    r2, #VEL_MAX', '    movs    r1, #0\n    movs    r2, #VEL_MAX'),
    ('汇编: 力度弹窗标记写成 K (监听器按键盘八度显示)', D, '    movs    r0, #MARK_V', '    movs    r0, #MARK_K'),
    ('汇编: 模式里不关原厂和弦 / 琶音模式 (垫模式 != 0 也跳过原厂 FUN_08021288)', D, '    cmp     r2, #0\n    beq     9f                      /* the stock', '    cmp     r2, #0\n    b       9f                      /* the stock'),
    ('汇编: 调完 FUN_08021288 后拿返回地址当模式开关 (Z 错, 事件误交原厂)', D, '    ldr     r2, =FON                /* r3 is the return address now: read the flag back */\n    ldr     r3, =ST4\n    ldr     r3, [r3]\n', '    ldr     r2, =FON\n'),
    ('汇编: 音数弹窗少加 CNT_MIN (显示 1..4)', D, '    adds    r0, #CNT_MIN\n    adds    r1, r0, #0', '    adds    r1, r0, #0'),
    ('汇编: 旋钮弹窗后的步窗口 = tick + HOLD_MS (又回到 2 秒一格)', D, '    adds    r0, r3\n    str     r0, [r5, #(POPEND - ST)]\n    subs    r0, r3\n', '    adds    r0, r3\n    str     r0, [r5, #(POPEND - ST)]\n'),
    ('汇编: 主旋钮在原厂和弦模式关 / 双键盘关时也选类型', D, "    bne     7f               /* neither chord mode nor dual keyboard: the stock's main encoder */", "    beq     7f               /* neither chord mode nor dual keyboard: the stock's main encoder */"),
    ('汇编: hold 键以外的按键也吞 (Oct 键失灵)', D, '    cmp     r2, #HOLD_ID\n    bne     ml3x_btn_pass', '    cmp     r2, #HOLD_ID\n    beq     ml3x_btn_pass'),
    ('汇编: 吞 hold 时对象状态写到 +12', D, '    strb    r1, [r0, #13]           /* what the stock does last', '    strb    r1, [r0, #12]           /* what the stock does last'),
    ('汇编: H2 模式判定反了 (模式外吞 hold, 模式内 hold 交原厂)', D, '    cmp     r3, r2\n    bne     ml3x_btn_pass', '    cmp     r3, r2\n    beq     ml3x_btn_pass'),
    ('汇编: Shift+垫 3 (切程序) 也吞 = 进了模式出不来', D, '    cmp     r1, #PAD_PROG\n    beq     ml3x_spad_pass            /* Shift+pad 3', '    cmp     r1, #PAD_PROG\n    bne     ml3x_spad_pass            /* Shift+pad 3'),
    ('汇编: 吞 Shift+垫 时栈少收 4 字节 (回调用者时 sp 错位)', D, "    add     sp, #44                 /* the stock's own", "    add     sp, #40                 /* the stock's own"),
    ('汇编: 吞 Shift+垫 返回 0 (原厂当成没处理)', D, '    movs    r0, #1                  /* handled, as the stock returns', '    movs    r0, #0                  /* handled, as the stock returns'),
    ('汇编: Shift+垫 透传时读错对象字节', D, '    ldrb    r0, [r0, #0x13]        /* the two replaced instructions */', '    ldrb    r0, [r0, #0x12]        /* the two replaced instructions */'),
    ('汇编: Shift+垫 透传时比较值写成 1', D, '    cmp     r0, #0\n    bx      lr                      /* -> 0x08024B2E */', '    cmp     r0, #1\n    bx      lr                      /* -> 0x08024B2E */'),
    ('汇编: 模式判定反了 (别的程序开双键盘, 用户程序 1 关)', D, '    ldr     r3, =FOFF             /* any other program: off */', '    ldr     r3, =FON             /* any other program: off */'),
    ('汇编: 离开模式时不清垫模式 (垫还出和弦)', D, '    ldr     r2, =S29\n    strh    r1, [r2]', '    ldr     r2, =S29'),
    ('汇编: 开关原本是关时不写 S[0x29] (清零分支被跳过)', D, '    cmp     r1, r2\n    bne     2f                      /* was off, is off */', '    cmp     r1, r2\n    beq     2f                      /* was off, is off */'),
    ('汇编: 模式返回的标志用错寄存器 (永远算没开)', D, '    cmp     r3, r2                  /* Z = the dual keyboard mode is on */', '    cmp     r0, r2                  /* Z = the dual keyboard mode is on */'),
    ('汇编: ml3x_field 旧值不掩码 (高位字段算进来; 模拟器抓到的真错)', D, "    ands    r2, r0                  /* the old value = the field's own bits only (without this every field above counted in: 0 -> 2) */", '    nop'),
    ('汇编: ml3x_field 掩码跟着移位的方向反了', D, "    lsrs    r0, r1                  /* ... shifted along: the field's own bits (r1 = the shift is kept by lsrs) */", '    lsls    r0, r1'),
    ('汇编: ml3x_field 到顶不回 0 (音数 / 调一路涨出字段)', D, '    subs    r2, r2, r0              /* at the limit: from 0 */', '    adds    r2, r2, r0              /* at the limit: from 0 */'),
    ('汇编: 主旋钮和弦模式开时反而不选类型', D, "    bne     ml3x_enc_ctype           /* the stock's chord mode is on */", "    beq     ml3x_enc_ctype           /* the stock's chord mode is on */"),
    ('监听器: 转调标记偏置写错 (转调按 -12 显示)', FWTOOLS + 'mididump.py', "MARK_BIAS = {'P': 4, 'K': 4, 'T': 12}", "MARK_BIAS = {'P': 4, 'K': 4, 'T': 24}"),
    ('监听器: 键盘八度标记偏置写错', FWTOOLS + 'mididump.py', "MARK_BIAS = {'P': 4, 'K': 4, 'T': 12}", "MARK_BIAS = {'P': 4, 'K': 5, 'T': 12}"),
    ('汇编: 模式判定 == 写成 > (用户程序 1 算关, DJ 开双键盘)', D, '    cmp     r2, #PROG_DUAL', '    cmp     r2, #PROG_DUAL\n    bhi     1f'),

    # ---- cs16: the scale mode (knob 7 = PACK bits 4..6; the pads build their chords on the chosen scale)
    ('汇编: 调式: 换调式前不把响着的和弦关掉 (旧调的和弦一直响)', D, 'ml3x_k_mode:\n    mov     r0, r5\n    bl      ml3x_alloff\n', 'ml3x_k_mode:\n'),
    ('汇编: 调式: 档位不右移 (PACK 整个字节当调式号: 查到表外)', D, '    lsrs    r0, #MODE_SHIFT         /* -> the mode 0..MODE_N-1 (bit 7 of PACK stays 0) */', '    nop'),
    ('汇编: 调式: ml3x_chord 不换音阶表 (旋钮只改弹窗, 垫不变)', D, "    adds    r3, r3, r0\n    str     r3, [sp, #12]           /* scale */\n3:", "    adds    r3, r3, r0\n3:"),
    ('汇编: 调式: 档位 0 也去查表 (Type 不再跟随旋钮 2 的和弦类型)', D, "    beq     3f\n    movs    r1, #MODE_SCALE_W", "    nop\n    movs    r1, #MODE_SCALE_W"),
    ('汇编: 调式: 音阶表下标没乘每项字节数 (隔一个档取音阶)', D, "    movs    r1, #MODE_SCALE_W\n    muls    r0, r1", "    movs    r1, #MODE_SCALE_W\n    lsls    r0, #3"),
    ('汇编: 调式: 名称表下标漏乘 (弹窗永远显示 Type)', D, "    muls    r0, r3                  /* one fixed-width entry per mode */", "    nop"),
    ('汇编: 调式: 标记发的是偏移而不是档位 (监听器显示错)', D, "    adds    r1, r0, #0               /* the marker's value = the mode */", "    mov     r1, r3"),
    ('布局: 调式: Dorian 的第 7 级写还原 (11 而不是 10)', L, "(b'Dorian',     (0, 2, 3, 5, 7, 9, 10))", "(b'Dorian',     (0, 2, 3, 5, 7, 9, 11))"),
    ('布局: 调式: Lydian 的第 4 级写还原 (5 而不是 6)', L, "(b'Lydian',     (0, 2, 4, 6, 7, 9, 11))", "(b'Lydian',     (0, 2, 4, 5, 7, 9, 11))"),
    ('布局: 调式: Locrian 写成小调 (第 2 / 5 级错)', L, "(b'Locrian',    (0, 1, 3, 5, 6, 8, 10))", "(b'Locrian',    (0, 2, 3, 5, 7, 8, 10))"),
    ('布局: 调式: 字段掩码漏了最高位 (档 4..7 取不到)', L, 'MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x70, 8', 'MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x30, 8'),
    ('布局: 调式: 音阶表每项字节数写成 7', L, 'MODE_SCALE_W = 8 ', 'MODE_SCALE_W = 7 '),
    ('汇编: 调式: 第一个音不发 (beq 写成 bne: 按垫少一个音)', D, "    beq     ml3x_put_tx             /* the first note (and every other: cs15's strum delay is gone, every note goes out at once) */", '    bne     ml3x_put_tx'),

]

def anchor_pattern(a):
    """the original text of a mutant as a regular expression: every line as written, a trailing /* comment */ allowed
    (the table lists the instructions only)"""
    return ''.join(re.escape(x) + r'(?: */\*[^\n]*?\*/)?' + '\n' for x in a.split('\n')).rstrip('\n')


def build():
    for p in (IMAGE, STAMP):                    # 旧镜像和旧戳先作废: build 自己也会这么做, 这里只是不依赖它
        if os.path.exists(p):
            os.remove(p)
    for stale in glob.glob(FWTOOLS + '__pycache__/*.pyc'):     # a source changed twice within one second to the same size
        os.remove(stale)
    r = subprocess.run([sys.executable, '-I', FWTOOLS + 'build.py', 'dual'], cwd=ROOT, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def main():
    if '--check' in sys.argv:                                   # the table against the sources, no build
        srcs = {p: open(p).read() for p in (L, S, D, C, LD, FWTOOLS + 'mididump.py')}
        bad = 0
        for name, path, a, b in MUTS:
            n = len(list(re.finditer(anchor_pattern(a), srcs[path])))
            bad += n != 1
            if n != 1:
                print('!! %s: original text found %d times in %s' % (name, n, os.path.basename(path)))
        print('table: %d mutants, %d bad' % (len(MUTS), bad))
        return 1 if bad else 0
    if '--list' in sys.argv:
        for name, path, a, b in MUTS:
            print('%-64s %s' % (name, os.path.basename(path)))
        return 0
    files = (L, S, D, C, LD, FWTOOLS + 'mididump.py')
    left = [p + '.mutbak' for p in files if os.path.exists(p + '.mutbak')]
    if left:                                    # 上次被强杀: 源文件现在可能是变异态
        for p in left:
            os.replace(p, p[:-len('.mutbak')])
        print('!! 发现上次没跑完留下的备份, 已按备份恢复: %s -- 请重新构建核对后再跑' % ', '.join(left))
        return 2
    orig = {p: open(p).read() for p in files}
    for p in orig:                              # 备份先落盘, 之后任何异常都还能恢复
        open(p + '.mutbak', 'w').write(orig[p])
    missed = 0
    try:
        for name, path, a, b in MUTS:
            src = orig[path]
            # 行尾注释不参与匹配: 每条指令行后面允许跟一个 /* ... */ (变异表里只写指令)
            hits = list(re.finditer(anchor_pattern(a), src))
            assert len(hits) == 1, '%s: 要替换的原文出现 %d 次 (源文件变了 -> 更新变异表)' % (name, len(hits))
            h = hits[0]
            open(path, 'w').write(src[:h.start()] + b + src[h.end():])
            try:
                t = time.time()
                code, out = build()
            finally:
                open(path, 'w').write(src)
            left = [os.path.basename(p) for p in (IMAGE, STAMP) if os.path.exists(p)]
            gate = [ln for ln in out.splitlines() if ln.startswith('!!') or 'FAIL' in ln or 'Error' in ln or 'AssertionError' in ln]
            ok = code != 0 and not left
            missed += not ok
            print('%s  %s  (%.0f s)\n      %s' % ('拦住' if ok else '!! 没拦住', name, time.time() - t, '\n      '.join(gate[:3]) if gate else out[-300:]), flush=True)
    finally:
        for p, src in orig.items():
            open(p, 'w').write(src)
            os.remove(p + '.mutbak')
    code, out = build()
    sha = hashlib.sha256(open(IMAGE, 'rb').read()).hexdigest() if os.path.exists(IMAGE) else None
    same = all(open(p).read() == orig[p] for p in orig)
    print('\n源文件已恢复: %s; 最后重建: 退出码 %d, 镜像 sha256 %s (%s), 戳 %s' % (
        same, code, sha, '与变异前相同' if sha == GOOD else '!! 不同 (源文件变了就更新脚本里的 GOOD)', os.path.exists(STAMP)))
    print('没拦住: %d / %d' % (missed, len(MUTS)))
    return 1 if missed or code or not same or not os.path.exists(STAMP) else 0


if __name__ == '__main__':
    sys.exit(main())

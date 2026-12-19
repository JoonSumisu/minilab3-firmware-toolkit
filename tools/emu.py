#!/opt/homebrew/bin/python3
"""emu.py — 用 Unicorn(Cortex-M0 模型) 真执行最终镜像里的扩展代码, 做机器级测试。
   A. 透传一致性(双键盘关): H1 从挂钩点、H2/H3/H5 从原生函数入口进入 (cs5 起: 原生 prologue 照跑, 钩子是 prologue 之后的 bl; 垫分发函数
      另有一例经原厂 thunk 进入 = 真机上的进入路径), 透传
      路径除了写黑匣子 tag 字节 (到达标记 0x20/0x30/0x40) 不碰任何东西 —— 跑到原生第一条 bl 的被调函数入口 (H2: 监听者 0 个时跑到
      返回点), v18(没挂钩) 从同一入口跑出来的全部寄存器 r0-r12 / sp / lr / xPSR 和整个 RAM 必须一字不差 (例外只有 dead_at 证明
      原生在续体处写之前不读的 caller-saved 寄存器); H1 (旋钮钩子里有探针) 跑到续体首地址, 内存只许状态块 + 黑匣子块不同。
      cs9 起 H1 也是原生 prologue 之后的 bl (FUN_080132EC 入口 -> 挂钩点 0x080132F0): 四个 bl 钩子都从原生函数入口进入。
   B. 行为(双键盘开 / cs1 / cs9 的旋钮: Shift + 旋钮 1 按事件值 (增量) 的符号开关双键盘 + 弹窗保持窗口; 没按 Shift 的主旋钮在
      原厂和弦模式开 / 双键盘开时选和弦类型): 我们调用的原生函数用桩代替(桩按 AAPCS 破坏 r0-r3 / ip; 取值/写值函数按真实公式读写内存),
      检查最终停在哪、栈指针是否复原、r4-r7 是否保住、发出的 MIDI (含标记) / 点灯 / 状态块内容 / 弹窗 (两行文字) / 原厂
      "垫按住"位 (KCTRL+0xCC): 原厂垫灯颜色函数 FUN_0800D07C 的桩按灯号写出 3 个颜色字节 (模型: 灯号*5 + 0,1,2), LED 置位函数
      FUN_0800E954 的桩记录 (LED 对象, 灯号 = id - 0x1A, 最终颜色); 双键盘下松开一个不是我们按下的垫 -> 回原厂代码,
      续体处 r0-r12 / sp / lr 与 v18 一致。
   C. 随机: 垫按下发出的音 == Python 模型 verify.chord_model; 松开 == 按下时记下的音。
   D. 黑匣子(cs6+): 探针保 r0-r12/sp、记 tag / 计数 / 最低 sp / 入口 sp / 双键盘标志; 一份记录发哪种 (故障 F / 回读 E / 活着 A) 在那份
      开头决定: 待发故障份数 FAULTP 优先, 其次待发回读份数 ECHOP, 否则活着/上次故障记录; 回读记录 'E' = 六个钩子处的 4 字节 + 五段
      flash 逐字求和 (ml3x_echo_calc 在每份开头从镜像读回), 必须等于从镜像字节算出来的值; 双键盘关时钩子体的到达标记 tag =
      0x20/0x30/0x40 且探针计数不动; ml3x_report 保 r1-r11/ip/sp, 每次发 12 个 CC
      (通道 16: CC 0x40+符号序号 = 7 位符号), 一条记录 51 个符号, 每条新记录发 2 份, 每 256 次钩子事件再补 1 份, 复位后 3 s 内
      什么都不发, tick 倒退(被别的东西复位了)-> 再发 2 份; ml3x_fault 记录异常栈帧 {PC, LR, xPSR, tag, SP, ICSR, r0-r3, r12, 挂起异常号|
      调试使能, DFSR, 出错地址处从 flash 读到的指令字 (PC 不在 flash 里 = INS_NONE, 不读)} + EXC_RETURN、最新的一次覆盖旧的、计数、
      关双键盘、记录从头发、写 AIRCR 复位; ml3x_nmi: SRAM 奇偶错误标志 ->
      清标志、两块 RAM 从头重写(记录类型 'r')、返回被中断的指令; 其它 NMI 走故障记录。ml3x_mark 发 2 个 CC。
      发出的符号流用 ml3record.Recorder 拼回一条记录并解码, 必须等于内存里的黑匣子块。
   地址全部取自镜像字节与 verify.HOOKS / 链接器符号表, 不手填。
   用法: venv/bin/python tools/emu.py [cs9]   (venv 里要有 unicorn)"""
import os
import random
import re
import struct
import sys

from capstone import Cs, CS_ARCH_ARM, CS_MODE_MCLASS, CS_MODE_THUMB
from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_CPU_ARM_CORTEX_M0
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
                               UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
                               UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_XPSR)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify as V
import ml3record
from verify import HOOKS, chord_model
import ml3x_layout as L          # 布局唯一真源 (RAM 块 / 记录符号 / tag / 钩子地址 / 原生栈帧): 下面一律从这里取
L.check()                        # 布局自检不过就不许跑模拟器 (与 verify 同一道闸)

FW = V.FW
APP_BASE = 0x08008800
RAM_BASE, RAM_SIZE = 0x20000000, 0x24000
ST, OBJ, SHIFTP = L.ST, 0x20000EB8, 0x20000B68
DIAG, DIAGLEN, TICKP, TICKFN = L.DIAG, L.DIAGLEN, L.TICKP, 0x080188D0      # 黑匣子块 / 系统 tick 取数函数指针与函数(报告经指针调用)
ECHOP, FAULTP, CUR, ECHO = L.ECHOP, L.FAULTP, L.CUR, L.ECHO   # 待发回读份数 / 待发故障份数 / 这份的类型 / 回读的 11 个字
ICSR, AIRCR, DFSR, DHCSR = L.ICSR, L.AIRCR, L.DFSR, L.DHCSR
SYSCFG_CFGR2, FLASH_OPTR = L.SYSCFG_CFGR2, L.FLASH_OPTR
DFSR_MODEL, DHCSR_MODEL = 0x0000016E, 0x00010001   # 模型里 DFSR / DHCSR 的已知值: DFSR 第 0 位 0 且第 8 位在 7 位符号之外; DHCSR 只有 C_DEBUGEN
DIAGM, FAULM = L.DIAGM, L.FAULM
FON, FOFF = L.FON, L.FOFF
DAW_PROG = 1                         # cs14: the DAW program (no user program) = the dual keyboard off
TAGS = L.TAGS
RET_ADDR = 0x08009DF8            # app 的 `b .` 默认中断桩: 测试里当作"调用者"的返回地址, 到这里就停
STACK_LO, STACK_HI = 0x20021000, 0x20023F00
EV, BTNOBJ = 0x20020F00, 0x20001BA0      # 垫事件结构 / Oct+ 按钮对象
S0, S2, S29, B0, B22, C0 = OBJ + 0x3D6, OBJ + 0x3DA, OBJ + 0x428, OBJ + 0x382, OBJ + 0x3C6, OBJ + 0x3CA
MIDI = 0x0800DCF4
PADREL, LEDLOOKUP, LEDSETF, POPUP2 = L.PADREL & ~1, L.LEDLOOKUP & ~1, L.LEDSETF & ~1, L.POPUP2 & ~1     # 桩挂在函数第一条指令上
KCTRL = L.KCTRL                      # 键盘/垫控制器: KPLAY = 它给 FUN_0800A7EC 的 flagbase, KLED = LED 子对象, KHELD = 两个"垫按住"字节
KPLAY, KLED, KHELD, DISP = L.KCTRL + L.KCTRL_PLAY, L.KCTRL + L.KCTRL_LED, L.KCTRL + L.KCTRL_HELD, L.DISP
PAD_ID0, PAD_IDX0 = L.PAD_ID0, L.PAD_IDX0     # 垫 1 的 id / 灯号 (垫 n: id = PAD_ID0 + n - 1, 灯号 = PAD_IDX0 + n - 1)


def colour(index, pressed):
    """模型里原厂颜色函数 FUN_0800D07C 给某个灯号的颜色; 按下 = 每个分量 << 2 (原厂垫分支的做法, ml3x_padled 补做)"""
    base = bytes([(5 * index + k) & 0xFF for k in range(3)])
    return bytes([c << 2 & 0xFF for c in base]) if pressed else base
SETS = 0x08011780                 # cs14: 原厂状态写函数 FUN_08011780(obj, S 下标, 值), 旋钮 6 / 7 经 FUN_08023364 到达
GETS, GETB, SETB, GETP, QEMPTY, ORIG_LOAD = 0x0800CCE0, 0x0800DD1C, 0x0802181C, 0x0800CE24, 0x0800DF9E, 0x080218B8
PLAY_BODY = L.SITES['ml3x_play'] + 4   # 播放引擎体桩 = 钩子后面原生自己的第一条指令 (mov r5,r8); 进来时 sp = 函数入口-20 (原生自己也是 4 mod 8)
CONT = {k: L.SITES[k] + 4 for k in ('ml3x_enc', 'ml3x_btn', 'ml3x_pad', 'ml3x_play')}   # 钩子之后原生的下一条指令
PRO = L.STOCK_FRAME                  # 三个 bl 钩子之前原生 prologue 压的栈
TOUCH = L.TOUCH                      # 钩子体一进来写的黑匣子 tag (到达标记)
FNENTRY = {k: L.SITES[k] - L.PROLOGUE[k] for k in L.PROLOGUE}   # 原生函数入口: cs9 起四个 bl 钩子都从这里进 (H1 = FUN_080132EC, 挂钩点在 prologue 之后)
ENC_ID, KN1 = L.ENC_MAIN, L.ENC_KNOB1       # 主旋钮 / 旋钮 1 的控件 id (布局): H1 只认这两个, 别的控制器不进探针直接交原厂
THUNK, THUNK_THIS = L.THUNK, L.THUNK_THIS        # 垫分发函数没有直接调用者: 原厂经这个 thunk 进入 (r3 = thunk|1 -> bx ip = 入口|1)


def entries(H):
    return dict(H, **FNENTRY)
R = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
     UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12)
NAMES = ['r%d' % k for k in range(13)] + ['sp', 'lr', 'xpsr']
S8, S10, S9, S4, S5, S6, S7 = 0xA8000001, 0xA9000002, 0xAA000003, 0xA4000001, 0xA5000002, 0xA6000003, 0xA7000004
MARKS = L.MARKERS

fails = ncheck = 0


def check(cond, msg):
    global fails, ncheck
    ncheck += 1
    if not cond:
        fails += 1
        print('  FAIL: %s' % msg)
    return cond


def cstr(uc, addr, n=64):
    out = bytearray()
    for i in range(n):
        b = uc.mem_read(addr + i, 1)[0]
        if b == 0:
            break
        out.append(b)
    return bytes(out)


def packev(type_, id_, value):
    """控制器事件 {u8 type; u16 id @+2; s16 value @+4} (FUN_080130D4 读的布局)"""
    return struct.pack('<BxHh', type_, id_, value)       # x = 对齐填充, 不占参数


def mark(letter, value):
    """ml3x_mark 发的两个 CC"""
    return [('midi', L.CCSTAT, L.CC0, MARKS[letter]), ('midi', L.CCSTAT, L.CC0 + 1, value & 0x7F)]


class Machine:
    def __init__(self, img, ram):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M0)
        uc.mem_map(0x08000000, 0x80000)
        uc.mem_map(RAM_BASE, RAM_SIZE)
        uc.mem_map(0x40010000, 0x1000)                # SYSCFG: 黑匣子读 SYSCFG_CFGR2
        uc.mem_map(0x40022000, 0x1000)                # FLASH: 黑匣子读 FLASH_OPTR
        uc.mem_map(0xE000E000, 0x1000)                # 系统控制空间: 黑匣子读 ICSR / DFSR / DHCSR, 写 AIRCR
        uc.mem_write(APP_BASE, img)
        uc.mem_write(RAM_BASE, bytes(ram))
        self.uc = uc
        self.log = []                 # 桩 / 间谍记录的调用, 按顺序
        self.mocks = {}               # 地址 -> callable(machine, [r0..r3]) -> r0 (桩按 AAPCS 破坏 r0-r3/ip 后回到 lr)
        self.stops = {}               # 地址 -> 标签 (停在这条指令之前)
        self.spies = {}               # 地址 -> callable(machine) (执行前记录, 不停)
        self.maxins = 20000
        self.writes = []               # 外设写 (地址, 字节数, 值)
        self.trace = []
        self._pef = None               # 待落实的 SYSCFG_CFGR2 写入值 (模型: SRAM_PEF 写 1 清零, Unicorn 里只是普通内存)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._on_write)

    def _on_write(self, uc, access, address, size, value, ud):
        if 0x40000000 <= address < 0x60000000 or address >= 0xE000E000:
            self.writes.append((address, size, value & 0xFFFFFFFF))
            if address == SYSCFG_CFGR2 and size == 4:
                self._pef = value & 0xFFFFFFFF

    def regs(self):
        uc = self.uc
        return [uc.reg_read(r) for r in R] + [uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_LR), uc.reg_read(UC_ARM_REG_XPSR)]

    def set_regs(self, vals):
        for r, v in zip(R, vals[:13]):
            self.uc.reg_write(r, v & 0xFFFFFFFF)
        self.uc.reg_write(UC_ARM_REG_SP, vals[13])
        self.uc.reg_write(UC_ARM_REG_LR, vals[14])
        self.uc.reg_write(UC_ARM_REG_XPSR, vals[15])

    def rd(self, addr, n):
        return bytes(self.uc.mem_read(addr, n))

    def wr(self, addr, data):
        self.uc.mem_write(addr, bytes(data))

    def u32(self, addr):
        return struct.unpack('<I', self.rd(addr, 4))[0]

    def s16(self, addr):
        return struct.unpack('<h', self.rd(addr, 2))[0]

    def run(self, start):
        uc, pc = self.uc, start
        while True:
            hit = {}

            def hook(uc, address, size, ud):
                if self._pef is not None:      # 上一条指令写了 SYSCFG_CFGR2: 写 1 清零
                    uc.mem_write(SYSCFG_CFGR2, struct.pack('<I', self._pef & ~0x100))
                    self._pef = None
                s = self.spies.get(address)
                if s:
                    s(self)
                if TRACE:
                    self.trace.append(address)
                if address in self.stops:
                    hit['stop'] = address
                    uc.emu_stop()
                elif address in self.mocks:
                    hit['mock'] = address
                    uc.emu_stop()

            h = uc.hook_add(UC_HOOK_CODE, hook)
            try:
                uc.emu_start(pc | 1, 0, count=self.maxins)
            except UcError as e:
                raise RuntimeError('emulation error %s at pc=%08X start=%08X trace=%s' % (e, uc.reg_read(UC_ARM_REG_PC), start, ' '.join('%08X' % a for a in self.trace[-400:])))
            finally:
                uc.hook_del(h)
            if 'stop' in hit:
                return 'stop', hit['stop']
            if 'mock' in hit:
                if hit['mock'] != PLAY_BODY:      # 播放引擎体 = 原生 prologue 之后 (20 B 帧), 原生自己那里也是 4 mod 8
                    check(uc.reg_read(UC_ARM_REG_SP) % 8 == 0, '原生函数入口 sp 8 对齐: %08X 处 sp = %08X' % (hit['mock'], uc.reg_read(UC_ARM_REG_SP)))
                args = [uc.reg_read(r) for r in R[:4]]
                ret = self.mocks[hit['mock']](self, args)
                uc.reg_write(UC_ARM_REG_R0, ret & 0xFFFFFFFF)
                uc.reg_write(UC_ARM_REG_R1, 0xD1CE0001)
                uc.reg_write(UC_ARM_REG_R2, 0xD1CE0002)
                uc.reg_write(UC_ARM_REG_R3, 0xD1CE0003)
                uc.reg_write(UC_ARM_REG_R12, 0xD1CE0004)
                pc = uc.reg_read(UC_ARM_REG_LR) & ~1
                continue
            raise RuntimeError('ran out of instructions from %08X, now at %08X' % (start, uc.reg_read(UC_ARM_REG_PC)))


TRACE = bool(os.environ.get('EMU_TRACE'))


def payload(path):
    return open(path, 'rb').read()[0x40:]


CALLER_SAVED = ('r0', 'r1', 'r2', 'r3', 'r12', 'lr')
CONDS = ('beq', 'bne', 'bhi', 'bls', 'bge', 'blt', 'bgt', 'ble', 'bcs', 'bcc', 'bmi', 'bpl', 'bvs', 'bvc',
         'bhs', 'blo', 'cbz', 'cbnz')


def _imm(ops):
    m = re.search(r'#(0x[0-9a-f]+)$', ops)
    return int(m.group(1), 16) if m else None


def dead_at(img, cont, limit=0x4000):
    """原生续体 cont (函数中段) 起, 这个原生函数在写之前不会读的 caller-saved 寄存器 (r0-r3 / ip / lr)。
    规则 1 (直线前缀, 永远成立): 续体到第一条控制流指令之间每条执行路径都经过, 那里"先写后读"的寄存器是死的;
       前缀末尾若是调用, 按 AAPCS ip / lr 也作废 (r0-r3 可能是参数, 仍按活的算)。
    规则 2 (整函数 backward liveness, 解得出来才用): 从续体解码到函数末 (全部分支目标都落在已解码范围里,
       末尾是返回 / 尾调用, 字面量池里的字不算指令), 调用 = r0-r3 读 (参数) 且 r0-r3 / ip / lr 作废,
       b / bx 到范围外 = 尾调用 (读 r0-r3, b 还读 lr)。
    返回 (死寄存器集合, 规则 2 是否成立)。"""
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    md.detail = True
    ins, a, tg, ok = [], cont, set(), True
    while ok and a < cont + limit and len(ins) < 6000:
        i = next(md.disasm(img[a - APP_BASE:a - APP_BASE + 4], a, count=1), None)
        if i is None:
            ok = False
            break
        ins.append(i)
        a += i.size
        m, ops = i.mnemonic, i.op_str.replace(' ', '')
        wpc = ops.startswith('pc,')                       # 写 pc (ldr / mov / add pc, ...)
        term = (m == 'pop' and 'pc' in ops) or m in ('b', 'b.w', 'b.n', 'bx') or wpc
        if m in CONDS or m in ('b', 'b.w', 'b.n'):
            t = _imm(ops)
            if t is None:
                ok = False
            else:
                tg.add(t)
        elif m in ('bx', 'push', 'pop', 'bl', 'bl.w', 'blx'):
            pass
        elif m.startswith('b') or m in ('tbb', 'tbh') or wpc:
            ok = False                                    # 跳转表 / 写 pc: 不认识的控制流
        if not ok or (term and all(x < a for x in tg)):
            break
    ok = ok and all(cont <= x < a for x in tg)
    lit = set()
    for i in ins:                                         # 字面量池 (ldr rX,[pc,#imm] 指到的字)
        if i.mnemonic.startswith('ldr') and '[pc' in i.op_str:
            t = re.search(r'#(0x[0-9a-f]+|\d+)\s*\]$', i.op_str.replace(' ', ''))
            lit.add(((i.address + 4) & ~3) + (int(t.group(1), 0) if t else 0))
    use, dfn, succ = [], [], []
    byaddr = {x.address: k for k, x in enumerate(ins)}
    for k, i in enumerate(ins):
        rd, wr = i.regs_access()
        r = {i.reg_name(x) for x in rd}
        w = {i.reg_name(x) for x in wr}
        m, ops = i.mnemonic, i.op_str.replace(' ', '')
        s, t = [k + 1] if k + 1 < len(ins) else [], byaddr.get(_imm(ops))
        if i.address in lit:
            r, w, s = set(), set(), []                    # 不是指令
        elif m in ('bl', 'bl.w', 'blx'):
            r |= set(CALLER_SAVED[:4])
            w |= set(CALLER_SAVED)
        elif m in CONDS:
            s = s + ([t] if t is not None else [])
        elif m in ('b', 'b.w', 'b.n'):
            if t is not None:
                s = [t]
            else:
                r, s = r | set(CALLER_SAVED[:4]) | {'lr'}, []       # 尾调用
        elif m == 'bx':
            if ops == 'lr':
                s = []                                    # 返回
            else:
                r, s = r | set(CALLER_SAVED[:4]), []                # 尾调用
        elif m == 'pop' and 'pc' in ops:
            s = []
        use.append(r)
        dfn.append(w)
        succ.append(s)
    live = [set() for _ in ins]
    changed = True
    while changed:
        changed = False
        for k in range(len(ins) - 1, -1, -1):
            out = set()
            for q in succ[k]:
                out |= live[q]
            new = use[k] | (out - dfn[k])
            if new != live[k]:
                live[k], changed = new, True
    dead = set(CALLER_SAVED) - live[0] if ok else set()
    for k, i in enumerate(ins):                           # 规则 1
        m = i.mnemonic
        if i.address in lit or m in CONDS or m in ('b', 'b.w', 'b.n', 'bx') or (m == 'pop' and 'pc' in i.op_str):
            break
        if m in ('bl', 'bl.w', 'blx'):
            dead |= {'r12', 'lr'} - use[k]
            break
        dead -= use[k]
        dead |= dfn[k] - use[k]
    return dead, ok


def first_bl(img, addr):
    """从 addr 线性解码到第一条 bl, 返回 (被调函数入口, 续体在调用之前读过(且未先写)的 r0-r3 = 真正的参数寄存器)"""
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    md.detail = True
    a, live = addr, []
    for _ in range(200):
        ins = next(md.disasm(img[a - APP_BASE:a - APP_BASE + 4], a, count=1), None)
        if ins is None:
            raise RuntimeError('cannot decode %08X' % a)
        rd, wr = ins.regs_access()
        for r in rd:
            n = ins.reg_name(r)
            if n in ('r0', 'r1', 'r2', 'r3') and n not in live:
                live.append(n)
        if ins.mnemonic in ('bl', 'bl.w'):
            return int(ins.op_str.replace('#', ''), 16), live
        a += ins.size
    raise RuntimeError('no bl after %08X' % addr)


def ram_diff(ma, mb, allow=None):
    """两份 RAM 不同的地址里, 不在 allow(addr) 范围内的 (最多报 4 个)"""
    return [RAM_BASE + i for i in range(RAM_SIZE) if ma[i] != mb[i] and not (allow and allow(RAM_BASE + i))][:4]


# ---------------------------------------------------------------- A. 透传一致性
def part_a(img, v18, H, seeds):
    print('A. 透传一致性 (双键盘关; 每个钩子跑随机寄存器 + 随机内存; 透传路径除了黑匣子 tag 字节必须一字不差)')
    ENTRY = entries(H)

    def h1(r, id_, delta):
        r = list(r)
        r[0], r[1], r[2] = KCTRL, id_ & 0xFFFFFFFF, delta & 0xFFFFFFFF      # FUN_080132EC(self, id, value): value = 增量
        return r

    def via_thunk(r):
        r[3] = THUNK | 1                 # 原厂调用者 FUN_0800BDB0: r3 = vtable[0] = thunk|1, blx r3
        return r
    cases = [
        ('H1 knob 1', 'ml3x_enc', None, lambda r: h1(r, KN1, 77)),
        ('H1 knob 1 left', 'ml3x_enc', None, lambda r: h1(r, KN1, -3)),
        ('H1 main encoder', 'ml3x_enc', None, lambda r: h1(r, ENC_ID, 5)),        # 和弦模式关 + 双键盘关 (下面钉死): 原样
        ('H1 knob 8', 'ml3x_enc', None, lambda r: h1(r, 0x14, 3)),
        ('H2 Oct+ press', 'ml3x_btn', (BTNOBJ, 1, 0x17), None),
        ('H2 Oct- release', 'ml3x_btn', (BTNOBJ - 0x10, 2, 0x18), None),
        ('H2 hold press', 'ml3x_btn', (BTNOBJ - 0x20, 1, 0x15), None),
        ('H3 pad 3 press', 'ml3x_pad', (KCTRL, EV, (0, PAD_ID0 + 2, 100)), None),
        ('H3 pad 8 release', 'ml3x_pad', (KCTRL, EV, (1, PAD_ID0 + 7, 0)), None),
        ('H3 pad 1 value 0', 'ml3x_pad', (KCTRL, EV, (0, PAD_ID0, 0)), None),
        ('H3 knob event', 'ml3x_pad', (KCTRL, EV, (0, 0x12, 3)), None),
        ('H3 pad via thunk', 'ml3x_pad', (KCTRL + THUNK_THIS, EV, (0, PAD_ID0 + 1, 100)), via_thunk, THUNK),   # 真机的进入路径: thunk 自己把 r0 减 0x10
        ('H5 play', 'ml3x_play', (0x200007C8, EV, None), None),
    ]
    shown = set()
    for seed in seeds:
        rnd = random.Random(seed)
        for name, fn, args, fix, *start0 in cases:
            regs = [rnd.randrange(1 << 32) for _ in range(13)]
            sp = rnd.randrange(STACK_LO, STACK_HI) & ~7
            lr = RET_ADDR | 1
            xpsr = 0x01000000 | (rnd.randrange(16) << 28)
            ram = bytearray(rnd.randrange(256) for _ in range(RAM_SIZE))
            struct.pack_into('<h', ram, S29 - RAM_BASE, 0)            # 正常界面
            struct.pack_into('<I', ram, TICKP - RAM_BASE, 0)          # 0 = 探针不取 tick
            struct.pack_into('<I', ram, SHIFTP - RAM_BASE, 0)         # Shift 没按 (cs8: 按住 Shift 时旋钮 1 归我们, 不再是透传)
            struct.pack_into('<h', ram, S0 - RAM_BASE, 0)              # 原厂和弦模式关 (cs9: 开着时没按 Shift 的主旋钮归我们)
            struct.pack_into('<I', ram, L.ST4 - RAM_BASE, FOFF)        # 双键盘关: 开关字节之外的随机内容留着
            struct.pack_into('<h', ram, L.PROG - RAM_BASE, DAW_PROG)  # cs14: 程序 = DAW: 开关按程序刷新后仍是关
            if args is not None:
                if fn == 'ml3x_btn':
                    regs[0], regs[1] = args[0], args[1]
                    ram[args[0] + 4 - RAM_BASE] = args[2]
                    ram[args[0] + 0xC - RAM_BASE] = 0                 # 监听者 0 个: 原生函数直接返回, 比到返回点
                else:
                    regs[0], regs[1] = args[0], args[1]
                    if args[2] is not None:
                        ram[EV - RAM_BASE:EV - RAM_BASE + 8] = packev(*args[2])
            if fix:
                regs = fix(regs)
            regs = regs + [sp, lr, xpsr]
            cont, start = CONT[fn], start0[0] if start0 else ENTRY[fn]
            # 比较点: H1 之后原厂接着用 r2 (movs r5,r2), 只能比到续体首; H2 监听者 0 个时原生函数不调用任何人, 比到返回点;
            # 其它比到第一条 bl 的被调函数入口。透传路径只写黑匣子 tag (到达标记), 其余指令流和 v18 相同 -> 全部寄存器 + RAM 相等;
            # 例外只有 dead_at 证明原生在续体处写之前不读的 caller-saved 寄存器 (检查用了 r2 / r3; 通路径 bx lr 回续体, lr 不再是调用者的)
            dead, cmp = set(), list(range(16))
            if fn == 'ml3x_enc':
                stop = cont
                dead, whole = dead_at(v18, cont & ~1)
                check(whole and {'lr', 'r12'} <= dead and not {'r0', 'r1', 'r2', 'r3'} & dead,
                      'H1: 原生在续体 %08X 处写之前不读 lr / ip, 但读 r0-r3 (通路径 bx lr 回续体, lr 不再是调用者的; %s)' % (
                          cont & ~1, '整函数活性分析' if whole else '直线前缀规则'))
            elif fn == 'ml3x_btn':
                stop = RET_ADDR
                dead, whole = dead_at(v18, cont & ~1)
                check('lr' in dead, 'H2: 原生在续体 %08X 处写之前不读 lr (%s)' % (cont & ~1, '整函数活性分析' if whole else '直线前缀规则'))
            else:
                stop, args_live = first_bl(v18, cont)        # 调用边界 (AAPCS) 上必须一样的: 参数寄存器 + r4-r11 + sp (+ lr)
                cmp = [int(n[1]) for n in args_live] + list(range(4, 15))
            if name not in shown:
                what = ('不比原生写之前不读的 ' + ','.join(sorted(dead))) if dead else '参数寄存器 + r4-r11 / sp / lr'
                print('   %-18s 入口 %08X -> 比较点 %08X  (%s + 整个 RAM)' % (name, start, stop, what))
                shown.add(name)
            res = []
            for img_ in (v18, img):
                m = Machine(img_, bytes(ram))
                m.stops = {stop: 'x', RET_ADDR: 'ret'}
                m.set_regs(regs)
                kind, addr = m.run(start)
                res.append((kind == 'stop' and addr == stop, m.regs(), m.uc.mem_read(RAM_BASE, RAM_SIZE)))
            (okA, ra, ma), (okB, rb, mb) = res
            if not check(okA and okB, '%s seed %d: 没到比较点 (v18 %s / 钩子 %s, 停在 %08X)' % (name, seed, okA, okB, addr)):
                continue
            bad = ['%s %08X!=%08X' % (NAMES[i], ra[i], rb[i]) for i in cmp if ra[i] != rb[i] and NAMES[i] not in dead
                   and (fn != 'ml3x_enc' or i != 15)]      # H1 (cs9): 标志也不比 -- 续体 movs r5,r2 之后是 bl, 原生不读标志
            if ma != mb:
                allow = (lambda a: ST <= a < DIAG + DIAGLEN or sp - 1024 <= a < sp) if fn == 'ml3x_enc' else ((lambda a: ST <= a < DIAG + DIAGLEN or sp - 1024 <= a < sp) if fn in ('ml3x_btn', 'ml3x_pad') else (lambda a: DIAG <= a < DIAG + DIAGLEN))
                stray = ram_diff(ma, mb, allow)
                if stray:
                    bad.append('memory differs at %s' % ' '.join('%08X' % a for a in stray))
            if fn in TOUCH:
                changed = [DIAG + i for i in range(DIAGLEN) if ma[DIAG + i - RAM_BASE] != mb[DIAG + i - RAM_BASE]]
                if not set(changed) <= {L.TAG} or mb[L.TAG - RAM_BASE] != TOUCH[fn]:
                    bad.append('黑匣子块里变了的字节 %s (应只有 +8 = %02X, 实际 %02X)' % (changed, TOUCH[fn], mb[L.TAG - RAM_BASE]))
            check(not bad, '%s seed %d: %s' % (name, seed, '; '.join(bad) or ('identical + tag = %02X' % TOUCH[fn] if fn in TOUCH else 'identical')))
    print('   %d 个种子 x %d 个入口' % (len(seeds), len(cases)))


# ---------------------------------------------------------------- B. 行为
def st_parse(m):
    b = m.rd(ST, L.ST_SPAN)
    pk = b[L.PACK - ST]            # cs14: PACK 的三个字段
    return dict(magic=m.u32(ST), flags=m.u32(L.ST4), held=b[L.HELD - ST], poct=struct.unpack_from('<b', b, L.POCT - ST)[0],
                inv=pk & 3, ncnt=((pk >> L.CNT_FSHIFT) & 3) + L.CNT_MIN, hi=pk & ~L.PACK_MASK, vel=b[L.VEL - ST], stepp=struct.unpack_from('<I', b, L.STEPP - ST)[0],
                notes=[list(b[L.NOTES - ST + 8 * i:L.NOTES - ST + 8 * i + b[L.CNT - ST + i]]) for i in range(8)], cnt=list(b[L.CNT - ST:L.CNT - ST + 8]),
                buf=bytes(b[L.ST_BUF - ST:L.ST_BUF - ST + 4]),
                popend=struct.unpack_from('<I', b, L.POPEND - ST)[0])   # cs9: 弹窗保持窗口终点 (旋钮 1 的弹窗之后 2 s)


def diag_parse(m):
    """黑匣子块 -> dict"""
    b = m.rd(DIAG, DIAGLEN)
    o = L.field_offsets()
    d = dict(magic=m.u32(DIAG), hooks=m.u32(L.HOOKS), tag=b[o['TAG']], cursor=struct.unpack_from('<H', b, o['CURSOR'])[0], minsp=m.u32(L.MINSP))
    (d['fpc'], d['pc'], d['flr'], d['xpsr'], d['ftag'], d['fsp'], d['ficsr'], d['fcnt'], d['esp'], d['fexc'], d['fdual']) = struct.unpack_from('<11I', b, o['FPC'])
    d['fr'] = struct.unpack_from('<5I', b, o['FR0'])
    d['fdfsr'], d['fins'] = struct.unpack_from('<II', b, o['FDFSR'])
    d['fpend'] = b[o['FPEND']]
    d['recs'], d['prod'], d['pflag'], d['lasttick'] = struct.unpack_from('<HHII', b, o['RECS'])
    d['echop'], d['faultp'], d['cur'] = struct.unpack_from('<HHB', b, o['ECHOP'])
    d['echo'] = list(struct.unpack_from('<%dI' % (L.NSITE + L.NRANGE), b, o['ECHO']))
    return d


def echo_expect(img, sym):
    """从镜像字节算回读记录该有的 11 个字: 六个钩子处的 4 字节 + 五段逐字求和 (范围取自镜像里的地址表)"""
    return L.echo_expect(img, sym['ml3x_echo_tab'] - APP_BASE, APP_BASE)


def echo_symbols(words):
    return L.echo_symbols(words)


def ccs_of(syms, a, b):
    return [('midi', L.CCSTAT, L.CC0 + i, syms[i]) for i in range(a, b)]


def expected_record(m):
    """黑匣子块按 ml3x_diag.S 的符号定义 (每个字 7 位一组) 截断后, ml3record.decode 应当解出来的记录"""
    d = diag_parse(m)
    b28, b21, b35, b7 = L.mask('PC'), L.mask('SP'), L.mask('LR'), L.mask('DFSR')      # r0-r3 / PC / 钩子计数 28 位, sp 21 位, LR / 指令字 35 位, DFSR 7 位
    lr35 = d['flr'] & b35
    exc = {v & b35: v for v in (0xFFFFFFF9, 0xFFFFFFFD, 0xFFFFFFF1)}        # EXC_RETURN: 返回线程 / MSP / PSP
    return {'type': 'fault' if d['fpc'] == FAULM else ('parity' if d['pflag'] else 'alive'),
            'pc': d['pc'] & b28, 'excn': d['xpsr'] & L.EXC_MASK, 't': d['xpsr'] >> L.XPSR_T_BIT & 1,
            'lr': exc.get(lr35, lr35),
            'tag': ((d['ftag'] & 0xFF) if d['fpc'] == FAULM else d['tag']) & L.TAGMASK, 'pef': bool(m.u32(SYSCFG_CFGR2) >> L.PEF_BIT & 1),
            'parity_disabled': bool(m.u32(FLASH_OPTR) >> L.PAR_BIT & 1), 'count': d['fcnt'] & L.CNT_MASK,
            'dual': bool(d['ftag'] >> L.FTAG_DUAL_BIT & 1) if d['fpc'] == FAULM else d['fdual'] == FON,
            'sp': d['fsp'] & b21, 'entry_sp': d['esp'] & b21,
            'min_sp': d['minsp'] & b21, 'vectactive': d['ficsr'] & L.EXC_MASK, 'isrpending': bool(d['ficsr'] >> L.ICSR_ISRPENDING_BIT & 1),
            'ap': d['xpsr'] >> L.XPSR_FLAGS_SHIFT & 0xF, 'pend': d['fpend'] & L.EXC_MASK, 'dbgen': d['fpend'] >> L.PEND_DBG_BIT & 1,
            'dfsr': d['fdfsr'] & b7, 'ins': d['fins'] & b35,
            'r': [x & b28 for x in d['fr'][:L.REG_SYMS]], 'hooks': d['hooks'] & b28}


def set_state(m, prog=L.PROG_DUAL, fon=None, held=0, poct=0, pack=L.PACK0, vel=L.VEL0, s0=0, s2=0, s3=0, s29=0, ctype=3, B=(3, 0, 4, 7), ch=0, shift=False,
              magic=L.STMAGIC, notes=None, popend=0, stepp=0):
    """cs14: 程序 S[1] = prog (默认 = 用户程序 2 = 双键盘), fon = 开关字节 (默认 = 按程序该有的值; 给False 以外的值 = 没刷新过的旧开关)"""
    if fon is None:
        fon = prog == L.PROG_DUAL
    blk = bytearray(L.ST_SPAN)
    struct.pack_into('<II', blk, 0, magic, FON if fon else FOFF)
    blk[L.HELD - ST], blk[L.PACK - ST], blk[L.POCT - ST], blk[L.VEL - ST] = held, pack, poct & 0xFF, vel
    struct.pack_into('<II', blk, L.STEPP - ST, stepp, popend)
    for i, row in (notes or {}).items():                              # 垫 i 正在响的音
        blk[L.NOTES - ST + 8 * i:L.NOTES - ST + 8 * i + len(row)] = row
        blk[L.CNT - ST + i] = len(row)
    m.wr(ST, blk)
    m.wr(S0, struct.pack('<h', s0))
    m.wr(S2, struct.pack('<h', s2))
    m.wr(S29, struct.pack('<h', s29))
    m.wr(L.PROG, struct.pack('<h', prog))                   # cs14: P[1] 程序 (参数数组, 不与 S[2]/S[3] 相邻)
    m.wr(S2, struct.pack('<hh', s2, s3))                     # cs14: S[2] 转调 / S[3] 键盘八度
    m.wr(B22, struct.pack('<h', ctype))
    m.wr(C0, struct.pack('<h', ch))
    for i, v in enumerate(B):
        m.wr(B0 + 2 * i, struct.pack('<h', v))
    m.wr(SHIFTP, struct.pack('<I', (1 << 22) if shift else 0))
    if magic == L.STMAGIC:                               # 黑匣子块: 已初始化, 没有待发记录, tick 指针 0 (= 不取 tick, 不发)
        m.wr(DIAG, struct.pack('<II', DIAGM, 0) + bytes(DIAGLEN - 8))
        m.wr(TICKP, struct.pack('<I', 0))


def std_mocks(m, delta=1, qempty=1, playret=0x1234):
    """双键盘 / cs1 / 黑匣子路径会用到的原生函数桩"""
    uc = m.uc
    midiobj = m.u32(m.u32(0x08036770) + 0x20)

    def midi(mm, a):
        buf = mm.rd(a[1], 3)
        check(a[0] == midiobj, 'MIDI 发送: r0 == [*0x08036770 + 0x20]')
        check(buf[0] < 0xF0 and buf[1] < 0x80 and buf[2] < 0x80, 'MIDI 发送: 通道消息 3 个字节都是 7 位 (%s)' % [hex(x) for x in buf])
        mm.log.append(('midi', buf[0], buf[1], buf[2]))
        return 0

    def gets(mm, a):
        mm.log.append(('gets', a[1]))
        return mm.s16(OBJ + 2 * a[1] + 0x3D6) & 0xFFFFFFFF

    def getb(mm, a):
        mm.log.append(('getb', a[1]))
        return mm.s16(OBJ + 2 * (a[1] + 0x10) + 0x362) & 0xFFFFFFFF

    def setb(mm, a):
        v = a[2] & 0xFFFF
        mm.log.append(('setb', a[1], v - 0x10000 if v & 0x8000 else v))
        mm.wr(OBJ + 2 * (a[1] + 0x10) + 0x362, struct.pack('<H', v))
        return 0

    def popup(mm, a):
        lines = (cstr(uc, a[1]), cstr(uc, a[2]))
        check(a[0] == DISP and a[3] == 1 and all(lines), '弹窗: FUN_08021624(DISP, 行1, 行2, 1): r0 %08X r3 %d 行 %s' % (a[0], a[3], lines))
        mm.log.append(('popup',) + lines + (a[3],))
        return 0

    def ledlookup(mm, a):               # FUN_0800D07C(rgb*, controller, index, k): 写 3 个颜色字节 (模型见 colour())
        check(a[1] == KCTRL, '垫灯颜色: FUN_0800D07C 的第 2 个参数 = 控制器 KCTRL (%08X)' % a[1])
        mm.wr(a[0], colour(a[2], False))
        mm.log.append(('color', a[1], a[2], a[3]))
        return 0

    def ledset(mm, a):                  # FUN_0800E954(ledobj, index, rgb*): 原厂 LED 对象自己的置位函数 (LEDTAB[1])
        check(a[0] == KLED and L.PAD_IDX0 <= a[1] < L.PAD_IDX1, 'LED 置位: FUN_0800E954(LED 子对象, 灯号 4..11, 颜色): r0 %08X r1 %d' % (a[0], a[1]))
        mm.log.append(('led', a[0], a[1], bytes(mm.rd(a[2], 3))))
        return 0

    m.mocks.update({
        MIDI: midi, GETS: gets, GETB: getb, SETB: setb, POPUP2: popup, LEDLOOKUP: ledlookup, LEDSETF: ledset,
        SETS: lambda mm, a: (mm.log.append(('setS', a[1], struct.unpack('<h', struct.pack('<H', a[2] & 0xFFFF))[0])), mm.wr(OBJ + 0x3D6 + 2 * a[1], struct.pack('<H', a[2] & 0xFFFF)), 0)[-1],
        PADREL: lambda mm, a: (mm.log.append(('padrel', a[0], a[1])), 0)[1],
        GETP: lambda mm, a: (mm.log.append(('getp', a[1])), delta & 0xFFFFFFFF)[1],
        L.MODEOFF & ~1: lambda mm, a: (mm.log.append(('modeoff', a[0], a[1])), mm.wr(OBJ + 0x3D6 + 2 * 0x29, bytes(2)), 1)[-1],     # 原厂 FUN_08021288 (对象, 0) = 模式关: S[0x29] := 0
        QEMPTY: lambda mm, a: (mm.log.append(('qempty', a[0])), qempty)[1],
        ORIG_LOAD: lambda mm, a: (mm.log.append(('origload', a[0])), 0)[1],
        PLAY_BODY: lambda mm, a: (mm.log.append(('play', mm.s16(S0))), playret)[1],
    })
    return m


def entry(rnd, **fixed):
    regs = [rnd.randrange(1 << 32) for _ in range(13)]
    for k, v in fixed.items():
        regs[int(k[1:])] = v & 0xFFFFFFFF
    sp = rnd.randrange(STACK_LO, STACK_HI) & ~7
    return regs + [sp, RET_ADDR | 1, 0x01000000]


def frame_h1(m, rnd):
    """FUN_080132EC 的栈帧 (布局 STOCK_FRAME_SLOTS['ml3x_enc']: push {r4,r5,r6,lr} + sub sp,#8 = 24 B)。原生 prologue 自己把调用者的
    r4-r6 / lr 压进去, 所以这里只给一个 8 对齐的函数入口 sp (= 帧顶); 钩子处 sp = 它 - 24"""
    assert 4 * len(L.STOCK_FRAME_SLOTS['ml3x_enc']) == PRO['ml3x_enc'], 'H1 的原生帧: 槽位数 (布局) != prologue 字节数 (布局)'
    top = rnd.randrange(STACK_LO, STACK_HI) & ~7
    m.wr(top - PRO['ml3x_enc'], bytes(PRO['ml3x_enc']))
    return top


def final(tag, m, regs, kind, addr, stop, sp, keep, r0=None):
    ok = check(kind == 'stop' and addr == stop, '%s: 停在 %08X (应为 %08X)' % (tag, addr, stop))
    ok &= check(regs[13] == sp, '%s: sp %08X 复原为 %08X' % (tag, regs[13], sp))
    bad = ['r%d %08X!=%08X' % (i, regs[i], v) for i, v in keep.items() if regs[i] != v]
    ok &= check(not bad, '%s: r4-r7 保住 %s' % (tag, '; '.join(bad) or 'ok'))
    if r0 is not None:
        ok &= check(regs[0] == r0, '%s: r0 = %08X (应为 %08X)' % (tag, regs[0], r0))
    return ok


def part_b(img, v18, sym, rnd):
    print('B. 行为 (双键盘开 / cs1 / cs9 旋钮; 原生函数用桩); 透传出口 = 同样输入下 v18 原件在续体处的全部寄存器')
    H = entries({h[3]: h[1] for h in HOOKS})          # 进入点: H1 = 挂钩点, H2/H3/H5 = 原生函数入口
    keep47 = {4: 0xB4000001, 5: 0xB5000002, 6: 0xB6000003, 7: 0xB7000004}

    def leds(i, pressed):            # 垫 i (0..7) 的灯: 原厂颜色函数 (控制器, 灯号, 按下?) -> LED 置位 (LED 子对象, 灯号, 颜色)
        return [('color', KCTRL, PAD_IDX0 + i, int(pressed)), ('led', KLED, PAD_IDX0 + i, colour(PAD_IDX0 + i, pressed))]
    leds_off = [e for i in range(L.PAD_N) for e in leds(i, False)]

    def pop(line1, line2):            # 原厂两行弹窗的桩记录
        return ('popup', line1, line2, 1)

    def heldbits(*pads):              # 原厂"垫按住"位 (KCTRL+0xCC..+0xCD, 两个字节) 里垫 i (0..7) 按下时的样子: 位 = 灯号 & 7, 字节 = 灯号 >> 3
        v = [0, 0]
        for i in pads:
            v[(PAD_IDX0 + i) >> 3] |= 1 << ((PAD_IDX0 + i) & 7)
        return bytes(v)

    def new(**st):
        m = Machine(img, bytes(rnd.randrange(256) for _ in range(RAM_SIZE)))
        set_state(m, **st)
        m.wr(KHELD, bytes(2))       # 原厂"垫按住"位从全 0 起 (真机: 控制器初始化时清零)
        m.stops = {RET_ADDR: 'ret', 0x08024054: 'orig enc'} | {v & ~1: 'cont' for v in CONT.values()}   # 返回点 / 透传到的续体首
        m.ram0, m.st_kw = m.uc.mem_read(RAM_BASE, RAM_SIZE), st
        return m, std_mocks(m)

    def boxed(tag, m, tagv, sp0, depth, dual=FON):
        """钩子里的探针跑过: 计数 1, tag, 入口 sp = 函数入口 sp - depth - 24 (depth = 原生 prologue + 钩子自己压的栈, 探针再压
        24 B), 双键盘标志 = 钩子入口时的值 (cs4.1: 故障时再由 ml3x_fault 记成故障当时的值)"""
        d = diag_parse(m)
        check(d['magic'] == DIAGM and d['hooks'] == 1 and d['tag'] == tagv and d['esp'] == sp0 - depth
              and d['minsp'] == sp0 - depth and d['fdual'] == dual and d['recs'] == d['prod'] == 0,
              '%s: 黑匣子 计数 1, tag %02X, 入口 sp = 函数入口-%d-24, 最低 sp 同, 双键盘标志 %s' % (
                  tag, tagv, depth, {k: '%X' % d[k] for k in ('magic', 'hooks', 'tag', 'esp', 'minsp', 'fdual', 'recs', 'prod')}))

    deadnote = {}

    def same_as_v18(tag, m, regs, hook, cont):
        """同样的入口寄存器和内存, 在 v18 原件上从函数入口跑到续体: r0-r12 / sp / lr 必须一样 (标志除外)。
        例外只有 dead_at() 证明原生在续体处写之前不读的 caller-saved 寄存器 (r0-r3 / ip / lr): 钩子体的
        检查可以改 r2 / r3, 通路径 bx lr 回续体后 lr 不再是调用者的, 和原生自己的 prologue 改 lr / ip 一样。"""
        dead, whole = dead_at(v18, cont & ~1)
        if cont & ~1 not in deadnote:
            deadnote[cont & ~1] = 1
            print('   续体 %08X: 原生写之前不读 %s (%s)' % (cont & ~1, ','.join(sorted(dead)) or '无', '整函数活性分析' if whole else '直线前缀规则'))
        v = Machine(v18, m.ram0)
        set_state(v, **m.st_kw)
        v.wr(BTNOBJ + 4, m.rd(BTNOBJ + 4, 1))
        v.stops = {cont: 'cont'}
        v.set_regs(regs)
        kind, addr = v.run(hook)
        r, vr = m.regs(), v.regs()
        diff = ['%s %08X!=%08X' % (NAMES[i], r[i], vr[i]) for i in range(15) if r[i] != vr[i] and NAMES[i] not in dead]
        check(kind == 'stop' and addr == cont and not diff, '%s: 续体处 r0-r12/sp/lr == v18 %s' % (tag, '' if not diff else diff))

    def h1(m, rnd, id_, delta):
        """FUN_080132EC(KCTRL, id, value) 从原生函数入口跑 (原生 prologue 之后就是钩子): value = 事件增量, sp = 函数入口, r4-r11 = 定值"""
        regs = entry(rnd, r0=KCTRL, r1=id_ & 0xFFFFFFFF, r2=delta & 0xFFFFFFFF)
        regs[4:12] = [0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004, 0xB8000005, 0xB9000006, 0xBA000007, 0xBB000008]
        regs[13] = frame_h1(m, rnd)
        return regs, regs[13]

    def h2(m, rnd, id_=0x17, state=1):
        m.wr(BTNOBJ + 4, bytes([id_]))
        regs = entry(rnd, r0=BTNOBJ, r1=state)
        regs[4:8] = [0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004]
        return regs

    def h3(m, rnd, ev):
        m.wr(EV, packev(*ev))
        regs = entry(rnd, r0=KCTRL, r1=EV)
        regs[4:8] = [0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004]
        return regs

    def go(m, regs, start):
        m.set_regs(regs)
        kind, addr = m.run(start)
        return m, m.regs(), kind, addr

    # ---- H1 (cs9): the control value hub FUN_080132EC right after its prologue; the event value is a signed per-event delta.
    #      knob 1 while Shift is held in the normal screen state is ours entirely: left = dual keyboard off, right = on (sign x
    #      ENC_CW), 0 = nothing -- all swallowed; after each of its popups knob 1 stays swallowed until POPEND = tick + HOLD_MS,
    #      Shift or not. Main encoder without Shift while the stock's chord mode (S[0] != 0) or the dual keyboard is on: chord
    #      type one step with the sign, swallowed, popup "Chord Type" / the name, no hold window. Everything else goes back into
    #      the stock code. Swallowed = the stock's own epilogue: r4-r6 = the caller's again, sp = function entry; r0 is whatever
    #      the last call left (FUN_08013344 does movs r0,#1 itself and never looks at ours).
    #      new() leaves TICKP = 0 -> ml3x_tick returns -1 -> POPEND = HOLD_MS - 1 is never above the tick -> no window.
    NOWIN = (L.HOLD_MS - 1) & 0xFFFFFFFF
    RIGHT, LEFT = L.ENC_CW, -L.ENC_CW         # 让两个编码器都算作 "右转" / "左转" 的事件值 (方向约定取自布局, 设备上没验证过)
    on_pop, off_pop = [pop(b'Dual KB ON', b'-2')], [pop(b'Dual KB OFF', b'Oct: Keyboard')]   # cs14: 进双键盘时垫八度 = POCT0 = -2, [pop(b'Dual KB OFF', b'Oct: Keyboard')]
    names = [n.decode() for n in L.CHORD_NAMES]

    def swallowed(tag, m, regs, top, want_log):
        """我们吞掉的事件: 走原生 epilogue 回调用者 (r4-r6 = 调用者的, sp = 函数入口), 不交原厂; 动作正好是要的那几步"""
        m, r, kind, addr = go(m, regs, H['ml3x_enc'])
        final(tag, m, r, kind, addr, RET_ADDR, regs[13], {i: regs[i] for i in range(4, 12)})
        check(m.log == want_log, '%s: 吞掉 -> 回调用者, 动作 %s%s' % (tag, want_log, '' if m.log == want_log else '  实际 %s' % (m.log,)))
        return m

    def passed(tag, m, regs, top):
        """不归我们的事件原样交原厂: 续体 (movs r5,r2) 之前 r0-r3 = 进函数时的, r4 = r0 / r6 = r1 (钩子替掉的两条 movs 补做),
        r5-r11 不动, sp = 函数入口-24 (原生帧留着); 其余与 v18 从同一入口跑到续体的结果一致"""
        m, r, kind, addr = go(m, regs, H['ml3x_enc'])
        final(tag, m, r, kind, addr, CONT['ml3x_enc'], top - PRO['ml3x_enc'], {**{i: regs[i] for i in range(11)}, 4: regs[0], 6: regs[1]})
        same_as_v18(tag, m, regs, H['ml3x_enc'], CONT['ml3x_enc'])
        return m

    # ================================================================== cs14 ==================================================================
    # The mode follows the stock program S[1] (layout PROG_DUAL: S[1] >= 2): every H1 knob event, H2 and H3 event refreshes ST4 first
    # (leaving the mode: every sounding chord note off); in the mode knobs 1-6 and 8 are ours (transpose / chord type / inversion / note count /
    # pad octave / keyboard octave / knob 7 = the stock's / velocity); the stock's chord / arpeggiator mode is switched off by the stock's own FUN_08021288, Shift is switched off, the hold button is swallowed, Shift+pad is swallowed
    # (H6) except Shift+pad 3 = the stock's program switch; pad 8 = pad 1 an octave up; pad velocity = ST+11 VEL.
    KN = lambda n: ENC_ID + n          # knob n (1..8): control id = main encoder id + n
    INAMES = [n.rstrip(b'\0') for n in L.INV_NAMES]
    PS = {k: v[:-1] for k, v in L.POPUP_STRINGS.items()}          # without the NUL
    pack = lambda inv=0, cnt=L.CNT0, mode=0: (inv & 3) | ((cnt - 2) << 2) | ((mode & 7) << L.MODE_SHIFT)     # PACK: 转位 / 音数 / (cs16) 调式
    RIGHT, LEFT = L.ENC_CW, -L.ENC_CW         # 让两个编码器都算作 "右转" / "左转" 的事件值 (方向约定取自布局, 设备上没验证过)
    NOWIN = (L.HOLD_MS - 1) & 0xFFFFFFFF      # tick 桩没装: ml3x_tick = -1 -> POPEND = -1 + HOLD_MS, 永远不高于 tick -> 开不出窗口
    names = [n.decode() for n in L.CHORD_NAMES]

    def swallowed(tag, m, regs, top, want_log):
        """我们吞掉的事件: 走原生 epilogue 回调用者 (r4-r11 = 调用者的, sp = 函数入口), 不交原厂; 动作正好是要的那几步"""
        m, r, kind, addr = go(m, regs, H['ml3x_enc'])
        final(tag, m, r, kind, addr, RET_ADDR, regs[13], {i: regs[i] for i in range(4, 12)})
        check(m.log == want_log, '%s: 吞掉 -> 回调用者, 动作 %s%s' % (tag, want_log, '' if m.log == want_log else '  实际 %s' % (m.log,)))
        return m

    def passed(tag, m, regs, top):
        """不归我们的事件原样交原厂: 续体 (movs r5,r2) 之前 r0-r3 = 进函数时的, r4 = r0 / r6 = r1 (钩子替掉的两条 movs 补做),
        r5-r11 不动, sp = 函数入口-24 (原生帧留着); 其余与 v18 从同一入口跑到续体的结果一致"""
        m, r, kind, addr = go(m, regs, H['ml3x_enc'])
        final(tag, m, r, kind, addr, CONT['ml3x_enc'], top - PRO['ml3x_enc'], {**{i: regs[i] for i in range(11)}, 4: regs[0], 6: regs[1]})
        same_as_v18(tag, m, regs, H['ml3x_enc'], CONT['ml3x_enc'])
        return m

    def pk(m):                              # PACK 的三个字段
        v = m.rd(L.PACK, 1)[0]
        return v & 3, ((v >> 2) & 3) + L.CNT_MIN, v >> 4

    # ---- 模式跟随当前程序 S[1]: 程序 = 用户程序 2 (PROG_DUAL) 才开; 别的程序 -> 关 (离开时音全关), 事件随后交原厂
    m, _ = new(prog=L.PROG_DUAL, fon=False)                      # ST4 还是关: 旋钮 1 一来就按程序刷新成开
    regs, top = h1(m, rnd, KN(8), RIGHT)
    swallowed('H1 knob 8 enters the mode', m, regs, top, mark('V', L.VEL0 + 1) + [pop(PS['str_vel'], str(L.VEL0 + 1).encode())])
    check(m.u32(L.ST4) == FON and m.rd(L.VEL, 1)[0] == L.VEL0 + 1, 'H1 旋钮 8 (程序 = PROG_DUAL, 开关原为关): 开关 = 开, 旋钮 8 归我们 (%08X)' % m.u32(L.ST4))
    m, _ = new(prog=DAW_PROG, fon=True, held=0x01, notes={0: bytes([48, 52, 55])}, poct=2)
    offs0 = [('midi', 0x80, 48, 0), ('midi', 0x80, 52, 0), ('midi', 0x80, 55, 0)]
    passed('H1 knob 1 after the program left', m, *h1(m, rnd, KN(1), RIGHT))
    check(m.log == offs0 + leds_off and m.u32(L.ST4) == FOFF and m.s16(S29) == 0 and st_parse(m)['cnt'][0] == 0,
          'H1 旋钮 1 (程序 = DAW, 开关原为开, 垫 0 响着 3 个音): 音全关 + 灭灯, 开关 = 关, 事件交原厂 (弹窗 / 标记都没有) %s' % (m.log,))
    for tag, prog in (('Arturia', 0), ('DAW', 1), ('DJ = user program 2', L.PROG_DJ)):
        m, _ = new(prog=prog, s29=1)
        passed('H1 knob 8, program %s' % tag, m, *h1(m, rnd, KN(8), RIGHT))
        check(m.u32(L.ST4) == FOFF and m.s16(S29) == 0 and m.log == [],
              'H1 程序 %s: 双键盘关, 垫模式 S[0x29] 写回 0, 旋钮 8 交原厂, 没调用原生函数 (%s)' % (tag, m.log,))
    m, _ = new(prog=0, s29=1)
    passed('H1 main encoder, program Arturia', m, *h1(m, rnd, ENC_ID, RIGHT))
    check(m.u32(L.ST4) == FOFF and m.s16(S29) == 0, 'H1 主旋钮 (程序 Arturia): 双键盘关, S[0x29] 写回 0, 交原厂')
    for prog in (2,):                                     # 用户程序 1 = 双键盘 (设备上的循环: Arturia -> DAW -> 用户程序 1 -> 用户程序 2)
        m, _ = new(prog=prog, fon=False)
        swallowed('H1 knob 8, user program S[1] = %d' % prog, m, *h1(m, rnd, KN(8), RIGHT), mark('V', L.VEL0 + 1) + [pop(PS['str_vel'], str(L.VEL0 + 1).encode())])
        check(m.u32(L.ST4) == FON, 'H1 程序 S[1] = %d (用户程序): 双键盘开, 旋钮 8 归我们 (%08X)' % (prog, m.u32(L.ST4)))
    m, _ = new(prog=L.PROG_DUAL, s29=1)
    go(m, h1(m, rnd, ENC_ID, RIGHT)[0], H['ml3x_enc'])
    check(m.log[:1] == [('modeoff', L.MODEOBJ, 0)], '(前置) 主旋钮事件先调了原厂 FUN_08021288 (MODEOBJ, 0) %s' % (m.log[:2],))
    check(m.s16(S29) == 0, 'H1 双键盘开 + 原厂垫模式 1: 原厂 FUN_08021288 (MODEOBJ, 0) 把 S[0x29] 关回 0, 主旋钮归我们 (%d)' % m.s16(S29))

    # ---- 上电后第一次事件: 状态块清零后 力度 = VEL0, PACK = PACK0 (三和弦), 开关按程序
    m, _ = new(magic=0x12345678)
    m.wr(TICKP, struct.pack('<I', 0))           # 系统 tick 指针: 真机上由黑匣子第一次报告时装上; 这里按没装
    check(m.u32(ST) == 0x12345678, '(前置) 魔数不在')
    swallowed('H1 knob 8, first use', m, *h1(m, rnd, KN(8), RIGHT), mark('V', L.VEL0 + 1) + [pop(PS['str_vel'], str(L.VEL0 + 1).encode())])
    check(m.u32(ST) == L.STMAGIC and pk(m) == (0, L.CNT0, 0), 'H1 上电后第一次事件: 状态块初始化 -> 魔数, 音数 = CNT0 = %d (三和弦), 调 0, 转位 0; 力度从 VEL0 = %d 起加 1 (%s)' % (L.CNT0, L.VEL0, pk(m)))
    # (H2 / H3 的首次初始化: A 部分用随机内存跑 H2 / H3 = 魔数不在 -> ml3x_st 清零, 透传结果仍与 v18 一致)
    tab = V.parse_chord_tab()                                  # 类型表 (ml3x_chordsel.S 的 chord_tab: 类型 -> (名称, n + 6 个偏移))
    QE = ('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72)

    def step_log(m, new):                                         # ml3x_step / ml3x_apply 在桩上的调用序列 (类型 new: B[0x22], B[0..n])
        row = tab[new][1]
        return [('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72), ('getb', 0x22), ('setb', 0x22, new)] + [('setb', i, v) for i, v in enumerate(row[:1 + row[0]])] + mark('C', new) + [pop(b'Chord Type', names[new].encode())]

    def rel_log(notes):
        return [x for i in range(8) for x in ([('midi', 0x80, n, 0) for n in notes.get(i, ())] + leds_off[2 * i:2 * i + 2])]      # 每个垫: 自己的 Note Off, 自己的灯

    def knob(tag, n, delta, want_log, **st):
        m, _ = new(**st)
        want_log = want_log(m) if callable(want_log) else want_log     # 依赖桩地址的序列 (和弦步) 用同一个 m 算
        regs, top = h1(m, rnd, KN(n), delta)
        swallowed(tag, m, regs, top, want_log)
        if n == 1:
            boxed(tag, m, L.TAGS['ENC'], top, PRO['ml3x_enc'] + 32, dual=FON)
        d = diag_parse(m)
        check(m.u32(L.ST4) == FON and d['hooks'] == (1 if n == 1 else 0) and st_parse(m)['popend'] == (0 if n == 2 else NOWIN),
              '%s: 开关仍为开, 探针%s, 窗口终点 = %08X (%s)' % (tag, '跑过 (计数 1)' if n == 1 else '没跑', 0 if n == 2 else NOWIN, '和弦步用自己的步窗口 STEPP, 不开弹窗窗口' if n == 2 else '-1 + HOLD_MS: 系统 tick 桩没装, 开不出窗口'))
        return m

    m = knob('H1 knob 2 right', 2, RIGHT, lambda m: step_log(m, 4), ctype=3, B=(3, 0, 4, 7))
    check(m.s16(B22) == 4 and m.u32(L.STEPP) == (L.STEP_MS - 1) & 0xFFFFFFFF, 'H1 旋钮 2 右: 和弦类型 3 Maj -> 4 Min (经 ml3x_stepdo: 步窗口终点 = -1 + STEP_MS)')
    m = knob('H1 knob 2 left', 2, LEFT, lambda m: [('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72), ('getb', 0x22), ('setb', 0x22, 13)] + mark('C', 13) + [pop(b'Chord Type', b'User')], ctype=1)
    check(m.s16(B22) == 13, 'H1 旋钮 2 左: 1 Octave -> 13 User')
    m = knob('H1 knob 3 right', 3, RIGHT, mark('I', 1) + [pop(PS['str_inv'], INAMES[1])])
    check(pk(m) == (1, 3, 0), 'H1 旋钮 3 右: 转位 Rt -> 1st %s' % (pk(m),))
    m = knob('H1 knob 3 wraps', 3, RIGHT, mark('I', 0) + [pop(PS['str_inv'], INAMES[0])], pack=pack(inv=2))
    check(pk(m) == (0, 3, 0), 'H1 旋钮 3 (转位 2): 环绕到 Rt %s' % (pk(m),))
    m = knob('H1 knob 4 right', 4, RIGHT, mark('N', 4) + [pop(PS['str_cnt'], b'4')])
    check(pk(m) == (0, 4, 0), 'H1 旋钮 4 右: 音数 3 -> 4 %s' % (pk(m),))
    m = knob('H1 knob 4 wraps', 4, RIGHT, mark('N', 2) + [pop(PS['str_cnt'], b'2')], pack=pack(cnt=5))
    check(pk(m) == (0, 2, 0), 'H1 旋钮 4 (音数 5): 环绕到 2 %s' % (pk(m),))
    m = knob('H1 knob 5 right', 5, RIGHT, rel_log({0: (60, 64), 7: (72, 76)}) + mark('P', 5) + [pop(PS['str_poct'], b'+1')], held=0x81, notes={0: bytes([60, 64]), 7: bytes([72, 76])})
    check(m.rd(L.POCT, 1)[0] == 1 and st_parse(m)['held'] == 0 and st_parse(m)['cnt'][0] == 0 and st_parse(m)['cnt'][7] == 0,
          'H1 旋钮 5 右: 垫八度 0 -> +1, 垫全松 (两个垫响着 4 个音 -> Note Off + 灭灯) (标记 P = 八度 + 4)')
    m = knob('H1 knob 5 clamps at +4', 5, RIGHT, rel_log({}) + mark('P', 8) + [pop(PS['str_poct'], b'+4')], poct=4)
    check(m.rd(L.POCT, 1)[0] == 4, 'H1 旋钮 5 (+4 再右): 夹在 +4')
    m = knob('H1 knob 5 clamps at -4', 5, LEFT, rel_log({}) + mark('P', 0) + [pop(PS['str_poct'], b'-4')], poct=-4)
    check(struct.unpack('b', m.rd(L.POCT, 1))[0] == -4, 'H1 旋钮 5 (-4 再左): 夹在 -4')
    # ---- 旋钮 6 / 7 = 原厂 Oct / Shift+Oct 的函数 FUN_08023364 (真代码跑: 读 S[] 用原厂取数函数, 写经桩 FUN_08011780 = ('setS', 下标, 值))
    #      键盘八度 S[3] 夹在 -4..+4; 转调 S[2] 走到头 (+12 / -11) 时归 0 并把键盘八度 +-1 (原厂自己的规则)
    for n, kw, dr, sets, mval, text in ((6, dict(s3=0), RIGHT, [(3, 1)], 5, b'1'), (6, dict(s3=4), RIGHT, [(3, 4)], 8, b'4'), (6, dict(s3=-4), LEFT, [(3, -4)], 0, b'-4'),
                                        (6, dict(s3=-1), LEFT, [(3, -2)], 2, b'-2'),
                                        (1, dict(s2=0), RIGHT, [(2, 1)], 13, b'1'), (1, dict(s2=11), RIGHT, [(2, 0), (3, 1)], 12, b'0'), (1, dict(s2=12), RIGHT, [(2, 0), (3, 1)], 12, b'0'),
                                        (1, dict(s2=-11), LEFT, [(2, 0), (3, -1)], 12, b'0'), (1, dict(s2=-12), LEFT, [(2, 0), (3, -1)], 12, b'0'),
                                        (1, dict(s2=3, s3=-3), LEFT, [(2, 2)], 14, b'2'), (1, dict(s2=-2, s3=4), RIGHT, [(2, -1)], 11, b'-1')):
        stock = [x for i, v in sets for x in (('gets', 3), ('gets', 2), ('setS', i, v))]
        before = rel_log({0: (48, 52, 55)}) if n == 1 else []   # 旋钮 1 (转调: 响着的和弦先关 (它们在旧转调上)
        name = PS['str_koct'] if n == 6 else PS['str_tr']
        m = knob('H1 knob %d, S[2] %d S[3] %d, %s' % (n, kw.get('s2', 0), kw.get('s3', 0), 'left' if dr < 0 else 'right'), n, dr,
                 stock + before + mark('K' if n == 6 else 'T', mval) + [pop(name, text)], held=1 if n == 1 else 0, notes={0: bytes([48, 52, 55])} if n == 1 else None, **kw)
        s2, s3 = m.s16(S2), m.s16(S2 + 2)
        check(s2 == dict(sets).get(2, kw.get('s2', 0)) and s3 == dict(sets).get(3, kw.get('s3', 0)) and True,
              'H1 旋钮 %d %s: 之后 S[2] = %d, S[3] = %d' % (n, kw, s2, s3))
    m = knob('H1 knob 8 right', 8, RIGHT, mark('V', 101) + [pop(PS['str_vel'], b'101')])
    check(m.rd(L.VEL, 1)[0] == 101, 'H1 旋钮 8 右: 力度 100 -> 101')
    m = knob('H1 knob 8 clamps at 127', 8, RIGHT, mark('V', 127) + [pop(PS['str_vel'], b'127')], vel=127)
    check(m.rd(L.VEL, 1)[0] == 127, 'H1 旋钮 8 (127 再右): 夹在 127')
    m = knob('H1 knob 8 clamps at 1', 8, LEFT, mark('V', 1) + [pop(PS['str_vel'], b'1')], vel=1)
    check(m.rd(L.VEL, 1)[0] == 1, 'H1 旋钮 8 (1 再左): 夹在 1')

    # 吞掉不做事: 增量 0 / 按住 Shift (这个模式里原厂 Shift 功能全关) / 上一个弹窗的窗口内
    for tag, kw, n, delta in (('delta 0', dict(), 3, 0), ('Shift held', dict(shift=True), 3, RIGHT), ('Shift held, knob 8', dict(shift=True), 8, RIGHT)):
        m, _ = new(**kw)
        id_ = ENC_ID if n == 0 else KN(n)
        swallowed('H1 knob %s' % tag, m, *h1(m, rnd, id_, delta), [])
        check(m.u32(L.ST4) == FON and st_parse(m)['popend'] == 0 and pk(m) == (0, L.CNT0, 0), '%s: 开关 / 窗口 / PACK 都不动 (开关 %s, 窗口 %s, PACK %s)' % (tag, m.u32(L.ST4) == FON, st_parse(m)['popend'], pk(m)))
    m, _ = new(popend=5000 + L.HOLD_MS - 1, s3=0)
    m.wr(TICKP, struct.pack('<I', TICKFN | 1))
    m.mocks[TICKFN] = lambda mm, a_: (mm.log.append(('tick',)), 5000)[1]
    m.log = []
    swallowed('H1 knob 6 inside the popup window', m, *h1(m, rnd, KN(6), RIGHT),
              [('tick',)] + [('gets', 3), ('gets', 2), ('setS', 3, 1)] + mark('K', 5) + [pop(PS['str_koct'], b'1'), ('tick',)])
    check(m.s16(S2 + 2) == 1 and m.u32(L.STEPP) == 5000 + L.STEP_MS, 'H1 旋钮 6 (弹窗窗口内): 照常步进 (键盘八度 0 -> 1), 步窗口 = tick + STEP_MS')

    # ---- 步窗口: 装上系统 tick 桩 (旋钮 1 的探针先取一次); 一步之后 STEP_MS 内的旋钮事件都吞 (一格一步), 弹窗窗口 POPEND 不再拦旋钮
    T = 5000

    def ticked(m, tick):
        m.wr(TICKP, struct.pack('<I', TICKFN | 1))
        m.mocks[TICKFN] = lambda mm, a_: (mm.log.append(('tick',)), tick)[1]

    m, _ = new()
    ticked(m, T)
    m.log = []
    regs, top = h1(m, rnd, KN(6), RIGHT)
    swallowed('H1 knob 6 (tick)', m, regs, top, [('tick',)] + [('gets', 3), ('gets', 2), ('setS', 3, 1)] + mark('K', 5) + [pop(PS['str_koct'], b'1'), ('tick',)])
    check(st_parse(m)['popend'] == T + L.HOLD_MS and m.u32(L.STEPP) == T + L.STEP_MS, 'H1 旋钮 6 (系统 tick %d): 取 tick 1 次 + 弹窗之后 1 次, 窗口终点 = tick + HOLD_MS = %d, 步窗口 = tick + STEP_MS' % (T, T + L.HOLD_MS))
    ticked(m, T + L.HOLD_MS - 1)
    m.log = []
    swallowed('H1 knob 8 after the step window, inside the popup window', m, *h1(m, rnd, KN(8), RIGHT), [('tick',)] + mark('V', 101) + [pop(PS['str_vel'], b'101')] + [('tick',)])
    check(st_parse(m)['popend'] == T + 2 * L.HOLD_MS - 1 and m.rd(L.VEL, 1)[0] == 101, 'H1 旋钮 8 (步窗口外, 弹窗窗口内): 照常步进 (力度 101), 窗口重新计时 = %d' % (T + 2 * L.HOLD_MS - 1))
    for tk in (T + L.HOLD_MS, T + L.HOLD_MS - 1 + L.STEP_MS - 1):
        ticked(m, tk)
        m.log = []
        swallowed('H1 knob 8 in the step window (tick %d)' % tk, m, *h1(m, rnd, KN(8), RIGHT), [('tick',)])
        check(st_parse(m)['popend'] == T + 2 * L.HOLD_MS - 1 and m.rd(L.VEL, 1)[0] == 101, 'H1 旋钮 8 步窗口内 (tick %d): 吞 (一格一事件), 力度不动, 窗口不动' % tk)

    # ---- 主旋钮 (cs9): 没按 Shift, 原厂和弦模式开 (S[0] != 0) 或双键盘开 -> 和弦类型按增量符号走一步 (ml3x_step 自己守着: 有键盘音在响
    #      就不动), 事件吞掉, 弹窗 "Chord Type" / 名称, 不开窗口
    tab = V.parse_chord_tab()                                  # 类型表 (ml3x_chordsel.S 的 chord_tab: 类型 -> (名称, n + 6 个偏移))

    def step_log(m, new):                                         # ml3x_step / ml3x_apply 在桩上的调用序列 (类型 new: B[0x22], B[0..n])
        row = tab[new][1]
        return [('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72), ('getb', 0x22), ('setb', 0x22, new)] + [('setb', i, v) for i, v in enumerate(row[:1 + row[0]])] + mark('C', new) + [pop(b'Chord Type', names[new].encode())]

    m, _ = new(fon=False, s0=1, ctype=3, B=(3, 0, 4, 7))
    regs, top = h1(m, rnd, ENC_ID, RIGHT)
    swallowed('H1 chord step', m, regs, top, step_log(m, 4))
    check(m.s16(B22) == 4 and m.s16(B0) == 3 and m.s16(B0 + 4) == 3, 'H1 chord step: 和弦模式开, 3 Maj + 右 -> 4 Min: B[0x22] = 4, B[0..3] = 3,0,3,7 (%d, %d, %d)' % (
        m.s16(B22), m.s16(B0), m.s16(B0 + 4)))
    check(st_parse(m)['popend'] == 0, 'H1 chord step: 和弦类型弹窗不开窗口')
    boxed('H1 chord step', m, L.TAGS['ENC'], top, PRO['ml3x_enc'] + 32, dual=FOFF)

    m, _ = new(fon=True, s0=0, ctype=1)                        # 和弦模式关但双键盘开: 也选
    swallowed('H1 chord step left (dual on)', m, *h1(m, rnd, ENC_ID, LEFT),
              [('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72), ('getb', 0x22), ('setb', 0x22, 13)] + mark('C', 13) + [pop(b'Chord Type', b'User')])
    check(m.s16(B22) == 13, 'H1 双键盘开 + 左: 1 Octave -> 13 User (User 没有要生成的音, 只写 B[0x22])')

    # cs14: 步窗口 -- 走一步之后 STEP_MS 内的主旋钮事件全吞 (原厂快转时一个动作送来好几个事件, 类型会跳); 走一步之前先判窗口
    def ticked2(m, tick):
        m.wr(TICKP, struct.pack('<I', TICKFN | 1))
        m.mocks[TICKFN] = lambda mm, a_: (mm.log.append(('tick',)), tick)[1]

    def unticked(log):
        return [e for e in log if e != ('tick',)]

    T0 = 5000
    m, _ = new(fon=False, s0=1, ctype=3, B=(3, 0, 4, 7))
    ticked2(m, T0)
    m.log = []
    regs, top = h1(m, rnd, ENC_ID, RIGHT)
    go(m, regs, H['ml3x_enc'])
    check(unticked(m.log) == step_log(m, 4) and m.u32(L.STEPP) == T0 + L.STEP_MS and m.s16(B22) == 4,
          'H1 chord step (系统 tick %d): 走一步, 步窗口终点 = tick + STEP_MS = %d (%s)' % (T0, T0 + L.STEP_MS, m.log))
    for tk in (T0 + 1, T0 + L.STEP_MS - 1):
        ticked2(m, tk)
        m.log = []
        regs, top = h1(m, rnd, ENC_ID, LEFT)
        swallowed('H1 chord step inside the step window (tick %d)' % tk, m, regs, top, [('tick',), ('tick',)])
        check(m.s16(B22) == 4 and m.u32(L.STEPP) == T0 + L.STEP_MS, 'H1 步窗口内 (tick %d, 反方向): 类型不动 (4), 窗口终点不动' % tk)
    ticked2(m, T0 + L.STEP_MS)
    m.log = []
    swallowed('H1 chord step at the end of the window', m, *h1(m, rnd, ENC_ID, LEFT), [('tick',), ('tick',)] + step_log(m, 3) + [('tick',)])   # 末尾那次 tick: 探针在弹窗之后的例行读取 (不开窗口: 下面核过 POPEND)
    check(m.s16(B22) == 3 and m.u32(L.STEPP) == T0 + 2 * L.STEP_MS, 'H1 tick == 步窗口终点: 再走一步 (4 -> 3), 窗口终点 = 新 tick + STEP_MS = %d' % (T0 + 2 * L.STEP_MS))

    # 增量 0: 吞掉, 不做事; 有键盘音在响: 类型不动 (事件照样吞), 不弹窗
    m, _ = new(fon=False, s0=1, ctype=3)
    swallowed('H1 main encoder delta 0', m, *h1(m, rnd, ENC_ID, 0), [])
    check(m.s16(B22) == 3 and st_parse(m)['popend'] == 0, 'H1 主旋钮增量 0: 类型不动, 不开窗口')
    m, _ = new(fon=False, s0=1, ctype=3)
    std_mocks(m, qempty=0)                                     # 音队列不空 = 有音在响
    regs, top = h1(m, rnd, ENC_ID, RIGHT)
    swallowed('H1 chord step under a sounding note', m, regs, top, [('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72)])
    check(m.s16(B22) == 3, 'H1 有键盘音在响时转主旋钮: 类型不动 (3), 没有标记没有弹窗')

    # 两个模式都关 / 按住 Shift / 不在正常屏幕态: 主旋钮归原厂 (探针先跑); 和弦模式开着时的别的旋钮也归原厂 (连探针都不进)
    m, _ = new(prog=DAW_PROG, s0=0)                        # cs14: 两个模式都关 = 程序不是双键盘的 + 原厂和弦模式关
    passed('H1 main encoder, both modes off', m, *h1(m, rnd, ENC_ID, RIGHT))
    check(m.log == [] and diag_parse(m)['hooks'] == 1, 'H1 主旋钮, 两个模式都关: 探针跑过, 没调用任何原生函数 (%s)' % (m.log,))
    m, _ = new(prog=DAW_PROG, s0=1, shift=True)
    passed('H1 Shift + main encoder', m, *h1(m, rnd, ENC_ID, RIGHT))
    m, _ = new(fon=True, s0=1, s29=1, ctype=3, B=(3, 0, 4, 7))
    swallowed('H1 main encoder, chord mode + pads in the stock chord mode', m, *h1(m, rnd, ENC_ID, RIGHT), [('modeoff', L.MODEOBJ, 0)] + step_log(m, 4))
    check(m.s16(S29) == 0, 'H1 双键盘开 + 原厂和弦模式开 + 原厂垫模式 1: S[0x29] 关回 0, 主旋钮照样走一步 (%d)' % m.s16(S29))
    m, _ = new(prog=DAW_PROG, s0=1)
    passed('H1 knob 8 in chord mode', m, *h1(m, rnd, 0x14, RIGHT))
    # ---- cs14: dual keyboard off -> the stock's pad mode S[0x29] is put back to 0 (plain pads) by H1 / H2 / H3, whatever the event
    m, _ = new(prog=DAW_PROG, fon=False, s29=1)
    passed('H1 knob 8, pads in the stock chord mode', m, *h1(m, rnd, 0x14, RIGHT))
    check(m.s16(S29) == 0 and m.log == [], 'cs14 H1 (双键盘关, 原厂 chord 垫模式开着): S[0x29] 写回 0, 旋钮 8 照样交原厂, 没调用原生函数 (%d, %s)' % (m.s16(S29), m.log))
    m, _ = new(s29=1)
    swallowed('H1 knob 8, dual on, pads in the stock chord mode', m, *h1(m, rnd, KN(8), RIGHT), [('modeoff', L.MODEOBJ, 0)] + mark('V', 101) + [pop(PS['str_vel'], b'101')])
    check(m.s16(S29) == 0, 'cs15 H1 双键盘开 + 原厂垫模式 1: 原厂 FUN_08021288 (MODEOBJ, 0) 把 S[0x29] 关回 0, 旋钮 8 归我们 (%d)' % m.s16(S29))
    m, _ = new(prog=DAW_PROG, fon=False, s29=1)
    go(m, h2(m, rnd, 0x14, 1), H['ml3x_btn'])
    check(m.s16(S29) == 0 and m.log == [], 'cs14 H2 (双键盘关): S[0x29] 写回 0 (%d, %s)' % (m.s16(S29), m.log))
    m, _ = new(s29=1)
    m.log = []
    go(m, h2(m, rnd, 0x14, 1), H['ml3x_btn'])
    check(m.s16(S29) == 0 and m.log == [('modeoff', L.MODEOBJ, 0)], 'cs15 H2 双键盘开 + 原厂垫模式 1: 原厂 FUN_08021288 (MODEOBJ, 0) 把 S[0x29] 关回 0 (%d, %s)' % (m.s16(S29), m.log))
    m, _ = new(prog=DAW_PROG, fon=False, s29=1)
    go(m, h3(m, rnd, (0, PAD_ID0, 100)), H['ml3x_pad'])
    check(m.s16(S29) == 0 and m.log == [], 'cs14 H3 (双键盘关): S[0x29] 写回 0, 垫事件照样交原厂 (%d, %s)' % (m.s16(S29), m.log))
    m, _ = new(s29=1)
    go(m, h3(m, rnd, (0, PAD_ID0, 100)), H['ml3x_pad'])
    check(m.s16(S29) == 0 and m.log == [('modeoff', L.MODEOBJ, 0), ('padrel', KPLAY, PAD_ID0)] + leds(0, True) + [('midi', 0x90, 48, L.VEL0), ('midi', 0x90, 52, L.VEL0), ('midi', 0x90, 55, L.VEL0)],
          'cs15 H3 双键盘开 + 原厂垫模式 1: 原厂 FUN_08021288 (MODEOBJ, 0) 把 S[0x29] 关回 0, 垫 1 归我们 (C3 E3 G3) (%d, %s)' % (m.s16(S29), m.log))
    for tag in ('delta 0', 'Shift held', 'Shift held, knob 8'):
        pass
    # ---- H2: 模式里只有 hold 键吞掉 (黑匣子探针 TAG_BTN_DUAL, object[0xD] = 状态照原厂记), 其余按键 (Oct / Shift+Oct = 原厂键盘八度 / 转调) 交原厂;
    #      模式外的 hold 也交原厂; 按钮事件同样按程序刷新开关 (离开 -> 音全关 + S[0x29] 写回 0)
    def h2go(tag, id_, state, want, dual=True, **st):
        m, _ = new(**st)
        regs = h2(m, rnd, id_, state)
        m, r, kind, addr = go(m, regs, H['ml3x_btn'])
        if want == 'swallow':
            final(tag, m, r, kind, addr, RET_ADDR, regs[13], keep47, r0=BTNOBJ)
            check(m.rd(BTNOBJ + 13, 1)[0] == state and m.log == [], '%s: object[0xD] = %d, 没发任何东西 %s' % (tag, state, m.log))
            boxed(tag, m, L.TAGS['BTN_DUAL'], regs[13], PRO['ml3x_btn'] + 32, dual=FON if dual else FOFF)
        else:
            final(tag, m, r, kind, addr, CONT['ml3x_btn'], regs[13] - PRO['ml3x_btn'], {4: BTNOBJ, 5: 0xB5000002, 6: state, 7: 0xB7000004})
            check(r[0] == BTNOBJ and r[1] == state, '%s: 续体入口 r0 = 对象, r1 = 状态' % tag)
            same_as_v18(tag, m, regs, H['ml3x_btn'], CONT['ml3x_btn'])
            d = diag_parse(m)
            check(d['tag'] == TOUCH['ml3x_btn'] and d['hooks'] == 0, '%s: 到达标记 %02X, 探针没跑' % (tag, TOUCH['ml3x_btn']))
        return m

    m = h2go('H2 hold press (dual)', L.HOLD_ID, 1, 'swallow')
    check(m.u32(L.ST4) == FON, 'H2 hold 按下 (双键盘开): 吞, 开关不动')
    h2go('H2 hold release (dual)', L.HOLD_ID, 2, 'swallow')
    h2go('H2 hold press (program MIDI)', L.HOLD_ID, 1, 'stock', prog=DAW_PROG)
    h2go('H2 hold press (stale on, program MIDI)', L.HOLD_ID, 1, 'stock', prog=DAW_PROG, fon=True, held=1, notes={3: bytes([55, 58, 62])})
    m = h2go('H2 hold enters (stale off, program DUAL)', L.HOLD_ID, 1, 'swallow', fon=False)
    check(m.u32(L.ST4) == FON, 'H2 hold 按下 (程序 DUAL, 开关原为关): 刷新成开, 吞')
    for tag, id_, state in (('H2 Oct+ press (dual)', 0x17, 1), ('H2 Oct- release (dual)', 0x18, 2), ('H2 Shift+Oct+ (dual)', 0x17, 1), ('H2 id 0x14 (dual)', 0x14, 1)):
        h2go(tag, id_, state, 'stock', shift=(id_ == 0x17 and tag.endswith('(dual)') and 'Shift' in tag))
    m, _ = new(prog=DAW_PROG, fon=True, held=1, notes={0: bytes([48, 52, 55])}, s29=1)
    regs = h2(m, rnd, 0x17, 1)
    m, r, kind, addr = go(m, regs, H['ml3x_btn'])
    check(addr == CONT['ml3x_btn'] and m.log == offs0 + leds_off and m.u32(L.ST4) == FOFF and m.s16(S29) == 0,
          'H2 Oct+ (程序 MIDI, 开关原为开, 垫 0 响着): 音全关 + 灭灯, 开关 = 关, S[0x29] 写回 0, 事件交原厂 %s' % (m.log,))

    # ---- H6: 原厂 Shift+垫处理函数 FUN_08024B20 的开头 (push {r4-r7,lr} ; sub sp,#0x2C 之后的两条 ldrb / cmp 被换成 bl)
    #      模式里: Shift+垫 全吞 (r0 = 1, r4-r7 = 调用者的, sp = 函数入口, 回调用者), Shift+pad 3 (PAD_PROG = 切程序) 例外
    #      模式外 / pad 3: 重做那两条, 回 0x08024B2E (= 原厂自己的 bne), 与 v18 从同一状态跑到 0x08024B30 / 0x08024B42 的结果一样
    SPAD = L.SITES['ml3x_spad'] - L.PROLOGUE['ml3x_spad']          # 函数入口 FUN_08024B20 (原厂 prologue 之后才是挂钩点)

    def h6(m, pad, flag):
        """函数入口 sp = top, 原厂帧 64 B 已在栈上 (钩子处 sp = top - 64): r4-r7 / lr 在 top-20.., [top-4] = 调用者的返回地址"""
        top = rnd.randrange(STACK_LO, STACK_HI) & ~7
        m.wr(top - 64, bytes(rnd.randrange(256) for _ in range(64)))
        m.wr(top - 20, struct.pack('<5I', 0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004, RET_ADDR | 1))
        obj = 0x2000510C                   # FUN_08024B20 的 self
        m.wr(obj + 0x13, bytes([flag]))
        regs = entry(rnd, r0=obj, r1=pad, r2=0x12345678)
        regs[4:12] = [0xCA000000 + i for i in range(4, 12)]     # 调用者的 r4-r11 (函数 prologue 把 r4-r7 存进帧)
        regs[13] = top
        m.stops.update({0x08024B30: 'x', 0x08024B42: 'x'})
        return regs, top

    for pad in (L.PAD_ID0, L.PAD_ID0 + 1, L.PAD_ID0 + 7):
        for flag in (0, 1):
            m, _ = new()
            regs, top = h6(m, pad, flag)
            frame = m.rd(top - 64, 64)              # 原厂帧 (调用者的 r4-r7 / lr 在它下面): 吞 = 原样留着
            m, r, kind, addr = go(m, regs, SPAD)
            final('H6 Shift+pad %d flag %d (dual)' % (pad - L.PAD_ID0 + 1, flag), m, r, kind, addr, RET_ADDR, top, keep4_11 if False else {i: 0xCA000000 + i for i in range(4, 12)}, r0=1)
            check(m.log == [] and m.rd(top - 64, 64)[:44] == frame[:44] and m.rd(top - 20, 16) == struct.pack('<4I', 0xCA000004, 0xCA000005, 0xCA000006, 0xCA000007), 'H6 Shift+pad %d (双键盘开, 对象+0x13 = %d): 吞, 什么都没发, 原厂的 44 B 局部区没被碰, 它帧里的 r4-r7 = 调用者的 %s' % (pad - L.PAD_ID0 + 1, flag, m.log))
    for tag, kw, pad in (('Shift+pad 3 (program switch)', dict(), L.PAD_PROG), ('Shift+pad 1, program MIDI', dict(prog=DAW_PROG), L.PAD_ID0),
                         ('Shift+pad 1, stale on + program MIDI', dict(prog=DAW_PROG, fon=True, held=1, notes={0: bytes([48, 52, 55])}), L.PAD_ID0)):          # 垫 0 按着 (响着)
        for flag in (0, 1):
            m, _ = new(**kw)
            regs, top = h6(m, pad, flag)
            frame = m.rd(top - 64, 64)
            m, r, kind, addr = go(m, regs, SPAD)
            stop = 0x08024B30 if flag == 0 else 0x08024B42
            v = Machine(v18, m.uc.mem_read(RAM_BASE, RAM_SIZE))
            v.stops = {0x08024B30: 'x', 0x08024B42: 'x'}
            v.set_regs(regs)
            kind2, addr2 = v.run(SPAD)
            vr = v.regs()
            stale = kw.get('fon') is True            # 开关原为开 + 程序已不是: H6 自己也先音全关 (与 H1 / H2 / H3 同一段 ml3x_mode)
            want_log = ([('midi', 0x80, k, 0) for k in (48, 52, 55)] + leds_off[:2] + leds_off[2:]) if stale else []
            live = [i for i in range(16) if i not in (3, 14) and not (stale and i == 12)]       # 开关原为开: 我们先调了原厂函数 (全关 / 灭灯) -> r3 是它们留下的 (原厂的 r3 在这里本来就是调用者的临时值); lr 由 ml3x_spad_pass 从原厂帧里取回
            diff = ['%s %08X!=%08X' % (NAMES[i], r[i], vr[i]) for i in live if r[i] != vr[i]]
            check(kind == 'stop' and addr == stop and (kind2, addr2) == ('stop', stop) and not diff and m.log == want_log,
                  'H6 %s (对象+0x13 = %d): 原厂的两条重做, 停在 %08X (实际 %s %08X, v18 %s %08X), 全部寄存器 + 标志 == v18 %s%s' % (tag, flag, stop, kind, addr, kind2, addr2, '' if not diff else diff, '' if m.log == [] else ' ' + str(m.log)))
    m, _ = new(prog=DAW_PROG, fon=True, held=1, notes={0: bytes([48, 52, 55])}, s29=1)
    regs, top = h6(m, L.PAD_ID0, 0)
    m, r, kind, addr = go(m, regs, SPAD)
    v = Machine(v18, m.uc.mem_read(RAM_BASE, RAM_SIZE))
    v.stops = {0x08024B30: 'x'}
    v.set_regs(regs)
    v.run(SPAD)
    vr = v.regs()
    diff = ['%s %08X!=%08X' % (NAMES[i], r[i], vr[i]) for i in range(16) if i not in (3, 12, 14) and r[i] != vr[i]]
    check(addr == 0x08024B30 and not diff and m.u32(L.ST4) == FOFF and m.s16(S29) == 0 and m.log[:3] == offs0,
          'H6 (程序 MIDI, 开关原为开): 音全关 + 灭灯, 开关 = 关, S[0x29] 写回 0, 然后原厂 %s %s %s %s %s' % (diff, hex(addr), m.u32(L.ST4) == FOFF, m.s16(S29), m.log[:4] == offs0))

    # ---- H3: pads (the stock's own numbering: pad n = id PAD_ID0 + n - 1, its LED = PAD_IDX0 + n - 1 = 4..11)
    m, _ = new(fon=True)
    regs = h3(m, rnd, (0, PAD_ID0, 100))
    m, r, kind, addr = go(m, regs, H['ml3x_pad'])
    final('H3 pad 1 press', m, r, kind, addr, RET_ADDR, regs[13], keep47, r0=1)
    check(m.log == [('padrel', KPLAY, PAD_ID0)] + leds(0, True) + [('midi', 0x90, 48, 100), ('midi', 0x90, 52, 100), ('midi', 0x90, 55, 100)],
          'H3 pad 1 press: PADREL + 原厂点灯 (颜色函数 (控制器, 灯号 4, 按下) -> 置位 (LED 子对象, 4, 颜色 x4)) + C3 E3 G3 %s' % (m.log,))
    st = st_parse(m)
    check(st['held'] == 1 and st['notes'][0] == [48, 52, 55] and st['cnt'][0] == 3, 'H3 pad 1 press: 状态块 %s' % st)
    check(m.rd(KHELD, 2) == heldbits(0), 'H3 pad 1 press: 原厂"垫按住"位 KCTRL+0xCC = %s (垫 n 的位 = (灯号 & 7), 字节 = 灯号 >> 3, 灯号 = 3 + n)' % m.rd(KHELD, 2).hex())
    boxed('H3 pad 1 press', m, L.TAGS['PAD_DUAL'], regs[13], PRO['ml3x_pad'] + 32)

    for tag, ev in (('H3 pad 1 release', (0, PAD_ID0, 0)), ('H3 pad 1 release evt', (1, PAD_ID0, 0))):
        m, _ = new()
        set_state(m, fon=True, held=1, notes={0: bytes([48, 52, 55])})
        m.wr(KHELD, heldbits(0))
        m.wr(EV, packev(*ev))
        regs = h3(m, rnd, ev)
        m.log = []
        m, r, kind, addr = go(m, regs, H['ml3x_pad'])
        final(tag, m, r, kind, addr, RET_ADDR, regs[13], keep47, r0=1)
        want = ([('padrel', KPLAY, PAD_ID0)] if ev[0] == 0 else []) + [('midi', 0x80, 48, 0), ('midi', 0x80, 52, 0),
                                                                                      ('midi', 0x80, 55, 0)] + leds(0, False)
        check(m.log == want, '%s: log %s' % (tag, m.log))            # type 0: 原生值处理函数先做的簿记; type 1(松开事件): 没有
        st = st_parse(m)
        check(st['held'] == 0 and st['cnt'][0] == 0 and m.rd(KHELD, 2) == b'\x00\x00', '%s: 状态块 %s, 原厂"垫按住"位清零 %s' % (tag, st, m.rd(KHELD, 2).hex()))

    # ---- cs16: knob 7 = the scale mode (PACK bits 4..6 = the index into L.MODES; 0 = the chord type's own scale, untouched).
    #      Every note of a chord goes out at once again (cs15's strum queue, SysTick hook and PendSV vector are gone).
    MN = [n.rstrip(b'\0') for n in L.MODE_NAMES]
    MNAMES = [n.decode() for n in MN]
    for md in range(1, L.MODE_N):
        m = knob('H1 knob 7 right -> mode %d' % md, 7, RIGHT, rel_log({}) + mark('S', md) + [pop(PS['str_mode'], MN[md])], pack=pack(mode=md - 1))
        check(m.rd(L.PACK, 1)[0] == L.PACK0 | (md << L.MODE_SHIFT), 'cs16 H1 旋钮 7 右转到调式 %d %s: PACK bit 4-6 = %d (%02X)' % (md, MNAMES[md], md, m.rd(L.PACK, 1)[0]))
    m = knob('H1 knob 7 wraps at the top', 7, RIGHT, rel_log({}) + mark('S', 0) + [pop(PS['str_mode'], MN[0])], pack=pack(mode=L.MODE_N - 1))
    check(m.rd(L.PACK, 1)[0] == L.PACK0, 'cs16 H1 旋钮 7 顶档右转: 回到 0 Type (%02X)' % m.rd(L.PACK, 1)[0])
    m = knob('H1 knob 7 left from 0', 7, LEFT, rel_log({}) + mark('S', L.MODE_N - 1) + [pop(PS['str_mode'], MN[L.MODE_N - 1])])
    check(m.rd(L.PACK, 1)[0] == L.PACK0 | ((L.MODE_N - 1) << L.MODE_SHIFT), 'cs16 H1 旋钮 7 从 0 左转: 到顶档 %d (%02X)' % (L.MODE_N - 1, m.rd(L.PACK, 1)[0]))
    # a sounding chord is switched off by the mode step (like the pad octave): pad 1 held, knob 7 -> three Note Offs
    m, _ = new(ctype=3, B=(3, 0, 4, 7))
    go(m, h3(m, rnd, (0, PAD_ID0, 100)), H['ml3x_pad'])          # pad 1 down: C3 E3 G3
    m.log = []
    regs, top = h1(m, rnd, KN(7), RIGHT)
    swallowed('H1 knob 7 with pad 1 sounding', m, regs, top, rel_log({0: (48, 52, 55)}) + mark('S', 1) + [pop(PS['str_mode'], MN[1])])
    check(st_parse(m)['held'] == 0 and st_parse(m)['cnt'][0] == 0, 'cs16 H1 旋钮 7: 响着的垫关掉 (held = 0, 音数 0)')
    # the pads under every mode: pad k = the k-th, (k+2)-th, (k+4)-th degree of the mode's scale (the model says the same)
    for md in range(L.MODE_N):
        for pd in range(7):
            m, _ = new(ctype=3, B=(3, 0, 4, 7), pack=L.PACK0 | (md << L.MODE_SHIFT))
            go(m, h3(m, rnd, (0, PAD_ID0 + pd, 100)), H['ml3x_pad'])
            ons = [e for e in m.log if e[0] == 'midi']
            want = chord_model(pd, 0, 0, (3, 0, 4, 7), 3, 0, L.CNT0, md)
            check(ons == [('midi', 0x90, x, L.VEL0) for x in want],
                  'cs16 H3 调式 %d %-10s 垫 %d: %s%s' % (md, MNAMES[md], pd + 1, want, '' if ons == [('midi', 0x90, x, L.VEL0) for x in want] else '  实际 %s' % (ons,)))
    # mode 0 keeps the chord type's own scale: Min (type 4) = the natural minor scale, whatever the table's entry 0 says
    m, _ = new(ctype=4, B=(3, 0, 3, 7))
    go(m, h3(m, rnd, (0, PAD_ID0 + 1, 100)), H['ml3x_pad'])
    check([e for e in m.log if e[0] == 'midi'] == [('midi', 0x90, 50, L.VEL0), ('midi', 0x90, 53, L.VEL0), ('midi', 0x90, 56, L.VEL0)],
          'cs16 H3 调式 0 + 和弦类型 Min: 垫 2 = D3 F3 Ab3 (自然小调的第 2, 4, 6 级 = 减三和弦: 类型自己的音阶, 不看调式表) %s' % ([e for e in m.log if e[0] == 'midi'],))
    # a parallel chord type (13 User) does not look at the scale at all
    m, _ = new(ctype=13, B=(3, 0, 4, 7), pack=L.PACK0 | (3 << L.MODE_SHIFT))
    go(m, h3(m, rnd, (0, PAD_ID0 + 1, 100)), H['ml3x_pad'])
    check([e for e in m.log if e[0] == 'midi'] == [('midi', 0x90, 50, L.VEL0), ('midi', 0x90, 54, L.VEL0), ('midi', 0x90, 57, L.VEL0)],
          'cs16 H3 调式 3 + 和弦类型 User: 平行和弦照旧 (D3 F#3 A3) %s' % ([e for e in m.log if e[0] == 'midi'],))
    m, _ = new(fon=True)
    regs = h3(m, rnd, (0, PAD_ID0 + 7, 90))
    m, r, kind, addr = go(m, regs, H['ml3x_pad'])
    final('H3 pad 8 press', m, r, kind, addr, RET_ADDR, regs[13], keep47, r0=1)
    check(m.log == [('padrel', KPLAY, PAD_ID0 + 7)] + leds(7, True) + [('midi', 0x90, 60, 100), ('midi', 0x90, 64, 100), ('midi', 0x90, 67, 100)]
          and st_parse(m)['held'] == 0x80 and st_parse(m)['notes'][7] == [60, 64, 67] and m.rd(KHELD, 2) == heldbits(7),
          'H3 pad 8 press (cs14): 垫 1 的和弦高八度 = C4 E4 G4 (力度 = VEL 100, 不是事件的 90), 灯号 11 %s' % (m.log,))
    m.wr(EV, packev(1, PAD_ID0 + 7, 0))
    regs = h3(m, rnd, (1, PAD_ID0 + 7, 0))
    m.log = []
    m, r, kind, addr = go(m, regs, H['ml3x_pad'])
    check(m.log == [('midi', 0x80, 60, 0), ('midi', 0x80, 64, 0), ('midi', 0x80, 67, 0)] + leds(7, False) and st_parse(m)['held'] == 0 and m.rd(KHELD, 2) == b'\x00\x00',
          'H3 pad 8 release: Note Off x3 + 灭灯 %s' % (m.log,))
    # 转位 / 音数 / 力度 (旋钮 3 / 4 / 8 的字段) 进到音里: 转位 1 (最低的 1 个音翻高八度), 音数 4 (4 个音里的前 3 个), 力度 77
    m, _ = new(fon=True, pack=pack(inv=1, cnt=3), vel=77, ctype=7, B=(4, 0, 4, 7, 11))
    regs = h3(m, rnd, (0, PAD_ID0, 100))
    m, r, kind, addr = go(m, regs, H['ml3x_pad'])
    check(m.log == [('padrel', KPLAY, PAD_ID0)] + leds(0, True) + [('midi', 0x90, 60, 77), ('midi', 0x90, 52, 77), ('midi', 0x90, 55, 77)],
          'H3 pad 1 with the knob fields (Maj7, 转位 1, 音数 3, 力度 77): C3 E3 G3 B3 -> 最低的 1 个音 C3 翻高八度, 只发前 3 个: C4(60) E3 G3 %s' % (m.log,))
    m, _ = new(fon=True, pack=pack(inv=0, cnt=2), vel=127, ctype=1, B=(2, 0, 12))
    regs = h3(m, rnd, (0, PAD_ID0, 100))
    m, r, kind, addr = go(m, regs, H['ml3x_pad'])
    check(m.log == [('padrel', KPLAY, PAD_ID0)] + leds(0, True) + [('midi', 0x90, 48, 127), ('midi', 0x90, 60, 127)],
          'H3 pad 1 (Octave 类型, 音数 2, 力度 127): C3 C4, 力度 127 %s' % (m.log,))

    # ---- H3: what is not ours goes back into the stock code with its frame and the registers the stock still
    #      needs: the release of a pad this mode did not press (down before the mode was entered -- the stock owns
    #      its Note Off), ids just below / above the pads, type 2, type 4. No bookkeeping call, no LED, nothing written.
    #      Comparison point = the entry of the stock continuation's first callee (FUN_0800CCE0: an AAPCS boundary):
    #      its argument registers + r4-r11 / sp / lr must be what v18 has there (r2 / r3 / r0 are rewritten by the
    #      stock before it reads them; the same rule as part A).
    stop, args_live = first_bl(v18, CONT['ml3x_pad'] & ~1)
    cmp = [int(n[1]) for n in args_live] + list(range(4, 15))
    for tag, ev in (('H3 unheld release', (0, PAD_ID0, 0)), ('H3 unheld release evt', (1, PAD_ID0, 0)),
                    ('H3 id below pads', (0, PAD_ID0 - 1, 100)), ('H3 id above pads', (0, PAD_ID0 + L.PAD_N, 100)),
                    ('H3 type 2', (2, PAD_ID0, 100)), ('H3 type 4', (4, PAD_ID0, 100))):
        m, _ = new(fon=True)
        regs = h3(m, rnd, ev)
        del m.stops[CONT['ml3x_pad']]
        m.stops[stop] = 'cont'
        m, r, kind, addr = go(m, regs, H['ml3x_pad'])
        final(tag, m, r, kind, addr, stop, regs[13] - PRO['ml3x_pad'], {4: EV, 5: 0xB5000002, 6: 0xB6000003, 7: 0xB7000004})
        check(r[0] == OBJ and r[1] == 0x29 and r[4] == EV, '%s: 原生续体准备调用 FUN_0800CCE0(OBJ, 0x29): r1 = 被替换指令的原结果, r4 = 事件 (%08X %08X %08X)' % (tag, r[0], r[1], r[4]))
        v = Machine(v18, m.ram0)
        set_state(v, **m.st_kw)
        v.wr(KHELD, bytes(2))
        v.stops = {stop: 'cont'}
        v.set_regs(regs)
        kind, addr = v.run(H['ml3x_pad'])
        vr = v.regs()
        diff = ['%s %08X!=%08X' % (NAMES[i], r[i], vr[i]) for i in cmp if r[i] != vr[i]]
        check(kind == 'stop' and addr == stop and not diff, '%s: 原生续体第一条 bl 的被调函数入口处 参数寄存器 %s + r4-r11 / sp / lr == v18 %s' % (
            tag, ','.join(args_live), '' if not diff else diff))
        check(m.log == [] and m.rd(KHELD, 2) == bytes(2), '%s: 什么都没做 %s' % (tag, m.log))

    m, _ = new(fon=True, held=1, notes={0: bytes([48, 52, 55])})
    regs = h3(m, rnd, (3, PAD_ID0, 70 << 8))
    m, r, kind, addr = go(m, regs, H['ml3x_pad'])
    final('H3 pressure', m, r, kind, addr, RET_ADDR, regs[13], keep47, r0=1)
    check(m.log == [], 'H3 pressure (cs14): 吞掉, 什么都不发 (原厂每几毫秒送一次压力 = 0) %s' % (m.log,))

    m, _ = new(fon=True, held=0)
    regs = h3(m, rnd, (3, PAD_ID0, 70 << 8))
    m, r, kind, addr = go(m, regs, H['ml3x_pad'])
    check(m.log == [], 'H3 pressure on a released pad: nothing %s' % (m.log,))

    # ---- H5: keyboard forced mono. The stock engine does not return through lr: its epilogue
    #      (0x0800E5D0 `add sp,#0x64 ; pop {r4-r7} ; mov r8-r11,r4-r7 ; pop {r4,r5,r6,r7,pc}`) takes r4-r7 and its
    #      return address from the frame it finds at the body entry. Here the body's middle is skipped (its own
    #      push / sub are replayed by the stub) and the REAL epilogue instructions run on the frame our hook built.
    #      (cs2 called this body with `blx` from a 16 B frame: this pop took its return address from the caller's stack.)
    EPI = 0x0800E5D0
    epi = [(i.mnemonic + ' ' + i.op_str).strip() for i in Cs(CS_ARCH_ARM, CS_MODE_THUMB).disasm(img[EPI - APP_BASE:EPI - APP_BASE + 16], EPI)]
    check(epi[:2] == ['add sp, #0x64', 'pop {r4, r5, r6, r7}'] and 'pop {r4, r5, r6, r7, pc}' in epi,
          '播放引擎的结尾指令仍是 %s' % epi)
    keep4_11 = {i: 0xB4000001 + i - 4 for i in range(4, 12)}
    for seed in range(6):
        m, _ = new(fon=True, s0=1)
        m.stops = {RET_ADDR: 'ret'}                               # 续体这次是桩, 原生结尾真实执行
        seen = []

        def body_stub(mm, a):
            uc, sp = mm.uc, mm.uc.reg_read(UC_ARM_REG_SP)
            r8_11 = [uc.reg_read(r) for r in R[8:12]]
            seen.append((sp, uc.reg_read(UC_ARM_REG_LR), mm.s16(S0), list(a), mm.rd(sp, 20), r8_11, [uc.reg_read(r) for r in R[5:8]]))
            mm.wr(sp - 16, struct.pack('<IIII', r8_11[0], r8_11[1], r8_11[2], uc.reg_read(UC_ARM_REG_LR)))   # push {r8-r11}
            uc.reg_write(UC_ARM_REG_SP, sp - 116)                                                  # + sub sp,#0x64
            uc.reg_write(UC_ARM_REG_LR, EPI | 1)                                                   # -> 真实结尾
            return 0x1234
        m.mocks[PLAY_BODY] = body_stub
        regs = entry(rnd, r0=OBJ, r1=0x20000F00)
        for i in range(4, 12):
            regs[i] = 0xB4000001 + i - 4
        above = bytes(rnd.randrange(256) for _ in range(64))
        m.wr(regs[13], above)                                        # 调用者栈帧里的内容(任意): 不得被读成返回地址
        m, r, kind, addr = go(m, regs, H['ml3x_play'])
        final('H5 dual #%d' % seed, m, r, kind, addr, RET_ADDR, regs[13], keep4_11, r0=0x1234)
        sp_b, lr_b, s0_b, args, frame, r8_11, r5_7 = seen[0]
        check(len(seen) == 1 and lr_b == regs[11] and s0_b == 0 and args[0] == OBJ and args[1] == 0x20000F00,
              'H5 dual #%d: 函数体入口 lr = 调用者的 r11, 里面 S[0] = 0, 参数原样, 只进一次 %s' % (seed, seen))
        check(frame == struct.pack('<5I', *[regs[i] for i in range(4, 8)], sym['ml3x_play_ret'] | 1) and sp_b == regs[13] - 44
              and (sp_b + 116) % 8 == 0,
              'H5 dual #%d: 函数体入口栈帧 = {r4,r5,r6,r7,我们的返回地址}, sp = 入口-44, 函数体里 sp 8 对齐 (%s)' % (seed, frame.hex()))
        check(r5_7 == [regs[5], regs[9], regs[10]], 'H5 dual #%d: 续体首条 (mov r5,r8) 之前 r6/r7 = 调用者的 r9/r10 (被钩子替掉的两条 mov 由我们补做), r5 还是调用者的 %s' % (seed, r5_7))
        check(m.s16(S0) == 1 and m.rd(regs[13], 64) == above and m.log == [],
              'H5 dual #%d: S[0] 写回 1, 调用者栈没动, 没别的事发生 %s' % (seed, m.log))
        if seed == 0:
            boxed('H5 dual', m, L.TAGS['PLAY_DUAL'], regs[13], PRO['ml3x_play'] + 20)

    # ---- cs1: main encoder in chord mode
    def cs1_entry(m, rnd):
        top = rnd.randrange(STACK_LO, STACK_HI) & ~7
        f = bytearray(32)
        struct.pack_into('<III', f, 20, S4, S5, RET_ADDR | 1)        # FUN_08023F80: push {r4,r5,lr} + sub sp,#0x14
        m.wr(top - 32, f)
        regs = entry(rnd, r0=OBJ, r1=12, r4=OBJ)
        regs[13] = top - 32
        return regs, top

    m, _ = new(fon=True, s0=1, ctype=3, B=(3, 0, 4, 7))
    regs, top = cs1_entry(m, rnd)
    m, r, kind, addr = go(m, regs, m.u32(L.SITES['ml3x_enc12']) & ~1)
    final('cs1 enc', m, r, kind, addr, RET_ADDR, top, {4: S4, 5: S5}, r0=1)
    check(m.log == [('gets', 0), ('getp', 0x1B), ('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72), ('getb', 0x22),
                    ('setb', 0x22, 4), ('setb', 0, 3), ('setb', 1, 0), ('setb', 2, 3), ('setb', 3, 7)] + mark('C', 4) + [pop(b'Chord Type', b'Min')],
          'cs1 enc: 3 Maj + right -> 4 min (先读增量, 再 ml3x_step: 守卫 -> 类型 -> 写入), 标记 + 弹窗 "Chord Type" / "Min" (名称表第 4 格) %s' % (m.log,))
    check(m.s16(B22) == 4 and m.s16(B0) == 3 and m.s16(B0 + 4) == 3, 'cs1 enc: B[0x22] = 4 (min), B[] = 3,0,3,7')
    boxed('cs1 enc', m, L.TAGS['ENC12'], regs[13], 24)

    m, _ = new(fon=True, s0=0)
    regs, top = cs1_entry(m, rnd)
    m, r, kind, addr = go(m, regs, m.u32(L.SITES['ml3x_enc12']) & ~1)
    final('cs1 enc off', m, r, kind, addr, 0x08024054, top - 32, {4: OBJ, 5: regs[5], 6: regs[6], 7: regs[7]})
    check(m.log == [('gets', 0)], 'cs1 enc chord mode off: 原样交给原生 %s' % (m.log,))

    m, _ = new(fon=True, s0=1, ctype=13)
    regs, top = cs1_entry(m, rnd)
    m, r, kind, addr = go(m, regs, m.u32(L.SITES['ml3x_enc12']) & ~1)
    check(m.log == [('gets', 0), ('getp', 0x1B), ('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72), ('getb', 0x22),
                    ('setb', 0x22, 1), ('setb', 0, 2), ('setb', 1, 0), ('setb', 2, 12)] + mark('C', 1) + [pop(b'Chord Type', b'Oct')],
          'cs1 enc: 13 User + right -> 1 Octave, 弹窗 "Chord Type" / "Oct" %s' % (m.log,))
    # 有键盘音在响: 守卫在 ml3x_step 里 (H1 也走它) -> 类型不动, 没标记没弹窗, 事件照样算处理过
    m, _ = new(fon=True, s0=1, ctype=5)
    std_mocks(m, delta=1, qempty=0)
    regs, top = cs1_entry(m, rnd)
    m, r, kind, addr = go(m, regs, m.u32(L.SITES['ml3x_enc12']) & ~1)
    check(kind == 'stop' and addr == RET_ADDR and r[13] == top and m.log == [('gets', 0), ('getp', 0x1B), ('qempty', m.u32(m.u32(0x08036770) + 0x1C) + 0x72)]
          and m.s16(B22) == 5, 'cs1 enc with a sounding keyboard note: 类型不动, 没标记没弹窗, 回 FUN_08023F80 的出口 (%s)' % (m.log,))
    # 左转 / 12 -> 13 (User) / 边界: 每种类型的名称 = 名称表里对应的那一格 (布局模块 CHORD_NAMES; names 在 H1 那一段已经建好)
    for tag, kw, delta, want in (('cs1 left', dict(ctype=1), -1, 13), ('cs1 12 -> 13', dict(ctype=12), 1, 13), ('cs1 0 -> 1', dict(ctype=0), 1, 1),
                                 ('cs1 -1 (0x3F)', dict(ctype=5), 0x3F, 4), ('cs1 +1 (0x01)', dict(ctype=5), 1, 6), ('cs1 fast right', dict(ctype=10), 25, 11)):
        m, _ = new(fon=True, s0=1, **kw)
        std_mocks(m, delta=delta)
        regs, top = cs1_entry(m, rnd)
        m, r, kind, addr = go(m, regs, m.u32(L.SITES['ml3x_enc12']) & ~1)
        check(kind == 'stop' and addr == RET_ADDR and m.log[-1] == pop(b'Chord Type', names[want].encode()) and m.log[-2] == mark('C', want)[1]
              and m.s16(B22) == want, '%s: 新类型 %d, 弹窗 "Chord Type" / "%s" %s' % (tag, want, names[want], m.log[-2:]))

    # ---- cs1: chord load
    for tag, ctype, log in (('cs1 load Maj7', 7, [('getb', 0x22), ('setb', 0x22, 7), ('setb', 0, 4), ('setb', 1, 0), ('setb', 2, 4),
                                                 ('setb', 3, 7), ('setb', 4, 11)]),
                            ('cs1 load Off', 0, [('getb', 0x22), ('origload', 0x22001111)])):
        m, _ = new(fon=True, ctype=ctype)
        regs = entry(rnd, r0=0x22001111)
        regs[4:8] = [0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004]
        m, r, kind, addr = go(m, regs, sym['ml3x_load'])
        final(tag, m, r, kind, addr, RET_ADDR, regs[13], keep47)
        check(m.log == log, '%s: log %s' % (tag, m.log))


# ---------------------------------------------------------------- C. random pads vs model
def part_c(img, rnd, n=200):
    print('C. 随机: 垫按下发出的音 == 模型 chord_model (cs14: 转位 / 音数 / 垫 8; cs16: 调式); 松开 == 按下记下的音')
    H = entries({h[3]: h[1] for h in HOOKS})
    tab = V.parse_chord_tab()
    bad = 0
    for t in range(n):
        idx = rnd.randrange(8)
        poct, s2, ch, vel = rnd.randrange(-4, 5), rnd.randrange(-11, 12), rnd.randrange(16), rnd.randrange(1, 128)
        inv, cnt, mode = rnd.randrange(3), rnd.randrange(2, 6), rnd.randrange(L.MODE_N)      # cs15: 旋钮 3 / 4 (旋钮 1 = 转调 s2); cs16: 旋钮 7 = 调式
        ctype = rnd.choice([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 13])
        if ctype == 13:
            k = rnd.randrange(1, 9)
            B = [k, 0] + sorted(rnd.sample(range(1, 25), k - 1)) + [0] * (7 - k)
        elif ctype == 0:
            B = [0] * 9
        else:
            e = tab[ctype][1]
            B = e + [0] * (9 - len(e))
        want = chord_model(idx, poct, s2, B, ctype, inv, cnt, mode)
        m = Machine(img, bytes(rnd.randrange(256) for _ in range(RAM_SIZE)))
        set_state(m, fon=True, poct=poct, s2=s2, ch=ch, ctype=ctype, B=B, pack=(inv | ((cnt - 2) << L.CNT_FSHIFT) | (mode << L.MODE_SHIFT)), vel=vel)
        std_mocks(m)
        m.wr(KHELD, bytes(2))
        m.stops = {RET_ADDR: 'ret'}
        m.wr(EV, packev(0, PAD_ID0 + idx, vel))
        regs = entry(rnd, r0=KCTRL, r1=EV)
        regs[4:8] = [0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004]
        m.set_regs(regs)
        kind, addr = m.run(H['ml3x_pad'])
        ons = [e for e in m.log if e[0] == 'midi']
        st = st_parse(m)
        led, col = [e for e in m.log if e[0] == 'led'], [e for e in m.log if e[0] == 'color']
        hb = [0, 0]                   # 原厂"垫按住"位: 位 = 灯号 & 7, 字节 = 灯号 >> 3
        hb[(PAD_IDX0 + idx) >> 3] |= 1 << ((PAD_IDX0 + idx) & 7)
        ok = (kind == 'stop' and addr == RET_ADDR and m.regs()[13] == regs[13]
              and ons == [('midi', 0x90 | (ch & 0xF), x, vel & 0x7F) for x in want]
              and st['notes'][idx][:len(want)] == want and st['cnt'][idx] == len(want)
              and col == [('color', KCTRL, PAD_IDX0 + idx, 1)] and led == [('led', KLED, PAD_IDX0 + idx, colour(PAD_IDX0 + idx, True))]
              and m.rd(KHELD, 2) == bytes(hb))
        # release
        m.log = []
        m.wr(EV, packev(rnd.choice([0, 1]), PAD_ID0 + idx, 0))
        m.set_regs(regs)
        kind, addr = m.run(H['ml3x_pad'])
        offs = [e for e in m.log if e[0] == 'midi']
        st2 = st_parse(m)
        ok &= (kind == 'stop' and addr == RET_ADDR and offs == [('midi', 0x80 | (ch & 0xF), x, 0) for x in want]
               and st2['cnt'][idx] == 0 and st2['held'] == 0 and m.rd(KHELD, 2) == bytes(2)
               and m.log[-2:] == [('color', KCTRL, PAD_IDX0 + idx, 0), ('led', KLED, PAD_IDX0 + idx, colour(PAD_IDX0 + idx, False))])
        if not ok:
            bad += 1
            if bad <= 5:
                print('  FAIL: idx %d poct %d s2 %d ch %d type %d inv %d cnt %d mode %d B %s: ons %s want %s; offs %s; st %s' % (
                    idx, poct, s2, ch, ctype, inv, cnt, mode, B, ons, want, offs, st))
    check(bad == 0, 'C: %d/%d 个随机垫按下/松开不一致' % (bad, n))


# ---------------------------------------------------------------- D. black box
def part_d(img, sym, rnd, H):
    H = entries(H)
    print('D. 黑匣子: 探针 / 报告 (CC 通道 16) / 标记 / 故障记录 / 回读记录 / NMI 奇偶自愈 / 符号流解码')
    PROBE, FAULT, NMI, REPORT, MARK = (sym[k] for k in ('ml3x_probe', 'ml3x_fault', 'ml3x_nmi', 'ml3x_report', 'ml3x_mark'))
    RIGHT = L.ENC_CW
    ENC = H['ml3x_enc']                       # 从原生函数入口 FUN_080132EC 进入 (cs9): 透传 = 回到续体, 吞掉 = 原生 epilogue -> 回调用者 (r0 不保证)
    check(struct.unpack_from('<II', img, 0x08008808 - APP_BASE) == (NMI | 1, FAULT | 1),
          'NMI / HardFault 向量 -> ml3x_nmi|1, ml3x_fault|1 (%08X / %08X)' % (NMI, FAULT))
    # ml3x_fault 写完 AIRCR 后的自环地址
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    a, loop = FAULT, None
    while a < FAULT + 0x200:
        ins = next(md.disasm(img[a - APP_BASE:a - APP_BASE + 4], a, count=1))
        if ins.mnemonic == 'b' and int(ins.op_str.replace('#', ''), 16) == a:
            loop = a
            break
        a += ins.size
    check(loop is not None, 'ml3x_fault 末尾找到自环 %s' % ('%08X' % loop if loop else ''))

    def box(tick=5000, recs=0, prod=None, magic=True, tickp=True, pef=0, optr=0, ram=None, state=True, hooks=1, **st):
        """随机 RAM + 已初始化的状态块和黑匣子块 (RECS / PROD / 钩子计数可设; magic=False: 上电后还没被任何钩子初始化;
        state=False: RAM 原样给 = 复位后的机器, 不重写状态块); tick 桩返回 tick; CFGR2 / OPTR / ICSR / DFSR / DHCSR 置成已知值"""
        m = Machine(img, bytes(rnd.randrange(256) for _ in range(RAM_SIZE)) if ram is None else ram)
        if state:
            set_state(m, **st)                # 状态块 (set_state 也会写黑匣子块和 tick 指针, 所以先调)
        if magic:
            if state:
                m.wr(L.HOOKS, struct.pack('<I', hooks))
                m.wr(L.RECS, struct.pack('<HH', recs, recs if prod is None else prod))
        else:
            m.wr(DIAG, bytes(rnd.randrange(256) for _ in range(DIAGLEN)))
            m.wr(DIAG, bytes(4))              # 魔数 = 0: 没初始化
        m.wr(TICKP, struct.pack('<I', (TICKFN | 1) if tickp else 0))
        m.wr(SYSCFG_CFGR2, struct.pack('<I', 0x01000002 | (pef << 8)))
        m.wr(FLASH_OPTR, struct.pack('<I', (0x3FFFEBFF & ~(1 << 22)) | (optr << 22)))   # 复位值, 位 22 RAM_PARITY_CHECK = optr
        m.wr(ICSR, struct.pack('<I', 0x12345678))
        m.wr(DFSR, struct.pack('<I', DFSR_MODEL))                 # BKPT | DWTTRAP | VCATCH + 第 5, 6, 8 位: 第 0 位是 0, 第 8 位在符号之外
        m.wr(DHCSR, struct.pack('<I', DHCSR_MODEL))                # 只有 C_DEBUGEN: 和 DFSR 的位不一样, 读错寄存器会被抓到
        std_mocks(m)
        m.mocks[TICKFN] = lambda mm, a_: (mm.log.append(('tick',)), tick)[1]
        m.stops = {RET_ADDR: 'ret'}
        return m

    popups = lambda m: [e for e in m.log if e[0] == 'popup']     # noqa: E731
    ticks = lambda m: len([e for e in m.log if e[0] == 'tick'])   # noqa: E731
    ccs = lambda m: [e for e in m.log if e[0] == 'midi' and e[1] == L.CCSTAT]   # noqa: E731

    def run(m, start, **fixed):
        regs = entry(rnd, **fixed)
        m.set_regs(regs)
        kind, addr = m.run(start)
        return regs, m.regs(), kind, addr

    # ---- 1. 探针透明: r0-r12 / sp 原样; 记 tag / 计数 / 入口 sp / 最低 sp / 双键盘标志; 没有待发记录时不发 (按钮 / 和弦载入连 tick 都不取)
    for tag in [L.TAGS[t] for t in L.PROBE_TAG.values()]:
        for k, tk in enumerate((5000, 1000)):
            regs = entry(rnd, r0=tag)
            m = box(tick=tk, recs=3, fon=True, optr=1)                # 已发 3 份 = 已产出 3 份: 无事可报
            m.set_regs(regs)
            kind, addr = m.run(PROBE)
            r = m.regs()
            check(kind == 'stop' and addr == RET_ADDR, 'probe tag %02X #%d: 回到调用者 (%08X)' % (tag, k, addr))
            check(r[:14] == regs[:14], 'probe tag %02X #%d: r0-r12 / sp 全部原样 %s' % (tag, k, [NAMES[i] for i in range(14) if r[i] != regs[i]]))
            d = diag_parse(m)
            check(d['magic'] == DIAGM and d['hooks'] == 2 and d['tag'] == tag and d['esp'] == regs[13] and d['minsp'] == regs[13]
                  and d['fdual'] == FON and d['recs'] == 3 and d['prod'] == 3,
                  'probe tag %02X #%d: 计数 +1, tag, 入口 sp / 最低 sp = 探针入口 sp, 双键盘标志 = 开, 发送计数不动 %s' % (
                      tag, k, {k2: '%X' % d[k2] for k2 in ('magic', 'hooks', 'tag', 'esp', 'minsp', 'fdual', 'recs', 'prod')}))
            check(ccs(m) == [] and popups(m) == [] and ticks(m) == (0 if tag in [L.TAGS[t] for t in L.NO_REPORT] else 1),
                  'probe tag %02X #%d: 不发 CC, 不弹窗; 只有会报告的路径取一次 tick %s' % (tag, k, m.log))
    # 最低 sp 只降不升
    m = box()
    for sp in (0x20023000, 0x20021F00, 0x20022000, 0x20021000):
        regs = entry(rnd, r0=L.TAGS['ENC'])
        regs[13] = sp
        m.set_regs(regs)
        m.run(PROBE)
    check(m.u32(L.HOOKS) == 5 and m.u32(L.MINSP) == STACK_LO, '探针: 计数 5, 最低 sp 取最小的 (%08X)' % m.u32(L.MINSP))

    # ---- 2. ml3x_report: 保 r1-r11 / ip / sp; 没事可报 -> 不发
    for k in range(4):
        regs = entry(rnd)
        m = box(tick=5000, recs=3, fon=True)
        m.set_regs(regs)
        kind, addr = m.run(REPORT)
        r = m.regs()
        check(kind == 'stop' and addr == RET_ADDR and r[1:14] == regs[1:14],
              'report #%d: 已发 = 已产出 -> 不发, r1-r11 / ip / sp 原样 (%08X)' % (k, addr))
        check(ccs(m) == [], 'report #%d: 不发 CC' % k)
    # 钩子计数低字节 = 0 (每 256 次) 补发 1 份; 否则不发
    for cnt, want in ((0x100, 12), (0x101, 0), (0x200, 12), (0, 12), (0xFF, 0), (0x10200, 12), (0x102FF, 0)):
        m = box(tick=5000)
        m.wr(L.HOOKS, struct.pack('<I', cnt))
        m.set_regs(entry(rnd))
        m.run(REPORT)
        check(len(ccs(m)) == want and m.u32(L.HOOKS) == cnt, '报告: 钩子计数 0x%X -> %d 个 CC (补发 1 份 / 不发)' % (cnt, want))
    # tick 指针 = 0 / 开机 3 s 内: 什么都不发
    for tagname, kw, ntk in (('tick 指针 = 0', dict(tickp=False, recs=0, prod=2), 0), ('开机 3 s 内', dict(tick=3060, recs=0, prod=2), 1)):
        m = box(**kw)
        m.set_regs(entry(rnd))
        kind, addr = m.run(REPORT)
        check(kind == 'stop' and len(ccs(m)) == 0 and ticks(m) == ntk and popups(m) == [] and diag_parse(m)['lasttick'] == 0,
              '报告: %s -> 什么都不发 (tick 取 %d 次, LASTTICK 不动) %s' % (tagname, ntk, m.log))

    # ---- 3. 有待发记录: 每次 12 个 CC, 游标接着走, 发满一份 RECS++, 发够份数就停
    m = box(tick=5000, recs=0, prod=2)
    regs, r, kind, addr = run(m, REPORT)
    d = diag_parse(m)
    check(kind == 'stop' and r[1:14] == regs[1:14] and [e[2] for e in ccs(m)] == list(range(0x40, 0x4C)) and d['cursor'] == 12
          and d['recs'] == 0 and d['prod'] == 2 and d['lasttick'] == 5000,
          '报告: 第一次 12 个 CC (0x40..0x4B), r1-r11 / ip / sp 原样, 游标 12, LASTTICK = 5000')
    for _ in range(3):
        run(m, REPORT)                                                  # 游标 12 -> 24 -> 36 -> 48
    check(diag_parse(m)['cursor'] == 48 and diag_parse(m)['recs'] == 0 and len(ccs(m)) == 48, '报告: 4 次后游标 48, 还没发满一份')
    run(m, REPORT)                                                      # 第 5 次: 发满一份 (51), 游标回 0 再走到 9
    d = diag_parse(m)
    check(d['cursor'] == 9 and d['recs'] == 1 and len(ccs(m)) == 60, '报告: 第 5 次发满 51 个符号 -> RECS 1, 游标 9, 共 60 个 CC')
    m.log = []
    for _ in range(4):
        run(m, REPORT)                                                  # 第 2 份: 9 -> 21 -> 33 -> 45 -> (45..50) 第 4 次发满
    d = diag_parse(m)
    check(d['cursor'] == 0 and d['recs'] == 2 and d['prod'] == 2 and len(ccs(m)) == 42, '报告: 再 4 次共 42 个符号 (从 9 接着发, 第 4 次发满 RECS 2 = PROD 就停, 游标 0, 不开半份) %s' % {k2: d[k2] for k2 in ('cursor', 'recs', 'prod')})
    m.log = []
    run(m, REPORT)
    check(len(ccs(m)) == 0 and ticks(m) == 1 and diag_parse(m)['recs'] == 2, '报告: 2 份发完 -> 停 (tick 还是取一次, 判断有没有倒退 / 补发)')

    # ---- 4. 经旋钮钩子 (H1): 有待发记录 = 报告照发, 旋钮事件照旧透传 (不吞); 吞掉的动作同样带报告
    def knob(m, id_, delta):
        """FUN_080132EC(KCTRL, id, value) 从原生函数入口跑 (黑匣子块 / 状态块由 box() 准备好); 进入时 sp = 函数入口, r4-r11 = 定值"""
        regs = entry(rnd, r0=KCTRL, r1=id_ & 0xFFFFFFFF, r2=delta & 0xFFFFFFFF)
        regs[4:12] = [0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004, 0xB8000005, 0xB9000006, 0xBA000007, 0xBB000008]
        regs[13] = frame_h1(m, rnd)
        m.set_regs(regs)
        kind, addr = m.run(ENC)
        return m, m.regs(), kind, addr, regs[13], regs

    def passed_regs(r, regs):
        """透传到续体: r0-r3 = 进函数时的, r4 = r0 / r6 = r1, r5 / r7-r11 不动, sp = 函数入口-24"""
        return r[0:4] == regs[0:4] and r[4] == regs[0] and r[5] == regs[5] and r[6] == regs[1] and r[7:12] == regs[7:12] and r[13] == regs[13] - PRO['ml3x_enc']

    exp_words = echo_expect(img, sym)             # 从镜像字节算出来的回读记录 11 个字 (设备每份开头从 flash 读回的必须等于它)
    exp_echo = echo_symbols(exp_words)
    exp28 = exp_words[:6] + [w & 0xFFFFFFF for w in exp_words[6:]]   # 符号流拼回来的: 钩子字 5 个符号 = 35 位 (整个字), 段求和 4 个符号 = 28 位
    m = box(tick=3072, magic=False, prog=L.PROG_DUAL)
    m.stops = {RET_ADDR: 'ret', CONT['ml3x_enc']: 'cont'}
    m, r, kind, addr, top, regs = knob(m, ENC_ID + 8, RIGHT)
    check(kind == 'stop' and addr == RET_ADDR and r[13] == top and r[4:12] == regs[4:12] and m.log == [('tick',)] + mark('V', L.VEL0 + 1) + [('popup', b'Pad Vel', b'101', 1), ('tick',)]
          and st_parse(m)['popend'] == 3072 + L.HOLD_MS and m.u32(L.ST4) == FON and m.u32(ST) == L.STMAGIC,
          'cs15 H1 旋钮 8 右转 + 上电后第一次事件 (程序 = 双键盘): 例行 tick + 状态块初始化 + 力度 100 -> 101 + 标记 V=101 + 弹窗 "Pad Vel" / "101", 弹窗后取 tick 记窗口终点, 吞掉 -> 回调用者 (%08X) %s' % (addr, m.log))
    # ---- 5. 标记: 保 r0-r11 / sp (r12 / lr 由原厂发送函数和 bl 决定, 不保证), 发 2 个 CC
    regs = entry(rnd, r0=L.MARK_P, r1=9)
    m = box()
    m.set_regs(regs)
    kind, addr = m.run(MARK)
    r = m.regs()
    check(kind == 'stop' and addr == RET_ADDR and r[0:12] == regs[0:12] and r[13] == regs[13] and m.log == [('midi', L.CCSTAT, L.CC0, L.MARK_P), ('midi', L.CCSTAT, L.CC0 + 1, 9)],
          'ml3x_mark: 发 CC 0x40=0x50, 0x41=9, 保 r0-r11 / sp (%08X) %s %s' % (addr, m.log, [NAMES[i] for i in range(12) if r[i] != regs[i]] + [
              'sp %08X!=%08X' % (r[13], regs[13]) if r[13] != regs[13] else '']))

    # ---- 6. 故障记录 (ml3x_fault)
    def fault(m, pc, lr, xpsr=1 << L.XPSR_T_BIT, start=None):
        sp = rnd.randrange(STACK_LO, STACK_HI) & ~7
        m.wr(sp, struct.pack('<8I', 0x11111111, 0x22222222, 0x33333333, 0x44444444, 0x55555555, lr, pc, xpsr))
        regs = entry(rnd)
        regs[13], regs[14] = sp, 0xFFFFFFF9
        m.set_regs(regs)
        m.stops = {loop: 'loop'}
        kind, addr = m.run(FAULT if start is None else start)
        check(kind == 'stop' and addr == loop, 'ml3x_fault: 写完 AIRCR 停在自环 (%08X)' % addr)
        return sp

    def word_at(pc):
        """出错地址处的 32 位字 (按 4 对齐): 镜像里的内容; 地址在 flash 之外 = 模型里没有 = INS_NONE"""
        return None if not L.FLASH_BASE <= pc < L.FLASH_BASE + L.FLASH_SIZE else m.u32(pc & ~3)

    m = box(fon=True, recs=5)
    m.set_regs(entry(rnd, r0=L.TAGS['PAD_DUAL']))
    m.run(PROBE)                                                  # 故障前最后一个钩子: 垫, 双键盘开
    m.stops = {RET_ADDR: 'ret'}
    PEND_EXP = (0x12345678 >> L.ICSR_VECTPENDING_BIT & L.EXC_MASK) | (1 << L.PEND_DBG_BIT)   # 模型里 ICSR / DHCSR 的已知值 -> 该记下的 (挂起异常号 5 | 调试使能 << 6)
    sp = fault(m, 0x0800A7EC, 0x0801D8F3)
    d = diag_parse(m)
    check(d['fpc'] == FAULM and d['pc'] == 0x0800A7EC and d['flr'] == 0x0801D8F3 and d['xpsr'] == 1 << L.XPSR_T_BIT and d['ftag'] == L.TAGS['PAD_DUAL'] | (1 << L.FTAG_DUAL_BIT)
          and d['fsp'] == sp and d['ficsr'] == 0x12345678 and d['fcnt'] == 1 and d['fexc'] == 0xFFFFFFF9 and d['fdual'] == FON
          and d['fr'] == (0x11111111, 0x22222222, 0x33333333, 0x44444444, 0x55555555) and d['fdfsr'] == DFSR_MODEL and d['fins'] == m.u32(0x0800A7EC)
          and d['fpend'] == PEND_EXP,
          'ml3x_fault: 记录 {FAUL, PC, LR, xPSR, tag | 双键盘开 << 8, SP, ICSR, 次数, EXC_RETURN, r0-r3, r12, DFSR, 出错地址处的指令字, 挂起异常号 | 调试使能} = %s' % {k: '%X' % d[k] for k in (
              'fpc', 'pc', 'flr', 'xpsr', 'ftag', 'fsp', 'ficsr', 'fcnt', 'fexc', 'fdfsr', 'fins', 'fpend')})
    check(d['recs'] == 5 and d['prod'] == 5 and d['faultp'] == 2 and d['echop'] == 0 and d['cursor'] == 0 and m.u32(L.ST4) == FOFF and m.u32(AIRCR) == L.SYSRST,
          'ml3x_fault: 故障记录待发 2 份 (PROD 不动), 游标 0, 双键盘关, AIRCR = 05FA0004 (%s)' % {k: d[k] for k in ('recs', 'prod', 'faultp', 'echop', 'cursor')})
    sp2 = fault(m, 0x080130D9, 0x08037412, 0xA8000000)
    d2 = diag_parse(m)
    check(d2['pc'] == 0x080130D9 and d2['flr'] == 0x08037412 and d2['xpsr'] == 0xA8000000 and d2['fsp'] == sp2 and d2['fcnt'] == 2 and d2['ftag'] == L.TAGS['PAD_DUAL']
          and d2['prod'] == 5 and d2['recs'] == 5 and d2['faultp'] == 2 and d2['fins'] == m.u32(0x080130D8),
          '第二次故障: 记录换成最新的 (tag 还是故障前最后一次钩子的, 双键盘已被上一次故障关掉), 次数 2, 待发 2 份; 奇数地址 080130D9 -> 读它所在的字 080130D8 = %08X' % m.u32(0x080130D8))
    ram = bytes(m.uc.mem_read(RAM_BASE, RAM_SIZE))          # 复位后 RAM 保留

    # 出错地址处的指令字: 只有地址在 flash (0x08000000..0x0803FFFF) 里才读 (这个处理函数自己不能再出错), 范围外 = INS_NONE
    for pc, where in ((0x00000000, 'flash 之下, 模型里没有映射'), (0x07FFFFFF, 'flash 之下最后一个地址'), (L.FLASH_BASE, 'flash 第一个字'), (0x08008803, '载荷开头, 奇地址'),
                      (0x0800A7ED, '奇地址 -> 它所在的字'), (0x0800A7EF, '字的最后一个字节 -> 同一个字'), (L.FLASH_BASE + L.FLASH_SIZE - 1, 'flash 最后一个地址'),
                      (L.FLASH_BASE + L.FLASH_SIZE, 'flash 之上'), (0x2002FF00, 'RAM 里: 可读但不是指令 -> 不读'), (0xE000ED04, '系统控制空间: 可读但不是指令 -> 不读'),
                      (0x40022000, '外设: 模型里映射了 -> 不读'), (0xFFFFFFFF, '没有映射')):
        fault(m, pc, 0x0800BE2F)
        d = diag_parse(m)
        want = word_at(pc)
        check(d['pc'] == pc and d['fins'] == (L.INS_NONE if want is None else want),
              '出错地址 %08X (%s): 指令字 = %08X, 应为 %s' % (pc, where, d['fins'], 'INS_NONE' if want is None else '%08X' % want))

    # ---- 7. 复位后: 第一次旋钮事件把故障记录发出来 (故障待发 2 份), 旋钮照旧透传; 发完 2 份就停
    m2 = box(ram=ram, state=False, tick=4000)
    m2.stops = {RET_ADDR: 'ret', CONT['ml3x_enc']: 'cont'}
    m2, r, kind, addr, top, regs = knob(m2, KN1, 0)
    d = diag_parse(m2)
    check(kind == 'stop' and addr == RET_ADDR and r[13] == regs[13] and r[4:12] == regs[4:12] and len(ccs(m2)) == L.NREP and ccs(m2)[0] == ('midi', L.CCSTAT, L.CC0, L.TYPE_F)
          and d['prod'] == 7 and d['recs'] == 5 and d['faultp'] == 2 and d['cursor'] == L.NREP and d['lasttick'] == 4000 and d['hooks'] == 3 and d['tag'] == L.TAGS['ENC']
          and d['ftag'] == L.TAGS['PAD_DUAL'] and d['fdual'] == FOFF and m2.u32(L.ST4) == FON and m2.log == [('tick',)] + ccs(m2),
          '复位后第一次旋钮事件: 发故障记录 ("F", 故障待发 2 份发完才减; tick 5000 -> 4000 倒退, 活着记录也待发 2 = PROD 7), 双键盘按程序重新开 (故障时关掉的), 增量 0 的旋钮吞掉不做事 (%08X) %s %s' % (
              addr, {k2: '%X' % d[k2] for k2 in ('prod', 'recs', 'faultp', 'cursor', 'lasttick', 'hooks', 'tag', 'ftag', 'fdual')}, m2.log[:3]))
    for _ in range(9):                                               # 第 1 份 F 发满 (4 次: 游标 12 -> 回 0 -> 9), 第 2 份 F 发满 (再 4 次, 第 8 次发到一半就满 -> 停), 第 9 次无事可发
        run(m2, REPORT)
    d = diag_parse(m2)
    allccs = ccs(m2)
    rec = ml3record.Recorder()
    for e in allccs:
        rec.feed(e[1], e[2], e[3])
    decs = [ml3record.decode(v) for v in rec.records]
    m2.log = []
    run(m2, REPORT)
    check(len(allccs) == 102 and d['faultp'] == 0 and d['recs'] == 7 and d['prod'] == 7 and d['cursor'] == 0 and len(decs) == 2
          and all(x['type'] == 'fault' and x['pc'] == 0x080130D9 and x['lr'] == 0x08037412 for x in decs) and ccs(m2) == [],
          '复位后: 故障记录发满 2 份 (102 个 CC, 解码都是第二次故障 PC 080130D9), 故障待发 0, RECS 7 = PROD 7 (倒退补发的 2 份由它们抵掉), 游标 0, 再报告不发 %s' % (
              {k2: '%X' % d[k2] for k2 in ('faultp', 'recs', 'prod', 'cursor')},))
    # 故障处理函数自己初始化的黑匣子块 (上电后第一个钩子之前就出了故障): 复位后先发 2 份故障记录, 再发 2 份回读记录, 然后停
    m = box(state=False, tickp=False)
    m.wr(L.PROG, struct.pack("<h", 0))             # 程序 = Arturia (随机 RAM 里的 P[1] 不定: 用户程序会让垫走双键盘)
    m.wr(S2, struct.pack("<hh", 0, 0))
    sp = fault(m, 0x080130D8, 0x0800BE2F)
    d = diag_parse(m)
    check(d['magic'] == DIAGM and d['pc'] == 0x080130D8 and d['flr'] == 0x0800BE2F and d['faultp'] == 2 and d['echop'] == 2 and d['recs'] == d['prod'] == 0
          and d['cursor'] == 0 and d['hooks'] == 0 and d['tag'] == 0 and d['ftag'] == 0 and m.u32(L.ST4) == FOFF,
          '上电后第一次故障 (黑匣子没初始化): 故障处理函数自己初始化 -> 故障待发 2 + 回读待发 2, 计数 0, tag 0 %s' % {k: d[k] for k in ('faultp', 'echop', 'recs', 'prod', 'cursor', 'hooks')})
    ram = bytes(m.uc.mem_read(RAM_BASE, RAM_SIZE))
    m4 = box(ram=ram, state=False, tick=4000)
    m4.stops = {RET_ADDR: 'ret', CONT['ml3x_enc']: 'cont'}
    knob(m4, KN1, RIGHT)
    for _ in range(16):                                              # F x2 (8 次), E x2 (8 次)
        run(m4, REPORT)
    d = diag_parse(m4)
    allccs = ccs(m4)
    rec = ml3record.Recorder()
    for e in allccs:
        rec.feed(e[1], e[2], e[3])
    decs = [ml3record.decode(v) for v in rec.records]
    m4.log = []
    run(m4, REPORT)
    check(len(allccs) == 4 * L.NSYM and d['faultp'] == 0 and d['echop'] == 0 and d['recs'] == 4 and d['prod'] == 0 and d['cur'] == 0x45 and d['cursor'] == 0 and d['echo'] == exp_words
          and [x['type'] for x in decs] == ['fault', 'fault', 'echo', 'echo'] and all(x['pc'] == 0x080130D8 for x in decs[:2])
          and all(x['words'] == exp28 for x in decs[2:]) and ccs(m4) == [],
          '复位后: 故障记录 2 份 -> 回读记录 2 份 (11 个字 == 从镜像字节算出来的) -> 停 (204 个 CC, 游标 0) %s %s' % (
              [x['type'] for x in decs], {k2: '%X' % d[k2] for k2 in ('faultp', 'echop', 'recs', 'prod', 'cursor', 'cur')}))
    # 没有故障、也没有待发记录, 但 tick 倒退了 (被别的东西复位): 照样再发 2 份
    m3 = box(tick=4000, recs=5, fon=False)
    m3.wr(L.LASTTICK, struct.pack('<I', 90000))
    regs, r, kind, addr = run(m3, REPORT)
    check(kind == 'stop' and len(ccs(m3)) == L.NREP and ccs(m3)[0] == ('midi', L.CCSTAT, L.CC0, L.TYPE_A) and diag_parse(m3)['prod'] == 7 and diag_parse(m3)['recs'] == 5,
          'tick 倒退 (90000 -> 4000): 待发 = 已发 + 2, 发 "活着" 记录')

    # ---- 8. NMI: SRAM 奇偶错误标志 -> 清标志 (其它位原样写回), 两块 RAM 从头重写 (类型 'r'), 返回; 其它 NMI -> 故障记录
    blocks = []
    for k in range(2):
        ram0 = bytes(rnd.randrange(256) for _ in range(RAM_SIZE))
        m = box(ram=ram0, state=False, pef=1)
        ram0 = bytes(m.uc.mem_read(RAM_BASE, RAM_SIZE))        # box() 自己也写了 RAM (tick 指针)
        regs = entry(rnd)
        m.set_regs(regs)
        kind, addr = m.run(NMI)
        r = m.regs()
        ram1 = m.uc.mem_read(RAM_BASE, RAM_SIZE)
        blocks.append((m.rd(ST, L.ST_SPAN) + m.rd(DIAG, DIAGLEN), kind == 'stop' and addr == RET_ADDR, r[4:14] == regs[4:14], m.u32(SYSCFG_CFGR2),
                       ram_diff(ram0, ram1, lambda a: ST <= a < ST + L.ST_SPAN + DIAGLEN)))
    (blkA, okA, keepA, cfA, strayA), (blkB, okB, keepB, cfB, strayB) = blocks
    check(okA and okB, 'ml3x_nmi (奇偶错误): 返回到 lr 指向的地方 (%s / %s)' % (okA, okB))
    check(keepA and keepB, 'ml3x_nmi: r4-r11 / sp 不动 (r0-r3 / ip 是 caller-saved, 硬件异常返回时自己恢复)')
    check(cfA == cfB == 0x01000002, 'ml3x_nmi: SRAM_PEF 清零, 其它位原样写回 (%08X / %08X)' % (cfA, cfB))
    check(blkA == blkB, 'ml3x_nmi: 两块 RAM 重写的结果不依赖原来的随机内容 %s' % ([('%X' % (ST + i), blkA[i], blkB[i]) for i in range(len(blkA)) if blkA[i] != blkB[i]][:8],))
    exp_st = struct.pack('<II', L.STMAGIC, FOFF) + bytes(L.ST_SPAN - 8)
    exp_diag = bytearray(L.DIAGLEN)                             # 只有 DIAGM / 回读待发 2 / 奇偶自愈标志 1, 其余全 0
    struct.pack_into('<I', exp_diag, 0, DIAGM)
    struct.pack_into('<H', exp_diag, L.PROD - L.DIAG, 2)
    struct.pack_into('<I', exp_diag, L.PFLAG - L.DIAG, 1)
    exp_diag = bytes(exp_diag)
    check(blkA == exp_st + exp_diag, 'ml3x_nmi: 状态块 = 首次使用时的样子 (双键盘关, 其余全 0); 黑匣子 = 已初始化 + 类型 r + 待发 2 份 %s' % ([('%X' % (ST + i), blkA[i], (exp_st + exp_diag)[i]) for i in range(len(blkA)) if blkA[i] != (exp_st + exp_diag)[i]][:8],))
    check(not strayA and not strayB, 'ml3x_nmi: 两块之外一个字节都没动 (%s)' % (strayA + strayB,))
    # 记录类型 'r': PFLAG 置位 -> 发 'r'
    m = box(ram=ram0, state=False, pef=1)
    m.set_regs(entry(rnd))
    m.run(NMI)
    m.log = []
    run(m, REPORT)
    check(ccs(m)[0] == ('midi', L.CCSTAT, L.CC0, L.TYPE_R) and len(ccs(m)) == L.NREP, '奇偶自愈后的记录类型 = "r" %s' % ccs(m)[:1])
    # 不是奇偶错误的 NMI: 走故障记录
    m = box(ram=ram0, state=False, pef=0, fon=True)
    sp = fault(m, 0x0802FFFF, 0xFFFFFFF9, 0xFFFFFFFF, start=NMI)
    d = diag_parse(m)
    # 模型里 DFSR / DHCSR / ICSR 的已知值 -> 故障处理函数该记下的
    check(d['fpc'] == FAULM and d['pc'] == 0x0802FFFF and d['flr'] == 0xFFFFFFF9 and d['fsp'] == sp and d['ficsr'] == 0x12345678 and d['fins'] == m.u32(0x0802FFFC)
          and d['fpend'] == PEND_EXP and d['fdfsr'] == DFSR_MODEL
          and m.u32(L.ST4) == FOFF and m.u32(AIRCR) == L.SYSRST and m.u32(SYSCFG_CFGR2) == 0x01000002,
          'NMI 而 SRAM_PEF = 0: 按故障记录 (标志不动, 双键盘关, AIRCR 复位; 指令字 %08X, 挂起 %02X) %s' % (
              d['fins'], d['fpend'], {k: '%X' % v for k, v in list((k, v) for k, v in d.items() if isinstance(v, int)) + [('ST4', m.u32(L.ST4)), ('AIRCR', m.u32(AIRCR)), ('CFGR2', m.u32(SYSCFG_CFGR2)),
                                                                                  ('sp', sp), ('FAULM', FAULM), ('want_pend', PEND_EXP), ('want_ins', m.u32(0x0802FFFC))]}))

    # ---- 9. 符号流: 5 次报告 = 60 个符号 -> ml3record 拼回一条记录并解码 == 黑匣子块
    for k in range(12):
        m = box(tick=5000, recs=0, prod=2, pef=k % 2, optr=(k >> 1) % 2, fon=bool(k & 4))
        hooks = rnd.randrange(1 << 28)
        tag = rnd.choice([L.TAGS[t] for t in L.PROBE_TAG.values()])
        m.wr(L.HOOKS, struct.pack('<I', hooks))
        m.wr(L.TAG, bytes([tag]))
        m.wr(L.MINSP, struct.pack('<I', rnd.randrange(STACK_LO, STACK_HI)))
        if k % 4 == 2:
            m.wr(L.PFLAG, struct.pack('<I', 1))              # 奇偶自愈过
        if k % 3 == 0:                                           # 活着 (没有故障记录)
            m.wr(L.FPC, bytes(L.FINS + 4 - L.FPC))
        else:
            lr = rnd.choice([0xFFFFFFF9, 0xFFFFFFFD, 0x0801D8F3, 0x0800E411, 0x2002FFFD])
            m.wr(L.FPC, struct.pack('<%dI' % L.FWORDS, FAULM, rnd.choice([0x0800A7EC, 0x080130D9, 0x00000000, 0x2002FF00]), lr,
                                        rnd.choice([0x01000000, 0x00000000, 0x21000003, 0xFFFFFFFF]), tag,
                                        rnd.randrange(0x20021000, 0x20023F00), rnd.choice([0x12345678, 0x00000307, 0xFFFFFFFF]),
                                        rnd.randrange(1, 64) | (rnd.randrange(2) << 20), rnd.randrange(0x20021000, 0x20023F00),
                                        rnd.choice([0xFFFFFFF9, 0xFFFFFFF1, 0xFFFFFFFD]), rnd.choice([FON, FOFF, 0x12345678]),
                                        rnd.getrandbits(32), rnd.getrandbits(32), rnd.getrandbits(32), rnd.getrandbits(32), rnd.getrandbits(32),
                                        rnd.getrandbits(7) | (rnd.getrandbits(1) << 31), rnd.getrandbits(32)))
            m.wr(L.FPEND, bytes([rnd.randrange(256)]))             # 挂起异常号 | 调试使能 << 6 (高位置了垃圾: 只解低 7 位)
            if rnd.randrange(2):                                   # 故障时双键盘开: FTAG 第 8 位 (只有故障记录才有)
                m.wr(L.FTAG, struct.pack('<I', tag | ((1 << L.FTAG_DUAL_BIT) if rnd.randrange(2) else 0)))
        before = bytes(m.rd(DIAG, DIAGLEN))
        for _ in range(5):
            m.set_regs(entry(rnd))
            m.run(REPORT)
        rec = ml3record.Recorder()
        for e in ccs(m):
            rec.feed(e[1], e[2], e[3])
        after = bytes(m.rd(DIAG, DIAGLEN))
        check(len(rec.records) == 1 and all(v <= 0x7F for v in rec.records[0]) and all(L.CC0 <= e[2] <= L.CC0 + L.NSYM - 1 and 0 <= e[3] <= 0x7F for e in ccs(m)),
              '符号流 #%d: %d 个符号拼成一条记录, 全部 <= 0x7F, CC 号 %02X..%02X' % (k, L.NSYM, L.CC0, L.CC0 + L.NSYM - 1))
        if rec.records:
            dec = ml3record.decode(rec.records[0])
            exp = expected_record(m)          # 报告不动记录字段 (只动游标 / 计数 / LASTTICK), 所以现在读 == 发的时候读
            bad = ['%s: %r != %r' % (f, dec.get(f), exp[f]) for f in exp if dec.get(f) != exp[f]]
            check(not bad, '符号流 #%d: 解码 == 黑匣子块 (%s) %s' % (k, '; '.join(bad) or ml3record.describe(dec, lambda a_: '%08X' % a_)[0],
                                                           [] if not bad else {'sym': rec.records[0][L.S_TAG:L.S_CNT], 'FCNT': '%X' % m.u32(L.FCNT), 'FTAG': '%X' % m.u32(L.FTAG),
                                                                               'FDUAL': '%X' % m.u32(L.FDUAL), 'FPC': '%X' % m.u32(L.FPC)}))
        check(before[:L.CURSOR - DIAG] == after[:L.CURSOR - DIAG] and before[L.MINSP - DIAG:L.RECS - DIAG] == after[L.MINSP - DIAG:L.RECS - DIAG]
              and before[L.PFLAG - DIAG:L.LASTTICK - DIAG] == after[L.PFLAG - DIAG:L.LASTTICK - DIAG] and before[L.ECHO - DIAG:] == after[L.ECHO - DIAG:],
              '符号流 #%d: 报告只动游标 / 发送计数 / LASTTICK / 类型字节' % k)
    # 真实流程: 上电后第一次探针初始化 -> 回读记录 2 份 (设备从 flash 读回的字 == 从镜像字节算出来的) -> 停; 之后再有待发 (tick 倒退) -> 活着的记录
    m = box(tick=5000, magic=False, fon=True)
    regs = entry(rnd, r0=L.TAGS['ENC'])
    m.set_regs(regs)
    m.run(PROBE)
    d = diag_parse(m)
    check(d['echop'] == 2 and d['faultp'] == 0 and d['prod'] == 3 and d['recs'] == 0 and d['cursor'] == L.NREP and d['cur'] == L.TYPE_E and d['echo'] == exp_words,
          '上电后第一次探针: 黑匣子初始化 = 回读待发 2 (先发) + 活着 1 份 (PROD 3), 已经发了回读符号 0..11, 回读字 == 从镜像字节算出来的 %s' % (
              {k2: '%X' % d[k2] for k2 in ('echop', 'faultp', 'prod', 'recs', 'cursor', 'cur')}))
    for _ in range(14):                                              # 探针那次报告 + 14 次 = 15 次: 回读 2 份 + 活着 1 份, 各 5 次
        run(m, REPORT)
    rec = ml3record.Recorder()
    for e in ccs(m):
        rec.feed(e[1], e[2], e[3])
    decs = [ml3record.decode(v) for v in rec.records]
    d = diag_parse(m)
    check([x['type'] for x in decs] == ['echo', 'echo', 'alive'] and all(x.get('words') == exp28 for x in decs[:2])
          and d['echop'] == 0 and d['recs'] == 3 and d['prod'] == 3 and d['cursor'] == 0 and len(ccs(m)) == 153,
          '上电后第一次探针: 探针 + 14 次报告 = 回读记录 2 份 (符号流拼回的 11 个字 == 从镜像字节算出来的) + 活着的记录 1 份 (153 个符号, 第 13 次发满即停), 游标 0 (%s) %s' % (
              [x['type'] for x in decs], {k2: '%X' % d[k2] for k2 in ('echop', 'recs', 'prod', 'cursor', 'cur')}))
    m.log = []
    run(m, REPORT)
    check(ccs(m) == [], '上电后第一次探针: 三份发完 RECS = PROD -> 不再发 %s' % (ccs(m),))
    dec = decs[-1] if decs else {}
    exp = expected_record(m)
    bad = ['%s: %r != %r' % (f, dec.get(f), exp[f]) for f in exp if dec.get(f) != exp[f]]
    check(not bad and dec.get('type') == 'alive' and dec.get('hooks') == 1 and dec.get('tag') == L.TAGS['ENC'] and dec.get('dual')
          and dec.get('entry_sp') == regs[13] & 0x1FFFFF and dec.get('min_sp') == regs[13] & 0x1FFFFF,
          '上电后第一次探针: 发出的 "活着" 记录 = 计数 1 / tag / 入口 sp / 最低 sp / 双键盘开 (%s) %s' % ('; '.join(bad), len(ccs(m))))
    # 垫事件 (tag 0x31) 带着待发记录: 音照发, 报告照发, 栈复原
    m = box(tick=5000, recs=0, prod=2, fon=True)
    m.wr(EV, packev(0, PAD_ID0, 100))
    regs = entry(rnd, r0=KCTRL, r1=EV)
    regs[4:8] = [0xB4000001, 0xB5000002, 0xB6000003, 0xB7000004]
    m.set_regs(regs)
    kind, addr = m.run(H['ml3x_pad'])
    r = m.regs()
    notes = [e for e in m.log if e[0] == 'midi' and e[1] != L.CCSTAT]
    check(kind == 'stop' and addr == RET_ADDR and r[0] == 1 and r[13] == regs[13] and r[4:8] == regs[4:8]
          and notes == [('midi', 0x90, 48, 100), ('midi', 0x90, 52, 100), ('midi', 0x90, 55, 100)] and len(ccs(m)) == 12
          and diag_parse(m)['tag'] == L.TAGS['PAD_DUAL'] and st_parse(m)['cnt'][0] == 3,
          '双键盘下垫按下 + 待发记录: 3 个音照发, 12 个报告 CC, r0 = 1, 栈复原 %s' % (notes,))


def main():
    from ml3x_paths import base_image, image_path, parse_args
    name, base, any_base = parse_args(sys.argv[1:])
    img = payload(image_path(name))
    v18 = payload(base_image(base, any_base))          # the base image: the stock code our hooks are patched into
    H = {h[3]: h[1] for h in HOOKS}
    sym = V.symbols(V.BUILD + 'ml3x.elf')
    sym = {v: k[0] for k, v in sym.items() if k[1] in ('T', 't')}       # 全局 + 局部标号(ml3x_play_ret)
    print('镜像 %s  载荷 %d B' % (name, len(img)))
    part_a(img, v18, H, [1, 2, 3, 4, 5])
    part_b(img, v18, sym, random.Random(7))
    part_c(img, random.Random(11))
    part_d(img, sym, random.Random(5), H)
    print('结果: %d 项, %d 处不一致' % (ncheck, fails))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())

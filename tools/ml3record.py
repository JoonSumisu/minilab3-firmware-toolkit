#!/usr/bin/env python3
"""cs6 black-box record (src/ml3x_diag.S): reassembly and decoding of the 51 seven-bit symbols
the device sends as CC messages on MIDI channel 16 (status 0xBF, CC number = 0x40 + symbol index,
value = symbol). Used by tools/mididump.py (USB MIDI listener) and tools/emu.py (part D).

Every number here (symbol indices, tags, record types, hook addresses) comes from tools/ml3x_layout.py --
the same module that generates the assembler constants -- so the decoder cannot drift from the firmware.

Record (51 seven-bit symbols; a CC value is 0..127; symbol k of a word = bits 7k..7k+6):
  0        'F' = fault record  /  'A' = alive record (no fault since power-on)  /
           'r' = alive, after an SRAM parity error was recovered from  /
           'E' = echo record (cs5+): what the device reads back from flash --
           1-30  the 4 bytes at the six hook sites, 5 symbols each (order: ECHO_SITES below)
           31-50 word sums of five flash ranges, 4 symbols each (the fifth = the extension page)
           (with 'F' / 'A' / 'r' records symbols 1-50 have the layout below)
  1-4      stacked PC, bits 0..27
  5        stacked xPSR: exception number bits 0..5, bit 6 = T bit (xPSR bit 24)
  6-10     stacked LR, bits 0..34 (0xFFFFFFF9 etc. = the fault happened inside a handler)
  11       last hook tag (bits 0, 4..6) | SYSCFG_CFGR2.SRAM_PEF << 1 | FLASH_OPTR.RAM_PARITY_CHECK << 2
           (tags 0x10 / 0x21 / 0x31 / 0x41 / 0x50 / 0x60 = probe ran in that hook; 0x20 / 0x30 / 0x40 = cs5+: the
           button / pad / play-engine hook body was entered on its pass path, dual keyboard off, no probe)
  12       fault count bits 0..4 in bits 1..5, bit 6 = dual keyboard was on (fault record: at the
           fault; alive record: at the last hook entry)
  13-15    sp at the fault, bits 0..20
  16-18    sp at the last hook entry, bits 0..20
  19-21    lowest sp ever seen at a hook entry, bits 0..20
  22       ICSR: bits 0..5 VECTACTIVE (2 = NMI, 3 = HardFault), bit 6 ISRPENDING
  23       stacked xPSR flags N Z C V (xPSR bits 28..31)                               (cs6; cs4/cs5: CFSR bits 0..20)
  24       at the fault: ICSR VECTPENDING bits 0..5 | DHCSR.C_DEBUGEN << 6            (cs6; cs4/cs5: CFSR bits 21..34)
  25       DFSR (0xE000ED30), bits 0..6                                               (cs6; cs4/cs5: CFSR bits 35..48)
  26-30    the 32-bit word at the stacked PC (rounded down to 4) as the device read it from
           flash at the fault; 0xFFFFFFFF = PC outside the flash (not read)             (cs6; cs4/cs5: BFAR bits 0..34)
  31-46    stacked r0-r3, bits 0..27 each
  47-50    hook counter, bits 0..27
A Cortex-M0+ has no CFSR / HFSR / BFAR (they read as 0), so those 8 symbols of cs4 / cs5 said nothing; cs6 uses
them for what can tell the fault causes apart (see the header of src/ml3x_diag.S).
In the alive record every field but 11-21 and 47-50 is 0.
The device sends 12 symbols per report, round and round, so any 5 consecutive reports carry one
complete copy; every record is sent twice (fault records: 2 copies after each fault; echo records: 2
copies after power-on; alive records: 2 copies when the tick went backwards), and once more every 256 hook events.
At the start of each copy the kind is chosen: pending fault copies first, then pending echo copies, else alive/last fault.
Markers (ml3x_mark, two CC messages): CC 0x40 = 0x44 'D' + CC 0x41 = dual keyboard 1 on / 0 off;
CC 0x40 = 0x50 'P' + CC 0x41 = pad octave + 4; CC 0x40 = 0x43 'C' + CC 0x41 = cs1 chord type."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # -I: the script directory is not on sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ml3x_layout as L

L.check()
NSYM, CC0 = L.NSYM, L.CC0
TAG_DESC = {'ENC': '旋钮钩子 H1 (ml3x_enc)', 'BTN_DUAL': '按钮钩子 H2, 双键盘路径', 'PAD_DUAL': '打击垫钩子 H3, 双键盘路径',
            'PLAY_DUAL': '播放引擎钩子 H5, 双键盘路径', 'ENC12': 'cs1 主编码器 (ml3x_enc12)', 'LOAD': 'cs1 和弦载入',
            'BTN': '按钮钩子 H2 到达 (透传路径, 双键盘关)', 'PAD': '打击垫钩子 H3 到达 (透传路径, 双键盘关)',
            'PLAY': '播放引擎钩子 H5 到达 (透传路径, 双键盘关)'}
assert set(TAG_DESC) == set(L.TAGS), 'ml3record: layout tag(s) without a description: %s' % sorted(set(L.TAGS) - set(TAG_DESC))
TAGS = {L.TAGS[k]: v for k, v in TAG_DESC.items()}
ECHO_DESC = {'ml3x_play': '播放引擎钩子处', 'ml3x_btn': '按钮钩子处', 'ml3x_pad': '打击垫钩子处',
             'ml3x_enc': '旋钮钩子处', 'ml3x_load': 'cs1 载入钩子处', 'ml3x_enc12': 'cs1 编码器字', 'ml3x_spad': 'Shift+垫 H6 (不进回读记录)'}
SITE_KEY = {a: k for k, a in L.SITES.items()}                          # address -> hook symbol
assert set(ECHO_DESC) == set(L.SITES), 'ml3record: hook site(s) without a description: %s' % sorted(set(L.SITES) - set(ECHO_DESC))
ECHO_SITES = ['%s 0x%08X' % (ECHO_DESC[SITE_KEY[a]], a) for a in L.ECHO_SITES]   # the echo record's order
MARKERS = {'D': 'dual keyboard', 'P': 'pad octave', 'C': 'chord type', 'I': 'inversion', 'N': 'note count', 'K': 'keyboard octave', 'T': 'transpose', 'V': 'pad velocity', 'S': 'scale mode'}
assert set(MARKERS) == set(L.MARKERS), 'ml3record: marker(s) without a description: %s' % sorted(set(L.MARKERS) - set(MARKERS))
MARKERS = {L.MARKERS[k]: v for k, v in MARKERS.items()}
TYPES = {L.TYPE_F: 'fault', L.TYPE_A: 'alive', L.TYPE_R: 'parity', L.TYPE_E: 'echo'}
EXC_RETURN = {v & L.mask('LR'): v for v in (0xFFFFFFF9, 0xFFFFFFFD, 0xFFFFFFF1)}     # 0x7FFFFFF9 etc. as the 35-bit field carries them
# DFSR bits (ARMv6-M Debug Fault Status Register 0xE000ED30; bits 7..31 reserved -- only bits 0..6 are recorded)
DFSR_BITS = [(0, 'HALTED: 调试事件让处理器停了下来 (BKPT 指令或其它原因进入调试状态)'), (1, 'BKPT: 执行了 BKPT 指令'),
             (2, 'DWTTRAP: DWT 调试事件 (观察点 / 跟踪)'), (3, 'VCATCH: 向量捕捉 (调试器要求在某类异常进入时停下)'),
             (4, 'EXTERNAL: 外部调试请求 (调试器连接)')]
OLD_RECORDS = ('cs4', 'cs5')          # images whose record still carries CFSR / BFAR in symbols 23-30 (legacy=True in decode())
LEGACY = False                        # set by use(name)


def use(name):
    """tell the decoder which image the device runs (cs4 / cs5 = the old CFSR / BFAR fields; cs6.. = the new fields)"""
    global LEGACY
    LEGACY = name in OLD_RECORDS
    return name


class Recorder:
    """feed((status, cc, value)) for every MIDI byte triple; collects markers and complete records."""

    def __init__(self):
        self.vals = [None] * NSYM
        self.pending = None               # marker letter waiting for its value on CC 0x41
        self.records = []                 # complete records, each a list of NSYM values
        self.markers = []                 # (letter, value)
        self.packets = 0
        self.symbols = 0

    def feed(self, status, d1, d2):
        """returns 'record' when a record just became complete, 'marker' for a marker, else None"""
        self.packets += 1
        if status != L.CCSTAT or d1 < CC0:
            return None
        if d1 == CC0 and d2 in MARKERS:          # a marker letter: the next CC 0x41 carries the value
            self.pending = chr(d2)
            return 'marker'
        if self.pending is not None and d1 == CC0 + 1:
            self.markers.append((self.pending, d2))
            self.pending = None
            return None
        if d1 >= CC0 + NSYM:
            return None
        i = d1 - CC0
        self.vals[i] = d2
        self.symbols += 1
        if all(v is not None for v in self.vals):
            self.records.append(list(self.vals))
            self.vals = [None] * NSYM
            return 'record'
        return None


def word(v, k, n):
    """symbols k..k+n-1 -> one integer (SYMBITS bits each)"""
    return sum((v[k + i] & 0x7F) << (L.SYMBITS * i) for i in range(n))


def decode(v, legacy=None):
    """NSYM symbol values -> dict (legacy: the cs4 / cs5 record with CFSR / BFAR; default = what use(name) selected)"""
    r = {'type': TYPES.get(v[0], '?%02X' % v[0])}
    if r['type'] == 'echo':
        r['words'] = [word(v, L.S_EHOOK + L.HOOK_SYMS * k, L.HOOK_SYMS) for k in range(L.NSITE)] \
                   + [word(v, L.S_ESUM + L.SUM_SYMS * k, L.SUM_SYMS) for k in range(L.NRANGE)]
        return r
    r['pc'] = word(v, L.S_PC, L.REG_SYMS)
    r['excn'] = v[L.S_XPSR] & L.EXC_MASK
    r['t'] = (v[L.S_XPSR] >> L.SYM_T_BIT) & 1
    lr = word(v, L.S_LR, L.S_TAG - L.S_LR)
    r['lr'] = EXC_RETURN.get(lr, lr)
    r['tag'] = v[L.S_TAG] & L.TAGMASK                    # bits 1, 2 carry PEF / RAM_PARITY_CHECK
    r['pef'] = bool(v[L.S_TAG] & (1 << L.TAG_PEF_BIT))                # SYSCFG_CFGR2.SRAM_PEF
    r['parity_disabled'] = bool(v[L.S_TAG] & (1 << L.TAG_PAR_BIT))    # FLASH_OPTR.RAM_PARITY_CHECK
    r['count'] = (v[L.S_CNT] >> L.CNT_SHIFT) & L.CNT_MASK
    r['dual'] = bool(v[L.S_CNT] & (1 << L.CNT_DUAL_BIT))
    r['sp'] = word(v, L.S_SP, L.S_ESP - L.S_SP)
    r['entry_sp'] = word(v, L.S_ESP, L.S_MINSP - L.S_ESP)
    r['min_sp'] = word(v, L.S_MINSP, L.S_ICSR - L.S_MINSP)
    r['vectactive'] = v[L.S_ICSR] & L.EXC_MASK
    r['isrpending'] = bool((v[L.S_ICSR] >> L.SYM_ISRPENDING_BIT) & 1)
    if LEGACY if legacy is None else legacy:
        r['cfsr'] = word(v, L.S_APSR, L.S_R0 - L.S_APSR - L.REG_SYMS)
        r['bfar'] = word(v, L.S_INS, L.S_R0 - L.S_INS)
    else:
        r['ap'] = v[L.S_APSR] & ((1 << (32 - L.XPSR_FLAGS_SHIFT)) - 1)       # N Z C V, one bit each
        r['pend'] = v[L.S_PEND] & L.EXC_MASK                                 # ICSR VECTPENDING at the fault
        r['dbgen'] = bool(v[L.S_PEND] & (1 << L.PEND_DBG_BIT))               # DHCSR.C_DEBUGEN at the fault
        r['dfsr'] = v[L.S_DFSR] & L.mask('DFSR')
        r['ins'] = word(v, L.S_INS, L.S_R0 - L.S_INS)
    r['r'] = [word(v, L.S_R0 + L.REG_SYMS * k, L.REG_SYMS) for k in range(L.REG_SYMS)]
    r['hooks'] = word(v, L.S_HOOKS, L.REG_SYMS)             # the hook counter: 28 bits like the registers
    return r


def exc_name(n):
    return {0: 'thread mode', 2: 'NMI', 3: 'HardFault', 11: 'SVCall', 14: 'PendSV', 15: 'SysTick'}.get(n, 'IRQ %d (exception number %d)' % (n - 16, n) if n >= 16 else 'exception %d' % n)


def describe(r, where=None, word_at=None):
    """human-readable lines; where(addr) -> location string (tools/faultdecode.describe);
    word_at(pc) -> the image's 32-bit word at that address (tools/faultdecode.word_at) or None: with it the
    instruction word the device read is compared with the image"""
    where = where or (lambda a: '%08X' % a)
    out = []
    if r['type'] == 'echo':
        out.append('记录类型: 回读 (设备从 flash 读回来的: 六个钩子处的 4 字节 + 五段逐字求和)')
        for name, w in zip(ECHO_SITES, r.get('words', [])[:L.NSITE]):
            out.append('  %s: %08X' % (name, w))
        for i, w in enumerate(r.get('words', [])[L.NSITE:]):
            out.append('  第 %d 段逐字求和: %08X' % (i + 1, w))
        return out
    kind = {'alive': '活着 (上电以来没有故障记录)', 'parity': '活着, 期间发生过一次 SRAM 奇偶校验错误并被自愈'}.get(r['type'])
    if kind:
        out.append('记录类型: %s   上次进入的钩子: %s   钩子计数 %d   双键盘: %s' % (
            kind, TAGS.get(r['tag'], '%02X' % r['tag']), r['hooks'], '开' if r['dual'] else '关'))
    else:
        out.append('记录类型: 故障   第 %d 次   故障时双键盘: %s   上次进入的钩子: %s   钩子计数 %d' % (
            r['count'], '开' if r['dual'] else '关', TAGS.get(r['tag'], '%02X' % r['tag']), r['hooks']))
        out.append('  出错指令 PC = %08X  %s' % (r['pc'], where(r['pc'])))
        if r['lr'] & 0xFF000000 == 0xFF000000:
            out.append('  LR = %08X  EXC_RETURN: 故障发生在中断/异常处理函数里面 (异常号 %d = %s)' % (r['lr'], r['excn'], exc_name(r['excn'])))
        else:
            out.append('  LR = %08X  %s' % (r['lr'], where(r['lr'] & ~1) + ('  (返回地址)' if r['lr'] & 1 else '')))
        out.append('  xPSR 异常号 %d = %s, T 位 %d%s' % (r['excn'], exc_name(r['excn']), r['t'], '' if r['t'] else '  <-- T 位为 0: 以 ARM 状态返回/跳转了'))
        out.append('  ICSR: VECTACTIVE %d, ISRPENDING %d' % (r['vectactive'], int(r['isrpending'])))
        if 'ins' not in r:                                  # cs4 / cs5 records
            out.append('  CFSR = %05X   BFAR = %08X   (cs4/cs5 镜像记的; Cortex-M0+ 没有这两个寄存器, 读出来恒 0, 说明不了什么)' % (r['cfsr'], r['bfar']))
        else:
            a = r['pc'] & ~3
            if r['ins'] == L.INS_NONE & L.mask('INS') and not L.FLASH_BASE <= r['pc'] < L.FLASH_BASE + L.FLASH_SIZE:
                ins = '%08X  (PC 不在 flash 的 0x%08X-0x%08X 里, 处理函数没读)' % (r['ins'], L.FLASH_BASE, L.FLASH_BASE + L.FLASH_SIZE - 1)
            elif word_at is None:
                ins = '%08X' % r['ins']
            else:
                mine = word_at(r['pc'])
                if mine is None:
                    ins = '%08X  (镜像文件不覆盖 %08X, 没法对照)' % (r['ins'], a)
                elif mine == r['ins']:
                    ins = '%08X  == 镜像里 %08X 处的字 ✓ (设备 flash 在这个地址上就是镜像的内容)' % (r['ins'], a)
                else:
                    ins = '%08X  != 镜像里 %08X 处的 %08X  ✗ (设备 flash 在这个地址上的内容与镜像不同)' % (r['ins'], a, mine)
            out.append('  出错地址处的指令字 (设备在故障处理里从 flash 读回, 按 4 字节对齐): ' + ins)
            bits = [n for b, n in DFSR_BITS if r['dfsr'] >> b & 1]
            out.append('  xPSR 标志 N Z C V = %s   DFSR = %02X %s   DHCSR.C_DEBUGEN (调试使能) = %d   ICSR VECTPENDING = %d%s' % (
                ''.join(str(r['ap'] >> k & 1) for k in range(3, -1, -1)), r['dfsr'], '(%s)' % '; '.join(bits) if bits else '(全 0: 没有调试事件)',
                int(r['dbgen']), r['pend'], '' if not r['pend'] else '  <-- 故障时有另一个异常正挂着 (异常进入时出错也会进 HardFault)'))
            if r['dbgen'] or r['dfsr']:
                out.append('  <-- 调试事件牵涉其中 (平时 C_DEBUGEN / DFSR 都是 0)')
        out.append('  压栈的 r0-r3 = %s' % ' '.join('%08X' % x for x in r['r']))
    out.append('  SRAM 奇偶校验: 选项位 RAM_PARITY_CHECK = %d (%s), 标志 SRAM_PEF = %d' % (
        int(r['parity_disabled']), '关闭' if r['parity_disabled'] else '开启', int(r['pef'])))
    out.append('  sp: 故障时 %08X, 最近一次钩子入口 %08X, 见过的最低 %08X   (状态块 %08X, 原厂栈顶 0x20024000)' % (
        L.ST & 0xFF000000 | r['sp'], L.ST & 0xFF000000 | r['entry_sp'], L.ST & 0xFF000000 | r['min_sp'], L.ST))
    return out

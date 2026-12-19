#!/usr/bin/env python3
"""Listing of the firmware with annotations -- the way to read the stock code before hooking or calling it.

    python3 tools/disasm.py 0x080132EC             the whole stock function that starts there
    python3 tools/disasm.py 0x080132F0             an address inside a function: 0x80 bytes from there
    python3 tools/disasm.py 0x0800E284:0x0800E2A0 a range
    python3 tools/disasm.py 0x08037358             inside the extension (needs build/fw1_dual.bin: labels from the build's ELF)

Every branch and call target is named (stock: FUN_<address> from tools/stock_functions.csv; extension:
the label from the last build), every `ldr rX, [pc, #n]` gets the value of its literal, and a literal
that points into the flash shows the bytes there (a string, a jump table)."""
import bisect
import os
import struct
import sys

from capstone import Cs, CS_ARCH_ARM, CS_MODE_MCLASS, CS_MODE_THUMB

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ml3x_paths import DEFAULT_NAME, FLASH0, OFFICIAL, ROOT, STOCK_FUNCTIONS

md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
md.detail = True

stock = []
for row in __import__('csv').DictReader(open(STOCK_FUNCTIONS)):
    stock.append((int(row['entry'], 16), int(row['size']), row['name']))
stock.sort()
starts = [f[0] for f in stock]


def extension():
    """(address, name) of every label of the last build, sorted; [] without a build"""
    elf = ROOT + 'build/ml3x_%s.elf' % DEFAULT_NAME
    if not os.path.exists(elf):
        return []
    import subprocess
    from ml3x_paths import toolchain
    out = subprocess.run([toolchain() + 'nm', '-n', elf], check=True, capture_output=True, text=True).stdout
    sym = sorted((int(p[0], 16) & ~1, p[2]) for p in (line.split() for line in out.splitlines()) if len(p) == 3 and p[1] in 'Tt')
    return sym


ext = extension()
ext_starts = [e[0] for e in ext]


def func_of(a):
    """(entry, size, name) of the function that holds a, or None"""
    a &= ~1
    i = bisect.bisect_right(ext_starts, a) - 1
    if i >= 0:
        nxt = ext[i + 1][0] if i + 1 < len(ext) else a + 1
        if a < nxt:
            return (ext[i][0], nxt - ext[i][0], ext[i][1])
    i = bisect.bisect_right(starts, a) - 1
    if i >= 0 and a < stock[i][0] + stock[i][1]:
        return stock[i]
    return None


def image_for(a):
    """the bytes of the image that covers address a: the last build, else the stock firmware"""
    for path in (ROOT + 'build/fw1_%s.bin' % DEFAULT_NAME, OFFICIAL):
        if os.path.exists(path):
            img = open(path, 'rb').read()
            if 0 <= a - FLASH0 < len(img):
                return img
    return None


ranges = []
for arg in sys.argv[1:]:
    if ':' in arg:
        a, b = arg.split(':')
        ranges.append((int(a, 16), int(b, 16)))
    else:
        a = int(arg, 16) & ~1
        f = func_of(a)
        ranges.append((f[0], f[0] + f[1]) if f and a == f[0] else (a, a + 0x80))
if not ranges:
    print(__doc__)
    sys.exit(3)

for a, b in ranges:
    f = func_of(a)
    img = image_for(a) or b''
    print('#### %s  (%08X-%08X)' % ('%s @%08X, %d B' % (f[2], f[0], f[1]) if f else '(not inside a known function)', a, b))

    def rd(x, n):
        o = x - FLASH0
        return img[o:o + n] if 0 <= o and o + n <= len(img) else None

    for ins in md.disasm(rd(a, b - a) or b'', a):
        cmt, op = '', ins.op_str
        if ins.mnemonic in ('bl', 'b.w', 'b', 'blx', 'cbz', 'cbnz') or ins.mnemonic.startswith('b') and op.startswith('#'):
            try:
                t = int(op.replace('#', ''), 16)
            except ValueError:
                t = None
            if t is not None:
                tf = func_of(t)
                cmt = '-> %s' % ('%s @%08X' % (tf[2], tf[0]) if tf else '%08X' % t)
                if not ins.mnemonic.startswith('bl') and not a <= t < b:
                    cmt += '  (leaves the listing)'
        for token in op.replace(',', ' ').replace('[', ' ').replace(']', ' ').split():
            if token.startswith('#0x') and '[pc' in op:
                v = ((ins.address + 4) & ~3) + int(token[1:], 16)
                lit = rd(v, 4)
                if lit:
                    lv = struct.unpack('<I', lit)[0]
                    cmt = '; [%08X] = %08X' % (v, lv)
                    if 0x08000000 <= lv < 0x08080000:
                        d = rd(lv, 12)
                        if d:
                            cmt += '  -> ' + d.hex(' ')
                            text = d.split(b'\x00')[0]
                            if text and all(32 <= c < 127 for c in text):
                                cmt += '  "%s"' % text.decode('ascii')
                    elif lv < 0x10000:
                        cmt += '  = %d' % lv
        print(' %08x: %-8s %-10s %s' % (ins.address, ins.bytes.hex(), ins.mnemonic, op) + ('   ' + cmt if cmt else ''))
    print()

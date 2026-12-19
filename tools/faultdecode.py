#!/usr/bin/env python3
"""Where a firmware address is (used by tools/mididump.py for the black-box records, which arrive as CC on
MIDI channel 16).

  use(name)           -> the image the device runs: build/fw1_<name>.bin (default: dual); the extension's
                         symbols come from the ELF build.py kept for that image
  describe(addr)      -> 'symbol+offset  [extension]' from that ELF, or 'FUN_xxxxxxxx+off  [stock]' from
                         tools/stock_functions.csv
  disasm_around(addr) -> listing of the image around an address
  word_at(pc)         -> the image's 32-bit word at pc rounded down to 4 (None: the image does not cover it)

    python3 tools/faultdecode.py 0800E5DC 0801D8F3        (where are the stacked PC and LR of a fault record)"""
import bisect
import csv
import os
import re
import struct
import subprocess
import sys

from capstone import Cs, CS_ARCH_ARM, CS_MODE_MCLASS, CS_MODE_THUMB

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ml3x_layout as L
from ml3x_paths import DEFAULT_NAME, EXT_START, FLASH0, ROOT, STOCK_FUNCTIONS, elf_path, image_path, toolchain

NAME = DEFAULT_NAME
IMG = image_path(NAME)
ELF = elf_path(NAME)
SYM = []                                     # loaded by use()

TAGS = {L.TAGS['ENC']: 'H1 knob (ml3x_enc)', L.TAGS['BTN']: 'H2 button (ml3x_btn)', L.TAGS['PAD']: 'H3 pad (ml3x_pad)',
        L.TAGS['PLAY']: 'H5 play engine (ml3x_play)', L.TAGS['ENC12']: 'chord type, main encoder (ml3x_enc12)', L.TAGS['LOAD']: 'chord load'}


def symbols():
    """(address, name) of every function label in the ELF, sorted"""
    elf = ELF if os.path.exists(ELF) else ROOT + 'build/ml3x.elf'
    out = subprocess.run([toolchain() + 'nm', '-n', elf], check=True, capture_output=True, text=True).stdout
    sym = []
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3 and p[1] in 'Tt':
            sym.append((int(p[0], 16) & ~1, p[2]))
    return sorted(sym)


def use(name=NAME):
    """select the image the device runs (which image is listed around addresses; its ELF gives the symbols)"""
    global NAME, IMG, ELF, SYM
    NAME = name
    IMG = image_path(name)
    open(IMG, 'rb').close()
    named = elf_path(name)                  # build.py keeps it next to the image; before that only the last link exists
    ELF = named if os.path.exists(named) else ROOT + 'build/ml3x.elf'
    SYM = symbols()
    return NAME


def stock_functions():
    fs = []
    for row in csv.DictReader(open(STOCK_FUNCTIONS)):
        fs.append((int(row['entry'], 16), int(row['size']), row['name']))
    return sorted(fs)


STOCK = stock_functions()


def describe(addr):
    global SYM
    a = addr & ~1
    if not SYM and os.path.exists(ELF):
        SYM = symbols()
    i = bisect.bisect_right([s[0] for s in SYM], a) - 1
    if i >= 0:
        nxt = SYM[i + 1][0] if i + 1 < len(SYM) else FLASH0 + os.path.getsize(IMG)      # the end of the image
        if a < nxt and SYM[i][0] >= EXT_START:
            return '%s%+#x' % (SYM[i][1], a - SYM[i][0]) + ('  [extension]' if a >= EXT_START else '')
    j = bisect.bisect_right([f[0] for f in STOCK], a) - 1
    if j >= 0 and a < STOCK[j][0] + STOCK[j][1] and STOCK[j][2][0] in 'F_':
        name = STOCK[j][2] if STOCK[j][2].startswith('__') else 'FUN_%08X' % STOCK[j][0]
        return '%s%+#x  [stock]' % (name, a - STOCK[j][0])
    return 'unknown (not inside any known function)'


def disasm_around(addr, img_path=None, before=24, length=56):
    """listing of the image around addr (addr's instruction marked with =>); skips data bytes"""
    img = open(img_path or IMG, 'rb').read()
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    md.skipdata = True
    start = (addr & ~1) - before
    return ['%s%08X: %-8s %s %s' % ('=> ' if ins.address == (addr & ~1) else '   ', ins.address, ins.bytes.hex(), ins.mnemonic, ins.op_str)
            for ins in md.disasm(img[start - FLASH0:start - FLASH0 + length], start)]


def word_at(pc):
    """the image's 32-bit word that contains the instruction at pc (pc rounded down to 4, like the fault handler
    reads it); None when the image file does not cover that address (below its start = bootloader, or at/after its end)"""
    img = open(IMG, 'rb').read()
    off = (pc & ~3) - FLASH0
    return struct.unpack_from('<I', img, off)[0] if 0 <= off and off + 4 <= len(img) else None


def main():
    text = ' '.join(sys.argv[1:])
    m1 = re.match(r'\s*([0-9A-Fa-f]{1,8})[ /]+([0-9A-Fa-f]{1,8})', text)
    if not m1:
        print(__doc__)
        return 1
    pc = 0x08000000 | int(m1.group(1), 16)
    lr = int(m1.group(2), 16)
    print('PC = %08X  %s' % (pc, describe(pc)))
    if (lr & 0xFF000000) == 0xFF000000:
        print('LR = %08X  EXC_RETURN: the fault happened inside an interrupt / exception handler' % (0xFF000000 | lr))
    else:
        full = lr if lr & 0xFF000000 else 0x08000000 | lr
        print('LR = %08X  %s' % (full, describe(full & ~1) + ('  (return address)' if full & 1 else '')))
    print('\n--- image around PC (from %s):' % os.path.basename(IMG))
    for line in disasm_around(pc):
        print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())

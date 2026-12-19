#!/usr/bin/env python3
"""Build the extended image and run every gate.  No address is typed by hand: they all come from
tools/ml3x_layout.py and from the linker's symbol table.

    assemble src/ml3x_chordsel.S, src/ml3x_dual.S, src/ml3x_diag.S (include files generated from the layout)
 -> link with src/ml3x.ld: the tail of flash page 110 takes the chord-type hooks and the dual-keyboard code,
    page 111 the black box, the chord send code, the read-back address table and the read-only data; gaps
    are filled with 0xFF
 -> objcopy -> patch (the HOOKS table in tools/verify.py: six 4-byte hooks + the NMI / HardFault vectors)
 -> tools/build_patch.py (the official image as the base, original bytes guarded, 0xFF up to whole 64-byte blocks)
 -> tools/verify.py (static checks + strong control)
 -> tools/emu.py (the final image executed in Unicorn, compared with the model)

Gates (strong control: any failure leaves no image behind and exits non-zero):
  1. tools/ml3x_layout.py check(), then the include files are regenerated
  2. tools/verify.py: static checks + strong control (no bare layout number in the .S files, no .equ that
     overrides a layout constant, the include files must be fresh)
  3. tools/emu.py: the final image runs in Unicorn; every hook, report and fault path is compared with the model
  4. all passed -> build/fw1_<name>.bin.verified (sha256 of the image and of every source it was built from);
     tools/flash.py refuses an extended image without that stamp

Only the image is produced; nothing is flashed.

usage: python3 tools/build.py [name] [--base PATH --any-base]        (default name: dual)
       needs: the GNU Arm toolchain (as, ld, objcopy, nm) and, in this Python, the packages of requirements.txt"""
import glob
import os
import shutil
import struct
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for stale in glob.glob(os.path.dirname(os.path.abspath(__file__)) + '/__pycache__/*.pyc'):
    os.remove(stale)                 # a source changed twice within one second to the same size: Python would keep the old bytecode
import build_patch
import ml3x_layout as L
import ml3x_stamp
import verify
from ml3x_paths import BUILD, GEN, ROOT, SRC, TOOLS, base_image, elf_path, image_path, make_dirs, parse_args, sha256, stamp_path, toolchain
from verify import HOOKS

TC = toolchain()
ASM_SOURCES = ('ml3x_chordsel.S', 'ml3x_dual.S', 'ml3x_diag.S')
SOURCES = tuple('src/' + s for s in ASM_SOURCES + ('ml3x.ld',)) + tuple('build/gen/' + s for s in ('ml3x_defs.inc', 'ml3x_echo.inc', 'ml3x_names.inc'))


def run(*cmd):
    subprocess.run(list(cmd), check=True, stdout=subprocess.DEVNULL)


def symbols(elf):
    out = subprocess.run([TC + 'nm', '-n', elf], check=True, capture_output=True, text=True).stdout
    sym = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3:
            sym.setdefault(p[2], int(p[0], 16))       # several names at one address: keep the first (nm -n lists the .text name first)
    return sym


def t32(addr, target, link):
    """Thumb-2 BL / B.W (T4 encoding)"""
    off = target - (addr + 4)
    assert off % 2 == 0 and -(1 << 24) <= off < (1 << 24), 'jump out of range'
    S = (off >> 24) & 1
    I1 = (off >> 23) & 1
    I2 = (off >> 22) & 1
    J1 = (I1 ^ S) ^ 1
    J2 = (I2 ^ S) ^ 1
    hw1 = 0xF000 | (S << 10) | ((off >> 12) & 0x3FF)
    hw2 = (0xD000 if link else 0x9000) | (J1 << 13) | (J2 << 11) | ((off >> 1) & 0x7FF)
    return struct.pack('<HH', hw1, hw2)


def main(argv):
    name, base, any_base = parse_args(argv)
    base = base_image(base, any_base)
    make_dirs()
    image, stamp = image_path(name), stamp_path(name)
    for f in (image, stamp):                         # the old image and stamp are void first: if anything below fails, nothing flashable stays behind
        if os.path.exists(f):
            os.remove(f)
    # ---- gate 1: the layout -- self-check + the include files
    try:
        L.check()
    except AssertionError as e:
        raise SystemExit('!! gate failed, no image left behind: ' + str(e))
    for fn, want in (('ml3x_defs.inc', L.emit_inc()), ('ml3x_echo.inc', L.emit_echo()), ('ml3x_names.inc', L.emit_names())):
        path = GEN + fn
        if not os.path.exists(path) or open(path).read() != want:
            open(path, 'w').write(want)
            print('  regenerated %s' % fn)
    # ---- assemble / link
    objs = []
    for src in ASM_SOURCES:
        o = BUILD + src[:-2] + '.o'
        if os.path.exists(o):
            os.remove(o)
        run(TC + 'as', '-mcpu=cortex-m0plus', '-mthumb', '-I', GEN, '-I', SRC, '-o', o, SRC + src)
        objs.append(o)
    elf, bin_ = BUILD + 'ml3x.elf', BUILD + 'ml3x.bin'
    for f in (elf, bin_):
        if os.path.exists(f):
            os.remove(f)
    run(TC + 'ld', '-T', SRC + 'ml3x.ld', '-Map', BUILD + 'ml3x.map', '-o', elf, *objs)
    run(TC + 'objcopy', '-O', 'binary', '--gap-fill=0xff', elf, bin_)
    sym = symbols(elf)
    code = open(bin_, 'rb').read()
    ext = build_patch.PAYLOAD[1]
    cs1 = sym['ml3x_st'] - ext                        # the chord-type module = code + read-only data, up to the start of the dual-keyboard module
    assert sym['ml3x_enc12'] == ext, 'the entry must sit exactly at the start of the extension area'
    assert ext + 300 < sym['ml3x_st'] < sym['ml3x_text_end'] <= L.PAGE111, 'the chord-type / dual-keyboard code must stay inside the tail of page 110'
    assert sym['ml3x_probe'] == L.PAGE111, 'the black-box module must start at the first byte of page 111'
    end = ext + len(code)
    assert end % 4 == 0, 'the extension area must end on a word boundary (balign 4 at the end of ml3x_dual.S; the last read-back range is summed in whole words): %08X' % end
    assert L.PAGE111 < sym['ml3x_tx'] == sym['ml3x_chord_section'] < sym['ml3x_chord'] < sym['ml3x_echo_tab'] <= sym['ml3x_dual_rodata'] \
        <= sym['ml3x_dual_strings'] <= sym['ml3x_chord_names'] < end, \
        'order inside page 111: black-box code | chord send code (.text.ml3x_chord, from ml3x_tx) | read-back address table | dual rodata | popup strings | chord type names (up to the end of the image)'
    gap = code[sym['ml3x_text_end'] - ext:L.PAGE111 - ext]
    assert gap == b'\xFF' * len(gap), 'the gap at the end of page 110 must be 0xFF'
    assert end <= L.PAGE_END, 'beyond page 112: ends at %08X' % end

    patches, olds = [], []
    for label, addr, kind, fn, old, _cont in HOOKS:
        assert fn in sym and build_patch.PAYLOAD[1] <= sym[fn] < end, (fn, sym.get(fn))
        if kind == 'word':
            new = struct.pack('<I', sym[fn] | 1)
        else:
            new = t32(addr, sym[fn], kind == 'bl')
        patches.append((addr, new))
        olds.append(bytes.fromhex(old))
    extend = code + b'\xFF' * (-(build_patch.IMAGE_LEN + len(code)) % 64)      # whole blocks (the form confirmed on the device)
    build_patch.build(patches, name, base, olds, extend, any_base)
    print('  extension area: %08X-%08X, %d B (tail of page 110: chord type %d B + dual-keyboard code %d B, %d B free; page 111: black-box code %d B + chord send code %d B + '
          'read-back table %d B + dual rodata %d B, %d B free)' % (
              ext, end - 1, len(code), cs1, sym['ml3x_text_end'] - sym['ml3x_st'], L.PAGE111 - sym['ml3x_text_end'],
              sym['ml3x_tx'] - L.PAGE111, sym['ml3x_echo_tab'] - sym['ml3x_tx'],
              sym['ml3x_dual_rodata'] - sym['ml3x_echo_tab'], end - sym['ml3x_dual_rodata'], L.PAGE_END - end))
    print('  symbols: ' + ', '.join('%s=%08X' % (k, sym[k]) for k in sorted(sym, key=lambda s: sym[s])
                                    if k.startswith(('ml3x', 'str_', 'chord_', 'MINOR', 'MAJ', 'SCALE'))))
    # ---- gates 2 and 3: static checks + strong control, then the emulator; any failure (unexpected exceptions too) deletes the image just written
    try:
        if verify.main(name, sym, base, any_base):
            raise SystemExit('!! gate failed: tools/verify.py reports failures')
        # the base was validated above: the emulator takes --any-base so that it does not repeat the check
        r = subprocess.run([sys.executable, TOOLS + 'emu.py', name, '--base', base, '--any-base'], cwd=ROOT,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        open(BUILD + 'emu_%s.log' % name, 'w').write(r.stdout)        # the emulator's complete output (on failure only its last 4000 characters are printed)
        tail = [ln for ln in r.stdout.splitlines() if ln.strip()][-3:]
        if r.returncode or not (tail and tail[-1].endswith('0 处不一致')):
            print(r.stdout[-4000:])
            raise SystemExit('!! gate failed: tools/emu.py exit code %d (%s)' % (r.returncode, tail[-1] if tail else 'no output'))
    except BaseException:
        if os.path.exists(image) and not os.environ.get('EMU_DEBUG_KEEP'):
            os.remove(image)          # EMU_DEBUG_KEEP: keep the unstamped image while debugging the emulator (flash.py does not flash an unstamped image)
        raise
    print('  emulator: ' + tail[-1])
    # ---- gate 4 passed: keep the symbol table and write the stamp
    shutil.copyfile(elf, elf_path(name))
    info = ml3x_stamp.write(image, {
        'name': name, 'built': time.strftime('%Y-%m-%d %H:%M:%S'), 'base': os.path.basename(base),
        'gates': ['ml3x_layout.check', 'verify', 'emu: ' + tail[-1]],
        'layout_sha256': sha256(TOOLS + 'ml3x_layout.py'), 'sources': {s: sha256(ROOT + s) for s in SOURCES}})
    print('== all gates passed: %s (%d B) sha256 %s\n   stamp %s' % (os.path.basename(image), info['size'], info['sha256'], os.path.basename(stamp)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]) or 0)

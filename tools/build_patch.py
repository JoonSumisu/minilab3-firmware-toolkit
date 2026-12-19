#!/usr/bin/env python3
"""Build an image: the official firmware as the base, bytes patched in, then the image header repaired.

What the bootloader checks before it starts an image (read from its code, confirmed on the device):
the header checksum, VID:PID = 1C75:020B in the header, hdr[4] == 0, the length and the start / end
address -- and, when the download is complete, "bytes received == header length" and
hdr[10] == (-sum(payload bytes)) & 0xFF.  So the payload can be changed freely; afterwards hdr[10] and
hdr[63] are recomputed (tools/fixhdr.py) and nothing is "balanced" anywhere.

usage: python3 tools/build_patch.py <output name> [options] [address:hex ...]
        address:hex         one patch; the address is a flash address (0x08008800..0x0803717B),
                            e.g. 0x080132F0:FFF7CAFF
      --old address:hex     the bytes that must be at that address before the patch (guards against a wrong
                            address); may be repeated, in the order of the patches
      --base PATH           another base image (only together with --any-base)
      --any-base            accept a base image that is not the official firmware
      --extend-to ADDRESS   extended image: from the end of the stock payload (0x0803717C) fill up to this
                            address (must stay below 0x0803B800 = where the device keeps its user data)
      --fill 0xNN           fill byte (default 0xFF = erased flash)      --text "..."   ASCII mark at the start
      --extend-bin FILE     extended image: append this binary (linked at 0x0803717C; an objcopy -O binary
                            output) behind the stock payload, padded with 0xFF to a multiple of 64; together
                            with --extend-to it is padded up to that address
      An extended image is longer than the stock one.  Flashing one is a deliberate step: tools/flash.py
      wants --extended (and the build's .verified stamp) for it.
      Output: build/fw1_<output name>.bin, plus a list of every difference from the base image.

      import: build_patch.build([(addr, bytes), ...], name='x', base=None, old=[...], extend=b'...', any_base=False)"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fixhdr
from ml3x_paths import BUILD as OUTDIR
from ml3x_paths import FLASH0 as P0
from ml3x_paths import IMAGE_LEN, base_image

PAYLOAD = (0x08008800, 0x08008800 + IMAGE_LEN - 0x40)      # the stock payload; it ends at 0x0803717C
FREE_END = 0x0803B800                  # start of the pages where the device keeps its user data: never fill up to here


def build(patches, name, base=None, old=None, extend=None, any_base=False):
    """patches: [(flash address, new bytes)]; old: the expected original bytes per patch (or None);
    extend: bytes appended behind the stock payload; base: the image the patches go into (default: official)"""
    base = base_image(base, any_base)
    ref = open(base, 'rb').read()
    blob = bytearray(ref)
    assert len(blob) == IMAGE_LEN, 'base image: %d bytes, expected %d' % (len(blob), IMAGE_LEN)
    todo = []
    for i, (a, new) in enumerate(patches):
        if isinstance(a, str):
            a = int(a, 16)
        if isinstance(new, str):
            new = bytes.fromhex(new.replace(' ', ''))
        assert PAYLOAD[0] <= a and a + len(new) <= PAYLOAD[1], 'patch %08X is outside the stock payload' % a
        exp = old[i] if old and i < len(old) and old[i] is not None else None
        if isinstance(exp, str):
            exp = bytes.fromhex(exp.replace(' ', ''))
        todo.append((a, exp, new))
    todo.sort()
    for (a1, e1, n1), (a2, e2, n2) in zip(todo, todo[1:]):
        assert a1 + len(n1) <= a2, 'patches %08X and %08X overlap' % (a1, a2)
    for a, exp, new in todo:
        o = a - P0
        if exp is not None:
            assert blob[o:o + len(exp)] == exp, 'patch %08X: found %s, expected %s' % (a, blob[o:o + len(exp)].hex(), exp.hex())
        blob[o:o + len(new)] = new
    if extend:
        assert PAYLOAD[1] + len(extend) <= FREE_END, 'the extension reaches into the user data pages (0x0803B800)'
        blob += extend
        struct.pack_into('<I', blob, 6, len(blob) - 0x40)      # header length field = the real payload length
    out = fixhdr.fix(bytes(blob))
    bad = fixhdr.check(out, extended=bool(extend))
    assert not bad, bad
    path = '%s/fw1_%s.bin' % (OUTDIR, name)
    open(path, 'wb').write(out)
    print('%s  (%d B = %d blocks of 64%s, base %s)' % (path, len(out), len(out) // 64, '' if len(out) % 64 == 0 else ' + %d' % (len(out) % 64),
                                                       os.path.basename(base)))
    d = [i for i in range(min(len(out), len(ref))) if out[i] != ref[i]]
    print('  header: ' + ', '.join('[%d] %02X->%02X' % (i, ref[i], out[i]) for i in d if i < 0x40))
    pd = [i for i in d if i >= 0x40]
    print('  %d payload bytes differ from the base image:' % len(pd))
    for a, exp, new in todo:
        o = a - P0
        print('    %08X: %s -> %s  (%d B)' % (a, ref[o:o + len(new)].hex(' '), new.hex(' '), len(new)))
    extra = [P0 + i for i in pd if not any(a <= P0 + i < a + len(n) for a, _, n in todo)]
    assert not extra, extra
    if extend:
        n = struct.unpack_from('<I', out, 6)[0]
        print('  extension: %08X-%08X, %d B (payload %d B = 0x%X, %d pages, erased up to %08X)' % (
            PAYLOAD[1], PAYLOAD[1] + len(extend) - 1, len(extend), n, n, (n + 0x7FF) // 0x800, 0x08008800 + ((n + 0x7FF) // 0x800) * 0x800))
        print('    first 64 B: ' + out[len(ref):len(ref) + 64].hex(' '))
        print('    last 16 B:  ' + out[-16:].hex(' '))
    print('  bootloader check, offline: %saccepted  hdr[10]=%02X hdr[63]=%02X length field=%d' % (
        '(extended) ' if extend else '', out[10], out[63], struct.unpack_from('<I', out, 6)[0]))
    return out


if __name__ == '__main__':
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(3)
    name, base, old, patches, any_base = args[0], None, [], [], False
    extend_to, fill, text = None, 0xFF, b''
    extend_bin = None
    i = 1
    while i < len(args):
        a = args[i]
        if a == '--old':
            old.append(args[i + 1])
            i += 2
        elif a == '--extend-to':
            extend_to = int(args[i + 1], 16)
            i += 2
        elif a == '--extend-bin':
            extend_bin = open(args[i + 1], 'rb').read()
            i += 2
        elif a == '--fill':
            fill = int(args[i + 1], 16)
            i += 2
        elif a == '--text':
            text = args[i + 1].encode('ascii')
            i += 2
        elif a.startswith('--base='):
            base, i = a[len('--base='):], i + 1
        elif a == '--base':
            base, i = args[i + 1], i + 2
        elif a == '--any-base':
            any_base = True
            i += 1
        else:
            addr, hexs = a.split(':', 1)
            patches.append((int(addr, 16), bytes.fromhex(hexs.replace(' ', ''))))
            i += 1
    extend = None
    if extend_bin is not None:
        assert extend_bin, 'empty file'
        if extend_to is not None:
            assert PAYLOAD[1] + len(extend_bin) <= extend_to, 'the code does not fit under --extend-to'
        else:
            # whole 64-byte blocks all the way (the form first confirmed on the device)
            extend_to = PAYLOAD[1] + len(extend_bin) + (-(IMAGE_LEN + len(extend_bin))) % 64
    if extend_to is not None:
        assert PAYLOAD[1] <= extend_to <= FREE_END and len(text) <= extend_to - PAYLOAD[1], 'bad --extend-to range'
        head = text + (extend_bin or b'')
        extend = (head + bytes([fill]) * extend_to)[:extend_to - PAYLOAD[1]]
    build(patches, name, base, old, extend, any_base)

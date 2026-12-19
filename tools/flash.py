#!/usr/bin/env python3
"""Flash an image with the bootloader's own protocol (the sequence of Arturia's MIDI Control Center; tools/dfu.py).

usage: python3 tools/flash.py <image> [--extended] [--check] [--no-f3] [--unverified]

Before anything is sent to the device, tools/fixhdr.py checks the image offline (the bootloader's checks,
simulated); a failed check refuses to flash.
  --extended    the image is longer than the stock firmware (the reference image is: build/fw1_dual.bin, 197184 B).
                The bootloader accepted that on the unit this was developed on, but it is not what Arturia ships:
                this flag is your explicit decision.  An extended image must also carry the .verified stamp of
                tools/build.py (image sha256 + size; only an image that passed all the gates gets one).
  --unverified  flash an extended image that has no stamp (only for images that did not come out of build.py)
  --check       offline checks only; the device is not touched
  --no-f3       leave the bootloader running after an accepted download (no 0xF3)

What happens on the device:  application --0xF2--> bootloader --> download --> accepted (bStatus 0 or 2)
--0xF3--> application.  Rejected (bStatus 10): reported, the tool stops; then flash the stock firmware or
anything else that passes the checks.  Only the application area is written; the bootloader itself never is.
If the device does not show up at all (an image that does not start): hold Shift + Hold and plug in the USB
cable -- that starts the bootloader whatever is in the application area.
After a flash: unplug and replug the USB cable.  On the unit this was developed on, the first start after a
download comes up with dead knobs and a dead display (the main loop runs, no input arrives) until the cable
is replugged."""
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dfu
import fixhdr
import ml3x_stamp
from ml3x_paths import IMAGE_LEN, ROOT

REPLUG = ('The device now runs %s.  Unplug and replug the USB cable before you use it: the first start after a download\n'
          '          can come up with dead knobs and a dead display until the cable is replugged.')


def log(m):
    print('[%s] %s' % (time.strftime('%H:%M:%S'), m), flush=True)


def main():
    argv = sys.argv[1:]
    flags = {f for f in argv if f.startswith('--')}
    unknown = flags - {'--extended', '--check', '--no-f3', '--unverified'}
    paths = [a for a in argv if not a.startswith('--')]
    if len(paths) != 1 or unknown:
        print(__doc__)
        if unknown:
            print('!! unknown option %s' % ', '.join(sorted(unknown)))
        return 3
    path = paths[0]
    extended, unverified = '--extended' in flags, '--unverified' in flags
    blob = open(path, 'rb').read()
    bad = fixhdr.check(blob, extended)
    if bad:
        sys.exit('!! the image fails the offline check, not flashed: ' + '; '.join(bad))
    if len(blob) != IMAGE_LEN and not extended:
        sys.exit('!! image length %d != stock %d: not flashed (an extended image needs --extended, and that is your decision)' % (len(blob), IMAGE_LEN))
    if len(blob) != IMAGE_LEN:
        why, stale = ml3x_stamp.problem(path, blob, ROOT)
        if stale:
            log('note: the stamp was written at %s, the sources changed afterwards: %s (the image itself is still the one that passed)' % (
                (ml3x_stamp.info(path) or {}).get('built', '?'), ', '.join(stale)))
        if why and not unverified:
            sys.exit('!! the extended image did not pass the gates of tools/build.py, not flashed: ' + why)
        if why:
            log('!!!! --unverified: %s -- flashed although it never passed the gates !!!!' % why)
        else:
            log('stamp ok: %s.verified' % os.path.basename(path))
    if '--check' in flags:
        log('offline checks passed (--check: the device is not touched)')
        return 0
    tag = os.path.basename(path)
    m = dfu.mode()
    if m == 'dfu':
        log('the bootloader is already running')
    elif m == 'app':
        log('application running -> bootloader (0xF2)')
        if not dfu.to_dfu():
            sys.exit('!! the bootloader did not come up after 0xF2 (mode %s)' % dfu.mode())
    else:
        sys.exit('!! no MiniLab 3 found (1C75:020B).\n   Not plugged in?  An image that does not start?  Hold Shift + Hold and plug in the USB cable:\n   that starts the bootloader whatever is in the application area.')
    log('bootloader ready: flashing %s (%d B%s)' % (tag, len(blob), ', extended image' if extended else ''))
    try:
        final = dfu.download(blob, tag, log)
    except RuntimeError as e:
        log('!! %s; mode now %s' % (e, dfu.mode()))
        return 3
    if final is None:
        log('!! no final GETSTATUS (the bootloader may be wedged); mode %s.  Unplug and replug.' % dfu.mode())
        return 3
    if final[0] not in (0, 2):
        log('REJECTED (bStatus=%d, bState=%d).  The bootloader stays where it is: flash the stock firmware or another image that passes.' % final[0], final[2])
        time.sleep(2)
        log('mode after the rejection: %s' % dfu.mode())
        return 2
    log('ACCEPTED (bStatus=%d)' % final[0])
    if '--no-f3' in flags:
        return 0
    if dfu.boot_app():
        log('the application is running again')
        print(REPLUG % tag)
        return 0
    log('0xF3 sent, but the application did not show up within 20 s (mode %s)' % dfu.mode())
    print(REPLUG % tag)
    return 1


if __name__ == '__main__':
    signal.alarm(480)
    sys.exit(main())

#!/usr/bin/env python3
"""Send and receive the MiniLab 3's SysEx parameter protocol ("P42") on the port "Minilab3 MIDI".
Needs python-rtmidi (requirements.txt).

Every frame on the wire is  F0 00 20 6B 7F 42 <payload> F7 ; this tool takes the payload:
    python3 tools/p42.py read 08401300            read one parameter: 20 <page> <bank> <index> 00 -> the reply
    python3 tools/p42.py send 2003400000          write / command: the payload as it is, e.g. select user program 1
    python3 tools/p42.py read 08401100 08401200   several frames, 0.3 s apart
    python3 tools/p42.py --raw read 08401300      also print every reply's raw bytes
Known payloads are listed in docs/en/protocols.md.  Writes are stored in the device at once (they survive a
power cycle) -- read first, write with care."""
import sys
import time

HDR = [0xF0, 0x00, 0x20, 0x6B, 0x7F, 0x42]
PORT_IN, PORT_OUT = 'Minilab3 MIDI', 'Minilab3 MIDI'


def main():
    argv = sys.argv[1:]
    raw = '--raw' in argv
    frames = [a for a in argv if a != '--raw']
    if not frames or frames[0] not in ('read', 'send') or not frames[1:]:
        print(__doc__)
        return 3
    import rtmidi
    mi, mo = rtmidi.MidiIn(rtmidi.API_UNSPECIFIED), rtmidi.MidiOut(rtmidi.API_UNSPECIFIED)
    ins, outs = mi.get_ports(), mo.get_ports()
    if PORT_IN not in ins or not [p for p in outs if PORT_OUT in p]:
        sys.exit('!! port %r not found (is the MiniLab 3 plugged in, is another program holding it?): inputs %s' % (PORT_IN, ins))
    mi.open_port(ins.index(PORT_IN))
    mi.ignore_types(False, True, True)            # SyEx must come through
    mo.open_port(next(i for i, p in enumerate(outs) if PORT_OUT in p))
    time.sleep(1.0)
    for a in frames[1:]:
        cmd = 0x20 if frames[0] == 'read' else None
        if cmd is not None and a.startswith('s'):        # 's' + 4 bytes: the string form of a read
            cmd, a = 0x03, a[1:]
        payload = ([cmd] + list(bytes.fromhex(a.zfill(8)))) if cmd is not None else list(bytes.fromhex(a.replace(' ', '')))
        while mi.get_message():
            pass
        mo.send_message(HDR + payload + [0xF7])
        end, got = time.time() + 0.8, []
        while time.time() < end:
            m = mi.get_message()
            if m and m[0] and m[0][0] == 0xF0:
                body = list(m[0][7:-1])
                text = ''.join(chr(b) if 32 <= b < 127 else '.' for b in body)
                got.append(('%s  |%s|' % (' '.join('%02X' % x for x in m[0]), text)) if raw else (' '.join('%02X' % x for x in body) + '  |%s|' % text))
        print('%s %s -> %s' % ('tx' if cmd is None else 'read', a, ' | '.join(got) if got else '(no reply)'), flush=True)
        time.sleep(0.3)
    return 0


if __name__ == '__main__':
    sys.exit(main())

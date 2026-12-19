#!/opt/homebrew/bin/python3
"""USB MIDI listener for the cs9 black box (src/ml3x_diag.S): markers and 51-symbol records that the
MiniLab 3 sends as CC on MIDI channel 16 (see tools/ml3record.py), decoded with the symbol table of the
image the device runs and the stock function list.  Needs python-rtmidi (requirements.txt):

    python3 tools/mididump.py                       # listen on every port whose name has Minilab3; decode for build/fw1_dual.bin
    python3 tools/mididump.py --all                 # also print every other MIDI message (knobs, notes ...)
    python3 tools/mididump.py --fw mymod             # the device runs another build (build/fw1_<name>.bin)
    python3 tools/mididump.py --log /tmp/x.log --seconds 600

The device re-enumerates after every reset: the ports are rescanned once a second and reopened automatically
(every reopen is printed with its time, so a crash shows up as a gap + a new 端口 line).  The same record is
sent twice by the device (and again every 256 hook events): consecutive repeats are folded into one line.
Echo records ('E', cs5+) are compared word by word with the image: "回读 == 镜像" = the device executes this image.
Fault records (cs6+) carry the instruction word the device read at the stacked PC: compared with the image
(✓ = the device's flash holds this image there; ✗ = it does not), plus DFSR / debug enable / pending exception.
Stock CCs inside the black-box range on channel 16 (knob 1 sends absolute CC 0x4A = 5..47) come one at a time;
black-box symbols come in bursts of 12: a symbol that is not the first of a burst and has no black-box CC in the
previous 15 ms is dropped as a stock CC."""
import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_patch                   # noqa: E402  PAYLOAD[0] = the flash address of image byte 0x40
import faultdecode                   # noqa: E402
import ml3record                     # noqa: E402
import ml3x_stamp                    # noqa: E402
MARK_BIAS = {'P': 4, 'K': 4, 'T': 12}   # marker values are stored biased: pad octave / keyboard octave = value - 4, transpose = value - 12
L = ml3record.L

MATCH = ('minilab3',)               # the stock application and the DFU bootloader both name their ports "Minilab3 ..."
BURST_GAP = 0.015                      # s: consecutive symbols of one report arrive within ~1 ms
BURST_FIRST = frozenset(range(0, ml3record.NSYM, L.NREP))     # symbol indexes a report starts with
IMG_TAG = ''                           # set in main(): image name + sha256 the decoding is done for


def hms(t=None):
    t = t or time.time()
    return time.strftime('%H:%M:%S', time.localtime(t)) + '.%03d' % (int(t * 1000) % 1000)


def is_black_box(status, d1):
    return status == L.CCSTAT and L.CC0 <= d1 < L.CC0 + ml3record.NSYM


class Port:
    """one MIDI input port: byte stream -> channel messages -> (black box CC -> its own record assembler)"""
    def __init__(self, scanner, name, out, show_all):
        import rtmidi
        self.name, self.out, self.show_all = name, out, show_all
        self.rec = ml3record.Recorder()
        self.lock = threading.Lock()
        self.status, self.data = None, []
        self.burst, self.burst_t = [], 0.0       # black-box CCs of one report, printed raw even when the record stays incomplete
        self.bb_t = 0.0                          # time of the last accepted black-box CC
        self.midi = rtmidi.MidiIn(rtmidi.API_UNSPECIFIED)
        self.midi.open_port(scanner.get_ports().index(name), name='ml3x')
        self.midi.set_callback(self._cb)

    @staticmethod
    def matching(names):
        return [n for n in names if n and any(k in n.lower() for k in MATCH)]     # a port in a plug/unplug transition has no name

    def _cb(self, msg, data):
        with self.lock:
            for b in (msg[0] if isinstance(msg, tuple) else msg):   # rtmidi 1.5.8 passes ([bytes], deltatime)
                if b & 0x80:
                    self.status, self.data = (None if b >= 0xF0 else b), []
                    continue
                if self.status is None:
                    continue
                self.data.append(b)
                if len(self.data) == (1 if self.status & 0xF0 in (0xC0, 0xD0) else 2):
                    self._msg(self.status, self.data, time.time())
                    self.data = []

    def _msg(self, st, d, t):
        if st & 0xF0 != 0xB0:
            if self.show_all:
                self.out('[%s] MIDI %s: %02X %s' % (hms(t), self.name, st, ' '.join('%02X' % x for x in d)))
            return
        d1, d2 = (d + [0, 0])[:2]
        if not is_black_box(st, d1):
            if self.show_all:
                self.out('[%s] CC %s: %02X=%d' % (hms(t), self.name, d1, d2))
            return
        if d1 - ml3record.CC0 not in BURST_FIRST and t - self.bb_t > BURST_GAP:
            # not inside a report burst: a stock function happens to use this CC number on channel 16 (knob 1: CC 0x4A)
            if self.show_all:
                self.out('[%s] CC %s: %02X=%02X  (孤立的, 不是黑匣子符号: 不计)' % (hms(t), self.name, d1, d2))
            return
        self.bb_t = t
        nm = len(self.rec.markers)
        kind = self.rec.feed(st, d1, d2)
        if len(self.rec.markers) > nm:   # the value of a marker: pad octave / pad transpose / chord type
            c, v = self.rec.markers[-1]
            self.out('[%s] 标记值 %s %+d: %s' % (hms(t), c, v - MARK_BIAS.get(c, 0), self.name))
        self.burst.append((d1, d2))
        self.burst_t = t
        if kind == 'marker':
            self.out('[%s] 标记 %s: %s' % (hms(t), ml3record.MARKERS.get(d2, chr(d2)), self.name))
            self.out('[%s] 标记 %s: %s' % (hms(t), ml3record.MARKERS.get(d2, chr(d2)), self.name))
        elif self.show_all and kind != 'record':
            self.out('[%s] CC %s: %02X=%02X' % (hms(t), self.name, d1, d2))

    def flush(self, now):
        """print a finished burst of black-box CCs (12 per report; a record needs 5 reports)"""
        with self.lock:
            if self.burst and now - self.burst_t > 0.3:
                line = '[%s] CC %s: %s' % (hms(self.burst_t), self.name, ' '.join('%02X=%02X' % c for c in self.burst))
                self.burst = []
                return line

    def close(self):
        try:
            self.midi.close_port()
        except Exception:
            pass
        self.midi.delete()


def ram_hint(v):
    """a word in the record is 28 bits: a 0x2000xxxx address comes out as 0x000xxxxx"""
    return '  (可能是 RAM 地址: 0x%08X)' % (v | 0x20000000) if 0 < v < 0x08000000 else ''


def echo_expect():
    """the 11 words an echo record must carry, computed from the image file itself (None = no symbol table for it)"""
    tab = {n: a for a, n in faultdecode.SYM}.get('ml3x_echo_tab')
    if tab is None:
        return None
    img = open(faultdecode.IMG, 'rb').read()[0x40:]
    return L.echo_wire(L.echo_expect(img, tab - build_patch.PAYLOAD[0], build_patch.PAYLOAD[0]))     # as the record carries them


def report(v, out, n, again=0, exp_echo=None):
    if again:
        out('    (同一条记录, 第 %d 次收到)' % again)
        return
    r = ml3record.decode(v)
    for i, line in enumerate(ml3record.describe(r, lambda a: '%08X  %s' % (a, faultdecode.describe(a)), faultdecode.word_at)):
        out(('    ' if i else '  # ') + line + (ram_hint(r['pc']) if i == 1 and 'pc' in r else ''))     # echo records carry no pc
    if r['type'] == 'echo':
        names = ml3record.ECHO_SITES + ['第 %d 段逐字求和' % (i + 1) for i in range(L.NRANGE)]
        if exp_echo is None:
            out('  --- 没法和镜像对照 (这个镜像没有符号表)')
        else:
            for name, got, want in zip(names, r.get('words', []), exp_echo):
                if got != want:
                    out('    ✗ %s: 设备读回 %08X  != 镜像里 %08X' % (name, got, want))
            bad = sum(g != w for g, w in zip(r.get('words', []), exp_echo))
            out('  ==> 回读%s %s' % ('与镜像有 %d 处不一致 ✗' % bad if bad else '与镜像逐字一致 ✓ (设备上跑的就是这个镜像)', IMG_TAG))
    if r['type'] == 'fault':
        out('  --- 镜像里出错指令附近:')
        for line in faultdecode.disasm_around(r['pc']):
            out('    ' + line)
    out('  --- 符号: ' + ' '.join('%02X' % x for x in v))


def main():
    global IMG_TAG
    ap = argparse.ArgumentParser()
    ap.add_argument('--all', action='store_true', help='print every MIDI message, not only the black-box ones')
    ap.add_argument('--fw', default='dual', help='build/fw1_<name>.bin = the image the device runs (decoding is done for it)')
    ap.add_argument('--log', default='/tmp/mididump.log')
    ap.add_argument('--seconds', type=float, default=0, help='stop after that many seconds (0 = until Ctrl-C)')
    a = ap.parse_args()
    fh = open(a.log, 'a')

    def out(line):
        print(line, flush=True)
        fh.write(line + '\n')
        fh.flush()
    faultdecode.use(a.fw)
    ml3record.use(a.fw)                     # cs4 / cs5 = old record fields (CFSR / BFAR); cs6.. = DFSR / 指令字 / 挂起异常号
    why, stale = ml3x_stamp.problem(faultdecode.IMG, open(faultdecode.IMG, 'rb').read(), faultdecode.ROOT)
    IMG_TAG = '%s sha256 %s' % (os.path.basename(faultdecode.IMG), ml3x_stamp.digest(faultdecode.IMG)[:16])
    exp_echo = echo_expect()
    import rtmidi
    scanner = rtmidi.MidiIn(rtmidi.API_UNSPECIFIED)
    ports, last, again, nrec = {}, None, 0, 0
    out('[%s] 监听: 端口名含 %s ; 日志 %s' % (hms(), ' / '.join(MATCH), a.log))
    out('[%s] 解码按 %s%s%s%s' % (hms(), IMG_TAG, '' if why is None else '  [戳: %s]' % why,
                                 '' if not stale else '  [戳之后源文件改过: %s]' % ', '.join(stale),
                                 '' if exp_echo is not None else '  [没有符号表: 回读记录无法对照镜像]'))
    t0 = time.time()
    try:
        while True:
            try:
                names = Port.matching(scanner.get_ports())
            except Exception as e:              # the list changed under us: next round
                names = None
            if names is not None and sorted(names) != sorted(ports):
                for p in ports.values():
                    p.close()
                ports = {}
                for n in names:
                    try:
                        ports[n] = Port(scanner, n, out, a.all)
                    except Exception as e:          # the port vanished between the scan and the open: next round
                        out('[%s] 打开 %s 失败: %s' % (hms(), n, e))
                out('[%s] 端口: %s' % (hms(), ', '.join(names) or '(MiniLab 不在线)'))
            time.sleep(0.2)
            for p in list(ports.values()):
                line = p.flush(time.time())
                if line:
                    out(line)
                with p.lock:
                    recs, p.rec.records = p.rec.records, []
                for v in recs:
                    key = tuple(v)
                    again = again + 1 if key == last else 1
                    nrec += key != last
                    last = key
                    report(v, out, nrec, again if again > 1 else 0, exp_echo)
            if a.seconds and time.time() - t0 > a.seconds:
                break
    except KeyboardInterrupt:
        pass
    finally:
        for p in ports.values():
            p.close()
        out('[%s] 停止' % hms())


if __name__ == '__main__':
    sys.exit(main())

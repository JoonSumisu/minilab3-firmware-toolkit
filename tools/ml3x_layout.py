"""cs9 extension layout -- the single source of truth for every number that is shared between two or more of:
the firmware (src/ml3x_*.S), the static checker (tools/verify.py), the build (tools/build.py),
the emulator (tools/emu.py) and the PC-side decoders (tools/ml3record.py, mididump.py, faultdecode.py):

  * the dual keyboard state block (ST) and the black box block (DIAG) in RAM,
  * the hook sites in the stock firmware and the stock stack frames our hooks are entered with,
  * the 51 seven-bit symbols of a record (alive / fault / echo) as sent on MIDI channel 16,
  * tag values, type letters, markers, copy counts, bit positions.

build.py runs check() and writes two include files from this module:
  src/ml3x_defs.inc   the constants as assembler expressions, each followed by a guard
                          `.if name != value / .error`, so the assembler stops when an expression and the
                          module disagree; the .S files use these names where a name exists;
  src/ml3x_echo.inc   the echo record's address table (hook sites + flash ranges).
The Python tools import this module instead of typing the numbers again. Change a number here only; a change
that breaks an invariant fails check(), a name that is not defined here fails the assembler.

Run standalone:  python3 -I tools/ml3x_layout.py          (runs check(), prints the two include files)"""
import struct

# ================================================================ dual keyboard state block (src/ml3x_dual.S)
ST = 0x20020000                 # 96 B, right at the bottom of the 144 KB SRAM (stock stack top 0x20024000)
ST_USED = 96                    # ST+0..ST+95: magic, flags, HELD..DOWN, NOTES[64], CNT[8], ST_BUF (4 B), STEPP (4 B), POPEND (4 B)
ST_SPAN = 0x60                 # DIAG = ST + ST_SPAN (the state block fills ST+0..ST+95 exactly)
STMAGIC = 0x13579BDF
FON = 0x444B3101                # [ST+4] "DK1" + 1 = dual keyboard on
FOFF = 0x444B3100
ST4 = ST + 4                    # the flags word; the fault handler switches dual keyboard off here
HELD, PACK, POCT, VEL = ST + 8, ST + 9, ST + 10, ST + 11      # u8 each: pads down / packed knob state / pad octave / pad velocity
CNT_FSHIFT, NAME_SHIFT = 2, 2            # CNT_FIELD >> CNT_FSHIFT = note count - 2; 4 bytes per name
PROG, XPOSE = 0x20001284, 0x08023365     # current program P[1] (param array OBJ+0x68+0x362+2*idx, via FUN_0800ce14/FUN_08010efc; 2..5 = user programs 1..4; written by pad cycle 0x08024242 and MIDI select 0x08011A5C). NOT gets S[1] 0x20001290 = P[4]; stock FUN_08023364(obj, group, +-1)
INV_MASK, CNT_FIELD = 0x03, 0x0C   # PACK bits 0-1 = inversion 0..2, bits 2-3 = chord note count - 2, bits 4-6 = the scale mode (cs16), bit 7 = 0 (cs15: no key of the pads' own -- knob 1 = the stock transpose S[2], pads and keyboard together)
MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x70, 8   # PACK bits 4-6 = the scale mode 0..MODE_N-1 (knob 7): which scale the seven pads build their chords on
MODE_SCALE_W = 8                 # bytes per entry of MODES' scales in the asm table (7 degrees + the octave)
MODE_NAME_LEN = None             # set below MODE_NAMES: one fixed-width entry per mode (the popup's line 2)
PACK_MASK = INV_MASK | CNT_FIELD | MODE_FIELD    # the defined bits of PACK (bit 7 stays 0: a fresh block is zeroed, ml3x_field touches masked bits only)
MODES = [                        # mode 0..7 = (name, the scale as semitones above the tonic): 0 = the chord type knob's own scale (Maj -> major, Min -> minor), 1..7 = the seven modes of the major scale, all with the same tonic (parallel)
    (b'Type',      (0, 2, 4, 5, 7, 9, 11)),      # 0: entry 0 of the table is never read (mode 0 keeps the SCALES entry)
    (b'Ionian',     (0, 2, 4, 5, 7, 9, 11)),      # 1 = the major scale
    (b'Dorian',     (0, 2, 3, 5, 7, 9, 10)),
    (b'Phrygian',   (0, 1, 3, 5, 7, 8, 10)),
    (b'Lydian',     (0, 2, 4, 6, 7, 9, 11)),
    (b'Mixolydian', (0, 2, 4, 5, 7, 9, 10)),
    (b'Aeolian',    (0, 2, 3, 5, 7, 8, 10)),      # 6 = the natural minor scale
    (b'Locrian',    (0, 1, 3, 5, 6, 8, 10)),
]
MODE_NAMES = [n for n, _sc in MODES]
MODE_NAME_LEN = 1 + max(len(n) for n in MODE_NAMES)     # 11: every entry padded with NULs to this width (name = ml3x_mode_names + MODE_NAME_LEN * mode)
def mode_scales_bytes():
    """the mode scale table as it must stand in the image: MODE_N entries, 7 degrees + 12"""
    return b''.join(bytes(sc) + bytes([12]) for _n, sc in MODES)


def mode_names_bytes():
    """the mode name table as it must stand in the image: MODE_NAMES, every entry NUL padded to MODE_NAME_LEN"""
    return b''.join(n.ljust(MODE_NAME_LEN, b'\x00') for n in MODE_NAMES)


                # u32 OUTSIDE the state block (the 4 B right below it): system tick (ms) of the next strum note, 0 = nothing waits. Not zeroed by ml3x_st: harmless, every send needs a PEND bit (PEND is inside the zeroed block)
MODEOBJ, MODEOFF = 0x20004FCC, 0x08021289   # the stock's pad mode object (self of FUN_08024B20) and its FUN_08021288 (obj, 0) = chord / arpeggiator mode off (S[0x29] := 0, arpeggiator stopped); ml3x_mode calls it while the dual keyboard mode is on
CNT0 = 3                         # a fresh state block: triads (cs14; the count field of PACK)
PACK0 = (CNT0 - 2) << 2          # the fresh PACK byte = the count field (CNT0, see the check below); inversion starts at 0
INV_N, CNT_MIN, VEL0, VEL_MIN, VEL_MAX = 3, 2, 100, 1, 127   # inversion wraps 0..2; count 2..5; velocity 1..127, starts at VEL0
HOLD_ID = 0x15                       # the hold button's id (raw button layer; stock FUN_08023FC0 asks id 0x15 too)
NOTES, CNT, ST_BUF = ST + 12, ST + 76, ST + 84                # u8 notes[8][8], count[8], 4 B text buffer of the popups ("+n" / "-n" + NUL)
STEPP = ST + 88                # u32: system tick + STEP_MS of the last chord-type step of the main encoder
POPEND = ST + 92                # u32: system tick (ms) up to which the knob events are swallowed after one of the H1 popups ((popup tick + HOLD_MS); ST+88 = tick of the last chord step + STEP_MS
STEP_MS = 150                   # main encoder: after one chord-type step its events are swallowed for this long (the stock delivers several per turn)
HOLD_MS = 2000                  # how long the knobs stay ours after one of its popups (the stock's popup page lasts 2 s)
ENC_CW = 1                      # sign of the value a clockwise (right) turn of an encoder delivers to FUN_080132EC: knob 1 right = dual
                                # keyboard on, left = off; main encoder right = next chord type. +1 is an ASSUMPTION (the stock adds
                                # the value to its knob position, FUN_08024EC0; which physical way makes it grow was never observed):
                                # if the device shows "Dual KB OFF" on a right turn, this becomes -1. One constant for both
                                # encoders: ml3x_enc multiplies the value by it (verify / emu take it from here too)
ENC_MAIN, ENC_KNOB1 = 0x0C, 0x0D             # control ids as FUN_080132EC sees them (the stock's table RELEASE_TAB is indexed by
                                              # id - 0xC): H1 dispatches on id - ENC_MAIN -- 0 = main encoder, 1 = knob 1; every other
                                              # control goes back into the stock code untouched (probe included). verify's pin on
                                              # ml3x_enc (`subs r3, #..` / `cmp r3, #..`), its model and emu all take them from here
ST_INIT_WORDS = (POPEND - ST) // 4 + 1       # 24: ml3x_st zeroes ST+92 .. ST+0, then writes magic and flags
ST_ZERO_WORDS = (POPEND + 4 - HELD) // 4     # 22: ml3x_nmi zeroes ST+92 .. ST+8 (magic and flags are written after)

# ================================================================ black box block (src/ml3x_diag.S)
DIAG = ST + ST_SPAN
DIAGM = 0x44494147              # 'DIAG'
FAULM = 0x4641554C              # 'FAUL'
RECORD = ['FPC', 'F_PC', 'FLR', 'FXPSR', 'FTAG', 'FSP', 'FICSR', 'FCNT', 'ESP', 'FEXC', 'FDUAL',
          'FR0', 'FR1', 'FR2', 'FR3', 'FR12', 'FDFSR', 'FINS']           # the 18 words of the fault record
FWORDS = len(RECORD)            # what the probe clears on first use (its loop must end exactly on RECS)
FTAG_DUAL_BIT = 8               # FTAG bit 8 = dual keyboard was on at the fault
NSITE = 6                       # echo record: the 4 bytes at each hook site
NRANGE = 5                      # echo record: word sums of flash ranges
DIAGLEN = 152
FIELDS = [                      # (name, offset, bytes, what) -- every field of the DIAG block, in address order
    ('DIAG', 0, 4, "magic 'DIAG'"),
    ('HOOKS', 4, 4, 'hook counter (probe calls)'),
    ('TAG', 8, 1, 'tag of the last hook body entered'),
    ('FPEND', 9, 1, 'fault: ICSR VECTPENDING | DHCSR.C_DEBUGEN << 6'),
    ('CURSOR', 10, 2, 'u16 symbol index of the next report'),
    ('MINSP', 12, 4, 'lowest sp ever seen at a hook entry'),
    ('FPC', 16, 4, "fault record magic 'FAUL' (written last)"),
    ('F_PC', 20, 4, 'fault: stacked PC'),
    ('FLR', 24, 4, 'fault: stacked LR'),
    ('FXPSR', 28, 4, 'fault: stacked xPSR'),
    ('FTAG', 32, 4, 'fault: tag at the fault | dual keyboard on at the fault << 8'),
    ('FSP', 36, 4, 'fault: sp'),
    ('FICSR', 40, 4, 'fault: ICSR'),
    ('FCNT', 44, 4, 'fault count'),
    ('ESP', 48, 4, 'sp at the last hook entry'),
    ('FEXC', 52, 4, 'fault: EXC_RETURN'),
    ('FDUAL', 56, 4, 'dual keyboard flags word at the last hook entry'),
    ('FR0', 60, 4, 'fault: r0'), ('FR1', 64, 4, 'fault: r1'), ('FR2', 68, 4, 'fault: r2'), ('FR3', 72, 4, 'fault: r3'),
    ('FR12', 76, 4, 'fault: r12'),
    ('FDFSR', 80, 4, 'fault: DFSR'),
    ('FINS', 84, 4, 'fault: the word at the stacked PC (INS_NONE = PC outside the flash)'),
    ('RECS', 88, 2, 'u16 complete records sent'),
    ('PROD', 90, 2, 'u16 records produced (copies still to send = PROD - RECS)'),
    ('PFLAG', 92, 4, 'nonzero = an SRAM parity error was recovered from'),
    ('LASTTICK', 96, 4, 'system tick at the last report'),
    ('ECHOP', 100, 2, 'u16 echo copies still to send'),
    ('FAULTP', 102, 2, 'u16 fault copies still to send'),
    ('CUR', 104, 1, "kind of the copy in progress: 'F' / 'E' / 'A'"),
    ('ECHO', 108, 4 * (NSITE + NRANGE), 'the echo words'),
]
for _n, _o, _s, _w in FIELDS:
    globals()[_n] = DIAG + _o

# hardware / stock addresses the black box uses
TICKP = 0x200006D8              # stock system tick getter pointer (ms)
# The Cortex-M0+ (ARMv6-M) has no CFSR / HFSR / BFAR (they read as 0): a fault record cannot say why it faulted.
# DFSR is the only register that tells a debug event (bits HALTED / BKPT / DWTTRAP / VCATCH / EXTERNAL) from a
# real fault; DHCSR.C_DEBUGEN says whether halting debug is enabled at all.
ICSR, AIRCR, DFSR, DHCSR = 0xE000ED04, 0xE000ED0C, 0xE000ED30, 0xE000EDF0
ICSR_VECTPENDING_BIT = 12       # ICSR VECTPENDING: bits 12..17 (the lowest pending exception; EXC_MASK wide)
PEND_DBG_BIT = 6                # FPEND bit 6 = DHCSR.C_DEBUGEN (bits 0..5 = VECTPENDING)
XPSR_FLAGS_SHIFT = 28           # stacked xPSR: N Z C V
FLASH_BASE, FLASH_SIZE = 0x08000000, 0x40000    # the fault record reads the word at the stacked PC inside the flash only
INS_SHIFT = 18                  # (PC >> INS_SHIFT) is the id of the 256 KB region: the test is one shift + one compare
INS_ID_SHIFT = 9                # FLASH_BASE >> INS_SHIFT == 1 << INS_ID_SHIFT (the code builds it as 1 << n)
INS_ALIGN_SHIFT = 2             # the PC goes down to its word boundary: >> 2 << 2 clears the low INS_ALIGN_SHIFT bits (a word is 4 bytes)
INS_NONE = 0xFFFFFFFF           # FINS when the stacked PC is outside the flash (not read; erased flash reads the same)
SYSRST = 0x05FA0004             # AIRCR: VECTKEY + SYSRESETREQ
SYSCFG_CFGR2 = 0x40010018       # bit 8 SRAM_PEF (clear by writing 1)
FLASH_OPTR = 0x40022020         # bit 22 RAM_PARITY_CHECK: 0 = enabled
PEF_BIT, PAR_BIT = 8, 22        # those two bit numbers

# ================================================================ the hook sites (flash) and the stock frames
SITES = {                       # hook symbol -> the address of the 4 hooked bytes in the stock firmware
    'ml3x_play': 0x0800E288,    # FUN_0800E284 play engine, after its prologue
    'ml3x_btn': 0x0801D8F0,     # FUN_0801D8EC raw button layer, after its prologue
    'ml3x_pad': 0x080130D8,     # FUN_080130D4 pad dispatcher, after its prologue
    'ml3x_enc': 0x080132F0,     # FUN_080132EC control value hub (every knob / encoder event), after its prologue (cs9; cs2-cs8: 0x08023794)
    'ml3x_load': 0x08021A88,    # FUN_080219F8: bl FUN_080218B8 original chord load
    'ml3x_enc12': 0x08034430,   # FUN_08023F80 jump table entry 12 (a table word)
    'ml3x_spad': 0x08024B2A,     # FUN_08024B20 stock Shift+pad handler, after its prologue (replaces ldrb r0,[r0,#0x13] ; cmp r0,#0)
}
NO_ECHO = ('ml3x_spad',)      # hook sites the echo record does not read (H6 sits half a word in inside a stock frame)
ECHO_SITES = [SITES[k] for k in ('ml3x_play', 'ml3x_btn', 'ml3x_pad', 'ml3x_enc', 'ml3x_load', 'ml3x_enc12')]   # the echo record's order
PAGE111, PAGE_END = 0x08038000, 0x08039000       # flash pages 111-112: black box code, chord code, echo table, dual keyboard rodata (cs14 outgrew one page)
ECHO_RANGES = [(0x0800E000, 0x0800E800), (0x08013000, 0x08013800), (0x0801D800, 0x0801E000), (0x08037000, 0x08038000)]
ECHO_LAST_RANGE = (PAGE111, 'ml3x_ext_end')     # page 111 .. the end of the image (a linker symbol)
BL_HOOKS = ('ml3x_enc', 'ml3x_btn', 'ml3x_pad', 'ml3x_play', 'ml3x_load', 'ml3x_spad')      # hooks that replace instructions by `bl`
PROLOGUE = {'ml3x_btn': 4, 'ml3x_pad': 4, 'ml3x_play': 4, 'ml3x_enc': 4, 'ml3x_spad': 10}        # bytes of stock prologue before the hook = site - function entry
STOCK_FRAME_SLOTS = {           # what the stock prologue has on the stack when the hook runs (bottom -> top)
    'ml3x_btn': ['lr', 'r6', 'r5', 'r4', 'pad', 'pad'],          # push {r4,r5,r6,lr} ; sub sp,#8
    'ml3x_pad': ['lr', 'r6', 'r5', 'r4', 'pad', 'pad'],
    'ml3x_play': ['lr', 'r7', 'r6', 'r5', 'r4'],                 # push {r4-r7,lr}
    'ml3x_enc': ['lr', 'r6', 'r5', 'r4', 'pad', 'pad'],          # FUN_080132EC: push {r4,r5,r6,lr} ; sub sp,#8 (the same frame as H2 / H3)
    'ml3x_spad': ['lr', 'r7', 'r6', 'r5', 'r4'] + ['pad'] * 11,     # FUN_08024B20: push {r4-r7,lr} ; sub sp,#0x2C
}
STOCK_FRAME = {k: 4 * len(v) for k, v in STOCK_FRAME_SLOTS.items()}
ENTRY_ALIGN = {k: f % 8 for k, f in STOCK_FRAME.items()}       # sp mod 8 at the hook = (aligned function entry - stock frame) mod 8
# How the stock really enters the pad dispatcher: FUN_080130D4 has no direct `bl` caller. FUN_0800BDB0 loops over
# the controller objects (r0 = object, r3 = *(object) = vtable, r3 = vtable[0], r1 = sp+0x28) and does `blx r3` with
# vtable[0] = THUNK | 1. The thunk keeps the this-pointer adjustment out of the dispatcher:
#   THUNK:      push {r3}; ldr r3,[pc,#8]; mov ip,r3; subs r0,#THUNK_THIS; pop {r3}; bx ip
#   THUNK+12:   the dispatcher entry | 1  (so at the entry: r12 = entry | 1, r3 = THUNK | 1, flags = those of the subs)
THUNKS = {'ml3x_pad': 0x08013164}     # hook symbol -> the stock thunk that leads to the function (verify checks its bytes)
THUNK = THUNKS['ml3x_pad']
THUNK_VTABLE = 0x0802ED58            # the pad controller's vtable: [0] = THUNK | 1 (a second one, 0x0802ED18, has the entry itself)
THUNK_THIS = 0x10                    # what the thunk subtracts from r0 before the `bx ip`
THUNK_CODE = '08b4024b9c46103808bc6047'   # its six instructions (verify compares them with the image)

# ================================================================ stock pads, pad LEDs and popups (src/ml3x_dual.S)
# Every number here is read from the stock firmware; STOCK lists the bytes each one was read from and verify.py
# compares them with the stock image, so a constant that does not match the stock cannot pass the gate.
# (cs4..cs6 took the pads as ids 0x1C..0x23 and set the LED object's latch bits FUN_08021FC6: the emulator was fed the
# same wrong numbers and passed -- pads 1/2 did not answer in dual keyboard mode, pads 7/8 ran the stock code, and no
# pad ever lit. So the ids come from the stock's own test and tables, and the light from its own two calls.)
KCTRL = 0x200007C8              # keyboard / pad controller: the pad dispatcher hands it to its four handlers as self
KCTRL_PLAY = 0x394              # its play-engine flag base: PADREL(KCTRL + KCTRL_PLAY, id) = the stock's release bookkeeping
KCTRL_LED = 4                   # its LED sub-object (self of LEDSETF): FUN_0800D50C stores the table LEDTAB at self + 4
KCTRL_HELD = 0xCC               # its "pad held" bits, two bytes (FUN_0800D50C clears self+0xCC..self+0xCD): bit (index & 7) of byte (index >> 3)
KCTRL_DISP = 0xD0               # its display object: FUN_0800D50C stores the display table at self + 0xD0
PAD_N = 8                       # the eight pads
PAD_ID0 = 0x1E                  # id of pad 1: FUN_08024B20 tests `subs r3,#0x1E ; cmp r3,#7 ; bhi` (STOCK), and the two
PAD_INDEX0 = 0x1A               #   stock tables PRESS_TAB / RELEASE_TAB send exactly ids 0x1E..0x25 to their pad branches
PAD_ID1 = PAD_ID0 + PAD_N       # one past the last pad id
PADLAST = PAD_N - 1             # index of pad 8 (= pad 1's chord an octave up since cs14)
PAD_PROG = PAD_ID0 + 2          # id of pad 3: the stock's Shift+pad 3 switches the program (FUN_08024B20 case 0x08024BD0)
PAD_IDX0 = PAD_ID0 - PAD_INDEX0 # LED / held index of pad 1 = 4: index = id - 0x1A (LEDs 0..3 belong to other controls; LEDSETF takes 0..11)
PAD_IDX1 = PAD_IDX0 + PAD_N
PRESS_TAB, PRESS_PAD = 0x0803425C, 0x080234D2       # LED object's press table (index = id - 5) and its pad branch
RELEASE_TAB, RELEASE_PAD = 0x08034320, 0x08023B2E    # FUN_08023718's jump table (index = id - 0xC) and its pad branch
# stock functions the dual keyboard code calls (Thumb addresses, as loaded and given to blx)
PADREL = 0x0800A7ED             # FUN_0800A7EC(flagbase, id): what the stock's value handler does first for a pad
LEDLOOKUP = 0x0800D07D          # FUN_0800D07C(rgb, controller, index, k) -> the 3 colour bytes of a pad, k = 1 pressed / 0 released
LEDSETF = 0x0800E955            # FUN_0800E954(KCTRL + KCTRL_LED, index, &rgb): sets that one LED (index <= 11)
POPUP2 = 0x08021625             # FUN_08021624(disp, line1, line2, 1): two-line popup, gone after the stock's 2 s
LED_PRESS_MUL = 2               # pressed = each component << 2 (the stock's pad branch, 0x08023BB8)
LEDTAB = 0x0802EA90             # the LED sub-object's table: [1] = LEDSETF
DIAGTAB = 0x0802EAE4            # the display object's table (FUN_0800D50C)
DISP = KCTRL + KCTRL_DISP       # the display object (what the stock passes to its "Not Enough Notes" popup)
STOCK = [                       # (address, hex bytes, what they say) -- verify compares them with the stock image
    (0x0801312C, '0b4d2800', 'pad dispatcher: ldr r5,=0x200007C8 ; movs r0,r5 -> the handlers get KCTRL as self (literal 0x0801315C)'),
    (0x08024B30, '0b001e3b9ab2072a53d8', 'FUN_08024B20: movs r3,r1 ; subs r3,#0x1E ; uxth r2,r3 ; cmp r2,#7 ; bhi  = the pads are ids 0x1E..0x25'),
    (0x0802373A, '0c3b9ab21f2a00d9', 'FUN_08023718: subs r3,#0xC ; uxth r2,r3 ; cmp r2,#0x1F ; bls  = its jump table is indexed by id - 0xC'),
    (0x08023744, '9300cd4ad3589f46', 'FUN_08023718: lsls r3,r2,#2 ; ldr r2,=table (literal 0x08023A7C) ; ldr r3,[r2,r3] ; mov pc,r3'),
    (0x08012B1C, '1a3c07222240012393405bb2e410cc21', 'FUN_0801288C (press): subs r4,#0x1A ; movs r2,#7 ; ands r2,r4 ; movs r3,#1 ; lsls r3,r2 ; sxtb r3,r3 ; asrs r4,r4,#3 ; movs r1,#0xCC'),
    (0x08012B2E, '625613436354', 'FUN_0801288C: ldrsb r2,[r4,r1] ; orrs r3,r2 ; strb r3,[r4,r1]  = bit (index & 7) of byte KCTRL+0xCC+(index >> 3)'),
    (0x0800D598, 'e118cc22002088540133012bf8dd', 'FUN_0800D50C (controller init): for i in 0..1: [self + i + 0xCC] = 0  = two held bytes'),
    (0x0800D566, 'b54b6360', 'FUN_0800D50C: ldr r3,=0x0802EA90 (literal 0x0800D83C) ; str r3,[r4,#4]  = LED sub-object at self + 4 with table LEDTAB'),
    (0x0800D5A6, '2500d035', 'FUN_0800D50C: adds r5,r4,#0xD0'),
    (0x0800D5B6, 'a34b2b60', 'FUN_0800D50C: ldr r3,=0x0802EAE4 (literal 0x0800D844) ; str r3,[r5]  = display object at self + 0xD0'),
    (0x08023BA6, 'e9f769fa', 'FUN_08023718 pad branch: bl FUN_0800D07C(rgb=sp+0x1C, controller, index, k)  (0x08023B94..: k = 1, index = id - 0x1A)'),
    (0x08023BB8, '8000d9b289001b0a9b00', 'pressed colour: lsls r0,r0,#2 ; uxtb r1,r3 ; lsls r1,r1,#2 ; lsrs r3,r3,#8 ; lsls r3,r3,#2  = each component << 2'),
    (0x08023BC2, '4246526852689146', 'mov r2,KCTRL ; ldr r2,[r2,#4] ; ldr r2,[r2,#4] ; mov r9,r2  = method [1] of the table at KCTRL + 4'),
    (0x08023BD2, '4346181d2900c847', 'mov r3,KCTRL ; adds r0,r3,#4 ; movs r1,r5 (index) ; blx r9  = FUN_0800E954(KCTRL + 4, index, &rgb)'),
    (LEDLOOKUP & ~1, 'f0b585b004000e0017001d00', 'FUN_0800D07C head: push {r4-r7,lr} ; sub sp,#0x14 ; movs r4,r0 ; movs r6,r1 ; movs r7,r2 ; movs r5,r3  (4 arguments)'),
    (LEDSETF & ~1, 'f0b583b007000c0016000b29', 'FUN_0800E954 head: push {r4-r7,lr} ; sub sp,#0xC ; movs r7,r0 ; movs r4,r1 ; movs r6,r2 ; cmp r1,#0xB ; bhi  (3 arguments, index <= 11)'),
    (0x08021AA4, '2800d03001230f4a0f49fff7b9fd', 'FUN_080219F8: movs r0,r5 (=KCTRL, literal 0x08021AE4) ; adds r0,#0xD0 ; movs r3,#1 ; ldr r2,="Notes" ; ldr r1,="Not Enough" ; bl FUN_08021624'),
    (POPUP2 & ~1, '70b582b0040016001d00a9239b000022', 'FUN_08021624 head: push {r4,r5,r6,lr} ; sub sp,#8 ; movs r4,r0 ; movs r6,r2 ; movs r5,r3 ; movs r3,#0xA9 ; lsls r3,r3,#2 ; movs r2,#0 ; strb r2,[r0,r3]  (4 arguments)'),
    (PADREL & ~1, 'f0b5de46', 'FUN_0800A7EC head: push {r4-r7,lr} ; mov lr,r11  (keeps r4-r11, not r0-r3: the event pointer must live in r4-r7 across it)'),
    # ---- cs9: the knob hook (H1) sits in FUN_080132EC, the hub every knob / encoder event goes through, before the stock
    #      splits them into Shift combos / plain knobs (that split is why cs8 never saw a Shift+knob 1 or a plain main encoder turn)
    (0x08013358, '022b1cd0052b30d0', 'FUN_08013344: cmp r3,#2 ; beq ... ; cmp r3,#5 ; beq 0x080133C2  = knob / encoder events (type 5) have their own branch'),
    (0x080133DE, '0223e25e61780548fff781ff0120bbe7', 'FUN_08013344 type 5: movs r3,#2 ; ldrsh r2,[r4,r3] ; ldrb r1,[r4,#1] ; ldr r0,=KCTRL ; bl FUN_080132EC ; movs r0,#1 ; b  = value = (s16) ev[4], id = ev[1], self = KCTRL; the return value is overwritten'),
    (0x080132EC, '70b582b004000e00150013f083fa', 'FUN_080132EC head: push {r4,r5,r6,lr} ; sub sp,#8 ; movs r4,r0 ; movs r6,r1 ; movs r5,r2 ; bl FUN_08026800  (H1 replaces movs r4,r0 ; movs r6,r1; the stock goes on with movs r5,r2)'),
    (0x08023794, '23000c3b', 'FUN_08023718 knob branch: movs r3,r4 ; subs r3,#0xC  (stock again since cs9: the hook left this place)'),
    (0x08024B20, 'f0b58bb006000d001400c07c0028', 'FUN_08024B20 head: push {r4-r7,lr} ; sub sp,#0x2C ; movs r6,r0 ; movs r5,r1 ; movs r4,r2 ; ldrb r0,[r0,#0x13] ; cmp r0,#0  (H6 replaces the last two)'),
    (0x08024BD0, '002c08d01a3d', 'FUN_08024B20 pad 3 case: cmp r4,#0 ; beq (program step) ; subs r5,#0x1a  = Shift+pad 3 switches the program'),
    (0x08024BE6, '02215448', 'pad 3 case: movs r1,#2 ; ldr r0,=0x200050F4 -> bl FUN_0802421c(self, 2)'),
    (0x08023364, 'f8b506000c0015000321', 'FUN_08023364 head: push {r3-r7,lr} ; movs r6,r0 ; movs r4,r1 ; movs r5,r2 ; movs r1,#3 -> bl FUN_0800CCE0  = (obj, group, delta), group 0 = S[3] octave, 1 = S[2] transpose'),
    (0x0802337C, '43b2002c', 'FUN_08023364: sxtb r3,r0 ; cmp r4,#0  = group 0 / 1 selects the S[3] octave / the S[2] transpose'),
    (0x0802337E, '002c03d0012c', 'FUN_08023364: cmp r4,#0 ; beq (octave) ; cmp r4,#1 (transpose)'),
    (0x08026518, '70b501210f48', 'FUN_08026518 head: push {r4-r6,lr} ; movs r1,#1 ; ldr r0,=OBJ -> bl FUN_0800CCE0  = the current program is S[1]'),
]
STOCK_WORDS = [                 # (address, value) words in the stock image the constants are derived from
    (0x0801315C, KCTRL, 'dispatcher literal = KCTRL'),
    (0x08021AE4, KCTRL, 'FUN_080219F8: r5 = KCTRL before `adds r0,#0xD0` -> DISP = KCTRL + 0xD0'),
    (0x08023D4C, DISP, 'FUN_08023718 shows the control page on DISP (bl FUN_080222A8 at 0x08023C16)'),
    (0x08023A7C, RELEASE_TAB, 'FUN_08023718 jump table literal'),
    (0x0800D83C, LEDTAB, 'controller init: table stored at self + 4'),
    (LEDTAB + 4, LEDSETF, 'LEDTAB[1] = LEDSETF: what `(*([KCTRL+4]+4))(KCTRL+4, index, &rgb)` calls'),
    (0x0800D844, DIAGTAB, 'controller init: table stored at self + 0xD0'),
    (0x080133FC, KCTRL, 'FUN_08013344: the self it passes to FUN_080132EC = KCTRL'),
    (0x0802655C, 0x20000EB8, 'FUN_08026518 literal = the state object (S[1] = current program)'),
    (0x08024D30, 0x08034544, 'FUN_08024B20: its pad jump table'),
    (0x08034544 + 8, 0x08024BD0, 'Shift+pad jump table, entry 2 = pad 3 -> the program switch case'),
]
STOCK_TABLES = [                # (table, first id it is indexed from, branch): ids PAD_ID0..PAD_ID1-1 -> branch, both neighbours -> something else
    (PRESS_TAB, 5, PRESS_PAD, "the LED object's press table (index = id - 5)"),
    (RELEASE_TAB, 0xC, RELEASE_PAD, "FUN_08023718's jump table (index = id - 0xC)"),
]
POPUP_STRINGS = {               # label -> text (as C strings): line 1 / line 2 of each popup; the stock copies 0x3F bytes per line
    'str_ctype': b'Chord Type\x00', 'str_poct': b'Pad Octave\x00', 'str_inv': b'Inversion\x00',
    'str_cnt': b'Chord Notes\x00', 'str_koct': b'Key Octave\x00', 'str_tr': b'Transpose\x00', 'str_vel': b'Pad Vel\x00', 'str_mode': b'Scale Mode\x00',
}
INV_NAMES = [b'Rt\x00', b'1st\x00', b'2nd\x00']            # line 2 of the inversion popup, indexed by the inversion
POPUPS = {                      # which popup each action shows: (line 1, line 2); '+n' = the pad octave as "+n" / "-n" (ml3x_poct);
                                # '<name>' = the chord type's name (CHORD_NAMES[ml3x_chordsel.S .w2], one fixed-width entry)
    'chord': ('str_ctype', '<name>'), 'octave': ('str_poct', '+n'), 'inv': ('str_inv', '<inv>'),
    'count': ('str_cnt', '<num>'), 'koct': ('str_koct', '<num>'), 'transpose': ('str_tr', '<num>'), 'vel': ('str_vel', '<num>'), 'mode': ('str_mode', '<mode>'),
}
KNOB_POPUPS = ['transpose', 'chord', 'inv', 'count', 'octave', 'koct', 'mode', 'vel']      # knobs 1..8 (control ids ENC_KNOB1 + 0..7)
CHORD_NAMES = [b'Off', b'Oct', b'5th', b'Maj', b'Min', b'sus2', b'sus4', b'Maj7', b'Min7', b'Maj9', b'Min9', b'Maj11', b'Min11', b'User']
                                # chord type slot 0..13 = the B[0x22] value = ml3x_chordsel.S chord_tab rows 1..12 between Off and User
CHORD_NAME_LEN = 1 + max(len(n) for n in CHORD_NAMES)     # 6: every entry padded with NULs to this width (no pointer table: name = NAMES + len * type)

# ================================================================ the record on the wire (MIDI channel 16)
CCSTAT = 0xBF                   # CC on channel 16
CC0 = 0x40                      # CC number of symbol 0 (CC number = CC0 + symbol index)
NREP = 12                       # symbols per report (5 reports = 60 >= NSYM: one complete copy)
# alive / fault record: (field, number of 7-bit symbols), starting at symbol 1
SYM = [('PC', 4), ('XPSR', 1), ('LR', 5), ('TAG', 1), ('CNT', 1), ('SP', 3), ('ESP', 3), ('MINSP', 3),
       ('ICSR', 1), ('APSR', 1), ('PEND', 1), ('DFSR', 1), ('INS', 5), ('R', 16), ('HOOKS', 4)]
S, _ns = {}, 1
for _n, _w in SYM:
    S[_n] = _ns
    _ns += _w
(S_PC, S_XPSR, S_LR, S_TAG, S_CNT, S_SP, S_ESP, S_MINSP, S_ICSR, S_APSR, S_PEND, S_DFSR, S_INS, S_R0, S_HOOKS) = (
    S['PC'], S['XPSR'], S['LR'], S['TAG'], S['CNT'], S['SP'], S['ESP'], S['MINSP'], S['ICSR'], S['APSR'], S['PEND'], S['DFSR'], S['INS'],
    S['R'], S['HOOKS'])
NSYM = _ns                      # 51
REG_SYMS = 4                    # r0-r3: 4 symbols (28 bits) each
SYMBITS = 7                     # bits per symbol (a CC value is 0..127)
# echo record: symbol 0 'E', then NSITE words x HOOK_SYMS symbols (35 bits: the whole word), then NRANGE sums x SUM_SYMS (28 bits)
HOOK_SYMS, SUM_SYMS = 5, 4
S_EHOOK = 1
S_ESUM = S_EHOOK + HOOK_SYMS * NSITE
NECHO = S_ESUM + SUM_SYMS * NRANGE                # must be NSYM: one report loop sends both kinds
TYPE_F, TYPE_A, TYPE_R, TYPE_E = 0x46, 0x41, 0x72, 0x45    # fault / alive / alive after a parity recovery / echo
TYPE = {'F': TYPE_F, 'A': TYPE_A, 'r': TYPE_R, 'E': TYPE_E}
TAGMASK = 0x71                  # a tag only uses bits 0 and 4..6 (bits 1, 2 carry PEF and RAM_PARITY_CHECK)
TAGS = {'ENC': 0x10, 'BTN': 0x20, 'PAD': 0x30, 'PLAY': 0x40,          # hook body reached, stock (pass) path: no probe (H1: only the
        'ENC12': 0x50, 'LOAD': 0x60}                                  # cs1 main encoder / chord load: probe   main encoder / knob 1 reach the probe)
for _k in ('BTN', 'PAD', 'PLAY'):
    TAGS[_k + '_DUAL'] = TAGS[_k] + 1                                 # reached, dual keyboard path: probe
NO_REPORT = ('BTN_DUAL', 'LOAD')                                      # the stock sends no MIDI there: the probe does not report
TOUCH = {k: TAGS[k.split('_')[1].upper()] for k in ('ml3x_btn', 'ml3x_pad', 'ml3x_play')}   # what a hook body writes first
PROBE_TAG = {'ml3x_enc': 'ENC', 'ml3x_btn': 'BTN_DUAL', 'ml3x_pad': 'PAD_DUAL', 'ml3x_play': 'PLAY_DUAL',
             'ml3x_enc12': 'ENC12', 'ml3x_load': 'LOAD'}              # the tag each probe call passes
MARK_D, MARK_P, MARK_C = 0x44, 0x50, 0x43   # dual keyboard / pad octave / chord type markers (CC CC0 = letter, CC CC0+1 = value)
MARK_I, MARK_N, MARK_K, MARK_T, MARK_V, MARK_S = 0x49, 0x4E, 0x4B, 0x54, 0x56, 0x53   # inversion / note count / key octave / transpose / velocity
MARKERS = {'D': MARK_D, 'P': MARK_P, 'C': MARK_C, 'I': MARK_I, 'N': MARK_N, 'K': MARK_K, 'T': MARK_T, 'V': MARK_V, 'S': MARK_S}
PROG_DUAL, PROG_DJ = 2, 3          # stock S[1]: user program 1 = the dual keyboard mode, user program 2 = DJ (reserved, the stock's); 0 Arturia, 1 DAW
ECHO_COPIES = 2                 # echo copies after power-on / a fault / a parity recovery
FAULT_COPIES = 2                # fault record copies per fault
PARITY_COPIES = 2               # 'r' record copies after a parity recovery
RESET_COPIES = 2                # PROD = RECS + 2 when the tick went backwards (a reset by something else)
TAG_PEF_BIT, TAG_PAR_BIT = 1, 2                         # tag symbol: bits 1 / 2 = SRAM_PEF / RAM_PARITY_CHECK
CNT_SHIFT, CNT_MASK, CNT_DUAL_BIT = 1, 0x1F, 6          # count symbol: bits 1..5 = fault count, bit 6 = dual on
XPSR_T_BIT, EXC_MASK, SYM_T_BIT = 24, 0x3F, 6           # xPSR: T bit / exception number mask / where T goes in symbol 5
ICSR_ISRPENDING_BIT, SYM_ISRPENDING_BIT = 22, 6         # ICSR ISRPENDING / where it goes in symbol 22
PROBE_FRAME = 24                # ml3x_probe: push {r0-r3, lr} (20) + 4 = 8-aligned for ml3x_report
MARK_FRAME = 32                 # ml3x_mark: push {r0-r3, lr} (20) + 12 = 8-aligned for ml3x_tx
HOOK_PERIOD_SHIFT = 24          # report: `lsls r1, r1, #24` -> one more copy when the hook counter's low byte is 0
TICK_SHIFT, TICK_MIN_TOP = 8, 12  # report: nothing before (12 << 8) ms = 3 s after a reset
X_R0, X_R12, X_LR, X_PC, X_PSR = 0, 16, 20, 24, 28     # exception frame offsets (sp at the fault)

# ================================================================ the include file: (assembler name, assembler expression), dependency order
ASM = [
    ('ST', '0x%08X' % ST), ('ST_SPAN', '%d' % ST_SPAN), ('STMAGIC', '0x%08X' % STMAGIC), ('FON', '0x%08X' % FON), ('FOFF', '0x%08X' % FOFF),
    ('ST4', 'ST + 4'), ('HELD', 'ST + 8'), ('PACK', 'ST + 9'), ('POCT', 'ST + 10'), ('VEL', 'ST + 11'), ('NOTES', 'ST + 12'),
    ('CNT', 'NOTES + 64'), ('ST_BUF', 'CNT + 8'), ('STEPP', 'ST_BUF + 4'), ('POPEND', 'ST_BUF + 8'),          # ST+88 spare (cs2-cs8: ACC); ST+11 spare (cs2-cs8: PREV)
    ('HOLD_MS', '%d' % HOLD_MS), ('STEP_MS', '%d' % STEP_MS), ('ENC_CW', '%d' % ENC_CW), ('CHORD_NAME_LEN', '%d' % CHORD_NAME_LEN),
    ('ST_INIT_WORDS', '(POPEND - ST) / 4 + 1'), ('ST_ZERO_WORDS', '(POPEND + 4 - HELD) / 4'),
    ('DIAG', 'ST + ST_SPAN'), ('DIAGM', '0x%08X' % DIAGM), ('FAULM', '0x%08X' % FAULM),
    ('HOOKS', 'DIAG + 4'), ('TAG', 'DIAG + 8'), ('FPEND', 'TAG + 1'), ('CURSOR', 'DIAG + 10'), ('MINSP', 'DIAG + 12'),
    ('FPC', 'DIAG + 16'), ('F_PC', 'FPC + 4'), ('FLR', 'FPC + 8'), ('FXPSR', 'FPC + 12'), ('FTAG', 'FPC + 16'), ('FSP', 'FPC + 20'),
    ('FICSR', 'FPC + 24'), ('FCNT', 'FPC + 28'), ('ESP', 'FPC + 32'), ('FEXC', 'FPC + 36'), ('FDUAL', 'FPC + 40'),
    ('FR0', 'FPC + 44'), ('FR1', 'FR0 + 4'), ('FR2', 'FR0 + 8'), ('FR3', 'FR0 + 12'), ('FR12', 'FR0 + 16'), ('FDFSR', 'FR0 + 20'), ('FINS', 'FR0 + 24'),
    ('FWORDS', '(FINS + 4 - FPC) / 4'), ('FTAG_DUAL_BIT', '%d' % FTAG_DUAL_BIT),
    ('RECS', 'FINS + 4'), ('PROD', 'RECS + 2'), ('PFLAG', 'PROD + 2'), ('LASTTICK', 'PFLAG + 4'),
    ('ECHOP', 'LASTTICK + 4'), ('FAULTP', 'ECHOP + 2'), ('CUR', 'FAULTP + 2'), ('ECHO', 'CUR + 4'),
    ('NSITE', '%d' % NSITE), ('NRANGE', '%d' % NRANGE), ('DIAGLEN', 'ECHO + 4 * (NSITE + NRANGE) - DIAG'),
    ('TICKP', '0x%08X' % TICKP), ('ICSR', '0x%08X' % ICSR), ('AIRCR', '0x%08X' % AIRCR), ('DFSR', '0x%08X' % DFSR), ('DHCSR', '0x%08X' % DHCSR),
    ('ICSR_VECTPENDING_BIT', '%d' % ICSR_VECTPENDING_BIT), ('PEND_DBG_BIT', '%d' % PEND_DBG_BIT), ('XPSR_FLAGS_SHIFT', '%d' % XPSR_FLAGS_SHIFT),
    ('INS_SHIFT', '%d' % INS_SHIFT), ('INS_ID_SHIFT', '%d' % INS_ID_SHIFT), ('INS_ALIGN_SHIFT', '%d' % INS_ALIGN_SHIFT), ('INS_NONE', '0x%08X' % INS_NONE),
    ('SYSRST', '0x%08X' % SYSRST), ('SYSCFG_CFGR2', '0x%08X' % SYSCFG_CFGR2), ('FLASH_OPTR', '0x%08X' % FLASH_OPTR),
    ('CCSTAT', '0x%02X' % CCSTAT), ('CC0', '%d' % CC0), ('NREP', '%d' % NREP),
    ('S_PC', '%d' % S_PC), ('S_XPSR', 'S_PC + 4'), ('S_LR', 'S_XPSR + 1'), ('S_TAG', 'S_LR + 5'), ('S_CNT', 'S_TAG + 1'),
    ('S_SP', 'S_CNT + 1'), ('S_ESP', 'S_SP + 3'), ('S_MINSP', 'S_ESP + 3'), ('S_ICSR', 'S_MINSP + 3'), ('S_APSR', 'S_ICSR + 1'),
    ('S_PEND', 'S_APSR + 1'), ('S_DFSR', 'S_PEND + 1'), ('S_INS', 'S_DFSR + 1'), ('S_R0', 'S_INS + 5'), ('S_HOOKS', 'S_R0 + 16'), ('NSYM', 'S_HOOKS + 4'),
    ('REG_SYMS', '%d' % REG_SYMS), ('SYMBITS', '%d' % SYMBITS),
    ('HOOK_SYMS', '%d' % HOOK_SYMS), ('SUM_SYMS', '%d' % SUM_SYMS),
    ('S_EHOOK', '%d' % S_EHOOK), ('S_ESUM', 'S_EHOOK + HOOK_SYMS * NSITE'), ('NECHO', 'S_ESUM + SUM_SYMS * NRANGE'),
    ('TYPE_F', '%d' % TYPE_F), ('TYPE_A', '%d' % TYPE_A), ('TYPE_R', '%d' % TYPE_R), ('TYPE_E', '%d' % TYPE_E),
    ('TAGMASK', '0x%02X' % TAGMASK), ('TAG_PEF_BIT', '%d' % TAG_PEF_BIT), ('TAG_PAR_BIT', '%d' % TAG_PAR_BIT),
    ('CNT_SHIFT', '%d' % CNT_SHIFT), ('CNT_MASK', '0x%02X' % CNT_MASK), ('CNT_DUAL_BIT', '%d' % CNT_DUAL_BIT),
    ('PEF_BIT', '%d' % PEF_BIT), ('PAR_BIT', '%d' % PAR_BIT),
    ('XPSR_T_BIT', '%d' % XPSR_T_BIT), ('EXC_MASK', '0x%02X' % EXC_MASK), ('SYM_T_BIT', '%d' % SYM_T_BIT),
    ('ICSR_ISRPENDING_BIT', '%d' % ICSR_ISRPENDING_BIT), ('SYM_ISRPENDING_BIT', '%d' % SYM_ISRPENDING_BIT),
    ('TAG_ENC', '0x%02X' % TAGS['ENC']), ('TAG_BTN', '0x%02X' % TAGS['BTN']), ('TAG_PAD', '0x%02X' % TAGS['PAD']), ('TAG_PLAY', '0x%02X' % TAGS['PLAY']),
    ('TAG_ENC12', '0x%02X' % TAGS['ENC12']), ('TAG_LOAD', '0x%02X' % TAGS['LOAD']),
    ('TAG_BTN_DUAL', 'TAG_BTN + 1'), ('TAG_PAD_DUAL', 'TAG_PAD + 1'), ('TAG_PLAY_DUAL', 'TAG_PLAY + 1'),
    ('MARK_D', '0x%02X' % MARK_D), ('MARK_P', '0x%02X' % MARK_P), ('MARK_C', '0x%02X' % MARK_C), ('HOLD_ID', '0x%02X' % HOLD_ID), ('PROG_DUAL', '%d' % PROG_DUAL),
    ('INV_MASK', '0x%02X' % INV_MASK), ('CNT_FIELD', '0x%02X' % CNT_FIELD), ('INV_N', '%d' % INV_N), ('CNT_FSHIFT', '%d' % CNT_FSHIFT), ('XPOSE', '0x%08X' % XPOSE), ('PACK_MASK', '0x%02X' % PACK_MASK), ('MODEOBJ', '0x%08X' % MODEOBJ), ('MODEOFF', '0x%08X' % MODEOFF), ('PROG', '0x%08X' % PROG), ('NAME_SHIFT', '%d' % NAME_SHIFT), ('CNT_MIN', '%d' % CNT_MIN), ('CNT0', '%d' % CNT0), ('PACK0', '%d' % PACK0), ('VEL0', '%d' % VEL0), ('VEL_MIN', '%d' % VEL_MIN), ('VEL_MAX', '%d' % VEL_MAX),
    ('MARK_I', '0x%02X' % MARK_I), ('MARK_N', '0x%02X' % MARK_N), ('MARK_K', '0x%02X' % MARK_K), ('MARK_T', '0x%02X' % MARK_T), ('MARK_V', '0x%02X' % MARK_V), ('MARK_S', '0x%02X' % MARK_S), ('MODE_SHIFT', '%d' % MODE_SHIFT), ('MODE_FIELD', '0x%02X' % MODE_FIELD), ('MODE_N', '%d' % MODE_N), ('MODE_SCALE_W', '%d' % MODE_SCALE_W), ('MODE_NAME_LEN', '%d' % MODE_NAME_LEN),    ('ECHO_COPIES', '%d' % ECHO_COPIES), ('FAULT_COPIES', '%d' % FAULT_COPIES), ('PARITY_COPIES', '%d' % PARITY_COPIES), ('RESET_COPIES', '%d' % RESET_COPIES),
    ('PROBE_FRAME', '%d' % PROBE_FRAME), ('MARK_FRAME', '%d' % MARK_FRAME), ('HOOK_PERIOD_SHIFT', '%d' % HOOK_PERIOD_SHIFT),
    ('TICK_SHIFT', '%d' % TICK_SHIFT), ('TICK_MIN_TOP', '%d' % TICK_MIN_TOP),
    ('X_R0', '%d' % X_R0), ('X_R12', '%d' % X_R12), ('X_LR', '%d' % X_LR), ('X_PC', '%d' % X_PC), ('X_PSR', '%d' % X_PSR),
    # ---- stock pads / pad LEDs / popups (ml3x_dual.S)
    ('KCTRL', '0x%08X' % KCTRL), ('KCTRL_PLAY', '0x%02X' % KCTRL_PLAY), ('KCTRL_LED', '%d' % KCTRL_LED), ('KCTRL_HELD', '0x%02X' % KCTRL_HELD),
    ('KCTRL_DISP', '0x%02X' % KCTRL_DISP), ('DISP', 'KCTRL + KCTRL_DISP'),
    ('PAD_N', '%d' % PAD_N), ('PAD_ID0', '0x%02X' % PAD_ID0), ('PADLAST', 'PAD_N - 1'), ('PAD_PROG', 'PAD_ID0 + 2'), ('PAD_IDX0', 'PAD_ID0 - 0x1A'),
    ('PADREL', '0x%08X' % PADREL), ('LEDLOOKUP', '0x%08X' % LEDLOOKUP), ('LEDSETF', '0x%08X' % LEDSETF), ('LED_PRESS_MUL', '%d' % LED_PRESS_MUL),
    ('POPUP2', '0x%08X' % POPUP2),
]
ASM_NAMES = frozenset(n for n, _ in ASM)


def module_value(name):
    """the module constant an include-file name mirrors (TAG_<x> = TAGS[<x>], otherwise the same name)"""
    if name.startswith('TAG_') and name[4:] in TAGS:
        return TAGS[name[4:]]
    return globals()[name]


def asm_values():
    """evaluate the include-file expressions in order (names, numbers, + - * / and parentheses), as the assembler does"""
    val = {}
    for name, e in ASM:
        v = eval(e, {'__builtins__': {}}, dict(val))    # noqa: S307  expressions come from the ASM table above
        if isinstance(v, float):                          # the assembler truncates `/` of whole numbers; anything else is an error
            if not v.is_integer():
                raise AssertionError('ml3x_layout: %s = %s is not a whole number' % (name, e))
            v = int(v)
        val[name] = v
    return val


def mask(field):
    """low bits a field of the alive / fault record carries: 7 bits per symbol (R = r0..r3 together)"""
    return (1 << (dict(SYM)[field] * SYMBITS)) - 1


def field_offsets():
    """{name: offset from DIAG} of every DIAG block field"""
    return {n: o for n, o, _s, _w in FIELDS}


def check():
    """every invariant of the layout; raises AssertionError naming the broken one"""
    def need(cond, what):
        if not cond:
            raise AssertionError('ml3x_layout: ' + what)
    # ---- state block
    need(ST_SPAN == 0x60 and ST_SPAN % 8 == 0 and ST_SPAN >= ST_USED and POPEND + 4 == ST + ST_USED, 'state block: ST+0..ST+%d used, DIAG at ST+%d' % (ST_USED - 1, ST_SPAN))
    need(HELD == ST + 8 and NOTES == ST + 12 and CNT == NOTES + 64 and ST_BUF == CNT + 8 and POPEND == ST_BUF + 8,
         'state block field order')
    need(CNT_MIN <= CNT0 <= CNT_MIN + 3 and PACK0 == (CNT0 - CNT_MIN) << 2 and PACK0 <= 127, 'fresh PACK: triads (CNT0 inside the count field)')
    need(ST_INIT_WORDS == 24 and ST_ZERO_WORDS == 22 and ST_INIT_WORDS <= 255 and ST_ZERO_WORDS <= 255, 'state block clear loops: 24 / 22 words, fit a movs immediate')
    need(POPEND - ST <= 124 and (POPEND - ST) % 4 == 0, 'POPEND is word-aligned and addressed with a word offset (<= 124)')
    need(50 <= STEP_MS <= 1000 and STEP_MS % 50 == 0, 'main encoder: 0.05..1 s between two chord steps')
    need(HELD - ST <= 31 and POCT - ST <= 31 and PACK - ST <= 31 and VEL - ST <= 31, 'the byte fields the hooks address as [r5, #n] sit within +31 (Thumb-1 byte offsets are 5 bits)')
    need(HOLD_MS % 500 == 0 and 500 <= HOLD_MS <= 5000, 'knobs: popup hold 0.5..5 s')
    need(ENC_CW in (1, -1), 'encoder direction: ENC_CW = +1 or -1 (the sign of a clockwise turn)')
    # ---- DIAG block
    need(DIAG == ST + ST_SPAN and DIAG % 8 == 0, 'DIAG block must follow the state block and be 8-aligned')
    pos, offs = 0, field_offsets()
    for n, o, size, _w in FIELDS:                        # in address order, no overlap
        need(o >= pos and size > 0, 'DIAG field %s (+%d, %d B) overlaps the field before it' % (n, o, size))
        pos = o + size
    need(pos == DIAGLEN == 152, 'DIAGLEN = %d = end of the last field (152 B)' % DIAGLEN)
    need(offs['FPC'] == 16 and [n for n, o, s, w in FIELDS if 16 <= o < 88] == RECORD and FWORDS == 18 and offs['FINS'] == 84
         and [FR1, FR2, FR3] == [DIAG + 64, DIAG + 68, DIAG + 72] and FINS + 4 == RECS,
         'fault record = 18 words DIAG+16..DIAG+87, RECS right behind it (the probe clear loop ends on RECS)')
    need(FPEND == TAG + 1 and FPEND == DIAG + 9 and CURSOR == DIAG + 10, 'the fault byte DIAG+9 sits between the tag and the cursor (the tag word store zeroes it)')
    need(FWORDS <= 255 and DIAGLEN // 4 <= 255, 'FWORDS and DIAGLEN/4 must fit a movs immediate')
    for n in ('CURSOR', 'RECS', 'PROD', 'ECHOP', 'FAULTP'):
        need(globals()[n] % 2 == 0, '%s (u16) must be 2-aligned' % n)
    need(ECHO % 4 == 0 and DIAGLEN % 4 == 0, 'ECHO and DIAGLEN must be word-aligned')
    need(FTAG_DUAL_BIT == 8 and all(v < (1 << FTAG_DUAL_BIT) for v in TAGS.values()), 'FTAG bit 8 is free above the tag byte')
    need(PFLAG == PROD + 2 and LASTTICK == PFLAG + 4 and ECHOP == LASTTICK + 4 and FAULTP == ECHOP + 2 and CUR == FAULTP + 2 and CUR + 4 == ECHO,
         'probe / fault / NMI init stores cover RECS..CUR as words: they must be packed like that')
    need(MODE_SHIFT == 4 and MODE_FIELD == 0x70 and MODE_N == 8 and (MODE_N - 1) << MODE_SHIFT == MODE_FIELD and len(MODES) == MODE_N and MODE_SCALE_W == 8
         and MODE_NAMES == [n for n, _sc in MODES] and MODE_NAME_LEN == 1 + max(len(n) for n in MODE_NAMES) and len(set(MODE_NAMES)) == MODE_N
         and MODES[1][1] == (0, 2, 4, 5, 7, 9, 11) and MODES[6][1] == (0, 2, 3, 5, 7, 8, 10)
         and all(sc[0] == 0 and list(sc) == sorted(sc) and 12 > sc[-1] > sc[1] >= 1 for _n, sc in MODES),
         'mode: the field = (MODE_N - 1) << MODE_SHIFT, one table entry per mode, 7 ascending degrees, mode 1 = major and mode 6 = minor (what the SCALES entries say), names unique')
    # ---- hook sites / frames
    need(len(SITES) == 7 and len(set(SITES.values())) == 7 and all(a % 4 == 0 for a in ECHO_SITES) and SITES['ml3x_spad'] % 4 == 2,
         'hook sites: 7 distinct; the six older ones word-aligned (two replaced movs); H6 sits half a word in (a 2-byte ldrb + the cmp behind it)')
    need(sorted(ECHO_SITES) == sorted(a for k, a in SITES.items() if k not in NO_ECHO) and len(ECHO_SITES) == NSITE, 'the echo record reads the six older hook sites, in ECHO_SITES order')
    need(ECHO_RANGES[-1] == (0x08037000, 0x08038000), 'echo range 4 runs up to 0x08038000: the code now spills from the page 110 tail into the first 2 KB of page 111')
    need(len(ECHO_RANGES) + 1 == NRANGE and all(a % 4 == b % 4 == 0 and a < b for a, b in ECHO_RANGES) and ECHO_LAST_RANGE[0] == PAGE111,
         'echo ranges: %d fixed + page 111 .. image end' % (NRANGE - 1))
    need(set(PROLOGUE) == {'ml3x_enc', 'ml3x_btn', 'ml3x_pad', 'ml3x_play', 'ml3x_spad'} and set(BL_HOOKS) == set(PROLOGUE) | {'ml3x_load'}
         and SITES['ml3x_btn'] == 0x0801D8EC + PROLOGUE['ml3x_btn'] and SITES['ml3x_pad'] == 0x080130D4 + PROLOGUE['ml3x_pad']
         and SITES['ml3x_play'] == 0x0800E284 + PROLOGUE['ml3x_play'] and SITES['ml3x_enc'] == 0x080132EC + PROLOGUE['ml3x_enc']
         and SITES['ml3x_enc'] != 0x08023794 and SITES['ml3x_spad'] == 0x08024B20 + PROLOGUE['ml3x_spad'],
         'the four function hooks sit PROLOGUE bytes after their function entry (FUN_0801D8EC / FUN_080130D4 / FUN_0800E284 / FUN_080132EC); H1 has left FUN_08023718')
    need(set(STOCK_FRAME_SLOTS) == set(PROLOGUE) and set(ENTRY_ALIGN) == set(PROLOGUE)
         and STOCK_FRAME == {'ml3x_enc': 24, 'ml3x_btn': 24, 'ml3x_pad': 24, 'ml3x_play': 20, 'ml3x_spad': 64},
         'stock frames the hooks are entered with: 24 / 24 / 24 / 20 / 64 B')
    need(ENTRY_ALIGN == {'ml3x_enc': 0, 'ml3x_btn': 0, 'ml3x_pad': 0, 'ml3x_play': 4, 'ml3x_spad': 0},
         'sp mod 8 at the hooks: H1 / H2 / H3 = 0 (a 24 B frame off an aligned entry), H5 = 4 (20 B): our own frame must complete it to 0')
    need(set(THUNKS) == {'ml3x_pad'} and THUNKS['ml3x_pad'] == THUNK and THUNK % 4 == 0 and THUNK_THIS == 0x10 and len(bytes.fromhex(THUNK_CODE)) == 12
         and SITES['ml3x_pad'] - PROLOGUE['ml3x_pad'] < THUNK and THUNK_VTABLE % 4 == 0
         and not any(s - 4 <= THUNK < s + 8 for s in SITES.values()),
         'the pad dispatcher is entered through the thunk: behind the function, outside every hook site; its vtable word-aligned')
    need(PAGE_END - PAGE111 == 0x1000 and PAGE111 % 0x800 == 0 and PAGE_END <= 0x0803B800, 'pages 112-113: 0x08038000..0x08039000, before the app storage pages')
    # ---- stock pads / pad LEDs / popups
    need(KCTRL == 0x200007C8 and KCTRL_PLAY == 0x394 and KCTRL_LED == 4 and KCTRL_HELD == 0xCC and KCTRL_DISP == 0xD0 and DISP == 0x20000898,
         'controller object KCTRL: + 4 LED sub-object, + 0xCC two "held" bytes, + 0x394 play-engine flags, + 0xD0 display (0x20000898)')
    need(PAD_N == 8 and PAD_ID0 == 0x1E and PAD_ID1 == 0x26 and PADLAST == 7 and PAD_INDEX0 == 0x1A and PAD_IDX0 == 4 and PAD_IDX1 == 12
         and PAD_IDX0 == 0x1E - PAD_INDEX0 and KCTRL_HELD + (PAD_IDX1 - 1) // 8 == 0xCD,
         'pads: ids 0x1E..0x25, pad 8 = index 7, LED / held index = id - 0x1A = 4..11, inside the two held bytes (0xCC..0xCD)')
    need(PAD_IDX1 - 1 <= 0xB, 'LEDSETF takes LED indices 0..11 only')
    need(PADREL & 1 and LEDLOOKUP & 1 and LEDSETF & 1 and POPUP2 & 1 and not (PRESS_PAD | RELEASE_PAD | LEDTAB | DIAGTAB) & 1,
         'the stock functions are Thumb addresses (bit 0 set); jump table entries and object tables are not')
    need(PRESS_PAD == 0x080234D2 and RELEASE_PAD == 0x08023B2E and PRESS_TAB % 4 == 0 and RELEASE_TAB % 4 == 0 and LED_PRESS_MUL == 2,
         'the two pad branches, two word-aligned tables, pressed colour = component << 2')
    need(len({a for a, _h, _w in STOCK}) == len(STOCK) and all(a % 2 == 0 and bytes.fromhex(h) for a, h, _w in STOCK),
         'STOCK: even addresses, each with its bytes, no address twice')
    need([a for a, v, _w in STOCK_WORDS if v & 1] == [LEDTAB + 4] and dict((a, v) for a, v, _w in STOCK_WORDS)[LEDTAB + 4] == LEDSETF,
         'STOCK_WORDS: data addresses without the Thumb bit, except LEDTAB[1] == LEDSETF (the one function pointer)')
    need([a for a, _v, _w in STOCK_WORDS] == [0x0801315C, 0x08021AE4, 0x08023D4C, 0x08023A7C, 0x0800D83C, LEDTAB + 4, 0x0800D844, 0x080133FC, 0x0802655C, 0x08024D30, 0x08034544 + 8],
         'STOCK_WORDS: the dispatcher / popup / knob-branch / controller-init / knob-hub literals the constants come from')
    need(len(STOCK_TABLES) == 2 and [f for _t, f, _b, _w in STOCK_TABLES] == [5, 0xC], 'two stock tables, indexed from ids 5 and 0xC')
    need(len(POPUP_STRINGS) == 8 and set(POPUP_STRINGS) == {'str_ctype', 'str_poct', 'str_inv', 'str_cnt', 'str_koct', 'str_tr', 'str_vel', 'str_mode'}
         and all(s.endswith(b'\x00') and b'\x00' not in s[:-1] and len(s) <= 0x3F and all(0x20 <= c < 0x7F for c in s[:-1]) for s in POPUP_STRINGS.values()),
         'popup strings: five printable C strings, at most 0x3F bytes each (what the stock copies)')
    need(POPUPS == {'chord': ('str_ctype', '<name>'), 'octave': ('str_poct', '+n'), 'inv': ('str_inv', '<inv>'),
                    'count': ('str_cnt', '<num>'), 'koct': ('str_koct', '<num>'), 'transpose': ('str_tr', '<num>'), 'vel': ('str_vel', '<num>'), 'mode': ('str_mode', '<mode>')}
         and all(l1 in POPUP_STRINGS and (l2 in POPUP_STRINGS or l2 in ('+n', '<name>', '<key>', '<inv>', '<num>', '<mode>')) for l1, l2 in POPUPS.values())
         and KNOB_POPUPS == ['transpose', 'chord', 'inv', 'count', 'octave', 'koct', 'mode', 'vel']
         and len(INV_NAMES) == 3 and all(len(n) <= 4 and n.endswith(b'\x00') for n in INV_NAMES), 'the eight knob popups and their lines')
    need(len(CHORD_NAMES) == 14 and [len(n) for n in CHORD_NAMES] == [3, 3, 3, 3, 3, 4, 4, 4, 4, 4, 4, 5, 5, 4] and CHORD_NAME_LEN == 6
         and all(n and all(0x20 <= c < 0x7F for c in n) for n in CHORD_NAMES) and CHORD_NAMES[0] == b'Off' and CHORD_NAMES[13] == b'User'
         and CHORD_NAMES[3] == b'Maj' and CHORD_NAMES[4] == b'Min',
         'chord type names: 14 printable entries Off .. User (rows 3 / 4 = Maj / Min as in chord_tab), the longest 5 characters -> CHORD_NAME_LEN 6')
    # ---- record on the wire
    need(len(SYM) == 15 and S_PC == 1 and S_XPSR == 5 and S_LR == 6 and S_TAG == 11 and S_CNT == 12 and S_SP == 13 and S_ESP == 16
         and S_MINSP == 19 and S_ICSR == 22 and S_APSR == 23 and S_PEND == 24 and S_DFSR == 25 and S_INS == 26 and S_R0 == 31 and S_HOOKS == 47
         and NSYM == 51,
         'symbol indices of the alive / fault record')
    need(S_EHOOK == 1 and S_ESUM == 31 and NECHO == NSYM, 'echo record must be NSYM symbols too (one report loop)')
    need(HOOK_SYMS * SYMBITS >= 32 and SUM_SYMS == REG_SYMS and SUM_SYMS * SYMBITS == 28 and REG_SYMS * SYMBITS == 28,
         'echo hook words need >= 32 bits; range sums / registers are 28 bits')
    need(mask('PC') == mask('HOOKS') == 0xFFFFFFF and mask('LR') == mask('INS') == 0x7FFFFFFFF
         and mask('SP') == mask('ESP') == mask('MINSP') == 0x1FFFFF and mask('XPSR') == mask('APSR') == mask('PEND') == mask('DFSR') == 0x7F
         and mask('TAG') == mask('CNT') == 0x7F
         and mask('R') == (1 << (REG_SYMS * SUM_SYMS * SYMBITS)) - 1,
         'field widths: r0-r3 / PC / hooks 28 bits each, LR / INS 35 bits, sp 21 bits, single symbols 7 bits')
    need(CCSTAT == 0xBF and CC0 == 0x40 and CC0 + NSYM - 1 <= 0x7F, 'CC on channel 16, CC numbers = 0x40 + index, last one <= 0x7F')
    need(0 < NREP <= NSYM and NREP * 5 >= NSYM and NREP * 4 < NSYM, 'NREP: 5 reports carry one copy, 4 do not')
    need(all(v <= 0x7F for v in TYPE.values()) and len(set(TYPE.values())) == 4, 'type letters: 4 distinct values <= 0x7F')
    vals = list(TAGS.values())
    need(all(v & ~TAGMASK == 0 and v != 0 for v in vals) and len(set(vals)) == len(vals), 'tags: distinct, nonzero, only bits 0 and 4..6 (TAGMASK)')
    need(all(TAGS[k + '_DUAL'] == TAGS[k] + 1 for k in ('BTN', 'PAD', 'PLAY')), 'tag <X>_DUAL = <X> + 1')
    need(set(NO_REPORT) <= set(TAGS) and set(PROBE_TAG) == set(SITES) - set(NO_ECHO) and set(NO_REPORT) <= set(PROBE_TAG.values()),
         'NO_REPORT / PROBE_TAG name tags; every hook site passes a probe tag')
    need({TAGS[t] for t in PROBE_TAG.values()} | set(TOUCH.values()) == set(TAGS.values())
         and not {TAGS[t] for t in PROBE_TAG.values()} & set(TOUCH.values()),
         'every tag is either passed to the probe by some hook or written as a touch by some hook body, never both')
    need(TOUCH == {'ml3x_btn': TAGS['BTN'], 'ml3x_pad': TAGS['PAD'], 'ml3x_play': TAGS['PLAY']}, 'TOUCH = the three pass tags by hook name')
    need(all(v <= 0x7F for v in MARKERS.values()) and not set(MARKERS.values()) & set(TYPE.values()),
         'marker letters must not collide with the record type letters (both go out on CC CC0)')
    need(TAG_PEF_BIT in (1, 2) and TAG_PAR_BIT in (1, 2) and TAG_PEF_BIT != TAG_PAR_BIT
         and not (TAGMASK & ((1 << TAG_PEF_BIT) | (1 << TAG_PAR_BIT))),
         'tag symbol: PEF / parity bits must be free bits of TAGMASK')
    need(CNT_MASK == 0x1F and CNT_SHIFT == 1 and CNT_DUAL_BIT == 6 and ((CNT_MASK << CNT_SHIFT) | (1 << CNT_DUAL_BIT)) <= 0x7F, 'count symbol fits 7 bits')
    need(ECHO_COPIES == FAULT_COPIES == PARITY_COPIES == RESET_COPIES == 2, 'two copies of everything')
    need(XPSR_T_BIT == 24 and EXC_MASK == 0x3F and SYM_T_BIT == 6 and ICSR_ISRPENDING_BIT == 22 and SYM_ISRPENDING_BIT == 6,
         'xPSR / ICSR bit numbers (ARMv6-M: T = bit 24, ISRPENDING = bit 22)')
    need(PROBE_FRAME == 24 and PROBE_FRAME % 8 == 0 and PROBE_FRAME - 20 <= 255, 'probe frame: push {r0-r3,lr} + 4 = 24, 8-aligned')
    need(MARK_FRAME == 32 and MARK_FRAME % 8 == 0 and MARK_FRAME - 20 <= 255, 'mark frame: push {r0-r3,lr} + 12 = 32, 8-aligned')
    need(HOOK_PERIOD_SHIFT == 24 and (TICK_MIN_TOP << TICK_SHIFT) == 3072, 'report constants')
    need(PEF_BIT == 8 and PAR_BIT == 22, 'SYSCFG_CFGR2 SRAM_PEF / FLASH_OPTR RAM_PARITY_CHECK bit numbers')
    need(SYSRST == 0x05FA0004 and ICSR == 0xE000ED04 and AIRCR == 0xE000ED0C and DFSR == 0xE000ED30 and DHCSR == 0xE000EDF0
         and SYSCFG_CFGR2 == 0x40010018 and FLASH_OPTR == 0x40022020, 'hardware addresses')
    need(FLASH_BASE == 0x08000000 and FLASH_SIZE == 0x40000 and INS_SHIFT == 18 and INS_ID_SHIFT == 9 and INS_ALIGN_SHIFT == 2
         and FLASH_BASE % (1 << INS_SHIFT) == 0 and FLASH_SIZE == 1 << INS_SHIFT
         and FLASH_BASE >> INS_SHIFT == 1 << INS_ID_SHIFT == (FLASH_BASE + FLASH_SIZE - 1) >> INS_SHIFT
         and (FLASH_BASE + FLASH_SIZE) >> INS_SHIFT == (FLASH_BASE >> INS_SHIFT) + 1
         and INS_NONE == (1 << 32) - 1 and INS_NONE & mask('INS') == INS_NONE and PAGE_END <= FLASH_BASE + FLASH_SIZE
         and 1 <= INS_ALIGN_SHIFT <= 31 and 1 << INS_ALIGN_SHIFT == 4 and (FINS - FPC) % 4 == 0,
         'fault record: the word at the stacked PC is read inside FLASH_BASE..+FLASH_SIZE-1 = one INS_SHIFT region (id = 1 << INS_ID_SHIFT); '
         'the PC is rounded down to its 4-byte word by >> INS_ALIGN_SHIFT << INS_ALIGN_SHIFT (so 1 << INS_ALIGN_SHIFT == 4); '
         'INS_NONE = the erased-flash pattern, all 32 bits')
    need(ICSR_VECTPENDING_BIT == 12 and EXC_MASK == 0x3F and PEND_DBG_BIT == 6 and (1 << PEND_DBG_BIT) & ~EXC_MASK and XPSR_FLAGS_SHIFT == 28,
         'fault byte FPEND: bits 0..5 = ICSR VECTPENDING (EXC_MASK wide), bit 6 = DHCSR.C_DEBUGEN; the xPSR flags start at bit 28')
    need(STMAGIC == 0x13579BDF and FON == FOFF + 1 and FOFF == 0x444B3100, 'state block constants')
    need(X_R0 == 0 and X_R12 == 16 and X_LR == 20 and X_PC == 24 and X_PSR == 28, 'exception frame offsets')
    # ---- the include file
    names = [n for n, _ in ASM]
    need(len(set(names)) == len(names), 'ASM: duplicate name')
    for (n, e), v in zip(ASM, asm_values().values()):
        want = module_value(n)
        need(type(v) is int and v == want, 'ASM expression %s = %s gives %r, the module says %r' % (n, e, v, want))
    need(set(ASM_NAMES) >= set(RECORD) and all('TAG_' + t in ASM_NAMES for t in TAGS),
         'every fault record word and every tag is exported to the assembler')
    need(set(ASM_NAMES) >= {'HOOKS', 'TAG', 'CURSOR', 'MINSP', 'RECS', 'PROD', 'PFLAG', 'LASTTICK', 'ECHOP', 'FAULTP', 'CUR', 'ECHO',
                            'ST4', 'HELD', 'ST_BUF', 'POPEND', 'DIAG', 'DIAGM', 'FAULM', 'DIAGLEN'},
         'every DIAG / state field the code addresses is exported to the assembler')
    need(not {'PREV', 'ACC', 'ACC_GO', 'ST_PREV_NONE'} & ASM_NAMES, 'cs9: knob 1 steps by the sign of the event value -- the position / accumulator of cs2-cs8 are gone')
    return True


def emit_inc():
    """src/ml3x_defs.inc: the constants as expressions + a guard per constant (the assembler stops on any disagreement)"""
    check()
    out = ['/* GENERATED by tools/ml3x_layout.py (emit_inc) -- the single source of truth of the extension layout.',
           ' * Do not edit: build.py rewrites this file from the layout module. Every constant is an expression of the',
           ' * others and is followed by a guard: the assembler stops when the expression and the module disagree.',
           ' * The use sites in ml3x_diag.S / ml3x_dual.S / ml3x_chordsel.S use these names only. */',
           '']
    for name, e in ASM:
        out.append('    .equ %s, %s' % (name, e))
    out += ['', '/* guards: expression == value in the layout module */']
    for name, _ in ASM:
        v = module_value(name)
        out.append('.if %s != %d\n.error "ml3x_layout: %s must be %d (tools/ml3x_layout.py)"\n.endif' % (name, v, name, v))
    out += ['.if NECHO != NSYM\n.error "ml3x_layout: the echo record must be NSYM symbols"\n.endif',
            '.if (CC0 + NSYM - 1) > 0x7F\n.error "ml3x_layout: CC numbers must stay <= 0x7F"\n.endif',
            '.if (REG_SYMS * SYMBITS) != 28\n.error "ml3x_layout: r0-r3 / PC / hook counter = 4 symbols = 28 bits"\n.endif',
            '.if (HOOK_SYMS * SYMBITS) < 32\n.error "ml3x_layout: an echo hook word needs at least 32 bits"\n.endif',
            '.if (PROBE_FRAME - 20) > 255 || FWORDS > 255 || (DIAGLEN / 4) > 255 || ST_INIT_WORDS > 255 || ST_ZERO_WORDS > 255\n'
            '.error "ml3x_layout: these loop counts / frame sizes are movs immediates"\n.endif',
            '']
    return '\n'.join(out)


def emit_echo():
    """src/ml3x_echo.inc: the echo record's address table (read back by ml3x_echo_calc): NSITE hook sites, then NRANGE {start, end}"""
    check()
    out = ['/* GENERATED by tools/ml3x_layout.py (emit_echo): the echo record reads the 4 bytes at each hook site and sums',
           ' * the words of each range. Do not edit. */']
    for k in ('ml3x_play', 'ml3x_btn', 'ml3x_pad', 'ml3x_enc', 'ml3x_load', 'ml3x_enc12'):
        out.append('    .word   0x%08X              /* %s */' % (SITES[k], k))
    for a, b in ECHO_RANGES:
        out.append('    .word   0x%08X, 0x%08X' % (a, b))
    out.append('    .word   0x%08X, %s' % ECHO_LAST_RANGE)
    return '\n'.join(out) + '\n'


def chord_names_bytes():
    """the chord type name table as it must stand in the image: CHORD_NAMES, every entry NUL padded to CHORD_NAME_LEN"""
    return b''.join(n.ljust(CHORD_NAME_LEN, b'\x00') for n in CHORD_NAMES)


def emit_names():
    """src/ml3x_names.inc: the chord type names of the "Chord Type" popup -- one entry per type slot 0..13,
    CHORD_NAME_LEN bytes each, NUL padded (ml3x_chordsel.S: name of type t = ml3x_chord_names + CHORD_NAME_LEN * t)"""
    check()
    out = ['/* GENERATED by tools/ml3x_layout.py (emit_names): the chord type names of the "Chord Type" popup, one entry',
           ' * per type slot 0..13, CHORD_NAME_LEN bytes each, NUL padded. Do not edit: build.py rewrites this file. */',
           '    .global ml3x_chord_names',
           'ml3x_chord_names:']
    for i, n in enumerate(CHORD_NAMES):
        row = n.ljust(CHORD_NAME_LEN, b'\x00')
        out.append('    .byte %s              /* %2d %-5s */' % (', '.join('0x%02X' % b for b in row), i, n.decode() + '"'))
    out += ['    .p2align 2',
            '    .global ml3x_mode_names             /* (cs16) the scale mode names of the "Scale Mode" popup: one entry per mode 0..%d, MODE_NAME_LEN bytes each */' % (MODE_N - 1),
            'ml3x_mode_names:']
    for i, n in enumerate(MODE_NAMES):
        row = n.ljust(MODE_NAME_LEN, b'\x00')
        out.append('    .byte %s              /* %d %s */' % (', '.join('0x%02X' % b for b in row), i, n.decode() + '"'))
    return '\n'.join(out) + '\n'


def echo_expect(img, tab_off, app_base=0x08008800):
    """the 11 words ml3x_echo_calc must produce from an image (payload, img[0] = app_base): the 4 bytes at each
    site + the word sums of each range, read from the address table at img[tab_off]; the last range ends at the image end"""
    tab = struct.unpack_from('<%dI' % (NSITE + 2 * NRANGE), img, tab_off)
    words = [struct.unpack_from('<I', img, a - app_base)[0] for a in tab[:NSITE]]
    for a, b in zip(tab[NSITE::2], tab[NSITE + 1::2]):
        b = min(b, app_base + len(img))
        words.append(sum(struct.unpack_from('<%dI' % ((b - a) // 4), img, a - app_base)) & 0xFFFFFFFF)
    return words


def echo_wire(words):
    """the 11 echo words as the record carries them: the site words in full (a 35-bit field), the range sums in
    SUM_SYMS symbols = 28 bits -- what a receiver must compare its decoded record against"""
    return [w & mask('HOOKS') if k >= NSITE else w for k, w in enumerate(words)]


def echo_symbols(words):
    """the 51 symbols of an echo record built from its 11 words"""
    return [TYPE_E] + [(w >> (SYMBITS * k)) & 0x7F for w in words[:NSITE] for k in range(HOOK_SYMS)] \
        + [(w >> (SYMBITS * k)) & 0x7F for w in words[NSITE:] for k in range(SUM_SYMS)]


if __name__ == '__main__':
    check()
    print(emit_inc())
    print(emit_echo())

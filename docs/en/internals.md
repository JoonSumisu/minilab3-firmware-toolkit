# Inside the MiniLab 3 (fw1 2.0 build 1466)

Everything on this page was read from the stock firmware and, where it says so, confirmed on a unit.
Every address that the code uses lives in exactly one place -- `tools/ml3x_layout.py` (shared numbers) or
the `.equ` lines at the top of the module that uses it (`src/ml3x_chordsel.S`, `src/ml3x_dual.S`,
`src/ml3x_diag.S`). This page explains them; it does not replace them. If a number here and a number
there disagree, the code wins and this page has a bug -- please report it.

[中文版](../zh-CN/internals.md)

## 1. The chip

STM32G0B0RET6: a Cortex-M0+ (ARMv6-M: Thumb-1 plus a few Thumb-2 branch and literal-load encodings; no
CFSR / BFAR), 512 KB flash in 2 KB pages, 144 KB SRAM at `0x20000000..0x20024000`.
Code that calls into the stock firmware obeys the AAPCS: `r0-r3` and `r12` do not survive a call, `r4-r11`
do, and `sp` is a multiple of 8 at every call boundary.

## 2. Flash map

| Address range | Size | What is there |
|---|---|---|
| `0x08000000..0x080087FF` | 34,816 B | Bootloader (USB DFU). **Never written by this toolkit.** |
| `0x08008800..0x0803717B` | 190,844 B | Stock application payload (starts with the vector table) |
| `0x0803717C..0x0803B7FF` | 18,052 B | Free: **the extension area.** Our code is linked here, from `0x0803717C` on. |
| `0x0803B800..0x0803FFFF` | 18,432 B (9 pages) | The application's own storage: user programs and settings. The stock application erases and rewrites a whole page here whenever it saves. |

The reference image uses `0x0803717C..0x080389DB` (6,240 B), so about 12 KB of the extension area is still free.
`0x0803B800` is the hard limit: an image that reaches into the storage pages gets erased under itself the
first time the device saves a setting. The tools refuse to build or flash one (`FREE_END` in
`tools/build_patch.py`, `PAGE_END` in the layout).

Page numbers in absolute terms: the bootloader is pages 0-16, the application pages 17-110, the free area
the rest of page 110 plus pages 111-118, the storage pages 119-127. The names in the code are older:
`L.PAGE111 = 0x08038000` (start of the second page the reference uses) and `L.PAGE_END = 0x08039000`.

## 3. The image and what the bootloader checks

An image file = a 64-byte header followed by the payload. File offset 0 is flash address `0x080087C0`
(`FLASH0` in `tools/ml3x_paths.py`); payload byte 0 is `0x08008800`.

| Offset | Size | Field |
|---|---|---|
| 0 | 2 | VID `0x1C75` |
| 2 | 2 | PID `0x020B` |
| 4 | 1 | image select, must be `0` |
| 6 | 4 | payload length |
| 10 | 1 | payload checksum = `(-sum(payload bytes)) & 0xFF` |
| 11 | 1 | `0x01` |
| 12 | 4 | payload start address `0x08008800` |
| 16 | 4 | end address `0x0803FFF7` |
| 63 | 1 | header checksum = `(-sum(header[0..62])) & 0xFF` |

Before the bootloader starts an image it checks the header checksum, VID:PID, byte 4, the length and the
two addresses. When a download ends it checks that the number of bytes received equals the header length
and that the payload checksum byte matches. So: **change the payload as you like, then recompute bytes 10
and 63** (`tools/fixhdr.py`). There is no signature and no CRC.

The stock image is 190,908 bytes long. An image that is longer (ours) must still end on a 64-byte block
and stay below `0x0803B800`. The bootloader accepted that on the unit this was developed on.

## 4. RAM

| Address | What |
|---|---|
| `0x20000000..0x20006BFB` | stock variables (`.data` + `.bss`, ends at `0x20006BFC`) |
| `0x20000EB8` | the stock state object (`OBJ` in the sources) |
| `0x20020000..0x2002005F` | our state block `ST` (96 B) |
| `0x20020060..0x200200F7` | our black-box block `DIAG` (152 B) |
| `0x20024000` | initial stack pointer; the stack grows down towards our blocks (16 KB of room) |

Our blocks start 128 KB above the base of SRAM (103 KB above the last stock variable) and end 16 KB below
the stack top, so nothing of the stock firmware touches them. SRAM keeps its content across a software reset and across the bootloader's jump
into the application; only a power cycle clears it. That is why both blocks start with a magic word that
random power-on SRAM cannot produce, and why the black box can report a fault after the reset it causes.

### The stock state object

`OBJ = 0x20000EB8`. Three 16-bit arrays hang off it, each read through a small stock getter:

| Array | Access | Content we use |
|---|---|---|
| `S[i]` | `FUN_0800CCE0(obj, i)` | `S[0]` stock chord mode on; `S[1]` program (0 Arturia, 1 DAW, 2..5 user programs 1..4); `S[2]` transpose -11..+11; `S[3]` keyboard octave -4..+4; `S[0x29]` pad mode (0 = normal pads) |
| `B[i]` | `FUN_0800DD1C(obj, i)` | `B[0]` note count of the live chord; `B[1+i]` its offsets in semitones; `B[0x11]`, `B[0x12+i]` the recorded ("User") chord; `B[0x22]` chord type 0..13 |
| `param[i]` | `FUN_0800CE24(obj, i)` | `param[0x1B]` = the main encoder's value as the stock's Shift-combo handler sees it |

Write access: `FUN_0802181C(obj, index, value)` for `B` (this is the stock's "play chord" function: it
stores and notifies), `FUN_08011780(obj, index, value)` for `S`.

Other stock objects the reference uses (all pinned in the layout with the stock bytes they were read from):

| Address | What |
|---|---|
| `0x20001284` | the current program, as a parameter (`P[1]`; the same value as `S[1]`) -- **not** `S[1]`, which is a copy that is not refreshed when the program is switched by MIDI |
| `0x08036770` | literal holding the manager pointer; `[mgr+0x1C]` = keyboard object (its note queue at `+0x72`), `[mgr+0x20]` = MIDI send object |
| `0x20000B68` | keyboard controller flag word; bit 22 = Shift held |
| `0x20004FCC` | the stock pad-mode object (`FUN_08021288(obj, 0)` = chord / arpeggiator mode off) |
| `0x200006D8` | pointer to the stock system tick getter (milliseconds) |

Chord types 0..13: Off, Octave, Fifth, Maj, min, sus2, sus4, Maj7, min7, Maj9, min9, Maj11, min11, User.
Type 13 ("User") replays the recorded chord at `B[0x11]`, which is why the reference never writes there.

## 5. Where the events pass

Everything the user touches reaches the stock firmware in five places. This is the whole reason the
extension is possible without touching the stock code anywhere else:

```
knobs 1-8, main encoder ──► FUN_080132EC  control value hub      H1  0x080132F0
pads                      ──► FUN_080130D4  pad dispatcher        H3  0x080130D8
buttons                   ──► FUN_0801D8EC  raw button layer      H2  0x0801D8F0
Shift + pad               ──► FUN_08024B20  Shift+pad handler     H6  0x08024B2A
keys                      ──► FUN_0800E284  play engine           H5  0x0800E288
```

**H1 is the important one for new features.** `FUN_080132EC(obj, id, value)` sees every knob and encoder
event before the stock splits it into a Shift combo or a plain knob: `r0` = controller object, `r1` =
control id, `r2` = the value. For the eight endless encoders (main encoder + knobs 1-8) the value is a
signed per-event delta, not a position.

| Id | Control |
|---|---|
| `0x0C` | main encoder |
| `0x0D..0x14` | knobs 1..8 |
| `0x15` | Hold button |
| `0x16` | Shift (read as bit 22 of the flag word at `0x20000B68`) |
| `0x1E..0x25` | pads 1..8 (the stock's own numbering; the LED index of pad n is `id - 0x1A`) |

### Hook form: `bl` after the stock prologue

A hook replaces four bytes of stock code with a `bl` to our function, placed right after the stock
function's prologue (`push {r4,r5,r6,lr} ; sub sp,#8`). Our function is entered with the stock's frame on
the stack, the caller's `r4-r6` at `[sp+8..16]`, the stock function's return address at `[sp+20]`, and
`lr` = the address right after the `bl`. That gives two exits:

- **Pass (the event is not ours):** re-execute the two replaced instructions and `bx lr`. Registers,
  stack and RAM are exactly what the stock leaves; it never knows we were there.
- **Take over:** drop the stock frame and return to the stock function's caller through `[sp+20]`.

Do not hook the entry of a stock function with a `b.w` over its prologue. That form ran in the emulator
and HardFaulted on the device before one of our instructions had executed (every pad, key and button
press). Nobody knows why; the `bl` form has never failed.

### Control ids vs. what the user sees

The pad dispatcher is the only caller of the four pad handlers, and those send the pad notes before any
router sees them -- so pads are taken over at the dispatcher. Knob pages are drawn later, in the stock
function that handles a plain knob; an event that is swallowed in H1 never gets there, which is why a
popup shown from H1 is not immediately painted over.

## 6. What the stock firmware does for us

The reference calls these stock functions instead of re-implementing them (addresses: `.equ` lines at
the top of `src/ml3x_chordsel.S` and `src/ml3x_dual.S`):

| Purpose | Stock function |
|---|---|
| read / write `S`, `B`, `param` | `FUN_0800CCE0`, `FUN_0800DD1C`, `FUN_0800CE24`; writes `FUN_08011780`, `FUN_0802181C` |
| is the keyboard's note queue empty | `FUN_0800DF9E(queue)` |
| transpose / octave by one step | `FUN_08023364(obj, group, +-1)` |
| chord / arpeggiator mode off | `FUN_08021288(obj, 0)` |
| send one MIDI event `{status, d1, d2}` | `FUN_0800DCF4(midi object, ev)` |
| the two-line popup on the display | `FUN_08021624(display, line1, line2, 1)` |
| pad LED colour / pad LED on | `FUN_0800D07C(rgb, KCTRL, index, k)`, `FUN_0800E954` |
| system tick in ms | through the pointer at `0x200006D8` |
| stock chord load (Hold pressed) | `FUN_080218B8(obj, ...)` |

## 7. Programs

The device cycles through programs with **Shift + pad 3**: Arturia (0), DAW (1), user program 1 (2), user
program 2 (3), ... A user program only appears in the cycle when it exists (it has to have been saved into
the device, e.g. from Arturia's MIDI Control Center). The program can also be selected over MIDI.

All user-program parameters live in the same RAM arrays whatever program is selected: switching a program
copies the selected program's stored values into them. That has a consequence that cost an afternoon:
**the program shown on the display and the values the knobs act on are not always the same slot.**

## 8. The black box

`src/ml3x_diag.S` is a flight recorder, and the only way to see inside the device while it runs:

- **Alive record** (every ~30 s, twice after a reset, again every 256 hook events): the lowest stack
  pointer seen, the last hook entered, the hook counter, whether dual keyboard is on.
- **Fault record** (HardFault or an NMI that is not a parity error): the stacked `PC`, `LR`, `xPSR`, `r0-r3`,
  `r12`, `sp`, `ICSR`, `DFSR`, the flash word at the stacked `PC`, the tag of the hook that was running.
  The handler switches dual keyboard off and requests a system reset; SRAM keeps the record.
- **Echo record**: the device reads the bytes at the six hook sites and the word sums of five flash ranges
  back from its own flash, so the PC can check that the device really executes the image that was flashed.

A record is 51 seven-bit symbols sent as CC messages on MIDI channel 16 (CC number `0x40 + index`, value =
symbol), 12 per report. `tools/mididump.py` reassembles and decodes them against the image you name.
Markers (`ml3x_mark`) are two CCs: `0x40` = a letter, `0x41` = a value.

## 9. Stock function list

`tools/stock_functions.csv` lists entry, size and name of every function of the stock image (produced by
disassembly; names are `FUN_<address>` unless the compiler runtime's own). `tools/litscan.json` lists the
literal pools and the call sites. Both are data for the gates; `tools/faultdecode.py` turns an address into
`FUN_080132EC+4  [stock]` or `ml3x_enc+0x12  [extension]`.

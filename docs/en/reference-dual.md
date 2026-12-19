# Reference feature: Dual Keyboard

The reference is the feature this toolkit was built for, and the example to copy from: **the pads play
chords while the keyboard plays single notes.** It is 6,240 bytes of Thumb assembly in three files, patched into
the stock firmware at nine places (six event hooks, a jump-table entry, two exception vectors), with a
flight recorder.

[中文版](../zh-CN/reference-dual.md)

## What the user gets

The mode is on while the device is in **user program 1** (the program you reach with Shift + pad 3 after
Arturia and DAW; it has to exist on the device -- see [getting started](getting-started.md)). In every
other program the MiniLab 3 behaves exactly as it does with the stock firmware.

| Control | In user program 1 |
|---|---|
| Pads 1-7 | the diatonic chords of the current key, on the keyboard's MIDI channel |
| Pad 8 | pad 1's chord one octave up |
| Knob 1 | transpose (pads and keyboard together, -11..+11) -- the stock's Shift + Oct |
| Knob 2 | chord type |
| Knob 3 | inversion 0..2 (the lowest n notes up an octave) |
| Knob 4 | notes per chord, 2..5 |
| Knob 5 | pad octave, -4..+4 |
| Knob 6 | keyboard octave -- the stock's Oct buttons |
| Knob 7 | scale mode: Type, Ionian, Dorian, Phrygian, Lydian, Mixolydian, Aeolian, Locrian |
| Knob 8 | pad velocity, 1..127 (the pads always send this value, not how hard they were hit) |
| Main encoder | chord type (also when the stock's chord mode is on) |
| Oct / Shift + Oct | the stock's: keyboard octave / transpose |
| Hold | no function |
| Shift + pad | no function, except **Shift + pad 3 = program cycle**, which is how you leave the mode |

Every knob step shows a two-line popup on the display (`Chord Type / min7`, `Scale Mode / Dorian`, ...)
and sends a marker over MIDI. One detent = one step: the encoders report several events per detent, so
after a step the knobs are ignored for 150 ms; after a popup every knob event is swallowed for two
seconds, or the stock's knob page would paint over the popup. Turning a knob that changes the pitch of
sounding chords (transpose, pad octave, scale mode) switches those chords off first.

### The chords

Chord types (stock numbering): 1 Octave, 2 Fifth, 3 Maj, 4 min, 5 sus2, 6 sus4, 7 Maj7, 8 min7, 9 Maj9,
10 min9, 11 Maj11, 12 min11, 13 User (the chord recorded with the stock's Hold function). Type 13 is
never written by the reference, so "User" survives.

For the diatonic types (3..12) pad n stacks scale thirds on scale degree n: degrees n, n+2, n+4, ... as
many as knob 4 says. Which scale:

* **Scale mode = Type:** the type's own scale -- major, or minor for min / min7 / min9 / min11.
* **Scale mode = one of the seven modes:** that scale, with the **same tonic** (parallel modes).

| Mode | Pad 1 ... pad 7, tonic C |
|---|---|
| Ionian | C Dm Em F G Am Bdim |
| Dorian | Cm Dm Eb F Gm Adim Bb |
| Phrygian | Cm Ddim Eb Fm Gm Ab Bb |
| Lydian | C Dm Em Fdim G Am Bm |
| Mixolydian | C Dm Edim F Gm Am Bb |
| Aeolian | Cm Ddim Eb Fm Gm Ab Bb |
| Locrian | Cdim Db Ebm Fm Gb Abm Bbm |

The root is `48 + 12 * padOctave + transpose`. The parallel types (Octave, Fifth, sus2, sus4) and
"User" do not follow the scale mode: they play the live chord on each root of the major scale.

Neighbouring modes differ by one scale note, so only one or two pads change between them. The obvious
contrasts are Ionian against Aeolian (major against minor) and against Phrygian.

## How it is built

| File | Contents |
|---|---|
| `src/ml3x_chordsel.S` | chord type selection: the table of 13 types, `ml3x_apply` (writes the live chord `B[]`), `ml3x_step` (one type up / down, marker `C`, popup), the main-encoder hook in the stock's Shift-combo handler and the hook in the stock's chord loader |
| `src/ml3x_dual.S` | the mode itself: the state block, the knob hook (H1) with its eight handlers, the button hook (H2), the Shift+pad hook (H6), the pad hook (H3), the key hook (H5), LEDs, popups, markers, and -- in a second code section in the next page -- `ml3x_chord` / `ml3x_put` (which notes a pad sends) |
| `src/ml3x_diag.S` | the black box: probe, report, echo, NMI and HardFault handlers, `ml3x_mark`, `ml3x_tick` |
| `src/ml3x.ld` | linker script: where the sections go, gaps filled with `0xFF` |
| `tools/ml3x_layout.py` | every shared number: the hook sites with the stock bytes they replace, the RAM blocks, the record format, the knob fields of the `PACK` byte, the mode table |

Each file starts with a long comment that explains its own design decisions and the versions in which
they were made. Read those first; they are the real documentation of the code.

### State

96 bytes at `0x20020000`, zeroed on first use (magic word `0x13579BDF`), kept across a software reset,
lost at power-off:

| Offset | Field |
|---|---|
| 0 / 4 | magic / flags (`FON` = dual keyboard on) |
| 8 / 9 / 10 / 11 | pads held (bit per pad) / `PACK`: inversion in bits 0-1, notes per chord minus 2 in bits 2-3, scale mode in bits 4-6 / pad octave / velocity |
| 12..75 | `NOTES[8][8]`: the notes each pad sent (for the Note Offs) |
| 76..83 | `CNT[8]` |
| 84..87 | text buffer of the popups ("+n") |
| 88 / 92 | tick until which the step window / the popup window is open |

### Hooks

| Hook | Site | Replaces | Purpose |
|---|---|---|---|
| H1 `ml3x_enc` | `0x080132F0` | `movs r4,r0 ; movs r6,r1` | every knob and encoder event |
| H2 `ml3x_btn` | `0x0801D8F0` | `movs r4,r0 ; movs r6,r1` | every button event (Hold swallowed; refreshes the mode flag) |
| H3 `ml3x_pad` | `0x080130D8` | `movs r4,r1 ; movs r1,#0x29` | every pad event |
| H5 `ml3x_play` | `0x0800E288` | `mov r7,r10 ; mov r6,r9` | the play engine: single notes for the keys in the mode |
| H6 `ml3x_spad` | `0x08024B2A` | `ldrb r0,[r0,#0x13] ; cmp r0,#0` | Shift + pad (all swallowed but pad 3) |
| `ml3x_load` | `0x08021A88` | `bl FUN_080218B8` | the stock's chord load: types 1..12 from our table |
| `ml3x_enc12` | `0x08034430` | a jump-table word | the main encoder in the stock's Shift-combo handler |
| `ml3x_nmi` / `ml3x_fault` | `0x08008808` / `0x0800880C` | the NMI and HardFault vectors | the black box (stock: `b .`, a permanent freeze) |

### Flow of one pad press

```
pad dispatcher FUN_080130D4 ─ prologue ─ bl ml3x_pad (H3)
   not in the mode, or not a pad   ->  re-execute the two instructions, bx lr   (the stock never knows)
   in the mode: stock "play" bookkeeping, our held bit, LED on (stock functions),
                ml3x_chord(pad, velocity) -> ml3x_put -> stock MIDI send FUN_0800DCF4
   return to the dispatcher's caller with r0 = 1, stack exactly as the stock's epilogue leaves it
```

## What the gates check for it

* **Static (2,537 checks):** the image header; every hook decoded from the final bytes with the address
  the linker gave; the original bytes at every hook site; the difference against the base image lies only
  in the hook bytes; the extension area byte for byte equal to the linker's output; every literal and
  branch target of the extension inside allowed regions; registers not read after a call; stack frames
  8-aligned and every stack slot accounted for; the stock's own facts (pad ids, LED index, jump tables,
  the first instructions of every stock function we call) compared with the stock image; the chord rules
  recomputed in Python against hand-computed values; the include files identical to what the layout
  generates; **strong control:** no bare layout number, no second definition of a layout constant.
* **Emulator (12,799 checks):** the final image runs in Unicorn. (A) With the mode off, every hook's pass
  path ends with exactly the registers, stack and RAM the stock leaves -- compared against the unhooked
  stock run from the same entry. (B) With the mode on, the stock functions are stubs and every outcome is
  checked: MIDI sent, LEDs, state, popup text, stack restored. (C) Random pads, knobs and modes against
  the Python model. (D) The black box: records, fault handler, echo.
* **Mutation (104 mutants):** each known way of getting it wrong is planted in the sources; every build
  must fail a gate.

## History, or: why it looks like this

The comments in the sources name the versions `cs1`..`cs16`; `v18` is the base image they were built on
during development. The milestones, each one a lesson that is now a rule or a check:

| Version | What it added | What it taught |
|---|---|---|
| cs1 | chord type selection with the main encoder, popup, marker | hooks as `bl` inside a running stock function work |
| cs2 | pads play chords | first freeze on the device |
| cs3 | black box shown in a popup | counting the pass path through the probe lost `lr`: every button press drifted the stack |
| cs4 | black box over USB MIDI | HardFault at the hook's `b.w` -- the entry-hook form dies on the device, not in the emulator |
| cs5 | `bl` after the prologue everywhere; "reached" tags; echo record | which hook form to use; proof that the device runs the flashed bytes |
| cs6 | fault record with DFSR, pending exception, the flash word at PC | the M0+ has no CFSR; no more reboots |
| cs7 | popups, stock pad ids, stock LED functions, "pad held" bit | latch bits are not the light; `0x1C` is not pad 1 |
| cs8 | Shift + knob 1, popup after a chord step | the stock's knob page paints over popups |
| cs9 | knob hook moved into the control value hub | encoders send deltas; Shift is split after the hub |
| cs10-13 | Oct buttons, step window, hold tracking, pad mode reset | `lsls #1 ; lsrs #1` does not clear bit 7; the emulator found two real hold-tracking bugs |
| cs14 | the mode follows the program; eight knobs get their jobs; pad 8 | the current program is `P[1]`, not `S[1]` |
| cs15 / 15.1 | strum delay from the SysTick handler, then from PendSV | stack exhaustion; a device frozen after every flash. Removed. |
| cs16 | knob 7 = scale mode | the model and the emulator disagreed with a wrong expectation (Aeolian's pad 2 is diminished) -- the emulator was right |

## Verified on hardware, and what is not

The code of this reference ran on one MiniLab 3 (fw 1.2.0) as the development versions above: pads play
the chords, the keyboard single notes, every knob steps once per detent and shows its popup, the markers
arrive, no fault record. Known on that unit: the first start after a flash is frozen until the USB cable
is replugged ([pitfalls](pitfalls.md) B1).

The image this repository builds keeps the stock USB identity; during development the identity was
changed for an unrelated reason. The two images differ in 8 bytes and the code is identical -- but the
stock-identity image itself has not been flashed yet. If you flash it, please say so in an issue.
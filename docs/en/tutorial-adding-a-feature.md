# Tutorial: add a function to a knob

This is how knob 7 became the scale mode switch, written down the way it happened. It is the smallest
complete change to the reference: one stored field, one knob handler, one popup, one marker, one effect
on the chords, and every gate updated to know about it. Copy the pattern for anything a knob can do.

[中文版](../zh-CN/tutorial-adding-a-feature.md)

## The contract

The build is a chain of gates. A change is done when **all** of these agree:

| Step | Where | What it must learn |
|---|---|---|
| 1 | `tools/ml3x_layout.py` | the numbers and tables the feature needs |
| 2 | `src/ml3x_dual.S` (and `ml3x_chordsel.S` if the chord rules change) | the code |
| 3 | `tools/verify.py` | pins: call counts, data tables, the order of the read-only data, the Python model |
| 4 | `tools/emu.py` | tests: the new behaviour, compared with the model |
| 5 | `tools/ml3record.py` | the new marker's name (for the listener) |
| 6 | `tools/mutate.py` | ways to get it wrong, each one caught; `GOOD` = the new image's sha256 |

A number that exists in two of these steps belongs in the layout, nowhere else. The assembler and the
verifier stop on a bare number.

## Step 1: the layout

Open `tools/ml3x_layout.py`. The knob state lives in one byte, `PACK` (`ST+9`), split into fields. The
scale mode took bits 4-6:

```python
MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x70, 8     # PACK bits 4-6 = the scale mode 0..7
MODE_SCALE_W = 8                                 # bytes per entry of the scale table
MODES = [                                        # (name, the scale in semitones above the tonic)
    (b'Type',      (0, 2, 4, 5, 7, 9, 11)),      # 0: keeps the chord type's own scale
    (b'Ionian',    (0, 2, 4, 5, 7, 9, 11)),
    (b'Dorian',    (0, 2, 3, 5, 7, 9, 10)),
    ...
]
MODE_NAMES = [n for n, _sc in MODES]
MODE_NAME_LEN = 1 + max(len(n) for n in MODE_NAMES)
PACK_MASK = INV_MASK | CNT_FIELD | MODE_FIELD    # the defined bits of PACK
```

Then three things that are easy to forget:

* **`check()`** -- add the invariants (`MODE_FIELD == (MODE_N - 1) << MODE_SHIFT`, mode 1 is the major
  scale, mode 6 the minor one, every scale is 7 rising degrees). `check()` is gate 1; it runs before
  anything is assembled.
* **`ASM`** -- export the constants the assembler may use by name (`MODE_SHIFT`, `MODE_FIELD`, `MODE_N`,
  `MODE_SCALE_W`, `MODE_NAME_LEN`). The generated `ml3x_defs.inc` defines each one with a guard, and the
  verifier checks that **every** exported name is used somewhere: export what you use, use what you export.
* **Tables as bytes** -- `mode_scales_bytes()` and `mode_names_bytes()` say exactly what must stand in
  the image. `emit_names()` writes the names into `ml3x_names.inc`; the verifier compares the image with
  these functions, not with a copy of the table.

Add the popup's line 1 to `POPUP_STRINGS` (`'str_mode': b'Scale Mode\x00'`) and the popup to `KNOB_POPUPS`;
add the marker letter to `MARKERS` (`'S': 0x53`).

## Step 2: the code

In `src/ml3x_dual.S`, the knob dispatch in `ml3x_enc_knobs` sends knob 7 to its handler. The branch is a
trampoline because the real handler is too far for a short `beq` (the code does not fit in one page):

```asm
    cmp     r6, #7
    beq     ml3x_k_str1              /* knob 7 (mode): a trampoline, like knob 1's */
...
ml3x_k_str1:
    b       ml3x_k_mode
```

The handler follows the shape of the other seven:

```asm
ml3x_k_mode:                            /* r4 = +-1 (the step), r5 = ST */
    mov     r0, r5
    bl      ml3x_alloff                 /* the sounding chords sit on the old scale: off with them */
    mov     r0, r4
    movs    r1, #MODE_SHIFT
    movs    r2, #MODE_N
    movs    r3, #MODE_FIELD
    bl      ml3x_field                  /* -> r0 = the field's new value 0..MODE_N-1 (clobbers r1-r3) */
    adds    r1, r0, #0                 /* the marker's value = the mode */
    movs    r3, #MODE_NAME_LEN
    muls    r0, r3                     /* one fixed-width entry per mode */
    mov     r2, r0
    ldr     r3, =ml3x_mode_names
    adds    r2, r3                     /* -> the name = line 2 */
    movs    r0, #MARK_S
    ldr     r6, =str_mode              /* line 1 */
    b       ml3x_kshow                  /* marker, then the popup and its 2 s hold window */
```

Helpers you will use (`ml3x_dual.S`, each documented where it stands):

| Helper | In | Out |
|---|---|---|
| `ml3x_field` | `r0` = step ±1, `r1` = shift, `r2` = number of values, `r3` = mask | `r0` = the field's new value (wraps) |
| `ml3x_clamp` | `r0` = value, `r1` = min, `r2` = max | `r0` |
| `ml3x_num` | `r0` = a signed number | `r0` = its decimal text (for line 2) |
| `ml3x_kshow` | `r0` = marker letter, `r1` = marker value, `r2` = line 2, `r6` = line 1, `r5` = ST | sends the marker, shows the popup, opens the hold window |
| `ml3x_alloff` | `r0` = ST | every sounding chord off |

The effect on the chords is one table lookup where `ml3x_chord` picks the scale:

```asm
    str     r3, [sp, #12]              /* scale */
    ldr     r1, =PACK
    ldrb    r0, [r1]
    lsrs    r0, #MODE_SHIFT
    beq     3f                          /* mode 0: the chord type's own scale stays */
    movs    r1, #MODE_SCALE_W
    muls    r0, r1
    ldr     r3, =ml3x_mode_scales
    adds    r3, r3, r0
    str     r3, [sp, #12]
3:
```

and the read-only data, in `ml3x_dual.S`'s data section, where the linker keeps it in this order
(the verifier checks the order):

```asm
    .p2align 2
    .global ml3x_mode_scales
ml3x_mode_scales:                       /* MODE_N entries: 7 degrees + the octave */
    .byte 0, 2, 4, 5, 7, 9, 11, 12
    ...
str_mode:   .asciz "Scale Mode"
    .include "ml3x_names.inc"           /* the chord type names, then the mode names */
```

## Step 3: the verifier

`tools/verify.py` is 2,500 checks, many of them pins on exact counts. Search for a neighbouring
function's name and you find its pins; the scale mode needed:

* `DATA_NAMES` -- add `ml3x_mode_scales` and `ml3x_mode_names` (their addresses come from the linker).
* the expected read-only data: `MODETAB = L.mode_scales_bytes()`, `MODE_NAMES = L.mode_names_bytes()`,
  in their place of the order; the mode names right behind the chord type names.
* `calls(fn)` -- the number of source lines `bl fn` in a module. A new `bl ml3x_alloff` makes it 4; a
  new `bl ml3x_field` makes it 3. The count is a pin: the emulator's stubs and the verifier's
  stack-slot accounting are written for exactly these call sites.
* the Python model: `chord_model(..., mode=0)` builds its scale from `L.MODES[mode][1]`.
* sequence checks: "the knob handler switches the chords off first", "mode 0 keeps the type's scale".

Then build. Expect the first run to fail on something you did not know was pinned; read the `[FAIL]`
line, it names the check.

## Step 4: the emulator

`tools/emu.py` runs the final image. For the scale mode:

* `pack = lambda inv=0, cnt=L.CNT0, mode=0: ... | ((mode & 7) << L.MODE_SHIFT)` -- the state the tests set up.
* a behaviour test: knob 7 right from 0..6 gives 1..7 and wraps to 0; left from 0 gives 7; the marker is
  `S` with the mode; the popup shows the name; a pad that was sounding is switched off.
* all seven pads in all eight modes against `chord_model` -- this one caught a wrong expectation:
  Aeolian's second chord is diminished (D° in C), and so is the model's.
* the random test got the mode as another axis.

## Step 5: the listener

`MARKERS` in `tools/ml3record.py` names the new letter (`'S': 'scale mode'`), and `MARK_BIAS` in
`tools/mididump.py` only if the value is stored with an offset (octaves are stored as value + 4). The
verifier imports the listener's module to make sure it agrees with the layout.

## Step 6: mutants and the hash

`tools/mutate.py` holds, as data, each "typo" that must not survive. For the scale mode thirteen were
added, for example:

```python
('汇编: 调式: 换调式前不把响着的和弦关掉 (旧调的和弦一直响)', D, 'ml3x_k_mode:\n    mov     r0, r5\n    bl      ml3x_alloff\n', 'ml3x_k_mode:\n'),
('布局: 调式: Dorian 的第 7 级写还原 (11 而不是 10)', L, "(b'Dorian',     (0, 2, 3, 5, 7, 9, 10))", "(b'Dorian',     (0, 2, 3, 5, 7, 9, 11))"),
('布局: 调式: 字段掩码漏了最高位 (档 4..7 取不到)', L, 'MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x70, 8', 'MODE_SHIFT, MODE_FIELD, MODE_N = 4, 0x30, 8'),
```

Each entry is (name, file, original text, mutated text); the original must occur exactly once.
`python3 tools/mutate.py --check` tells you without building. Then rebuild, copy the image's sha256 into
`GOOD`, and run `python3 tools/mutate.py` when you are not going to touch the sources for half an hour.
A passing run ends with `没拦住: 0 / <count>` and the same sha256 as before.

## Then the device

Gates are not the device. Ask before flashing, flash with `--extended`, replug, listen with
`tools/mididump.py`, and turn the knob. What the scale mode showed within a minute: the markers stepping
1..7 and wrapping to 0, no fault record.

## Bigger steps

* **Another stored value that is not in `PACK`:** the state block is 96 bytes, full. `ST_USED` and
  `ST_SPAN` in the layout describe it; the verifier checks that the black box follows right behind it.
* **A new stock address:** read the stock code first (`python3 tools/disasm.py <address>`), pin the bytes
  you read it from in the layout (`STOCK`, `STOCK_WORDS`, `STOCK_TABLES`), and let the verifier compare
  them with the stock image. Never type a stock address into a `.S` file without such a pin.
* **A new hook:** add the site to `SITES`, the replaced instructions to `PROLOGUE` / the stack slots to
  `STOCK_FRAME_SLOTS` in the layout and the row to `HOOKS` in the verifier; write the body in the
  `bl`-after-prologue form; add the pass-path comparison to the emulator's part A. The six existing
  hooks are the pattern; [internals](internals.md), section 5, explains the form.
* **More space:** `0x0803717C..0x080389DB` is used; `0x08039000` is the current link limit and
  `0x0803B800` the hard one. The linker script fixes only the two start addresses and the build compares
  them with the layout; to grow further, raise `PAGE_END` in the layout together with its invariant in
  `check()`.
